"""5-tier Karpathy Project Brain engine: layouts, delta routing, context assembly, central log, lint & apply."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import re
import shutil
from typing import TYPE_CHECKING, Any

import yaml

from .git_sensor import build_git_diff_context, detect_code_drift, get_head_commit, get_last_commit_info, resolve_repo_path
from .schema import LayoutBlockSpec, MarkdownLoader, WikiTypeSpec, parse_layout_blocks, split_note
from .vault import strip_link, utc_now, wiki_link, write_note_atomic, write_raw_atomic

if TYPE_CHECKING:
    from .engine import VaultPM

FACTS_START = "<!-- OBPM:WIKI-FACTS:START -->"
FACTS_END = "<!-- OBPM:WIKI-FACTS:END -->"
LOG_START = "<!-- OBPM:WIKI-LOG:START -->"
LOG_END = "<!-- OBPM:WIKI-LOG:END -->"
HUMAN_START = "<!-- OBPM:HUMAN-NOTES:START -->"
HUMAN_END = "<!-- OBPM:HUMAN-NOTES:END -->"
GLOBAL_LOG_START = "<!-- OBPM:GLOBAL-WIKI-LOG:START -->"
GLOBAL_LOG_END = "<!-- OBPM:GLOBAL-WIKI-LOG:END -->"

LAYOUT_COMMENT_RE = re.compile(r"<!--\s*OBPM:LAYOUT\s*\r?\n(.*?)\r?\n?\s*-->", re.S)
WIKILINK_RE = re.compile(r"\[\[([^#|\]]+)(?:[#|][^\]]*)?\]\]")
FENCED_CODE_RE = re.compile(r"```.*?```", re.S)
INLINE_CODE_RE = re.compile(r"`[^`\n]+`")

MAX_LOG_ENTRIES = 25
MAX_GLOBAL_LOG_ENTRIES = 250

BLOCK_CATALOG: dict[str, str] = {
    "hero": "`> [!hero] Short Title` followed by `> 2-sentence summary`",
    "mermaid": "Fenced ```` ```mermaid ```` diagram (`flowchart LR/TB`, `sequenceDiagram`, `stateDiagram-v2`, `erDiagram`)",
    "table": "Standard Markdown table (`| Col A | Col B |`)",
    "wiki-grid": "`> [!wiki-grid]` containing nested `> > [!info] Title` cards separated by `>`",
    "kpi-row": "`> [!kpi-row]` containing nested stat callouts (`> > [!info] Label` + value + `*subtext*`)",
    "callout-important": "`> [!important] Title` for non-negotiable invariants & hard rules",
    "callout-warning": "`> [!warning] Title` for pitfalls, limits, and rollback notes",
    "info-collapsible": "Collapsed `> [!info]- Title` for deep technical reference lists",
    "timeline": "`> [!timeline]` with nested milestone callouts",
    "checklist": "Markdown checklist (`- [ ]` / `- [x]`)",
    "prose": "Concise factual Markdown paragraphs or bullet points",
    "human-notes": "Protected `<!-- OBPM:HUMAN-NOTES:START/END -->` block (never modified by agents)",
    "board": "Embedded Obsidian Base `![[Boards/...base]]` in the page footer",
}


# ------------------------------------------------------------------
# Shared Wikilink Helpers
# ------------------------------------------------------------------


def extract_wikilink_targets(text: str) -> list[str]:
    """Extract normalized target paths from [[Wikilinks]], ignoring fenced and inline code."""
    stripped = FENCED_CODE_RE.sub("", text)
    stripped = INLINE_CODE_RE.sub("", stripped)
    targets: list[str] = []
    seen: set[str] = set()
    for match in WIKILINK_RE.finditer(stripped):
        raw_target = match.group(1).strip().rstrip("\\").strip()
        if not raw_target:
            continue
        if raw_target not in seen:
            seen.add(raw_target)
            targets.append(raw_target)
    return targets


def _wikilink_exists(vault_root: Path, target: str) -> bool:
    clean = target.strip().lstrip("/")
    if not clean:
        return True
    no_ext = clean.removesuffix(".md")
    if (
        (vault_root / f"{no_ext}.md").exists()
        or (vault_root / clean).exists()
        or (vault_root / f"{clean}.md").exists()
    ):
        return True
    # Obsidian basename fallback when target has no slash and resolves uniquely in vault
    if "/" not in no_ext:
        wanted = f"{no_ext}.md".casefold()
        for p in vault_root.rglob("*.md"):
            if p.name.casefold() == wanted and not any(part.startswith(".") for part in p.relative_to(vault_root).parts):
                return True
    return False


def find_broken_wikilinks(vault_root: Path, text: str) -> list[str]:
    """Return all [[Wikilink]] targets in `text` that do not resolve to an existing file in `vault_root`."""
    return [target for target in extract_wikilink_targets(text) if not _wikilink_exists(vault_root, target)]


# ------------------------------------------------------------------
# Central `wiki/Log.md`
# ------------------------------------------------------------------


def _default_global_log_markdown(pm: VaultPM) -> str:
    de = pm.schema.locale == "de"
    map_target = Path(pm.schema.paths.map_file).with_suffix("").as_posix()
    map_label = "🗺️ Projekte" if de else "🗺️ Projects"
    home_target = Path(pm.schema.paths.home_file).with_suffix("").as_posix()
    if de:
        return (
            "---\n"
            "cssclasses:\n"
            "  - pm-wiki\n"
            "---\n\n"
            f"# 📜 {pm.schema.name} · Wiki-Änderungsprotokoll\n\n"
            "> [!abstract] Navigation\n"
            f"> [[Start|🏠 Cockpit]] · [[{map_target}|{map_label}]] · [[{home_target}|🧠 Project Brain]] · **[[{Path(pm.schema.paths.log_file).with_suffix('').as_posix()}|📜 Wiki-Log]]** · [[Project|⚙️ Projekt-Setup]]\n\n"
            "> [!hero] Chronologisches Protokoll aller Wiki- & ADR-Änderungen\n"
            "> Jeder `obpm wiki new`-, `apply`-, `ack`- und `supersede`-Schritt wird hier automatisch protokolliert.\n\n"
            f"{GLOBAL_LOG_START}\n"
            "*Noch keine Einträge.*\n"
            f"{GLOBAL_LOG_END}\n"
        )
    return (
        "---\n"
        "cssclasses:\n"
        "  - pm-wiki\n"
        "---\n\n"
        f"# 📜 {pm.schema.name} · Wiki Change Log\n\n"
        "> [!abstract] Navigation\n"
        f"> [[Start|🏠 Cockpit]] · [[{map_target}|{map_label}]] · [[{home_target}|🧠 Project Brain]] · **[[{Path(pm.schema.paths.log_file).with_suffix('').as_posix()}|📜 Wiki Log]]** · [[Project|⚙️ Project Setup]]\n\n"
        "> [!hero] Chronological Audit Trail of Wiki & ADR Changes\n"
        "> Every `obpm wiki new`, `apply`, `ack`, and `supersede` action is automatically recorded here.\n\n"
        f"{GLOBAL_LOG_START}\n"
        "*No entries yet.*\n"
        f"{GLOBAL_LOG_END}\n"
    )


def ensure_wiki_log_file(pm: VaultPM, *, dry_run: bool = False) -> bool:
    """Ensure the central `wiki/Log.md` file exists; returns True if created."""
    if pm.schema.legacy_mode:
        return False
    rel = Path(pm.schema.paths.log_file)
    full = pm.vault / rel
    if full.is_file():
        return False
    if not dry_run:
        write_raw_atomic(pm.vault, rel, _default_global_log_markdown(pm))
    return True


def append_wiki_log(
    pm: VaultPM,
    *,
    action: str,
    wiki_type: str = "",
    target_link: str = "",
    source_label: str = "",
    reason: str = "",
    flagged: list[str] | tuple[str, ...] = (),
    stamp: str | None = None,
) -> str:
    """Prepend a structured single-line audit entry to the central `wiki/Log.md`."""
    ts = (stamp or utc_now())[:16].replace("T", " ")
    type_part = f" (`{wiki_type}`)" if wiki_type else ""
    parts = [f"{ts} · `{action}`{type_part}"]
    if target_link:
        parts.append(target_link)
    if source_label:
        parts.append(source_label)
    line = " · ".join(parts)
    if reason and reason.strip():
        line += f" — {reason.strip()}"
    if flagged:
        flagged_links = ", ".join(wiki_link(Path(f)) if not str(f).startswith("[[") else str(f) for f in flagged)
        line += f" *(flagged {flagged_links})*"
    entry = f"- {line}"

    if pm.schema.legacy_mode:
        return entry

    rel = Path(pm.schema.paths.log_file)
    full = pm.vault / rel
    raw = full.read_text(encoding="utf-8") if full.is_file() else _default_global_log_markdown(pm)

    pat = re.compile(rf"({re.escape(GLOBAL_LOG_START)}\r?\n)(.*?)(\r?\n{re.escape(GLOBAL_LOG_END)})", re.S)
    match = pat.search(raw)
    if match:
        existing_lines = [
            ln.strip()
            for ln in match.group(2).splitlines()
            if ln.strip() and not ln.strip().startswith("*Noch keine") and not ln.strip().startswith("*No entries")
        ]
        updated_lines = [entry, *existing_lines][:MAX_GLOBAL_LOG_ENTRIES]
        inner = "\n".join(updated_lines)
        updated = raw[: match.start()] + f"{match.group(1)}{inner}{match.group(3)}" + raw[match.end() :]
    else:
        updated = f"{raw.rstrip()}\n\n{GLOBAL_LOG_START}\n{entry}\n{GLOBAL_LOG_END}\n"

    write_raw_atomic(pm.vault, rel, updated)
    return entry


# ------------------------------------------------------------------
# Page Layouts (`<!-- OBPM:LAYOUT -->` + `wikiType.defaultLayout`)
# ------------------------------------------------------------------


def extract_page_layout_override(body: str) -> tuple[LayoutBlockSpec, ...] | None:
    """Parse an optional `<!-- OBPM:LAYOUT ... -->` YAML comment from a wiki page body."""
    match = LAYOUT_COMMENT_RE.search(body)
    if not match:
        return None
    parsed = yaml.load(match.group(1), Loader=MarkdownLoader)
    if parsed is None:
        return ()
    return parse_layout_blocks(parsed)


def resolve_layout_for_body(body: str, spec: WikiTypeSpec | None) -> tuple[str, tuple[LayoutBlockSpec, ...]]:
    """Return `('page' | 'wikiType' | 'none', layout_blocks)` for a wiki page."""
    override = extract_page_layout_override(body)
    if override is not None:
        return "page", override
    if spec and spec.default_layout:
        return "wikiType", spec.default_layout
    return "none", ()


def get_wiki_page_layout(pm: VaultPM, page_ref: str) -> dict[str, Any]:
    """Inspect the active Baustein layout of a wiki page."""
    area_link = pm.resolve_area(page_ref)
    rel = Path(f"{strip_link(area_link)}.md")
    raw = (pm.vault / rel).read_text(encoding="utf-8")
    fm, body = split_note(raw)
    wt = pm._infer_wiki_type(rel.as_posix(), fm) or str(fm.get("wikiType") or "area")
    spec = pm.schema.wiki_types.get(wt)
    source, blocks = resolve_layout_for_body(body, spec)
    used_types = list(dict.fromkeys(b.block for b in blocks))
    return {
        "path": rel.as_posix(),
        "link": area_link,
        "wikiType": wt,
        "layoutSource": source,
        "styleHint": spec.style_hint if spec else "",
        "blocks": [b.to_dict() for b in blocks],
        "blockSyntax": {bt: BLOCK_CATALOG[bt] for bt in used_types if bt in BLOCK_CATALOG},
    }


def _skeleton_from_layout(spec: WikiTypeSpec, title: str, *, locale: str) -> str:
    tbd = "*Noch nicht befüllt.*" if locale == "de" else "*TBD*"
    if spec.default_layout:
        parts: list[str] = []
        for blk in spec.default_layout:
            if blk.block in ("human-notes", "board"):
                continue
            if blk.block == "hero" and not blk.heading:
                hint = blk.purpose or title
                parts.append(f"> [!hero] {title}\n> {hint}")
            elif blk.heading:
                parts.append(f"## {blk.heading}\n\n{tbd}")
        if parts:
            return "\n\n".join(parts)
    if spec.sections:
        return "\n\n".join(f"## {sec}\n\n{tbd}" for sec in spec.sections)
    return "*Noch keine Fakten erfasst.*" if locale == "de" else "*No facts recorded yet.*"


# ------------------------------------------------------------------
# Protected Zones Parser & Renderer
# ------------------------------------------------------------------


@dataclass
class WikiZones:
    free_text: str
    facts: str
    between: str
    log: str
    after: str
    has_facts: bool
    has_log: bool


def _split_trailing_board_footer(body: str) -> tuple[str, str]:
    """Keep trailing board/human-notes footer below WIKI-FACTS when appending missing zones."""
    human_pat = re.compile(rf"(?:\r?\n*{re.escape(HUMAN_START)}[\s\S]*\Z)")
    h_match = human_pat.search(body)
    if h_match:
        return body[: h_match.start()], body[h_match.start() :]

    footer_patterns = [
        re.compile(r"(?:\r?\n---\r?\n+\s*##\s+Live-Stand[^\n]*\r?\n[\s\S]*!\[\[Boards/[^\]]+\]\]\s*)\Z"),
        re.compile(r"(?:\r?\n!\[\[Boards/[^\]]+\]\]\s*)\Z"),
    ]
    for pat in footer_patterns:
        match = pat.search(body)
        if match:
            head = body[: match.start()]
            tail = body[match.start() :]
            non_board_lines = [
                ln.strip()
                for ln in tail.splitlines()
                if ln.strip()
                and not ln.strip().startswith("---")
                and not ln.strip().startswith("#")
                and not ln.strip().startswith("![[Boards/")
            ]
            if not non_board_lines:
                return head, tail
    return body, ""


def parse_wiki_zones(body: str) -> WikiZones:
    """Parse free-text, WIKI-FACTS, and optional legacy WIKI-LOG while preserving outside text byte-for-byte."""
    facts_pat = re.compile(rf"{re.escape(FACTS_START)}\r?\n?(.*?)\r?\n?{re.escape(FACTS_END)}", re.S)
    log_pat = re.compile(rf"{re.escape(LOG_START)}\r?\n?(.*?)\r?\n?{re.escape(LOG_END)}", re.S)

    f_match = facts_pat.search(body)
    l_match = log_pat.search(body)

    if f_match and l_match and f_match.end() <= l_match.start():
        return WikiZones(
            free_text=body[: f_match.start()],
            facts=f_match.group(1).strip("\r\n"),
            between=body[f_match.end() : l_match.start()],
            log=l_match.group(1).strip("\r\n"),
            after=body[l_match.end() :],
            has_facts=True,
            has_log=True,
        )

    if f_match:
        after = body[f_match.end() :]
        return WikiZones(
            free_text=body[: f_match.start()],
            facts=f_match.group(1).strip("\r\n"),
            between="",
            log="",
            after=after if after else "\n",
            has_facts=True,
            has_log=False,
        )

    if l_match:
        return WikiZones(
            free_text=body[: l_match.start()],
            facts="",
            between="\n\n",
            log=l_match.group(1).strip("\r\n"),
            after=body[l_match.end() :],
            has_facts=False,
            has_log=True,
        )

    prose_head, footer = _split_trailing_board_footer(body)
    if prose_head and not prose_head.endswith("\n\n"):
        prose_head = prose_head.rstrip("\r\n") + "\n\n"
    elif not prose_head:
        prose_head = "\n"
    if footer:
        after = "\n\n" + footer.lstrip("\r\n") if footer.lstrip("\r\n").startswith("---") else (
            footer if footer.startswith("\n") else "\n" + footer
        )
    else:
        after = "\n"
    return WikiZones(
        free_text=prose_head,
        facts="",
        between="",
        log="",
        after=after,
        has_facts=False,
        has_log=False,
    )


def render_wiki_zones(zones: WikiZones) -> str:
    """Reassemble wiki Markdown body without injecting per-page WIKI-LOG blocks on modern pages."""
    facts_inner = f"\n{zones.facts.strip()}\n" if zones.facts.strip() else "\n"
    after = zones.after if zones.after else "\n"
    if zones.has_log:
        log_inner = f"\n{zones.log.strip()}\n" if zones.log.strip() else "\n"
        between = zones.between if zones.between else "\n\n"
        return (
            f"{zones.free_text}"
            f"{FACTS_START}{facts_inner}{FACTS_END}"
            f"{between}"
            f"{LOG_START}{log_inner}{LOG_END}"
            f"{after}"
        )
    return f"{zones.free_text}{FACTS_START}{facts_inner}{FACTS_END}{after}"


def replace_facts_section(existing_facts: str, section_heading: str, new_section_content: str) -> str:
    """Replace or append a single `## <section_heading>` block inside WIKI-FACTS."""
    wanted = section_heading.strip().lstrip("#").strip()
    if not wanted:
        raise ValueError("Section heading must be non-empty")

    content_clean = new_section_content.strip()
    first_line, *rest_lines = content_clean.splitlines() if content_clean else [""]
    if re.match(r"^##\s+", first_line) and first_line.lstrip("#").strip().casefold() == wanted.casefold():
        content_clean = "\n".join(rest_lines).strip()

    replacement_block = f"## {wanted}\n\n{content_clean}" if content_clean else f"## {wanted}"

    if not existing_facts.strip():
        return replacement_block

    heading_re = re.compile(r"(?m)^##\s+(.+?)\s*$")
    matches = list(heading_re.finditer(existing_facts))
    if not matches:
        return f"{existing_facts.strip()}\n\n{replacement_block}"

    for idx, match in enumerate(matches):
        if match.group(1).strip().casefold() == wanted.casefold():
            start = match.start()
            end = matches[idx + 1].start() if idx + 1 < len(matches) else len(existing_facts)
            before = existing_facts[:start].rstrip()
            after = existing_facts[end:].lstrip("\r\n")
            parts = [p for p in (before, replacement_block, after) if p]
            return "\n\n".join(parts)

    return f"{existing_facts.strip()}\n\n{replacement_block}"


def _prepend_log_entry(existing_log: str, entry_line: str) -> str:
    lines = [ln for ln in existing_log.splitlines() if ln.strip()]
    clean_entry = entry_line.strip()
    if not clean_entry.startswith("- "):
        clean_entry = f"- {clean_entry}"
    updated = [clean_entry, *lines]
    return "\n".join(updated[:MAX_LOG_ENTRIES])


# ------------------------------------------------------------------
# Singleton Structure & Gentle Self-Healing
# ------------------------------------------------------------------


def _infer_h1_icon(body: str) -> str | None:
    match = re.search(r"(?m)^#\s+(\S+)\s+\S", body)
    if not match:
        return None
    token = match.group(1).strip()
    if any(ord(ch) > 127 for ch in token):
        return token
    return None


def ensure_wiki_structure(pm: VaultPM, *, dry_run: bool = False) -> dict[str, Any]:
    """Ensure `wiki/Log.md` and any configured singleton wiki pages (e.g. Product.md, Features.md) exist."""
    if pm.schema.legacy_mode:
        return {"createdLog": False, "createdSingletons": []}

    created_log = ensure_wiki_log_file(pm, dry_run=dry_run)
    created_singletons: list[str] = []
    stamp = utc_now()

    for wname, spec in pm.schema.wiki_types.items():
        if not spec.singleton_file:
            continue
        rel = Path(spec.singleton_file)
        full = pm.vault / rel
        if full.is_file():
            continue
        created_singletons.append(rel.as_posix())
        if dry_run:
            continue
        title = rel.stem
        default_summary = (
            spec.style_hint.split(".")[0].strip() + "."
            if spec.style_hint
            else ("Zentrale Übersicht" if pm.schema.locale == "de" else "Core overview")
        )
        fields: dict[str, Any] = {
            "cssclasses": ["pm-wiki"],
            "wikiType": wname,
            "title": title,
            "icon": spec.icon,
            "summary": default_summary,
            "lastSynced": stamp,
        }
        skeleton = _skeleton_from_layout(spec, title, locale=pm.schema.locale)
        board_footer = f"\n\n![[{spec.embed_board}]]\n" if spec.embed_board else "\n"
        body = f"\n# {spec.icon} {title}\n\n{FACTS_START}\n{skeleton}\n{FACTS_END}{board_footer}"
        write_note_atomic(pm.vault, rel, fields, body)

    return {"createdLog": created_log, "createdSingletons": created_singletons}


def heal_wiki_pages(pm: VaultPM, *, dry_run: bool = False) -> dict[str, Any]:
    """Gently add missing metadata keys and WIKI-FACTS zone without touching existing prose."""
    areas = pm.wiki_areas()
    healed_files: list[str] = []

    def _apply() -> None:
        for area in areas:
            rel = Path(area["path"])
            full = pm.vault / rel
            if not full.is_file():
                continue
            raw = full.read_text(encoding="utf-8")
            fm, body = split_note(raw)
            new_fm = dict(fm)
            if "wikiType" not in new_fm:
                new_fm["wikiType"] = area.get("wikiType") or "area"
            if "title" not in new_fm:
                new_fm["title"] = rel.stem
            if "icon" not in new_fm:
                new_fm["icon"] = _infer_h1_icon(body) or area.get("icon") or "📄"

            zones = parse_wiki_zones(body)
            new_body = body if zones.has_facts else render_wiki_zones(zones)

            if new_fm != fm or new_body != body:
                healed_files.append(rel.as_posix())
                if not dry_run:
                    write_note_atomic(pm.vault, rel, new_fm, new_body, previous=raw)

    if dry_run:
        _apply()
    else:
        with pm.locked():
            _apply()

    return {"dryRun": dry_run, "healedFiles": healed_files, "count": len(healed_files)}


# ------------------------------------------------------------------
# Declarative Wiki Page Creation
# ------------------------------------------------------------------


def _sanitize_wiki_filename(title: str) -> str:
    clean = title.strip()
    if not clean or "\n" in clean:
        raise ValueError("Wiki page title must be a non-empty single line")
    clean = clean.replace("/", "-").replace("\\", "-").strip()
    if not clean or clean in (".", ".."):
        raise ValueError("Wiki page title produces an invalid filename")
    return clean


def create_wiki_page(
    pm: VaultPM,
    wiki_type: str,
    title: str,
    *,
    summary: str = "",
    icon: str | None = None,
    code_paths: list[str] | tuple[str, ...] = (),
    parent_concept: str | list[str] | None = None,
    folder: str | None = None,
    repo: str | Path | None = None,
) -> dict[str, Any]:
    """Create a new wiki page from a Project.md `wikiTypes` definition, log in wiki/Log.md, and refresh Home.md."""
    spec = pm.schema.get_wiki_type(wiki_type)
    filename = _sanitize_wiki_filename(title)
    if spec.singleton_file and not folder:
        rel_path = Path(spec.singleton_file)
    else:
        target_folder = (folder or spec.folder).strip("/") or pm.schema.paths.wiki
        rel_path = Path(target_folder) / f"{filename}.md"
    if (pm.vault / rel_path).exists():
        raise ValueError(f"Wiki page already exists: {rel_path.as_posix()}")

    chosen_icon = (icon or spec.icon).strip() or spec.icon
    clean_code_paths = [str(p).strip() for p in code_paths if str(p).strip()]

    resolved_parents: list[str] = []
    if parent_concept:
        raw_parents = [parent_concept] if isinstance(parent_concept, str) else list(parent_concept)
        for p_ref in raw_parents:
            if str(p_ref).strip():
                resolved_parents.append(pm.resolve_area(str(p_ref)))

    repo_path = resolve_repo_path(pm.vault, pm.schema.repo, repo)
    head = get_head_commit(repo_path) if repo_path else None
    stamp = utc_now()

    fields: dict[str, Any] = {
        "cssclasses": ["pm-wiki"],
        "wikiType": spec.name,
        "title": title.strip(),
        "icon": chosen_icon,
        "summary": summary.strip(),
    }
    if clean_code_paths:
        fields["codePaths"] = clean_code_paths
    if resolved_parents:
        fields["parentConcept"] = resolved_parents[0] if len(resolved_parents) == 1 else resolved_parents
    if head and "git-drift" in spec.triggers:
        fields["verifiedCommit"] = head[0]
    fields["lastSynced"] = stamp

    facts_skeleton = _skeleton_from_layout(spec, title.strip(), locale=pm.schema.locale)
    board_footer = f"\n\n![[{spec.embed_board}]]\n" if spec.embed_board else "\n"
    body = f"\n# {chosen_icon} {title.strip()}\n\n{FACTS_START}\n{facts_skeleton}\n{FACTS_END}{board_footer}"

    with pm.locked():
        write_note_atomic(pm.vault, rel_path, fields, body)
        append_wiki_log(
            pm,
            action="new",
            wiki_type=spec.name,
            target_link=wiki_link(rel_path),
            source_label=f"`{head[1]}`" if head else "",
            reason=summary.strip() or title.strip(),
            stamp=stamp,
        )

    pm._refresh_views_safe()
    return {
        "path": rel_path.as_posix(),
        "link": wiki_link(rel_path),
        "wikiType": spec.name,
        "title": title.strip(),
        "icon": chosen_icon,
        "summary": summary.strip(),
        "codePaths": clean_code_paths,
        "parentConcept": fields.get("parentConcept"),
        "verifiedCommit": fields.get("verifiedCommit"),
    }


# ------------------------------------------------------------------
# 5-Layer Context Bundle (`obpm wiki context`)
# ------------------------------------------------------------------


def _collect_descendant_tree(
    pm: VaultPM,
    plan_path: Path,
    plan_fields: dict[str, Any],
    plan_body: str,
    notes: list[tuple[Path, dict[str, Any], str, str]],
) -> dict[str, Any]:
    """Collect a container plan, nested sub-containers, and child items."""
    root_link = wiki_link(plan_path)
    root_plan_id = plan_fields.get("planId")

    containers: list[tuple[Path, dict[str, Any], str]] = [(plan_path, plan_fields, plan_body)]
    container_links: set[str] = {root_link}
    container_plan_ids: set[str] = {str(root_plan_id)} if root_plan_id else set()

    for _ in range(3):
        added = False
        for p, f, b, _ in notes:
            if f.get("archived") or pm.role_of(f) != "container":
                continue
            plink = wiki_link(p)
            if plink in container_links:
                continue
            if (
                f.get("parent") in container_links
                or (f.get("parentPlanId") and str(f.get("parentPlanId")) in container_plan_ids)
                or f.get("project") in container_links
                or f.get("release") in container_links
            ):
                containers.append((p, f, b))
                container_links.add(plink)
                if f.get("planId"):
                    container_plan_ids.add(str(f["planId"]))
                added = True
        if not added:
            break

    items: list[dict[str, Any]] = []
    ticket_commits: list[str] = []
    for p, f, b, _ in notes:
        if f.get("archived") or pm.role_of(f) != "item":
            continue
        if (
            f.get("parent") in container_links
            or (f.get("parentPlanId") and str(f.get("parentPlanId")) in container_plan_ids)
            or (f.get("project") in container_links)
            or (f.get("release") in container_links)
        ):
            artifact = f.get("landedCommit") or f.get("completedArtifact")
            if artifact and isinstance(artifact, str) and re.fullmatch(r"[0-9a-fA-F]{7,40}", artifact.strip()):
                ticket_commits.append(artifact.strip())
            items.append(
                {
                    "key": f.get("key") or p.stem,
                    "path": p.as_posix(),
                    "type": f.get("type"),
                    "title": f.get("title"),
                    "status": f.get("status"),
                    "stage": pm.stage_of(f),
                    "completedArtifact": f.get("completedArtifact"),
                    "landedCommit": f.get("landedCommit"),
                    "body": b.strip(),
                }
            )

    sub_containers = [
        {
            "id": f.get("id") or p.stem,
            "path": p.as_posix(),
            "type": f.get("type"),
            "title": f.get("title"),
            "status": f.get("status"),
            "stage": pm.stage_of(f),
            "body": b.strip(),
        }
        for p, f, b in containers[1:]
    ]

    return {
        "plan": {
            "id": plan_fields.get("id") or plan_fields.get("key") or plan_path.stem,
            "path": plan_path.as_posix(),
            "link": root_link,
            "type": plan_fields.get("type"),
            "title": plan_fields.get("title"),
            "status": plan_fields.get("status"),
            "stage": pm.stage_of(plan_fields),
            "wikiSync": plan_fields.get("wikiSync"),
            "areas": plan_fields.get("areas") or [],
            "body": plan_body.strip(),
        },
        "subContainers": sub_containers,
        "items": items,
        "ticketCommits": list(dict.fromkeys(ticket_commits)),
    }


def _decisions_index(
    pm: VaultPM,
    notes: list[tuple[Path, dict[str, Any], str, str]],
) -> tuple[dict[str, dict[str, Any]], list[dict[str, Any]]]:
    by_target: dict[str, dict[str, Any]] = {}
    all_decisions: list[dict[str, Any]] = []
    for p, f, b, _ in notes:
        if f.get("archived") or pm.role_of(f) != "decision":
            continue
        rec = {
            "path": p.as_posix(),
            "link": wiki_link(p),
            "key": f.get("key") or f.get("decisionId") or p.stem,
            "title": f.get("title") or p.stem,
            "status": f.get("status"),
            "stage": pm.stage_of(f),
            "areas": f.get("areas") or [],
            "supersedes": f.get("supersedes"),
            "supersededBy": f.get("supersededBy"),
            "supersededAt": f.get("supersededAt"),
            "body": b.strip(),
        }
        all_decisions.append(rec)
        by_target[p.with_suffix("").as_posix().casefold()] = rec
        by_target[p.as_posix().casefold()] = rec
    return by_target, all_decisions


def _open_inbox_notes(pm: VaultPM) -> list[dict[str, Any]]:
    inbox_dir = pm.vault / pm.schema.paths.inbox
    if not inbox_dir.is_dir():
        return []
    result: list[dict[str, Any]] = []
    for path in sorted(inbox_dir.rglob("*.md")):
        rel = path.relative_to(pm.vault)
        if any(part.startswith(".") or part == "_archive" for part in rel.parts):
            continue
        raw = path.read_text(encoding="utf-8")
        try:
            fm, body = split_note(raw)
        except Exception:
            fm, body = {}, raw
        result.append(
            {
                "path": rel.as_posix(),
                "title": str(fm.get("title") or path.stem),
                "body": body.strip(),
            }
        )
    return result


def _collect_projects_snapshot(pm: VaultPM, notes: list[tuple[Path, dict[str, Any], str, str]]) -> dict[str, list[dict[str, Any]]]:
    """Group all project containers into `completed`, `active`, and `planned` for Layer 4 (`Features.md`)."""
    grouped: dict[str, list[dict[str, Any]]] = {"completed": [], "active": [], "planned": []}
    for p, f, b, _ in notes:
        if f.get("archived"):
            continue
        spec = pm.schema.type_for_note(f)
        if not spec or spec.name != "project":
            continue
        stage = pm.stage_of(f)
        rec = {
            "id": f.get("id") or p.stem,
            "link": wiki_link(p),
            "title": f.get("title") or p.stem,
            "status": f.get("status"),
            "stage": stage,
            "progress": int(f.get("progress") or 0),
            "release": f.get("release"),
            "dependsOn": f.get("dependsOn") or [],
            "wikiSync": f.get("wikiSync"),
            "summary": b.strip()[:700],
        }
        if stage == "terminal":
            grouped["completed"].append(rec)
        elif stage in ("active", "review"):
            grouped["active"].append(rec)
        else:
            grouped["planned"].append(rec)
    return grouped


def _collect_achieved_releases(pm: VaultPM, notes: list[tuple[Path, dict[str, Any], str, str]]) -> list[dict[str, Any]]:
    """Collect achieved (`terminal`) release Goals and their completed projects for Layer 5 (`Product.md`)."""
    projects_by_release: dict[str, list[dict[str, Any]]] = {}
    for p, f, b, _ in notes:
        if f.get("archived") or pm.role_of(f) != "container":
            continue
        spec = pm.schema.type_for_note(f)
        if spec and spec.name == "project" and pm.stage_of(f) == "terminal":
            rel_ref = str(f.get("release") or f.get("parent") or "")
            if rel_ref:
                projects_by_release.setdefault(rel_ref, []).append(
                    {
                        "link": wiki_link(p),
                        "title": f.get("title") or p.stem,
                        "status": f.get("status"),
                        "summary": b.strip()[:500],
                    }
                )

    achieved: list[dict[str, Any]] = []
    for p, f, b, _ in notes:
        if f.get("archived"):
            continue
        spec = pm.schema.type_for_note(f)
        if not spec or spec.name != "release" or pm.stage_of(f) != "terminal":
            continue
        r_link = wiki_link(p)
        achieved.append(
            {
                "id": f.get("id") or p.stem,
                "link": r_link,
                "title": f.get("title") or p.stem,
                "status": f.get("status"),
                "wikiSync": f.get("wikiSync"),
                "summary": b.strip()[:700],
                "completedProjects": projects_by_release.get(r_link, []),
            }
        )
    return achieved


def _collect_child_wiki_facts(pm: VaultPM, target_link: str, areas: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Collect verified `WIKI-FACTS` & summaries of child/code pages feeding `architecture` or `module` pages."""
    children: list[dict[str, Any]] = []
    for area in areas:
        if area["link"] == target_link:
            continue
        parents = area.get("parentConcept")
        parent_list = [parents] if isinstance(parents, str) else list(parents or [])
        is_explicit_child = target_link in parent_list
        if not is_explicit_child:
            raw_child = (pm.vault / area["path"]).read_text(encoding="utf-8")
            linked_targets = {f"[[{t.removesuffix('.md')}]]" for t in extract_wikilink_targets(raw_child)}
            if target_link not in linked_targets:
                continue
        raw_child = (pm.vault / area["path"]).read_text(encoding="utf-8")
        _, child_body = split_note(raw_child)
        c_zones = parse_wiki_zones(child_body)
        children.append(
            {
                "link": area["link"],
                "path": area["path"],
                "name": area["name"],
                "wikiType": area.get("wikiType"),
                "summary": area.get("summary"),
                "verifiedCommit": area.get("verifiedCommit"),
                "facts": (c_zones.facts or child_body).strip()[:1800],
            }
        )
    return children


