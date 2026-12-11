"""Data-driven auto-rendered views (KPI cards, strategic Project->Goal Mermaid map, 5-tier Wiki Home) & sync."""

from __future__ import annotations

from pathlib import Path
import re
from typing import TYPE_CHECKING, Any

from .git_sensor import detect_code_drift, resolve_repo_path
from .vault import strip_link, wiki_link, write_raw_atomic

if TYPE_CHECKING:
    from .engine import VaultPM


def _progress_bar(pct: int) -> str:
    filled = min(5, max(0, int(pct or 0) // 20))
    return f"{'🟩' * filled}{'⬜' * (5 - filled)} {int(pct or 0)} %"


def _replace_marker_block(text: str, marker_name: str, replacement: str) -> tuple[str, bool]:
    pattern = re.compile(
        rf"(<!-- {re.escape(marker_name)}:START -->\r?\n)(?:.*?\r?\n)?(<!-- {re.escape(marker_name)}:END -->)",
        re.S,
    )
    if not pattern.search(text):
        return text, False
    updated = pattern.sub(lambda m: f"{m.group(1)}{replacement.rstrip()}\n{m.group(2)}", text, count=1)
    return updated, updated != text


def _build_kpi_block(pm: VaultPM) -> str:
    notes = pm.notes()
    active = [(p, f) for p, f, _, _ in notes if not f.get("archived")]
    containers = [(p, f) for p, f in active if pm.role_of(f) == "container"]
    has_projects = "project" in pm.schema.types
    focus_containers = [
        (p, f)
        for p, f in containers
        if (not has_projects or (pm.schema.type_for_note(f) and pm.schema.type_for_note(f).name in ("project", "release")))
    ] or containers
    active_containers = [(p, f) for p, f in focus_containers if pm.stage_of(f) in ("ready", "active", "review")]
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
        card4_title = "🗺️ Canvas"
        card4_main = f"[[{pm.schema.canvas}|{'Canvas öffnen' if de else 'Open Canvas'}]]"
        card4_sub = f"*{len(areas)} {'Wiki-Seiten' if de else 'wiki pages'} · {len(decisions)} {'Entscheidungen' if de else 'decisions'}*"
    else:
        card4_title = "🧠 Project Brain"
        card4_main = f"{len(areas)} {'Seiten' if de else 'Pages'} · {len(decisions)} {'ADRs' if de else 'Decisions'}"
        card4_sub = f"*{len(pm.wiki_queue())} {'Wiki-Sync offen' if de else 'wiki-sync pending'}*"

    card1_label = (
        ("📁 Aktive Projekte & Goals" if de else "📁 Active Projects & Goals")
        if has_projects
        else ("📁 Aktive Vorhaben" if de else "📁 Active Plans")
    )

    return "\n".join(
        [
            "> [!kpi-row]",
            f"> > [!info] {card1_label}",
            f"> > {len(active_containers)} / {len(focus_containers)}",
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
    de = pm.schema.locale == "de"
    stage_to_cls = {
        "terminal": "done",
        "review": "review",
        "active": "active",
        "ready": "ready",
        "unstarted": "unstarted",
    }

    lines = [
        "```mermaid",
        "flowchart LR",
        "    classDef done fill:#14532d,stroke:#22c55e,stroke-width:2px,color:#f0fdf4",
        "    classDef review fill:#1e3a2f,stroke:#34d399,stroke-width:2px,color:#ecfdf5",
        "    classDef active fill:#1e293b,stroke:#60a5fa,stroke-width:2px,color:#eff6ff",
        "    classDef ready fill:#312e81,stroke:#818cf8,stroke-width:2px,color:#eef2ff",
        "    classDef unstarted fill:#2e1065,stroke:#c084fc,stroke-width:2px,color:#faf5ff",
        "    classDef goal fill:#3b2608,stroke:#f59e0b,stroke-width:2px,color:#fffbeb",
        "    classDef wiki fill:#111827,stroke:#94a3b8,stroke-dasharray: 4 3,color:#e2e8f0",
        "",
    ]

    strategic_mode = "project" in pm.schema.types or "release" in pm.schema.types
    if strategic_mode:
        projects = [
            (p, f)
            for p, f in containers
            if (pm.schema.type_for_note(f) and pm.schema.type_for_note(f).name == "project")
        ]
        releases = [
            (p, f)
            for p, f in containers
            if (pm.schema.type_for_note(f) and pm.schema.type_for_note(f).name == "release")
        ]
        if not projects and not releases:
            empty_label = "Noch keine Projekte oder Goals angelegt" if de else "No projects or goals created yet"
            lines.append(f'    EMPTY["{empty_label}"]:::unstarted')
            lines.append("```")
            return "\n".join(lines)

        node_ids: dict[str, str] = {}
        counter = 1

        if projects:
            prj_title = "📁 Projekte" if de else "📁 Projects"
            lines.append(f'    subgraph PRJS["{prj_title}"]')
            lines.append("        direction TB")
            p_spec = pm.schema.types.get("project")
            p_icon = p_spec.icon if p_spec else "📁"
            for p, f in sorted(projects, key=lambda item: (-int(item[1].get("progress") or 0), str(item[1].get("title", "")))):
                nid = f"P{counter}"
                counter += 1
                link = wiki_link(p)
                node_ids[link] = nid
                stage = pm.stage_of(f)
                cls = stage_to_cls.get(stage, "unstarted")
                title_clean = str(f.get("title") or p.stem).replace('"', "'")
                pct = int(f.get("progress") or 0)
                status_label = str(f.get("status") or stage)
                lines.append(f'        {nid}["{p_icon} {title_clean}\\n{_progress_bar(pct)} · {status_label}"]:::{cls}')
            lines.append("    end")
            lines.append("")

        if releases:
            rel_title = "🎯 Goals & Releases" if not de else "🎯 Goals & Meilensteine"
            lines.append(f'    subgraph GOALS["{rel_title}"]')
            lines.append("        direction TB")
            r_spec = pm.schema.types.get("release")
            r_icon = r_spec.icon if r_spec else "🎯"
            for p, f in sorted(releases, key=lambda item: (-int(item[1].get("progress") or 0), str(item[1].get("title", "")))):
                nid = f"R{counter}"
                counter += 1
                link = wiki_link(p)
                node_ids[link] = nid
                stage = pm.stage_of(f)
                cls = "done" if stage == "terminal" else ("review" if stage == "review" else "goal")
                title_clean = str(f.get("title") or p.stem).replace('"', "'")
                pct = f.get("progress")
                status_label = str(f.get("status") or stage)
                sub = f"{_progress_bar(int(pct))} · {status_label}" if pct is not None else status_label
                lines.append(f'        {nid}["{r_icon} {title_clean}\\n{sub}"]:::{cls}')
            lines.append("    end")
            lines.append("")

        for p, f in projects:
            src = node_ids.get(wiki_link(p))
            if not src:
                continue
            for dep in f.get("dependsOn") or []:
                if dep in node_ids:
                    lines.append(f"    {node_ids[dep]} ==> {src}")
            goal_ref = f.get("release") or f.get("parent")
            if goal_ref and goal_ref in node_ids:
                lines.append(f"    {src} --> {node_ids[goal_ref]}")

        lines.append("```")
        return "\n".join(lines)

    # Minimal / Custom Domain Mode: group containers by configured type + wiki areas
    areas = pm.wiki_areas()
    if not containers and not areas:
        empty_label = "Noch keine Vorhaben angelegt" if de else "No plans created yet"
        lines.append(f'    EMPTY["{empty_label}"]:::unstarted')
        lines.append("```")
        return "\n".join(lines)

    node_ids = {}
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


def compute_wiki_status(pm: VaultPM, *, repo: str | Path | None = None) -> list[dict[str, Any]]:
    """Compute live traffic-light status, linked active plans, and layer-appropriate drift for every wiki page."""
    notes = pm.notes()
    areas = pm.wiki_areas()
    repo_path = resolve_repo_path(pm.vault, pm.schema.repo, repo)
    de = pm.schema.locale == "de"

    active_by_area: dict[str, list[dict[str, str]]] = {}
    pending_by_area: dict[str, list[dict[str, str]]] = {}
    pending_projects: list[dict[str, str]] = []
    pending_releases: list[dict[str, str]] = []

    for p, f, _, _ in notes:
        if f.get("archived") or pm.role_of(f) != "container":
            continue
        spec = pm.schema.type_for_note(f)
        tname = spec.name if spec else str(f.get("type") or "")
        stage = pm.stage_of(f)
        link = wiki_link(p)
        title = str(f.get("title") or p.stem)
        entry = {"link": link, "title": title, "status": str(f.get("status") or stage)}
        if stage == "terminal" and f.get("wikiSync") == "pending":
            if tname == "project":
                pending_projects.append(entry)
            elif tname == "release":
                pending_releases.append(entry)
        for alink in f.get("areas") or []:
            if stage in ("unstarted", "ready", "active", "review"):
                active_by_area.setdefault(str(alink), []).append(entry)
            elif stage == "terminal" and f.get("wikiSync") == "pending":
                pending_by_area.setdefault(str(alink), []).append(entry)

    rows: list[dict[str, Any]] = []
    for area in areas:
        alink = area["link"]
        wt = area.get("wikiType") or "area"
        spec = pm.schema.wiki_types.get(wt)
        triggers = set(spec.triggers) if spec else {"git-drift", "plan-sync", "adr-change"}

        active_plans = list(active_by_area.get(alink, []))
        pending_plans = list(pending_by_area.get(alink, []))
        if "project-sync" in triggers:
            for prj in pending_projects:
                if prj not in pending_plans:
                    pending_plans.append(prj)
        if "release-sync" in triggers:
            for rel in pending_releases:
                if rel not in pending_plans:
                    pending_plans.append(rel)

        drift = (
            detect_code_drift(repo_path, area.get("verifiedCommit"), area.get("codePaths") or [])
            if (repo_path and area.get("codePaths") and "git-drift" in triggers)
            else {"hasDrift": False, "commitCount": 0, "commits": [], "files": []}
        )

        if drift.get("hasDrift"):
            signal = "red"
            cnt = drift.get("commitCount", 0)
            label = f"🔴 Code-Abweichung ({cnt} Commits)" if de else f"🔴 Code drift ({cnt} commits)"
        elif pending_plans:
            signal = "yellow"
            label = "🟡 Update offen" if de else "🟡 Update pending"
        elif area.get("needsReview"):
            signal = "yellow"
            label = "🟡 Prüfung nötig" if de else "🟡 Review needed"
        else:
            signal = "green"
            label = "🟢 Aktuell" if de else "🟢 Up to date"

        rows.append(
            {
                **area,
                "callout": spec.callout if spec else "info",
                "typeLabel": (spec.label or spec.name.capitalize()) if spec else wt.capitalize(),
                "signal": signal,
                "statusLabel": label,
                "activePlans": active_plans,
                "pendingPlans": pending_plans,
                "codeDrift": drift,
            }
        )
    return rows


def _render_wiki_card_grid(rows: list[dict[str, Any]], *, de: bool) -> list[str]:
    lines = ["> [!wiki-grid]"]
    for idx, row in enumerate(rows):
        if idx > 0:
            lines.append(">")
        link_target = strip_link(row["link"])
        title_link = f"[[{link_target}|{row['name']}]]"
        lines.append(f"> > [!{row['callout']}] {row['icon']} {title_link}")
        summary = row.get("summary") or ("*Noch keine Kurzbeschreibung*" if de else "*No summary yet*")
        lines.append(f"> > {summary}")
        meta_parts = [row["statusLabel"]]
        if row["activePlans"]:
            plan_links = ", ".join(f"[[{strip_link(p['link'])}|{p['title']}]]" for p in row["activePlans"][:2])
            if len(row["activePlans"]) > 2:
                plan_links += f" (+{len(row['activePlans']) - 2})"
            prefix = "Aktiv" if de else "Active"
            meta_parts.append(f"{prefix}: {plan_links}")
        elif row["pendingPlans"]:
            plan_links = ", ".join(f"[[{strip_link(p['link'])}|{p['title']}]]" for p in row["pendingPlans"][:2])
            prefix = "Offen" if de else "Pending"
            meta_parts.append(f"{prefix}: {plan_links}")
        lines.append(f"> > *{' · '.join(meta_parts)}*")
    return lines


def _build_wiki_home_block(pm: VaultPM, *, rows: list[dict[str, Any]] | None = None, repo: str | Path | None = None) -> str:
    de = pm.schema.locale == "de"
    rows = compute_wiki_status(pm, repo=repo) if rows is None else rows
    if not rows:
        first_wt = "code" if "code" in pm.schema.wiki_types and pm.schema.strict_wiki_discovery() else "area"
        return (
            f"*Noch keine Wiki-Seiten vorhanden. Lege eine Seite mit `obpm wiki new {first_wt} \"<Titel>\"` an.*"
            if de
            else f"*No wiki pages yet. Create one with `obpm wiki new {first_wt} \"<Title>\"`.*"
        )

    distinct_types = {r.get("wikiType") for r in rows}
    grouped_mode = pm.schema.strict_wiki_discovery() or len(distinct_types) > 1
    if not grouped_mode:
        return "\n".join(_render_wiki_card_grid(rows, de=de))

    by_type: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        by_type.setdefault(str(row.get("wikiType") or "area"), []).append(row)

    ordered_types = sorted(
        by_type.keys(),
        key=lambda wt: (
            -int(pm.schema.wiki_types[wt].level) if wt in pm.schema.wiki_types else -3,
            wt,
        ),
    )
    sections_out: list[str] = []
    for wt in ordered_types:
        group = sorted(by_type[wt], key=lambda r: r["name"])
        spec = pm.schema.wiki_types.get(wt)
        icon = spec.icon if spec else group[0]["icon"]
        label = (spec.label or spec.name.capitalize()) if spec else wt.capitalize()
        sections_out.append(f"### {icon} {label}\n")
        sections_out.extend(_render_wiki_card_grid(group, de=de))
        sections_out.append("")
    return "\n".join(sections_out).rstrip()


def _build_wiki_drift_block(pm: VaultPM, *, rows: list[dict[str, Any]] | None = None, repo: str | Path | None = None) -> str:
    de = pm.schema.locale == "de"
    rows = compute_wiki_status(pm, repo=repo) if rows is None else rows
    red_rows = [r for r in rows if r["signal"] == "red"]
    yellow_rows = [r for r in rows if r["signal"] == "yellow"]

    if red_rows:
        header = (
            f"> [!warning] 🔴 Code-Abweichung erkannt ({len(red_rows)} Seite{'n' if len(red_rows) != 1 else ''})"
            if de
            else f"> [!warning] 🔴 Code drift detected ({len(red_rows)} page{'s' if len(red_rows) != 1 else ''})"
        )
        lines = [header]
        for r in red_rows:
            link_target = strip_link(r["link"])
            drift = r.get("codeDrift") or {}
            cnt = drift.get("commitCount", 0)
            files = drift.get("files") or []
            file_preview = ", ".join(f"`{f}`" for f in files[:3])
            if len(files) > 3:
                file_preview += f" (+{len(files) - 3})"
            files_part = f" — {file_preview}" if file_preview else ""
            lines.append(
                f"> - {r['icon']} [[{link_target}|{r['name']}]]: **{cnt} Commit{'s' if cnt != 1 else ''}**{files_part}"
            )
        hint = (
            "> *Karpathy-Abgleich per `obpm wiki delta --format markdown`*"
            if de
            else "> *Karpathy sync via `obpm wiki delta --format markdown`*"
        )
        lines.append(hint)
        return "\n".join(lines)

    if yellow_rows:
        header = (
            f"> [!info] 🟡 Wiki-Updates vorgemerkt ({len(yellow_rows)})"
            if de
            else f"> [!info] 🟡 Wiki updates queued ({len(yellow_rows)})"
        )
        lines = [header]
        for r in yellow_rows:
            link_target = strip_link(r["link"])
            lines.append(f"> - {r['icon']} [[{link_target}|{r['name']}]] — {r['statusLabel']}")
        return "\n".join(lines)

    if de:
        return "> [!success] 🟢 Wiki-Autopilot aktuell · Keine offenen Abweichungen"
    return "> [!success] 🟢 Wiki Autopilot up to date · No open drift"


def render_views(pm: VaultPM, *, dry_run: bool = False, repo: str | Path | None = None) -> dict[str, Any]:
    """Update OBPM:AUTO-KPI, OBPM:AUTO-MAP, OBPM:AUTO-WIKI-HOME, and OBPM:AUTO-WIKI-DRIFT blocks."""
    kpi_block = _build_kpi_block(pm)
    map_block = _build_mermaid_map(pm)
    wiki_rows = compute_wiki_status(pm, repo=repo)
    wiki_home_block = _build_wiki_home_block(pm, rows=wiki_rows)
    wiki_drift_block = _build_wiki_drift_block(pm, rows=wiki_rows)

    seen_candidates: set[Path] = set()
    candidates: list[Path] = []
    for top_rel in ("Start.md", pm.schema.paths.map_file):
        p = pm.vault / top_rel
        if p.is_file() and p not in seen_candidates:
            seen_candidates.add(p)
            candidates.append(p)
    wiki_dir = pm.vault / pm.schema.paths.wiki
    if wiki_dir.is_dir():
        for p in sorted(wiki_dir.rglob("*.md")):
            if p not in seen_candidates:
                seen_candidates.add(p)
                candidates.append(p)

    changed: list[str] = []
    for path in candidates:
        raw = path.read_text(encoding="utf-8")
        if (
            "AUTO-KPI:START" not in raw
            and "AUTO-MAP:START" not in raw
            and "AUTO-WIKI-HOME:START" not in raw
            and "AUTO-WIKI-DRIFT:START" not in raw
        ):
            continue
        updated = raw
        modified = False
        for marker, block in (
            ("OBPM:AUTO-KPI", kpi_block),
            ("OBPM:AUTO-MAP", map_block),
            ("OBPM:AUTO-WIKI-HOME", wiki_home_block),
            ("OBPM:AUTO-WIKI-DRIFT", wiki_drift_block),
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
    """Ensure schema folders, singletons, and wiki/Log.md exist, heal wiki zones, rollup, and render views."""
    from .wiki import ensure_wiki_structure, heal_wiki_pages

    required_folders = list(
        dict.fromkeys(
            [
                *pm.schema.scan_folders(),
                *(spec.folder for spec in pm.schema.wiki_types.values() if spec.folder),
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

    wiki_structure = ensure_wiki_structure(pm, dry_run=dry_run)
    shadow_updated = 0 if dry_run else pm.backfill_shadow_fields()
    wiki_healed = (
        {"dryRun": dry_run, "healedFiles": [], "count": 0}
        if pm.schema.legacy_mode
        else heal_wiki_pages(pm, dry_run=dry_run)
    )
    rollup = {"updatedContainers": 0} if dry_run else pm.rollup_all()
    views = render_views(pm, dry_run=dry_run)
    return {
        "dryRun": dry_run,
        "createdFolders": created_folders,
        "wikiStructure": wiki_structure,
        "shadowFieldsUpdated": shadow_updated,
        "wikiHealed": wiki_healed,
        "rollup": rollup,
        "views": views,
    }
