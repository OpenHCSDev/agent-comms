"""Controlled updates of a launch checkout, never ordinary source-edit authority."""

from __future__ import annotations

import hashlib
import os
import shutil
import stat
from abc import abstractmethod
from dataclasses import dataclass
from pathlib import Path

from agent_comms.execution.context_provenance import Sha256Digest
from agent_comms.installer.harness_install import replace_link
from agent_comms.nominal.field_codec import TaggedRecordMember, TaggedUnion
from agent_comms.projects.checkouts import Checkout, CheckoutMove
from agent_comms.projects.repo import Repo
from agent_comms.storage.store_files import StoreGuard


class PublishingCheckout(Checkout, StoreGuard):
    """Git owns source updates; a publication only creates ignored output and a link."""

    def qualified_for(self, source: Checkout) -> PublishingCheckout:
        """The explicit physical target must publish the caller's selected repository."""
        path = self.path.expanduser().absolute()
        checkout = self.checked(path)
        if path != checkout.path:
            raise ValueError("Publication checkout must be a physical path")
        if Repo.from_origin(checkout.path).github != Repo.from_origin(source.resolved().path).github:
            raise ValueError("Publication checkout must match the selected project's repository")
        return checkout

    def head(self) -> str:
        return Repo.git(self.path, "rev-parse", "HEAD").strip()

    def default_ref(self) -> str:
        branch = Repo.from_origin(self.path).default_branch()
        if Repo.git(self.path, "branch", "--show-current").strip() != branch:
            raise ValueError("Canonical publication requires origin's default branch")
        return f"refs/remotes/{Repo.remote}/{branch}"

    def require_head(self, expected: str) -> None:
        if self.head() != expected or Repo.git(self.path, "rev-parse", self.default_ref()).strip() != expected:
            raise ValueError("The publication checkout changed; revalidate the bundle first")

    def sync(self, update: CheckoutSync) -> CheckoutSyncReceipt:
        """Apply a declared update under the same lock as output publication."""
        with self.write_guard(self.common_dir / "publication"):
            before = CheckoutSyncState.capture(self)
            update.require_start(self, before)
            repository = Repo.from_origin(self.path)
            branch = repository.default_branch()
            with Repo.acquiring():
                Repo.git(self.path, "fetch", Repo.remote)
            target = Repo.git(self.path, "rev-parse", f"refs/remotes/{Repo.remote}/{branch}^{{commit}}").strip()
            update.require_target(target)
            if CheckoutSyncState.capture(self) != before:
                raise ValueError("Checkout witnesses changed during fetch; review a new update plan")
            Repo.git(self.path, "merge-base", "--is-ancestor", branch, target)
            retained = CheckoutEdits.capture(self, update.relocated_paths())
            update.select_branch(self, branch)
            Repo.git(self.path, "-c", "submodule.recurse=false", "merge", "--ff-only",
                     "--no-edit", "--no-overwrite-ignore", target)
            if CheckoutEdits.capture(self, update.relocated_paths()) != retained:
                raise ValueError("Checkout update changed unrelated local work; retain this state for inspection")
            after = CheckoutSyncState.capture(self)
            if after.head != target or after.branch != branch:
                raise ValueError("Checkout changed during sync; retain this state for inspection")
            return CheckoutSyncReceipt(update=update, before=before, after=after)

    def output(self, relative: Path) -> Path:
        """A physical, ignored, untracked output location, not a source-edit boundary."""
        if relative.is_absolute() or not relative.parts or ".." in relative.parts:
            raise ValueError("Publication paths must be nonempty checkout-relative paths")
        path = self.path / relative
        if path.parent.resolve() != path.parent:
            raise ValueError(f"Publication parent follows a symlink: {path}")
        if Repo.git(self.path, "--literal-pathspecs", "ls-files", "-z", "--", str(relative)):
            raise ValueError(f"Publication cannot replace tracked source: {relative}")
        if not Repo.answers(self.path, "check-ignore", "--quiet", "--no-index", "--", str(relative)):
            raise ValueError(f"Publication output must be ignored by Git: {relative}")
        return path


