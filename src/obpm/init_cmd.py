"""Vault initialization (`obpm init`), domain template listing, and skill installation."""

from __future__ import annotations

import os
from pathlib import Path
import shutil
from typing import Any

from .engine import VaultPM
from .git_sensor import resolve_repo_path
from .schema import render_note, split_note
from .vault import VAULT_POINTER_FILE, slugify
from .views import sync_vault


def _data_root() -> tuple[Path, Path]:
    """Locate (templates_dir, skills_dir) for both editable installs and built wheels."""
    pkg_dir = Path(__file__).resolve().parent
    repo_root = pkg_dir.parents[1]
    if (repo_root / "templates").is_dir() and (repo_root / "skills").is_dir():
        return repo_root / "templates", repo_root / "skills"
    bundled = pkg_dir / "_data"
    if (bundled / "templates").is_dir() and (bundled / "skills").is_dir():
        return bundled / "templates", bundled / "skills"
    raise FileNotFoundError("Could not locate obpm templates and skills data directories")


def list_domains() -> list[dict[str, str]]:
    """Return available built-in domain .md templates."""
    templates_dir, _ = _data_root()
    domains_dir = templates_dir / "domains"
    if not domains_dir.is_dir():
        return []
    result: list[dict[str, str]] = []
    for path in sorted(domains_dir.glob("*.md")):
        fm, _ = split_note(path.read_text(encoding="utf-8"))
        result.append(
            {
                "name": path.stem,
                "slug": slugify(path.stem),
                "domain": str(fm.get("domain") or slugify(path.stem)),
                "description": str(fm.get("description") or ""),
                "path": path.as_posix(),
            }
        )
    return result


def resolve_domain_file(domain: str | None = None, domain_file: str | Path | None = None) -> Path | None:
    if domain_file:
        p = Path(domain_file).expanduser().resolve()
        if not p.is_file():
            raise FileNotFoundError(f"Domain template file not found: {p}")
        return p
    if not domain:
        return None
    wanted = slugify(domain)
    for item in list_domains():
        if wanted in {item["slug"], slugify(item["domain"]), slugify(item["name"])}:
            return Path(item["path"])
    available = ", ".join(d["name"] for d in list_domains()) or "(none)"
    raise ValueError(f"Unknown domain template '{domain}'. Available: {available}")


def _localize_base_text(text: str, *, name: str, prefix: str, start_at: int, locale: str) -> str:
    replacements = {
        "{{project_name}}": name,
        "{{prefix}}": prefix,
        "{{start_at}}": str(start_at),
        "{{locale}}": locale,
    }
    for key, value in replacements.items():
        text = text.replace(key, value)
    return text


def _localize_project_md_for_de(project_md_path: Path) -> None:
    """Adapt mapFile and Product singleton path inside Project.md when locale is German."""
    if not project_md_path.is_file():
        return
    raw = project_md_path.read_text(encoding="utf-8")
    updated = raw.replace("mapFile: Projects.md", "mapFile: Projekte.md").replace(
        "singletonFile: wiki/Product.md", "singletonFile: wiki/Produkt.md"
    )
    if updated != raw:
        project_md_path.write_text(updated, encoding="utf-8")


