"""Server-side git status, unified diffs, isolated worktree creation, and checkout actions.

Reuses ``Repo.git`` and ``checkpoint.embedded_repositories`` so every checkout operation
respects Core's repository and submodule boundaries.
"""

from __future__ import annotations

import os
import re
import subprocess
import tempfile
import time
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
    TurnSnapshot,
    WorkingTreeDiffScope,
    WorktreeMode,
)
from agent_comms.projects.checkouts import LaunchCheckout
from agent_comms.projects.git_errors import GitCommandError
from agent_comms.projects.repo import Repo
from agent_comms_hooks import ToolRefusedError

_MAX_DIFF_CHARS = 120_000
_SLUG_RE = re.compile(r"[^a-zA-Z0-9._-]+")
_SNAPSHOT_REF_PREFIX = "refs/agent-comms/checkpoints/"


def list_checkout_snapshots(top: Path, *, limit: int = 20) -> tuple[TurnSnapshot, ...]:
    """List saved non-invasive working-tree snapshots under ``refs/agent-comms/checkpoints/``."""
    try:
        output = Repo.git(
            top,
            "for-each-ref",
            "--sort=-committerdate",
            f"--count={limit}",
            "--format=%(refname)\t%(objectname:short)\t%(committerdate:iso-strict)\t%(subject)",
            _SNAPSHOT_REF_PREFIX,
        )
    except GitCommandError:
        return ()
    entries: list[TurnSnapshot] = []
    for line in output.splitlines():
        parts = line.split("\t", 3)
        if len(parts) != 4:
            continue
        ref, commit, timestamp, subject = parts
        entries.append(
            TurnSnapshot.from_ref(ref, subject, commit, timestamp)
        )
    return tuple(entries)


