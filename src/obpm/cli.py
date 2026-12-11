"""Command-line interface for obpm."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import shutil
import sys
from typing import Any

import yaml

from . import __version__
from .engine import VaultPM, parse_cli_value
from .git_sensor import install_post_commit_hook, resolve_repo_path
from .init_cmd import init_vault, install_skills, list_domains
from .vault import discover_vault
from .views import compute_wiki_status, render_views, sync_vault
from .wiki import (
    ack_wiki_page,
    apply_wiki_update,
    build_wiki_context,
    build_wiki_delta,
    create_wiki_page,
    format_post_commit_notice,
    format_wiki_context_markdown,
    format_wiki_delta_markdown,
    get_wiki_page_layout,
    handle_post_commit,
    heal_wiki_pages,
    lint_wiki,
)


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

    # schema, context & brief
    sub.add_parser("schema", help="Print the parsed Project.md schema for the current vault")
    p_ctx = sub.add_parser("context", help="Single-call briefing (schema, rules, live status) for AI agents")
    p_ctx.add_argument("--format", choices=("json", "markdown"), default="json")

    p_brief = sub.add_parser("brief", help="Task-scoped briefing: note + parent chain (Plan/Project/Goal) + ADRs + matching Wiki")
    p_brief.add_argument("key", help="Target ticket, plan, project, or release key/ID/path")
    p_brief.add_argument("--format", choices=("json", "markdown"), default="json")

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
    p_new.add_argument("--supersedes", help="Existing decision key/ID/path superseded by this decision")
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

    # supersede
    p_sup = sub.add_parser("supersede", help="Bidirectionally mark an existing decision as superseded by a newer one")
    p_sup.add_argument("old_key", help="Decision key/ID/path being superseded")
    p_sup.add_argument("new_key", help="Replacement decision key/ID/path")

    # wiki autopilot commands
    p_wiki = sub.add_parser("wiki", help="Self-managing Project Brain (Wiki-Autopilot) commands")
    wiki_sub = p_wiki.add_subparsers(dest="wiki_command", required=True)

    p_wnew = wiki_sub.add_parser("new", help="Create a wiki page from Project.md wikiTypes and refresh wiki/Home.md")
    p_wnew.add_argument("wiki_type", help="Configured wikiType (e.g. area, module, concept, runbook)")
    p_wnew.add_argument("title", help="Single-line wiki page title")
    p_wnew.add_argument("--summary", default="", help="Short card description for wiki/Home.md")
    p_wnew.add_argument("--icon", help="Optional emoji icon override")
    p_wnew.add_argument("--code-path", action="append", default=[], help="Linked code path/glob in repo (repeatable)")
    p_wnew.add_argument("--parent-concept", action="append", default=[], help="Parent concept wiki page (repeatable)")
    p_wnew.add_argument("--folder", help="Optional folder override relative to vault root")
    p_wnew.add_argument("--repo", type=Path, help="Optional Git repo path override")

    p_wctx = wiki_sub.add_parser("context", help="Bundle plan, tasks, ADRs, Inbox, current facts, and Git diff for wiki update")
    p_wctx.add_argument("target", help="Completed plan key/ID/path OR wiki area name/path")
    p_wctx.add_argument("--plan", help="Optional explicit plan key/ID/path when target is a wiki area")
    p_wctx.add_argument("--format", choices=("json", "markdown"), default="json")
    p_wctx.add_argument("--max-diff-lines", type=int, default=300)
    p_wctx.add_argument("--repo", type=Path, help="Optional Git repo path override")

    p_wapp = wiki_sub.add_parser("apply", help="Safely update WIKI-FACTS (or one section) with broken-link and shrink brakes")
    p_wapp.add_argument("page", help="Wiki page name, path, or [[wikilink]]")
    p_wapp_src = p_wapp.add_mutually_exclusive_group(required=True)
    p_wapp_src.add_argument("--facts", help="Inline Markdown content for WIKI-FACTS (or section)")
    p_wapp_src.add_argument("--facts-file", type=Path, help="Read WIKI-FACTS content from file")
    p_wapp_src.add_argument("--facts-stdin", action="store_true", help="Read WIKI-FACTS content from stdin")
    p_wapp.add_argument("--section", help="Target only a specific ## heading inside WIKI-FACTS")
    p_wapp.add_argument("--from-plan", action="append", default=[], help="Completed plan/project/release key/ID/path to mark wikiSync=synced (repeatable)")
    p_wapp.add_argument("--from-ticket", action="append", default=[], help="Completed ticket key/ID/path merged into this page (repeatable)")
    p_wapp.add_argument("--archive-inbox", action="append", default=[], help="Inbox note path to move into Inbox/_archive/ (repeatable)")
    p_wapp.add_argument("--summary", help="Optional updated card summary for wiki/Home.md")
    p_wapp.add_argument("--reason", help="Optional short change note for central wiki/Log.md")
    p_wapp.add_argument("--allow-shrink", action="store_true", help="Confirm intentional major content removal (>40%% shrink)")
    p_wapp.add_argument("--allow-link-removal", action="store_true", help="Confirm intentional removal of existing [[Wikilinks]]")
    p_wapp.add_argument("--repo", type=Path, help="Optional Git repo path override")

    p_wdelta = wiki_sub.add_parser("delta", help="Karpathy Index-First overview: full 5-layer wiki index + all unprocessed deltas")
    p_wdelta.add_argument("--format", choices=("json", "markdown"), default="json")
    p_wdelta.add_argument("--repo", type=Path, help="Optional Git repo path override")

    p_wack = wiki_sub.add_parser("ack", help="Acknowledge code drift, review flags, or trivial tickets/plans without rewriting WIKI-FACTS")
    p_wack.add_argument("page", nargs="?", help="Optional wiki page name/path to stamp verifiedCommit=HEAD & clear needsReview")
    p_wack.add_argument("--from-plan", action="append", default=[], help="Plan/project/release to mark synced/not-needed (repeatable)")
    p_wack.add_argument("--from-ticket", action="append", default=[], help="Trivial ticket to mark wikiSync=not-needed/synced (repeatable)")
    p_wack.add_argument("--reason", default="", help="Short audit note recorded in wiki/Log.md")
    p_wack.add_argument("--repo", type=Path, help="Optional Git repo path override")

    p_wlint = wiki_sub.add_parser("lint", help="Karpathy graph-hygiene audit (orphan pages, oversized split candidates, broken/stale links)")
    p_wlint.add_argument("--max-lines", type=int, default=220, help="Line threshold for flagging oversized split candidates")
    p_wlint.add_argument("--repo", type=Path, help="Optional Git repo path override")

    p_wlay = wiki_sub.add_parser("layout", help="Inspect the active Baustein layout (OBPM:LAYOUT override or wikiType default) of a wiki page")
    p_wlay.add_argument("page", help="Wiki page name, path, or [[wikilink]]")

    p_wheal = wiki_sub.add_parser("heal", help="Gently add missing metadata and empty protected zones without touching prose")
    p_wheal.add_argument("--dry-run", action="store_true")

    p_wstat = wiki_sub.add_parser("status", help="Show live traffic-light status (green/yellow/red) for all wiki areas")
    p_wstat.add_argument("--repo", type=Path, help="Optional Git repo path override")

    p_wcommit = wiki_sub.add_parser("on-commit", help="Post-commit trigger: detect code drift and refresh wiki views")
    p_wcommit.add_argument("--repo", type=Path, help="Optional Git repo path override")
    p_wcommit.add_argument("--quiet", action="store_true", help="Print concise notice only when drift is detected")

    p_whook = wiki_sub.add_parser("install-hook", help="Install an idempotent Git post-commit hook in the linked repo")
    p_whook.add_argument("--repo", type=Path, help="Optional Git repo path override")

    # sync, render-views, doctor
    p_sync = sub.add_parser("sync", help="Create missing schema folders, backfill shadow fields, rollup, and render views")
    p_sync.add_argument("--dry-run", action="store_true")

    p_rv = sub.add_parser("render-views", help="Refresh OBPM:AUTO-KPI, OBPM:AUTO-MAP, and OBPM:AUTO-WIKI-HOME blocks")
    p_rv.add_argument("--dry-run", action="store_true")

    p_doc = sub.add_parser("doctor", help="Audit vault health (schema, links, rollups, views, inbox, wiki drift)")
    p_doc.add_argument("--fix", action="store_true", help="Run safe deterministic repairs (sync + rollup + views)")
    p_doc.add_argument("--repo", type=Path, help="Optional Git repo path override for code-drift check")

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
        elif args.command == "brief":
            if args.format == "markdown":
                print(pm.format_brief_markdown(args.key))
                return 0
            result = pm.brief(args.key)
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
                supersedes=args.supersedes,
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
        elif args.command == "supersede":
            result = pm.supersede(args.old_key, args.new_key)
        elif args.command == "wiki":
            if args.wiki_command == "new":
                parent_arg: str | list[str] | None = None
                if args.parent_concept:
                    parent_arg = args.parent_concept[0] if len(args.parent_concept) == 1 else args.parent_concept
                result = create_wiki_page(
                    pm,
                    args.wiki_type,
                    args.title,
                    summary=args.summary,
                    icon=args.icon,
                    code_paths=args.code_path,
                    parent_concept=parent_arg,
                    folder=args.folder,
                    repo=args.repo,
                )
            elif args.wiki_command == "context":
                bundle = build_wiki_context(
                    pm,
                    args.target,
                    plan=args.plan,
                    repo=args.repo,
                    max_diff_lines=args.max_diff_lines,
                )
                if args.format == "markdown":
                    print(format_wiki_context_markdown(bundle))
                    return 0
                result = bundle
            elif args.wiki_command == "apply":
                if args.facts_file:
                    facts_md = args.facts_file.read_text(encoding="utf-8")
                elif args.facts_stdin:
                    facts_md = sys.stdin.read()
                else:
                    facts_md = args.facts
                result = apply_wiki_update(
                    pm,
                    args.page,
                    facts_md,
                    section=args.section,
                    from_plan=args.from_plan,
                    from_tickets=args.from_ticket,
                    archive_inbox=args.archive_inbox,
                    summary=args.summary,
                    allow_shrink=args.allow_shrink,
                    allow_link_removal=args.allow_link_removal,
                    reason=args.reason,
                    repo=args.repo,
                )
            elif args.wiki_command == "delta":
                delta_bundle = build_wiki_delta(pm, repo=args.repo)
                if args.format == "markdown":
                    print(format_wiki_delta_markdown(delta_bundle))
                    return 0
                result = delta_bundle
            elif args.wiki_command == "ack":
                result = ack_wiki_page(
                    pm,
                    args.page,
                    reason=args.reason,
                    from_plan=args.from_plan,
                    from_tickets=args.from_ticket,
                    repo=args.repo,
                )
            elif args.wiki_command == "lint":
                result = lint_wiki(pm, max_lines=args.max_lines, repo=args.repo)
            elif args.wiki_command == "layout":
                result = get_wiki_page_layout(pm, args.page)
            elif args.wiki_command == "heal":
                result = heal_wiki_pages(pm, dry_run=args.dry_run)
            elif args.wiki_command == "status":
                result = compute_wiki_status(pm, repo=args.repo)
            elif args.wiki_command == "on-commit":
                result = handle_post_commit(pm, repo=args.repo)
                if args.quiet:
                    notice = format_post_commit_notice(result, pm.vault)
                    if notice:
                        print(notice)
                    return 0
            elif args.wiki_command == "install-hook":
                obpm_bin = shutil.which("obpm") or sys.argv[0]
                if args.repo:
                    repo_path = resolve_repo_path(pm.vault, pm.schema.repo, args.repo, pm.schema.repos)
                    if repo_path is None:
                        raise ValueError(f"Linked Git repository not found: {args.repo}")
                    result = install_post_commit_hook(repo_path, pm.vault, obpm_bin=obpm_bin)
                else:
                    all_cfg = pm.schema.all_repos()
                    installed_list = []
                    seen_dirs: set[Path] = set()
                    for alias, r_raw in all_cfg.items():
                        rp = resolve_repo_path(pm.vault, r_raw, None, pm.schema.repos)
                        if rp is not None and rp not in seen_dirs:
                            seen_dirs.add(rp)
                            res_one = install_post_commit_hook(rp, pm.vault, obpm_bin=obpm_bin)
                            res_one["alias"] = alias
                            installed_list.append(res_one)
                    if not installed_list:
                        raise ValueError(
                            "No linked Git repository found. Set 'repo' or 'repos' in Project.md or pass --repo <path>."
                        )
                    result = installed_list[0] if len(installed_list) == 1 else {"repos": installed_list, **installed_list[0]}
            else:
                parser.error(f"Unhandled wiki command: {args.wiki_command}")
                return 2
        elif args.command == "sync":
            result = sync_vault(pm, dry_run=args.dry_run)
        elif args.command == "render-views":
            result = render_views(pm, dry_run=args.dry_run)
        elif args.command == "doctor":
            result = pm.doctor(fix=args.fix, repo=args.repo)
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
