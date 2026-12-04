"""Project.md schema parser, defaults, and validation."""

from __future__ import annotations

from dataclasses import dataclass, field
import json
from pathlib import Path
import re
from typing import Any

import yaml

STAGES = ("unstarted", "ready", "active", "review", "terminal")
ROLES = ("container", "item", "decision")
DEFAULT_PRIORITIES = ("low", "medium", "high", "critical")
DEFAULT_AGENT_PHASES = ("backlog", "planning", "implementing", "validating", "complete")
DEFAULT_WIKI_SYNC_STATES = ("pending", "synced", "not-needed")

FRONTMATTER_RE = re.compile(r"\A---\r?\n(.*?)\r?\n---(?:\r?\n|\Z)", re.S)
YAML_BLOCK_RE = re.compile(r"```ya?ml[ \t]*\r?\n(.*?)\r?\n```", re.S | re.I)


class MarkdownLoader(yaml.SafeLoader):
    """YAML loader that keeps ISO date strings as plain strings."""


MarkdownLoader.yaml_implicit_resolvers = {
    key: [(tag, pattern) for tag, pattern in rules if tag != "tag:yaml.org,2002:timestamp"]
    for key, rules in yaml.SafeLoader.yaml_implicit_resolvers.items()
}


def split_note(raw: str) -> tuple[dict[str, Any], str]:
    """Split YAML frontmatter and Markdown body."""
    match = FRONTMATTER_RE.match(raw)
    if not match:
        return {}, raw
    fields = yaml.load(match.group(1), Loader=MarkdownLoader)
    if fields is None:
        fields = {}
    if not isinstance(fields, dict):
        raise ValueError("Markdown frontmatter must be a YAML mapping")
    return fields, raw[match.end():]


def render_note(fields: dict[str, Any], body: str) -> str:
    """Serialize frontmatter and body into a Markdown note."""
    properties = yaml.safe_dump(fields, sort_keys=False, allow_unicode=True, width=1000)
    normalized_body = body if not body or body.startswith("\n") else f"\n{body}"
    return f"---\n{properties}---{normalized_body}"


@dataclass(frozen=True)
class TypeSpec:
    name: str
    role: str
    folder: str
    statuses: dict[str, str]
    default_status: str
    numbered: bool = False
    gate1: bool = False
    rollup: bool = False
    auto_complete_with_parent: bool = False
    wiki_sync: bool = False
    template: str | None = None
    embed_board: str | None = None
    extra_fields: tuple[str, ...] = ()
    icon: str = "📄"
    level_aliases: tuple[str, ...] = ()

    def stage_for(self, status: str) -> str:
        if status not in self.statuses:
            allowed = ", ".join(self.statuses.keys())
            raise ValueError(f"Invalid status '{status}' for type '{self.name}'. Allowed: {allowed}")
        return self.statuses[status]

    def first_status_for_stage(self, stage: str) -> str | None:
        for status_name, st in self.statuses.items():
            if st == stage:
                return status_name
        return None

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "role": self.role,
            "folder": self.folder,
            "numbered": self.numbered,
            "defaultStatus": self.default_status,
            "statuses": dict(self.statuses),
            "gate1": self.gate1,
            "rollup": self.rollup,
            "autoCompleteWithParent": self.auto_complete_with_parent,
            "wikiSync": self.wiki_sync,
            "template": self.template,
            "embedBoard": self.embed_board,
            "extraFields": list(self.extra_fields),
            "icon": self.icon,
        }


@dataclass(frozen=True)
class PathConfig:
    wiki: str = "wiki"
    inbox: str = "Inbox"
    templates: str = "Templates"
    boards: str = "Boards"
    state_dir: str = ".pm"
    home_file: str = "wiki/Home.md"
    map_file: str = "wiki/Project-Map.md"


@dataclass(frozen=True)
class DoctorConfig:
    check_broken_links: bool = True
    check_inbox: bool = True
    require_areas_for: tuple[str, ...] = ()
    require_parent_for: tuple[str, ...] = ()


