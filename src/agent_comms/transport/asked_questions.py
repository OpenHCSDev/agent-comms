"""Questions a harness put to the person, kept on the bus while the person decides.

A harness without a controller socket (Claude Code's permission hook) asks here: the question
is a record in its own file, its thread's branch shows it while it is open, and the person
answers it from their own UI. Only a human caller answers (`CommsAnswerQuestionTool`), the
first answer wins, and a question never outlives what asked it: the waiter withdraws it when
its time runs out, the harness withdraws it when its call or turn ends, and a question whose
waiter process is gone is withdrawn by the next read.
"""

from __future__ import annotations

import time
from abc import abstractmethod
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path
from typing import ClassVar

from pydantic import JsonValue

from agent_comms.execution.child_process import Platform
from agent_comms.execution.process_identity import ProcessIdentity
from agent_comms.execution.questions import Answer, CancelledAnswer, Question
from agent_comms.nominal.declared_family import DeclaredFamily
from agent_comms.nominal.field_codec import NullMember, PresentMember, QuestionId
from agent_comms.nominal.lifecycle import LifecycleState
from agent_comms.nominal.lifecycle_capability import Terminal
from agent_comms.registry.activity import WakesThreadActivity
from agent_comms.registry.thread_identity import ThreadIncarnation
from agent_comms.storage.locked_store import (
    DocumentChange,
    DocumentRetirement,
    LockedStore,
)
from agent_comms.storage.native_changes import ChangedSources, FileSource
from agent_comms.storage.store_files import DependentStateTier, SingleFileStore
from agent_comms.transport.branch_files import AskedQuestionFile
from agent_comms.transport.bus_context import BusContext
from agent_comms_hooks import ClaudeToolHook, ToolRefusedError


class QuestionSettledError(ToolRefusedError):
    """The question was already answered or withdrawn; the first answer won."""


@dataclass(frozen=True)
class QuestionState(DeclaredFamily, LifecycleState, affix="State"):
    """Where one asked question stands."""

    def waiting_entries(self, asked: AskedQuestion) -> tuple[AskedQuestion, ...]:
        return ()

    def answered(self, answer: Answer, at: float) -> QuestionState:
        raise QuestionSettledError("This question was already answered or withdrawn.")

    def withdrawn(self, at: float) -> QuestionState:
        return self

    def final(self) -> Answer:
        """The answer the asker gets; nothing answered is a cancellation."""
        return CancelledAnswer()


@dataclass(frozen=True)
class OpenState(QuestionState):
    def waiting_entries(self, asked: AskedQuestion) -> tuple[AskedQuestion, ...]:
        return (asked,)

    @classmethod
    def successors(cls) -> tuple[type[LifecycleState], ...]:
        return (AnsweredState, WithdrawnState)

    def answered(self, answer: Answer, at: float) -> QuestionState:
        return AnsweredState(answer=answer, at=at)

    def withdrawn(self, at: float) -> QuestionState:
        return WithdrawnState(at=at)


@dataclass(frozen=True)
class AnsweredState(Terminal, QuestionState):
    answer: Answer
    at: float

    def final(self) -> Answer:
        return self.answer


@dataclass(frozen=True)
class WithdrawnState(Terminal, QuestionState):
    """What asked it ended first: its time ran out, its call or turn ended, its waiter died."""

    at: float


@dataclass(frozen=True)
class AskingCall:
    """The harness call a question belongs to, matched exactly when that call ends: the tool
    and the whole input the person is shown."""

    tool: str
    tool_input: dict[str, JsonValue]

    @classmethod
    def for_hook(cls, event: ClaudeToolHook) -> AskingCall:
        return cls(tool=event.tool_name, tool_input=event.tool_input)


class StoredQuestion(DeclaredFamily, affix="Question"):
    """What one question record file holds."""

    @abstractmethod
    def present(self) -> tuple[AskedQuestion, ...]: ...

    def settled(self, state: QuestionState) -> StoredQuestion:
        return self


@dataclass(frozen=True)
class AbsentQuestion(NullMember, StoredQuestion):
    """No question is stored for this lookup."""


@dataclass(frozen=True, kw_only=True)
class AskedQuestion(PresentMember, StoredQuestion):
    question_id: QuestionId
    thread: ThreadIncarnation
    call: AskingCall
    waiter: ProcessIdentity
    asked_at: float
    question: Question
    state: QuestionState = OpenState()

    def settled(self, state: QuestionState) -> StoredQuestion:
        return replace(self, state=state)

    def waiter_alive(self) -> bool:
        """Someone is still waiting for the answer. Whether the person still owes one is
        the state's: only an open question has `waiting_entries`."""
        return Platform.current().matches(self.waiter)


