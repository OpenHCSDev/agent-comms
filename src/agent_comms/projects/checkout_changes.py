"""Server-side git status, unified diffs, isolated worktree creation, and checkout actions.

Reuses ``Repo.git`` and ``checkpoint.embedded_repositories`` so every checkout operation
respects Core's repository and submodule boundaries.
"""

from __future__ import annotations

import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

from agent_comms.cli_verbs.checkpoint import CheckpointCliCommand, embedded_repositories
from agent_comms.comms import Comms
from agent_comms.projects.checkout_changes_wire import (
    CheckoutAction,
    CheckoutActionResult,
    CheckoutChanges,
    CheckoutFileChange,
    DiffScope,
    WorkingTreeDiffScope,
    WorktreeMode,
)
from agent_comms.projects.checkouts import LaunchCheckout
from agent_comms.projects.git_errors import GitCommandError
from agent_comms.projects.repo import Repo
from agent_comms_hooks import ToolRefusedError

_MAX_DIFF_CHARS = 120_000
_SLUG_RE = re.compile(r"[^a-zA-Z0-9._-]+")


def _parse_numstat(output: str) -> dict[str, tuple[int, int]]:
    stats: dict[str, tuple[int, int]] = {}
    for line in output.splitlines():
        parts = line.split("\t", 2)
        if len(parts) != 3:
            continue
        added_raw, removed_raw, path = parts
        added = int(added_raw) if added_raw.isdigit() else 0
        removed = int(removed_raw) if removed_raw.isdigit() else 0
        stats[path] = (added, removed)
    return stats


def _truncate_diff(text: str) -> str:
    if len(text) <= _MAX_DIFF_CHARS:
        return text
    return text[:_MAX_DIFF_CHARS] + "\n... (diff truncated; select a single file to view in full)\n"


def _resolve_main_ref(top: Path) -> str:
    for candidate in ("origin/main", "main", "origin/master", "master"):
        if Repo.answers(top, "rev-parse", "--verify", "--quiet", candidate):
            return candidate
    return ""


def _read_untracked_diff(top: Path, rel_path: str) -> str:
    target = top / rel_path
    if not target.is_file():
        return ""
    try:
        raw = target.read_bytes()
    except OSError:
        return ""
    if b"\x00" in raw[:4096]:
        return f"Binary untracked file: {rel_path}\n"
    text = raw.decode("utf-8", errors="replace")
    lines = text.splitlines()
    header = [
        f"diff --git a/{rel_path} b/{rel_path}",
        "new file mode 100644",
        "--- /dev/null",
        f"+++ b/{rel_path}",
        f"@@ -0,0 +1,{len(lines)} @@",
    ]
    body = [f"+{line}" for line in lines[:400]]
    if len(lines) > 400:
        body.append(f"... ({len(lines) - 400} more lines)")
    return "\n".join((*header, *body)) + "\n"


@dataclass(frozen=True)
class _CheckoutDiffReader:
    top: Path

    def read_working_tree(
        self, file_path: str
    ) -> tuple[str, tuple[CheckoutFileChange, ...], str]:
        porcelain = Repo.git(self.top, "status", "--porcelain=v1", "-uall")
        has_head = Repo.answers(self.top, "rev-parse", "--verify", "--quiet", "HEAD")
        numstat_cmd = ("diff", "--numstat", "HEAD") if has_head else ("diff", "--numstat")
        stats = _parse_numstat(Repo.git(self.top, *numstat_cmd))
        files: list[CheckoutFileChange] = []
        untracked: set[str] = set()
        for raw_line in porcelain.splitlines():
            if len(raw_line) < 4:
                continue
            code = raw_line[:2]
            rel = raw_line[3:].strip()
            if " -> " in rel:
                rel = rel.split(" -> ", 1)[1]
            status = "?" if code == "??" else (code[1] if code[1] != " " else code[0])
            if status == "?":
                untracked.add(rel)
            added, removed = stats.get(rel, (0, 0))
            files.append(CheckoutFileChange(path=rel, status=status, added=added, removed=removed))

        if file_path and file_path in untracked:
            diff_text = _read_untracked_diff(self.top, file_path)
        else:
            diff_args: list[str] = ["diff"]
            if has_head:
                diff_args.append("HEAD")
            if file_path:
                diff_args.extend(("--", file_path))
            diff_text = Repo.git(self.top, *diff_args)
            if not file_path and untracked:
                extras = [_read_untracked_diff(self.top, rel) for rel in sorted(untracked)[:10]]
                diff_text = diff_text + "".join(extras)
        return ("HEAD", tuple(files), _truncate_diff(diff_text))

    def read_branch_diff(
        self, file_path: str
    ) -> tuple[str, tuple[CheckoutFileChange, ...], str]:
        base = _resolve_main_ref(self.top)
        if not base:
            return ("", (), "")
        try:
            merge_base = Repo.git(self.top, "merge-base", base, "HEAD").strip()
        except GitCommandError:
            return (base, (), "")
        name_status = Repo.git(self.top, "diff", "--name-status", f"{merge_base}...HEAD")
        stats = _parse_numstat(Repo.git(self.top, "diff", "--numstat", f"{merge_base}...HEAD"))
        files: list[CheckoutFileChange] = []
        for line in name_status.splitlines():
            parts = line.split("\t")
            if len(parts) < 2:
                continue
            status = parts[0][:1]
            rel = parts[-1]
            added, removed = stats.get(rel, (0, 0))
            files.append(CheckoutFileChange(path=rel, status=status, added=added, removed=removed))
        diff_args = ["diff", f"{merge_base}...HEAD"]
        if file_path:
            diff_args.extend(("--", file_path))
        diff_text = Repo.git(self.top, *diff_args)
        return (base, tuple(files), _truncate_diff(diff_text))