@dataclass(frozen=True)
class ProjectSchema:
    name: str
    prefix: str
    start_at: int = 1
    locale: str = "en"
    domain: str = "general"
    canvas: str | None = None
    config_file: str = "Project.md"
    paths: PathConfig = field(default_factory=PathConfig)
    types: dict[str, TypeSpec] = field(default_factory=dict)
    priorities: tuple[str, ...] = DEFAULT_PRIORITIES
    agent_phases: tuple[str, ...] = DEFAULT_AGENT_PHASES
    wiki_sync_states: tuple[str, ...] = DEFAULT_WIKI_SYNC_STATES
    doctor: DoctorConfig = field(default_factory=DoctorConfig)
    rules_markdown: str = ""
    legacy_mode: bool = False

    def get_type(self, name: str) -> TypeSpec:
        if name in self.types:
            return self.types[name]
        allowed = ", ".join(self.types.keys())
        raise ValueError(f"Unknown type '{name}'. Configured types: {allowed}")

    def type_for_note(self, fields: dict[str, Any]) -> TypeSpec | None:
        raw_type = fields.get("type")
        if not raw_type:
            return None
        # Support Software-Dev / legacy plan + level matching (e.g., type: plan, level: tech-spec)
        level = fields.get("level")
        if level:
            for spec in self.types.values():
                if level in spec.level_aliases:
                    return spec
        if raw_type in self.types:
            return self.types[raw_type]
        return None

    def scan_folders(self) -> list[str]:
        folders: list[str] = []
        for spec in self.types.values():
            folder = spec.folder.strip("/")
            if folder and folder not in folders:
                folders.append(folder)
        return folders

    def decision_folders(self) -> set[str]:
        return {spec.folder.strip("/") for spec in self.types.values() if spec.role == "decision"}

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "prefix": self.prefix,
            "startAt": self.start_at,
            "locale": self.locale,
            "domain": self.domain,
            "canvas": self.canvas,
            "configFile": self.config_file,
            "legacyMode": self.legacy_mode,
            "paths": {
                "wiki": self.paths.wiki,
                "inbox": self.paths.inbox,
                "templates": self.paths.templates,
                "boards": self.paths.boards,
                "stateDir": self.paths.state_dir,
                "homeFile": self.paths.home_file,
                "mapFile": self.paths.map_file,
            },
            "stages": list(STAGES),
            "roles": list(ROLES),
            "priorities": list(self.priorities),
            "agentPhases": list(self.agent_phases),
            "types": {k: v.to_dict() for k, v in self.types.items()},
            "doctor": {
                "checkBrokenLinks": self.doctor.check_broken_links,
                "checkInbox": self.doctor.check_inbox,
                "requireAreasFor": list(self.doctor.require_areas_for),
                "requireParentFor": list(self.doctor.require_parent_for),
            },
        }


def default_minimal_types() -> dict[str, dict[str, Any]]:
    """Minimal schema for a clean Base-Vault: plans, tasks, decisions."""
    return {
        "plan": {
            "role": "container",
            "folder": "plans",
            "icon": "🧩",
            "gate1": True,
            "rollup": True,
            "wikiSync": True,
            "template": "Plan.md",
            "embedBoard": "Boards/Linked.base",
            "statuses": {
                "draft": "unstarted",
                "ready": "ready",
                "in-progress": "active",
                "blocked": "active",
                "in-review": "review",
                "completed": "terminal",
                "cancelled": "terminal",
            },
        },
        "task": {
            "role": "item",
            "folder": "tracker",
            "numbered": True,
            "icon": "☑️",
            "template": "Task.md",
            "statuses": {
                "backlog": "unstarted",
                "to-do": "ready",
                "in-progress": "active",
                "blocked": "active",
                "in-review": "review",
                "done": "terminal",
                "cancelled": "terminal",
            },
        },
        "decision": {
            "role": "decision",
            "folder": "wiki/decisions",
            "icon": "⚖️",
            "template": "Decision.md",
            "statuses": {
                "proposed": "review",
                "accepted": "terminal",
                "superseded": "terminal",
            },
        },
    }


