"""The ``agent-comms-resources`` CLI.

Three verbs, one per concrete consumer of this package:

* ``scan`` runs every :class:`ResourceLimit` member and prints the JSON summary
  the old ``agent_resource_check.py --assert-headroom`` printed.
* ``users PATH [PATH ...]`` emits a JSON line per process holding any handle
  on the given paths.
* ``free PATH [PATH ...]`` prints each given path no process holds; exits 1
  if any process was unreadable (we might be missing a holder).

The verdict dispatch follows :class:`ResourceLimit.members()`; a new resource
is one subclass under ``agent_comms.resources.limits``, not an edit here.
"""
from __future__ import annotations

import argparse
import datetime
import json
import logging
import os
import re
import shlex
import shutil
import subprocess
import sys
from abc import abstractmethod
from dataclasses import asdict, dataclass, field
from functools import partial
from pathlib import Path
from typing import ClassVar, TextIO

from metaclass_registry.declared_family import DeclaredFamily

from agent_comms.execution.process_identity import LinuxProcessPlatform
from agent_comms.projects.storage_floor import StorageFloor
from agent_comms.resources.limit import (
    Act,
    Attention,
    Healthy,
    Observation,
    ResourceLimit,
    Scan,
    Verdict,
    scan,
)
from agent_comms.resources.procfs import CPULoad, MemoryInfo, MemoryPressure
from agent_comms.storage.store_files import AtomicFile

GIB = 1024**3

@dataclass(frozen=True, slots=True)
class StatReadFailure:
    error: Exception

    def message(self) -> str:
        return str(self.error)


@dataclass(frozen=True)
class DiskObservation(Observation):
    path: str = ""
    free_bytes: int = 0

    def contribute_report(self, free_gib: dict[str, float], report: dict[str, object]) -> None:
        free_gib[self.path] = round(self.free_bytes / GIB, 1)
@dataclass(frozen=True)
class DiskLimit(ResourceLimit, declared_name=None):
    """Free space on one mounted path. Not a family member itself; its concrete
    subclasses below hold the thresholds that lived inline in the old
    ``LIMITS`` dict. One dynamic subclass (``HomeDiskLimit``) reads the
    critical floor from :class:`StorageRule`.
    """
    path: ClassVar[Path] = Path("/")
    warn_bytes: ClassVar[int] = 8 * GIB
    critical_bytes: ClassVar[int] = 4 * GIB

    def verdict(self) -> Verdict:
        info = os.statvfs(str(self.path))
        free = info.f_bavail * info.f_frsize
        observation = DiskObservation(
            resource=self.declared_name,
            summary=f"{self.path} free {free / GIB:.1f} GiB",
            path=str(self.path),
            free_bytes=free,
        )
        if free < self.critical_bytes:
            return Act(observation=observation, reason="below critical floor")
        if free < self.warn_bytes:
            return Attention(observation=observation, reason="below warn floor")
        return Healthy(observation=observation)
class RootDiskLimit(DiskLimit):
    """Root filesystem headroom; inherits DiskLimit's defaults directly."""
class TmpDiskLimit(DiskLimit):
    path = Path("/tmp")
    warn_bytes = 4 * GIB
    critical_bytes = 2 * GIB
class ShmDiskLimit(DiskLimit):
    path = Path("/dev/shm")
    warn_bytes = 4 * GIB
    critical_bytes = 2 * GIB
@dataclass(frozen=True)
class HomeDiskLimit(DiskLimit):
    """``/home`` free space with the critical band read from the project's
    :class:`StorageRule` instead of a literal; its warn band stays declared."""
    path: ClassVar[Path] = Path("/home")
    warn_bytes: ClassVar[int] = 20 * GIB
    default_root: ClassVar[Path] = Path.home() / ".agent-comms"
    root: Path = field(default_factory=lambda: HomeDiskLimit.default_root)

    @property
    def critical_bytes(self) -> int:
        return int(StorageFloor.read_floor_gib(self.root) * GIB)
@dataclass(frozen=True)
class MemoryObservation(Observation):
    available_bytes: int = 0

    def contribute_report(self, free_gib: dict[str, float], report: dict[str, object]) -> None:
        report["ram_available_gib"] = round(self.available_bytes / GIB, 1)
