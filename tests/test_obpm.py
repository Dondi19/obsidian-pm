"""Comprehensive tests for obpm: Base-Vault, custom domains, Software Dev, rollups, and CLI."""

from __future__ import annotations

import json
from pathlib import Path
import pytest

from obpm.cli import main as cli_main
from obpm.engine import VaultPM
from obpm.init_cmd import init_vault, list_domains
from obpm.vault import discover_vault
from obpm.views import render_views, sync_vault


def _add_wiki_area(vault: Path, name: str, icon: str = "📚") -> None:
    p = vault / "wiki" / f"{name}.md"
    p.write_text(
        f"---\nicon: {icon}\n---\n\n# {name}\n\nDurable notes for {name}.\n\n![[Boards/Linked.base]]\n",
        encoding="utf-8",
    )


def test_init_minimal_base_vault_en_and_de_are_healthy(tmp_path: Path) -> None:
    repo_dir = tmp_path / "code-repo"
    repo_dir.mkdir()

    vault_en = tmp_path / "vault-en"
    res_en = init_vault(vault_en, name="Alpha Project", prefix="ALP", locale="en", repo_dir=repo_dir)
    assert res_en["prefix"] == "ALP"
    assert (vault_en / "Project.md").is_file()
    assert (vault_en / "AGENTS.md").is_file()
    assert (vault_en / "Start.md").is_file()
    assert (vault_en / "Projects.md").is_file()
    assert (vault_en / "wiki" / "Log.md").is_file()
    assert (vault_en / ".obsidian" / "snippets" / "pm-cockpit.css").is_file()
    assert (vault_en / ".obsidian" / "appearance.json").is_file()
    assert (repo_dir / ".obpm-vault").is_file()

    # Discovery via .obpm-vault pointer from nested subdir inside code repo
    nested = repo_dir / "src" / "pkg"
    nested.mkdir(parents=True)
    assert discover_vault(cwd=nested) == vault_en.resolve()

    pm_en = VaultPM(vault_en)
    doc_en = pm_en.doctor()
    assert doc_en["healthy"] is True, doc_en

    # German localized vault
    vault_de = tmp_path / "vault-de"
    init_vault(vault_de, name="Beta Projekt", prefix="BET", locale="de")
    assert "Wartet auf mich" in (vault_de / "Start.md").read_text(encoding="utf-8")
    assert (vault_de / "Projekte.md").is_file()
    assert not (vault_de / "Projects.md").exists()
    assert (vault_de / "wiki" / "Log.md").is_file()
    pm_de = VaultPM(vault_de)
    assert pm_de.doctor()["healthy"] is True


