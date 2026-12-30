"""Antigravity CLI and cloud leaf of the rule gate (agent_comms.team.rule_deal).

Antigravity writes one `CHECKPOINT` line to its JSONL transcript whenever it compacts context
and invokes lifecycle hooks from `~/.gemini/config/hooks.json` or `.agents/hooks.json` with
`transcriptPath`, `cwd`, `workspacePaths` and `toolCall`. This module reuses `DealtRuleGate`,
`DeckReader`, `AuditDue` and `CompactedDeal` directly so Antigravity sessions receive the exact
same startup and post-compaction rule deal as Pi and Claude Code.
"""

from __future__ import annotations

import json
import os
import shlex
import sqlite3
from abc import ABC, abstractmethod
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import ClassVar

from metaclass_registry.declared_family import DeclaredFamily

from agent_comms.cli_bridges.antigravity_transcript import (
    AntigravityJsonLines,
    AntigravityTranscript,
)
from agent_comms.cli_bridges.goal_semantics import AntigravityGoalHarness, GoalCursorState
from agent_comms.cli_bridges.session_watch import WatchClaim
from agent_comms.cli_bridges.shared import Serve
from agent_comms.comms import Comms, client_wire
from agent_comms.context_segments.watcher import WatcherRole
from agent_comms.execution.context_reading import ContextUsage
from agent_comms.execution.pi_counts import PiCount, ReportedCount, UnreportedCount
from agent_comms.execution.process_platform import ProcessIdentity
from python_introspect.nominal.field_codec import FieldCodec, MalformedRecord
from python_introspect.nominal.text_digest import TextDigest
from agent_comms.projects.repo import Repo
from agent_comms.registry.agent_settings import AgentSettings
from agent_comms.registry.agent_settings_wire import (
    AgentSettingsScope,
    GlobalSettingsScope,
    ProjectSettingsScope,
    ThreadSettingsScope,
)
from agent_comms.registry.scoped_rule_deal import ScopedRuleDeal, default_settings_root_if_present
from agent_comms.registry.threads import Thread
from agent_comms.storage.store_files import AtomicFile
from agent_comms.team.compaction_recovery import ThreadCompactionRecovery
from agent_comms.team.deal_delivery import (
    DealDelivery,
    EmptyDealDelivery,
    InjectedDelivery,
    ReadSpan,
)
from agent_comms.team.rule_deal import (
    CompactedDeal,
    CompactionDeal,
    DealTrigger,
    DealtRuleGate,
    Owed,
    Redeals,
    RuleGateSettings,
    StartedDeal,
    TupleDealDeliveryAction,
    UnstampedCompactionDeal,
)
from agent_comms.team.rule_deal_audit import AuditDue
from agent_comms_hooks.shell_commands import is_whole_of, way_out
from agent_comms_hooks.skill import DeckReader, RulesOnly
from agent_comms_hooks.watch import SessionCommandError


@dataclass(frozen=True, slots=True)
class _InjectedDealAction(TupleDealDeliveryAction):
    gate: AntigravityRuleGate
    reader: type[DeckReader]
    trigger: DealTrigger
    repos: tuple[Repo, ...]
    guidance: tuple[str, ...] = ()

    def deliver_deal(self) -> tuple[str, ...]:
        return self.gate._deliver_injected(self.reader, self.trigger, self.repos, self.guidance)


@dataclass(frozen=True, slots=True)
class _AntigravityCompactionRecovery(ThreadCompactionRecovery):
    """Bound Antigravity session reusing Core's shared `ThreadCompactionRecovery` owner."""

    comms: Comms
    thread: Thread


_CHECKPOINT_SUFFIX = ".agy-checkpoint.json"
_GOAL_CURSOR_NAME = ".agy-goal-cursor.json"
_BOUND_THREAD_NAME = ".agy-thread.json"
_MAX_READ_LINES = 800
_MAX_READ_BYTES = 46_080
# Antigravity truncates an individual injected systemMessage around ~48.9 KB; splitting
# per dealt file at 40 KB keeps every injected step well below that ceiling with zero loss.
_MAX_INJECT_BYTES = 40_000
_WATCH_PROGRAMS = frozenset({"agent-comms-inbox-watch"})
_COMMS_HELPER_VERBS = frozenset({"run-watch", "wake-on", "call", "status", "list-deal", "use-thread"})


def _nonnegative_int(value: object, default: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int | str):
        return default
    stripped = str(value).strip()
    return int(stripped) if stripped.isdigit() else default


def _positive_int(value: object, default: int) -> int:
    parsed = _nonnegative_int(value, 0)
    return parsed if parsed > 0 else default


def _str_value(mapping: Mapping[str, object], key: str) -> str:
    raw = mapping.get(key)
    return raw if isinstance(raw, str) else ""


def _mapping_value(mapping: Mapping[str, object], key: str) -> Mapping[str, object]:
    raw = mapping.get(key)
    return raw if isinstance(raw, Mapping) else {}


