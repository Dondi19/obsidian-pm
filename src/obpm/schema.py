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
class LayoutBlockSpec:
    block: str = "prose"
    heading: str = ""
    purpose: str = ""
    sources: tuple[str, ...] = ()
    embed: str | None = None

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {"block": self.block}
        if self.heading:
            data["heading"] = self.heading
        if self.purpose:
            data["purpose"] = self.purpose
        if self.sources:
            data["from"] = list(self.sources)
        if self.embed:
            data["embed"] = self.embed
        return data


def parse_layout_blocks(raw_items: Any) -> tuple[LayoutBlockSpec, ...]:
    """Parse a declarative block layout list from Project.md or `<!-- OBPM:LAYOUT -->`."""
    if not raw_items:
        return ()
    if not isinstance(raw_items, (list, tuple)):
        raise ValueError("Layout definition must be a YAML list of block mappings or strings")
    blocks: list[LayoutBlockSpec] = []
    known_headless = {"hero", "kpi-row", "wiki-grid", "board", "adr-table", "children-grid"}
    for entry in raw_items:
        if isinstance(entry, str):
            token = entry.strip()
            if not token:
                continue
            if token in known_headless:
                blocks.append(LayoutBlockSpec(block=token))
            else:
                blocks.append(LayoutBlockSpec(block="prose", heading=token))
            continue
        if not isinstance(entry, dict):
            raise ValueError("Each layout item must be a mapping or string")
        block = str(entry.get("block") or "prose").strip() or "prose"
        heading = str(entry.get("heading") or "").strip()
        purpose = str(entry.get("purpose") or "").strip()
        raw_from = entry.get("from") if "from" in entry else entry.get("sources")
        if isinstance(raw_from, str):
            sources = (raw_from.strip(),) if raw_from.strip() else ()
        elif isinstance(raw_from, (list, tuple)):
            sources = tuple(str(s).strip() for s in raw_from if str(s).strip())
        else:
            sources = ()
        embed = str(entry["embed"]).strip() if entry.get("embed") else None
        blocks.append(
            LayoutBlockSpec(
                block=block,
                heading=heading,
                purpose=purpose,
                sources=sources,
                embed=embed,
            )
        )
    return tuple(blocks)


@dataclass(frozen=True)
class WikiTypeSpec:
    name: str
    label: str = ""
    folder: str = "wiki"
    singleton_file: str | None = None
    level: int = 1
    graph_role: str = "leaf"
    icon: str = "📄"
    callout: str = "info"
    triggers: tuple[str, ...] = ()
    context_sources: tuple[str, ...] = ()
    style_hint: str = ""
    sections: tuple[str, ...] = ()
    default_layout: tuple[LayoutBlockSpec, ...] = ()
    embed_board: str | None = "Boards/Linked.base"

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "label": self.label or self.name.capitalize(),
            "folder": self.folder,
            "singletonFile": self.singleton_file,
            "level": self.level,
            "graphRole": self.graph_role,
            "icon": self.icon,
            "callout": self.callout,
            "triggers": list(self.triggers),
            "contextSources": list(self.context_sources),
            "styleHint": self.style_hint,
            "sections": list(self.sections),
            "defaultLayout": [b.to_dict() for b in self.default_layout],
            "embedBoard": self.embed_board,
        }