class MemoryLimit(ResourceLimit):
    """Available RAM. The old script spelled the numbers (3 GiB critical,
    8 GiB warn) inline inside a six-line if-cascade across every memory signal."""
    warn_bytes: ClassVar[int] = 8 * GIB
    critical_bytes: ClassVar[int] = 3 * GIB

    def verdict(self) -> Verdict:
        info = MemoryInfo.read()
        observation = MemoryObservation(
            resource=self.declared_name,
            summary=f"RAM available {info.available_bytes / GIB:.1f} GiB",
            available_bytes=info.available_bytes,
        )
        if info.available_bytes < self.critical_bytes:
            return Act(observation=observation, reason="below critical floor")
        if info.available_bytes < self.warn_bytes:
            return Attention(observation=observation, reason="below warn floor")
        return Healthy(observation=observation)
@dataclass(frozen=True)
class SwapObservation(Observation):
    used_bytes: int = 0

    def contribute_report(self, free_gib: dict[str, float], report: dict[str, object]) -> None:
        report["swap_used_gib"] = round(self.used_bytes / GIB, 1)
class SwapLimit(ResourceLimit):
    """Swap used above this attention threshold. Idle pages in swap are not
    pressure by themselves — that's :class:`MemoryStallLimit`'s job — but a
    sustained high swap-used combined with any stall is the right warn signal."""
    attention_bytes: ClassVar[int] = 8 * GIB

    def verdict(self) -> Verdict:
        info = MemoryInfo.read()
        observation = SwapObservation(
            resource=self.declared_name,
            summary=f"swap used {info.swap_used_bytes / GIB:.1f} GiB",
            used_bytes=info.swap_used_bytes,
        )
        if info.swap_used_bytes > self.attention_bytes:
            return Attention(observation=observation, reason="swap used over threshold")
        return Healthy(observation=observation)
@dataclass(frozen=True)
class MemoryStallObservation(Observation):
    full_avg60_percent: float = 0.0
class MemoryStallLimit(ResourceLimit):
    """Kernel PSI full memory stall over 60 s. The real backlog signal: idle
    pages parked in swap don't count, actual stalled wall-time does."""
    warn_percent: ClassVar[float] = 2.0
    critical_percent: ClassVar[float] = 10.0

    def verdict(self) -> Verdict:
        pressure = MemoryPressure.read()
        observation = MemoryStallObservation(
            resource=self.declared_name,
            summary=f"memory stall {pressure.full_avg60_percent:.1f}% over 60 s",
            full_avg60_percent=pressure.full_avg60_percent,
        )
        if pressure.full_avg60_percent > self.critical_percent:
            return Act(observation=observation, reason="PSI full avg60 above critical")
        if pressure.full_avg60_percent > self.warn_percent:
            return Attention(observation=observation, reason="PSI full avg60 above warn")
        return Healthy(observation=observation)
@dataclass(frozen=True)
class CPUObservation(Observation):
    load_1min: float = 0.0
    cores: int = 0
    utilization: float = 0.0
class CPULimit(ResourceLimit):
    """Host 1-minute load vs online cores.

    Reports :class:`Attention` below ``parallel_floor`` (a step that should be
    saturating parallel work is instead running serial on one core — the
    Nov 8, 2026 install at 14% CPU for 40 minutes that nobody noticed), and
    :class:`Act` above ``saturation_ceiling`` (the host is so loaded that a
    background job is stealing from active work). The fact
    :mod:`rules/evidence.md` carries as a human rule ("look at the machine
    while it runs") turned into a running check.
    """
    parallel_floor: ClassVar[float] = 0.25
    saturation_ceiling: ClassVar[float] = 0.95

    def verdict(self) -> Verdict:
        load = CPULoad.read()
        observation = CPUObservation(
            resource=self.declared_name,
            summary=f"load {load.load_1min:.2f} on {load.cores} cores "
                    f"({load.utilization * 100:.0f}%)",
            load_1min=load.load_1min,
            cores=load.cores,
            utilization=load.utilization,
        )
        if load.utilization > self.saturation_ceiling:
            return Act(observation=observation, reason="host saturated")
        if load.utilization < self.parallel_floor:
            return Attention(
                observation=observation,
                reason="low utilization — serial step on parallel host?",
            )
        return Healthy(observation=observation)