def _write_localized_start_and_wiki(target: Path, *, name: str, locale: str) -> None:
    if locale != "de":
        return
    (target / "Projects.md").unlink(missing_ok=True)
    _localize_project_md_for_de(target / "Project.md")

    start_de = f"""---
cssclasses:
  - pm-wide
  - pm-cockpit
---

# {name} · Cockpit

> [!abstract] Navigation
> **[[Start|🏠 Cockpit]]** · [[Projekte|🗺️ Projekte & Goals]] · [[Boards/Plans.base|🧩 Pläne]] · [[Boards/Items.base|☑️ Aufgaben]] · [[wiki/Home|🧠 Project Brain]] · [[wiki/Log|📜 Wiki-Log]] · [[Project|⚙️ Projekt-Setup]]

<!-- OBPM:AUTO-KPI:START -->
> [!kpi-row]
> > [!info] 📁 Aktive Vorhaben
> > 0 / 0
> > *Noch keine aktiven Vorhaben*
<!-- OBPM:AUTO-KPI:END -->

## 🎯 Wartet auf mich (Gate 1 · Gate 2 · Entscheidungen)

![[Boards/Cockpit.base#Waiting on Human]]

## 🧩 Aktive Projekte & Pläne

![[Boards/Cockpit.base#Active Plans]]

## ⚡ In Arbeit

![[Boards/Cockpit.base#Active Work]]

## 🧠 Wiki-Sync offen

![[Boards/Cockpit.base#Wiki Sync Pending]]

## 🗂️ Bereit & Backlog

![[Boards/Cockpit.base#Backlog & Ready]]
"""
    (target / "Start.md").write_text(start_de, encoding="utf-8")

    home_de = f"""---
cssclasses:
  - pm-wiki
---

# {name} · Project Brain

> [!abstract] Navigation
> [[Start|🏠 Cockpit]] · [[Projekte|🗺️ Projekte & Goals]] · **[[wiki/Home|🧠 Project Brain]]** · [[wiki/Log|📜 Wiki-Log]] · [[Project|⚙️ Projekt-Setup]]

> [!hero] 🧠 Selbstpflegendes Projektwissen
> Das Wiki spiegelt die PM-Pyramide über 5 klare Flughöhen — von karpathisch wachsenden Code-Mechanismen über verifizierte Architektur, technische Produkt-Module und die Features-Roadmap bis zum ausgelieferten Produktstand. Alle Änderungen stehen zentral in [[wiki/Log|📜 Wiki-Log]].

<!-- OBPM:AUTO-WIKI-DRIFT:START -->
> [!success] 🟢 Wiki-Autopilot aktuell · Keine offenen Abweichungen
<!-- OBPM:AUTO-WIKI-DRIFT:END -->

## 📚 Wissensschichten

<!-- OBPM:AUTO-WIKI-HOME:START -->
*Noch keine Wiki-Seiten vorhanden. Lege eine Seite mit `obpm wiki new area "<Titel>"` an.*
<!-- OBPM:AUTO-WIKI-HOME:END -->

## ⚖️ Entscheidungen

![[Boards/Cockpit.base#Decisions]]
"""
    (target / "wiki" / "Home.md").write_text(home_de, encoding="utf-8")

    map_de = f"""---
cssclasses:
  - pm-wide
  - pm-cockpit
---

# {name} · Projekte & Goals

> [!abstract] Navigation
> [[Start|🏠 Cockpit]] · **[[Projekte|🗺️ Projekte & Goals]]** · [[Boards/Plans.base|🧩 Pläne]] · [[Boards/Items.base|☑️ Aufgaben]] · [[wiki/Home|🧠 Project Brain]] · [[wiki/Log|📜 Wiki-Log]] · [[Project|⚙️ Projekt-Setup]]

<!-- OBPM:AUTO-KPI:START -->
<!-- OBPM:AUTO-KPI:END -->

## 🗺️ Projekt- & Goal-Landkarte

<!-- OBPM:AUTO-MAP:START -->
```mermaid
flowchart LR
    EMPTY["Noch keine Projekte oder Vorhaben angelegt"]
```
<!-- OBPM:AUTO-MAP:END -->

## 📁 Projekte & Goals

![[Boards/Projects.base]]
"""
    (target / "Projekte.md").write_text(map_de, encoding="utf-8")