def _collect_relevant_tickets(
    pm: VaultPM,
    area_link: str,
    code_paths: list[str],
    last_synced: str | None,
    notes: list[tuple[Path, dict[str, Any], str, str]],
) -> tuple[list[dict[str, Any]], list[str]]:
    tickets: list[dict[str, Any]] = []
    commits: list[str] = []
    for p, f, b, _ in notes:
        if f.get("archived") or pm.role_of(f) != "item" or pm.stage_of(f) != "terminal":
            continue
        if f.get("wikiSync") in ("synced", "not-needed"):
            continue
        area_match = area_link in (f.get("areas") or [])
        fo_list = [str(x).strip() for x in (f.get("fileOwnership") or []) if str(x).strip()]
        code_match = False
        if fo_list and code_paths:
            for fo in fo_list:
                fo_p = fo.split("*")[0].rstrip("/")
                for cp in code_paths:
                    cp_p = cp.split("*")[0].rstrip("/")
                    if fo_p and cp_p and (fo.startswith(cp_p) or cp.startswith(fo_p)):
                        code_match = True
                        break
        recency_match = bool(not f.get("areas") and (not last_synced or str(f.get("updated") or "") >= str(last_synced)))
        if not (area_match or code_match or recency_match):
            continue
        artifact = f.get("landedCommit") or f.get("completedArtifact")
        if artifact and isinstance(artifact, str) and re.fullmatch(r"[0-9a-fA-F]{7,40}", artifact.strip()):
            commits.append(artifact.strip())
        tickets.append(
            {
                "key": f.get("key") or p.stem,
                "path": p.as_posix(),
                "type": f.get("type"),
                "title": f.get("title"),
                "status": f.get("status"),
                "artifact": artifact,
                "body": b.strip()[:700],
            }
        )
    return tickets[:25], list(dict.fromkeys(commits))


