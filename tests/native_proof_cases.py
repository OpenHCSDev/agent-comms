"""Current proof fixtures through the production row declaration, never a legacy reader."""

import json
import os
import sqlite3
from collections.abc import Iterable
from contextlib import closing
from pathlib import Path

from python_introspect.nominal.field_codec import FieldCodec

from agent_comms.execution.native_entries import NativeInputEvidenceRead, NoEvidenceRead
from agent_comms.execution.native_input_proof import (
    NativeContextJournal,
    NativeContextProof,
    NativeContextRecord,
)
from agent_comms.execution.native_session_files import NativeSessionFiles
from agent_comms.nominal.field_codec import InputId


def read_context_proof(
    files: NativeSessionFiles, input_id: InputId, *, session_entry_start: int,
    generations: range = NativeContextRecord.interval(),
    evidence: NativeInputEvidenceRead | NoEvidenceRead = NoEvidenceRead(NativeInputEvidenceRead),
) -> NativeContextProof:
    """Keep fixture reads inside the same production byte-reader lifetime."""
    with evidence.borrowed(files.session) as reader:
        return reader.context_proof(files, input_id, generations=generations,
                                    session_entry_start=session_entry_start)


def _context_fields(row: dict[str, object]) -> dict[str, object]:
    return {key: row[key] for _, key in FieldCodec.record_fields(NativeContextRecord)}


def append_input_entry(session: Path, entry: dict[str, object]) -> int:
    """Append the saved input once and return its original byte position."""
    with session.open("ab") as output:
        start = output.tell()
        output.write((json.dumps(entry) + "\n").encode())
    session.chmod(0o600)
    return start


def recorded_context(session: Path, row: dict[str, object], *, session_entry_start: int) -> NativeContextProof:
    """Form retained fixture data; this does not impersonate a live acknowledgement."""
    record = FieldCodec.decode(NativeContextRecord, _context_fields(row))
    return record.at(session, session_entry_start=session_entry_start)


def write_proof_rows(files: NativeSessionFiles, rows: Iterable[dict[str, object]]) -> None:
    path = files.input_proof
    files.prepare_private_directory(path.parent)
    path.unlink(missing_ok=True)
    os.close(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600))
    with closing(sqlite3.connect(path)) as db:
        NativeContextJournal.create(db)
        with db:
            for row in rows:
                FieldCodec.decode(
                    NativeContextJournal, {NativeContextJournal.family_discriminator: NativeContextJournal.declared_name, **row}
                ).insert(db)


def read_proof_rows(files: NativeSessionFiles) -> list[dict[str, object]]:
    with NativeContextJournal.open_evidence(files.input_proof) as db:
        return [
            FieldCodec.encode(row)
            for row in NativeContextJournal.select(db, order_by=("request_generation", "input_id"))
        ]