def test_minimal_workflow_gates_dependencies_rollup_and_wiki_sync(tmp_path: Path) -> None:
    vault = tmp_path / "mini"
    init_vault(vault, name="Mini", prefix="MIN", locale="en")
    _add_wiki_area(vault, "Operations", icon="⚙️")

    pm = VaultPM(vault)
    plan = pm.new("plan", "Onboarding Flow", areas=["Operations"], priority="high")
    assert plan["status"] == "draft"
    assert plan["stage"] == "unstarted"
    assert plan["role"] == "container"

    t1 = pm.new("task", "Draft checklist", parent=plan["id"], status="to-do")
    t2 = pm.new("task", "Review with team", parent=plan["id"], status="to-do", depends_on=[t1["key"]])
    assert t1["key"] == "MIN.1"
    assert t2["key"] == "MIN.2"
    # Inherited areas from parent plan
    assert t1["areas"] == ["[[wiki/Operations]]"]

    # Gate 1: parent plan is still draft (unstarted), so nothing is ready
    assert pm.ready() == []
    assert any(w["reason"] == "gate1" for w in pm.waiting_on_human())

    # Human approves plan (Gate 1 passed)
    pm.update(plan["id"], status="ready")
    ready_keys = [r["key"] for r in pm.ready()]
    assert ready_keys == ["MIN.1"]  # MIN.2 is still blocked by dependsOn MIN.1

    # Complete MIN.1 using hyphenated alias MIN-1
    pm.complete("MIN-1", artifact="doc://checklist-v1")
    assert pm.get("MIN.1")["stage"] == "terminal"
    assert pm.get("MIN.1")["completedArtifact"] == "doc://checklist-v1"
    # Idempotency check on same artifact
    idem = pm.complete("MIN.1", artifact="doc://checklist-v1")
    assert idem["result"] == "already-completed"

    # Parent plan auto-moves from ready -> in-progress (50%) and MIN.2 unlocks
    p_mid = pm.get(plan["id"])
    assert p_mid["status"] == "in-progress"
    assert p_mid["progress"] == 50
    assert [r["key"] for r in pm.ready()] == ["MIN.2"]

    # Complete MIN.2 -> plan reaches 100% and moves to in-review (Gate 2)
    pm.complete("MIN.2")
    p_gate2 = pm.get(plan["id"])
    assert p_gate2["progress"] == 100
    assert p_gate2["status"] == "in-review"
    assert p_gate2["stage"] == "review"
    assert any(w["reason"] == "gate2" for w in pm.waiting_on_human())

    # Human accepts plan -> appears in wiki_queue
    pm.update(plan["id"], status="completed")
    assert len(pm.wiki_queue()) == 1
    pm.update(plan["id"], wiki_sync="synced")
    assert pm.wiki_queue() == []

    # Views were already auto-refreshed on new/update/complete
    rv = render_views(pm, dry_run=True)
    assert rv["changedFiles"] == []
    map_text = (vault / "Projects.md").read_text(encoding="utf-8")
    assert "Onboarding Flow" in map_text
    assert "⚙️ Operations" in map_text
    doc = pm.doctor()
    assert doc["healthy"] is True
    assert doc["summary"]["archiveCandidates"] >= 1


def test_start_hook_and_extended_doctor_audit(tmp_path: Path) -> None:
    vault = tmp_path / "hooks"
    init_vault(vault, name="Hook Test", prefix="HK", locale="en")
    pm = VaultPM(vault)

    # Create an orphan task (no parent, no area)
    orphan = pm.new("task", "Standalone task", status="to-do")
    started = pm.start(orphan["key"], session="agy:sess-42")
    assert started["status"] == "in-progress"
    assert started["stage"] == "active"
    assert started["agentPhase"] == "implementing"
    assert started["sessions"] == ["agy:sess-42"]

    doc1 = pm.doctor()
    assert doc1["summary"]["orphans"] == 1
    assert doc1["summary"]["activeInProgress"] == 1

    # Moving to review without an artifact surfaces in doctor
    pm.update(orphan["key"], status="in-review")
    doc2 = pm.doctor()
    assert doc2["summary"]["inReviewWithoutArtifact"] == 1

    # Completing with artifact clears inReviewWithoutArtifact and adds archiveCandidate
    pm.complete(orphan["key"], artifact="commit:abc123")
    doc3 = pm.doctor()
    assert doc3["summary"]["inReviewWithoutArtifact"] == 0
    assert doc3["summary"]["archiveCandidates"] == 1
    assert doc3["healthy"] is True