@dataclass(frozen=True, slots=True)
class AskedQuestionRecord(
    WakesThreadActivity, AskedQuestionFile, SingleFileStore,
    LockedStore[StoredQuestion], DependentStateTier,
):
    """One question's record: its own file and lock, so no two questions contend."""

    record_type = StoredQuestion

    @classmethod
    def for_question(cls, root: Path | str, question_id: QuestionId) -> AskedQuestionRecord:
        path = cls.path_in(root, question_id=question_id)
        if path.parent != cls.watch_directory(root) or path.stem != question_id:
            raise ToolRefusedError(f"No such question: {question_id!r}")
        return cls(path)

    @classmethod
    def all_in(cls, root: Path | str) -> tuple[AskedQuestionRecord, ...]:
        return tuple(cls(path) for path in sorted(cls.matching_in(cls.directory_in(root))))

    def empty(self) -> StoredQuestion:
        return AbsentQuestion()

    def retire(self) -> Answer:
        """The final answer, and the record gone with it."""
        return self.update(lambda stored: DocumentRetirement(AbsentQuestion(), next(
            (asked.state.final() for asked in stored.present()), CancelledAnswer())))


@dataclass(frozen=True, slots=True)
class AskedQuestions:
    """The questions on one bus, each in its own record."""

    comms: BusContext

    @property
    def root(self) -> Path:
        return Path(self.comms.root)

    def record(self, question_id: QuestionId) -> AskedQuestionRecord:
        return AskedQuestionRecord.for_question(self.root, question_id)

    def asked(self) -> tuple[AskedQuestion, ...]:
        found = [asked for record in AskedQuestionRecord.all_in(self.root)
                 for asked in record.read_shared().present()]
        found.sort(key=lambda asked: (asked.asked_at, asked.question_id))
        return tuple(found)

    def open_for(self, thread: ThreadIncarnation) -> tuple[AskedQuestion, ...]:
        """The thread's open questions. One whose waiter died is withdrawn now, so a bridge
        restart never leaves a question nobody waits for."""
        shown = []
        for asked in self.asked():
            for pending in asked.state.waiting_entries(asked):
                if pending.thread != thread:
                    continue
                if pending.waiter_alive():
                    shown.append(pending)
                else:
                    self.withdraw(pending)
        return tuple(shown)

    def ask(
        self, thread: ThreadIncarnation, call: AskingCall, question: Question,
        waiter: ProcessIdentity,
    ) -> AskedQuestion:
        """Ask the person; `waiter` is the process the answer goes to, and its death
        withdraws the question."""
        asked = AskedQuestion(
            question_id=QuestionId.mint(), thread=thread, call=call,
            waiter=waiter, asked_at=time.time(), question=question,
        )
        self.record(asked.question_id).replace(asked)
        return asked

    def answer(self, question_id: QuestionId, answer: Answer) -> None:
        """The person's answer. The first one wins; any later one is refused."""
        record = self.record(question_id)
        if not record.read_shared().present():
            raise QuestionSettledError("This question was already answered or withdrawn.")
        record.update(lambda stored: DocumentChange.to(stored.settled(
            next(asked.state for asked in stored.present()).answered(answer, time.time()))))

    def withdraw(self, asked: AskedQuestion) -> None:
        self.record(asked.question_id).update(lambda stored: DocumentChange.to(stored.settled(
            next((current.state for current in stored.present()), OpenState())
            .withdrawn(time.time()))))

    def withdraw_call(self, thread: Callable[[], ThreadIncarnation], call: AskingCall) -> None:
        """The call ended without the hook's answer: withdraw the oldest open question it
        matches, and only one, so two identical pending calls withdraw one each. Every
        tool call ends here, so the thread is resolved only once a question exists."""
        for asked in self.asked():
            for pending in asked.state.waiting_entries(asked):
                if pending.call == call and pending.thread == thread():
                    self.withdraw(pending)
                    return

    def withdraw_thread(self, thread: Callable[[], ThreadIncarnation]) -> None:
        """The thread's turn or session ended: nothing it asked is still asked."""
        for asked in self.asked():
            for pending in asked.state.waiting_entries(asked):
                if pending.thread == thread():
                    self.withdraw(pending)

    def await_answer(self, asked: AskedQuestion) -> Answer:
        """Block until the person answers or the question is withdrawn. Its kind's time
        running out, or its waiter dying, withdraws it. The record goes with the answer."""
        record = self.record(asked.question_id)
        deadline = asked.asked_at + asked.question.answer_within
        with ChangedSources(FileSource(record.path)) as changes:
            changes.wake_on_exit(asked.waiter.pid)
            while True:
                changes.changes()
                current = tuple(
                    pending
                    for item in record.read().present()
                    for pending in item.state.waiting_entries(item)
                )
                if not current:
                    break
                if time.time() >= deadline or not current[0].waiter_alive():
                    self.withdraw(asked)
                    break
                changes.block_until_change(deadline - time.time())
        return record.retire()