@dataclass(frozen=True)
class PathConfig:
    wiki: str = "wiki"
    inbox: str = "Inbox"
    templates: str = "Templates"
    boards: str = "Boards"
    state_dir: str = ".pm"
    home_file: str = "wiki/Home.md"
    map_file: str = "Projects.md"
    log_file: str = "wiki/Log.md"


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
    repo: str | None = None
    repos: dict[str, str] = field(default_factory=dict)
    config_file: str = "Project.md"
    paths: PathConfig = field(default_factory=PathConfig)
    types: dict[str, TypeSpec] = field(default_factory=dict)
    wiki_types: dict[str, WikiTypeSpec] = field(default_factory=dict)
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

    def get_wiki_type(self, name: str) -> WikiTypeSpec:
        if name in self.wiki_types:
            return self.wiki_types[name]
        if name == "concept" and "architecture" in self.wiki_types:
            return self.wiki_types["architecture"]
        allowed = ", ".join(self.wiki_types.keys())
        raise ValueError(f"Unknown wiki type '{name}'. Configured wikiTypes: {allowed}")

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

    def strict_wiki_discovery(self) -> bool:
        """True when all wikiTypes use dedicated subfolders or singleton files (no root `wiki/` catch-all)."""
        wiki_root = self.paths.wiki.strip("/")
        for spec in self.wiki_types.values():
            if spec.singleton_file:
                continue
            if spec.folder.strip("/") == wiki_root:
                return False
        return bool(self.wiki_types)

    def all_repos(self) -> dict[str, str]:
        """Return all configured Git repositories as {alias: path}."""
        out: dict[str, str] = {}
        if self.repo and self.repo not in self.repos.values():
            out["default"] = self.repo
        for k, v in self.repos.items():
            if v:
                out[k] = v
        return out

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "prefix": self.prefix,
            "startAt": self.start_at,
            "locale": self.locale,
            "domain": self.domain,
            "canvas": self.canvas,
            "repo": self.repo,
            "repos": dict(self.repos),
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
                "logFile": self.paths.log_file,
            },
            "stages": list(STAGES),
            "roles": list(ROLES),
            "priorities": list(self.priorities),
            "agentPhases": list(self.agent_phases),
            "types": {k: v.to_dict() for k, v in self.types.items()},
            "wikiTypes": {k: v.to_dict() for k, v in self.wiki_types.items()},
            "doctor": {
                "checkBrokenLinks": self.doctor.check_broken_links,
                "checkInbox": self.doctor.check_inbox,
                "requireAreasFor": list(self.doctor.require_areas_for),
                "requireParentFor": list(self.doctor.require_parent_for),
            },
        }