def _ahead_behind(top: Path, upstream: str) -> tuple[int, int]:
    if not upstream:
        return (0, 0)
    try:
        counts = Repo.git(top, "rev-list", "--left-right", "--count", f"{upstream}...HEAD").strip()
    except GitCommandError:
        return (0, 0)
    parts = counts.split()
    if len(parts) != 2 or not (parts[0].isdigit() and parts[1].isdigit()):
        return (0, 0)
    return (int(parts[1]), int(parts[0]))


def read_checkout_changes(
    checkout: Path,
    *,
    scope: type[DiffScope] = WorkingTreeDiffScope,
    file_path: str = "",
) -> CheckoutChanges:
    """Read branch metadata, changed files, and unified diff for ``checkout``."""
    resolved = checkout.expanduser().resolve()
    try:
        top = Path(Repo.git(resolved, "rev-parse", "--show-toplevel").strip()).resolve()
    except GitCommandError:
        return CheckoutChanges(checkout=str(resolved), is_git_repo=False, scope=scope)
    branch = Repo.git(top, "rev-parse", "--abbrev-ref", "HEAD").strip()
    try:
        head_sha = Repo.git(top, "rev-parse", "--short", "HEAD").strip()
    except GitCommandError:
        head_sha = ""
    try:
        upstream = Repo.git(
            top, "rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{u}"
        ).strip()
    except GitCommandError:
        upstream = ""
    ahead, behind = _ahead_behind(top, upstream)
    is_worktree = (top / ".git").is_file()
    base_ref, files, diff_text = scope.read_with(_CheckoutDiffReader(top), file_path)
    return CheckoutChanges(
        checkout=str(top),
        is_git_repo=True,
        branch=branch,
        head_sha=head_sha,
        upstream=upstream,
        ahead=ahead,
        behind=behind,
        is_worktree=is_worktree,
        base_ref=base_ref,
        pr_url="",
        files=files,
        diff=diff_text,
        selected_path=file_path,
        scope=scope,
    )