@dataclass(frozen=True)
class BranchObservation(Observation):
    local_branches: int = 0
    stale_branches: tuple[str, ...] = ()
@dataclass(frozen=True)
class BranchLimit(ResourceLimit):
    """Stale local branches in a git checkout.

    Attention if more than ``attention_count`` stale local branches exist
    (longer than ``stale_days`` since their last commit, not currently checked
    out). Default repo is the current working directory; the CLI reads itself
    without args.
    """
    repo: Path = field(default_factory=Path.cwd)
    stale_days: int = 30
    attention_count: int = 10

    def verdict(self) -> Verdict:
        out = subprocess.run(
            ["git", "-C", str(self.repo), "for-each-ref",
             "--format=%(refname:short)\t%(committerdate:iso8601-strict)",
             "refs/heads/"],
            capture_output=True, text=True, timeout=10, check=False,
        )
        if out.returncode != 0:
            raise OSError(f"git for-each-ref refused: {out.stderr.strip()}")
        current = subprocess.run(
            ["git", "-C", str(self.repo), "symbolic-ref", "--quiet", "--short", "HEAD"],
            capture_output=True, text=True, timeout=5, check=False,
        ).stdout.strip()
        cutoff = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=self.stale_days)
        stale: list[str] = []
        total = 0
        for line in out.stdout.splitlines():
            if not line:
                continue
            total += 1
            name, _, when = line.partition("\t")
            if not when or name == current:
                continue
            try:
                parsed = datetime.datetime.fromisoformat(when)
            except ValueError as error:
                logging.getLogger(__name__).debug("Unparsed branch timestamp skipped: %s", error)
                continue
            if parsed < cutoff:
                stale.append(name)
        observation = BranchObservation(
            resource=self.declared_name,
            summary=f"{total} local branches, {len(stale)} stale over {self.stale_days}d",
            local_branches=total,
            stale_branches=tuple(sorted(stale)),
        )
        if len(stale) > self.attention_count:
            return Attention(
                observation=observation,
                reason=f"{len(stale)} stale branches: consolidate",
            )
        return Healthy(observation=observation)


@dataclass
class ProcessPathUse:
    """One process observation; paths come from interface matches."""
    pid: int
    start_time: int | None = None
    matches: dict[str, list[str]] = field(default_factory=dict)
    unreadable: dict[str, str] = field(default_factory=dict)

    @property
    def paths(self) -> list[str]:
        return sorted({path for paths in self.matches.values() for path in paths})

    def emit(self, stream: TextIO) -> None:
        print(json.dumps({**asdict(self), "paths": self.paths}, sort_keys=True), file=stream)
@dataclass(frozen=True)
class ProcFile(DeclaredFamily, affix="File", discovery_package="agent_comms.resources"):
    """One real proc file, owning its read operation and query-copy handling."""

    path: Path

    @property
    def name(self) -> str:
        return self.path.name

    @abstractmethod
    def read(self) -> bytes:
        """Read this process interface."""

    def normalize(self, walk: ProcessPathWalk, data: bytes) -> bytes:
        return data

    def record_missing(self, result: ProcessPathUse, error: OSError) -> None:
        result.unreadable[self.name] = str(error)
class FixedProcFile(ProcFile, declared_name=None):
    """A proc filename present once per process."""
class LinkProcFile(ProcFile, declared_name=None):
    """A process interface whose symlink names its resource."""

    def read(self) -> bytes:
        return os.fsencode(self.path.readlink())
class BytesProcFile(ProcFile, declared_name=None):
    """A process interface exposing bytes."""

    def read(self) -> bytes:
        return self.path.read_bytes()
class ExeFile(FixedProcFile, LinkProcFile):
    """The executable link."""
class CwdFile(FixedProcFile, LinkProcFile):
    """The working-directory link."""
class CmdlineFile(FixedProcFile, BytesProcFile):
    """Arguments, with this query removed from ancestor copies."""

    def normalize(self, walk: ProcessPathWalk, data: bytes) -> bytes:
        return walk._command_line(data)
class EnvironFile(FixedProcFile, BytesProcFile):
    """Environment values, preserving all but sudo's copy of this query."""

    def normalize(self, walk: ProcessPathWalk, data: bytes) -> bytes:
        return walk._environment(data)