def test_custom_real_estate_domain_without_code_changes(tmp_path: Path) -> None:
    """Prove 100% schema adaptability with a non-software Real Estate Development Project.md."""
    domain_md = tmp_path / "Real Estate Development.md"
    domain_md.write_text(
        """---
name: "Placeholder"
prefix: "IMM"
startAt: 10
locale: "de"
domain: real-estate-development
---

# Real Estate Projekt-Regeln

## Schema

```yaml
types:
  objekt:
    role: container
    folder: objekte
    icon: "🏗️"
    gate1: true
    rollup: true
    wikiSync: true
    extraFields: [budget, parzelle]
    statuses:
      akquise: unstarted
      freigegeben: ready
      bau: active
      abnahme: review
      abgeschlossen: terminal

  gewerk:
    role: item
    folder: gewerke
    numbered: true
    icon: "🧱"
    extraFields: [budget, frist, ansprechpartner]
    statuses:
      entwurf: unstarted
      ausschreibung: ready
      in-ausfuehrung: active
      pruefung: review
      erledigt: terminal

  entscheidung:
    role: decision
    folder: wiki/decisions
    icon: "⚖️"
    statuses:
      offen: review
      beschlossen: terminal
      verworfen: terminal
```

## Regeln für Mensch & KI

- Keine Verträge oder Angebote > 10.000 EUR ohne Gate 2 freigeben.
""",
        encoding="utf-8",
    )

    vault = tmp_path / "mfh-nord"
    init_vault(vault, name="MFH Nordstraße", prefix="MFH", start_at=10, locale="de", domain_file=domain_md)
    _add_wiki_area(vault, "Genehmigungen", icon="📜")

    pm = VaultPM(vault)
    assert (vault / "objekte").is_dir()
    assert (vault / "gewerke").is_dir()

    obj = pm.new(
        "objekt",
        "Haus A Rohbau",
        areas=["Genehmigungen"],
        extra_fields={"budget": 450000, "parzelle": "Flurstück 42"},
    )
    assert obj["status"] == "akquise"
    assert obj["stage"] == "unstarted"
    assert obj["budget"] == 450000

    gw = pm.new(
        "gewerk",
        "Dachstuhl erstellen",
        parent=obj["id"],
        status="ausschreibung",
        extra_fields={"budget": 65000, "ansprechpartner": "Zimmerei Müller"},
    )
    assert gw["key"] == "MFH.10"
    assert pm.ready() == []  # Blocked by Gate 1 (objekt is still akquise)

    pm.update(obj["id"], status="freigegeben")
    assert [r["key"] for r in pm.ready()] == ["MFH.10"]

    pm.complete("MFH.10", artifact="protokoll://abnahme-dach.pdf")
    obj_after = pm.get(obj["id"])
    assert obj_after["progress"] == 100
    assert obj_after["status"] == "abnahme"
    assert obj_after["stage"] == "review"

    # Context includes custom rules prose and live state
    md_ctx = pm.format_context_markdown()
    assert "Keine Verträge oder Angebote > 10.000 EUR" in md_ctx
    assert "Haus A Rohbau" in md_ctx
    assert "gewerk" in md_ctx

    assert pm.doctor(fix=True)["healthy"] is True