def legacy_webrand_types() -> dict[str, dict[str, Any]]:
    """Compatibility schema when opening a legacy Tools/project.json vault."""
    return {
        "release": {
            "role": "container",
            "folder": "releases",
            "icon": "🚀",
            "gate1": False,
            "rollup": False,
            "embedBoard": "Boards/Release-Scope.base",
            "statuses": {
                "planned": "unstarted",
                "active": "active",
                "shipped": "terminal",
                "archived": "terminal",
            },
        },
        "project": {
            "role": "container",
            "folder": "projects",
            "icon": "📁",
            "gate1": True,
            "rollup": True,
            "wikiSync": True,
            "embedBoard": "Boards/Projekt-Ansicht.base",
            "statuses": {
                "draft": "unstarted",
                "planned": "ready",
                "active": "active",
                "blocked": "active",
                "in-review": "review",
                "completed": "terminal",
                "cancelled": "terminal",
            },
        },
        "plan": {
            "role": "container",
            "folder": "plans/features",
            "icon": "🧩",
            "gate1": True,
            "rollup": True,
            "wikiSync": True,
            "embedBoard": "Boards/Verknüpfte Arbeit.base",
            "levelAliases": ["feature", "product"],
            "statuses": {
                "draft": "unstarted",
                "ready-for-development": "ready",
                "in-development": "active",
                "in-progress": "active",
                "blocked": "active",
                "in-review": "review",
                "completed": "terminal",
                "done": "terminal",
                "rejected": "terminal",
            },
        },
        "tech-spec": {
            "role": "container",
            "folder": "plans/dev",
            "icon": "📐",
            "gate1": True,
            "rollup": True,
            "autoCompleteWithParent": True,
            "embedBoard": "Boards/Verknüpfte Arbeit.base",
            "levelAliases": ["tech-spec", "implementation"],
            "statuses": {
                "draft": "unstarted",
                "ready-for-development": "ready",
                "in-development": "active",
                "in-progress": "active",
                "blocked": "active",
                "in-review": "review",
                "completed": "terminal",
                "done": "terminal",
                "rejected": "terminal",
            },
        },
        "task": {
            "role": "item",
            "folder": "tracker",
            "numbered": True,
            "icon": "☑️",
            "extraFields": ["fileOwnership", "verificationProfiles", "requireGate2", "landedCommit"],
            "statuses": {
                "backlog": "unstarted",
                "open": "ready",
                "to-do": "ready",
                "in-progress": "active",
                "blocked": "active",
                "in-review": "review",
                "done": "terminal",
                "cancelled": "terminal",
            },
        },
        "bug": {
            "role": "item",
            "folder": "tracker",
            "numbered": True,
            "icon": "🐛",
            "extraFields": ["fileOwnership", "verificationProfiles", "requireGate2", "landedCommit"],
            "defaultStatus": "open",
            "statuses": {
                "backlog": "unstarted",
                "open": "ready",
                "to-do": "ready",
                "in-progress": "active",
                "blocked": "active",
                "in-review": "review",
                "done": "terminal",
                "cancelled": "terminal",
            },
        },
        "chore": {
            "role": "item",
            "folder": "tracker",
            "numbered": True,
            "icon": "🔧",
            "extraFields": ["fileOwnership", "verificationProfiles", "requireGate2", "landedCommit"],
            "statuses": {
                "backlog": "unstarted",
                "open": "ready",
                "to-do": "ready",
                "in-progress": "active",
                "blocked": "active",
                "in-review": "review",
                "done": "terminal",
                "cancelled": "terminal",
            },
        },
        "spike": {
            "role": "item",
            "folder": "tracker",
            "numbered": True,
            "icon": "🔬",
            "statuses": {
                "backlog": "unstarted",
                "open": "ready",
                "to-do": "ready",
                "in-progress": "active",
                "blocked": "active",
                "in-review": "review",
                "done": "terminal",
                "cancelled": "terminal",
            },
        },
        "idea": {
            "role": "item",
            "folder": "tracker",
            "numbered": True,
            "icon": "💡",
            "statuses": {
                "backlog": "unstarted",
                "open": "unstarted",
                "to-do": "ready",
                "in-progress": "active",
                "in-review": "review",
                "done": "terminal",
                "cancelled": "terminal",
            },
        },
        "decision": {
            "role": "decision",
            "folder": "wiki/decisions",
            "icon": "⚖️",
            "statuses": {
                "proposed": "review",
                "accepted": "terminal",
                "superseded": "terminal",
            },
        },
    }


