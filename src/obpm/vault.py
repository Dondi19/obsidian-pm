"""Vault discovery, file locking, atomic note I/O, and ID helpers."""

from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timezone
import fcntl
import os
from pathlib import Path
import re
import tempfile
from typing import Any, Iterator

from .schema import render_note

LINK_RE = re.compile(r"^\[\[([^#|\]]+)(?:[#|][^\]]*)?\]\]$")
ID_SEP_RE = re.compile(r"^([a-zA-Z][a-zA-Z0-9]*)[-.](\d+)$")
VAULT_POINTER_FILE = ".obpm-vault"


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def normalize_id(value: str) -> str:
    return ID_SEP_RE.sub(r"\1.\2", value.strip()).casefold()


def wiki_link(rel_path: Path) -> str:
    return f"[[{rel_path.with_suffix('').as_posix()}]]"


def strip_link(ref: str) -> str:
    raw = ref.strip()
    match = LINK_RE.fullmatch(raw)
    if match:
        raw = match.group(1)
    return raw.removesuffix(".md")


def slugify(title: str) -> str:
    replacements = {
        "ä": "ae",
        "ö": "oe",
        "ü": "ue",
        "ß": "ss",
    }
    lowered = title.casefold()
    for src, dst in replacements.items():
        lowered = lowered.replace(src, dst)
    slug = re.sub(r"[^a-z0-9]+", "-", lowered).strip("-")
    if not slug:
        raise ValueError("Title must contain at least one ASCII letter or digit")
    return slug


def is_vault_root(path: Path) -> bool:
    return (path / "Project.md").is_file() or (path / "Tools" / "project.json").is_file()


def discover_vault(explicit: str | Path | None = None, cwd: Path | None = None) -> Path:
    """Resolve the active PM vault directory.

    Resolution order:
    1. Explicit --vault path
    2. OBPM_VAULT environment variable
    3. Walk up from cwd looking for Project.md, Tools/project.json, or .obpm-vault pointer
    """
    if explicit:
        candidate = Path(explicit).expanduser().resolve()
        if not candidate.is_dir():
            raise FileNotFoundError(f"Vault directory not found: {candidate}")
        return candidate

    env_vault = os.environ.get("OBPM_VAULT", "").strip()
    if env_vault:
        candidate = Path(env_vault).expanduser().resolve()
        if not candidate.is_dir():
            raise FileNotFoundError(f"OBPM_VAULT directory not found: {candidate}")
        return candidate

    start = (cwd or Path.cwd()).resolve()
    for directory in (start, *start.parents):
        if is_vault_root(directory):
            return directory
        pointer = directory / VAULT_POINTER_FILE
        if pointer.is_file():
            raw_target = pointer.read_text(encoding="utf-8").strip().splitlines()[0].strip()
            target = Path(raw_target).expanduser()
            if not target.is_absolute():
                target = (directory / target).resolve()
            else:
                target = target.resolve()
            if not target.is_dir():
                raise FileNotFoundError(f"Vault referenced by {pointer} not found: {target}")
            return target

    raise FileNotFoundError(
        f"No Obsidian PM vault found from '{start}'. "
        "Pass --vault <path>, set OBPM_VAULT, add a .obpm-vault pointer file, or run 'obpm init'."
    )


@contextmanager
def vault_lock(vault_root: Path, state_dir: str) -> Iterator[None]:
    """Acquire an exclusive filesystem lock inside the vault state directory."""
    lock_dir = vault_root / state_dir
    lock_dir.mkdir(parents=True, exist_ok=True)
    lock_path = lock_dir / ".pm.lock"
    with lock_path.open("a", encoding="utf-8") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)


def write_note_atomic(
    vault_root: Path,
    rel_path: Path,
    fields: dict[str, Any],
    body: str,
    *,
    previous: str | None = None,
) -> None:
    """Atomically create or update a Markdown note with optimistic conflict detection."""
    destination = vault_root / rel_path
    destination.parent.mkdir(parents=True, exist_ok=True)
    fd, temp = tempfile.mkstemp(prefix=".obpm-", dir=destination.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(render_note(fields, body))
            handle.flush()
            os.fsync(handle.fileno())
        if previous is None:
            os.link(temp, destination)
        else:
            if destination.read_text(encoding="utf-8") != previous:
                raise ValueError(f"Concurrent edit detected on {rel_path.as_posix()}; please retry")
            os.replace(temp, destination)
    finally:
        Path(temp).unlink(missing_ok=True)


def write_raw_atomic(vault_root: Path, rel_path: Path, content: str) -> None:
    """Atomically overwrite a plain text/Markdown file."""
    destination = vault_root / rel_path
    destination.parent.mkdir(parents=True, exist_ok=True)
    fd, temp = tempfile.mkstemp(prefix=".obpm-raw-", dir=destination.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp, destination)
    finally:
        Path(temp).unlink(missing_ok=True)
