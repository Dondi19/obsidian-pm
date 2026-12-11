"""End-to-end tests for the 5-layer Karpathy Project Brain, Delta Router, Page Layouts, Central Log, Brief & Git Sensor."""

from __future__ import annotations

import json
from pathlib import Path
import shlex
import subprocess
import sys

import pytest

from obpm.cli import main as cli_main
from obpm.engine import VaultPM
from obpm.git_sensor import install_post_commit_hook
from obpm.init_cmd import init_vault
from obpm.views import sync_vault
from obpm.wiki import (
    FACTS_START,
    HUMAN_END,
    HUMAN_START,
    LOG_START,
    ack_wiki_page,
    apply_wiki_update,
    build_wiki_context,
    build_wiki_delta,
    create_wiki_page,
    get_wiki_page_layout,
    lint_wiki,
)


def _git(repo: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        check=True,
    )
    return proc.stdout.strip()


def _init_git_repo(repo: Path) -> str:
    repo.mkdir(parents=True, exist_ok=True)
    _git(repo, "init")
    _git(repo, "config", "user.email", "test@example.com")
    _git(repo, "config", "user.name", "Test User")
    src = repo / "src" / "db"
    src.mkdir(parents=True)
    (src / "client.py").write_text("def connect():\n    return 'v1'\n", encoding="utf-8")
    (repo / "README.md").write_text("# Demo Repo\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "initial commit")
    return _git(repo, "rev-parse", "HEAD")


def test_wiki_types_subfolders_central_log_and_gentle_self_healing(tmp_path: Path) -> None:
    vault = tmp_path / "vault"
    init_vault(vault, name="Brain Test", prefix="BRN", locale="de")
    pm = VaultPM(vault)

    # 1. Create a structured module page -> lands in wiki/modules/ without per-page WIKI-LOG clutter
    mod = create_wiki_page(
        pm,
        "module",
        "Datenbank Engine",
        summary="PostgreSQL Connection Pool und Migrationen.",
    )
    assert mod["path"] == "wiki/modules/Datenbank Engine.md"
    mod_raw = (vault / mod["path"]).read_text(encoding="utf-8")
    assert FACTS_START in mod_raw
    assert LOG_START not in mod_raw  # Central wiki/Log.md replaces per-page log blocks!

    log_text = (vault / "wiki" / "Log.md").read_text(encoding="utf-8")
    assert "[[wiki/modules/Datenbank Engine]]" in log_text
    assert "`new` (`module`)" in log_text

    home_text = (vault / "wiki" / "Home.md").read_text(encoding="utf-8")
    assert "[[wiki/modules/Datenbank Engine|Datenbank Engine]]" in home_text
    assert "PostgreSQL Connection Pool und Migrationen." in home_text
    assert "🟢 Aktuell" in home_text

    # 2. Spontaneous freeform wiki note in minimal vault is gently healed without touching prose
    spontaneous = vault / "wiki" / "Spontane Notiz.md"
    original_prose = "# Meine Gedanken\n\nHier stehen meine eigenen Skizzen und Ideen.\n- Punkt A\n- Punkt B\n"
    spontaneous.write_text(original_prose, encoding="utf-8")

    sync_res = sync_vault(pm)
    assert "wiki/Spontane Notiz.md" in sync_res["wikiHealed"]["healedFiles"]
    healed_text = spontaneous.read_text(encoding="utf-8")
    assert healed_text.index(FACTS_START) > healed_text.index("- Punkt B")
    assert original_prose.strip() in healed_text
    assert LOG_START not in healed_text


def test_bitemporal_adrs_central_log_and_superseded_detection(tmp_path: Path) -> None:
    vault = tmp_path / "adr-vault"
    init_vault(vault, name="ADR Test", prefix="ADR", locale="en")
    pm = VaultPM(vault)
    create_wiki_page(pm, "area", "Storage", summary="Persistence layer")

    d1 = pm.new("decision", "Use SQLite Local", status="accepted", areas=["Storage"])
    d2 = pm.new("decision", "Use PostgreSQL", status="accepted", areas=["Storage"], supersedes=d1["id"])

    old_after = pm.get(d1["id"])
    new_after = pm.get(d2["id"])
    assert old_after["status"] == "superseded"
    assert old_after["supersededBy"] == "[[wiki/decisions/use-postgresql]]"
    assert new_after["supersedes"] == "[[wiki/decisions/use-sqlite-local]]"

    d3 = pm.new("decision", "Use PG17 Native", status="accepted", areas=["Storage"])
    pm.supersede(d2["id"], d3["id"])

    log_text = (vault / "wiki" / "Log.md").read_text(encoding="utf-8")
    assert "`adr-accepted`" in log_text
    assert "`adr-supersede`" in log_text
    assert "[[wiki/decisions/use-pg17-native]]" in log_text

    apply_wiki_update(
        pm,
        "Storage",
        "## Current State\n\nCurrently relies on [[wiki/decisions/use-sqlite-local]].\n",
    )
    doc = pm.doctor()
    assert doc["healthy"] is False
    assert doc["summary"]["wikiSupersededDecisions"] == 1
    ctx = build_wiki_context(pm, "Storage")
    assert ctx["targetPages"][0]["supersededDecisionWarnings"][0]["supersededBy"] == "[[wiki/decisions/use-postgresql]]"


def test_safety_brakes_page_layout_override_human_notes_and_architecture_cascade(tmp_path: Path) -> None:
    vault = tmp_path / "ops-vault"
    init_vault(vault, name="Ops Vault", prefix="OPS", locale="en")
    pm = VaultPM(vault)

    arch = create_wiki_page(pm, "architecture", "Platform Architecture", summary="High-level system overview")
    code_page = create_wiki_page(
        pm,
        "code",
        "Billing Mechanism",
        summary="Deterministic VAT rounding and invoice calculation",
        parent_concept="Platform Architecture",
    )
    assert arch["path"] == "wiki/architecture/Platform Architecture.md"
    assert code_page["path"] == "wiki/code/Billing Mechanism.md"

    # Inject invisible <!-- OBPM:LAYOUT --> override + protected <!-- OBPM:HUMAN-NOTES --> block
    billing_path = vault / code_page["path"]
    raw_billing = billing_path.read_text(encoding="utf-8")
    layout_comment = (
        "<!-- OBPM:LAYOUT\n"
        "- block: hero\n"
        "  purpose: Summary of VAT mechanism\n"
        "- heading: Rounding Engine\n"
        "  block: table\n"
        "  from: [tickets]\n"
        "- heading: Personal Scratchpad\n"
        "  block: human-notes\n"
        "-->\n"
    )
    human_block = f"\n\n{HUMAN_START}\n## Personal Scratchpad\nDo not touch my custom tax notes!\n{HUMAN_END}\n"
    raw_billing = raw_billing.replace("# 💻 Billing Mechanism", f"{layout_comment}\n# 💻 Billing Mechanism") + human_block
    billing_path.write_text(raw_billing, encoding="utf-8")

    # Verify layout override resolution without polluting YAML frontmatter
    lay = get_wiki_page_layout(pm, "Billing Mechanism")
    assert lay["layoutSource"] == "page"
    assert any(b.get("heading") == "Rounding Engine" and b["block"] == "table" for b in lay["blocks"])

    inbox_note = vault / "Inbox" / "vat-notes.md"
    inbox_note.write_text("# VAT Update\nNeed EU reverse-charge notice on PDF.\n", encoding="utf-8")

    plan = pm.new("plan", "EU VAT Support", areas=["Billing Mechanism"], status="ready")
    t1 = pm.new("task", "Add reverse charge text", parent=plan["id"], status="to-do")
    pm.complete(t1["key"], artifact="doc://invoice-template-v2")
    pm.update(plan["id"], status="completed")

    # Safety brake blocks broken [[Wikilink]]
    with pytest.raises(ValueError, match="broken \\[\\[Wikilink\\]\\]"):
        apply_wiki_update(pm, "Billing Mechanism", "## Rounding Engine\n\nSee [[wiki/Does Not Exist]].\n")

    long_content = (
        "Handles invoicing, EU reverse-charge notices, and ledger exports linked to "
        "[[wiki/architecture/Platform Architecture]]. All invoices include verified tax identifiers, "
        "audit-ready PDF archives, and deterministic currency rounding rules."
    )
    res = apply_wiki_update(
        pm,
        "Billing Mechanism",
        long_content,
        section="Rounding Engine",
        from_plan=plan["id"],
        from_tickets=[t1["key"]],
        archive_inbox=["Inbox/vat-notes.md"],
        reason="EU VAT rules added",
    )
    assert res["syncedPlan"] == plan["path"]
    assert res["syncedTickets"] == [t1["path"]]
    assert res["flaggedConcepts"] == ["wiki/architecture/Platform Architecture.md"]
    assert (vault / "Inbox" / "_archive" / "vat-notes.md").is_file()

    after_billing = billing_path.read_text(encoding="utf-8")
    assert "Do not touch my custom tax notes!" in after_billing
    assert "OBPM:LAYOUT" in after_billing

    # Architecture hub context automatically includes verified child `code` facts (synthesis instead of raw diff!)
    arch_ctx = build_wiki_context(pm, "Platform Architecture")
    child_facts = arch_ctx["targetPages"][0]["childFacts"]
    assert len(child_facts) == 1
    assert "EU reverse-charge notices" in child_facts[0]["facts"]

    # Safety brakes block dropping existing [[Wikilinks]] and >40% shrink unless explicitly confirmed
    with pytest.raises(ValueError, match="existing \\[\\[Wikilink\\]\\]"):
        apply_wiki_update(
            pm,
            "Billing Mechanism",
            "Handles invoicing without links anymore but enough characters to pass length checks easily.",
            section="Rounding Engine",
        )
    with pytest.raises(ValueError, match="shrank by"):
        apply_wiki_update(pm, "Billing Mechanism", "Short [[wiki/architecture/Platform Architecture]].")

    # Acknowledge architecture review flag cleanly via ack_wiki_page (0 prose edit, recorded in wiki/Log.md)
    ack_res = ack_wiki_page(pm, "Platform Architecture", reason="Topology unchanged")
    assert "`ack`" in ack_res["logEntry"]
    assert pm.doctor()["summary"]["wikiNeedsReview"] == 0


def test_five_layer_software_dataflow_karpathy_delta_lint_and_brief(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """End-to-end verification of all 5 Wiki layers + Karpathy Many-to-Many Delta Router + Brief + Lint."""
    repo = tmp_path / "app-repo"
    _init_git_repo(repo)

    vault = tmp_path / "sw-vault"
    init_vault(
        vault,
        name="WeBrand Studio",
        prefix="WER",
        locale="de",
        domain="Software Development",
        repo_dir=repo,
    )
    pm = VaultPM(vault)

    # German Software vault initializes Projekte.md, wiki/Log.md, wiki/Produkt.md (Layer 5), wiki/Features.md (Layer 4)
    assert (vault / "Projekte.md").is_file()
    assert (vault / "wiki" / "Produkt.md").is_file()
    assert (vault / "wiki" / "Features.md").is_file()
    assert (vault / "wiki" / "Log.md").is_file()

    # Seed Layer 2 Architecture, Layer 3 Module, and Layer 1 Code
    arch = create_wiki_page(pm, "architecture", "System-Topologie", summary="Docker Companion und macOS UXP Bridge")
    mod = create_wiki_page(
        pm,
        "module",
        "Media Pipeline",
        summary="Technischer Produktteil für Import, Audio-ML und Suche",
        code_paths=["src/db/**"],  # Even if set on module, git-drift must ONLY fire on Layer 1 `code`!
    )
    code_mech = create_wiki_page(
        pm,
        "code",
        "Audio Chunking",
        summary="600s Stage-1 Audio-Checkpointing",
        code_paths=["src/db/**"],
        parent_concept=arch["link"],
    )

    # Create full PM hierarchy: Release (Goal) -> Project -> Feature-Plan -> Tech-Spec -> 3 Tickets
    goal = pm.new("release", "Pilot v1.0", body="Erster produktiver Kunden-Meilenstein.")
    proj_done = pm.new(
        "project",
        "Langvideo-Engine",
        status="planned",
        areas=[mod["link"]],
        extra_fields={"release": goal["id"]},
        body="Zuverlässige 3h+ Verarbeitung ohne Timeout.",
    )
    proj_upcoming = pm.new(
        "project",
        "Podcast-Suite",
        status="planned",
        depends_on=[proj_done["id"]],
        body="Mehrkamera-Sync und Sprechererkennung.",
    )
    feat = pm.new("feature", "3h Import", parent=proj_done["id"], status="ready-for-development", areas=[mod["link"]])
    spec = pm.new("tech-spec", "Chunking Spec", parent=feat["id"], status="ready-for-development", areas=[mod["link"]])

    t1 = pm.new(
        "task",
        "Implement 600s chunk writer",
        parent=spec["id"],
        status="to-do",
        extra_fields={"fileOwnership": ["src/db/client.py"]},
    )
    t2 = pm.new("task", "Add 2s overlap dedup", parent=spec["id"], status="to-do")
    t3_trivial = pm.new("chore", "Fix typo in log message", parent=spec["id"], status="to-do")

    # READ-BACK CHANNEL (`obpm brief`): Ticket briefing pulls Code/Module wiki + Parent chain (Spec -> Feature -> Project -> Goal)
    assert cli_main(["--vault", str(vault), "brief", t1["key"], "--format", "markdown"]) == 0
    brief_md = capsys.readouterr().out
    assert "Audio Chunking" in brief_md  # Matched via fileOwnership <-> codePaths!
    assert "Media Pipeline" in brief_md
    assert "Langvideo-Engine" in brief_md
    assert "Pilot v1.0" in brief_md

    # Land a Git commit touching src/db/client.py + complete all 3 tickets
    (repo / "src" / "db" / "client.py").write_text("def connect():\n    return 'chunked-600s'\n", encoding="utf-8")
    _git(repo, "add", "src/db/client.py")
    _git(repo, "commit", "-m", "feat(audio): 600s chunk checkpointing")
    sha = _git(repo, "rev-parse", "HEAD")

    pm.complete(t1["key"], artifact=sha)
    pm.complete(t2["key"], artifact=sha)
    pm.complete(t3_trivial["key"], artifact=sha)

    # Verify Layer Isolation: ONLY Layer 1 `code` shows Git Code-Drift — Layer 3 `module` stays green!
    delta = build_wiki_delta(pm)
    drifted_links = [d["link"] for d in delta["deltas"]["driftedPages"]]
    assert code_mech["link"] in drifted_links
    assert mod["link"] not in drifted_links
    assert len(delta["deltas"]["unsyncedTickets"]) == 3

    # KARPATHY MANY-TO-MANY CURATION:
    # 1) Trivial ticket t3 -> ack without creating or editing any wiki page!
    assert (
        cli_main(
            [
                "--vault",
                str(vault),
                "wiki",
                "ack",
                "--from-ticket",
                t3_trivial["key"],
                "--reason",
                "Nur Tippfehler im Log",
            ]
        )
        == 0
    )
    capsys.readouterr()
    assert pm.get(t3_trivial["key"])["wikiSync"] == "not-needed"

    # 2) Merge BOTH substantive tickets (t1 + t2) into the SINGLE existing `code` page (no 1-ticket-1-module bloat!)
    assert (
        cli_main(
            [
                "--vault",
                str(vault),
                "wiki",
                "apply",
                "Audio Chunking",
                "--facts",
                "## Funktionsweise & Ablauf\n\n600s Chunks mit 2s Overlap für [[wiki/architecture/System-Topologie]].",
                "--from-ticket",
                t1["key"],
                "--from-ticket",
                t2["key"],
                "--reason",
                "600s Chunking + Overlap zusammengeführt",
            ]
        )
        == 0
    )
    capsys.readouterr()
    assert build_wiki_delta(pm)["deltas"]["unsyncedTickets"] == []

    # Complete Feature-Plan -> feeds Layer 3 `module`
    pm.update(feat["id"], status="completed")
    mod_ctx = build_wiki_context(pm, "Media Pipeline")
    assert any(pb["plan"]["id"] == feat["id"] for pb in mod_ctx["plans"])
    apply_wiki_update(
        pm,
        "Media Pipeline",
        "## Technische Bestandteile & Schnittstellen\n\nNutzt [[wiki/code/Audio Chunking]] für 3h-Importe.",
        from_plan=[feat["id"], spec["id"]],
        reason="3h Import Plan abgeschlossen",
    )

    # Complete Project 1 while Project 2 remains planned -> Layer 4 `Features.md` receives BOTH (Available + Upcoming!)
    pm.update(proj_done["id"], status="completed")
    feat_ctx = build_wiki_context(pm, "Features")
    ps = feat_ctx["targetPages"][0]["projectsSnapshot"]
    assert any(p["title"] == "Langvideo-Engine" for p in ps["completed"])
    assert any(p["title"] == "Podcast-Suite" for p in ps["planned"])
    apply_wiki_update(
        pm,
        "Features",
        "## Bereits verfügbar & In Umsetzung / Geplant\n\n- Live: [[projects/langvideo-engine]]\n- Geplant: [[projects/podcast-suite]]",
        from_plan=proj_done["id"],
        reason="Langvideo-Engine fertiggestellt",
    )

    # Ship Goal / Release -> Layer 5 `Produkt.md` receives ONLY achieved Goal truth!
    pm.update(goal["id"], status="shipped")
    prod_ctx = build_wiki_context(pm, "Produkt")
    achieved = prod_ctx["targetPages"][0]["achievedReleases"]
    assert len(achieved) == 1
    assert achieved[0]["title"] == "Pilot v1.0"
    apply_wiki_update(
        pm,
        "Produkt",
        "## Kernfähigkeiten\n\nVerifizierte 3h-Langvideo-Verarbeitung seit [[releases/pilot-v1-0]].",
        from_plan=goal["id"],
        reason="Milestone Pilot v1.0 ausgeliefert",
    )

    # Acknowledge architecture cascade -> entire vault & Karpathy graph lint are 100% green!
    ack_wiki_page(pm, "System-Topologie", reason="Architektur verifiziert")
    lint_res = lint_wiki(pm)
    assert lint_res["healthy"] is True, lint_res
    assert lint_res["orphanPages"] == []

    # Create an unlinked orphan code page -> `obpm wiki lint` flags it immediately
    create_wiki_page(pm, "code", "Unlinked Helper", summary="Nirgends verlinkter Baustein")
    lint_orphan = lint_wiki(pm)
    assert lint_orphan["healthy"] is False
    assert any(o["path"] == "wiki/code/Unlinked Helper.md" for o in lint_orphan["orphanPages"])

    # Central `wiki/Log.md` holds the complete chronological audit trail across all layers
    full_log = (vault / "wiki" / "Log.md").read_text(encoding="utf-8")
    for expected_token in ("`product`", "`feature`", "`module`", "`architecture`", "`code`", "`ack`"):
        assert expected_token in full_log


def test_git_commit_sensor_and_post_commit_hook_on_code_layer(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    repo = tmp_path / "hook-repo"
    init_sha = _init_git_repo(repo)

    vault = tmp_path / "hook-vault"
    init_vault(vault, name="Hook Brain", prefix="HKB", locale="de", repo_dir=repo)
    pm = VaultPM(vault)
    created = create_wiki_page(
        pm,
        "code",
        "DB Client",
        summary="Datenbank-Wrapper",
        code_paths=["src/db/**"],
    )
    assert created["verifiedCommit"] == init_sha

    home_path = vault / "wiki" / "Home.md"
    pm._refresh_views_safe()
    assert "🟢 Wiki-Autopilot aktuell" in home_path.read_text(encoding="utf-8")

    src_root = Path(__file__).resolve().parents[1] / "src"
    obpm_wrapper = tmp_path / "obpm-test-bin"
    obpm_wrapper.write_text(
        f"#!/usr/bin/env sh\nexport PYTHONPATH={shlex.quote(src_root.as_posix())}\nexec {shlex.quote(sys.executable)} -m obpm.cli \"$@\"\n",
        encoding="utf-8",
    )
    obpm_wrapper.chmod(0o755)

    res = install_post_commit_hook(repo, vault, obpm_bin=obpm_wrapper.as_posix())
    assert res["status"] == "installed"
    assert install_post_commit_hook(repo, vault, obpm_bin=obpm_wrapper.as_posix())["status"] == "updated"

    # 1. Commit outside codePaths -> quiet, Home.md remains green
    (repo / "README.md").write_text("# Unrelated change\n", encoding="utf-8")
    _git(repo, "add", "README.md")
    out_unrelated = subprocess.run(
        ["git", "-C", str(repo), "commit", "-m", "docs: unrelated"],
        capture_output=True,
        text=True,
        check=True,
    )
    assert "[obpm] Wiki-Drift" not in (out_unrelated.stdout + out_unrelated.stderr)
    assert "🟢 Wiki-Autopilot aktuell" in home_path.read_text(encoding="utf-8")

    # 2. Commit inside src/db/ -> git commit prints [obpm] drift notice & updates Home.md!
    (repo / "src" / "db" / "client.py").write_text("def connect():\n    return 'v3'\n", encoding="utf-8")
    _git(repo, "add", "src/db/client.py")
    out_drift = subprocess.run(
        ["git", "-C", str(repo), "commit", "-m", "fix(db): bugfix v3"],
        capture_output=True,
        text=True,
        check=True,
    )
    combined_drift = out_drift.stdout + out_drift.stderr
    assert "[obpm] Wiki-Drift erkannt" in combined_drift
    assert "DB Client" in combined_drift
    assert "wiki delta --format markdown" in combined_drift

    home_after = home_path.read_text(encoding="utf-8")
    assert "🔴 Code-Abweichung erkannt" in home_after
    assert "🔴 Code-Abweichung (1 Commits)" in home_after

    # CLI `wiki context` shows the diff and `wiki ack` resolves refactoring drift cleanly
    assert cli_main(["--vault", str(vault), "wiki", "context", "DB Client", "--format", "markdown"]) == 0
    assert "bugfix v3" in capsys.readouterr().out
    assert cli_main(["--vault", str(vault), "wiki", "ack", "DB Client", "--reason", "Internes Refactoring"]) == 0
    capsys.readouterr()
    assert pm.doctor()["healthy"] is True