@dataclass(frozen=True, kw_only=True)
class PublicationFile(Sha256Digest):
    """A checkout entry's content and mode, including retained nested directory trees."""

    relative: Path
    mode: int

    @classmethod
    def observe(cls, root: Path, relative: Path) -> PublicationFile:
        """Capture a Git-local entry without following links out of the checkout."""
        if relative.is_absolute() or not relative.parts or ".." in relative.parts:
            raise ValueError("Checkout file must be a nonempty relative path")
        path = root / relative
        if path.parent.resolve() != path.parent:
            raise ValueError(f"Checkout file parent follows a symlink: {relative}")
        observed = path.lstat()
        if stat.S_ISLNK(observed.st_mode):
            digest = hashlib.sha256(os.fsencode(os.readlink(path))).hexdigest()
        elif stat.S_ISREG(observed.st_mode):
            with path.open("rb") as stream:
                digest = hashlib.file_digest(stream, "sha256").hexdigest()
        elif stat.S_ISDIR(observed.st_mode):
            tree = hashlib.sha256()
            for child in sorted(path.iterdir()):
                entry = cls.observe(root, child.relative_to(root))
                tree.update(os.fsencode(child.name) + b"\0")
                tree.update(entry.mode.to_bytes(4, "big"))
                tree.update(bytes.fromhex(entry.sha256))
            digest = tree.hexdigest()
        else:
            raise ValueError(f"Checkout requires a regular file, directory or symlink: {relative}")
        after = path.lstat()
        if (not os.path.samestat(observed, after)
                or (observed.st_mode, observed.st_size, observed.st_mtime_ns, observed.st_ctime_ns)
                != (after.st_mode, after.st_size, after.st_mtime_ns, after.st_ctime_ns)):
            raise ValueError(f"Checkout entry changed while capturing: {relative}")
        return cls(relative=relative, sha256=digest, mode=observed.st_mode)

    @classmethod
    def capture(cls, root: Path) -> tuple[PublicationFile, ...]:
        found = []
        for path in sorted(root.rglob("*")):
            observed = path.lstat()
            if stat.S_ISREG(observed.st_mode):
                found.append(cls.observe(root, path.relative_to(root)))
            elif not stat.S_ISDIR(observed.st_mode):
                raise ValueError(f"Publication requires regular files/directories: {path}")
        if not found:
            raise ValueError("Publication bundle is empty")
        return tuple(found)


@dataclass(frozen=True, kw_only=True)
class CheckoutEdits:
    """Exact staged, unstaged and nonignored untracked data, relative to HEAD."""

    staged: str
    unstaged: str
    untracked: tuple[PublicationFile, ...]

    @classmethod
    def capture(cls, checkout: PublishingCheckout, excluded: tuple[Path, ...] = ()) -> CheckoutEdits:
        paths = (".", *(f":(exclude,literal){path}" for path in excluded))
        options = ("--binary", "--full-index", "--no-ext-diff", "--no-textconv")
        staged = Repo.git_bytes(checkout.path, "--no-optional-locks", "diff", "--cached",
                                *options, "--", *paths)
        unstaged = Repo.git_bytes(checkout.path, "--no-optional-locks", "diff",
                                  *options, "--", *paths)
        names = Repo.git(checkout.path, "--no-optional-locks", "ls-files", "--others",
                         "--exclude-standard", "-z", "--", *paths)
        return cls(staged=hashlib.sha256(staged).hexdigest(),
                   unstaged=hashlib.sha256(unstaged).hexdigest(),
                   untracked=tuple(PublicationFile.observe(checkout.path, Path(name))
                                   for name in sorted(names.split("\0")) if name))


@dataclass(frozen=True, kw_only=True)
class CheckoutSyncState:
    """The physical repository, refs and local data a reviewed update observed."""

    checkout: Path
    common_dir: Path
    origin: str
    head: str
    branch: str
    default_branch: str
    default_head: str
    edits: CheckoutEdits

    @classmethod
    def capture(cls, checkout: PublishingCheckout) -> CheckoutSyncState:
        if checkout.path != checkout.path.resolve():
            raise ValueError("Sync requires a physical checkout")
        branch = Repo.from_origin(checkout.path).default_branch()
        return cls(checkout=checkout.path, common_dir=checkout.common_dir,
                   origin=Repo.git(checkout.path, "remote", "get-url", Repo.remote).strip(),
                   head=checkout.head(),
                   branch=Repo.git(checkout.path, "branch", "--show-current").strip(),
                   default_branch=branch,
                   default_head=Repo.git(checkout.path, "rev-parse", f"refs/heads/{branch}").strip(),
                   edits=CheckoutEdits.capture(checkout))