def _str_tuple(mapping: Mapping[str, object], key: str) -> tuple[str, ...]:
    raw = mapping.get(key)
    if not isinstance(raw, list | tuple):
        return ()
    return tuple(item for item in raw if isinstance(item, str) and item)


def _command_watches_bus(command_line: str) -> bool:
    """Allow persistent inbox watch, wake-on, and comms helper commands through a read deal."""
    try:
        tokens = shlex.split(command_line)
    except ValueError:
        return False
    if not tokens:
        return False
    # Strip a leading `: > log && exec` wrapper used to launch the persistent watch daemon.
    if "&&" in tokens:
        tail = tokens[tokens.index("&&") + 1 :]
        if tail and tail[0] == "exec":
            tail = tail[1:]
        tokens = tail
    if not tokens:
        return False
    head = Path(tokens[0]).name
    if head in _WATCH_PROGRAMS:
        return True
    for idx, token in enumerate(tokens):
        if Path(token).name == "comms_mcp.py":
            rest = [part for part in tokens[idx + 1 :] if not part.startswith("-")]
            return any(part in _COMMS_HELPER_VERBS for part in rest)
    return False


@dataclass(frozen=True)
class AntigravityCheckpointCursor:
    """Fast-path and compaction-boundary state stored beside one Antigravity transcript."""

    checkpoint_step: int = -1
    checkpoint_at: str = ""
    transcript_size: int = 0
    gate_open: bool = False
    deal_mtime_ns: int = 0
    bypass: bool = False
    workspace_key: tuple[str, ...] = ()
    recovery_step: int = -1
    watcher_sha256: str = ""
    owner_bus_sha256: str = ""

    @classmethod
    def read(cls, path: Path) -> AntigravityCheckpointCursor:
        if not path.is_file():
            return cls()
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (FileNotFoundError, PermissionError, json.JSONDecodeError):
            return cls()
        if not isinstance(raw, Mapping):
            return cls()
        raw_ws = raw.get("workspace_key")
        workspace_key = (
            tuple(item for item in raw_ws if isinstance(item, str))
            if isinstance(raw_ws, list | tuple)
            else ()
        )
        return cls(
            checkpoint_step=int(raw.get("checkpoint_step", -1)),
            checkpoint_at=str(raw.get("checkpoint_at", "")),
            transcript_size=int(raw.get("transcript_size", 0)),
            gate_open=bool(raw.get("gate_open", False)),
            deal_mtime_ns=int(raw.get("deal_mtime_ns", 0)),
            bypass=bool(raw.get("bypass", False)),
            workspace_key=workspace_key,
            recovery_step=int(raw.get("recovery_step", -1)),
            watcher_sha256=str(raw.get("watcher_sha256", "")),
            owner_bus_sha256=str(raw.get("owner_bus_sha256", "")),
        )

    def write(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        AtomicFile(path).write_bytes(
            json.dumps(
                {
                    "checkpoint_step": self.checkpoint_step,
                    "checkpoint_at": self.checkpoint_at,
                    "transcript_size": self.transcript_size,
                    "gate_open": self.gate_open,
                    "deal_mtime_ns": self.deal_mtime_ns,
                    "bypass": self.bypass,
                    "workspace_key": list(self.workspace_key),
                    "recovery_step": self.recovery_step,
                    "watcher_sha256": self.watcher_sha256,
                    "owner_bus_sha256": self.owner_bus_sha256,
                }
            ).encode("utf-8")
        )


class AntigravityToolMeaning(DeclaredFamily):
    """What one Antigravity tool means to the rule gate; each member names its tool."""

    @classmethod
    def of(cls, tool: str) -> AntigravityToolMeaning:
        return cls.member_or_default(tool, AntigravityOtherTool)()

    def judge(self, gate: AntigravityRuleGate, tool: str, args: Mapping[str, object]) -> None:
        del args
        gate.judge_tool(tool)

    def completed(self, gate: AntigravityRuleGate, args: Mapping[str, object]) -> None:
        del gate, args


class AntigravityOtherTool(AntigravityToolMeaning):
    """Every Antigravity tool not granted special handling during a rule deal."""


class AntigravityReadFileTool(AntigravityToolMeaning, declared_name="read_file"):
    """`read_file` returns at most 800 lines or 46,080 bytes per call."""

    max_lines: ClassVar[int] = _MAX_READ_LINES
    max_bytes: ClassVar[int] = _MAX_READ_BYTES

    @classmethod
    def default_span(cls) -> ReadSpan:
        return ReadSpan(1, cls.max_lines, cls.max_bytes)

    @classmethod
    def span(cls, args: Mapping[str, object]) -> ReadSpan:
        byte_offset = _nonnegative_int(args.get("ByteOffset"), 0)
        if byte_offset > 0:
            return ReadSpan(2, 0, 0)
        start = _positive_int(args.get("StartLine"), 1)
        raw_end = args.get("EndLine")
        if raw_end is None:
            limit = cls.max_lines
        else:
            end = _positive_int(raw_end, start - 1)
            limit = min(cls.max_lines, max(0, end - start + 1))
        return ReadSpan(start, limit, cls.max_bytes)

    def judge(self, gate: AntigravityRuleGate, tool: str, args: Mapping[str, object]) -> None:
        target = _str_value(args, "Path")
        if not target:
            gate.judge_tool(tool)
            return
        gate.judge_read(tool, gate.resolve_path(target))

    def completed(self, gate: AntigravityRuleGate, args: Mapping[str, object]) -> None:
        target = _str_value(args, "Path")
        if not target:
            return
        gate.record_read(gate.resolve_path(target), self.span(args))


class AntigravityWriteFileTool(AntigravityToolMeaning, declared_name="write_file"):
    """Writing the session audit itself is how a deal finishes."""

    def judge(self, gate: AntigravityRuleGate, tool: str, args: Mapping[str, object]) -> None:
        target = _str_value(args, "Path")
        if not target:
            gate.judge_tool(tool)
            return
        gate.judge_write(tool, gate.resolve_path(target))

    def completed(self, gate: AntigravityRuleGate, args: Mapping[str, object]) -> None:
        target = _str_value(args, "Path")
        if target and gate.resolve_path(target) == gate.audit.resolve():
            gate.audit_written()


class AntigravityEditFileTool(AntigravityWriteFileTool, declared_name="edit_file"):
    """Editing the audit in place is judged and completed like writing it."""


class AntigravityRunCommandTool(AntigravityToolMeaning, declared_name="run_command"):
    """Emergency hook stop and bus watch/wake commands stay open during a read deal."""

    def judge(self, gate: AntigravityRuleGate, tool: str, args: Mapping[str, object]) -> None:
        command = _str_value(args, "CommandLine")
        if is_whole_of(command) or _command_watches_bus(command):
            return
        gate.judge_tool(tool)


class AntigravityCallMcpTool(AntigravityToolMeaning, declared_name="call_mcp_tool"):
    """Ordinary comms MCP tools (including emergency release) stay open during a read deal."""

    def judge(self, gate: AntigravityRuleGate, tool: str, args: Mapping[str, object]) -> None:
        if _str_value(args, "ServerName") == "comms":
            return
        gate.judge_tool(tool)


@dataclass(frozen=True, slots=True)
class BoundThreadRecord:
    """Thread name recorded in an Antigravity artifact directory's `.agy-thread.json`."""

    thread: str


class GateBusRead[T](ABC):
    @abstractmethod
    def value_or(self, fallback: T) -> T: ...


@dataclass(frozen=True, slots=True)
class PresentGateBusRead[T](GateBusRead[T]):
    value: T

    def value_or(self, fallback: T) -> T:
        del fallback
        return self.value


@dataclass(frozen=True, slots=True)
class UnreadableGateBus[T](GateBusRead[T]):
    failure: Exception

    def value_or(self, fallback: T) -> T:
        del self
        return fallback


@dataclass
class AntigravityRuleGate(ScopedRuleDeal, DealtRuleGate, Redeals):
    """One Antigravity conversation's rule deal, stored beside its `transcript.jsonl`."""

    transcript_path: Path
    artifact_dir: Path
    cwd: Path
    workspace_paths: tuple[Path, ...]
    conversation_id: str = ""
    settings_root: Path | None = None
    settings_scope: AgentSettingsScope | None = None
    denied_reason: str = field(default="", init=False)
    active_delivery: DealDelivery = field(default_factory=EmptyDealDelivery, init=False)
    _emitted_messages: list[str] = field(default_factory=list, init=False)
    _active_repos: tuple[Repo, ...] = field(default=(), init=False)
    _active_guidance: tuple[str, ...] = field(default=(), init=False)
    _cached_thread_name: str | None = field(default=None, init=False)

    def delivery(self) -> DealDelivery:
        return self.active_delivery

    def rule_settings_root(self) -> Path | None:
        if self.settings_root is not None:
            return self.settings_root
        return default_settings_root_if_present()

    @staticmethod
    def _query_bus[T](read: Callable[[Comms], T]) -> GateBusRead[T]:
        try:
            with client_wire() as comms:
                return PresentGateBusRead(read(comms))
        except (OSError, ValueError, sqlite3.Error) as failure:
            return UnreadableGateBus(failure)

    @classmethod
    def _from_bus[T](cls, read: Callable[[Comms], T], fallback: T) -> T:
        return cls._query_bus(read).value_or(fallback)

    def rule_settings_scope(self) -> AgentSettingsScope:
        if self.settings_scope is not None:
            return self.settings_scope
        fallback: AgentSettingsScope = (
            ProjectSettingsScope(self.cwd.name) if self.cwd.name else GlobalSettingsScope()
        )
        thread_name = self.bound_thread_name()
        if not thread_name:
            return fallback
        return self._from_bus(
            lambda comms: (
                ThreadSettingsScope(
                    comms.registry.snapshot().threads[thread_name].project_path.name,
                    thread_name,
                )
                if thread_name in comms.registry.snapshot().threads
                else fallback
            ),
            fallback,
        )

    @property
    def stem(self) -> Path:
        if self.transcript_path != Path():
            return self.transcript_path.with_suffix("")
        return self.artifact_dir / "rule-deal"

    @property
    def checkpoint_cursor_path(self) -> Path:
        return self.stem.with_suffix(_CHECKPOINT_SUFFIX)

    def resolve_path(self, raw: str) -> Path:
        candidate = Path(raw).expanduser()
        if not candidate.is_absolute():
            candidate = self.cwd / candidate
        return candidate.resolve()

    def refuse(self, reason: str) -> None:
        self.denied_reason = f"{reason}\n\n{way_out}"

    def blocked(self, cause: Owed, tool: str) -> None:
        self._refuse_owed(cause, tool)

    def owner_words(self) -> tuple[str, ...]:
        if self.transcript_path == Path() or not self.transcript_path.is_file():
            return ()
        size = self.transcript_path.stat().st_size
        with self.transcript_path.open("rb") as stream:
            return AntigravityJsonLines().owner_words(stream, size, self.owner_prompts)

    def latest_checkpoint(self) -> tuple[int, str, int]:
        """Return ``(step_index, created_at, transcript_size)`` for the newest ``CHECKPOINT``."""
        step, created_at, size, _tokens = self.latest_transcript_state()
        return (step, created_at, size)

    def latest_transcript_state(self) -> tuple[int, str, int, int]:
        """Return ``(checkpoint_step, checkpoint_at, transcript_size, latest_tokens)``."""
        if self.transcript_path == Path() or not self.transcript_path.is_file():
            return (-1, "", 0, 0)
        size = self.transcript_path.stat().st_size
        reader = AntigravityJsonLines()
        with self.transcript_path.open("rb") as stream:
            found = reader.latest_checkpoint(stream, size)
            tokens = reader.latest_usage_tokens(stream, size)
        if found is None:
            return (-1, "", size, tokens)
        return (found[0], found[1], size, tokens)

    def team_repositories(self) -> tuple[Repo, ...]:
        return self._from_bus(
            lambda comms: comms.registry.snapshot().team_project.unique_repositories(),
            (),
        )

    def in_team_workspace(self, repos: tuple[Repo, ...]) -> bool:
        """Gate conversations belonging to team repositories, worktrees, or active deals."""
        if self.record.exists():
            return True
        roots = (self.cwd, *self.workspace_paths)
        repo_paths = tuple(repo.checkout.resolve() for repo in repos)
        worktree_root = (Path.home() / "wt").resolve()
        for raw_root in roots:
            resolved = raw_root.resolve()
            if (resolved / "src/agent_comms/team/rules").is_dir():
                return True
            if (resolved / ".agents/hooks.json").is_file():
                return True
            if (resolved / ".agents/skills/comms-cloud-connect").is_dir():
                return True
            if resolved == worktree_root or worktree_root in resolved.parents:
                return True
            if any(resolved == repo or repo in resolved.parents for repo in repo_paths):
                return True
        return False

    def _deal_mtime_ns(self) -> int:
        try:
            return self.record.stat().st_mtime_ns
        except FileNotFoundError:
            return 0

    def _workspace_key(self) -> tuple[str, ...]:
        return (str(self.cwd), *(str(path) for path in self.workspace_paths))

    def _save_bypass_cursor(self) -> None:
        AntigravityCheckpointCursor(
            bypass=True,
            workspace_key=self._workspace_key(),
        ).write(self.checkpoint_cursor_path)

    def _save_cursor(
        self,
        step: int,
        at: str,
        size: int,
        *,
        recovery_step: int | None = None,
        watcher_sha256: str | None = None,
        owner_bus_sha256: str | None = None,
        previous: AntigravityCheckpointCursor | None = None,
    ) -> None:
        base = previous if previous is not None else AntigravityCheckpointCursor()
        AntigravityCheckpointCursor(
            checkpoint_step=step,
            checkpoint_at=at,
            transcript_size=size,
            gate_open=self.state().is_open(),
            deal_mtime_ns=self._deal_mtime_ns(),
            recovery_step=base.recovery_step if recovery_step is None else recovery_step,
            watcher_sha256=base.watcher_sha256 if watcher_sha256 is None else watcher_sha256,
            owner_bus_sha256=base.owner_bus_sha256 if owner_bus_sha256 is None else owner_bus_sha256,
        ).write(self.checkpoint_cursor_path)

    def owner_bus_words(self) -> str:
        """Read Tristan's last verbatim bus messages for the bound thread, if any."""
        thread_name = self.bound_thread_name()
        if not thread_name:
            return ""
        def _read_words(comms: Comms) -> str:
            snapshot = comms.registry.snapshot()
            if thread_name not in snapshot.threads:
                return ""
            return comms.bus.owner_bus_words(snapshot.threads[thread_name], snapshot)

        return self._from_bus(_read_words, "")

    def owner_display_name(self) -> str:
        root = self.rule_settings_root()
        if root is None:
            return "owner"
        return AgentSettings.at(root).workspace_for(self.rule_settings_scope()).resolved_owner_name()

    def _owner_prompt_sections(self, prompts: tuple[str, ...]) -> tuple[str, ...]:
        sections: list[str] = []
        if prompts:
            owner_heading = self.owner_display_name().upper()
            sections.append(
                "\n\n".join(
                    (
                        f"WHAT {owner_heading} ACTUALLY SAID LAST, verbatim, oldest first. Not your summary"
                        " of it. Your audit answers each one, and your next action serves them,"
                        " not the summary's next step:",
                        *(f"> {words}" for words in prompts),
                    )
                )
            )
        if bus_words := self.owner_bus_words():
            sections.append(bus_words)
        return tuple(sections)

    def _order_text(self, trigger: DealTrigger, prompts: tuple[str, ...]) -> str:
        parts = [
            f"{trigger.reason()} {self.delivery().told(self.current(), self.audit)}",
            self.template_once(self.current().due),
            *self._owner_prompt_sections(prompts),
        ]
        return "\n\n".join(part for part in parts if part)

    def deal_fresh(self, trigger: DealTrigger, repos: tuple[Repo, ...]) -> str:
        self.active_delivery = EmptyDealDelivery()
        prompts = self.owner_words()
        guidance, _text, _sha = self._watcher_state()
        self.deal(DeckReader, AuditDue(prompts, repos, guidance), trigger)
        return self._order_text(trigger, prompts)

    def _deliver_injected(
        self,
        reader: type[DeckReader],
        trigger: DealTrigger,
        repos: tuple[Repo, ...],
        guidance: tuple[str, ...] = (),
    ) -> tuple[str, ...]:
        settings = RuleGateSettings.capture(self.current())
        chunks, delivery = InjectedDelivery.render(
            reader.sources_for(settings), max_bytes=_MAX_INJECT_BYTES
        )
        self.active_delivery = delivery
        prompts = self.owner_words()
        self.deal(reader, AuditDue(prompts, repos, guidance), trigger)
        return (*chunks, self._order_text(trigger, prompts))

    def _deal_injected(
        self,
        reader: type[DeckReader],
        trigger: DealTrigger,
        repos: tuple[Repo, ...],
        guidance: tuple[str, ...] = (),
    ) -> tuple[str, ...]:
        return trigger.deliver(
            self.current().mode, _InjectedDealAction(self, reader, trigger, repos, guidance)
        )

    def renew(self, trigger: DealTrigger) -> None:
        """Start or compaction: inject papers + rules through the shared `Redeals` owner."""
        self._emitted_messages.extend(
            self._deal_injected(DeckReader, trigger, self._active_repos, self._active_guidance)
        )

    def reread(self, trigger: DealTrigger) -> None:
        """Mid-turn context-threshold refresh: inject rules + watcher guidance without re-dealing papers."""
        self._emitted_messages.extend(
            self._deal_injected(RulesOnly, trigger, self._active_repos, self._active_guidance)
        )

    def _inject_pending_unread(self) -> tuple[str, ...]:
        pending = self.state().unread_paths()
        if not pending:
            return ()
        chunks, delivery = InjectedDelivery.render(pending, max_bytes=_MAX_INJECT_BYTES)
        self.record_reads(delivery.reads())
        prompts = self.owner_words()
        record = self.current()
        parts = [
            (
                f"{record.trigger.reason()} Injected all {len(pending)} remaining dealt files"
                " directly into your system messages above and recorded them as read. Do not"
                " re-read them with a tool; the read gate is now open for those files."
            ),
            self.template_once(record.due),
            *self._owner_prompt_sections(prompts),
        ]
        return (*chunks, "\n\n".join(part for part in parts if part))

    @property
    def goal_cursor_path(self) -> Path:
        return self.artifact_dir / _GOAL_CURSOR_NAME

    @property
    def bound_thread_path(self) -> Path:
        return self.artifact_dir / _BOUND_THREAD_NAME

    def _resolved_conversation_id(self) -> str:
        if self.conversation_id.strip():
            return self.conversation_id.strip()
        if self.transcript_path != Path():
            return AntigravityTranscript.conversation_id_of(self.transcript_path)
        return ""

    def bound_thread_name(self) -> str:
        """Resolve the bus thread bound to this Antigravity conversation, if any."""
        if self._cached_thread_name is not None:
            return self._cached_thread_name
        resolved = self._lookup_bound_thread_name()
        self._cached_thread_name = resolved
        return resolved

    def _lookup_bound_thread_name(self) -> str:
        try:
            binding = FieldCodec.decode(
                BoundThreadRecord,
                FieldCodec.parse(self.bound_thread_path.read_text(encoding="utf-8")),
            )
            if binding.thread.strip():
                return binding.thread.strip()
        except (FileNotFoundError, PermissionError, json.JSONDecodeError, MalformedRecord):
            pass
        conversation_id = self._resolved_conversation_id()
        if not conversation_id:
            return ""
        return self._from_bus(
            lambda comms: next(
                (
                    thread.name
                    for thread in comms.registry.snapshot().threads.values()
                    if thread.session_file.matches_conversation(conversation_id)
                ),
                "",
            ),
            "",
        )

    def _watcher_state(self) -> tuple[tuple[str, ...], str, str]:
        """Resolve active watcher guidance and segment text through Core's shared `WatcherRole`."""
        thread_name = self.bound_thread_name()
        if not thread_name:
            return ((), "", "")
        empty_watcher: tuple[tuple[str, ...], str, str] = ((), "", "")

        def _read_watcher(comms: Comms) -> tuple[tuple[str, ...], str, str]:
            threads = comms.registry.snapshot().threads
            if thread_name not in threads:
                return empty_watcher
            thread = threads[thread_name]
            role = WatcherRole.for_owner(
                thread, comms.relationships.shadows(watcher=thread.name)
            )
            segments = role.segments()
            if not segments:
                return empty_watcher
            text = "".join(segment.text() for segment in segments).strip()
            return (role.guidance(), text, TextDigest.hex_of(text))

        return self._from_bus(_read_watcher, empty_watcher)

    def _compaction_recovery_text(self) -> str:
        """Collect private worktree recovery, next-step cue, goal state, and voice via
        Core's shared `ThreadCompactionRecovery` owner."""
        thread_name = self.bound_thread_name()
        if not thread_name:
            return ""
        return self._from_bus(
            lambda comms: (
                _AntigravityCompactionRecovery(
                    comms=comms, thread=comms.registry.snapshot().threads[thread_name]
                ).recovery_text()
                if thread_name in comms.registry.snapshot().threads
                else ""
            ),
            "",
        )

    def _observe_live_context(self, transcript_tokens: int) -> None:
        """Feed live context usage into shared `Redeals.observe_context` for mid-turn refreshes."""
        thread_name = self.bound_thread_name()
        if not thread_name:
            return
        def _read_usage(comms: Comms) -> tuple[int, int]:
            observations = comms.agents.runtime_info.read().observations
            if thread_name not in observations:
                return (0, 0)
            info = observations[thread_name]
            size_val = next((item.count for item in info.context_size.present()), 0)
            if size_val <= 0:
                return (0, 0)
            used_val = transcript_tokens if transcript_tokens > 0 else next(
                (item.count for item in info.context_used.present()), 0
            )
            return (used_val, size_val)

        used, size = self._from_bus(_read_usage, (0, 0))
        if used > 0:
            self.observe_context(ContextUsage(used=used, size=size))

    @staticmethod
    def _changed_text(text: str, sha: str, previous_sha: str) -> str:
        if not text or sha == previous_sha:
            return ""
        return text

    @staticmethod
    def _compose_deal_messages(
        deal_messages: list[str], extras: tuple[str, ...],
    ) -> tuple[str, ...]:
        filtered = tuple(item for item in extras if item)
        if not deal_messages:
            return filtered
        return (*deal_messages[:-1], *filtered, deal_messages[-1])

    def inject_goal_context(self, *, force: bool = False) -> tuple[str, ...]:
        """Inject the bound thread's live bus goal on startup, compaction, or goal change."""
        thread_name = self.bound_thread_name()
        if not thread_name:
            return ()
        def _read_goal_message(comms: Comms) -> str:
            threads = comms.registry.snapshot().threads
            if thread_name not in threads:
                return ""
            cursor, rendered = AntigravityGoalHarness.render_goal_context(
                comms, threads[thread_name]
            )
            previous = GoalCursorState.read(self.goal_cursor_path)
            if not force and cursor == previous:
                return ""
            cursor.write(self.goal_cursor_path)
            return rendered

        message = self._from_bus(_read_goal_message, "")
        return (message,) if message else ()

    def _session_owner(self) -> ProcessIdentity:
        """Resolve the living Antigravity host process owning this hook invocation."""
        conversation_id = AntigravityTranscript.conversation_id_of(self.transcript_path)
        env_conv = os.environ.get("ANTIGRAVITY_CONVERSATION_ID", "").strip()
        if env_conv and env_conv != conversation_id:
            raise ValueError(
                "Antigravity hook conversation and ANTIGRAVITY_CONVERSATION_ID disagree"
            )
        exe_hint = os.environ.get("ANTIGRAVITY_AGENTAPI_EXE", "").strip()
        exe_name = Path(exe_hint).name if exe_hint else "agy"
        for ancestor in ProcessIdentity.current().lineage():
            if ancestor.runs_here():
                continue
            try:
                argv = ancestor.arguments()
            except (FileNotFoundError, PermissionError, ProcessLookupError):
                continue
            if argv and Path(argv[0]).name == exe_name:
                return ancestor
        return ProcessIdentity.capture(os.getppid())

    def connect_session_bridge(self) -> tuple[str, ...]:
        """Connect or verify an explicitly enrolled session bridge on `SessionStart`.

        Unclaimed sessions remain a no-op (never inferring identity from inherited Pi env).
        Occupied endpoints are preserved and reported without stealing ownership.
        """
        if self.transcript_path == Path():
            return ()
        conversation_id = AntigravityTranscript.conversation_id_of(self.transcript_path)
        if not conversation_id:
            return ()
        try:
            Serve.launch(WatchClaim(conversation_id), self._session_owner, self.transcript_path)
        except SessionCommandError as conflict:
            return (f"Session bridge conflict preserved (existing owner untouched): {conflict}",)
        return ()

    def stop_context(self) -> str:
        """Continue only the bound goal's current, permitted execution."""
        thread_name = self.bound_thread_name()
        if not thread_name:
            return ""
        with client_wire() as comms:
            snapshot = comms.goals.goal_snapshot(thread_name)
            if not snapshot.execution.continues_on_stop():
                return ""
            for goal in snapshot.goal:
                return "\n".join(goal.held_stop())
        return ""

    def inject_deal(self, *, startup: bool = False) -> tuple[str, ...]:
        """Inject dealt sources, compaction recovery, watcher assignments, mid-turn refreshes,
        and owner bus steering directly on `SessionStart` / `PreInvocation`."""
        repos = self.team_repositories()
        if not self.in_team_workspace(repos):
            self._save_bypass_cursor()
            return ()
        cursor = AntigravityCheckpointCursor.read(self.checkpoint_cursor_path)
        step, created_at, size, latest_tokens = self.latest_transcript_state()
        watcher_guidance, watcher_text, watcher_sha = self._watcher_state()
        bus_words = self.owner_bus_words()
        bus_sha = TextDigest.hex_of(bus_words) if bus_words else ""
        self._active_repos = repos
        self._active_guidance = watcher_guidance
        self._emitted_messages = []

        if not self.record.exists():
            self.redeal(StartedDeal(), UnreportedCount())
            extras = (
                self._changed_text(watcher_text, watcher_sha, ""),
                *self.inject_goal_context(force=True),
            )
            self._save_cursor(
                step,
                created_at,
                size,
                recovery_step=step,
                watcher_sha256=watcher_sha,
                owner_bus_sha256=bus_sha,
            )
            return self._compose_deal_messages(self._emitted_messages, extras)

        if step > cursor.checkpoint_step:
            trigger: CompactionDeal = (
                CompactedDeal(created_at) if created_at else UnstampedCompactionDeal()
            )
            retained: PiCount = (
                ReportedCount(latest_tokens) if latest_tokens > 0 else UnreportedCount()
            )
            self.redeal(trigger, retained)
            extras = (
                self._compaction_recovery_text(),
                self._changed_text(watcher_text, watcher_sha, ""),
                *self.inject_goal_context(force=True),
            )
            self._save_cursor(
                step,
                created_at,
                size,
                recovery_step=step,
                watcher_sha256=watcher_sha,
                owner_bus_sha256=bus_sha,
            )
            return self._compose_deal_messages(self._emitted_messages, extras)

        pending_messages = list(self._inject_pending_unread())
        needs_recovery = step >= 0 and step > cursor.recovery_step
        recovery = self._compaction_recovery_text() if needs_recovery else ""
        if not pending_messages:
            self._observe_live_context(latest_tokens)
            pending_messages.extend(self._emitted_messages)
        prev_watcher_sha = "" if (startup or needs_recovery) else cursor.watcher_sha256
        watcher_msg = self._changed_text(watcher_text, watcher_sha, prev_watcher_sha)
        steering_msg = (
            "" if pending_messages else self._changed_text(bus_words, bus_sha, cursor.owner_bus_sha256)
        )
        goal_msgs = self.inject_goal_context(force=startup or needs_recovery)
        next_step = step if startup else cursor.checkpoint_step
        next_at = created_at if startup else cursor.checkpoint_at
        next_recovery = step if (startup or needs_recovery) else cursor.recovery_step
        self._save_cursor(
            next_step,
            next_at,
            size,
            recovery_step=next_recovery,
            watcher_sha256=watcher_sha,
            owner_bus_sha256=bus_sha,
        )
        extras = (recovery, watcher_msg, steering_msg, *goal_msgs)
        return self._compose_deal_messages(pending_messages, extras)

    def check_deal(self, *, startup: bool = False) -> str:
        """Deal without injection (used by `PreToolUse`, which cannot return `injectSteps`)."""
        repos = self.team_repositories()
        if not self.in_team_workspace(repos):
            self._save_bypass_cursor()
            return ""
        cursor = AntigravityCheckpointCursor.read(self.checkpoint_cursor_path)
        step, created_at, size, _tokens = self.latest_transcript_state()
        if not self.record.exists():
            text = self.deal_fresh(StartedDeal(), repos)
            self._save_cursor(step, created_at, size, previous=cursor)
            return text
        if step > cursor.checkpoint_step:
            trigger: CompactionDeal = (
                CompactedDeal(created_at) if created_at else UnstampedCompactionDeal()
            )
            text = self.deal_fresh(trigger, repos)
            self._save_cursor(step, created_at, size, previous=cursor)
            return text
        if startup:
            self._save_cursor(step, created_at, size, previous=cursor)
            return ""
        self._save_cursor(cursor.checkpoint_step, cursor.checkpoint_at, size, previous=cursor)
        return ""

    def refresh_cursor(self) -> None:
        """Refresh gate status after a tool completes without advancing `transcript_size` past
        any `CHECKPOINT` record that may have been appended concurrently."""
        if not self.record.exists():
            return
        cursor = AntigravityCheckpointCursor.read(self.checkpoint_cursor_path)
        self._save_cursor(
            cursor.checkpoint_step,
            cursor.checkpoint_at,
            cursor.transcript_size,
            previous=cursor,
        )


@contextmanager
def _in_agent_cwd(cwd: Path) -> Iterator[None]:
    """Run probe checks in the agent's workspace directory, never the hooks.json folder."""
    previous = Path.cwd()
    changed = cwd.is_dir() and cwd.resolve() != previous.resolve()
    if changed:
        os.chdir(cwd)
    try:
        yield
    finally:
        if changed:
            os.chdir(previous)


def _inject_system_messages(messages: tuple[str, ...]) -> dict[str, object]:
    steps = [{"systemMessage": {"systemMessage": text}} for text in messages if text]
    return {"injectSteps": steps} if steps else {}


class AntigravityHookEvent(DeclaredFamily):
    """Lifecycle events Antigravity dispatches through `hooks.json`."""

    @classmethod
    def of(cls, name: str) -> AntigravityHookEvent:
        return cls.member_or_default(name, AntigravityOtherEvent)()

    def run(self, gate: AntigravityRuleGate, payload: Mapping[str, object]) -> dict[str, object]:
        del gate, payload
        return {}


class AntigravityOtherEvent(AntigravityHookEvent):
    """Events this gate does not intercept."""


class AntigravitySessionStartEvent(AntigravityHookEvent, declared_name="SessionStart"):
    def run(self, gate: AntigravityRuleGate, payload: Mapping[str, object]) -> dict[str, object]:
        del payload
        bridge_notes = gate.connect_session_bridge()
        return _inject_system_messages((*bridge_notes, *gate.inject_deal(startup=True)))


class AntigravityPreInvocationEvent(AntigravityHookEvent, declared_name="PreInvocation"):
    def run(self, gate: AntigravityRuleGate, payload: Mapping[str, object]) -> dict[str, object]:
        del payload
        return _inject_system_messages(gate.inject_deal())


class AntigravityPreToolUseEvent(AntigravityHookEvent, declared_name="PreToolUse"):
    def run(self, gate: AntigravityRuleGate, payload: Mapping[str, object]) -> dict[str, object]:
        gate.check_deal()
        if not gate.record.exists():
            return {"decision": "allow"}
        call = _mapping_value(payload, "toolCall")
        tool_name = _str_value(call, "name")
        args = _mapping_value(call, "args")
        AntigravityToolMeaning.of(tool_name).judge(gate, tool_name, args)
        if gate.denied_reason:
            return {"decision": "deny", "reason": gate.denied_reason}
        return {"decision": "allow"}


class AntigravityPostToolUseEvent(AntigravityHookEvent, declared_name="PostToolUse"):
    def run(self, gate: AntigravityRuleGate, payload: Mapping[str, object]) -> dict[str, object]:
        if _str_value(payload, "error") or not gate.record.exists():
            return {}
        call = _mapping_value(payload, "toolCall")
        tool_name = _str_value(call, "name")
        args = _mapping_value(call, "args")
        AntigravityToolMeaning.of(tool_name).completed(gate, args)
        gate.refresh_cursor()
        return {}


class AntigravityStopEvent(AntigravityHookEvent, declared_name="Stop"):
    def run(self, gate: AntigravityRuleGate, payload: Mapping[str, object]) -> dict[str, object]:
        # These are the upstream StopHookArgs fields, not bus execution states.
        if _str_value(payload, "terminationReason") != "NO_TOOL_CALL":
            return {}
        if _str_value(payload, "error"):
            return {}
        if payload.get("continuationActive", False) is not False:
            return {}
        if context := gate.stop_context():
            return {"decision": "continue", "reason": context}
        return {}


def handle_hook(payload: Mapping[str, object]) -> dict[str, object]:
    """Handle one decoded Antigravity hook stdin JSON payload and return its stdout JSON."""
    raw_transcript = _str_value(payload, "transcriptPath")
    raw_artifact = _str_value(payload, "artifactDirectoryPath")
    raw_cwd = _str_value(payload, "cwd")
    conversation_id = _str_value(payload, "conversationId")
    transcript = Path(raw_transcript).expanduser() if raw_transcript else Path()
    artifact = Path(raw_artifact).expanduser() if raw_artifact else Path.cwd()
    cwd = Path(raw_cwd).expanduser() if raw_cwd else Path.cwd()
    workspaces = tuple(Path(item).expanduser() for item in _str_tuple(payload, "workspacePaths"))
    gate = AntigravityRuleGate(
        transcript_path=transcript,
        artifact_dir=artifact,
        cwd=cwd,
        workspace_paths=workspaces,
        conversation_id=conversation_id,
    )
    event = AntigravityHookEvent.of(_str_value(payload, "hookEventName"))
    with _in_agent_cwd(cwd):
        return event.run(gate, payload)