def software_wiki_types(locale: str = "en", wiki_folder: str = "wiki") -> dict[str, dict[str, Any]]:
    """5-tier Project Management & Karpathy Wiki hierarchy mirrored to Releases -> Projects -> Plans -> Tickets/Git."""
    base = wiki_folder.strip("/") or "wiki"
    if locale == "de":
        return {
            "code": {
                "label": "1. Code & Mechanismen",
                "folder": f"{base}/code",
                "level": 1,
                "graphRole": "leaf",
                "icon": "💻",
                "callout": "tip",
                "triggers": ["git-drift", "ticket-sync", "adr-change"],
                "contextSources": ["git-diff", "tickets", "adrs", "inbox"],
                "styleHint": "Karpathischer Baustein: konkreter technischer Mechanismus, Schlüsseldateien, Parameter und Invarianten. Kein Marketing-/Nutzer-Fließtext.",
                "embedBoard": "Boards/Linked.base",
                "defaultLayout": [
                    {"block": "hero", "purpose": "Mechanismus und Verantwortung in 2 Sätzen"},
                    {"heading": "Funktionsweise & Ablauf", "block": "mermaid", "from": ["git-diff", "tickets"]},
                    {"heading": "Technische Bausteine & Dateien", "block": "table", "from": ["git-diff", "tickets"]},
                    {"heading": "Invarianten & Randfälle", "block": "callout-important", "from": ["adrs", "tickets"]},
                ],
            },
            "architecture": {
                "label": "2. Architektur",
                "folder": f"{base}/architecture",
                "level": 2,
                "graphRole": "hub",
                "icon": "🏛️",
                "callout": "note",
                "triggers": ["child-update", "ticket-sync", "adr-change"],
                "contextSources": ["child-facts", "tickets", "adrs"],
                "styleHint": "Verifiziertes Systembild: Mermaid-Diagramme (mit [[wiki/code/...]]-Verweisen) und klare Erklärung des aktuellen Zusammenspiels.",
                "embedBoard": "Boards/Linked.base",
                "defaultLayout": [
                    {"block": "hero", "purpose": "Systemgrenzen und aktueller verifizierter Architekturstand"},
                    {"heading": "System-Topologie & Datenfluss", "block": "mermaid", "from": ["child-facts", "adrs"]},
                    {"heading": "Zusammenspiel & Code-Verweise", "block": "table", "from": ["child-facts", "tickets"]},
                    {"heading": "Architektur-Invarianten", "block": "callout-important", "from": ["adrs"]},
                ],
            },
            "module": {
                "label": "3. Module",
                "folder": f"{base}/modules",
                "level": 3,
                "graphRole": "leaf",
                "icon": "🧩",
                "callout": "info",
                "triggers": ["plan-sync", "adr-change"],
                "contextSources": ["plans", "child-facts", "adrs"],
                "styleHint": "Technischer Produkt-Teil: Verantwortung des Subsystems, Schnittstellen, zugehörige Code-Mechanismen und umgesetzte Pläne.",
                "embedBoard": "Boards/Linked.base",
                "defaultLayout": [
                    {"block": "hero", "purpose": "Technischer Produkt-Teil und Systemverantwortung"},
                    {"heading": "Technische Bestandteile & Schnittstellen", "block": "table", "from": ["plans", "child-facts"]},
                    {"heading": "Modul-Ablauf", "block": "mermaid", "from": ["plans"]},
                    {"heading": "Regeln & Abgrenzung", "block": "callout-important", "from": ["adrs", "plans"]},
                ],
            },
            "feature": {
                "label": "4. Features & Roadmap",
                "folder": base,
                "singletonFile": f"{base}/Features.md",
                "level": 4,
                "graphRole": "singleton",
                "icon": "✨",
                "callout": "example",
                "triggers": ["project-sync"],
                "contextSources": ["projects", "module-summaries"],
                "styleHint": "Funktionale Produkt-Roadmap aus den Projekten: Was bereits verfügbar ist und welche Funktionalitäten durch laufende/geplante Projekte hinzukommen.",
                "embedBoard": "Boards/Projects.base",
                "defaultLayout": [
                    {"block": "hero", "purpose": "Funktionaler Ausbaupfad des Produkts (Ist + Kommend)"},
                    {"heading": "Funktions-Landkarte", "block": "mermaid", "from": ["projects"]},
                    {"heading": "Bereits verfügbar & In Umsetzung / Geplant", "block": "table", "from": ["projects", "module-summaries"]},
                ],
            },
            "product": {
                "label": "5. Produkt",
                "folder": base,
                "singletonFile": f"{base}/Produkt.md",
                "level": 5,
                "graphRole": "singleton",
                "icon": "📦",
                "callout": "success",
                "triggers": ["release-sync", "adr-change"],
                "contextSources": ["releases", "projects", "adrs"],
                "styleHint": "Reiner ausgelieferter Ist-Stand aus erreichten Goals/Releases: Alles, was das Produkt heute verifiziert schon kann (keine Zukunftsmusik).",
                "embedBoard": None,
                "defaultLayout": [
                    {"block": "hero", "purpose": "Was das Produkt ist und heute verifiziert leistet"},
                    {"heading": "Kernfähigkeiten", "block": "wiki-grid", "from": ["releases", "projects"]},
                    {"heading": "Ausgelieferter Funktionsumfang nach Meilenstein", "block": "table", "from": ["releases"]},
                    {"heading": "Produkt-Prinzipien", "block": "callout-important", "from": ["adrs"]},
                ],
            },
        }
    return {
        "code": {
            "label": "1. Code & Mechanisms",
            "folder": f"{base}/code",
            "level": 1,
            "graphRole": "leaf",
            "icon": "💻",
            "callout": "tip",
            "triggers": ["git-drift", "ticket-sync", "adr-change"],
            "contextSources": ["git-diff", "tickets", "adrs", "inbox"],
            "styleHint": "Karpathy building block: concrete technical mechanism, key files, parameters, and invariants. No user-marketing prose.",
            "embedBoard": "Boards/Linked.base",
            "defaultLayout": [
                {"block": "hero", "purpose": "Mechanism and responsibility in 2 sentences"},
                {"heading": "Mechanism & Flow", "block": "mermaid", "from": ["git-diff", "tickets"]},
                {"heading": "Technical Components & Files", "block": "table", "from": ["git-diff", "tickets"]},
                {"heading": "Invariants & Edge Cases", "block": "callout-important", "from": ["adrs", "tickets"]},
            ],
        },
        "architecture": {
            "label": "2. Architecture",
            "folder": f"{base}/architecture",
            "level": 2,
            "graphRole": "hub",
            "icon": "🏛️",
            "callout": "note",
            "triggers": ["child-update", "ticket-sync", "adr-change"],
            "contextSources": ["child-facts", "tickets", "adrs"],
            "styleHint": "Verified system picture: Mermaid diagrams (linked to [[wiki/code/...]] entries) and clear explanation of the current state.",
            "embedBoard": "Boards/Linked.base",
            "defaultLayout": [
                {"block": "hero", "purpose": "System boundaries and verified architectural state"},
                {"heading": "System Topology & Data Flow", "block": "mermaid", "from": ["child-facts", "adrs"]},
                {"heading": "Component Interaction & Code Links", "block": "table", "from": ["child-facts", "tickets"]},
                {"heading": "Architectural Invariants", "block": "callout-important", "from": ["adrs"]},
            ],
        },
        "module": {
            "label": "3. Modules",
            "folder": f"{base}/modules",
            "level": 3,
            "graphRole": "leaf",
            "icon": "🧩",
            "callout": "info",
            "triggers": ["plan-sync", "adr-change"],
            "contextSources": ["plans", "child-facts", "adrs"],
            "styleHint": "Technical product subsystem: responsibility, interfaces, backing code mechanisms, and completed plans.",
            "embedBoard": "Boards/Linked.base",
            "defaultLayout": [
                {"block": "hero", "purpose": "Technical product part and responsibility"},
                {"heading": "Technical Parts & Interfaces", "block": "table", "from": ["plans", "child-facts"]},
                {"heading": "Module Flow", "block": "mermaid", "from": ["plans"]},
                {"heading": "Rules & Boundaries", "block": "callout-important", "from": ["adrs", "plans"]},
            ],
        },
        "feature": {
            "label": "4. Features & Roadmap",
            "folder": base,
            "singletonFile": f"{base}/Features.md",
            "level": 4,
            "graphRole": "singleton",
            "icon": "✨",
            "callout": "example",
            "triggers": ["project-sync"],
            "contextSources": ["projects", "module-summaries"],
            "styleHint": "Functional roadmap driven by projects: capabilities that already exist today and capabilities coming through active/planned projects.",
            "embedBoard": "Boards/Projects.base",
            "defaultLayout": [
                {"block": "hero", "purpose": "Functional evolution of the product (Current + Upcoming)"},
                {"heading": "Capability Roadmap", "block": "mermaid", "from": ["projects"]},
                {"heading": "Available Today & Upcoming via Projects", "block": "table", "from": ["projects", "module-summaries"]},
            ],
        },
        "product": {
            "label": "5. Product",
            "folder": base,
            "singletonFile": f"{base}/Product.md",
            "level": 5,
            "graphRole": "singleton",
            "icon": "📦",
            "callout": "success",
            "triggers": ["release-sync", "adr-change"],
            "contextSources": ["releases", "projects", "adrs"],
            "styleHint": "Pure shipped product truth from achieved Goals/Releases: everything the product verifiably already does today.",
            "embedBoard": None,
            "defaultLayout": [
                {"block": "hero", "purpose": "What the product is and verifiably does today"},
                {"heading": "Core Capabilities", "block": "wiki-grid", "from": ["releases", "projects"]},
                {"heading": "Shipped Scope by Milestone", "block": "table", "from": ["releases"]},
                {"heading": "Product Principles", "block": "callout-important", "from": ["adrs"]},
            ],
        },
    }