def build_wiki_context(
    pm: VaultPM,
    target: str,
    *,
    plan: str | None = None,
    repo: str | Path | None = None,
    max_diff_lines: int = 300,
) -> dict[str, Any]:
    """Bundle layer-appropriate data, layout blocks, and block syntax for updating a wiki page."""
    notes = pm.notes()
    decisions_by_target, all_decisions = _decisions_index(pm, notes)
    repo_path = resolve_repo_path(pm.vault, pm.schema.repo, repo)
    all_areas = pm.wiki_areas()
    area_meta_map = {a["link"]: a for a in all_areas}

    plan_bundles: list[dict[str, Any]] = []
    target_area_links: list[str] = []

    resolved_plan = None
    try:
        p_path, p_fields, p_body, _ = pm.find(target, notes)
        if pm.role_of(p_fields) == "container":
            resolved_plan = (p_path, p_fields, p_body)
    except ValueError:
        resolved_plan = None

    if resolved_plan is not None:
        p_path, p_fields, p_body = resolved_plan
        p_spec = pm.schema.type_for_note(p_fields)
        tree = _collect_descendant_tree(pm, p_path, p_fields, p_body, notes)
        plan_bundles.append(tree)
        target_area_links = [str(a) for a in (p_fields.get("areas") or [])]
        if not target_area_links and p_spec:
            if p_spec.name == "release":
                target_area_links = [a["link"] for a in all_areas if a.get("wikiType") == "product"]
            elif p_spec.name == "project":
                target_area_links = [a["link"] for a in all_areas if a.get("wikiType") == "feature"]
    else:
        area_link = pm.resolve_area(target)
        target_area_links = [area_link]
        if plan:
            p_path, p_fields, p_body, _ = pm.find(plan, notes)
            if pm.role_of(p_fields) != "container":
                raise ValueError(f"Plan '{plan}' must be a container note")
            plan_bundles.append(_collect_descendant_tree(pm, p_path, p_fields, p_body, notes))
        else:
            meta = area_meta_map.get(area_link)
            wspec = pm.schema.wiki_types.get((meta or {}).get("wikiType") or "")
            if not wspec or "plans" in wspec.context_sources:
                for p, f, b, _ in notes:
                    if f.get("archived") or pm.role_of(f) != "container":
                        continue
                    if area_link not in (f.get("areas") or []):
                        continue
                    if pm.stage_of(f) == "terminal" and f.get("wikiSync") == "pending":
                        plan_bundles.append(_collect_descendant_tree(pm, p, f, b, notes))

    plan_ticket_commits: list[str] = []
    for pb in plan_bundles:
        plan_ticket_commits.extend(pb["ticketCommits"])

    target_pages: list[dict[str, Any]] = []
    include_inbox = False

    for alink in target_area_links:
        meta = area_meta_map.get(alink)
        if not meta:
            continue
        rel = Path(meta["path"])
        raw = (pm.vault / rel).read_text(encoding="utf-8")
        fm, body = split_note(raw)
        zones = parse_wiki_zones(body)
        wiki_type_name = str(meta.get("wikiType") or fm.get("wikiType") or "area")
        wiki_spec = pm.schema.wiki_types.get(wiki_type_name)
        ctx_sources = set(wiki_spec.context_sources) if wiki_spec else {"plans", "git-diff", "tickets", "adrs", "inbox"}
        if "inbox" in ctx_sources:
            include_inbox = True

        layout_source, layout_blocks = resolve_layout_for_body(body, wiki_spec)
        expected_sections = list(wiki_spec.sections) if wiki_spec else []
        for blk in layout_blocks:
            if blk.heading and blk.block != "human-notes" and blk.heading not in expected_sections:
                expected_sections.append(blk.heading)
        used_block_types = list(dict.fromkeys(b.block for b in layout_blocks))
        block_syntax = {bt: BLOCK_CATALOG[bt] for bt in used_block_types if bt in BLOCK_CATALOG}

        superseded_warnings: list[dict[str, Any]] = []
        seen_warn: set[str] = set()
        for link_target in extract_wikilink_targets(body):
            dec = decisions_by_target.get(link_target.casefold())
            if dec and (dec.get("status") == "superseded" or dec.get("supersededBy")):
                if dec["path"] not in seen_warn:
                    seen_warn.add(dec["path"])
                    superseded_warnings.append(
                        {
                            "decision": dec["link"],
                            "key": dec["key"],
                            "title": dec["title"],
                            "supersededBy": dec.get("supersededBy"),
                            "supersededAt": dec.get("supersededAt"),
                        }
                    )

        area_decisions = [d for d in all_decisions if alink in (d.get("areas") or [])] if "adrs" in ctx_sources else []
        code_paths = [str(cp) for cp in (fm.get("codePaths") or []) if str(cp).strip()]

        tickets_ctx: list[dict[str, Any]] = []
        extra_commits: list[str] = []
        if "tickets" in ctx_sources:
            tickets_ctx, extra_commits = _collect_relevant_tickets(
                pm, alink, code_paths, fm.get("lastSynced"), notes
            )

        all_commits = list(dict.fromkeys([*plan_ticket_commits, *extra_commits]))
        git_ctx = (
            build_git_diff_context(
                repo_path,
                fm.get("verifiedCommit"),
                code_paths,
                all_commits,
                max_diff_lines=max_diff_lines,
            )
            if ("git-diff" in ctx_sources and repo_path and (code_paths or all_commits or fm.get("verifiedCommit")))
            else {"active": False}
        )

        child_facts = _collect_child_wiki_facts(pm, alink, all_areas) if "child-facts" in ctx_sources else []
        projects_snapshot = _collect_projects_snapshot(pm, notes) if "projects" in ctx_sources else None
        releases_snapshot = _collect_achieved_releases(pm, notes) if "releases" in ctx_sources else None
        module_summaries = (
            [
                {"link": a["link"], "name": a["name"], "summary": a.get("summary")}
                for a in all_areas
                if a.get("wikiType") == "module"
            ]
            if "module-summaries" in ctx_sources
            else []
        )

        target_pages.append(
            {
                "path": meta["path"],
                "link": alink,
                "title": meta["name"],
                "wikiType": wiki_type_name,
                "level": meta.get("level", 3),
                "summary": str(fm.get("summary") or ""),
                "styleHint": wiki_spec.style_hint if wiki_spec else "",
                "contextSources": sorted(ctx_sources),
                "layoutSource": layout_source,
                "layout": [b.to_dict() for b in layout_blocks],
                "blockSyntax": block_syntax,
                "codePaths": code_paths,
                "verifiedCommit": fm.get("verifiedCommit"),
                "parentConcept": fm.get("parentConcept"),
                "needsReview": bool(fm.get("needsReview", False)),
                "reviewReason": fm.get("reviewReason"),
                "hasZones": zones.has_facts,
                "expectedSections": expected_sections,
                "currentFacts": zones.facts,
                "supersededDecisionWarnings": superseded_warnings,
                "decisions": area_decisions,
                "tickets": tickets_ctx,
                "childFacts": child_facts,
                "projectsSnapshot": projects_snapshot,
                "achievedReleases": releases_snapshot,
                "moduleSummaries": module_summaries,
                "git": git_ctx,
            }
        )

    return {
        "target": target,
        "repo": repo_path.as_posix() if repo_path else None,
        "plans": plan_bundles,
        "targetPages": target_pages,
        "inboxNotes": _open_inbox_notes(pm) if (include_inbox or not target_pages) else [],
    }


