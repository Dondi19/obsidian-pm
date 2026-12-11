"""Core schema-driven PM engine for Obsidian vaults."""

from __future__ import annotations

from contextlib import contextmanager
import json
import os
from pathlib import Path
import re
import tempfile
from typing import Any

import yaml

from .schema import (
    ProjectSchema,
    TypeSpec,
    load_schema,
    split_note,
)
from .vault import (
    normalize_id,
    slugify,
    strip_link,
    utc_now,
    vault_lock,
    wiki_link,
    write_note_atomic,
)


def parse_cli_value(raw: str) -> Any:
    """Parse a typed value for --field key=value flags."""
    lowered = raw.strip().lower()
    if lowered == "true":
        return True
    if lowered == "false":
        return False
    if lowered == "null" or lowered == "none":
        return None
    if raw.startswith("[") or raw.startswith("{"):
        try:
            return json.loads(raw)
        except json.JSONDecodeError:
            pass
    if re.fullmatch(r"-?\d+", raw.strip()):
        return int(raw.strip())
    if re.fullmatch(r"-?\d+\.\d+", raw.strip()):
        return float(raw.strip())
    return raw


class VaultPM:
    """High-level operations on a schema-driven Obsidian PM vault."""

    def __init__(self, vault_root: str | Path):
        self.vault = Path(vault_root).expanduser().resolve()
        self.schema: ProjectSchema = load_schema(self.vault)
        self._lock_depth = 0
        self._healing = False

    @contextmanager
    def locked(self):
        if self._lock_depth > 0:
            self._lock_depth += 1
            try:
                yield
            finally:
                self._lock_depth -= 1
            return
        with vault_lock(self.vault, self.schema.paths.state_dir):
            self._lock_depth += 1
            try:
                yield
            finally:
                self._lock_depth -= 1

    def _refresh_views_safe(self) -> None:
        from .views import render_views

        try:
            render_views(self, dry_run=False)
        except (OSError, ValueError):
            pass

    def _self_heal_if_needed(self) -> int:
        """Fast in-memory check that silently heals manual Obsidian UI edits (0 writes when clean)."""
        if self.schema.legacy_mode or self._lock_depth > 0 or self._healing:
            return 0
        self._healing = True
        try:
            notes = self.notes()
            needs_shadow_fix = False
            needs_rollup_check = False
            active_pairs = [(p, f) for p, f, _, _ in notes if not f.get("archived")]

            for path, fields, _, _ in notes:
                spec = self.schema.type_for_note(fields)
                if not spec:
                    continue
                expected_stage = self.stage_of(fields)
                if fields.get("role") != spec.role or fields.get("stage") != expected_stage:
                    needs_shadow_fix = True
                if spec.wiki_sync and expected_stage == "terminal" and fields.get("wikiSync") is None:
                    needs_shadow_fix = True
                if spec.role == "container" and spec.rollup and not fields.get("archived"):
                    children = self._direct_rollup_children(path, fields, spec, active_pairs)
                    expected_pct, finished, _, scoped_total = self._compute_container_progress(fields, spec, children)
                    if expected_pct is not None and fields.get("progress") != expected_pct:
                        needs_rollup_check = True
                    if expected_stage != "terminal" and scoped_total > 0 and finished == scoped_total and expected_stage != "review":
                        needs_rollup_check = True

            if not needs_shadow_fix and not needs_rollup_check:
                return 0

            healed = 0
            if needs_shadow_fix:
                with self.locked():
                    for path, fields, body, previous in self.notes():
                        spec = self.schema.type_for_note(fields)
                        if not spec:
                            continue
                        expected_stage = self.stage_of(fields)
                        new_fields = dict(fields)
                        new_fields["role"] = spec.role
                        new_fields["stage"] = expected_stage
                        if spec.wiki_sync and expected_stage == "terminal" and new_fields.get("wikiSync") not in ("synced", "not-needed"):
                            new_fields["wikiSync"] = "pending"
                        if new_fields != fields:
                            write_note_atomic(self.vault, path, new_fields, body, previous=previous)
                            healed += 1
            if needs_rollup_check or healed > 0:
                res = self.rollup_all()
                healed += res["updatedContainers"]
                if healed > 0:
                    self._refresh_views_safe()
            return healed
        finally:
            self._healing = False

    # ------------------------------------------------------------------
    # Reading & querying
    # ------------------------------------------------------------------

    def notes(self) -> list[tuple[Path, dict[str, Any], str, str]]:
        """Read all PM-managed Markdown notes across configured type folders."""
        seen: set[Path] = set()
        collected: list[tuple[Path, dict[str, Any], str, str]] = []
        for folder in self.schema.scan_folders():
            base = self.vault / folder
            if not base.is_dir():
                continue
            for path in sorted(base.rglob("*.md")):
                rel = path.relative_to(self.vault)
                if rel in seen or any(part.startswith(".") for part in rel.parts):
                    continue
                seen.add(rel)
                raw = path.read_text(encoding="utf-8")
                try:
                    fields, body = split_note(raw)
                except (ValueError, yaml.YAMLError) as exc:
                    raise ValueError(f"{rel.as_posix()}: {exc}") from exc
                if self.schema.type_for_note(fields) is not None:
                    collected.append((rel, fields, body, raw))
        collected.sort(key=lambda item: item[0].as_posix())
        return collected

    def _infer_wiki_type(self, rel_str: str, fm: dict[str, Any]) -> str | None:
        """Determine the configured wikiType for a file under wiki/, or None if excluded by strict discovery."""
        raw_wt = str(fm.get("wikiType") or "").strip()
        if raw_wt in self.schema.wiki_types:
            return raw_wt
        if raw_wt == "concept" and "architecture" in self.schema.wiki_types:
            return "architecture"

        for wname, wspec in self.schema.wiki_types.items():
            if wspec.singleton_file and wspec.singleton_file.strip("/").casefold() == rel_str.casefold():
                return wname

        wiki_root = self.schema.paths.wiki.strip("/")
        for wname, wspec in sorted(
            self.schema.wiki_types.items(),
            key=lambda kv: len(kv[1].folder.strip("/")),
            reverse=True,
        ):
            if wspec.singleton_file:
                continue
            folder = wspec.folder.strip("/")
            if folder != wiki_root and rel_str.startswith(f"{folder}/"):
                return wname

        if self.schema.strict_wiki_discovery():
            return None
        if "area" in self.schema.wiki_types:
            return "area"
        return next(iter(self.schema.wiki_types.keys()), "area")

    def _excluded_wiki_files(self) -> set[str]:
        return {
            self.schema.paths.home_file.strip("/"),
            self.schema.paths.map_file.strip("/"),
            self.schema.paths.log_file.strip("/"),
        }

    def wiki_areas(self) -> list[dict[str, Any]]:
        """Discover durable wiki pages across configured wikiTypes (excluding decisions, home, map, and log)."""
        from .wiki import FACTS_START

        wiki_dir = self.vault / self.schema.paths.wiki
        if not wiki_dir.is_dir():
            return []
        excluded_folders = self.schema.decision_folders()
        excluded_files = self._excluded_wiki_files()
        areas: list[dict[str, Any]] = []
        for path in sorted(wiki_dir.rglob("*.md")):
            rel = path.relative_to(self.vault)
            rel_str = rel.as_posix()
            if any(part.startswith(".") for part in rel.parts):
                continue
            if rel_str in excluded_files:
                continue
            if any(rel_str == f or rel_str.startswith(f"{f}/") for f in excluded_folders):
                continue
            raw = path.read_text(encoding="utf-8")
            try:
                fm, body = split_note(raw)
            except (ValueError, yaml.YAMLError):
                fm, body = {}, raw
            if fm.get("type") in self.schema.types and fm.get("type") != "area":
                continue
            inferred_wt = self._infer_wiki_type(rel_str, fm)
            if inferred_wt is None:
                continue
            wspec = self.schema.wiki_types.get(inferred_wt)
            code_paths = [str(cp) for cp in (fm.get("codePaths") or []) if str(cp).strip()]
            areas.append(
                {
                    "path": rel_str,
                    "link": wiki_link(rel),
                    "name": str(fm.get("title") or path.stem),
                    "icon": str(fm.get("icon") or (wspec.icon if wspec else "📄")),
                    "wikiType": inferred_wt,
                    "level": wspec.level if wspec else 3,
                    "graphRole": wspec.graph_role if wspec else "leaf",
                    "summary": str(fm.get("summary") or ""),
                    "codePaths": code_paths,
                    "verifiedCommit": str(fm["verifiedCommit"]) if fm.get("verifiedCommit") else None,
                    "parentConcept": fm.get("parentConcept"),
                    "needsReview": bool(fm.get("needsReview", False)),
                    "reviewReason": fm.get("reviewReason"),
                    "lastSynced": fm.get("lastSynced"),
                    "hasZones": (FACTS_START in body),
                    "lineCount": len(raw.splitlines()),
                }
            )
        return areas

    def resolve_area(self, area_ref: str) -> str:
        """Resolve an area/wiki reference (title, stem, path, singleton wikiType, or wikilink) to [[wiki/...]]."""
        raw = strip_link(area_ref)
        raw_cf = raw.casefold()
        wiki_dir = self.vault / self.schema.paths.wiki
        wiki_prefix = self.schema.paths.wiki.strip("/")
        excluded_folders = self.schema.decision_folders()
        excluded_files = self._excluded_wiki_files()
        candidates: list[Path] = []
        if wiki_dir.is_dir():
            for path in sorted(wiki_dir.rglob("*.md")):
                rel = path.relative_to(self.vault)
                rel_str = rel.as_posix()
                if any(part.startswith(".") for part in rel.parts):
                    continue
                if rel_str in excluded_files:
                    continue
                if any(rel_str == f or rel_str.startswith(f"{f}/") for f in excluded_folders):
                    continue
                try:
                    fm, _ = split_note(path.read_text(encoding="utf-8"))
                except (ValueError, yaml.YAMLError):
                    fm = {}
                inferred_wt = self._infer_wiki_type(rel_str, fm)
                if inferred_wt is None:
                    continue
                wspec = self.schema.wiki_types.get(inferred_wt)
                rel_no_ext = rel.with_suffix("").as_posix()
                under_wiki = rel_no_ext[len(wiki_prefix) + 1 :] if rel_no_ext.startswith(f"{wiki_prefix}/") else rel_no_ext
                title_cf = str(fm.get("title") or "").strip().casefold()
                match_keys = {rel_no_ext.casefold(), under_wiki.casefold(), path.stem.casefold(), title_cf}
                if wspec and wspec.singleton_file:
                    match_keys.add(wspec.name.casefold())
                    if wspec.name == "product":
                        match_keys.update({"product", "produkt"})
                    elif wspec.name == "feature":
                        match_keys.update({"feature", "features"})
                if raw_cf in match_keys:
                    candidates.append(rel)
        if len(candidates) != 1:
            detail = "Ambiguous wiki area" if candidates else "Unknown wiki area"
            raise ValueError(f"{detail}: {area_ref}")
        return wiki_link(candidates[0])

    def stage_of(self, fields: dict[str, Any]) -> str:
        spec = self.schema.type_for_note(fields)
        status = fields.get("status")
        if spec and status in spec.statuses:
            return spec.statuses[status]
        if fields.get("stage"):
            return str(fields["stage"])
        return "unstarted"

    def role_of(self, fields: dict[str, Any]) -> str:
        spec = self.schema.type_for_note(fields)
        if spec:
            return spec.role
        return str(fields.get("role") or "item")

    def find(
        self,
        key: str,
        notes: list[tuple[Path, dict[str, Any], str, str]] | None = None,
    ) -> tuple[Path, dict[str, Any], str, str]:
        target = normalize_id(strip_link(key))
        matches: list[tuple[Path, dict[str, Any], str, str]] = []
        for note in self.notes() if notes is None else notes:
            path, fields, _, _ = note
            aliases = fields.get("aliases") or []
            names = [
                fields.get("key"),
                fields.get("id"),
                fields.get("planId"),
                fields.get("projectId"),
                fields.get("releaseId"),
                fields.get("decisionId"),
                path.with_suffix("").as_posix(),
                path.stem,
                *aliases,
            ]
            if any(normalize_id(str(name)) == target for name in names if name):
                matches.append(note)
        if len(matches) != 1:
            detail = "Ambiguous ID" if matches else "Unknown ID"
            raise ValueError(f"{detail}: {key}")
        return matches[0]

    def record(self, path: Path, fields: dict[str, Any], body: str | None = None) -> dict[str, Any]:
        rec: dict[str, Any] = {
            "path": path.as_posix(),
            "role": self.role_of(fields),
            "stage": self.stage_of(fields),
            **fields,
        }
        if body is not None:
            rec["body"] = body
        return rec

    def get(self, key: str) -> dict[str, Any]:
        path, fields, body, _ = self.find(key)
        return self.record(path, fields, body)

    def list(
        self,
        *,
        kind: str | None = None,
        status: str | None = None,
        stage: str | None = None,
        role: str | None = None,
        parent: str | None = None,
        area: str | None = None,
        search: str | None = None,
        include_archived: bool = False,
        field_filters: dict[str, str] | None = None,
    ) -> list[dict[str, Any]]:
        notes = self.notes()
        parent_link = wiki_link(self.find(parent, notes)[0]) if parent else None
        area_link = self.resolve_area(area) if area else None
        result: list[dict[str, Any]] = []
        for path, fields, body, _ in notes:
            if not include_archived and fields.get("archived"):
                continue
            spec = self.schema.type_for_note(fields)
            note_kind = spec.name if spec else fields.get("type")
            if kind and note_kind != kind and fields.get("type") != kind:
                continue
            if status and fields.get("status") != status:
                continue
            if stage and self.stage_of(fields) != stage:
                continue
            if role and self.role_of(fields) != role:
                continue
            if parent_link and fields.get("parent") != parent_link and fields.get("project") != parent_link:
                continue
            if area_link and area_link not in (fields.get("areas") or []):
                continue
            if field_filters:
                matched = True
                for fk, fv in field_filters.items():
                    actual = fields.get(fk)
                    if isinstance(actual, list):
                        if fv not in [str(x) for x in actual]:
                            matched = False
                            break
                    elif str(actual) != fv:
                        matched = False
                        break
                if not matched:
                    continue
            if search and search.casefold() not in f"{fields.get('title', '')}\n{body}".casefold():
                continue
            result.append(self.record(path, fields))
        return sorted(result, key=lambda row: (str(row.get("updated") or ""), row["path"]), reverse=True)

    # ------------------------------------------------------------------
    # Sequence counter
    # ------------------------------------------------------------------

    def _next_sequence_number(self, notes: list[tuple[Path, dict[str, Any], str, str]]) -> int:
        prefix = re.escape(self.schema.prefix)
        pattern = re.compile(rf"{prefix}[-.](\d+)$", re.I)
        existing: list[int] = []
        for _, fields, _, _ in notes:
            values = [str(fields.get("key", "")), *(str(a) for a in (fields.get("aliases") or []))]
            for value in values:
                match = pattern.fullmatch(value)
                if match:
                    existing.append(int(match.group(1)))
        counter_file = self.vault / self.schema.paths.state_dir / ".ticket-sequence"
        if counter_file.is_file():
            raw = counter_file.read_text(encoding="utf-8").strip()
            if raw.isdigit():
                existing.append(int(raw))
        return max([self.schema.start_at - 1, *existing]) + 1

    def _save_sequence_number(self, number: int) -> None:
        state_dir = self.vault / self.schema.paths.state_dir
        state_dir.mkdir(parents=True, exist_ok=True)
        fd, temp = tempfile.mkstemp(prefix=".seq-", dir=state_dir)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(f"{number}\n")
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temp, state_dir / ".ticket-sequence")
        finally:
            Path(temp).unlink(missing_ok=True)

    # ------------------------------------------------------------------
    # Creating & updating notes
    # ------------------------------------------------------------------

    def new(
        self,
        kind: str,
        title: str,
        *,
        body: str = "",
        status: str | None = None,
        priority: str = "medium",
        parent: str | None = None,
        depends_on: list[str] | tuple[str, ...] = (),
        areas: list[str] | tuple[str, ...] = (),
        wiki_sync: str | None = None,
        supersedes: str | None = None,
        extra_fields: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        spec: TypeSpec = self.schema.get_type(kind)
        title = title.strip()
        if not title or "\n" in title:
            raise ValueError("Title must be a non-empty single line")
        chosen_status = status or spec.default_status
        stage = spec.stage_for(chosen_status)
        if stage == "terminal" and not (spec.role == "decision" and chosen_status == "accepted"):
            raise ValueError(f"Cannot create a new '{kind}' directly in terminal status '{chosen_status}'")
        if supersedes and spec.role != "decision":
            raise ValueError("--supersedes is only supported for decision notes")
        if priority not in self.schema.priorities:
            raise ValueError(f"Invalid priority '{priority}'. Allowed: {', '.join(self.schema.priorities)}")
        if wiki_sync is not None and wiki_sync not in self.schema.wiki_sync_states:
            raise ValueError(f"Invalid wikiSync '{wiki_sync}'. Allowed: {', '.join(self.schema.wiki_sync_states)}")

        with self.locked():
            notes = self.notes()
            stamp = utc_now()
            fields: dict[str, Any] = {
                "type": spec.name,
                "role": spec.role,
                "title": title,
                "status": chosen_status,
                "stage": stage,
                "priority": priority,
                "archived": False,
                "created": stamp,
                "updated": stamp,
            }

            superseded_old: tuple[Path, dict[str, Any], str, str] | None = None
            if supersedes:
                old_path, old_fields, old_body, old_prev = self.find(supersedes, notes)
                if self.role_of(old_fields) != "decision":
                    raise ValueError(f"Superseded note '{supersedes}' must be a decision type")
                fields["supersedes"] = wiki_link(old_path)
                superseded_old = (old_path, old_fields, old_body, old_prev)

            if parent:
                parent_path, parent_fields, _, _ = self.find(parent, notes)
                if self.role_of(parent_fields) != "container":
                    raise ValueError(f"Parent '{parent}' must be a container type")
                parent_link = wiki_link(parent_path)
                fields["parent"] = parent_link
                if parent_fields.get("planId"):
                    fields["parentPlanId"] = parent_fields["planId"]
                # Inherit areas and contextual links from parent when not explicitly overridden
                if not areas and parent_fields.get("areas"):
                    fields["areas"] = list(parent_fields["areas"])
                for inherit_key in ("project", "release"):
                    if parent_fields.get("type") == inherit_key:
                        fields[inherit_key] = parent_link
                    elif parent_fields.get(inherit_key):
                        fields[inherit_key] = parent_fields[inherit_key]

            if areas:
                fields["areas"] = list(dict.fromkeys(self.resolve_area(a) for a in areas))

            if depends_on:
                fields["dependsOn"] = list(dict.fromkeys(wiki_link(self.find(d, notes)[0]) for d in depends_on))

            if spec.role == "container" and spec.rollup:
                fields["progress"] = 0

            if spec.wiki_sync:
                fields["wikiSync"] = wiki_sync or "pending"
            elif wiki_sync is not None:
                fields["wikiSync"] = wiki_sync

            # Apply any extra domain fields (resolving wikilinks if field matches a container type)
            if extra_fields:
                for ek, ev in extra_fields.items():
                    if ek in self.schema.types and isinstance(ev, str) and ev.strip():
                        ref_path, ref_fields, _, _ = self.find(ev, notes)
                        fields[ek] = wiki_link(ref_path)
                        if not fields.get("areas") and ref_fields.get("areas"):
                            fields["areas"] = list(ref_fields["areas"])
                    else:
                        fields[ek] = ev

            next_seq: int | None = None
            if spec.numbered:
                next_seq = self._next_sequence_number(notes)
                key = f"{self.schema.prefix}.{next_seq}"
                fields["key"] = key
                fields["id"] = key
                rel_path = Path(spec.folder) / f"{key}.md"
            else:
                slug = slugify(title)
                fields["id"] = f"{spec.name}-{slug}"
                rel_path = Path(spec.folder) / f"{slug}.md"

            embed = ""
            if spec.embed_board:
                heading = "Verknüpfte Arbeit" if self.schema.locale == "de" else "Linked Work"
                embed = f"\n## {heading}\n\n![[{spec.embed_board}]]\n"

            if body:
                note_body = f"\n# {title}\n\n{body.rstrip()}\n{embed}"
            else:
                template_path = (
                    self.vault / self.schema.paths.templates / spec.template
                    if spec.template
                    else None
                )
                if template_path and template_path.is_file():
                    _, tmpl_body = split_note(template_path.read_text(encoding="utf-8"))
                    note_body = tmpl_body.replace("{{title}}", title).replace("{{type}}", spec.name)
                else:
                    note_body = f"\n# {title}\n{embed}"

            write_note_atomic(self.vault, rel_path, fields, note_body)
            if superseded_old is not None:
                old_path, old_fields, old_body, old_prev = superseded_old
                old_spec = self.schema.type_for_note(old_fields)
                sup_status = "superseded"
                if old_spec and "superseded" not in old_spec.statuses:
                    sup_status = old_spec.first_status_for_stage("terminal") or str(old_fields.get("status") or "superseded")
                updated_old = dict(old_fields)
                updated_old["role"] = old_spec.role if old_spec else "decision"
                updated_old["status"] = sup_status
                updated_old["stage"] = old_spec.stage_for(sup_status) if old_spec else "terminal"
                updated_old["supersededBy"] = wiki_link(rel_path)
                updated_old["supersededAt"] = stamp
                updated_old["updated"] = stamp
                write_note_atomic(self.vault, old_path, updated_old, old_body, previous=old_prev)
            if spec.role == "decision" and not self.schema.legacy_mode:
                from .wiki import append_wiki_log

                if superseded_old is not None:
                    append_wiki_log(
                        self,
                        action="adr-supersede",
                        wiki_type="decision",
                        target_link=wiki_link(rel_path),
                        source_label=f"replaces {wiki_link(superseded_old[0])}",
                        reason=title,
                        stamp=stamp,
                    )
                elif chosen_status == "accepted":
                    append_wiki_log(
                        self,
                        action="adr-accepted",
                        wiki_type="decision",
                        target_link=wiki_link(rel_path),
                        reason=title,
                        stamp=stamp,
                    )
            if next_seq is not None:
                self._save_sequence_number(next_seq)
            if parent or fields.get("project") or fields.get("release"):
                self._rollup_ancestors(fields)
            self._refresh_views_safe()
            return self.record(rel_path, fields, note_body)

    def supersede(self, old_key: str, new_key: str) -> dict[str, Any]:
        """Bidirectionally link an existing decision (`new_key`) as superseding `old_key`."""
        with self.locked():
            notes = self.notes()
            old_path, old_fields, old_body, old_prev = self.find(old_key, notes)
            new_path, new_fields, new_body, new_prev = self.find(new_key, notes)
            if self.role_of(old_fields) != "decision":
                raise ValueError(f"Old note '{old_key}' must be a decision type")
            if self.role_of(new_fields) != "decision":
                raise ValueError(f"New note '{new_key}' must be a decision type")
            if old_path == new_path:
                raise ValueError("A decision cannot supersede itself")

            stamp = utc_now()
            old_spec = self.schema.type_for_note(old_fields)
            new_spec = self.schema.type_for_note(new_fields)

            sup_status = "superseded"
            if old_spec and "superseded" not in old_spec.statuses:
                sup_status = old_spec.first_status_for_stage("terminal") or str(old_fields.get("status") or "superseded")

            updated_old = dict(old_fields)
            updated_old["role"] = old_spec.role if old_spec else "decision"
            updated_old["status"] = sup_status
            updated_old["stage"] = old_spec.stage_for(sup_status) if old_spec else "terminal"
            updated_old["supersededBy"] = wiki_link(new_path)
            updated_old["supersededAt"] = stamp
            updated_old["updated"] = stamp

            updated_new = dict(new_fields)
            updated_new["role"] = new_spec.role if new_spec else "decision"
            updated_new["stage"] = self.stage_of(updated_new)
            updated_new["supersedes"] = wiki_link(old_path)
            updated_new["updated"] = stamp

            write_note_atomic(self.vault, old_path, updated_old, old_body, previous=old_prev)
            write_note_atomic(self.vault, new_path, updated_new, new_body, previous=new_prev)
            if not self.schema.legacy_mode:
                from .wiki import append_wiki_log

                append_wiki_log(
                    self,
                    action="adr-supersede",
                    wiki_type="decision",
                    target_link=wiki_link(new_path),
                    source_label=f"replaces {wiki_link(old_path)}",
                    reason=str(updated_new.get("title") or new_path.stem),
                    stamp=stamp,
                )

        self._refresh_views_safe()
        return {
            "old": self.record(old_path, updated_old),
            "new": self.record(new_path, updated_new),
        }

    def update(
        self,
        key: str,
        *,
        status: str | None = None,
        archived: bool | None = None,
        parent: str | None = None,
        depends_on: list[str] | None = None,
        areas: list[str] | None = None,
        priority: str | None = None,
        phase: str | None = None,
        session: str | None = None,
        comment: str | None = None,
        wiki_sync: str | None = None,
        extra_fields: dict[str, Any] | None = None,
        unset_fields: list[str] | None = None,
    ) -> dict[str, Any]:
        with self.locked():
            notes = self.notes()
            path, fields, body, previous = self.find(key, notes)
            spec = self.schema.type_for_note(fields)
            if spec is None:
                raise ValueError(f"Note '{key}' has unknown type '{fields.get('type')}'")
            original = dict(fields)
            old_parent = fields.get("parent")

            # Always ensure semantic shadow fields stay up to date
            fields["role"] = spec.role
            if status is not None:
                new_stage = spec.stage_for(status)
                fields["status"] = status
                fields["stage"] = new_stage
                if spec.wiki_sync and new_stage == "terminal":
                    if fields.get("wikiSync") not in ("synced", "not-needed"):
                        fields["wikiSync"] = "pending"
            elif fields.get("status") in spec.statuses:
                fields["stage"] = spec.statuses[fields["status"]]

            if archived is not None:
                fields["archived"] = archived

            if priority is not None:
                if priority not in self.schema.priorities:
                    raise ValueError(f"Invalid priority '{priority}'. Allowed: {', '.join(self.schema.priorities)}")
                fields["priority"] = priority

            if parent is not None:
                if parent:
                    parent_path, parent_fields, _, _ = self.find(parent, notes)
                    if self.role_of(parent_fields) != "container" or parent_path == path:
                        raise ValueError("Parent must be another container note")
                    ancestor = parent_fields
                    seen = {path, parent_path}
                    while ancestor.get("parent"):
                        anc_path, ancestor, _, _ = self.find(str(ancestor["parent"]), notes)
                        if anc_path in seen:
                            raise ValueError("Parent chain cannot form a cycle")
                        seen.add(anc_path)
                    fields["parent"] = wiki_link(parent_path)
                    if parent_fields.get("planId"):
                        fields["parentPlanId"] = parent_fields["planId"]
                else:
                    fields.pop("parent", None)
                    fields.pop("parentPlanId", None)

            if areas is not None:
                if areas:
                    fields["areas"] = list(dict.fromkeys(self.resolve_area(a) for a in areas))
                else:
                    fields.pop("areas", None)

            if depends_on is not None:
                if depends_on:
                    fields["dependsOn"] = list(dict.fromkeys(wiki_link(self.find(d, notes)[0]) for d in depends_on))
                else:
                    fields.pop("dependsOn", None)

            if wiki_sync is not None:
                if wiki_sync not in self.schema.wiki_sync_states:
                    raise ValueError(f"Invalid wikiSync '{wiki_sync}'")
                fields["wikiSync"] = wiki_sync

            if phase is not None:
                if phase not in self.schema.agent_phases:
                    raise ValueError(f"Invalid agentPhase '{phase}'. Allowed: {', '.join(self.schema.agent_phases)}")
                fields["agentPhase"] = phase

            if session:
                fields["sessions"] = list(dict.fromkeys([*(fields.get("sessions") or []), session]))

            if extra_fields:
                for ek, ev in extra_fields.items():
                    if ek in self.schema.types and isinstance(ev, str) and ev.strip():
                        ref_path, _, _, _ = self.find(ev, notes)
                        fields[ek] = wiki_link(ref_path)
                    else:
                        fields[ek] = ev

            if unset_fields:
                for uk in unset_fields:
                    fields.pop(uk, None)

            if comment and comment.strip():
                label = "Kommentar" if self.schema.locale == "de" else "Comment"
                body = f"{body.rstrip()}\n\n### {label} · {utc_now()}\n\n{comment.strip()}\n"

            if fields != original or body != split_note(previous)[1]:
                fields["updated"] = utc_now()
                write_note_atomic(self.vault, path, fields, body, previous=previous)
                relation_changed = (
                    status is not None
                    or parent is not None
                    or archived is not None
                    or (extra_fields and ("project" in extra_fields or "release" in extra_fields))
                    or (unset_fields and ("project" in unset_fields or "release" in unset_fields))
                )
                if relation_changed:
                    self._rollup_ancestors(fields)
                    if old_parent and old_parent != fields.get("parent"):
                        self._rollup_ancestors({"parent": old_parent})
                if relation_changed or areas is not None or wiki_sync is not None:
                    self._refresh_views_safe()

            return self.record(path, fields, body)

    def start(self, key: str, *, session: str | None = None) -> dict[str, Any]:
        """Single-call agent lifecycle hook: move note to active stage, set implementing phase, link session."""
        _, fields, _, _ = self.find(key)
        spec = self.schema.type_for_note(fields)
        if spec is None:
            raise ValueError(f"Unknown type for '{key}'")
        active_status = spec.first_status_for_stage("active")
        if not active_status:
            raise ValueError(f"Type '{spec.name}' has no status mapped to stage 'active'")
        return self.update(key, status=active_status, phase="implementing", session=session)

    def complete(
        self,
        key: str,
        *,
        artifact: str | None = None,
        require_gate2: bool = False,
        comment: str | None = None,
    ) -> dict[str, Any]:
        """Domain-neutral completion hook for items (idempotent on artifact)."""
        with self.locked():
            notes = self.notes()
            path, fields, body, previous = self.find(key, notes)
            spec = self.schema.type_for_note(fields)
            if spec is None:
                raise ValueError(f"Unknown type for '{key}'")
            if artifact and (fields.get("completedArtifact") == artifact or fields.get("landedCommit") == artifact):
                return {"key": key, "result": "already-completed", "status": fields.get("status")}
            if fields.get("archived") or self.stage_of(fields) == "terminal":
                return {"key": key, "result": "already-closed", "status": fields.get("status")}

            needs_gate2 = bool(require_gate2 or fields.get("requireGate2"))
            target_stage = "review" if needs_gate2 else "terminal"
            target_status = spec.first_status_for_stage(target_stage)
            if not target_status:
                raise ValueError(f"Type '{spec.name}' has no status mapped to stage '{target_stage}'")

            fields["role"] = spec.role
            fields["status"] = target_status
            fields["stage"] = target_stage
            fields["agentPhase"] = "validating" if needs_gate2 else "complete"
            if artifact:
                fields["completedArtifact"] = artifact
                if "landedCommit" in spec.extra_fields or self.schema.legacy_mode:
                    fields["landedCommit"] = artifact
            if spec.wiki_sync and target_stage == "terminal" and fields.get("wikiSync") not in ("synced", "not-needed"):
                fields["wikiSync"] = "pending"
            if comment and comment.strip():
                label = "Abschluss" if self.schema.locale == "de" else "Completion"
                body = f"{body.rstrip()}\n\n### {label} · {utc_now()}\n\n{comment.strip()}\n"
            fields["updated"] = utc_now()
            write_note_atomic(self.vault, path, fields, body, previous=previous)
            self._rollup_ancestors(fields)
            self._refresh_views_safe()
            return {
                "key": key,
                "path": path.as_posix(),
                "result": target_status,
                "stage": target_stage,
                "artifact": artifact,
            }

    # ------------------------------------------------------------------
    # Generic cascading rollup
    # ------------------------------------------------------------------

    def _direct_rollup_children(
        self,
        c_path: Path,
        c_fields: dict[str, Any],
        spec: TypeSpec,
        active_pairs: list[tuple[Path, dict[str, Any]]],
    ) -> list[dict[str, Any]]:
        """Return direct child containers/items contributing to `c_path`'s progress rollup."""
        c_link = wiki_link(c_path)
        c_plan_id = c_fields.get("planId")
        children: list[dict[str, Any]] = []
        for p, row in active_pairs:
            if p == c_path or row.get("archived") or self.role_of(row) not in ("container", "item"):
                continue
            if row.get("parent") == c_link or (c_plan_id and row.get("parentPlanId") == c_plan_id):
                children.append(row)
                continue
            if (
                spec.name == "project"
                and row.get("project") == c_link
                and self.role_of(row) == "container"
                and not row.get("parent")
            ):
                children.append(row)
                continue
            if (
                spec.name == "release"
                and row.get("release") == c_link
                and self.role_of(row) == "container"
                and (row.get("type") == "project" or (not row.get("project") and not row.get("parent")))
            ):
                children.append(row)
        return children

    NEGATIVE_TERMINAL = {"cancelled", "rejected", "superseded"}

    def _compute_container_progress(
        self,
        c_fields: dict[str, Any],
        spec: TypeSpec,
        children: list[dict[str, Any]],
    ) -> tuple[int | None, int, int, int]:
        """Compute (expected_progress, finished_count, active_count, scoped_total) for a container."""
        stage = self.stage_of(c_fields)
        status_lower = str(c_fields.get("status") or "").strip().lower()
        if stage == "terminal":
            if status_lower not in self.NEGATIVE_TERMINAL:
                return 100, len(children), 0, len(children)
            return c_fields.get("progress"), 0, 0, len(children)

        if not children:
            return c_fields.get("progress"), 0, 0, 0

        # Exclude parked unstarted items (e.g. `backlog` tickets) when committed work exists on the container
        committed = [
            row for row in children if not (self.role_of(row) == "item" and self.stage_of(row) == "unstarted")
        ]
        scoped = committed or children
        total = len(scoped)
        finished = sum(1 for row in scoped if self.stage_of(row) == "terminal")
        active = sum(1 for row in scoped if self.stage_of(row) in ("active", "review"))
        progress_values = [
            100
            if self.stage_of(row) == "terminal"
            else (int(row.get("progress") or 0) if self.role_of(row) == "container" else 0)
            for row in scoped
        ]
        return round(sum(progress_values) / total), finished, active, total

    def _rollup_container(
        self,
        container_ref: str,
        notes: list[tuple[Path, dict[str, Any], str, str]] | None = None,
    ) -> dict[str, Any] | None:
        all_notes = self.notes() if notes is None else notes
        try:
            c_path, c_fields, c_body, c_prev = self.find(container_ref, all_notes)
        except ValueError:
            return None
        spec = self.schema.type_for_note(c_fields)
        if not spec or spec.role != "container" or not spec.rollup:
            return None
        if c_fields.get("archived"):
            return None

        current_stage = self.stage_of(c_fields)
        if current_stage == "terminal":
            status_lower = str(c_fields.get("status") or "").strip().lower()
            if status_lower not in self.NEGATIVE_TERMINAL and c_fields.get("progress") != 100:
                c_fields["role"] = spec.role
                c_fields["stage"] = "terminal"
                c_fields["progress"] = 100
                c_fields["updated"] = utc_now()
                write_note_atomic(self.vault, c_path, c_fields, c_body, previous=c_prev)
                return c_fields
            return None

        active_pairs = [(p, row) for p, row, _, _ in all_notes if not row.get("archived")]
        children = self._direct_rollup_children(c_path, c_fields, spec, active_pairs)
        if not children:
            return None

        new_progress, finished, active, total = self._compute_container_progress(c_fields, spec, children)
        if new_progress is None:
            return None

        original = dict(c_fields)
        c_fields["role"] = spec.role
        c_fields["progress"] = new_progress

        has_container_parent = False
        parent_ref = c_fields.get("parent") or c_fields.get("parentPlanId")
        if parent_ref:
            try:
                _, pf, _, _ = self.find(str(parent_ref), all_notes)
                has_container_parent = self.role_of(pf) == "container"
            except ValueError:
                pass

        if finished == total:
            target_stage = "terminal" if (spec.auto_complete_with_parent and has_container_parent) else "review"
            target_status = spec.first_status_for_stage(target_stage) or spec.first_status_for_stage("terminal")
            if target_status:
                c_fields["status"] = target_status
                c_fields["stage"] = spec.stage_for(target_status)
                if spec.wiki_sync and c_fields["stage"] == "terminal":
                    if c_fields.get("wikiSync") not in ("synced", "not-needed"):
                        c_fields["wikiSync"] = "pending"
        elif (current_stage == "ready" or (current_stage == "unstarted" and not spec.gate1)) and (
            finished > 0 or active > 0 or new_progress > 0
        ):
            active_status = spec.first_status_for_stage("active")
            if active_status:
                c_fields["status"] = active_status
                c_fields["stage"] = "active"
        else:
            c_fields["stage"] = current_stage

        if c_fields != original:
            c_fields["updated"] = utc_now()
            write_note_atomic(self.vault, c_path, c_fields, c_body, previous=c_prev)
        return c_fields

    def _rollup_ancestors(self, fields: dict[str, Any]) -> None:
        visited: set[str] = set()
        current: dict[str, Any] | None = fields
        for _ in range(8):
            if not current:
                break
            # Always walk the most immediate parent link first so multi-level trees converge strictly bottom-up
            nxt_ref = (
                current.get("parent")
                or current.get("parentPlanId")
                or current.get("project")
                or current.get("release")
            )
            if not nxt_ref or str(nxt_ref) in visited:
                break
            ref_str = str(nxt_ref)
            visited.add(ref_str)
            updated = self._rollup_container(ref_str)
            if updated is None:
                try:
                    _, updated, _, _ = self.find(ref_str)
                except ValueError:
                    updated = None
            current = updated

    def rollup_all(self) -> dict[str, int]:
        """Recompute progress/stage bottom-up for all rollup-enabled containers."""
        updated = 0
        with self.locked():
            # Multi-pass bottom-up convergence (max 4 passes covers any realistic hierarchy)
            for _ in range(4):
                pass_updates = 0
                pass_notes = self.notes()
                for idx, (path, fields, _, _) in enumerate(pass_notes):
                    spec = self.schema.type_for_note(fields)
                    if not spec or spec.role != "container" or not spec.rollup or fields.get("archived"):
                        continue
                    before = (fields.get("status"), fields.get("stage"), fields.get("progress"))
                    res = self._rollup_container(wiki_link(path), notes=pass_notes)
                    if res is not None and (res.get("status"), res.get("stage"), res.get("progress")) != before:
                        pass_updates += 1
                        pass_notes[idx] = (path, res, pass_notes[idx][2], pass_notes[idx][3])
                updated += pass_updates
                if pass_updates == 0:
                    break
        return {"updatedContainers": updated}

    # ------------------------------------------------------------------
    # Ready queue, Wiki queue, Agent Context, Doctor
    # ------------------------------------------------------------------

    def ready(self) -> list[dict[str, Any]]:
        """Return actionable items whose dependencies are terminal and parent passed Gate 1."""
        self._self_heal_if_needed()
        notes = self.notes()
        result: list[dict[str, Any]] = []
        for path, row, _, _ in notes:
            if row.get("archived"):
                continue
            if self.role_of(row) != "item" or self.stage_of(row) != "ready":
                continue
            deps = row.get("dependsOn") or []
            try:
                if any(self.stage_of(self.find(str(dep), notes)[1]) != "terminal" for dep in deps):
                    continue
                parent = row.get("parent")
                if parent:
                    parent_fields = self.find(str(parent), notes)[1]
                    parent_spec = self.schema.type_for_note(parent_fields)
                    if parent_spec and parent_spec.gate1 and self.stage_of(parent_fields) == "unstarted":
                        continue
            except ValueError:
                continue
            result.append(self.record(path, row))
        return result

    def wiki_queue(self) -> list[dict[str, Any]]:
        """Return completed notes whose wikiSync is still pending."""
        pending: list[dict[str, Any]] = []
        for path, row, _, _ in self.notes():
            if row.get("archived"):
                continue
            if self.stage_of(row) == "terminal" and row.get("wikiSync") == "pending":
                pending.append(
                    {
                        "path": path.as_posix(),
                        "type": row.get("type"),
                        "title": row.get("title"),
                        "areas": row.get("areas") or [],
                        "updated": row.get("updated"),
                    }
                )
        return pending

    def waiting_on_human(self, notes: list[tuple[Path, dict[str, Any], str, str]] | None = None) -> list[dict[str, Any]]:
        """Return items requiring human approval: Gate 1 drafts, Gate 2 reviews, open decisions, high-risk reviews."""
        rows = self.notes() if notes is None else notes
        waiting: list[dict[str, Any]] = []
        for path, fields, _, _ in rows:
            if fields.get("archived"):
                continue
            role = self.role_of(fields)
            stage = self.stage_of(fields)
            spec = self.schema.type_for_note(fields)
            reason: str | None = None
            if role == "decision" and stage != "terminal":
                reason = "decision"
            elif role == "container" and stage == "unstarted" and spec and spec.gate1:
                reason = "gate1"
            elif role == "container" and stage == "review":
                reason = "gate2"
            elif role == "item" and stage == "review" and fields.get("requireGate2"):
                reason = "gate2-high-risk"
            if reason:
                waiting.append(
                    {
                        "reason": reason,
                        "key": fields.get("key") or path.as_posix(),
                        "type": fields.get("type"),
                        "title": fields.get("title"),
                        "status": fields.get("status"),
                        "stage": stage,
                        "progress": fields.get("progress"),
                    }
                )
        return waiting

    def _wiki_health_findings(
        self,
        notes: list[tuple[Path, dict[str, Any], str, str]] | None = None,
        *,
        repo: str | Path | None = None,
    ) -> dict[str, Any]:
        from .git_sensor import detect_code_drift, resolve_repo_path
        from .wiki import extract_wikilink_targets

        all_notes = self.notes() if notes is None else notes
        areas = self.wiki_areas()
        repo_path = resolve_repo_path(self.vault, self.schema.repo, repo)

        decisions_by_target: dict[str, dict[str, Any]] = {}
        for p, f, _, _ in all_notes:
            if f.get("archived") or self.role_of(f) != "decision":
                continue
            info = {
                "link": wiki_link(p),
                "title": str(f.get("title") or p.stem),
                "status": f.get("status"),
                "supersededBy": f.get("supersededBy"),
                "supersededAt": f.get("supersededAt"),
            }
            decisions_by_target[p.with_suffix("").as_posix().casefold()] = info
            decisions_by_target[p.as_posix().casefold()] = info

        code_drift: list[dict[str, Any]] = []
        superseded_refs: list[dict[str, Any]] = []
        needs_review: list[dict[str, Any]] = []
        missing_zones: list[dict[str, Any]] = []

        for area in areas:
            if not area.get("hasZones"):
                missing_zones.append({"path": area["path"], "link": area["link"], "name": area["name"]})
            if area.get("needsReview"):
                needs_review.append(
                    {
                        "path": area["path"],
                        "link": area["link"],
                        "name": area["name"],
                        "reviewReason": area.get("reviewReason"),
                    }
                )
            wspec = self.schema.wiki_types.get(area.get("wikiType") or "")
            git_drift_enabled = (wspec is None) or ("git-drift" in wspec.triggers)
            if repo_path and area.get("codePaths") and git_drift_enabled:
                drift = detect_code_drift(repo_path, area.get("verifiedCommit"), area["codePaths"])
                if drift["hasDrift"]:
                    code_drift.append(
                        {
                            "path": area["path"],
                            "link": area["link"],
                            "name": area["name"],
                            **drift,
                        }
                    )

            page_path = self.vault / area["path"]
            if page_path.is_file():
                text = page_path.read_text(encoding="utf-8")
                seen_dec: set[str] = set()
                for target in extract_wikilink_targets(text):
                    dec = decisions_by_target.get(target.casefold())
                    if dec and (dec.get("status") == "superseded" or dec.get("supersededBy")):
                        if dec["link"] not in seen_dec:
                            seen_dec.add(dec["link"])
                            superseded_refs.append(
                                {
                                    "file": area["path"],
                                    "decision": dec["link"],
                                    "decisionTitle": dec["title"],
                                    "supersededBy": dec.get("supersededBy"),
                                    "supersededAt": dec.get("supersededAt"),
                                }
                            )

        return {
            "repo": repo_path.as_posix() if repo_path else None,
            "wikiCodeDrift": code_drift,
            "wikiSupersededDecisions": superseded_refs,
            "wikiNeedsReview": needs_review,
            "wikiMissingZones": missing_zones,
        }

    def context(self) -> dict[str, Any]:
        """Single-call briefing for AI agents: schema + project rules + live status."""
        self._self_heal_if_needed()
        notes = self.notes()
        active_notes = [(p, f) for p, f, _, _ in notes if not f.get("archived")]
        ready_items = self.ready()
        active_items = [
            self.record(p, f)
            for p, f in active_notes
            if self.role_of(f) == "item" and self.stage_of(f) == "active"
        ]
        active_containers = [
            self.record(p, f)
            for p, f in active_notes
            if self.role_of(f) == "container" and self.stage_of(f) in ("ready", "active", "review")
        ]
        wiki_health = self._wiki_health_findings(notes)
        return {
            "vault": self.vault.as_posix(),
            "project": {
                "name": self.schema.name,
                "prefix": self.schema.prefix,
                "locale": self.schema.locale,
                "domain": self.schema.domain,
                "repo": self.schema.repo,
                "configFile": self.schema.config_file,
            },
            "schema": self.schema.to_dict(),
            "wikiAreas": self.wiki_areas(),
            "rulesMarkdown": self.schema.rules_markdown,
            "summary": {
                "activeNotes": len(active_notes),
                "activeContainers": len(active_containers),
                "waitingOnHuman": len(self.waiting_on_human(notes)),
                "readyItems": len(ready_items),
                "activeItems": len(active_items),
                "wikiSyncPending": len(self.wiki_queue()),
                "wikiCodeDrift": len(wiki_health["wikiCodeDrift"]),
                "wikiSupersededDecisions": len(wiki_health["wikiSupersededDecisions"]),
                "wikiNeedsReview": len(wiki_health["wikiNeedsReview"]),
            },
            "waitingOnHuman": self.waiting_on_human(notes),
            "activeContainers": active_containers,
            "readyItems": ready_items,
            "activeItems": active_items,
            "wikiSyncPending": self.wiki_queue(),
            "wikiCodeDrift": wiki_health["wikiCodeDrift"],
            "wikiSupersededDecisions": wiki_health["wikiSupersededDecisions"],
            "wikiNeedsReview": wiki_health["wikiNeedsReview"],
        }

    def format_context_markdown(self) -> str:
        """Render a compact Markdown briefing for token-efficient agent startup."""
        ctx = self.context()
        proj = ctx["project"]
        lines = [
            f"# {proj['name']} (`{proj['prefix']}` · `{proj['domain']}` · locale `{proj['locale']}`)",
            f"Vault: `{ctx['vault']}`",
            "",
            "## Configured Types & Statuses",
        ]
        for tname, tspec in ctx["schema"]["types"].items():
            statuses = ", ".join(f"{k}({v})" for k, v in tspec["statuses"].items())
            extras = f" · fields: {', '.join(tspec['extraFields'])}" if tspec["extraFields"] else ""
            lines.append(f"- **{tname}** (`{tspec['role']}`, `{tspec['folder']}/`): {statuses}{extras}")

        if ctx["wikiAreas"]:
            lines.append("")
            lines.append("## Wiki Index")
            for a in sorted(ctx["wikiAreas"], key=lambda x: (-int(x.get("level", 3)), x["name"])):
                sum_part = f" — {a['summary']}" if a.get("summary") else ""
                lines.append(f"- {a['icon']} {a['link']} (`{a.get('wikiType', 'area')}`){sum_part}")

        if ctx["rulesMarkdown"]:
            lines.append("")
            lines.append("## Project Rules (from Project.md)")
            lines.append(ctx["rulesMarkdown"])

        lines.append("")
        lines.append("## Live Status")
        s = ctx["summary"]
        lines.append(
            f"- Active containers: {s['activeContainers']} | Waiting on human: {s['waitingOnHuman']} "
            f"| Ready items: {s['readyItems']} | In progress: {s['activeItems']} | Wiki-sync pending: {s['wikiSyncPending']}"
        )
        cap = 10
        if ctx["waitingOnHuman"]:
            lines.append("\n### Waiting on Human")
            for w in ctx["waitingOnHuman"][:cap]:
                lines.append(f"- [{w['reason']}] `{w['key']}` — {w['title']} (`{w['status']}`)")
            if len(ctx["waitingOnHuman"]) > cap:
                lines.append(f"- … (+{len(ctx['waitingOnHuman']) - cap} more)")
        if ctx["readyItems"]:
            lines.append("\n### Ready Items")
            for r in ctx["readyItems"][:cap]:
                lines.append(f"- `{r.get('key', r['path'])}` — {r.get('title')} (`{r.get('priority')}`)")
            if len(ctx["readyItems"]) > cap:
                lines.append(f"- … (+{len(ctx['readyItems']) - cap} more)")
        if ctx["activeItems"]:
            lines.append("\n### Active Items")
            for a in ctx["activeItems"][:cap]:
                lines.append(f"- `{a.get('key', a['path'])}` — {a.get('title')} (`{a.get('status')}`)")
            if len(ctx["activeItems"]) > cap:
                lines.append(f"- … (+{len(ctx['activeItems']) - cap} more)")
        if ctx["wikiSyncPending"]:
            lines.append("\n### Wiki-Sync Pending")
            for w in ctx["wikiSyncPending"][:cap]:
                lines.append(f"- `{w['path']}` — {w['title']} → {', '.join(w['areas']) or 'no areas'}")
            if len(ctx["wikiSyncPending"]) > cap:
                lines.append(f"- … (+{len(ctx['wikiSyncPending']) - cap} more)")
        if ctx["wikiCodeDrift"]:
            lines.append("\n### Wiki Code Drift")
            for d in ctx["wikiCodeDrift"][:cap]:
                lines.append(f"- {d['link']} — {d['commitCount']} new commit(s) since `{d.get('baseCommit') or 'none'}`")
        if ctx["wikiSupersededDecisions"]:
            lines.append("\n### Wiki References to Superseded ADRs")
            for s_ref in ctx["wikiSupersededDecisions"][:cap]:
                lines.append(
                    f"- `{s_ref['file']}` links {s_ref['decision']} -> replace with {s_ref.get('supersededBy') or 'successor'}"
                )
        if ctx["wikiNeedsReview"]:
            lines.append("\n### Wiki Concept Pages Needing Review")
            for nr in ctx["wikiNeedsReview"][:cap]:
                lines.append(f"- {nr['link']} — {nr.get('reviewReason') or 'child updated'}")
        return "\n".join(lines)

    def brief(self, key: str) -> dict[str, Any]:
        """Task-scoped read-back briefing: target note + ancestor chain (Plan/Project/Goal) + ADRs + matching Wiki."""
        from .wiki import parse_wiki_zones

        self._self_heal_if_needed()
        notes = self.notes()
        t_path, t_fields, t_body, _ = self.find(key, notes)
        t_spec = self.schema.type_for_note(t_fields)
        t_type = t_spec.name if t_spec else str(t_fields.get("type") or "item")
        t_role = self.role_of(t_fields)

        ancestors: list[dict[str, Any]] = []
        seen_paths: set[Path] = {t_path}
        effective_areas: list[str] = list(t_fields.get("areas") or [])
        queue: list[str] = []
        for rel_field in ("parent", "parentPlanId", "project", "release"):
            val = t_fields.get(rel_field)
            if val:
                queue.append(str(val))

        while queue and len(ancestors) < 8:
            ref = queue.pop(0)
            try:
                a_path, a_fields, a_body, _ = self.find(ref, notes)
            except ValueError:
                continue
            if a_path in seen_paths:
                continue
            seen_paths.add(a_path)
            a_spec = self.schema.type_for_note(a_fields)
            for ar in a_fields.get("areas") or []:
                if ar not in effective_areas:
                    effective_areas.append(ar)
            ancestors.append(
                {
                    "id": a_fields.get("key") or a_fields.get("id") or a_path.stem,
                    "path": a_path.as_posix(),
                    "link": wiki_link(a_path),
                    "type": a_spec.name if a_spec else a_fields.get("type"),
                    "title": a_fields.get("title") or a_path.stem,
                    "status": a_fields.get("status"),
                    "stage": self.stage_of(a_fields),
                    "progress": a_fields.get("progress"),
                    "body": a_body.strip(),
                }
            )
            for rel_field in ("parent", "parentPlanId", "project", "release"):
                nxt = a_fields.get(rel_field)
                if nxt:
                    queue.append(str(nxt))

        ancestor_links = {wiki_link(t_path), *(a["link"] for a in ancestors)}
        area_set = set(effective_areas)
        decisions: list[dict[str, Any]] = []
        for p, f, b, _ in notes:
            if f.get("archived") or self.role_of(f) != "decision":
                continue
            if f.get("status") == "superseded" or f.get("supersededBy"):
                continue
            d_areas = set(f.get("areas") or [])
            linked_anc = f.get("parent") in ancestor_links or f.get("project") in ancestor_links
            if (area_set and (d_areas & area_set)) or linked_anc or not area_set:
                decisions.append(
                    {
                        "key": f.get("key") or f.get("id") or p.stem,
                        "link": wiki_link(p),
                        "title": f.get("title") or p.stem,
                        "status": f.get("status"),
                        "areas": list(d_areas),
                        "body": b.strip()[:800],
                    }
                )

        all_areas = self.wiki_areas()
        file_ownership = [str(fo).strip() for fo in (t_fields.get("fileOwnership") or []) if str(fo).strip()]
        is_technical = t_role == "item" or t_type in ("tech-spec",)
        wanted_types = {"code", "architecture", "module", "area"} if is_technical else {"product", "feature", "module", "area"}

        matched_wiki: list[dict[str, Any]] = []
        catalog_wiki: list[dict[str, Any]] = []
        for area in sorted(all_areas, key=lambda x: (-int(x.get("level", 3)), x["name"])):
            is_direct = area["link"] in area_set
            code_overlap = False
            if file_ownership and area.get("codePaths"):
                for fo in file_ownership:
                    fo_prefix = fo.split("*")[0].rstrip("/")
                    for cp in area["codePaths"]:
                        cp_prefix = cp.split("*")[0].rstrip("/")
                        if fo_prefix and cp_prefix and (fo.startswith(cp_prefix) or cp.startswith(fo_prefix)):
                            code_overlap = True
                            break
            is_singleton_strategic = (not is_technical) and area.get("wikiType") in ("product", "feature")
            if is_direct or code_overlap or is_singleton_strategic:
                raw_page = (self.vault / area["path"]).read_text(encoding="utf-8")
                _, page_body = split_note(raw_page)
                zones = parse_wiki_zones(page_body)
                facts_excerpt = (zones.facts or page_body).strip()[:1600]
                matched_wiki.append(
                    {
                        "link": area["link"],
                        "path": area["path"],
                        "name": area["name"],
                        "wikiType": area.get("wikiType"),
                        "level": area.get("level"),
                        "summary": area.get("summary"),
                        "factsExcerpt": facts_excerpt,
                    }
                )
            elif area.get("wikiType") in wanted_types:
                catalog_wiki.append(
                    {
                        "link": area["link"],
                        "wikiType": area.get("wikiType"),
                        "level": area.get("level"),
                        "summary": area.get("summary"),
                    }
                )

        return {
            "target": self.record(t_path, t_fields, t_body.strip()),
            "ancestors": ancestors,
            "effectiveAreas": effective_areas,
            "decisions": decisions,
            "matchedWikiPages": matched_wiki,
            "relatedWikiIndex": catalog_wiki,
        }

    def format_brief_markdown(self, key: str) -> str:
        """Render a concise Markdown task briefing from `pm.brief(key)`."""
        data = self.brief(key)
        t = data["target"]
        t_id = t.get("key") or t.get("id") or t["path"]
        lines = [
            f"# Task Briefing · `{t_id}` — {t.get('title')}",
            f"- Type: `{t.get('type')}` · Status: `{t.get('status')}` (`{t.get('stage')}`) · Priority: `{t.get('priority')}`",
        ]
        if data["effectiveAreas"]:
            lines.append(f"- Wiki Areas: {', '.join(data['effectiveAreas'])}")
        if t.get("body"):
            lines.extend(["", "## Target Description", str(t["body"]).strip()])

        if data["ancestors"]:
            lines.extend(["", "## Parent Chain (Plan → Project → Goal)"])
            for anc in data["ancestors"]:
                pct = f" · {anc['progress']}%" if anc.get("progress") is not None else ""
                lines.append(f"### {anc['link']} (`{anc['type']}` · `{anc['status']}`{pct}) — {anc['title']}")
                if anc.get("body"):
                    lines.append(anc["body"][:900])

        if data["matchedWikiPages"]:
            lines.extend(["", "## Relevant Wiki Knowledge"])
            for wp in data["matchedWikiPages"]:
                lines.append(f"### {wp['link']} (`{wp['wikiType']}`)")
                if wp.get("summary"):
                    lines.append(f"*{wp['summary']}*")
                if wp.get("factsExcerpt"):
                    lines.append(wp["factsExcerpt"])

        if data["decisions"]:
            lines.extend(["", "## Active Decisions (ADRs)"])
            for dec in data["decisions"][:8]:
                lines.append(f"- {dec['link']} (`{dec['status']}`) — {dec['title']}")

        if data["relatedWikiIndex"]:
            lines.extend(["", "## Other Wiki Pages on This Altitude"])
            for cat in data["relatedWikiIndex"][:12]:
                s_txt = f" — {cat['summary']}" if cat.get("summary") else ""
                lines.append(f"- {cat['link']} (`{cat['wikiType']}`){s_txt}")

        return "\n".join(lines).rstrip() + "\n"

    def backfill_shadow_fields(self) -> int:
        """Ensure all managed notes carry up-to-date 'role' and 'stage' frontmatter fields."""
        updated = 0
        with self.locked():
            for path, fields, body, previous in self.notes():
                spec = self.schema.type_for_note(fields)
                if not spec:
                    continue
                expected_role = spec.role
                expected_stage = self.stage_of(fields)
                if fields.get("role") != expected_role or fields.get("stage") != expected_stage:
                    new_fields = dict(fields)
                    new_fields["role"] = expected_role
                    new_fields["stage"] = expected_stage
                    write_note_atomic(self.vault, path, new_fields, body, previous=previous)
                    updated += 1
        return updated

    def doctor(self, *, fix: bool = False, repo: str | Path | None = None) -> dict[str, Any]:
        """Run vault health checks and optional deterministic repairs."""
        from .views import render_views, sync_vault
        from .wiki import find_broken_wikilinks

        fixed: dict[str, Any] | None = None
        if fix:
            fixed = sync_vault(self, dry_run=False)

        notes = self.notes()
        active = [(p, f) for p, f, _, _ in notes if not f.get("archived")]

        missing_folders = [
            folder for folder in self.schema.scan_folders() if not (self.vault / folder).is_dir()
        ]
        stale_shadow = []
        missing_areas = []
        missing_parent = []
        rollup_drift = []
        orphans = []
        active_in_progress = []
        archive_candidates = []
        in_review_without_artifact = []

        for path, fields in active:
            spec = self.schema.type_for_note(fields)
            if not spec:
                continue
            stage = self.stage_of(fields)
            entry = {
                "key": fields.get("key") or path.as_posix(),
                "type": spec.name,
                "status": fields.get("status"),
                "title": fields.get("title"),
            }
            if fields.get("role") != spec.role or fields.get("stage") != stage:
                stale_shadow.append(entry)
            if stage == "terminal" and spec.role in ("container", "item"):
                archive_candidates.append(entry)
                continue
            if spec.name in self.schema.doctor.require_areas_for and not fields.get("areas"):
                missing_areas.append(entry)
            if spec.name in self.schema.doctor.require_parent_for and not fields.get("parent"):
                missing_parent.append(entry)
            if spec.role == "item":
                if not fields.get("parent") and not fields.get("parentPlanId") and not fields.get("project") and not fields.get("areas"):
                    orphans.append(entry)
                if stage == "active":
                    active_in_progress.append(
                        {**entry, "updated": fields.get("updated"), "agentPhase": fields.get("agentPhase")}
                    )
                if stage == "review" and not fields.get("completedArtifact") and not fields.get("landedCommit"):
                    in_review_without_artifact.append(entry)

            if spec.role == "container" and spec.rollup and self.stage_of(fields) != "terminal":
                children = self._direct_rollup_children(path, fields, spec, active)
                expected_pct, _, _, _ = self._compute_container_progress(fields, spec, children)
                if expected_pct is not None and fields.get("progress") != expected_pct:
                    rollup_drift.append(
                        {
                            **entry,
                            "progress": fields.get("progress"),
                            "expectedProgress": expected_pct,
                        }
                    )

        broken_links: list[dict[str, str]] = []
        if self.schema.doctor.check_broken_links:
            scan_files: list[Path] = []
            for top in dict.fromkeys(
                (
                    "Start.md",
                    self.schema.config_file,
                    self.schema.paths.map_file,
                    "Releases.md",
                    "Tracker.md",
                    "Activity.md",
                    "Tickets.md",
                    "Bugs.md",
                    "Tech-Specs.md",
                    "Agentenarbeit.md",
                )
            ):
                p = self.vault / top
                if p.is_file():
                    scan_files.append(p)
            wiki_dir = self.vault / self.schema.paths.wiki
            if wiki_dir.is_dir():
                scan_files.extend(sorted(wiki_dir.rglob("*.md")))
            for path in scan_files:
                rel = path.relative_to(self.vault).as_posix()
                text = path.read_text(encoding="utf-8")
                for target in find_broken_wikilinks(self.vault, text):
                    broken_links.append({"file": rel, "target": target})

        inbox_notes: list[str] = []
        if self.schema.doctor.check_inbox:
            inbox_dir = self.vault / self.schema.paths.inbox
            if inbox_dir.is_dir():
                inbox_notes = sorted(
                    p.relative_to(self.vault).as_posix()
                    for p in inbox_dir.rglob("*.md")
                    if not any(part.startswith(".") or part == "_archive" for part in p.relative_to(inbox_dir).parts)
                )

        # Structural entropy guards: stray root items, accidental Untitled/Unbenannt files, invalid managed notes
        allowed_root_names = {
            "Start.md",
            self.schema.config_file.split("/")[0],
            self.schema.paths.map_file.split("/")[0],
            "Tracker.md",
            "Activity.md",
            "Activity",
            "Tickets.md",
            "Bugs.md",
            "Tech-Specs.md",
            "Agentenarbeit.md",
            "AGENTS.md",
            "CLAUDE.md",
            "README.md",
            "Attachments",
            "Excalidraw",
            self.schema.paths.wiki.split("/")[0],
            self.schema.paths.inbox.split("/")[0],
            self.schema.paths.templates.split("/")[0],
            self.schema.paths.boards.split("/")[0],
            self.schema.paths.state_dir.split("/")[0],
            *(folder.split("/")[0] for folder in self.schema.scan_folders()),
        }
        if "release" in self.schema.types:
            allowed_root_names.add("Releases.md")
        if self.schema.canvas:
            canvas_name = self.schema.canvas.split("/")[0]
            allowed_root_names.add(canvas_name)
            if not canvas_name.endswith(".canvas"):
                allowed_root_names.add(f"{canvas_name}.canvas")

        stray_root_items = sorted(
            item.name + ("/" if item.is_dir() else "")
            for item in self.vault.iterdir()
            if not item.name.startswith(".") and not item.name.startswith("_") and item.name not in allowed_root_names
        )

        untitled_re = re.compile(r"^(untitled|unbenannt)\b", re.I)
        untitled_files = sorted(
            p.relative_to(self.vault).as_posix()
            for p in self.vault.rglob("*")
            if p.is_file()
            and not any(part.startswith(".") for part in p.relative_to(self.vault).parts)
            and untitled_re.search(p.stem)
        )

        invalid_notes: list[dict[str, str]] = []
        seen_managed: set[Path] = set()
        for folder in self.schema.scan_folders():
            base = self.vault / folder
            if not base.is_dir():
                continue
            for p in sorted(base.rglob("*.md")):
                rel = p.relative_to(self.vault)
                if rel in seen_managed or any(part.startswith(".") for part in rel.parts):
                    continue
                seen_managed.add(rel)
                try:
                    fm, _ = split_note(p.read_text(encoding="utf-8"))
                except (ValueError, yaml.YAMLError) as exc:
                    invalid_notes.append({"file": rel.as_posix(), "error": f"YAML error: {exc}"})
                    continue
                spec = self.schema.type_for_note(fm)
                if spec is None:
                    invalid_notes.append({"file": rel.as_posix(), "error": f"Unknown or missing type '{fm.get('type')}'"})
                elif fm.get("status") not in spec.statuses:
                    invalid_notes.append(
                        {"file": rel.as_posix(), "error": f"Invalid status '{fm.get('status')}' for type '{spec.name}'"}
                    )

        views_check = render_views(self, dry_run=True)
        wiki_pending = self.wiki_queue()
        wiki_health = self._wiki_health_findings(notes, repo=repo)

        healthy = (
            not missing_folders
            and not stale_shadow
            and not rollup_drift
            and not broken_links
            and not missing_areas
            and not missing_parent
            and not stray_root_items
            and not untitled_files
            and not invalid_notes
            and not views_check["changedFiles"]
            and not wiki_health["wikiCodeDrift"]
            and not wiki_health["wikiSupersededDecisions"]
        )
        return {
            "healthy": healthy,
            "fixed": fixed,
            "summary": {
                "activeNotes": len(active),
                "missingFolders": len(missing_folders),
                "staleShadowFields": len(stale_shadow),
                "rollupDrift": len(rollup_drift),
                "brokenLinks": len(broken_links),
                "missingAreas": len(missing_areas),
                "missingParent": len(missing_parent),
                "strayRootItems": len(stray_root_items),
                "untitledFiles": len(untitled_files),
                "invalidNotes": len(invalid_notes),
                "inboxNotes": len(inbox_notes),
                "viewsOutOfDate": len(views_check["changedFiles"]),
                "wikiSyncPending": len(wiki_pending),
                "wikiCodeDrift": len(wiki_health["wikiCodeDrift"]),
                "wikiSupersededDecisions": len(wiki_health["wikiSupersededDecisions"]),
                "wikiNeedsReview": len(wiki_health["wikiNeedsReview"]),
                "wikiMissingZones": len(wiki_health["wikiMissingZones"]),
                "orphans": len(orphans),
                "activeInProgress": len(active_in_progress),
                "archiveCandidates": len(archive_candidates),
                "inReviewWithoutArtifact": len(in_review_without_artifact),
            },
            "missingFolders": missing_folders,
            "staleShadowFields": stale_shadow,
            "rollupDrift": rollup_drift,
            "brokenLinks": broken_links,
            "missingAreas": missing_areas,
            "missingParent": missing_parent,
            "strayRootItems": stray_root_items,
            "untitledFiles": untitled_files,
            "invalidNotes": invalid_notes,
            "inboxNotes": inbox_notes,
            "viewsOutOfDate": views_check["changedFiles"],
            "wikiSyncPending": wiki_pending,
            "wikiCodeDrift": wiki_health["wikiCodeDrift"],
            "wikiSupersededDecisions": wiki_health["wikiSupersededDecisions"],
            "wikiNeedsReview": wiki_health["wikiNeedsReview"],
            "wikiMissingZones": wiki_health["wikiMissingZones"],
            "orphans": orphans,
            "activeInProgress": active_in_progress,
            "archiveCandidates": archive_candidates,
            "inReviewWithoutArtifact": in_review_without_artifact,
        }
