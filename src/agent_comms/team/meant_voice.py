"""The rule gate's voice on the bus: his question to the session, and the session's answer to him."""

from __future__ import annotations

from abc import abstractmethod

from agent_comms.comms import Comms
from agent_comms.messaging.channel_targets import ThreadTarget
from agent_comms.task_attachments.owner_notices import MeantNotice
from agent_comms.team.rule_deal import RuleDeal
from agent_comms.team.rule_deal_audit import Asked
from agent_comms.storage.locked_store import DocumentChange
from agent_comms.team.rule_deal_audit import MeantRecord
from agent_comms.team.rule_deal_audit import SessionAudit
from agent_comms.team.rule_deal import Voice


class BusVoice(Voice):
    """Every gate that publishes on the bus: a member names only the thread it gates."""

    comms: Comms

    @abstractmethod
    def speaker(self) -> str:
        """The thread whose session this deal gates."""

    def say(self, line: str, deal: RuleDeal) -> Asked:
        """His line goes to the thread under his own thread, as every owner notice does."""
        message = MeantNotice().publish(self.comms.messaging, ThreadTarget(self.speaker()), line)
        return Asked(message.message_id, line)

    def answered(self, question: Asked, answer: str) -> None:
        """The session's own audit answer replies to his question, so he reads it where he
        asked. Tristan, 2026-11-02: "are agents answering the do you mean it after compaction?
        I don't see them answering"."""
        reference = self.comms.bus.bus.message_reference(question.message_id)
        for human in self.comms.registry.snapshot().user_thread().existing():
            self.comms.messaging.send(self.speaker(), human.name, answer, answers=(reference,))

    def question(self, deal: RuleDeal, audit: SessionAudit, answered: frozenset[str]) -> None:
        """After an audit edit: ask about the probes it newly answered, once."""

        def asked(meant: MeantRecord) -> DocumentChange[MeantRecord, MeantRecord]:
            covered = meant.covering(answered)
            fresh = answered - covered.asked
            if not fresh:
                return DocumentChange.to(covered)
            line = audit.his_question(fresh)
            return DocumentChange.to(covered.asking(fresh, self.say(line, deal)))

        deal.meant.update(asked)

    def escalate(self, deal: RuleDeal, audit: SessionAudit) -> None:
        """Each successful non-answer edit is one dodge. Retrying a refused tool is not a
        new commitment and cannot repeatedly escalate the same unchanged audit."""

        def escalated(meant: MeantRecord) -> DocumentChange[MeantRecord, MeantRecord]:
            words = audit.answers_for(meant.open[0].message_id) if meant.open else ()
            if not words or meant.answered_by(audit):
                return DocumentChange.to(meant)
            return DocumentChange.to(meant.said(self.say(meant.next_line(audit), deal)))

        deal.meant.update(escalated)
