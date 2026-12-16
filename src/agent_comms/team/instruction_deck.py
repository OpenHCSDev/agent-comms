"""Compaction-deal call records and their first-event transitions."""

from __future__ import annotations

import os
from abc import abstractmethod
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO

from metaclass_registry.declared_family import DeclaredFamily

from agent_comms.messaging.compaction_notices import (
    CompactionNotice,
    IgnoredCompactionDeal,
    StartedRuleReading,
)
from agent_comms.nominal.field_codec import boundary_decoder
from agent_comms.storage.store_files import StoreGuard


class GateNotices(DeclaredFamily):
    """The existing call record's leading byte owns which first event remains to report."""

    @classmethod
    def marker(cls) -> bytes:
        return cls.declared_name.encode("ascii")

    @classmethod
    @boundary_decoder
    def from_marker(cls, marker: bytes) -> GateNotices:
        return cls.member_named((marker or QuietGate.marker()).decode("ascii"))()

    def refused(self) -> tuple[type[CompactionNotice], ...]:
        return ()

    def first_read(self) -> tuple[type[CompactionNotice], ...]:
        return ()


class QuietGate(GateNotices, declared_name="."):
    def refused(self) -> tuple[type[CompactionNotice], ...]:
        return (IgnoredCompactionDeal,)


class RefusedGate(GateNotices, declared_name="!"):
    def first_read(self) -> tuple[type[CompactionNotice], ...]:
        return (StartedRuleReading,)


@dataclass(frozen=True)
class RecordedGateCall:
    """The call's ordinal and pre-call state, used only while its counter is locked."""

    notices: GateNotices
    number: int
    record: BinaryIO

    def refused(self) -> tuple[type[CompactionNotice], ...]:
        self.record.seek(0)
        self.record.write(RefusedGate.marker())
        return self.notices.refused()