def capture_checkout_snapshot(top: Path, label: str = "") -> TurnSnapshot:
    """Snapshot the full working tree (staged + unstaged + untracked) into a git ref without
    disturbing ``HEAD``, the current branch, or the real git index."""
    clean_label = label.strip() or "Snapshot"
    slug = _SLUG_RE.sub("-", clean_label.lower()).strip("-")[:32] or "snap"
    stamp = time.strftime("%Y%m%d-%H%M%S", time.gmtime())
    ref = f"{_SNAPSHOT_REF_PREFIX}{stamp}-{slug}"
    if Repo.answers(top, "show-ref", "--verify", "--quiet", ref):
        ref = f"{ref}-{int(time.time_ns() % 1_000_000)}"

    with tempfile.TemporaryDirectory(prefix="agent-comms-snap-") as tmp_dir:
        tmp_index = Path(tmp_dir) / "index"
        env = {**os.environ, "GIT_INDEX_FILE": str(tmp_index)}
        subprocess.run(
            ["git", "add", "-A"],
            cwd=top,
            env=env,
            capture_output=True,
            text=True,
            check=True,
        )
        embedded = embedded_repositories(top)
        if embedded:
            subprocess.run(
                ["git", "rm", "--cached", "-q", "-r", "--", *embedded],
                cwd=top,
                env=env,
                capture_output=True,
                text=True,
                check=False,
            )
        tree = subprocess.run(
            ["git", "write-tree"],
            cwd=top,
            env=env,
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()
    parent_args: list[str] = []
    if Repo.answers(top, "rev-parse", "--verify", "--quiet", "HEAD"):
        parent_args = ["-p", Repo.git(top, "rev-parse", "HEAD").strip()]
    commit_sha = subprocess.run(
        ["git", "commit-tree", tree, *parent_args, "-m", clean_label],
        cwd=top,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    Repo.git(top, "update-ref", ref, commit_sha)
    short_sha = Repo.git(top, "rev-parse", "--short", commit_sha).strip()
    return TurnSnapshot.from_ref(ref, clean_label, short_sha, stamp)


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
    except (FileNotFoundError, PermissionError, IsADirectoryError):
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

    def _git_diff(self, *args: str, file_path: str = "") -> str:
        cmd = ["diff", *args]
        if file_path:
            cmd.extend(("--", file_path))
        return Repo.git(self.top, *cmd)

    def read_working_tree(
        self, file_path: str
    ) -> tuple[str, tuple[CheckoutFileChange, ...], str]:
        porcelain = Repo.git(self.top, "status", "--porcelain=v1", "-uall")
        head_args = ("HEAD",) if Repo.answers(self.top, "rev-parse", "--verify", "--quiet", "HEAD") else ()
        stats = _parse_numstat(Repo.git(self.top, "diff", "--numstat", *head_args))
        files: list[CheckoutFileChange] = []
        untracked: set[str] = set()
        for raw_line in porcelain.splitlines():
            if len(raw_line) < 4:
                continue
            code, rel = raw_line[:2], raw_line[3:].strip()
            if " -> " in rel:
                rel = rel.split(" -> ", 1)[1]
            status = "?" if code == "??" else (code[1] if code[1] != " " else code[0])
            if status == "?":
                untracked.add(rel)
            files.append(CheckoutFileChange.from_numstat(rel, status, stats))
        if file_path and file_path in untracked:
            diff_text = _read_untracked_diff(self.top, file_path)
        else:
            diff_text = self._git_diff(*head_args, file_path=file_path)
            if not file_path and untracked:
                diff_text += "".join(_read_untracked_diff(self.top, rel) for rel in sorted(untracked)[:10])
        return ("HEAD", tuple(files), _truncate_diff(diff_text))

    def read_branch_diff(
        self, file_path: str
    ) -> tuple[str, tuple[CheckoutFileChange, ...], str]:
        base = _resolve_main_ref(self.top)
        if not base:
            return ("", (), "")
        try:
            spec = f"{Repo.git(self.top, 'merge-base', base, 'HEAD').strip()}...HEAD"
        except GitCommandError:
            return (base, (), "")
        stats = _parse_numstat(Repo.git(self.top, "diff", "--numstat", spec))
        files = tuple(
            CheckoutFileChange.from_numstat(parts[-1], parts[0][:1], stats)
            for line in Repo.git(self.top, "diff", "--name-status", spec).splitlines()
            if len(parts := line.split("\t")) >= 2
        )
        return (base, files, _truncate_diff(self._git_diff(spec, file_path=file_path)))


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
        return CheckoutChanges.not_a_repo(str(resolved), scope)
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
    snapshots = list_checkout_snapshots(top)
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
        snapshots=snapshots,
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

    @staticmethod
    def _checked_out_branch(top: Path, *, refusal: str) -> str:
        try:
            branch = Repo.git(top, "symbolic-ref", "--quiet", "--short", "HEAD").strip()
        except GitCommandError as error:
            raise ToolRefusedError(refusal) from error
        if not branch:
            raise ToolRefusedError(refusal)
        return branch

    def push(self) -> CheckoutActionResult:
        top = self._git_top()
        branch = self._checked_out_branch(top, refusal="Cannot push a detached HEAD.")
        try:
            Repo.git(top, "push", "-u", "origin", branch, timeout=120)
        except GitCommandError as error:
            raise ToolRefusedError(f"git push failed: {error}") from error
        sha = Repo.git(top, "rev-parse", "--short", "HEAD").strip()
        return CheckoutActionResult(summary=f"Pushed {branch} ({sha}) to origin", commit=sha)

    def create_pr(self, title: str, body: str) -> CheckoutActionResult:
        top = self._git_top()
        branch = self._checked_out_branch(
            top, refusal="Cannot create a pull request from branch 'HEAD'."
        )
        if branch in ("main", "master"):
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

    def save_snapshot(self, label: str) -> CheckoutActionResult:
        top = self._git_top()
        try:
            snap = capture_checkout_snapshot(top, label)
        except (GitCommandError, subprocess.SubprocessError) as error:
            raise ToolRefusedError(f"Snapshot failed: {error}") from error
        return CheckoutActionResult(
            summary=f"Saved snapshot {snap.commit}: {snap.label}",
            commit=snap.commit,
        )

    def restore_snapshot(self, ref: str) -> CheckoutActionResult:
        if not ref.startswith(_SNAPSHOT_REF_PREFIX):
            raise ToolRefusedError(f"Refusing to restore non-snapshot ref: {ref!r}")
        top = self._git_top()
        if not Repo.answers(top, "show-ref", "--verify", "--quiet", ref):
            raise ToolRefusedError(f"Unknown snapshot ref: {ref!r}")
        try:
            backup = capture_checkout_snapshot(top, "Pre-restore backup")
            snap_files = set(
                Repo.git(top, "ls-tree", "-r", "--name-only", ref).splitlines()
            )
            current_tracked = set(Repo.git(top, "ls-files").splitlines())
            current_untracked = set(
                Repo.git(top, "ls-files", "--others", "--exclude-standard").splitlines()
            )
            for rel in (current_tracked | current_untracked) - snap_files:
                candidate = top / rel
                if candidate.is_file() or candidate.is_symlink():
                    candidate.unlink(missing_ok=True)
            Repo.git(top, "checkout", ref, "--", ".")
            if Repo.answers(top, "rev-parse", "--verify", "--quiet", "HEAD"):
                Repo.git(top, "reset", "-q", "HEAD")
        except (GitCommandError, OSError, subprocess.SubprocessError) as error:
            raise ToolRefusedError(f"Snapshot restore failed: {error}") from error
        short_sha = Repo.git(top, "rev-parse", "--short", ref).strip()
        return CheckoutActionResult(
            summary=f"Restored snapshot {short_sha} (backup saved as {backup.commit})",
            commit=short_sha,
        )

    def remove_worktree(self) -> CheckoutActionResult:
        top = self._git_top()
        if not (top / ".git").is_file():
            raise ToolRefusedError(f"{top} is not a linked git worktree.")
        if Repo.git(top, "status", "--porcelain").strip():
            raise ToolRefusedError(
                f"Refusing to remove dirty worktree {top}; commit, push, or discard changes first."
            )
        common_dir = Path(
            Repo.git(top, "rev-parse", "--path-format=absolute", "--git-common-dir").strip()
        ).resolve()
        main_repo = common_dir.parent
        try:
            Repo.git(main_repo, "worktree", "remove", str(top), timeout=60)
        except GitCommandError as error:
            raise ToolRefusedError(f"git worktree remove failed: {error}") from error
        return CheckoutActionResult(summary=f"Removed worktree {top.name}")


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

    def _reusable_worktree(self, candidate: Path, common_dir: Path) -> bool:
        if not (candidate / ".git").is_file() or candidate.is_symlink():
            return False
        try:
            if Repo.common_dir_of(candidate) != common_dir:
                return False
        except GitCommandError:
            return False
        resolved = candidate.resolve()
        for name, thread in self.ctx.registry.active_threads().items():
            if name != self.thread_name and thread.project_path.resolve() == resolved:
                return False
        return True

    def _branch_checked_out(self, top: Path, branch: str) -> bool:
        ref = f"branch refs/heads/{branch}"
        return any(
            line == ref
            for line in Repo.git(top, "worktree", "list", "--porcelain").splitlines()
        )

    def _free_branch(self, top: Path, raw_slug: str) -> str:
        branch = f"wt/{raw_slug}"
        suffix = 2
        while Repo.answers(
            top, "show-ref", "--verify", "--quiet", f"refs/heads/{branch}"
        ):
            branch = f"wt/{raw_slug}-{suffix}"
            suffix += 1
        return branch

    def create_worktree(self) -> LaunchCheckout:
        resolved = self.project.expanduser().resolve()
        try:
            top = Path(Repo.git(resolved, "rev-parse", "--show-toplevel").strip()).resolve()
            common_dir = Repo.common_dir_of(top)
        except GitCommandError as error:
            raise ValueError(f"Isolated worktree requires a git repository: {resolved}") from error
        rule = self.ctx.registry.storage_rule
        base = rule.checkout_base
        base.mkdir(parents=True, exist_ok=True)
        raw_slug = _SLUG_RE.sub("-", (self.thread_name or "thread").strip()).strip("-") or "thread"
        sep = rule.checkout_separator
        canonical = base / f"{raw_slug}{sep}{top.name}"
        if canonical.exists() and self._reusable_worktree(canonical, common_dir):
            return LaunchCheckout.checked(canonical)
        candidate = canonical
        suffix = 2
        while candidate.exists():
            candidate = base / f"{raw_slug}-{suffix}{sep}{top.name}"
            suffix += 1
        branch = f"wt/{raw_slug}"
        if not Repo.answers(
            top, "show-ref", "--verify", "--quiet", f"refs/heads/{branch}"
        ):
            Repo.git(top, "worktree", "add", "-b", branch, str(candidate), "HEAD", timeout=60)
        elif not self._branch_checked_out(top, branch):
            Repo.git(top, "worktree", "add", str(candidate), branch, timeout=60)
        else:
            Repo.git(
                top,
                "worktree",
                "add",
                "-b",
                self._free_branch(top, raw_slug),
                str(candidate),
                "HEAD",
                timeout=60,
            )
        return LaunchCheckout.checked(candidate)


def prepare_thread_checkout(
    ctx: Comms,
    project: Path,
    thread_name: str,
    mode: type[WorktreeMode],
) -> LaunchCheckout:
    """Resolve the launch checkout for a new thread under ``mode``."""
    return mode.prepare(_NewThreadWorktreePreparer(ctx, project, thread_name))
