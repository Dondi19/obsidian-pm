"""Optional Git commit sensor for code drift detection, diff context, and watermarks."""

from __future__ import annotations

from pathlib import Path
import re
import shlex
import subprocess
from typing import Any


def _run_git(repo_path: Path, args: list[str], *, timeout: int = 10) -> subprocess.CompletedProcess[str] | None:
    try:
        return subprocess.run(
            ["git", "-C", str(repo_path), *args],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None


def resolve_repo_path(
    vault_root: Path,
    schema_repo: str | None = None,
    explicit_repo: str | Path | None = None,
    schema_repos: dict[str, str] | None = None,
) -> Path | None:
    """Resolve an optional linked Git repository (by path or configured alias) without raising when absent."""
    raw = str(explicit_repo).strip() if explicit_repo else (schema_repo.strip() if schema_repo else "")
    if raw and schema_repos and raw in schema_repos:
        raw = schema_repos[raw].strip()
    if not raw and schema_repos:
        first_val = next(iter(schema_repos.values()), "")
        raw = first_val.strip()
    if not raw:
        return None
    candidate = Path(raw).expanduser()
    if not candidate.is_absolute():
        candidate = (vault_root / candidate).resolve()
    else:
        candidate = candidate.resolve()
    if not candidate.is_dir():
        return None
    proc = _run_git(candidate, ["rev-parse", "--is-inside-work-tree"])
    if proc is None or proc.returncode != 0 or proc.stdout.strip().lower() != "true":
        return None
    return candidate


def get_head_commit(repo_path: Path) -> tuple[str, str] | None:
    """Return (full_sha, short_sha) for HEAD, or None if repo has no commits yet."""
    full_proc = _run_git(repo_path, ["rev-parse", "HEAD"])
    if full_proc is None or full_proc.returncode != 0:
        return None
    full_sha = full_proc.stdout.strip()
    if not full_sha:
        return None
    short_proc = _run_git(repo_path, ["rev-parse", "--short=7", "HEAD"])
    short_sha = short_proc.stdout.strip() if short_proc and short_proc.returncode == 0 else full_sha[:7]
    return full_sha, short_sha


def is_valid_commit(repo_path: Path, commit: str) -> bool:
    """Return True if `commit` resolves to a commit object in `repo_path`."""
    cleaned = commit.strip()
    if not cleaned:
        return False
    proc = _run_git(repo_path, ["rev-parse", "--verify", "--quiet", f"{cleaned}^{{commit}}"])
    return proc is not None and proc.returncode == 0


def _to_pathspecs(code_paths: list[str] | tuple[str, ...]) -> list[str]:
    specs: list[str] = []
    for raw in code_paths:
        item = str(raw).strip().lstrip("./")
        if not item:
            continue
        if any(ch in item for ch in ("*", "?", "[")):
            specs.append(f":(glob){item}")
        else:
            specs.append(item)
    return specs


def _parse_log_lines(stdout: str) -> list[dict[str, str]]:
    commits: list[dict[str, str]] = []
    for line in stdout.splitlines():
        if not line.strip():
            continue
        parts = line.split("|", 2)
        if len(parts) == 3:
            commits.append({"sha": parts[0], "date": parts[1], "subject": parts[2]})
        elif len(parts) == 2:
            commits.append({"sha": parts[0], "date": "", "subject": parts[1]})
    return commits


def detect_code_drift(
    repo_path: Path,
    verified_commit: str | None,
    code_paths: list[str] | tuple[str, ...],
) -> dict[str, Any]:
    """Check whether new commits touched `code_paths` since `verified_commit`."""
    pathspecs = _to_pathspecs(code_paths)
    if not pathspecs:
        return {"hasDrift": False, "commits": [], "commitCount": 0, "files": [], "reason": None}

    head = get_head_commit(repo_path)
    if head is None:
        return {"hasDrift": False, "commits": [], "commitCount": 0, "files": [], "reason": None}
    _, head_short = head

    base = verified_commit.strip() if verified_commit else ""
    if not base or not is_valid_commit(repo_path, base):
        log_proc = _run_git(
            repo_path,
            ["log", "-n", "20", "--format=%h|%ad|%s", "--date=short", "--", *pathspecs],
        )
        commits = _parse_log_lines(log_proc.stdout) if log_proc and log_proc.returncode == 0 else []
        return {
            "hasDrift": bool(commits),
            "baseCommit": base or None,
            "headCommit": head_short,
            "commitCount": len(commits),
            "commits": commits,
            "files": [],
            "reason": "missing-verified-commit" if commits else None,
        }

    rev_range = f"{base}..HEAD"
    log_proc = _run_git(
        repo_path,
        ["log", rev_range, "--format=%h|%ad|%s", "--date=short", "--", *pathspecs],
    )
    commits = _parse_log_lines(log_proc.stdout) if log_proc and log_proc.returncode == 0 else []
    files: list[str] = []
    if commits:
        diff_proc = _run_git(repo_path, ["diff", "--name-only", rev_range, "--", *pathspecs])
        if diff_proc and diff_proc.returncode == 0:
            files = [line.strip() for line in diff_proc.stdout.splitlines() if line.strip()]
    return {
        "hasDrift": bool(commits),
        "baseCommit": base[:7],
        "headCommit": head_short,
        "commitCount": len(commits),
        "commits": commits,
        "files": files,
        "reason": "commits-since-verified" if commits else None,
    }


def build_git_diff_context(
    repo_path: Path,
    verified_commit: str | None,
    code_paths: list[str] | tuple[str, ...],
    ticket_commits: list[str] | tuple[str, ...] = (),
    *,
    max_diff_lines: int = 300,
) -> dict[str, Any]:
    """Build a compact Git commit/diff context for `obpm wiki context`."""
    head = get_head_commit(repo_path)
    if head is None:
        return {"active": False, "repo": repo_path.as_posix()}
    head_full, head_short = head

    pathspecs = _to_pathspecs(code_paths)
    base = verified_commit.strip() if verified_commit else ""
    commits: list[dict[str, str]] = []
    stat_text = ""
    diff_lines: list[str] = []

    if base and is_valid_commit(repo_path, base):
        rev_range = f"{base}..HEAD"
        log_args = ["log", rev_range, "-n", "30", "--format=%h|%ad|%s", "--date=short"]
        stat_args = ["diff", "--stat", rev_range]
        diff_args = ["diff", "--unified=3", rev_range]
        if pathspecs:
            log_args.extend(["--", *pathspecs])
            stat_args.extend(["--", *pathspecs])
            diff_args.extend(["--", *pathspecs])

        log_proc = _run_git(repo_path, log_args)
        if log_proc and log_proc.returncode == 0:
            commits = _parse_log_lines(log_proc.stdout)
        stat_proc = _run_git(repo_path, stat_args)
        if stat_proc and stat_proc.returncode == 0:
            stat_text = stat_proc.stdout.strip()
        diff_proc = _run_git(repo_path, diff_args)
        if diff_proc and diff_proc.returncode == 0 and diff_proc.stdout:
            diff_lines = diff_proc.stdout.splitlines()
    elif pathspecs:
        log_proc = _run_git(repo_path, ["log", "-n", "15", "--format=%h|%ad|%s", "--date=short", "--", *pathspecs])
        if log_proc and log_proc.returncode == 0:
            commits = _parse_log_lines(log_proc.stdout)

    valid_ticket_commits: list[dict[str, Any]] = []
    seen_shas: set[str] = set()
    for raw_sha in ticket_commits:
        sha = str(raw_sha).strip()
        if not sha or sha in seen_shas or not is_valid_commit(repo_path, sha):
            continue
        seen_shas.add(sha)
        show_proc = _run_git(repo_path, ["show", "--stat", "--format=%h|%ad|%s", "--date=short", sha])
        if show_proc and show_proc.returncode == 0:
            lines = show_proc.stdout.strip().splitlines()
            header = _parse_log_lines(lines[0])[0] if lines else {"sha": sha[:7], "date": "", "subject": ""}
            valid_ticket_commits.append({**header, "stat": "\n".join(lines[1:]).strip()})
        if not diff_lines:
            patch_args = ["show", "--format=", "--unified=3", sha]
            if pathspecs:
                patch_args.extend(["--", *pathspecs])
            patch_proc = _run_git(repo_path, patch_args)
            if patch_proc and patch_proc.returncode == 0 and patch_proc.stdout:
                diff_lines.extend(patch_proc.stdout.splitlines())

    truncated = False
    if max_diff_lines > 0 and len(diff_lines) > max_diff_lines:
        diff_lines = diff_lines[:max_diff_lines]
        truncated = True

    return {
        "active": True,
        "repo": repo_path.as_posix(),
        "headCommit": head_full,
        "headShort": head_short,
        "baseCommit": base or None,
        "commitsSinceVerified": commits,
        "ticketCommits": valid_ticket_commits,
        "diffStat": stat_text,
        "diff": "\n".join(diff_lines),
        "diffTruncated": truncated,
    }


def get_last_commit_info(repo_path: Path) -> dict[str, Any] | None:
    """Return metadata and changed files for HEAD."""
    proc = _run_git(repo_path, ["show", "--name-only", "--format=%H|%h|%s", "HEAD"])
    if proc is None or proc.returncode != 0 or not proc.stdout.strip():
        return None
    lines = proc.stdout.splitlines()
    parts = lines[0].split("|", 2)
    if len(parts) < 3:
        return None
    files = [ln.strip() for ln in lines[1:] if ln.strip()]
    return {
        "sha": parts[0].strip(),
        "shortSha": parts[1].strip(),
        "subject": parts[2].strip(),
        "files": files,
    }


HOOK_START = "# OBPM:POST-COMMIT:START"
HOOK_END = "# OBPM:POST-COMMIT:END"


def install_post_commit_hook(
    repo_path: Path,
    vault_root: Path,
    *,
    obpm_bin: str = "obpm",
    hook_names: tuple[str, ...] = ("post-commit", "post-merge"),
) -> dict[str, Any]:
    """Install or update idempotent Git post-commit & post-merge hooks that trigger `obpm wiki on-commit`."""
    block = "\n".join(
        [
            HOOK_START,
            'OBPM_REPO="$(git rev-parse --show-toplevel 2>/dev/null || pwd)"',
            f'{shlex.quote(obpm_bin)} --vault {shlex.quote(vault_root.as_posix())} wiki on-commit --repo "$OBPM_REPO" --quiet || true',
            HOOK_END,
        ]
    )

    installed_paths: list[str] = []
    statuses: dict[str, str] = {}
    for h_name in hook_names:
        hook_proc = _run_git(repo_path, ["rev-parse", "--git-path", f"hooks/{h_name}"])
        if hook_proc is None or hook_proc.returncode != 0 or not hook_proc.stdout.strip():
            raise ValueError(f"Could not locate git hooks directory for repo: {repo_path}")

        raw_hook = Path(hook_proc.stdout.strip())
        hook_path = raw_hook if raw_hook.is_absolute() else (repo_path / raw_hook).resolve()
        hook_path.parent.mkdir(parents=True, exist_ok=True)

        if hook_path.is_file():
            existing = hook_path.read_text(encoding="utf-8")
            pattern = re.compile(rf"{re.escape(HOOK_START)}.*?{re.escape(HOOK_END)}", re.S)
            if pattern.search(existing):
                updated = pattern.sub(lambda _: block, existing, count=1)
                status = "updated"
            else:
                sep = "" if not existing or existing.endswith("\n") else "\n"
                extra_nl = "" if not existing.strip() else "\n"
                updated = f"{existing}{sep}{extra_nl}{block}\n"
                status = "appended"
        else:
            updated = f"#!/usr/bin/env sh\n\n{block}\n"
            status = "installed"

        hook_path.write_text(updated, encoding="utf-8")
        current_mode = hook_path.stat().st_mode
        hook_path.chmod(current_mode | 0o111)
        installed_paths.append(hook_path.as_posix())
        statuses[h_name] = status

    return {
        "status": statuses.get("post-commit") or next(iter(statuses.values()), "installed"),
        "hooks": statuses,
        "hookPath": installed_paths[0],
        "hookPaths": installed_paths,
        "repo": repo_path.as_posix(),
        "vault": vault_root.as_posix(),
        "obpmBin": obpm_bin,
    }
