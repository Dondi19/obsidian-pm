"""Data-driven auto-rendered views (KPI cards + Mermaid map) and vault sync."""

from __future__ import annotations

from pathlib import Path
import re
from typing import TYPE_CHECKING, Any

from .vault import wiki_link, write_raw_atomic

if TYPE_CHECKING:
    from .engine import VaultPM


def _progress_bar(pct: int) -> str:
    filled = min(5, max(0, int(pct or 0) // 20))
    return f"{'🟩' * filled}{'⬜' * (5 - filled)} {int(pct or 0)} %"


def _replace_marker_block(text: str, marker_name: str, replacement: str) -> tuple[str, bool]:
    pattern = re.compile(
        rf"(<!-- {re.escape(marker_name)}:START -->\r?\n).*?(\r?\n<!-- {re.escape(marker_name)}:END -->)",
        re.S,
    )
    if not pattern.search(text):
        return text, False
    updated = pattern.sub(lambda m: f"{m.group(1)}{replacement.rstrip()}{m.group(2)}", text, count=1)
    return updated, updated != text


def _build_kpi_block(pm: VaultPM) -> str:
    notes = pm.notes()
    active = [(p, f) for p, f, _, _ in notes if not f.get("archived")]
    containers = [(p, f) for p, f in active if pm.role_of(f) == "container"]
    active_containers = [(p, f) for p, f in containers if pm.stage_of(f) in ("ready", "active", "review")]
    waiting = pm.waiting_on_human(notes)
    ready_items = pm.ready()
    active_items = [(p, f) for p, f in active if pm.role_of(f) == "item" and pm.stage_of(f) == "active"]
    decisions = [(p, f) for p, f in active if pm.role_of(f) == "decision"]
    areas = pm.wiki_areas()

    de = pm.schema.locale == "de"
    top_containers = sorted(active_containers, key=lambda item: int(item[1].get("progress") or 0), reverse=True)
    top_sub = (
        " · ".join(f"{f.get('title')} {int(f.get('progress') or 0)} %" for _, f in top_containers[:2])
        or ("Noch keine aktiven Vorhaben" if de else "No active plans yet")
    )

    if pm.schema.canvas:
        card4_title = "🗺️ Canvas" if de else "🗺️ Canvas"
        card4_main = f"[[{pm.schema.canvas}|{'Canvas öffnen' if de else 'Open Canvas'}]]"
        card4_sub = f"*{len(areas)} {'Wiki-Bereiche' if de else 'wiki areas'} · {len(decisions)} {'Entscheidungen' if de else 'decisions'}*"
    else:
        card4_title = "🧠 Project Brain"
        card4_main = f"{len(areas)} {'Bereiche' if de else 'Areas'} · {len(decisions)} {'ADRs' if de else 'Decisions'}"
        card4_sub = f"*{len(pm.wiki_queue())} {'Wiki-Sync offen' if de else 'wiki-sync pending'}*"

    return "\n".join(
        [
            "> [!kpi-row]",
            f"> > [!info] {'📁 Aktive Vorhaben' if de else '📁 Active Plans'}",
            f"> > {len(active_containers)} / {len(containers)}",
            f"> > *{top_sub}*",
            ">",
            f"> > [!warning] {'🎯 Wartet auf Mensch' if de else '🎯 Waiting on Human'}",
            f"> > {len(waiting)} {'offen' if de else 'open'}",
            f"> > *{'Gate 1 · Gate 2 · Entscheidungen' if de else 'Gate 1 · Gate 2 · Decisions'}*",
            ">",
            f"> > [!tip] {'⚡ Ausführbare Arbeit' if de else '⚡ Actionable Work'}",
            f"> > {len(ready_items)} {'bereit' if de else 'ready'} · {len(active_items)} {'aktiv' if de else 'active'}",
            f"> > *{'Abhängigkeiten & Gate 1 geprüft' if de else 'Dependencies & Gate 1 verified'}*",
            ">",
            f"> > [!example] {card4_title}",
            f"> > {card4_main}",
            f"> > {card4_sub}",
        ]
    )


def _build_mermaid_map(pm: VaultPM) -> str:
    notes = pm.notes()
    containers = [
        (p, f)
        for p, f, _, _ in notes
        if not f.get("archived") and pm.role_of(f) == "container"
    ]
    areas = pm.wiki_areas()
    area_meta = {a["link"]: a for a in areas}

    de = pm.schema.locale == "de"
    lines = [
        "```mermaid",
        "flowchart LR",
        "    classDef done fill:#14532d,stroke:#22c55e,stroke-width:2px,color:#f0fdf4",
        "    classDef review fill:#1e3a2f,stroke:#34d399,stroke-width:2px,color:#ecfdf5",
        "    classDef active fill:#1e293b,stroke:#60a5fa,stroke-width:2px,color:#eff6ff",
        "    classDef ready fill:#312e81,stroke:#818cf8,stroke-width:2px,color:#eef2ff",
        "    classDef unstarted fill:#2e1065,stroke:#c084fc,stroke-width:2px,color:#faf5ff",
        "    classDef wiki fill:#111827,stroke:#94a3b8,stroke-dasharray: 4 3,color:#e2e8f0",
        "",
    ]

    if not containers and not areas:
        empty_label = "Noch keine Vorhaben angelegt" if de else "No plans created yet"
        lines.append(f'    EMPTY["{empty_label}"]:::unstarted')
        lines.append("```")
        return "\n".join(lines)

    node_ids: dict[str, str] = {}
    stage_to_cls = {
        "terminal": "done",
        "review": "review",
        "active": "active",
        "ready": "ready",
        "unstarted": "unstarted",
    }

    # Group containers by their type for a clean, schema-agnostic visual layout
    by_type: dict[str, list[tuple[Path, dict[str, Any]]]] = {}
    for p, f in containers:
        spec = pm.schema.type_for_note(f)
        tname = spec.name if spec else str(f.get("type", "plan"))
        by_type.setdefault(tname, []).append((p, f))

    counter = 1
    for t_idx, (tname, group) in enumerate(by_type.items(), 1):
        spec = pm.schema.types.get(tname)
        icon = spec.icon if spec else "📁"
        lines.append(f'    subgraph G{t_idx}["{icon} {tname}"]')
        lines.append("        direction TB")
        for p, f in sorted(group, key=lambda item: (-int(item[1].get("progress") or 0), str(item[1].get("title", "")))):
            nid = f"C{counter}"
            counter += 1
            link = wiki_link(p)
            node_ids[link] = nid
            stage = pm.stage_of(f)
            cls = stage_to_cls.get(stage, "unstarted")
            title_clean = str(f.get("title") or p.stem).replace('"', "'")
            pct = f.get("progress")
            status_label = str(f.get("status") or stage)
            sub = f"{_progress_bar(int(pct))} · {status_label}" if pct is not None else status_label
            lines.append(f'        {nid}["{icon} {title_clean}\\n{sub}"]:::{cls}')
        lines.append("    end")
        lines.append("")

    # Wiki areas subgraph
    area_ids: dict[str, str] = {}
    if areas:
        brain_title = "🧠 Wissensbereiche" if de else "🧠 Knowledge Areas"
        lines.append(f'    subgraph BRAIN["{brain_title}"]')
        lines.append("        direction TB")
        for a_idx, area in enumerate(areas, 1):
            aid = f"W{a_idx}"
            area_ids[area["link"]] = aid
            name_clean = area["name"].replace('"', "'")
            lines.append(f'        {aid}["{area["icon"]} {name_clean}"]:::wiki')
        lines.append("    end")
        lines.append("")

    # Parent & dependency edges between containers
    for p, f in containers:
        dst = node_ids.get(wiki_link(p))
        if not dst:
            continue
        parent_link = f.get("parent")
        if parent_link and parent_link in node_ids:
            lines.append(f"    {node_ids[parent_link]} --> {dst}")
        for dep in f.get("dependsOn") or []:
            if dep in node_ids:
                lines.append(f"    {node_ids[dep]} ==> {dst}")
        for alink in f.get("areas") or []:
            if alink in area_ids:
                lines.append(f"    {dst} -.-> {area_ids[alink]}")

    lines.append("```")
    return "\n".join(lines)


def render_views(pm: VaultPM, *, dry_run: bool = False) -> dict[str, Any]:
    """Update OBPM:AUTO-KPI and OBPM:AUTO-MAP blocks across Start.md and wiki/."""
    kpi_block = _build_kpi_block(pm)
    map_block = _build_mermaid_map(pm)

    candidates: list[Path] = []
    start_md = pm.vault / "Start.md"
    if start_md.is_file():
        candidates.append(start_md)
    wiki_dir = pm.vault / pm.schema.paths.wiki
    if wiki_dir.is_dir():
        candidates.extend(sorted(wiki_dir.rglob("*.md")))

    changed: list[str] = []
    for path in candidates:
        raw = path.read_text(encoding="utf-8")
        if "AUTO-KPI:START" not in raw and "AUTO-MAP:START" not in raw:
            continue
        updated = raw
        modified = False
        for marker, block in (
            ("OBPM:AUTO-KPI", kpi_block),
            ("OBPM:AUTO-MAP", map_block),
        ):
            updated, c = _replace_marker_block(updated, marker, block)
            modified = modified or c
        if modified:
            rel = path.relative_to(pm.vault)
            changed.append(rel.as_posix())
            if not dry_run:
                write_raw_atomic(pm.vault, rel, updated)

    return {"dryRun": dry_run, "changedFiles": changed}


def sync_vault(pm: VaultPM, *, dry_run: bool = False) -> dict[str, Any]:
    """Ensure schema folders exist, backfill shadow fields, recalculate rollups, and render views."""
    required_folders = list(
        dict.fromkeys(
            [
                *pm.schema.scan_folders(),
                pm.schema.paths.wiki,
                pm.schema.paths.inbox,
                pm.schema.paths.templates,
                pm.schema.paths.boards,
                pm.schema.paths.state_dir,
            ]
        )
    )
    created_folders: list[str] = []
    for folder in required_folders:
        target = pm.vault / folder
        if not target.is_dir():
            created_folders.append(folder)
            if not dry_run:
                target.mkdir(parents=True, exist_ok=True)

    shadow_updated = 0 if dry_run else pm.backfill_shadow_fields()
    rollup = {"updatedContainers": 0} if dry_run else pm.rollup_all()
    views = render_views(pm, dry_run=dry_run)
    return {
        "dryRun": dry_run,
        "createdFolders": created_folders,
        "shadowFieldsUpdated": shadow_updated,
        "rollup": rollup,
        "views": views,
    }