def format_wiki_context_markdown(bundle: dict[str, Any]) -> str:
    """Render a layer-aware Markdown context bundle (including layout blueprint & block syntax) for AI agents."""
    lines = [f"# Wiki Update Context · `{bundle['target']}`"]
    if bundle.get("repo"):
        lines.append(f"Linked Git Repo: `{bundle['repo']}`")
    lines.append("")

    if bundle["plans"]:
        lines.append("## Completed / Target Plans")
        for pb in bundle["plans"]:
            p = pb["plan"]
            lines.append(f"### {p['link']} — {p['title']} (`{p['status']}` · wikiSync: `{p.get('wikiSync')}`)")
            if p.get("body"):
                lines.append(p["body"])
            if pb["subContainers"]:
                lines.append("\n#### Sub-Plans / Specs")
                for sc in pb["subContainers"]:
                    lines.append(f"- **{sc['type']}** `{sc['path']}` — {sc['title']} (`{sc['status']}`)")
                    if sc.get("body"):
                        lines.append(sc["body"])
            if pb["items"]:
                lines.append("\n#### Child Tasks & Outcomes")
                for item in pb["items"]:
                    art = item.get("landedCommit") or item.get("completedArtifact")
                    art_str = f" · artifact `{art}`" if art else ""
                    lines.append(f"- `{item['key']}` ({item['status']}{art_str}) — {item['title']}")
                    if item.get("body"):
                        lines.append(f"  > {item['body'].replace(chr(10), chr(10) + '  > ')}")
            lines.append("")

    if bundle["targetPages"]:
        lines.append("## Target Wiki Pages")
        for page in bundle["targetPages"]:
            lines.append(f"### {page['link']} (`{page['wikiType']}` · Level {page.get('level', 3)})")
            if page.get("styleHint"):
                lines.append(f"- **Style contract:** {page['styleHint']}")
            if page.get("layout"):
                lines.append(f"- **Page layout (`{page['layoutSource']}`):**")
                for blk in page["layout"]:
                    h_str = f" `## {blk['heading']}`" if blk.get("heading") else ""
                    f_str = f" *(from: {', '.join(blk['from'])})*" if blk.get("from") else ""
                    p_str = f" — {blk['purpose']}" if blk.get("purpose") else ""
                    lines.append(f"  - `[{blk['block']}]`{h_str}{p_str}{f_str}")
            if page.get("blockSyntax"):
                lines.append("- **Available CSS/Markdown block syntax:**")
                for bt, syn in page["blockSyntax"].items():
                    lines.append(f"  - `{bt}`: {syn}")
            if page["expectedSections"]:
                lines.append(f"- Expected sections: {', '.join(page['expectedSections'])}")
            if page["codePaths"]:
                lines.append(f"- Code paths: {', '.join(page['codePaths'])}")
            if page.get("verifiedCommit"):
                lines.append(f"- Last verified commit: `{page['verifiedCommit']}`")
            if page["supersededDecisionWarnings"]:
                lines.append("- **WARNING — Superseded ADR links on this page:**")
                for w in page["supersededDecisionWarnings"]:
                    succ = w.get("supersededBy") or "(no successor recorded)"
                    lines.append(
                        f"  - {w['decision']} ({w['title']}) was superseded at `{w.get('supersededAt')}` -> replace with **{succ}**"
                    )
            if page["decisions"]:
                lines.append("- Related decisions:")
                for d in page["decisions"]:
                    lines.append(f"  - {d['link']} (`{d['status']}`) — {d['title']}")

            lines.append("\n#### Current `WIKI-FACTS`")
            lines.append(page["currentFacts"] or "*Empty*")

            if page.get("childFacts"):
                lines.append("\n#### Verified Child / Backing Code Wiki Pages")
                for cf in page["childFacts"]:
                    ver = f" (`{cf['verifiedCommit'][:7]}`)" if cf.get("verifiedCommit") else ""
                    lines.append(f"- **{cf['link']}** (`{cf['wikiType']}`){ver} — {cf.get('summary') or ''}")
                    if cf.get("facts"):
                        lines.append(cf["facts"])

            if page.get("tickets"):
                lines.append("\n#### Unsynced Completed Tickets")
                for t in page["tickets"]:
                    art = f" · `{t['artifact']}`" if t.get("artifact") else ""
                    lines.append(f"- `{t['key']}` ({t['type']}{art}) — {t['title']}")
                    if t.get("body"):
                        lines.append(f"  > {t['body'].replace(chr(10), chr(10) + '  > ')}")

            if page.get("projectsSnapshot") is not None:
                ps = page["projectsSnapshot"]
                lines.append("\n#### Projects Snapshot (Layer 4 Features Roadmap)")
                for bucket, label in (
                    ("completed", "Available Today (Completed Projects)"),
                    ("active", "In Progress (Active / Review Projects)"),
                    ("planned", "Upcoming (Planned / Draft Projects)"),
                ):
                    if ps[bucket]:
                        lines.append(f"##### {label}")
                        for pr in ps[bucket]:
                            goal_str = f" · Goal: {pr['release']}" if pr.get("release") else ""
                            lines.append(f"- {pr['link']} — **{pr['title']}** (`{pr['status']}` · {pr['progress']}%{goal_str})")
                            if pr.get("summary"):
                                lines.append(f"  > {pr['summary'].replace(chr(10), chr(10) + '  > ')}")

            if page.get("achievedReleases") is not None:
                lines.append("\n#### Achieved Goals / Releases (Layer 5 Product Truth)")
                for rel_rec in page["achievedReleases"]:
                    lines.append(f"- {rel_rec['link']} — **{rel_rec['title']}** (`{rel_rec['status']}`)")
                    if rel_rec.get("summary"):
                        lines.append(f"  > {rel_rec['summary'].replace(chr(10), chr(10) + '  > ')}")
                    for cp in rel_rec.get("completedProjects") or []:
                        lines.append(f"  - Fulfilled Project: {cp['link']} — {cp['title']}")

            if page.get("moduleSummaries"):
                lines.append("\n#### Technical Product Modules")
                for ms in page["moduleSummaries"]:
                    lines.append(f"- {ms['link']} — {ms.get('summary') or ms['name']}")

            git = page.get("git") or {}
            if git.get("active"):
                lines.append(f"\n#### Git Changes (`{git.get('baseCommit') or 'start'}..{git.get('headShort')}`)")
                if git.get("commitsSinceVerified"):
                    for c in git["commitsSinceVerified"]:
                        lines.append(f"- `{c['sha']}` ({c['date']}) {c['subject']}")
                if git.get("diffStat"):
                    lines.append("```text\n" + git["diffStat"] + "\n```")
                if git.get("diff"):
                    lines.append("```diff\n" + git["diff"] + "\n```")
            lines.append("")
    else:
        lines.append("## Target Wiki Pages\n*No wiki areas linked yet.*\n")

    if bundle["inboxNotes"]:
        lines.append("## Open Inbox Notes")
        for note in bundle["inboxNotes"]:
            lines.append(f"### `{note['path']}` — {note['title']}")
            if note.get("body"):
                lines.append(note["body"])
            lines.append("")

    return "\n".join(lines).rstrip() + "\n"