class CheckoutSync(TaggedUnion, affix="CheckoutSync"):
    """One supported Git transition; every member preserves unrelated local work."""

    def relocated_paths(self) -> tuple[Path, ...]:
        return ()

    @abstractmethod
    def require_start(self, checkout: PublishingCheckout, state: CheckoutSyncState) -> None: ...

    def require_target(self, target: str) -> None:
        """The ordinary clean sync follows the freshly fetched default branch."""

    def select_branch(self, checkout: PublishingCheckout, branch: str) -> None:
        """The ordinary clean sync is already on the selected branch."""


@dataclass(frozen=True, kw_only=True)
class FastForwardCheckoutSync(TaggedRecordMember, CheckoutSync):
    """The existing clean/default-branch update contract."""

    def require_start(self, checkout: PublishingCheckout, state: CheckoutSyncState) -> None:
        checkout.default_ref()
        if Repo.git(checkout.path, "--no-optional-locks", "status", "--porcelain", "--untracked-files=no").strip():
            raise ValueError("Canonical sync refuses local tracked changes")


@dataclass(frozen=True, kw_only=True)
class PreservedCheckoutSync(TaggedRecordMember, CheckoutSync):
    """Relocate explicitly named saved changes through their existing commit, then sync."""

    expected: CheckoutSyncState
    preservation: str
    target: str
    files: tuple[PublicationFile, ...]

    @classmethod
    def capture(cls, checkout: PublishingCheckout, preservation: str,
                paths: tuple[Path, ...]) -> PreservedCheckoutSync:
        with checkout.write_guard(checkout.common_dir / "publication"):
            state = CheckoutSyncState.capture(checkout)
            branch = Repo.from_origin(checkout.path).default_branch()
            update = cls(expected=state,
                         preservation=Repo.git(checkout.path, "rev-parse", f"{preservation}^{{commit}}").strip(),
                         target=Repo.git(checkout.path, "rev-parse", f"refs/remotes/{Repo.remote}/{branch}^{{commit}}").strip(),
                         files=tuple(PublicationFile.observe(checkout.path, path) for path in paths))
            update.require_start(checkout, state)
            return update

    def relocated_paths(self) -> tuple[Path, ...]:
        return tuple(item.relative for item in self.files)

    def require_start(self, checkout: PublishingCheckout, state: CheckoutSyncState) -> None:
        if state != self.expected:
            raise ValueError("Preserved sync witnesses changed; capture and review a new plan")
        if not self.files or len(set(self.relocated_paths())) != len(self.files):
            raise ValueError("Preserved sync requires distinct, explicitly named saved files")
        for commit in (self.preservation, self.target):
            if not Repo.full_commit.fullmatch(commit):
                raise ValueError("Preserved sync requires full, pinned commit IDs")
        Repo.require_local_commits(checkout.path, self.preservation, self.target)
        saved = Repo.tree_objects(checkout.path, self.preservation,
                                  tuple(str(path) for path in self.relocated_paths()))
        if set(saved) != {str(path) for path in self.relocated_paths()}:
            raise ValueError("Preservation commit is missing a named file")
        modes = Repo.git(checkout.path, "ls-tree", "-z", "--format=%(objectmode)%x09%(path)",
                         self.preservation, "--", *(str(path) for path in self.relocated_paths()))
        saved_modes = {name: int(mode, 8) for mode, name in
                       (entry.split("\t", 1) for entry in modes.split("\0") if entry)}
        for item in self.files:
            if PublicationFile.observe(checkout.path, item.relative) != item:
                raise ValueError(f"Saved live bytes or mode changed: {item.relative}")
            if not stat.S_ISREG(item.mode):
                raise ValueError(f"Preserved sync requires regular saved files: {item.relative}")
            executable = bool(item.mode & stat.S_IXUSR)
            if executable != bool(saved_modes[str(item.relative)] & stat.S_IXUSR):
                raise ValueError(f"Live mode does not match its preservation commit: {item.relative}")
            blob = Repo.git(checkout.path, "hash-object", "--no-filters", "--", str(item.relative)).strip()
            if blob != saved[str(item.relative)]:
                raise ValueError(f"Live file does not match its preservation commit: {item.relative}")
        paths = tuple(str(path) for path in self.relocated_paths())
        staged = Repo.git(checkout.path, "--literal-pathspecs", "diff", "--cached",
                          "--name-only", "-z", "--", *paths)
        unsaved_index = Repo.git(checkout.path, "--literal-pathspecs", "diff", "--cached",
                                 "--name-only", "-z", self.preservation, "--", *paths)
        if set(filter(None, staged.split("\0"))) & set(filter(None, unsaved_index.split("\0"))):
            raise ValueError("Preservation commit does not retain a staged version of a transferred file")
        changed = Repo.git(checkout.path, "diff", "--name-only", "-z", state.head,
                           self.preservation, "--").split("\0")
        if set(filter(None, changed)) != set(saved):
            raise ValueError("Preservation commit changes paths outside the named transfer")
        exclusions = (".", *(f":(exclude,literal){path}" for path in self.relocated_paths()))
        retained_staged = Repo.git(checkout.path, "diff", "--cached", "--name-only", "-z",
                                   "--", *exclusions)
        retained_unstaged = Repo.git(checkout.path, "diff", "--name-only", "-z", "--", *exclusions)
        retained_paths = tuple(sorted(set(filter(None, (retained_staged + retained_unstaged).split("\0")))))
        if not retained_paths:
            return
        for revision in (self.preservation, state.default_head, self.target):
            if not Repo.answers(checkout.path, "--literal-pathspecs", "diff", "--quiet",
                                "--no-ext-diff", "--no-textconv", state.head, revision,
                                "--", *retained_paths):
                raise ValueError("Transition changes the base or mode of unrelated local edits")

    def require_target(self, target: str) -> None:
        if target != self.target:
            raise ValueError("Fetched default branch changed; capture and review a new preserved plan")

    def select_branch(self, checkout: PublishingCheckout, branch: str) -> None:
        paths = tuple(str(path) for path in self.relocated_paths())
        Repo.git(checkout.path, "--literal-pathspecs", "add", "--", *paths)
        saved = Repo.tree_objects(checkout.path, self.preservation, paths)
        for path in paths:
            if Repo.git(checkout.path, "rev-parse", f":{path}").strip() != saved[path]:
                raise ValueError(f"Index adoption differs from saved blob: {path}; retain for inspection")
        Repo.git(checkout.path, "-c", "submodule.recurse=false", "switch",
                 "--no-overwrite-ignore", "--detach", self.preservation)
        Repo.git(checkout.path, "-c", "submodule.recurse=false", "switch",
                 "--no-overwrite-ignore", branch)