def _parse_type_spec(name: str, raw: dict[str, Any]) -> TypeSpec:
    if not isinstance(raw, dict):
        raise ValueError(f"Schema error: type '{name}' must be a mapping")
    role = str(raw.get("role", "item")).strip()
    if role not in ROLES:
        raise ValueError(f"Schema error: type '{name}' has invalid role '{role}'. Allowed: {', '.join(ROLES)}")
    folder = str(raw.get("folder") or (f"{name}s" if role != "decision" else "wiki/decisions")).strip().strip("/")
    raw_statuses = raw.get("statuses")
    if not isinstance(raw_statuses, dict) or not raw_statuses:
        raise ValueError(f"Schema error: type '{name}' must define a non-empty 'statuses' mapping")
    statuses: dict[str, str] = {}
    for status_name, stage in raw_statuses.items():
        st_name = str(status_name).strip()
        st_role = str(stage).strip()
        if st_role not in STAGES:
            raise ValueError(
                f"Schema error: type '{name}' status '{st_name}' maps to invalid stage '{st_role}'. "
                f"Allowed: {', '.join(STAGES)}"
            )
        statuses[st_name] = st_role
    default_status = str(raw.get("defaultStatus") or next(iter(statuses.keys())))
    if default_status not in statuses:
        raise ValueError(f"Schema error: type '{name}' defaultStatus '{default_status}' is not in statuses")
    numbered = bool(raw.get("numbered", role == "item"))
    gate1 = bool(raw.get("gate1", role == "container"))
    rollup = bool(raw.get("rollup", role == "container"))
    auto_complete = bool(raw.get("autoCompleteWithParent", False))
    wiki_sync = bool(raw.get("wikiSync", False))
    template = raw.get("template")
    embed_board = raw.get("embedBoard", "Boards/Linked.base" if role == "container" else None)
    extra_fields = tuple(str(x) for x in (raw.get("extraFields") or []))
    icon = str(raw.get("icon") or ("🧩" if role == "container" else ("⚖️" if role == "decision" else "☑️")))
    level_aliases = tuple(str(x) for x in (raw.get("levelAliases") or []))
    return TypeSpec(
        name=name,
        role=role,
        folder=folder,
        statuses=statuses,
        default_status=default_status,
        numbered=numbered,
        gate1=gate1,
        rollup=rollup,
        auto_complete_with_parent=auto_complete,
        wiki_sync=wiki_sync,
        template=str(template) if template else None,
        embed_board=str(embed_board) if embed_board else None,
        extra_fields=extra_fields,
        icon=icon,
        level_aliases=level_aliases,
    )


def extract_schema_and_rules(body: str) -> tuple[dict[str, Any], str]:
    """Extract the first fenced ```yaml``` block from Project.md and return (schema_dict, prose_rules)."""
    match = YAML_BLOCK_RE.search(body)
    if not match:
        return {}, body.strip()
    parsed = yaml.load(match.group(1), Loader=MarkdownLoader)
    if parsed is None:
        parsed = {}
    if not isinstance(parsed, dict):
        raise ValueError("Project.md YAML schema block must be a mapping")
    before = body[:match.start()]
    after = body[match.end():]
    # Remove an empty "## Schema" heading directly preceding the YAML block from rules prose
    before_cleaned = re.sub(r"(?m)^##\s+Schema\s*$", "", before).strip()
    rules = "\n\n".join(part for part in (before_cleaned, after.strip()) if part).strip()
    return parsed, rules