class MapsFile(FixedProcFile, BytesProcFile):
    """Memory-mapped resource names."""
class FdFile(LinkProcFile):
    """An individual descriptor; a closed descriptor no longer names a resource."""

    @property
    def name(self) -> str:
        return f"{self.declared_name}/{self.path.name}"

    def record_missing(self, result: ProcessPathUse, error: OSError) -> None:
        """Closing a descriptor while it is inspected is ordinary process activity."""
class DirectoryQuery(DeclaredFamily, affix="Query",
                     discovery_package="agent_comms.resources"):
    """Report mode for a path-ownership walk.

    One member declares one way of reporting: list every process holding a
    handle, or list every path with no process holding it. Both read the same
    /proc walk; each carries its own :meth:`report` for the exit-code and
    stdout shape the CLI expects.
    """

    @abstractmethod
    def report(self, walk: ProcessPathWalk) -> int:
        """Emit the query's output and return the process exit code."""
class UsersQuery(DirectoryQuery):
    """List every process that holds any handle on the given paths."""
    def report(self, walk: ProcessPathWalk) -> int:
        found = False
        for process in walk:
            process.emit(sys.stdout)
            found = True
        return int(found)
class FreeQuery(DirectoryQuery):
    """List paths with no process handles; leave them uncleared if a process is unreadable."""

    def report(self, walk: ProcessPathWalk) -> int:
        processes = tuple(walk)
        unreadable = tuple(process for process in processes if process.unreadable)
        if unreadable:
            for process in unreadable:
                process.emit(sys.stderr)
            return 1
        used = set().union(*(process.paths for process in processes), set())
        for path in walk.paths:
            if str(path) not in used:
                print(path)
        return 0