# ------------------------------------------------------------------
# Karpathy Index-First Many-to-Many Delta Router & Graph Linter
# ------------------------------------------------------------------


def build_wiki_delta(pm: VaultPM, *, repo: str | Path | None = None) -> dict[str, Any]:
    """Build an Index-First overview of the entire 5-layer wiki plus all unprocessed project deltas."""
    from .views import compute_wiki_status

    notes = pm.notes()
    repo_path = resolve_repo_path(pm.vault, pm.schema.repo, repo)
    wiki_rows = compute_wiki_status(pm, repo=repo_path)
    wiki_rows_sorted = sorted(wiki_rows, key=lambda r: (-int(r.get("level", 3)), r["name"]))

    index_entries: list[dict[str, Any]] = []
    for row in wiki_rows_sorted:
        raw = (pm.vault / row["path"]).read_text(encoding="utf-8")
        out_links = extract_wikilink_targets(raw)
        index_entries.append(
            {
                "link": row["link"],
                "path": row["path"],
                "name": row["name"],
                "wikiType": row.get("wikiType"),
                "level": row.get("level", 3),
                "summary": row.get("summary") or "",
                "signal": row["signal"],
                "statusLabel": row["statusLabel"],
                "codePaths": row.get("codePaths") or [],
                "lineCount": row.get("lineCount", len(raw.splitlines())),
                "outgoingLinks": out_links,
            }
        )

    drifted_pages = [
        {
            "link": r["link"],
            "path": r["path"],
            "wikiType": r.get("wikiType"),
            "commitCount": (r.get("codeDrift") or {}).get("commitCount", 0),
            "files": (r.get("codeDrift") or {}).get("files", []),
        }
        for r in wiki_rows_sorted
        if (r.get("codeDrift") or {}).get("hasDrift")
    ]
    review_pages = [
        {
            "link": r["link"],
            "path": r["path"],
            "wikiType": r.get("wikiType"),
            "reviewReason": r.get("reviewReason"),
        }
        for r in wiki_rows_sorted
        if r.get("needsReview")
    ]

    pending_releases: list[dict[str, Any]] = []
    pending_projects: list[dict[str, Any]] = []
    pending_plans: list[dict[str, Any]] = []
    unsynced_tickets: list[dict[str, Any]] = []

    for p, f, _, _ in notes:
        if f.get("archived"):
            continue
        spec = pm.schema.type_for_note(f)
        role = pm.role_of(f)
        stage = pm.stage_of(f)
        tname = spec.name if spec else str(f.get("type") or "")

        if role == "container" and stage == "terminal" and f.get("wikiSync") == "pending":
            entry = {
                "id": f.get("id") or p.stem,
                "link": wiki_link(p),
                "path": p.as_posix(),
                "type": tname,
                "title": f.get("title") or p.stem,
                "areas": f.get("areas") or [],
            }
            if tname == "release":
                pending_releases.append(entry)
            elif tname == "project":
                pending_projects.append(entry)
            else:
                pending_plans.append(entry)
        elif role == "item" and stage == "terminal" and f.get("wikiSync") not in ("synced", "not-needed"):
            unsynced_tickets.append(
                {
                    "key": f.get("key") or p.stem,
                    "path": p.as_posix(),
                    "type": tname,
                    "title": f.get("title") or p.stem,
                    "areas": f.get("areas") or [],
                    "parent": f.get("parent"),
                    "artifact": f.get("landedCommit") or f.get("completedArtifact"),
                }
            )

    wiki_health = pm._wiki_health_findings(notes, repo=repo_path)
    inbox_notes = _open_inbox_notes(pm)

    return {
        "repo": repo_path.as_posix() if repo_path else None,
        "wikiIndex": index_entries,
        "deltas": {
            "driftedPages": drifted_pages,
            "needsReviewPages": review_pages,
            "pendingReleases": pending_releases,
            "pendingProjects": pending_projects,
            "pendingPlans": pending_plans,
            "unsyncedTickets": unsynced_tickets,
            "supersededDecisionRefs": wiki_health["wikiSupersededDecisions"],
            "inboxNotes": inbox_notes,
        },
        "summary": {
            "wikiPages": len(index_entries),
            "driftedPages": len(drifted_pages),
            "needsReviewPages": len(review_pages),
            "pendingReleases": len(pending_releases),
            "pendingProjects": len(pending_projects),
            "pendingPlans": len(pending_plans),
            "unsyncedTickets": len(unsynced_tickets),
            "inboxNotes": len(inbox_notes),
        },
    }