def load_schema(vault_root: Path) -> ProjectSchema:
    """Load ProjectSchema from Project.md (preferred) or legacy Tools/project.json."""
    project_md = vault_root / "Project.md"
    if project_md.is_file():
        raw = project_md.read_text(encoding="utf-8")
        fm, body = split_note(raw)
        schema_block, rules = extract_schema_and_rules(body)

        name = str(fm.get("name") or schema_block.get("name") or vault_root.name).strip()
        prefix = str(fm.get("prefix") or schema_block.get("prefix") or "PRJ").strip().upper()
        if not re.fullmatch(r"[A-Z][A-Z0-9]{0,9}", prefix):
            raise ValueError(f"Invalid prefix '{prefix}': must start with a letter and be 1-10 alphanumeric chars")
        start_at = int(fm.get("startAt", schema_block.get("startAt", 1)))
        locale = str(fm.get("locale") or schema_block.get("locale") or "en").strip().lower()
        domain = str(fm.get("domain") or schema_block.get("domain") or "general").strip()
        canvas = fm.get("canvas") or schema_block.get("canvas")

        raw_paths = schema_block.get("paths") or {}
        paths = PathConfig(
            wiki=str(raw_paths.get("wiki", "wiki")).strip("/"),
            inbox=str(raw_paths.get("inbox", "Inbox")).strip("/"),
            templates=str(raw_paths.get("templates", "Templates")).strip("/"),
            boards=str(raw_paths.get("boards", "Boards")).strip("/"),
            state_dir=str(raw_paths.get("stateDir", ".pm")).strip("/"),
            home_file=str(raw_paths.get("homeFile", "wiki/Home.md")).strip("/"),
            map_file=str(raw_paths.get("mapFile", "wiki/Project-Map.md")).strip("/"),
        )

        raw_types = schema_block.get("types") or default_minimal_types()
        if not isinstance(raw_types, dict) or not raw_types:
            raise ValueError("Project.md schema 'types' must be a non-empty mapping")
        types = {str(t_name).strip(): _parse_type_spec(str(t_name).strip(), spec) for t_name, spec in raw_types.items()}

        priorities = tuple(str(p) for p in (schema_block.get("priorities") or DEFAULT_PRIORITIES))
        agent_phases = tuple(str(p) for p in (schema_block.get("agentPhases") or DEFAULT_AGENT_PHASES))
        raw_doctor = schema_block.get("doctor") or {}
        doctor = DoctorConfig(
            check_broken_links=bool(raw_doctor.get("checkBrokenLinks", True)),
            check_inbox=bool(raw_doctor.get("checkInbox", True)),
            require_areas_for=tuple(str(x) for x in (raw_doctor.get("requireAreasFor") or [])),
            require_parent_for=tuple(str(x) for x in (raw_doctor.get("requireParentFor") or [])),
        )
        return ProjectSchema(
            name=name,
            prefix=prefix,
            start_at=start_at,
            locale=locale,
            domain=domain,
            canvas=str(canvas) if canvas else None,
            config_file="Project.md",
            paths=paths,
            types=types,
            priorities=priorities,
            agent_phases=agent_phases,
            doctor=doctor,
            rules_markdown=rules,
            legacy_mode=False,
        )

    # Legacy fallback: Tools/project.json (e.g. WeBrand PM compatibility)
    legacy_json = vault_root / "Tools" / "project.json"
    if legacy_json.is_file():
        cfg = json.loads(legacy_json.read_text(encoding="utf-8"))
        types = {k: _parse_type_spec(k, v) for k, v in legacy_webrand_types().items()}
        return ProjectSchema(
            name=str(cfg.get("name") or vault_root.name),
            prefix=str(cfg.get("prefix") or "PRJ").upper(),
            start_at=int(cfg.get("startAt", 1)),
            locale=str(cfg.get("locale", "de")),
            domain="software-development",
            config_file="Tools/project.json",
            paths=PathConfig(state_dir="Tools", map_file="wiki/Projekt-Landkarte.md"),
            types=types,
            rules_markdown="",
            legacy_mode=True,
        )

    raise FileNotFoundError(
        f"No Project.md (or legacy Tools/project.json) found in vault '{vault_root}'. "
        "Run 'obpm init <dir>' to initialize a new vault."
    )