@dataclass(frozen=True, kw_only=True)
class CheckoutSyncReceipt:
    """A Git transition and its retained-data witnesses, never installation evidence."""

    update: CheckoutSync
    before: CheckoutSyncState
    after: CheckoutSyncState


@dataclass(frozen=True, kw_only=True)
class CheckoutPublication(CheckoutMove):
    """An immutable new bundle and compare-before-replace publication link."""

    checkout: PublishingCheckout
    link: Path
    previous: Path

    def publish(self) -> tuple[Path, int]:
        with self.checkout.write_guard(self.checkout.common_dir / "publication"):
            self.checkout.require_head(self.head)
            destination = self.checkout.output(self.destination)
            link = self.checkout.output(self.link)
            previous = self.checkout.output(self.previous)
            if (destination == previous or destination in previous.parents
                    or previous in destination.parents):
                raise ValueError("New and previous publication bundles must be disjoint")
            for bundle in (destination, previous):
                if bundle == link or bundle in link.parents or link in bundle.parents:
                    raise ValueError("Publication bundles and link must be separate paths")
            if destination.exists() or destination.is_symlink():
                raise FileExistsError(f"Publication destination already exists: {destination}")
            if not link.is_symlink() or link.resolve(strict=True) != previous:
                raise ValueError("Publication link changed; revalidate the previous bundle first")
            if not self.source.is_dir() or self.source != self.source.resolve():
                raise ValueError("Publication source must be a physical directory")
            before = PublicationFile.capture(self.source)
            # copytree exclusively creates the destination. A failed copy is retained and
            # never made current; another call cannot silently overwrite its evidence.
            shutil.copytree(self.source, destination)
            if before != PublicationFile.capture(destination) or before != PublicationFile.capture(self.source):
                raise ValueError("Publication bytes or modes changed during copying; link unchanged")
            self.checkout.require_head(self.head)
            if link.resolve(strict=True) != previous:
                raise ValueError("Publication link changed during copying; new bundle retained")
            replace_link(link, Path(os.path.relpath(destination, link.parent)))
            return destination, len(before)