def test_software_development_domain_cascading_rollup_and_gate2(tmp_path: Path) -> None:
    from obpm.wiki import create_wiki_page

    domains = list_domains()
    assert any(d["slug"] == "software-development" for d in domains)

    vault = tmp_path / "soft-vault"
    init_vault(vault, name="WeBrand Next", prefix="WBN", locale="en", domain="Software Development")
    pm = VaultPM(vault)

    # Singletons (Layer 4 Features.md & Layer 5 Product.md) + central Log.md exist out-of-the-box
    assert (vault / "wiki" / "Product.md").is_file()
    assert (vault / "wiki" / "Features.md").is_file()
    assert (vault / "wiki" / "Log.md").is_file()
    assert (vault / "Projects.md").is_file()

    create_wiki_page(pm, "module", "Core Engine", summary="Search & vector indexing subsystem")

    # Non-wiki dashboard files inside wiki/ (e.g. legacy department views) are ignored by strict discovery
    (vault / "wiki" / "Abteilungen").mkdir(parents=True)
    (vault / "wiki" / "Abteilungen" / "Product.md").write_text("# Department View\n", encoding="utf-8")
    discovered_paths = {a["path"] for a in pm.wiki_areas()}
    assert "wiki/Abteilungen/Product.md" not in discovered_paths
    assert "wiki/modules/Core Engine.md" in discovered_paths

    goal = pm.new("release", "v1.1 Milestone", status="planned")
    proj = pm.new(
        "project",
        "Search v2",
        status="planned",
        areas=["Core Engine"],
        extra_fields={"release": goal["id"]},
    )
    proj2 = pm.new(
        "project",
        "Voice Control",
        status="planned",
        depends_on=[proj["id"]],
        extra_fields={"release": goal["id"]},
    )
    feat = pm.new("feature", "Semantic Search", parent=proj["id"], status="ready-for-development")
    spec = pm.new("tech-spec", "Vector Index Spec", parent=feat["id"], status="ready-for-development")
    t1 = pm.new(
        "task",
        "Add pgvector migration",
        parent=spec["id"],
        status="to-do",
        extra_fields={"fileOwnership": ["src/db/mig.sql"], "requireGate2": True},
    )
    t2 = pm.new("task", "Add search endpoint", parent=spec["id"], status="to-do")

    # High-risk task holds in in-review on complete
    c1 = pm.complete(t1["key"], artifact="abc1234")
    assert c1["result"] == "in-review"
    assert pm.get(t1["key"])["landedCommit"] == "abc1234"
    assert any(w["reason"] == "gate2-high-risk" for w in pm.waiting_on_human())

    # Standard task auto-completes -> Goal/Release auto-activates from planned -> active!
    c2 = pm.complete(t2["key"], artifact="def5678")
    assert c2["result"] == "done"
    assert pm.get(spec["id"])["progress"] == 50
    assert pm.get(goal["id"])["status"] == "active"
    assert pm.get(goal["id"])["progress"] == 25  # Search v2 is at 50%, Voice Control at 0% -> Goal at 25%

    # Human signs off high-risk task -> Tech-Spec auto-completes (autoCompleteWithParent=True)
    # -> Feature Plan moves to in-review (Feature-Level Gate 2)!
    pm.update(t1["key"], status="done")
    assert pm.get(spec["id"])["status"] == "completed"
    assert pm.get(spec["id"])["progress"] == 100
    assert pm.get(feat["id"])["status"] == "in-review"
    assert pm.get(feat["id"])["progress"] == 100

    # Human accepts Feature Plan -> Project 1 rolls up to in-review (100%), Goal reaches 50%
    pm.update(feat["id"], status="completed")
    assert pm.get(proj["id"])["status"] == "in-review"
    assert pm.get(proj["id"])["progress"] == 100
    assert pm.get(goal["id"])["progress"] == 50

    # Complete Project 1 & Project 2 -> Goal/Release rolls up to ready-to-ship (100% review)!
    pm.update(proj["id"], status="completed")
    t_voice = pm.new("task", "Push-to-talk shortcut", parent=proj2["id"], status="to-do")
    pm.complete(t_voice["key"], artifact="999aaaa")
    pm.update(proj2["id"], status="completed")
    goal_after = pm.get(goal["id"])
    assert goal_after["progress"] == 100
    assert goal_after["status"] == "ready-to-ship"
    assert goal_after["stage"] == "review"

    # Strategic Projects.md Mermaid diagram maps Projects -> Goal without cluttering Tech-Specs
    projects_map = (vault / "Projects.md").read_text(encoding="utf-8")
    assert "Search v2" in projects_map
    assert "Voice Control" in projects_map
    assert "v1.1 Milestone" in projects_map
    assert "Vector Index Spec" not in projects_map
    assert "==>" in projects_map  # Project dependency edge
    assert "-->" in projects_map  # Project -> Goal edge


