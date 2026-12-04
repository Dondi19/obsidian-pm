"""Command-line interface for obpm."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
from typing import Any

import yaml

from . import __version__
from .engine import VaultPM, parse_cli_value
from .init_cmd import init_vault, install_skills, list_domains
from .vault import discover_vault
from .views import render_views, sync_vault


def _parse_kv_pairs(pairs: list[str]) -> dict[str, Any]:
    parsed: dict[str, Any] = {}
    for pair in pairs:
        if "=" not in pair:
            raise ValueError(f"Expected KEY=VALUE for --field, got: '{pair}'")
        key, raw_val = pair.split("=", 1)
        key = key.strip()
        if not key:
            raise ValueError(f"Empty field name in '{pair}'")
        parsed[key] = parse_cli_value(raw_val)
    return parsed


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="obpm",
        description="Schema-driven Obsidian PM & Project Brain CLI for human-AI collaboration.",
    )
    parser.add_argument("--version", action="version", version=f"obpm {__version__}")
    parser.add_argument("--vault", help="Path to the Obsidian PM vault (overrides auto-discovery)")
    sub = parser.add_subparsers(dest="command", required=True)

    # init
    p_init = sub.add_parser("init", help="Initialize a clean Obsidian PM vault")
    p_init.add_argument("target", help="Target directory for the new vault")
    p_init.add_argument("--name", help="Project display name (defaults to folder name)")
    p_init.add_argument("--prefix", default="PRJ", help="Ticket ID prefix (e.g. PRJ, IMM, APP)")
    p_init.add_argument("--start-at", type=int, default=1, help="First ticket number")
    p_init.add_argument("--locale", choices=("en", "de"), default="en", help="Vault language (en or de)")
    p_init.add_argument("--domain", help="Built-in domain template name (see 'obpm domains')")
    p_init.add_argument("--domain-file", type=Path, help="Path to a custom domain .md template")
    p_init.add_argument("--repo", type=Path, help="Optional code repository to write a .obpm-vault pointer into")
    p_init.add_argument("--force", action="store_true", help="Allow writing into a non-empty target folder")

    # domains
    sub.add_parser("domains", help="List available built-in domain .md templates")

    # install-skills
    p_skills = sub.add_parser("install-skills", help="Install the global obsidian-pm skill for agent hosts")
    p_skills.add_argument("--host", action="append", help="Host target: all, agents, codex, claude (repeatable)")
    p_skills.add_argument("--mode", choices=("symlink", "copy"), default="symlink")
    p_skills.add_argument("--force", action="store_true", help="Replace existing installed skill")

    # schema & context
    sub.add_parser("schema", help="Print the parsed Project.md schema for the current vault")
    p_ctx = sub.add_parser("context", help="Single-call briefing (schema, rules, live status) for AI agents")
    p_ctx.add_argument("--format", choices=("json", "markdown"), default="json")

    # list & get & ready & wiki-queue
    p_list = sub.add_parser("list", help="List vault notes with optional filters")
    p_list.add_argument("--type", dest="kind")
    p_list.add_argument("--status")
    p_list.add_argument("--stage", choices=("unstarted", "ready", "active", "review", "terminal"))
    p_list.add_argument("--role", choices=("container", "item", "decision"))
    p_list.add_argument("--parent")
    p_list.add_argument("--area")
    p_list.add_argument("--search")
    p_list.add_argument("--field", action="append", default=[], help="Filter by custom field KEY=VALUE")
    p_list.add_argument("--all", action="store_true", help="Include archived notes")

    p_get = sub.add_parser("get", help="Get a single note (including body) by key, ID, or path")
    p_get.add_argument("key")

    sub.add_parser("ready", help="List actionable items whose dependencies and Gate 1 are satisfied")
    sub.add_parser("wiki-queue", help="List completed notes awaiting wiki prose updates")

    # new
    p_new = sub.add_parser("new", help="Create a new note of any configured type")
    p_new.add_argument("type", help="Configured type from Project.md (e.g. plan, task, decision)")
    p_new.add_argument("title", help="Single-line note title")
    p_new.add_argument("--body", default="", help="Inline Markdown body")
    p_new.add_argument("--body-file", type=Path, help="Read Markdown body from a file")
    p_new.add_argument("--body-stdin", action="store_true", help="Read Markdown body from stdin")
    p_new.add_argument("--status", help="Initial status (must be valid for type)")
    p_new.add_argument("--priority", default="medium")
    p_new.add_argument("--parent", help="Parent container key/ID/path")
    p_new.add_argument("--area", action="append", default=[], help="Wiki area link/name (repeatable)")
    p_new.add_argument("--depends-on", action="append", default=[], help="Dependency key/ID/path (repeatable)")
    p_new.add_argument("--wiki-sync", choices=("pending", "synced", "not-needed"))
    p_new.add_argument("--require-gate2", action="store_true", help="Require human Gate 2 review on completion")
    p_new.add_argument("--field", action="append", default=[], help="Custom frontmatter field KEY=VALUE (repeatable)")

    # update
    p_upd = sub.add_parser("update", help="Update any fields, status, relations, or comments on a note")
    p_upd.add_argument("key")
    p_upd.add_argument("--status")
    p_upd.add_argument("--priority")
    p_upd.add_argument("--parent")
    p_upd.add_argument("--clear-parent", action="store_true")
    p_upd.add_argument("--area", action="append", default=None)
    p_upd.add_argument("--clear-areas", action="store_true")
    p_upd.add_argument("--depends-on", action="append", default=None)
    p_upd.add_argument("--clear-depends-on", action="store_true")
    p_upd.add_argument("--phase")
    p_upd.add_argument("--session")
    p_upd.add_argument("--comment")
    p_upd.add_argument("--wiki-sync", choices=("pending", "synced", "not-needed"))
    p_upd.add_argument("--archive", action="store_true")
    p_upd.add_argument("--unarchive", action="store_true")
    p_upd.add_argument("--field", action="append", default=[], help="Set custom field KEY=VALUE (repeatable)")
    p_upd.add_argument("--unset-field", action="append", default=[], help="Remove custom field KEY (repeatable)")

    # Ergonomic shorthand commands (matching pm.py muscle memory)
    for action, help_txt in (
        ("status", "Set note status (auto-updates stage and ancestor rollups)"),
        ("phase", "Set agentPhase on a note"),
        ("comment", "Append a timestamped comment to a note"),
        ("link-session", "Record an agent session ID on a note"),
        ("wiki-sync", "Set wikiSync state (pending|synced|not-needed)"),
    ):
        p_act = sub.add_parser(action, help=help_txt)
        p_act.add_argument("key")
        p_act.add_argument("value")

    for arch_cmd in ("archive", "unarchive"):
        p_arch = sub.add_parser(arch_cmd, help=f"{arch_cmd.capitalize()} a note")
        p_arch.add_argument("key")

    # start & complete (generic agent lifecycle hooks)
    p_start = sub.add_parser("start", help="Move an item to active stage, set agentPhase=implementing, and optionally link a session")
    p_start.add_argument("key")
    p_start.add_argument("--session", help="Agent session identifier (e.g. agy:123, codex:456)")

    p_comp = sub.add_parser("complete", help="Mark an item completed (or in-review for Gate 2) and roll up ancestors")
    p_comp.add_argument("key")
    p_comp.add_argument("--artifact", help="Result artifact reference (commit SHA, PR URL, document link, etc.)")
    p_comp.add_argument("--require-gate2", action="store_true", help="Hold in review stage for human Gate 2")
    p_comp.add_argument("--comment", help="Optional completion note")

    # sync, render-views, doctor
    p_sync = sub.add_parser("sync", help="Create missing schema folders, backfill shadow fields, rollup, and render views")
    p_sync.add_argument("--dry-run", action="store_true")

    p_rv = sub.add_parser("render-views", help="Refresh OBPM:AUTO-KPI and OBPM:AUTO-MAP blocks")
    p_rv.add_argument("--dry-run", action="store_true")

    p_doc = sub.add_parser("doctor", help="Audit vault health (schema, links, rollups, views, inbox)")
    p_doc.add_argument("--fix", action="store_true", help="Run safe deterministic repairs (sync + rollup + views)")

    sub.add_parser("audit", help="Alias for read-only 'obpm doctor' hygiene audit")

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    try:
        if args.command == "domains":
            print(json.dumps(list_domains(), indent=2, ensure_ascii=False))
            return 0
        if args.command == "install-skills":
            res = install_skills(hosts=args.host, mode=args.mode, force=args.force)
            print(json.dumps(res, indent=2, ensure_ascii=False))
            return 0
        if args.command == "init":
            res = init_vault(
                args.target,
                name=args.name,
                prefix=args.prefix,
                start_at=args.start_at,
                locale=args.locale,
                domain=args.domain,
                domain_file=args.domain_file,
                repo_dir=args.repo,
                force=args.force,
            )
            print(json.dumps(res, indent=2, ensure_ascii=False))
            return 0

        vault_root = discover_vault(args.vault)
        pm = VaultPM(vault_root)

        if args.command == "schema":
            result: Any = pm.schema.to_dict()
        elif args.command == "context":
            if args.format == "markdown":
                print(pm.format_context_markdown())
                return 0
            result = pm.context()
        elif args.command == "list":
            raw_filters = {k: str(v) for k, v in _parse_kv_pairs(args.field).items()} if args.field else None
            result = pm.list(
                kind=args.kind,
                status=args.status,
                stage=args.stage,
                role=args.role,
                parent=args.parent,
                area=args.area,
                search=args.search,
                include_archived=args.all,
                field_filters=raw_filters,
            )
        elif args.command == "get":
            result = pm.get(args.key)
        elif args.command == "ready":
            result = pm.ready()
        elif args.command == "wiki-queue":
            result = pm.wiki_queue()
        elif args.command == "new":
            if args.body_file:
                body = args.body_file.read_text(encoding="utf-8")
            elif args.body_stdin:
                body = sys.stdin.read()
            else:
                body = args.body
            extra = _parse_kv_pairs(args.field) if args.field else {}
            if args.require_gate2:
                extra["requireGate2"] = True
            result = pm.new(
                args.type,
                args.title,
                body=body,
                status=args.status,
                priority=args.priority,
                parent=args.parent,
                depends_on=args.depends_on,
                areas=args.area,
                wiki_sync=args.wiki_sync,
                extra_fields=extra or None,
            )
        elif args.command == "update":
            archived = True if args.archive else (False if args.unarchive else None)
            parent = "" if args.clear_parent else args.parent
            areas = [] if args.clear_areas else args.area
            depends_on = [] if args.clear_depends_on else args.depends_on
            extra = _parse_kv_pairs(args.field) if args.field else None
            result = pm.update(
                args.key,
                status=args.status,
                archived=archived,
                parent=parent,
                depends_on=depends_on,
                areas=areas,
                priority=args.priority,
                phase=args.phase,
                session=args.session,
                comment=args.comment,
                wiki_sync=args.wiki_sync,
                extra_fields=extra,
                unset_fields=args.unset_field or None,
            )
        elif args.command in ("archive", "unarchive"):
            result = pm.update(args.key, archived=args.command == "archive")
        elif args.command in ("status", "phase", "comment", "link-session", "wiki-sync"):
            kw = {
                "status": "status",
                "phase": "phase",
                "comment": "comment",
                "link-session": "session",
                "wiki-sync": "wiki_sync",
            }[args.command]
            result = pm.update(args.key, **{kw: args.value})
        elif args.command == "start":
            result = pm.start(args.key, session=args.session)
        elif args.command == "complete":
            result = pm.complete(
                args.key,
                artifact=args.artifact,
                require_gate2=args.require_gate2,
                comment=args.comment,
            )
        elif args.command == "sync":
            result = sync_vault(pm, dry_run=args.dry_run)
        elif args.command == "render-views":
            result = render_views(pm, dry_run=args.dry_run)
        elif args.command == "doctor":
            result = pm.doctor(fix=args.fix)
        elif args.command == "audit":
            result = pm.doctor(fix=False)
        else:
            parser.error(f"Unhandled command: {args.command}")
            return 2

    except (OSError, ValueError, yaml.YAMLError) as exc:
        print(f"obpm: {exc}", file=sys.stderr)
        return 2

    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