PF_KTHREAD = 0x00200000
_SHELL_BOUNDARIES = frozenset(
    (b";", b"&&", b"||", b"|", b"&", b"(", b")", b">", b">>", b"<", b"<<", b">&", b"<&")
)
@dataclass
class ProcessPathWalk:
    """One pass through /proc that reports which processes hold any of these
    paths across their interfaces (exe, cwd, cmdline, environ, maps, fd/*).

    Ignore this process, kernel threads and copies of this exact query in
    ancestor command lines and sudo's command record. Keep other ancestor
    arguments, environment values and actual file handles visible.
    """
    paths: tuple[Path, ...]

    def __post_init__(self) -> None:
        self.query_arguments = tuple(os.fsencode(argument) for argument in sys.argv[1:])
        self.paths = tuple(dict.fromkeys(path.expanduser().absolute() for path in self.paths))
        aliases: dict[bytes, set[str]] = {}
        for path in self.paths:
            for name in (os.fsencode(path), os.fsencode(os.path.realpath(path))):
                aliases.setdefault(name.rstrip(b"/") or b"/", set()).add(str(path))
        # Prefer the longest alias; include its queried ancestors.
        self.path_matches: dict[bytes, set[str]] = {}
        for name in aliases:
            owners: set[str] = set()
            parent = name
            while True:
                owners.update(aliases.get(parent, ()))
                if parent == b"/":
                    break
                parent = parent.rpartition(b"/")[0] or b"/"
            self.path_matches[name] = owners
        expressions = (re.escape(name) + (rb"(?=$|[/\x00\s:'\"])" if name != b"/" else b"")
                       for name in sorted(aliases, key=len, reverse=True))
        self.pattern = re.compile(b"(?:" + b"|".join(expressions) + b")")
        command = Path(sys.argv[0])
        self.commands = {
            os.fsencode(str(command)),
            os.fsencode(str(command.absolute())),
            os.fsencode(command.name),
        }
        self.ancestors: set[tuple[int, int]] = set()
        self.platform = LinuxProcessPlatform()
        pid = os.getpid()
        while pid:
            try:
                record = self.platform._stat(pid)
            except (ProcessLookupError, OSError, ValueError, IndexError) as error:
                logging.getLogger(__name__).debug("Ancestor walk stopped: %s", error)
                break
            key = (record.identity.pid, record.identity.start_time)
            if key in self.ancestors:
                break
            self.ancestors.add(key)
            pid = record.parent

    def _without_query(self, arguments: list[bytes]) -> list[bytes]:
        """Strip this walk's query argument block, preserving other ancestor arguments."""
        result: list[bytes] = []
        index = 0
        query = list(self.query_arguments)
        while index < len(arguments):
            argument = arguments[index]
            end = index + 1 + len(query)
            result.append(argument)
            if (query and argument in self.commands
                    and arguments[index + 1:end] == query
                    and (end == len(arguments) or arguments[end] in _SHELL_BOUNDARIES)):
                index = end
            else:
                index += 1
        return result

    def _mentions_query(self, argument: bytes) -> bool:
        if not self.query_arguments:
            return False
        return (self.query_arguments[0] in argument
                and any(command in argument for command in self.commands))

    def _command_line(self, data: bytes) -> bytes:
        arguments = data.removesuffix(b"\x00").split(b"\x00")
        for index, argument in enumerate(arguments):
            if not self._mentions_query(argument):
                continue
            try:
                lexer = shlex.shlex(os.fsdecode(argument), posix=True, punctuation_chars=True)
                lexer.whitespace_split = True
                lexer.commenters = ""
                tokens = [os.fsencode(token) for token in lexer]
            except ValueError as error:
                logging.getLogger(__name__).debug("Unparsed process arguments retained: %s", error)
                continue  # Unparsed arguments remain visible, never clear.
            arguments[index] = b" ".join(self._without_query(tokens))
        return b"\x00".join(self._without_query(arguments))

    def _environment(self, data: bytes) -> bytes:
        """Normalize sudo's command copy; other environment values remain readers."""
        return b"\x00".join(
            key + separator + (self._command_line(value) if key == b"SUDO_COMMAND" else value)
            for key, separator, value in (entry.partition(b"=") for entry in data.split(b"\x00"))
        )

    def _still_live(self, pid: int, before_key: tuple[int, int], result: ProcessPathUse) -> bool:
        try:
            record = self.platform._stat(pid)
        except (FileNotFoundError, ProcessLookupError):
            return False
        except (PermissionError, OSError, ValueError, IndexError) as error:
            result.unreadable["stat"] = StatReadFailure(error).message()
            return True
        after_key = (record.identity.pid, record.identity.start_time)
        if after_key != before_key:
            result.unreadable["stat"] = "PID changed during inspection"
        return True

    def _read_interface(self, pid: int, before_key: tuple[int, int], source: ProcFile,
                        result: ProcessPathUse) -> bool:
        try:
            data = source.read()
        except (FileNotFoundError, ProcessLookupError) as error:
            if not self._still_live(pid, before_key, result):
                return False
            source.record_missing(result, error)
        except PermissionError as error:
            result.unreadable[source.name] = str(error)
        else:
            if before_key in self.ancestors:
                data = source.normalize(self, data)
            paths = set().union(*(self.path_matches[match.group()]
                                  for match in self.pattern.finditer(data)), set())
            if paths:
                result.matches[source.name] = sorted(paths)
        return True

    def _inspect(self, pid: int) -> ProcessPathUse | None:
        result = ProcessPathUse(pid)
        try:
            record = self.platform._stat(pid)
        except (FileNotFoundError, ProcessLookupError):
            return None
        except (PermissionError, OSError, ValueError, IndexError) as error:
            result.unreadable["stat"] = StatReadFailure(error).message()
            return result
        if record.flags & PF_KTHREAD:
            return None  # kernel thread; no userspace handles
        before_key = (record.identity.pid, record.identity.start_time)
        result.start_time = record.identity.start_time
        proc = Path(f"/proc/{pid}")
        for member in ProcFile.members_with(FixedProcFile):
            source = member(proc / member.declared_name)
            if not self._read_interface(pid, before_key, source, result):
                return None
        try:
            for descriptor in (proc / FdFile.declared_name).iterdir():
                if not self._read_interface(pid, before_key, FdFile(descriptor), result):
                    return None
        except (FileNotFoundError, ProcessLookupError) as error:
            if not self._still_live(pid, before_key, result):
                return None
            result.unreadable[FdFile.declared_name] = str(error)
        except PermissionError as error:
            result.unreadable[FdFile.declared_name] = str(error)
        if not self._still_live(pid, before_key, result):
            return None
        return result if result.matches or result.unreadable else None

    def __iter__(self):
        for proc in sorted(
            Path("/proc").iterdir(),
            key=lambda entry: int(entry.name) if entry.name.isdecimal() else -1,
        ):
            if not proc.name.isdecimal() or int(proc.name) == os.getpid():
                continue
            result = self._inspect(int(proc.name))
            if result is not None:
                yield result


