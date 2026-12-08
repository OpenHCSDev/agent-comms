"""Carry stored ``install_resume_due`` booleans into nominal ``InstallResume`` records.

The outgoing runtime writes ``"install_resume_due": true`` on threads whose running turn
was interrupted by an install stop. Replacing the boolean with ``InstallResume`` requires
rewriting those stored thread rows before the incoming runtime decodes ``registry.sqlite3``.
Delete this step after both hosts have installed this change.
"""

from __future__ import annotations

import json
from contextlib import closing
from dataclasses import dataclass
from typing import ClassVar

from pydantic import JsonValue

from agent_comms.installer.probes.carry import Carried, Carry
from agent_comms.messaging.routing import PendingInstallResume
from agent_comms.nominal.field_codec import FieldCodec
from agent_comms.registry.registry_tables import RegistryRowStore, RegistryThreads
from agent_comms.registry.threads import Thread
from agent_comms.storage.locked_store import RegistryFile, RootFile
from agent_comms.storage.typed_table import TypedRow

RETIRED = "install_resume_due"
REPLACEMENT = FieldCodec.record_key(Thread, "install_resume")


@dataclass(frozen=True)
class StoredThreadRow(TypedRow):
    name: str
    value: dict[str, JsonValue]


class InstallResumeRouting(Carry):
    opened_files: ClassVar[tuple[type[RootFile], ...]] = (RegistryFile,)

    def carry(self, *, apply: bool) -> Carried:
        column = FieldCodec.field_plan(RegistryThreads, "value")
        total = 0
        rewritten = []
        for registry in self.input_files():
            self.require_confined(registry)
            if not registry.exists():
                continue
            with closing(RegistryRowStore.read_snapshot(registry)) as db:
                if not RegistryThreads.present(db):
                    continue
                rows = RegistryThreads.select(db, row_type=StoredThreadRow)
            updates = []
            for row in rows:
                if RETIRED not in row.value:
                    continue
                moved = dict(row.value)
                due = moved.pop(RETIRED)
                if due and REPLACEMENT not in moved:
                    moved[REPLACEMENT] = FieldCodec.encode(PendingInstallResume())
                updates.append((json.dumps(moved), row.name))
            if not updates:
                continue
            total += len(updates)
            if apply:
                with (
                    closing(RegistryRowStore.writer(registry)) as db,
                    RegistryRowStore.write_transaction(db),
                ):
                    self.rewrite_stored(db, RegistryThreads, column, updates)
                rewritten.append(registry.relative_to(self.root))
        return Carried(
            total,
            detail={"threads": total},
            rewritten=tuple(rewritten),
        )