def default_wiki_types(locale: str = "en", wiki_folder: str = "wiki") -> dict[str, dict[str, Any]]:
    """Default declarative wiki page formats when wikiTypes is omitted from Project.md."""
    base = wiki_folder.strip("/") or "wiki"
    sw = software_wiki_types(locale, base)
    if locale == "de":
        area_spec = {
            "label": "Wissensbereiche",
            "folder": base,
            "level": 3,
            "graphRole": "leaf",
            "icon": "📚",
            "callout": "info",
            "triggers": ["plan-sync", "git-drift", "adr-change"],
            "contextSources": ["plans", "git-diff", "tickets", "adrs", "inbox"],
            "embedBoard": "Boards/Linked.base",
            "sections": ["Überblick", "Aktueller Stand", "Wichtige Regeln & Rahmenbedingungen"],
        }
    else:
        area_spec = {
            "label": "Knowledge Areas",
            "folder": base,
            "level": 3,
            "graphRole": "leaf",
            "icon": "📚",
            "callout": "info",
            "triggers": ["plan-sync", "git-drift", "adr-change"],
            "contextSources": ["plans", "git-diff", "tickets", "adrs", "inbox"],
            "embedBoard": "Boards/Linked.base",
            "sections": ["Overview", "Current State", "Key Rules & Constraints"],
        }
    # Minimal/custom domains omit singleton files by default unless explicitly declared in Project.md
    return {
        "area": area_spec,
        "code": sw["code"],
        "architecture": sw["architecture"],
        "module": {
            **sw["module"],
            "triggers": ["plan-sync", "git-drift", "adr-change"],
            "contextSources": ["plans", "git-diff", "child-facts", "adrs", "inbox"],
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


_DEFAULT_LEVEL_BY_WIKI_TYPE = {
    "code": 1,
    "architecture": 2,
    "concept": 2,
    "module": 3,
    "area": 3,
    "runbook": 3,
    "feature": 4,
    "product": 5,
}

_DEFAULT_TRIGGERS_BY_WIKI_TYPE: dict[str, tuple[str, ...]] = {
    "code": ("git-drift", "ticket-sync", "adr-change"),
    "architecture": ("child-update", "ticket-sync", "adr-change"),
    "concept": ("child-update", "ticket-sync", "adr-change"),
    "module": ("plan-sync", "adr-change"),
    "feature": ("project-sync",),
    "product": ("release-sync", "adr-change"),
}

_DEFAULT_CONTEXT_BY_WIKI_TYPE: dict[str, tuple[str, ...]] = {
    "code": ("git-diff", "tickets", "adrs", "inbox"),
    "architecture": ("child-facts", "tickets", "adrs"),
    "concept": ("child-facts", "tickets", "adrs"),
    "module": ("plans", "child-facts", "adrs"),
    "feature": ("projects", "module-summaries"),
    "product": ("releases", "projects", "adrs"),
}


def _parse_wiki_type_spec(name: str, raw: dict[str, Any], default_folder: str = "wiki") -> WikiTypeSpec:
    if not isinstance(raw, dict):
        raise ValueError(f"Schema error: wikiType '{name}' must be a mapping")
    singleton_raw = raw.get("singletonFile") or raw.get("file")
    singleton_file = str(singleton_raw).strip().strip("/") if singleton_raw else None
    if singleton_file and not singleton_file.endswith(".md"):
        singleton_file = f"{singleton_file}.md"

    default_sub = default_folder
    if not singleton_file and "folder" not in raw and name in ("code", "architecture", "module"):
        sub_name = "modules" if name == "module" else name
        default_sub = f"{default_folder.strip('/')}/{sub_name}"
    folder = (
        str(Path(singleton_file).parent.as_posix())
        if singleton_file and "folder" not in raw
        else str(raw.get("folder") or default_sub).strip().strip("/") or "wiki"
    )
    label = str(raw.get("label") or "").strip()
    level = int(raw.get("level", _DEFAULT_LEVEL_BY_WIKI_TYPE.get(name, 3)))
    default_role = "singleton" if singleton_file else ("hub" if name in ("architecture", "concept") else "leaf")
    graph_role = str(raw.get("graphRole") or default_role).strip()
    if graph_role not in ("leaf", "hub", "singleton"):
        raise ValueError(f"Schema error: wikiType '{name}' graphRole must be leaf, hub, or singleton")

    icon = str(raw.get("icon") or "📄")
    callout = str(raw.get("callout") or "info").strip() or "info"
    style_hint = str(raw.get("styleHint") or "").strip()

    raw_triggers = raw.get("triggers")
    if raw_triggers is None:
        triggers = _DEFAULT_TRIGGERS_BY_WIKI_TYPE.get(name, ("plan-sync", "git-drift", "adr-change"))
    else:
        if not isinstance(raw_triggers, (list, tuple)):
            raise ValueError(f"Schema error: wikiType '{name}' triggers must be a list")
        triggers = tuple(str(t).strip() for t in raw_triggers if str(t).strip())

    raw_ctx = raw.get("contextSources")
    if raw_ctx is None:
        context_sources = _DEFAULT_CONTEXT_BY_WIKI_TYPE.get(name, ("plans", "git-diff", "tickets", "adrs", "inbox"))
    else:
        if not isinstance(raw_ctx, (list, tuple)):
            raise ValueError(f"Schema error: wikiType '{name}' contextSources must be a list")
        context_sources = tuple(str(c).strip() for c in raw_ctx if str(c).strip())

    raw_sections = raw.get("sections") or []
    if not isinstance(raw_sections, (list, tuple)):
        raise ValueError(f"Schema error: wikiType '{name}' sections must be a list")
    explicit_sections = tuple(str(s).strip() for s in raw_sections if str(s).strip())

    default_layout = parse_layout_blocks(raw.get("defaultLayout") or raw.get("layout"))
    if not default_layout and explicit_sections:
        default_layout = tuple(LayoutBlockSpec(block="prose", heading=sec) for sec in explicit_sections)

    if explicit_sections:
        sections = explicit_sections
    else:
        sections = tuple(b.heading for b in default_layout if b.heading and b.block != "human-notes")

    embed_board = raw.get("embedBoard", "Boards/Linked.base")
    return WikiTypeSpec(
        name=name,
        label=label,
        folder=folder,
        singleton_file=singleton_file,
        level=level,
        graph_role=graph_role,
        icon=icon,
        callout=callout,
        triggers=triggers,
        context_sources=context_sources,
        style_hint=style_hint,
        sections=sections,
        default_layout=default_layout,
        embed_board=str(embed_board) if embed_board else None,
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
        raw_repos = fm.get("repos") or schema_block.get("repos") or {}
        repos: dict[str, str] = {}
        if isinstance(raw_repos, dict):
            for rk, rv in raw_repos.items():
                if rk and rv and str(rv).strip():
                    repos[str(rk).strip()] = str(rv).strip()
        elif isinstance(raw_repos, list):
            for idx, rv in enumerate(raw_repos, 1):
                if rv and str(rv).strip():
                    p_str = str(rv).strip()
                    alias = Path(p_str).name or f"repo-{idx}"
                    repos[alias] = p_str
        repo = fm.get("repo") or schema_block.get("repo")
        if not repo and repos:
            repo = next(iter(repos.values()))

        raw_paths = schema_block.get("paths") or {}
        wiki_path = str(raw_paths.get("wiki", "wiki")).strip("/")
        default_map = "Projekte.md" if locale == "de" else "Projects.md"
        paths = PathConfig(
            wiki=wiki_path,
            inbox=str(raw_paths.get("inbox", "Inbox")).strip("/"),
            templates=str(raw_paths.get("templates", "Templates")).strip("/"),
            boards=str(raw_paths.get("boards", "Boards")).strip("/"),
            state_dir=str(raw_paths.get("stateDir", ".pm")).strip("/"),
            home_file=str(raw_paths.get("homeFile", f"{wiki_path}/Home.md")).strip("/"),
            map_file=str(raw_paths.get("mapFile", default_map)).strip("/"),
            log_file=str(raw_paths.get("logFile", f"{wiki_path}/Log.md")).strip("/"),
        )

        raw_types = schema_block.get("types") or default_minimal_types()
        if not isinstance(raw_types, dict) or not raw_types:
            raise ValueError("Project.md schema 'types' must be a non-empty mapping")
        types = {str(t_name).strip(): _parse_type_spec(str(t_name).strip(), spec) for t_name, spec in raw_types.items()}

        raw_wiki_types = schema_block.get("wikiTypes") or default_wiki_types(locale, paths.wiki)
        if not isinstance(raw_wiki_types, dict) or not raw_wiki_types:
            raise ValueError("Project.md schema 'wikiTypes' must be a non-empty mapping")
        wiki_types = {
            str(w_name).strip(): _parse_wiki_type_spec(str(w_name).strip(), spec, default_folder=paths.wiki)
            for w_name, spec in raw_wiki_types.items()
        }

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
            repo=str(repo).strip() if repo else None,
            repos=repos,
            config_file="Project.md",
            paths=paths,
            types=types,
            wiki_types=wiki_types,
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
        legacy_locale = str(cfg.get("locale", "de"))
        wiki_types = {
            k: _parse_wiki_type_spec(k, v) for k, v in default_wiki_types(legacy_locale, "wiki").items()
        }
        return ProjectSchema(
            name=str(cfg.get("name") or vault_root.name),
            prefix=str(cfg.get("prefix") or "PRJ").upper(),
            start_at=int(cfg.get("startAt", 1)),
            locale=legacy_locale,
            domain="software-development",
            repo=str(cfg["repo"]).strip() if cfg.get("repo") else None,
            config_file="Tools/project.json",
            paths=PathConfig(state_dir="Tools", map_file="wiki/Projekt-Landkarte.md"),
            types=types,
            wiki_types=wiki_types,
            rules_markdown="",
            legacy_mode=True,
        )

    raise FileNotFoundError(
        f"No Project.md (or legacy Tools/project.json) found in vault '{vault_root}'. "
        "Run 'obpm init <dir>' to initialize a new vault."
    )
