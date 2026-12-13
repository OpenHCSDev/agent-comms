"""The Pi leaf of the rule gate (rule_deal): Core deals a Pi thread its rules at its first start
and whenever Pi reports a finished compaction, and every Pi tool transport judges every call
against that deal. The deck readers are the one source list, shared with the Claude hooks.

The deal lives in the thread's scratch directory, the one place its storage rule lets it write
outside its checkouts, so the audit it owes is a file its Write tool may create. A refusal is a
tool denial: Pi shows its text to the model as the tool's error.

Tristan asks a Pi thread "did you mean it?" the way he asks a Claude session: a line in his own
voice, which the thread reads as a user follow-up. Its own audit carries the explanatory
answer to that exact question, through the same owner and policy as every other backend.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass, field
from functools import partial
from pathlib import Path
from typing import Self

from agent_comms.comms import Comms
from agent_comms.context_segments.watcher import WatcherSegment
from agent_comms.coordination.work import CoordinationWork
from agent_comms.execution.transcript_sources import TranscriptSource
from agent_comms.installer.native_package import SYSTEM_PROMPT
from agent_comms.messaging.bus_publication import Delivered
from agent_comms.nominal.field_codec import ThreadLookup
from agent_comms.registry.agent_settings_wire import AgentSettingsScope, ThreadSettingsScope
from agent_comms.registry.registry_document import RegistrySnapshot
from agent_comms.registry.scoped_rule_deal import CommsScopedRuleDeal
from agent_comms.registry.threads import Thread
from agent_comms.team.meant_voice import BusVoice
from agent_comms.execution.native_arguments import ModelProvider, NativeArguments
from agent_comms.team.compaction_recovery import ThreadCompactionRecovery
from agent_comms.team.deal_delivery import DealDelivery
from agent_comms.team.rule_deal import (
    DealRecord,
    DealTrigger,
    DealtRuleGate,
    Redeals,
    Voice,
)
from agent_comms.team.rule_deal_audit import AuditDue
from agent_comms.transport.native_tool_call import NativeToolCall
from agent_comms.transport.tool_denial import SelectedToolDenied
from agent_comms_hooks.skill import DeckReader, RulesOnly

class RulesUnread(SelectedToolDenied):
    """A Pi tool call refused until the thread has read its dealt rules and written its audit."""


@dataclass(frozen=True)
class PiRuleGate(DealtRuleGate):
    """One thread's deal, judged where its tools run: paths resolve against its worktree. With
    no bus seat it never asks."""

    scratch: Path
    worktree: Path

    @classmethod
    def of(cls, comms: Comms, thread: Thread) -> PiThreadGate:
        """The gate a running thread's tools are judged by: seated on its bus, so it asks."""
        return PiThreadGate.seated(comms, thread)

    @property
    def stem(self) -> Path:
        return self.scratch / "compaction-deal"

    def refuse(self, reason: str) -> None:
        raise RulesUnread(reason)

    async def private_recovery(self) -> str:
        raise SelectedToolDenied("Private recovery needs a bound Core thread")

    async def judge_call[Call: NativeToolCall](self, call: Call) -> None:
        """Blocking gate/store work stays with the existing coordination worker."""
        await CoordinationWork.run_worker(partial(call.judge_under, self))


@dataclass(frozen=True)
class PiThreadGate(ThreadCompactionRecovery, CommsScopedRuleDeal, PiRuleGate, BusVoice):
    """A thread's deal seated on its bus: publish the owner's question and format receipts.

    Successful audit edits settle answers through the shared RuleDeal owner.
    """

    comms: Comms = field(compare=False, repr=False)
    thread: Thread = field(compare=False, repr=False)

    @classmethod
    def seated(cls, comms: Comms, thread: Thread) -> Self:
        return cls(comms.registry.storage_rule.roots_of(thread).scratch, thread.worktree.path,
                   comms, thread)

    def session(self) -> TranscriptSource:
        """The thread's own record of what it said and did."""
        return self.thread.runtime.history_source(self.comms.root, self.thread.incarnation)

    def voice(self) -> Voice:
        return self.session().voice(self)

    def speaker(self) -> str:
        return self.thread.name

    def delivery(self) -> DealDelivery:
        """The gate mode owns the same launch member the native child holds."""
        return self.current().mode.delivery(SYSTEM_PROMPT)

    def rule_settings_scope(self) -> AgentSettingsScope:
        return ThreadSettingsScope(self.thread.project_path.name, self.thread.name)

    def rule_settings_provider(self) -> type[ModelProvider] | None:
        return self.thread.model.native(NativeArguments(())).provider_type


@dataclass(frozen=True)
class PiRedeal(PiThreadGate, Redeals):
    """The shared sources and owner's latest words for this independent session."""

    @classmethod
    def of(cls, comms: Comms, thread: Thread) -> PiRedeal:
        return cls.seated(comms, thread)

    def renew(self, trigger: DealTrigger) -> None:
        """A start or compaction deals the papers, then the rules."""
        self.deal_from(DeckReader, trigger)

    def reread(self, trigger: DealTrigger) -> None:
        watcher = WatcherSegment.capture(
            self.thread, self.comms.relationships.shadows(watcher=self.thread.name))
        guidance = (watcher.cue(),) if watcher is not None else ()
        self.deal_from(RulesOnly, trigger, guidance)

    def deal_from(
        self, reader: type[DeckReader], trigger: DealTrigger, guidance: tuple[str, ...] = (),
    ) -> None:
        """Material selection is explicit; the captured incarnation still binds the deal."""
        snapshot = self.comms.registry.snapshot()
        snapshot.born(self.thread.incarnation.require_recorded().lookup)
        self.deal(reader, AuditDue(self.owner_words(snapshot),
                                   snapshot.team_project.unique_repositories(), guidance), trigger)

    def owner_words(self, snapshot: RegistrySnapshot) -> tuple[str, ...]:
        """What the registry's human last typed to this thread, oldest first: the same person
        whose prompts the Claude deal reads from its transcript. Core's notices (the heartbeat,
        escalations, restart reminders) publish under his thread too; his thread's role asks
        each message's task whether it carries his words, so a notice is never dealt as them."""
        lookup = self.thread.incarnation.require_recorded().lookup
        return tuple(reversed(tuple(
            delivery.message.body
            for user in snapshot.user_thread().existing()
            for delivery in self.typed_by(user, lookup)
        )[:self.owner_prompts]))

    def typed_by(self, user: Thread, lookup: ThreadLookup) -> Iterator[Delivered]:
        """The human's own messages to this thread, newest first, read a page at a time
        until the deal has its prompts or his history ends."""
        sender = (user.incarnation.require_recorded().lookup,)
        before: int | None = None
        found = 0
        while found < self.owner_prompts and (page := self.comms.bus.bus.received(
            lookup, sender_lookups=sender, before=before, limit=self.owner_prompts * 8,
        )):
            for delivery in page:
                if user.role.user_task_facts(delivery.message):
                    found += 1
                    yield delivery
            before = page[-1].seq