STATE_FILE = Path.home() / ".local/state/agent-comms/resource-alert.json"


def scan_limits(root: Path) -> tuple[ResourceLimit, ...]:
    """The limit set the old ``agent_resource_check`` watched, plus the two new
    members (CPU, branches). Discovery stays explicit here so the CLI's
    contract is readable; family consumers that want every declared member
    call :meth:`ResourceLimit.members` themselves."""
    return (
        RootDiskLimit(),
        TmpDiskLimit(),
        ShmDiskLimit(),
        HomeDiskLimit(root=root),
        MemoryLimit(),
        MemoryStallLimit(),
        SwapLimit(),
        CPULimit(),
        BranchLimit(),
    )


def scan_report(result: Scan) -> dict:
    """Shape the scan into JSON: each observation contributes its own summary fields."""
    free_gib: dict[str, float] = {}
    report: dict[str, object] = {
        "level": result.level,
        "reasons": list(result.reasons),
        "free_gib": free_gib,
        "ram_available_gib": None,
        "swap_used_gib": None,
        "verdicts": [
            {
                "resource": verdict.observation.resource,
                "severity": verdict.declared_name,
                "summary": verdict.observation.summary,
                "reason": verdict.report_reason,
            }
            for verdict in result.verdicts
        ],
        "failures": [{"resource": name, "error": error}
                     for name, error in result.failures],
    }
    for verdict in result.verdicts:
        verdict.observation.contribute_report(free_gib, report)
    return report


def monitor_notify(level: str, reasons: tuple[str, ...]) -> None:
    """Keep the old ``--monitor`` behaviour: notify-send on a level change."""
    try:
        previous = json.loads(STATE_FILE.read_text()).get("level")
    except (FileNotFoundError, PermissionError, json.JSONDecodeError):
        previous = None
    if previous == level:
        return
    STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    AtomicFile(STATE_FILE).write_text(json.dumps({"level": level, "reasons": list(reasons)}) + "\n")
    if level != "healthy" and shutil.which("notify-send"):
        subprocess.run(
            ["notify-send", "-u", "critical" if level == "act" else "normal",
             "Agent resource pressure", "; ".join(reasons)],
            timeout=3, check=False,
        )


def _scan(args: argparse.Namespace) -> int:
    result = scan(scan_limits(args.root))
    print(json.dumps(scan_report(result), sort_keys=True))
    if args.monitor:
        monitor_notify(result.level, result.reasons)
    if args.assert_healthy and result.level != "healthy":
        return 2
    return 0


def _query(query: type[DirectoryQuery], args: argparse.Namespace) -> int:
    walk = ProcessPathWalk(paths=tuple(args.paths))
    return query().report(walk)


def main() -> None:
    parser = argparse.ArgumentParser(prog="agent-comms-resources", description=__doc__)
    subparsers = parser.add_subparsers(dest="verb", required=True)

    scan_parser = subparsers.add_parser("scan", help="run every resource limit and print JSON")
    scan_parser.add_argument(
        "--root", type=Path,
        default=HomeDiskLimit.default_root,
        help="project root for HomeDiskLimit's StorageRule lookup",
    )
    scan_parser.add_argument("--assert-healthy", action="store_true",
                             help="exit 2 if any limit is not healthy")
    scan_parser.add_argument("--monitor", action="store_true",
                             help="notify-send on a level change from the stored state")
    scan_parser.set_defaults(handler=lambda args: _scan(args))

    for query in DirectoryQuery.members_with(DirectoryQuery):
        query_parser = subparsers.add_parser(query.declared_name, help=query.__doc__)
        query_parser.add_argument("paths", nargs="+", type=Path)
        query_parser.set_defaults(handler=partial(_query, query))

    args = parser.parse_args()
    raise SystemExit(args.handler(args))


if __name__ == "__main__":
    main()