def format_wiki_delta_markdown(delta_bundle: dict[str, Any]) -> str:
    """Format the Karpathy Index-First Many-to-Many Delta overview as concise Markdown."""
    lines = [
        "# Karpathy Wiki Delta & Index Router",
        "",
        "> **Many-to-Many Curation Rule:** Tickets, commits, and plans are raw deltas — not 1:1 page templates.",
        "> - **Skip / Ack (`obpm wiki ack --from-ticket <KEY> --reason \"...\"`):** Trivial bugfixes, typos, or internal tweaks with zero architectural/mechanism value.",
        "> - **Merge (`obpm wiki apply \"<Existing Page>\" --from-ticket <K1> --from-ticket <K2>`):** Fold related tickets/plans into existing `code/` or `modules/` pages.",
        "> - **Create / Split (`obpm wiki new code|module ...`):** Only when a genuinely new standalone mechanism/subsystem emerges or an existing page grows too large.",
        "",
        "## 1. Current Wiki Index (Top-Down Pyramid)",
    ]
    if not delta_bundle["wikiIndex"]:
        lines.append("*No wiki pages exist yet.*")
    else:
        for entry in delta_bundle["wikiIndex"]:
            sum_txt = f" — {entry['summary']}" if entry["summary"] else ""
            lines.append(
                f"- {entry['statusLabel']} · {entry['link']} (`{entry['wikiType']}`, {entry['lineCount']} lines){sum_txt}"
            )

    d = delta_bundle["deltas"]
    lines.extend(["", "## 2. Unprocessed Deltas"])
    any_delta = False

    if d["driftedPages"]:
        any_delta = True
        lines.append("\n### Git Code Drift (`wiki/code/*`)")
        for dp in d["driftedPages"]:
            f_preview = ", ".join(f"`{f}`" for f in dp["files"][:4])
            lines.append(f"- {dp['link']}: **{dp['commitCount']} commit(s)** ({f_preview})")

    if d["needsReviewPages"]:
        any_delta = True
        lines.append("\n### Pages Flagged `needsReview` (Child Cascade)")
        for nr in d["needsReviewPages"]:
            lines.append(f"- {nr['link']} (`{nr['wikiType']}`) — {nr.get('reviewReason') or 'child updated'}")

    if d["pendingReleases"]:
        any_delta = True
        lines.append("\n### Achieved Goals / Releases -> Layer 5 `Product`")
        for rel in d["pendingReleases"]:
            lines.append(f"- `{rel['id']}` ({rel['link']}) — {rel['title']}")

    if d["pendingProjects"]:
        any_delta = True
        lines.append("\n### Completed Projects -> Layer 4 `Features`")
        for prj in d["pendingProjects"]:
            lines.append(f"- `{prj['id']}` ({prj['link']}) — {prj['title']}")

    if d["pendingPlans"]:
        any_delta = True
        lines.append("\n### Completed Plans -> Layer 3 `Modules` / Layer 1 `Code`")
        for pln in d["pendingPlans"]:
            areas_txt = f" -> {', '.join(pln['areas'])}" if pln["areas"] else ""
            lines.append(f"- `{pln['id']}` (`{pln['type']}`) — {pln['title']}{areas_txt}")

    if d["unsyncedTickets"]:
        any_delta = True
        lines.append("\n### Completed Unsynced Tickets (Route Many-to-Many: Ack or Merge)")
        for t in d["unsyncedTickets"][:30]:
            art = f" (`{t['artifact']}`)" if t.get("artifact") else ""
            lines.append(f"- `{t['key']}` (`{t['type']}`){art} — {t['title']}")

    if d["supersededDecisionRefs"]:
        any_delta = True
        lines.append("\n### Stale Superseded ADR Links")
        for sref in d["supersededDecisionRefs"]:
            lines.append(f"- `{sref['file']}` links {sref['decision']} -> replace with {sref.get('supersededBy')}")

    if d["inboxNotes"]:
        any_delta = True
        lines.append("\n### Open Inbox Notes")
        for note in d["inboxNotes"]:
            lines.append(f"- `{note['path']}` — {note['title']}")

    if not any_delta:
        lines.append("*All layers clean — zero open deltas.*")

    return "\n".join(lines).rstrip() + "\n"