def test_parent_cycle_detection_and_cli_commands(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    vault = tmp_path / "cli-vault"
    assert cli_main(["init", str(vault), "--name", "CLI Test", "--prefix", "CLI"]) == 0
    capsys.readouterr()

    assert cli_main(["--vault", str(vault), "new", "plan", "Plan A", "--field", "owner=Daniel"]) == 0
    plan_a = json.loads(capsys.readouterr().out)
    assert plan_a["owner"] == "Daniel"

    assert cli_main(["--vault", str(vault), "new", "plan", "Plan B", "--parent", plan_a["id"]]) == 0
    plan_b = json.loads(capsys.readouterr().out)

    # Attempting to make Plan A a child of Plan B must fail with exit code 2
    assert cli_main(["--vault", str(vault), "update", plan_a["id"], "--parent", plan_b["id"]]) == 2
    err = capsys.readouterr().err
    assert "cycle" in err.lower()

    # Unset custom field via CLI
    assert cli_main(["--vault", str(vault), "update", plan_a["id"], "--unset-field", "owner"]) == 0
    updated_a = json.loads(capsys.readouterr().out)
    assert "owner" not in updated_a

    # Context markdown output
    assert cli_main(["--vault", str(vault), "context", "--format", "markdown"]) == 0
    md = capsys.readouterr().out
    assert "# CLI Test" in md
    assert "## Configured Types & Statuses" in md


def test_legacy_webrand_json_vault_compatibility(tmp_path: Path) -> None:
    """Verify read/write compatibility with legacy Tools/project.json vaults."""
    legacy = tmp_path / "legacy-vault"
    (legacy / "Tools").mkdir(parents=True)
    (legacy / "Tools" / "project.json").write_text(
        json.dumps({"name": "Legacy PM", "prefix": "LEG", "startAt": 100}),
        encoding="utf-8",
    )
    (legacy / "tracker").mkdir()
    (legacy / "tracker" / "LEG.100.md").write_text(
        "---\ntype: task\nkey: LEG.100\nid: LEG.100\ntitle: Legacy task\nstatus: to-do\npriority: high\narchived: false\n---\n\n# Legacy task\n",
        encoding="utf-8",
    )

    pm = VaultPM(legacy)
    assert pm.schema.legacy_mode is True
    assert [r["key"] for r in pm.ready()] == ["LEG.100"]

    t_new = pm.new("task", "Follow-up", status="to-do")
    assert t_new["key"] == "LEG.101"
    assert sync_vault(pm)["shadowFieldsUpdated"] >= 1


def test_install_skills_creates_symlinks(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from obpm import init_cmd

    fake_hosts = {
        "agents": tmp_path / "agents" / "skills",
        "codex": tmp_path / "codex" / "skills",
        "claude": tmp_path / "claude" / "skills",
    }
    monkeypatch.setattr(init_cmd, "HOST_SKILL_DIRS", fake_hosts)

    res = init_cmd.install_skills(hosts=["all"], mode="symlink")
    assert len(res["targets"]) == 3
    for host, root in fake_hosts.items():
        skill_md = root / "obsidian-pm" / "SKILL.md"
        assert skill_md.is_file(), f"Missing SKILL.md for {host}"
        assert "Mode 2: Setting Up a New Project Vault" in skill_md.read_text(encoding="utf-8")
        assert "Mode 3: Vault Cleanup & Hygiene Routine" in skill_md.read_text(encoding="utf-8")


def test_silent_self_heal_on_manual_obsidian_edit_and_stray_file_guard(tmp_path: Path) -> None:
    vault = tmp_path / "selfheal"
    init_vault(vault, name="Self Heal", prefix="SH", locale="en")
    pm = VaultPM(vault)

    plan = pm.new("plan", "Manual Click Test", status="ready")
    t1 = pm.new("task", "Only task", parent=plan["id"], status="to-do")

    # Simulate human manually editing status in Obsidian UI (without updating stage or parent progress!)
    task_file = vault / t1["path"]
    raw = task_file.read_text(encoding="utf-8")
    assert "status: to-do" in raw
    task_file.write_text(raw.replace("status: to-do", "status: done"), encoding="utf-8")

    # Calling context() silently self-heals t1's stage AND rolls up parent plan to 100% / in-review!
    ctx = pm.context()
    assert pm.get(t1["key"])["stage"] == "terminal"
    healed_plan = pm.get(plan["id"])
    assert healed_plan["progress"] == 100
    assert healed_plan["status"] == "in-review"
    assert any(w["reason"] == "gate2" for w in ctx["waitingOnHuman"])

    # Second context() call does 0 healing work when already clean
    assert pm._self_heal_if_needed() == 0

    # Stray root file + Untitled file + invalid status inside tracker/ are caught by doctor
    (vault / "RandomRootNote.md").write_text("# Oops\n", encoding="utf-8")
    (vault / "Inbox" / "Unbenannt 1.base").write_text("views: []\n", encoding="utf-8")
    (vault / "tracker" / "broken.md").write_text("---\ntype: task\nstatus: non-existent\n---\n", encoding="utf-8")

    doc = pm.doctor()
    assert doc["healthy"] is False
    assert "RandomRootNote.md" in doc["strayRootItems"]
    assert "Inbox/Unbenannt 1.base" in doc["untitledFiles"]
    assert len(doc["invalidNotes"]) == 1


