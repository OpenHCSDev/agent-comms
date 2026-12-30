"""Private terminal diagnostics, including correlated native RPC refusals."""

from __future__ import annotations

import json
import os
from abc import ABC, abstractmethod
from collections.abc import Mapping
from contextlib import contextmanager
from dataclasses import dataclass, replace
from pathlib import Path
from traceback import TracebackException

from metaclass_registry.mro_dispatch import MroDispatch, handles

from agent_comms.execution.native_failures import (
    UNRECORDED_NATIVE_RESPONSE,
    NativeRequestFailure,
    NativeResponseFailureRead,
)
from agent_comms.execution.process_platform import ProcessPlatform
from agent_comms.execution.turn_failure import TurnFailure
from python_introspect.nominal.field_codec import FieldCodec
from agent_comms.nominal.field_codec import (
    ArtifactExclude,
    InputId,
    ScratchName,
    TurnId,
)
from agent_comms.registry.activity import DrainDiagnostic
from agent_comms.registry.threads import Thread
from agent_comms.storage.locked_store import RuntimePatternFile
from agent_comms.storage.store_files import AtomicFile
from python_introspect.nominal.text_digest import TextDigest


class OwnerProcessOutput(RuntimePatternFile):
    """Startup output retained by the owner launcher."""

    filename = "diagnostics/owner-{lookup}-{id}.log"

    @classmethod
    @contextmanager
    def open(cls, root: Path, thread: Thread):
        """Retain a detached owner's startup traceback in the existing diagnostics.

        The child inherits this descriptor; closing the parent's copy does not end
        capture. Each launch gets its own private file, without changing thread or
        input disposition state.
        """
        path = cls.path_in(root, lookup=thread.incarnation.lookup, id=ScratchName.mint())
        path.parent.mkdir(mode=0o700, exist_ok=True)
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(descriptor, "w") as output:
            output.write(f"Owner launch: {thread.name}\n")
            output.flush()
            yield output


def record_terminal_failure(
    root: Path,
    *,
    subject: TurnId | InputId,
    thread: str,
    failure: TurnFailure,
    sequences: tuple[int, ...],
    measurements: Mapping[str, object] | None = None,
    native_response: NativeResponseFailureRead = UNRECORDED_NATIVE_RESPONSE,
    source_error: BaseException | None = None,
) -> Path:
    """Persist before publishing the failure notice; this record grants no retry authority."""
    measurements = measurements or {}
    safe = {
        key: value
        for key in (
            "elapsed_ms",
            "wait_ms",
            "spawn_ms",
            "session_bytes",
            "exit_code",
        )
        if type(value := measurements.get(key)) is int
    }
    document: dict[str, object] = {
        "version": 1,
        "subject": subject,
        "thread": thread,
        "failure": failure.declared_name,
        "text": failure.text,
        "sequences": list(sequences),
        "measurements": safe,
        "outcome": "failed; inputs must not be replayed automatically",
    }
    native_response.record_rejection(document)
    document.update(DiagnosticDocument.source_error_evidence(DiagnosticSourceError.from_optional(source_error)))
    return DiagnosticDocument.write(root, subject, document)


def record_drain_failure(
    root: Path, *, thread: str, diagnostic: DrainDiagnostic, source_error: BaseException,
) -> Path:
    """Retain the original observation error before its owner publishes unavailability.

    Identical observations share a file; a different chained refusal gets its
    own immutable reference even when its outer type and message are unchanged.
    No turn, summary attempt or input disposition is fabricated here.
    """
    document = {
        "version": 1,
        "thread": thread,
        # The artifact owns the exception; activity reason is only presentation.
        # Derive the original outer reason from that exception, never parse a
        # file reference out of a previously presented diagnostic. The declared
        # artifact view excludes the activity-owned observation clock.
        "drain": FieldCodec.project(
            replace(diagnostic, reason=str(source_error)), ArtifactExclude
        ),
        "outcome": "inbox observation failed; this record grants no retry authority",
        **DiagnosticDocument.source_error_evidence(HeldDiagnosticSourceError(source_error)),
    }
    digest = TextDigest.hex_of(json.dumps(document, sort_keys=True))
    path = DiagnosticDocument.path_in(root, name=f"drain-{digest}")
    try:
        original = path.read_text()
    except FileNotFoundError:
        return DiagnosticDocument.write(root, f"drain-{digest}", document)
    if original != json.dumps(document, indent=2) + "\n":
        raise ValueError("Original drain diagnostic differs from its failure document")
    return path.resolve()


class DiagnosticSourceError(ABC):
    """An optional exception recorded as diagnostic evidence."""

    @abstractmethod
    def source_error_evidence(self, owner: type[DiagnosticDocument]) -> dict:
        ...

    @classmethod
    def from_optional(cls, value: BaseException | None) -> DiagnosticSourceError:
        return AbsentDiagnosticSourceError() if value is None else HeldDiagnosticSourceError(value)


@dataclass(frozen=True)
class AbsentDiagnosticSourceError(DiagnosticSourceError):
    """Absent `DiagnosticSourceError` carrying no value."""

    def source_error_evidence(self, owner: type[DiagnosticDocument]) -> dict:
        return {}


@dataclass(frozen=True)
class HeldDiagnosticSourceError(DiagnosticSourceError):
    """Held `DiagnosticSourceError` carrying its present value."""

    value: BaseException

    def source_error_evidence(self, owner: type[DiagnosticDocument]) -> dict:
        document = {'source_error': ''.join(TracebackException.from_exception(self.value, capture_locals=False).format(chain=True))}
        document.update(owner.handler_for(type(self.value))(self.value))
        return document


class DiagnosticDocument(RuntimePatternFile, MroDispatch):
    """Publish diagnostic documents through their single declared location."""

    filename = "diagnostics/{name}.json"

    @classmethod
    def source_error_evidence(cls, source_error: DiagnosticSourceError) -> dict:
        return source_error.source_error_evidence(cls)

    @handles(NativeRequestFailure)
    @staticmethod
    def native_evidence(error: NativeRequestFailure) -> dict:
        return {"native": error.diagnostic_evidence()}

    @handles(BaseException)
    @staticmethod
    def ordinary_evidence(error: BaseException) -> dict:
        return {}

    @classmethod
    def write(cls, root: Path, name: str, document: dict) -> Path:
        path = cls.path_in(root, name=name)
        path.parent.mkdir(mode=0o700, exist_ok=True)
        ProcessPlatform.current().sync_directory(root)
        AtomicFile(path).write_text(json.dumps(document, indent=2) + "\n")
        return path.resolve()