def lint_wiki(
    pm: VaultPM,
    *,
    max_lines: int = 220,
    repo: str | Path | None = None,
) -> dict[str, Any]:
    """Karpathy graph-hygiene audit: orphan wiki nodes, oversized split candidates, missing summaries & broken links."""
    areas = pm.wiki_areas()
    notes = pm.notes()
    wiki_health = pm._wiki_health_findings(notes, repo=repo)

    incoming_links: dict[str, set[str]] = {a["link"]: set() for a in areas}
    link_lookup: dict[str, str] = {}
    for a in areas:
        no_ext = a["path"].removesuffix(".md")
        link_lookup[no_ext.casefold()] = a["link"]
        link_lookup[a["path"].casefold()] = a["link"]
        link_lookup[Path(a["path"]).stem.casefold()] = a["link"]

    broken_links: list[dict[str, str]] = []
    for a in areas:
        raw = (pm.vault / a["path"]).read_text(encoding="utf-8")
        for target in extract_wikilink_targets(raw):
            if not _wikilink_exists(pm.vault, target):
                broken_links.append({"file": a["path"], "target": target})
            resolved = link_lookup.get(target.removesuffix(".md").casefold())
            if resolved and resolved != a["link"]:
                incoming_links[resolved].add(a["link"])
        parents = a.get("parentConcept")
        for pref in ([parents] if isinstance(parents, str) else list(parents or [])):
            clean_p = strip_link(str(pref)).removesuffix(".md").casefold()
            resolved_p = link_lookup.get(clean_p)
            if resolved_p and resolved_p != a["link"]:
                # Parent concept and child know about each other in the graph
                incoming_links[a["link"]].add(resolved_p)
                incoming_links[resolved_p].add(a["link"])

    # Also count incoming `areas` references from active PM plans/projects
    for _, f, _, _ in notes:
        if f.get("archived"):
            continue
        for alink in f.get("areas") or []:
            if alink in incoming_links:
                incoming_links[alink].add("pm:areas")

    orphan_pages: list[dict[str, Any]] = []
    oversized_pages: list[dict[str, Any]] = []
    missing_summaries: list[dict[str, Any]] = []

    for a in areas:
        if a.get("graphRole") != "singleton" and len(areas) > 1 and not incoming_links.get(a["link"]):
            orphan_pages.append({"path": a["path"], "link": a["link"], "wikiType": a.get("wikiType")})
        if int(a.get("lineCount") or 0) > max_lines:
            oversized_pages.append(
                {
                    "path": a["path"],
                    "link": a["link"],
                    "wikiType": a.get("wikiType"),
                    "lineCount": a["lineCount"],
                    "maxLines": max_lines,
                }
            )
        if not (a.get("summary") or "").strip():
            missing_summaries.append({"path": a["path"], "link": a["link"], "wikiType": a.get("wikiType")})

    healthy = (
        not broken_links
        and not orphan_pages
        and not wiki_health["wikiSupersededDecisions"]
        and not wiki_health["wikiCodeDrift"]
    )
    return {
        "healthy": healthy,
        "summary": {
            "totalPages": len(areas),
            "orphanPages": len(orphan_pages),
            "oversizedPages": len(oversized_pages),
            "missingSummaries": len(missing_summaries),
            "brokenLinks": len(broken_links),
            "supersededDecisionRefs": len(wiki_health["wikiSupersededDecisions"]),
            "codeDrift": len(wiki_health["wikiCodeDrift"]),
        },
        "orphanPages": orphan_pages,
        "oversizedPages": oversized_pages,
        "missingSummaries": missing_summaries,
        "brokenLinks": broken_links,
        "supersededDecisionRefs": wiki_health["wikiSupersededDecisions"],
        "codeDrift": wiki_health["wikiCodeDrift"],
    }


# ------------------------------------------------------------------
# Safety-Braked Apply (`obpm wiki apply`) & No-Op Ack (`obpm wiki ack`)
# ------------------------------------------------------------------


def _normalize_ref_list(refs: str | list[str] | tuple[str, ...] | None) -> list[str]:
    if not refs:
        return []
    if isinstance(refs, str):
        return [refs.strip()] if refs.strip() else []
    return [str(r).strip() for r in refs if str(r).strip()]


def _mark_pm_notes_wiki_sync(
    pm: VaultPM,
    refs: list[str],
    *,
    state: str,
    stamp: str,
) -> tuple[list[str], list[str]]:
    """Mark referenced plans/projects/releases/tickets as `wikiSync = state` inside an active Vault lock."""
    if not refs:
        return [], []
    notes = pm.notes()
    synced_paths: list[str] = []
    labels: list[str] = []
    for ref in refs:
        p_path, p_fields, p_body, p_prev = pm.find(ref, notes)
        p_spec = pm.schema.type_for_note(p_fields)
        updated = dict(p_fields)
        if p_spec:
            updated["role"] = p_spec.role
            updated["stage"] = pm.stage_of(p_fields)
        updated["wikiSync"] = state
        if updated != p_fields:
            updated["updated"] = stamp
            write_note_atomic(pm.vault, p_path, updated, p_body, previous=p_prev)
        synced_paths.append(p_path.as_posix())
        note_id = p_fields.get("key") or p_fields.get("id") or p_path.stem
        labels.append(f"[[{p_path.with_suffix('').as_posix()}|{note_id}]]")
    return synced_paths, labels


def apply_wiki_update(
    pm: VaultPM,
    page: str,
    facts_markdown: str,
    *,
    section: str | None = None,
    from_plan: str | list[str] | tuple[str, ...] | None = None,
    from_tickets: str | list[str] | tuple[str, ...] | None = None,
    archive_inbox: list[str] | tuple[str, ...] = (),
    summary: str | None = None,
    allow_shrink: bool = False,
    allow_link_removal: bool = False,
    reason: str | None = None,
    repo: str | Path | None = None,
) -> dict[str, Any]:
    """Safely update WIKI-FACTS (or one section), record in central wiki/Log.md, and cascade review flags."""
    area_link = pm.resolve_area(page)
    target_rel = Path(f"{strip_link(area_link)}.md")
    target_abs = pm.vault / target_rel
    if not target_abs.is_file():
        raise FileNotFoundError(f"Wiki page not found: {target_rel.as_posix()}")

    raw = target_abs.read_text(encoding="utf-8")
    fm, body = split_note(raw)
    zones = parse_wiki_zones(body)

    if section:
        new_facts = replace_facts_section(zones.facts, section, facts_markdown)
    else:
        new_facts = facts_markdown.strip()

    # Safety Brake 1: No broken [[Wikilinks]]
    broken = find_broken_wikilinks(pm.vault, new_facts)
    if broken:
        raise ValueError(
            "Safety brake blocked save: broken [[Wikilink]](s) in updated WIKI-FACTS: "
            + ", ".join(broken)
        )

    # Safety Brake 2: Prevent silently dropping existing [[Wikilinks]]
    old_links = set(extract_wikilink_targets(zones.facts))
    new_links = set(extract_wikilink_targets(new_facts))
    dropped_links = sorted(old_links - new_links)
    if dropped_links and not allow_link_removal:
        raise ValueError(
            "Safety brake blocked save: existing [[Wikilink]](s) would be removed: "
            + ", ".join(dropped_links)
            + ". Pass --allow-link-removal if intentional (e.g. replacing a superseded ADR link)."
        )

    # Safety Brake 3: Prevent suspicious content shrinkage (>40% loss on non-trivial substantive facts)
    substantive_old = "\n".join(
        ln
        for ln in zones.facts.splitlines()
        if ln.strip()
        and ln.strip() not in ("*TBD*", "*Noch nicht befüllt.*", "*No facts recorded yet.*", "*Noch keine Fakten erfasst.*")
        and not ln.lstrip().startswith("## ")
    )
    old_len = len(substantive_old)
    new_len = len(new_facts.strip())
    if old_len >= 200 and new_len < int(old_len * 0.60) and not allow_shrink:
        drop_pct = round((1 - (new_len / old_len)) * 100)
        raise ValueError(
            f"Safety brake blocked save: WIKI-FACTS shrank by {drop_pct}% ({old_len} -> {new_len} chars). "
            "Pass --allow-shrink if intentionally pruning obsolete content."
        )

    repo_path = resolve_repo_path(pm.vault, pm.schema.repo, repo)
    head = get_head_commit(repo_path) if repo_path else None
    stamp = utc_now()
    date_str = stamp[:10]

    plan_refs = _normalize_ref_list(from_plan)
    ticket_refs = _normalize_ref_list(from_tickets)
    inferred_wt = pm._infer_wiki_type(target_rel.as_posix(), fm) or str(fm.get("wikiType") or "area")

    new_zones = WikiZones(
        free_text=zones.free_text,
        facts=new_facts,
        between=zones.between,
        log=_prepend_log_entry(zones.log, f"- {date_str} · {reason or 'Updated'}") if zones.has_log else "",
        after=zones.after,
        has_facts=True,
        has_log=zones.has_log,
    )
    new_body = render_wiki_zones(new_zones)

    new_fm = dict(fm)
    if "wikiType" not in new_fm:
        new_fm["wikiType"] = inferred_wt
    if "title" not in new_fm:
        new_fm["title"] = target_rel.stem
    if summary is not None:
        new_fm["summary"] = summary.strip()
    wspec = pm.schema.wiki_types.get(inferred_wt)
    if head and (wspec is None or "git-drift" in wspec.triggers or new_fm.get("codePaths")):
        new_fm["verifiedCommit"] = head[0]
    new_fm["lastSynced"] = stamp
    new_fm.pop("needsReview", None)
    new_fm.pop("reviewReason", None)

    synced_plan_paths: list[str] = []
    synced_ticket_paths: list[str] = []
    archived_inbox_paths: list[str] = []
    flagged_concepts: list[str] = []

    with pm.locked():
        # 1. Write target wiki page atomically (preserving free_text & HUMAN-NOTES byte-for-byte)
        write_note_atomic(pm.vault, target_rel, new_fm, new_body, previous=raw)

        # 2. Mark linked plans & tickets as wikiSync: synced
        p_paths, p_labels = _mark_pm_notes_wiki_sync(pm, plan_refs, state="synced", stamp=stamp)
        t_paths, t_labels = _mark_pm_notes_wiki_sync(pm, ticket_refs, state="synced", stamp=stamp)
        synced_plan_paths.extend(p_paths)
        synced_ticket_paths.extend(t_paths)

        # 3. Archive processed Inbox notes into Inbox/_archive/
        if archive_inbox:
            inbox_root = (pm.vault / pm.schema.paths.inbox).resolve()
            archive_dir = inbox_root / "_archive"
            for raw_inbox_ref in archive_inbox:
                candidate = Path(raw_inbox_ref)
                if not candidate.is_absolute():
                    if (pm.vault / candidate).is_file():
                        src = (pm.vault / candidate).resolve()
                    else:
                        src = (inbox_root / candidate).resolve()
                else:
                    src = candidate.resolve()
                try:
                    rel_to_inbox = src.relative_to(inbox_root)
                except ValueError as exc:
                    raise ValueError(f"Inbox note must reside inside '{pm.schema.paths.inbox}/': {raw_inbox_ref}") from exc
                if not src.is_file():
                    raise FileNotFoundError(f"Inbox note not found: {raw_inbox_ref}")
                archive_dir.mkdir(parents=True, exist_ok=True)
                dest = archive_dir / rel_to_inbox.name
                if dest.exists():
                    dest = archive_dir / f"{rel_to_inbox.stem}-{date_str}{rel_to_inbox.suffix}"
                shutil.move(str(src), str(dest))
                archived_inbox_paths.append(dest.relative_to(pm.vault).as_posix())

        # 4. Flag parent architecture/concept wiki pages for review
        raw_parents = new_fm.get("parentConcept")
        if raw_parents:
            parent_refs = [raw_parents] if isinstance(raw_parents, str) else list(raw_parents)
            for p_ref in parent_refs:
                if not str(p_ref).strip():
                    continue
                try:
                    parent_link = pm.resolve_area(str(p_ref))
                except ValueError:
                    continue
                parent_rel = Path(f"{strip_link(parent_link)}.md")
                if parent_rel == target_rel or not (pm.vault / parent_rel).is_file():
                    continue
                p_raw = (pm.vault / parent_rel).read_text(encoding="utf-8")
                pfm, pbody = split_note(p_raw)
                new_pfm = dict(pfm)
                new_pfm["needsReview"] = True
                new_pfm["reviewReason"] = f"Child page updated: {wiki_link(target_rel)}"
                new_pfm["updated"] = stamp
                write_note_atomic(pm.vault, parent_rel, new_pfm, pbody, previous=p_raw)
                flagged_concepts.append(parent_rel.as_posix())

        # 5. Record entry in central wiki/Log.md
        source_bits = [*p_labels, *t_labels]
        if section:
            source_bits.append(f"§{section.strip()}")
        if head:
            source_bits.append(f"`{head[1]}`")
        source_label = " · ".join(source_bits)
        log_entry = append_wiki_log(
            pm,
            action="update",
            wiki_type=inferred_wt,
            target_link=area_link,
            source_label=source_label,
            reason=reason or "",
            flagged=flagged_concepts,
            stamp=stamp,
        )

    pm._refresh_views_safe()
    return {
        "path": target_rel.as_posix(),
        "link": area_link,
        "wikiType": inferred_wt,
        "section": section,
        "verifiedCommit": new_fm.get("verifiedCommit"),
        "lastSynced": stamp,
        "logEntry": log_entry,
        "syncedPlan": synced_plan_paths[0] if len(synced_plan_paths) == 1 else (synced_plan_paths or None),
        "syncedPlans": synced_plan_paths,
        "syncedTickets": synced_ticket_paths,
        "archivedInbox": archived_inbox_paths,
        "flaggedConcepts": flagged_concepts,
    }