def init_vault(
    target_dir: str | Path,
    *,
    name: str | None = None,
    prefix: str = "PRJ",
    start_at: int = 1,
    locale: str = "en",
    domain: str | None = None,
    domain_file: str | Path | None = None,
    repo_dir: str | Path | None = None,
    force: bool = False,
) -> dict[str, Any]:
    """Initialize a new minimal Obsidian PM vault (with optional domain .md template)."""
    target = Path(target_dir).expanduser().resolve()
    if target.exists() and any(target.iterdir()) and not force:
        raise FileExistsError(
            f"Target directory '{target}' already exists and is not empty. Pass --force to overwrite template files."
        )

    project_name = (name or target.name).strip()
    clean_prefix = prefix.strip().upper()
    clean_locale = locale.strip().lower()
    if clean_locale not in ("en", "de"):
        raise ValueError("Locale must be 'en' or 'de'")

    templates_dir, _ = _data_root()
    base_dir = templates_dir / "base-vault"
    chosen_domain_path = resolve_domain_file(domain=domain, domain_file=domain_file)

    target.mkdir(parents=True, exist_ok=True)
    created_files: list[str] = []
    for src in sorted(base_dir.rglob("*")):
        rel = src.relative_to(base_dir)
        dst = target / rel
        if src.is_dir():
            dst.mkdir(parents=True, exist_ok=True)
            continue
        dst.parent.mkdir(parents=True, exist_ok=True)
        if src.suffix in (".md", ".base", ".json", ".css", ".txt"):
            rendered = _localize_base_text(
                src.read_text(encoding="utf-8"),
                name=project_name,
                prefix=clean_prefix,
                start_at=start_at,
                locale=clean_locale,
            )
            dst.write_text(rendered, encoding="utf-8")
        else:
            shutil.copy2(src, dst)
        created_files.append(rel.as_posix())

    _write_localized_start_and_wiki(target, name=project_name, locale=clean_locale)

    # Apply domain .md template if specified, preserving user's name/prefix/startAt/locale
    applied_domain = "general"
    if chosen_domain_path is not None:
        raw_domain = chosen_domain_path.read_text(encoding="utf-8")
        fm, body = split_note(raw_domain)
        fm["name"] = project_name
        fm["prefix"] = clean_prefix
        fm["startAt"] = start_at
        fm["locale"] = clean_locale
        applied_domain = str(fm.get("domain") or chosen_domain_path.stem)
        rendered_body = _localize_base_text(
            body,
            name=project_name,
            prefix=clean_prefix,
            start_at=start_at,
            locale=clean_locale,
        )
        (target / "Project.md").write_text(render_note(fm, rendered_body), encoding="utf-8")
        if clean_locale == "de":
            _localize_project_md_for_de(target / "Project.md")

    # Ensure clean empty Inbox & decisions folders exist
    (target / "Inbox").mkdir(parents=True, exist_ok=True)
    (target / "wiki" / "decisions").mkdir(parents=True, exist_ok=True)

    # Optional code-repo pointer (.obpm-vault) + repo frontmatter on Project.md when git repo
    pointer_written: str | None = None
    if repo_dir:
        repo_path = Path(repo_dir).expanduser().resolve()
        if not repo_path.is_dir():
            raise FileNotFoundError(f"Code repo directory not found: {repo_path}")
        pointer_path = repo_path / VAULT_POINTER_FILE
        pointer_path.write_text(f"{target.as_posix()}\n", encoding="utf-8")
        pointer_written = pointer_path.as_posix()
        if resolve_repo_path(target, explicit_repo=repo_path) is not None:
            project_md_path = target / "Project.md"
            p_fm, p_body = split_note(project_md_path.read_text(encoding="utf-8"))
            p_fm["repo"] = repo_path.as_posix()
            project_md_path.write_text(render_note(p_fm, p_body), encoding="utf-8")

    pm = VaultPM(target)
    sync_result = sync_vault(pm, dry_run=False)
    return {
        "vault": target.as_posix(),
        "name": project_name,
        "prefix": clean_prefix,
        "locale": clean_locale,
        "domain": applied_domain,
        "repoPointer": pointer_written,
        "createdFiles": len(created_files),
        "sync": sync_result,
    }


HOST_SKILL_DIRS = {
    "agents": Path.home() / ".agents" / "skills",
    "codex": Path.home() / ".codex" / "skills",
    "claude": Path.home() / ".claude" / "skills",
}


def install_skills(
    *,
    hosts: list[str] | None = None,
    mode: str = "symlink",
    force: bool = False,
) -> dict[str, Any]:
    """Install the global obsidian-pm skill into agent host skill directories."""
    _, skills_dir = _data_root()
    src_skill = skills_dir / "obsidian-pm"
    if not src_skill.is_dir():
        raise FileNotFoundError(f"Skill directory not found: {src_skill}")

    selected = list(HOST_SKILL_DIRS.keys()) if not hosts or "all" in hosts else hosts
    installed: list[dict[str, str]] = []
    for host in selected:
        if host not in HOST_SKILL_DIRS:
            raise ValueError(f"Unknown host '{host}'. Allowed: all, {', '.join(HOST_SKILL_DIRS.keys())}")
        dest_root = HOST_SKILL_DIRS[host]
        dest_root.mkdir(parents=True, exist_ok=True)
        dest = dest_root / "obsidian-pm"
        if dest.exists() or dest.is_symlink():
            if not force:
                installed.append({"host": host, "path": dest.as_posix(), "status": "exists"})
                continue
            if dest.is_symlink() or dest.is_file():
                dest.unlink()
            else:
                shutil.rmtree(dest)
        if mode == "symlink":
            os.symlink(src_skill, dest)
        elif mode == "copy":
            shutil.copytree(src_skill, dest)
        else:
            raise ValueError("mode must be 'symlink' or 'copy'")
        installed.append({"host": host, "path": dest.as_posix(), "status": f"installed ({mode})"})
    return {"source": src_skill.as_posix(), "targets": installed}