@dataclass(frozen=True)
class _LocalCheckoutActionExecutor:
    comms: Comms
    checkout: Path

    def _git_top(self) -> Path:
        resolved = self.checkout.expanduser().resolve()
        try:
            return Path(Repo.git(resolved, "rev-parse", "--show-toplevel").strip()).resolve()
        except GitCommandError as error:
            raise ToolRefusedError(f"Not a git checkout: {resolved}") from error

    def commit(self, message: str) -> CheckoutActionResult:
        clean_message = message.strip()
        if not clean_message:
            raise ToolRefusedError("Commit message cannot be empty.")
        top = self._git_top()
        if not Repo.git(top, "status", "--porcelain").strip():
            raise ToolRefusedError("Working tree is clean; nothing to commit.")
        Repo.git(top, "add", "-A")
        embedded = embedded_repositories(top)
        if embedded:
            Repo.git(top, "reset", "-q", "--", *embedded)
        if Repo.answers(top, "diff", "--cached", "--quiet"):
            raise ToolRefusedError("Nothing staged to commit after excluding nested repositories.")
        try:
            Repo.git(top, "commit", "-m", clean_message)
        except GitCommandError as error:
            raise ToolRefusedError(f"git commit failed: {error}") from error
        sha = Repo.git(top, "rev-parse", "--short", "HEAD").strip()
        headline = clean_message.splitlines()[0]
        return CheckoutActionResult(summary=f"Committed {sha}: {headline}", commit=sha)

    def push(self) -> CheckoutActionResult:
        top = self._git_top()
        branch = Repo.git(top, "rev-parse", "--abbrev-ref", "HEAD").strip()
        if branch == "HEAD":
            raise ToolRefusedError("Cannot push a detached HEAD.")
        try:
            Repo.git(top, "push", "-u", "origin", branch, timeout=120)
        except GitCommandError as error:
            raise ToolRefusedError(f"git push failed: {error}") from error
        sha = Repo.git(top, "rev-parse", "--short", "HEAD").strip()
        return CheckoutActionResult(summary=f"Pushed {branch} ({sha}) to origin", commit=sha)

    def create_pr(self, title: str, body: str) -> CheckoutActionResult:
        top = self._git_top()
        branch = Repo.git(top, "rev-parse", "--abbrev-ref", "HEAD").strip()
        if branch in ("HEAD", "main", "master"):
            raise ToolRefusedError(f"Cannot create a pull request from branch {branch!r}.")
        self.push()
        argv = ["gh", "pr", "create", "--head", branch]
        clean_title = title.strip()
        if clean_title:
            argv.extend(("--title", clean_title, "--body", body.strip()))
        else:
            argv.append("--fill")
        try:
            completed = subprocess.run(
                argv,
                cwd=top,
                capture_output=True,
                text=True,
                timeout=60,
                check=False,
            )
        except (OSError, subprocess.SubprocessError) as error:
            raise ToolRefusedError(f"gh pr create failed: {error}") from error
        if completed.returncode != 0:
            detail = (completed.stderr or completed.stdout).strip()
            raise ToolRefusedError(f"gh pr create failed: {detail[:400]}")
        url = completed.stdout.strip().splitlines()[-1] if completed.stdout.strip() else ""
        return CheckoutActionResult(summary=f"Opened pull request {url}", url=url)

    def checkpoint(self, thread: str) -> CheckoutActionResult:
        result = CheckpointCliCommand(name=thread).apply(self.comms)
        return CheckoutActionResult(summary=f"Checkpoint {thread}: {type(result).__name__}")


def execute_checkout_action(
    comms: Comms, checkout: Path, action: CheckoutAction
) -> CheckoutActionResult:
    """Execute one human-initiated ``CheckoutAction`` on ``checkout``."""
    return action.execute(_LocalCheckoutActionExecutor(comms, checkout))


@dataclass(frozen=True)
class _NewThreadWorktreePreparer:
    ctx: Comms
    project: Path
    thread_name: str

    def use_current(self) -> LaunchCheckout:
        return LaunchCheckout.checked(self.project)

    def create_worktree(self) -> LaunchCheckout:
        resolved = self.project.expanduser().resolve()
        try:
            top = Path(Repo.git(resolved, "rev-parse", "--show-toplevel").strip()).resolve()
        except GitCommandError as error:
            raise ValueError(f"Isolated worktree requires a git repository: {resolved}") from error
        rule = self.ctx.registry.storage_rule
        base = rule.checkout_base
        base.mkdir(parents=True, exist_ok=True)
        raw_slug = _SLUG_RE.sub("-", (self.thread_name or "thread").strip()).strip("-") or "thread"
        sep = rule.checkout_separator
        candidate = base / f"{raw_slug}{sep}{top.name}"
        branch = f"wt/{raw_slug}"
        suffix = 2
        while candidate.exists() or Repo.answers(
            top, "show-ref", "--verify", "--quiet", f"refs/heads/{branch}"
        ):
            candidate = base / f"{raw_slug}-{suffix}{sep}{top.name}"
            branch = f"wt/{raw_slug}-{suffix}"
            suffix += 1
        Repo.git(top, "worktree", "add", "-b", branch, str(candidate), "HEAD", timeout=60)
        return LaunchCheckout.checked(candidate)


def prepare_thread_checkout(
    ctx: Comms,
    project: Path,
    thread_name: str,
    mode: type[WorktreeMode],
) -> LaunchCheckout:
    """Resolve the launch checkout for a new thread under ``mode``."""
    return mode.prepare(_NewThreadWorktreePreparer(ctx, project, thread_name))