def ack_wiki_page(
    pm: VaultPM,
    page: str | None = None,
    *,
    reason: str = "",
    from_plan: str | list[str] | tuple[str, ...] | None = None,
    from_tickets: str | list[str] | tuple[str, ...] | None = None,
    repo: str | Path | None = None,
) -> dict[str, Any]:
    """Acknowledge code drift, review flags, or trivial tickets/plans without rewriting WIKI-FACTS."""
    plan_refs = _normalize_ref_list(from_plan)
    ticket_refs = _normalize_ref_list(from_tickets)
    if not page and not plan_refs and not ticket_refs:
        raise ValueError("Provide a wiki page and/or --from-ticket / --from-plan to acknowledge")

    repo_path = resolve_repo_path(pm.vault, pm.schema.repo, repo)
    head = get_head_commit(repo_path) if repo_path else None
    stamp = utc_now()

    area_link = ""
    target_rel_str: str | None = None
    inferred_wt = ""
    verified_commit: str | None = None

    with pm.locked():
        if page:
            area_link = pm.resolve_area(page)
            target_rel = Path(f"{strip_link(area_link)}.md")
            target_rel_str = target_rel.as_posix()
            raw = (pm.vault / target_rel).read_text(encoding="utf-8")
            fm, body = split_note(raw)
            inferred_wt = pm._infer_wiki_type(target_rel_str, fm) or str(fm.get("wikiType") or "area")
            new_fm = dict(fm)
            if head and (new_fm.get("codePaths") or inferred_wt == "code"):
                new_fm["verifiedCommit"] = head[0]
            new_fm["lastSynced"] = stamp
            new_fm.pop("needsReview", None)
            new_fm.pop("reviewReason", None)
            verified_commit = new_fm.get("verifiedCommit")
            write_note_atomic(pm.vault, target_rel, new_fm, body, previous=raw)

        sync_state = "synced" if page else "not-needed"
        p_paths, p_labels = _mark_pm_notes_wiki_sync(pm, plan_refs, state=sync_state, stamp=stamp)
        t_paths, t_labels = _mark_pm_notes_wiki_sync(pm, ticket_refs, state=sync_state, stamp=stamp)

        source_bits = [*p_labels, *t_labels]
        if head and page:
            source_bits.append(f"`{head[1]}`")
        log_entry = append_wiki_log(
            pm,
            action="ack",
            wiki_type=inferred_wt,
            target_link=area_link,
            source_label=" · ".join(source_bits),
            reason=reason or ("No wiki change required" if pm.schema.locale != "de" else "Keine Wiki-Änderung nötig"),
            stamp=stamp,
        )

    pm._refresh_views_safe()
    return {
        "page": target_rel_str,
        "link": area_link or None,
        "verifiedCommit": verified_commit,
        "acknowledgedPlans": p_paths,
        "acknowledgedTickets": t_paths,
        "logEntry": log_entry,
    }


# ------------------------------------------------------------------
# Commit-Triggered Wiki Autopilot (`obpm wiki on-commit`)
# ------------------------------------------------------------------


def handle_post_commit(pm: VaultPM, *, repo: str | Path | None = None) -> dict[str, Any]:
    """Detect code drift after a git commit/merge, auto-record unlogged drifted commits in wiki/Log.md, and refresh views."""
    from .views import compute_wiki_status, render_views

    repo_path = resolve_repo_path(pm.vault, pm.schema.repo, repo, pm.schema.repos)
    if repo_path is None:
        return {"active": False, "driftedPages": [], "loggedCommits": [], "changedViews": []}

    commit_info = get_last_commit_info(repo_path)
    statuses = compute_wiki_status(pm, repo=repo_path)
    drifted: list[dict[str, Any]] = []
    commit_order: list[str] = []
    commit_meta: dict[str, dict[str, Any]] = {}

    for s in statuses:
        if s["signal"] != "red":
            continue
        cd = s.get("codeDrift") or {}
        drifted.append(
            {
                "path": s["path"],
                "link": s["link"],
                "name": s["name"],
                "commitCount": cd.get("commitCount", 0),
                "files": cd.get("files", []),
            }
        )
        # git log returns newest-first; iterate reversed so oldest unlogged commit is logged first
        for c in reversed(cd.get("commits") or []):
            sha = str(c.get("sha") or "").strip()
            if not sha:
                continue
            if sha not in commit_meta:
                commit_order.append(sha)
                commit_meta[sha] = {"subject": str(c.get("subject") or "").strip(), "pages": []}
            if s["link"] not in commit_meta[sha]["pages"]:
                commit_meta[sha]["pages"].append(s["link"])

    logged_commits: list[str] = []
    if commit_order and not pm.schema.legacy_mode:
        log_rel = Path(pm.schema.paths.log_file)
        log_full = pm.vault / log_rel
        existing_log = log_full.read_text(encoding="utf-8") if log_full.is_file() else ""
        prefix_pat = re.compile(rf"\b({re.escape(pm.schema.prefix)}\.\d+)\b")
        with pm.locked():
            for sha in commit_order:
                if f"`commit`" in existing_log and f"`{sha}`" in existing_log:
                    continue
                meta = commit_meta[sha]
                subj = meta["subject"]
                src_parts: list[str] = []
                for tk in dict.fromkeys(prefix_pat.findall(subj)):
                    t_rel = Path(pm.schema.types["task"].folder if "task" in pm.schema.types else "tasks") / f"{tk}.md"
                    if (pm.vault / t_rel).is_file():
                        src_parts.append(f"[[{t_rel.with_suffix('').as_posix()}|{tk}]]")
                src_parts.append(f"`{sha}`")
                append_wiki_log(
                    pm,
                    action="commit",
                    wiki_type="git-drift",
                    source_label=" · ".join(src_parts),
                    reason=subj,
                    flagged=meta["pages"],
                )
                logged_commits.append(sha)

    views_res = render_views(pm, dry_run=False, repo=repo_path)
    return {
        "active": True,
        "repo": repo_path.as_posix(),
        "commit": commit_info,
        "driftedPages": drifted,
        "loggedCommits": logged_commits,
        "changedViews": views_res["changedFiles"],
    }


def format_post_commit_notice(result: dict[str, Any], vault_root: Path) -> str:
    """Format a compact terminal notice for git commit output when wiki drift is detected."""
    drifted = result.get("driftedPages") or []
    if not drifted:
        return ""
    commit = result.get("commit") or {}
    sha = commit.get("shortSha") or "HEAD"
    subject = commit.get("subject") or ""
    lines = [f"[obpm] Wiki-Drift erkannt nach Commit {sha} ({subject}):"]
    for page in drifted:
        files = page.get("files") or []
        f_str = ", ".join(files[:3]) + (f" (+{len(files) - 3})" if len(files) > 3 else "")
        detail = f" [{f_str}]" if f_str else ""
        lines.append(f"  - {page['name']} ({page['path']}): {page['commitCount']} Commit(s){detail}")
    lines.append(
        f'  -> Karpathy-Delta: obpm --vault "{vault_root.as_posix()}" wiki delta --format markdown'
    )
    return "\n".join(lines)
