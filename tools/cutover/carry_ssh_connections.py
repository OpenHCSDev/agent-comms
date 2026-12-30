"""Give retained SSH orders their original direct-connection semantics once.

Current decoders keep requiring SshConnection. Delete this carry after retained
installations cross it; never capture a current socket or renew remote authority.
"""

from __future__ import annotations

import json
from contextlib import closing
from typing import ClassVar

from pydantic import JsonValue

from agent_comms.installer.probes.carry import Carried, Carry
from python_introspect.nominal.field_codec import FieldCodec
from agent_comms.planning.orders import RemoteOperationScope, StoredOrderStory, Todo, TodoStore
from agent_comms.planning.todo_store_file import TodoStoreFile
from agent_comms.projects.remote_transport import DirectSshConnection, SshTransport
from agent_comms.registry.registry_store import RegistryStore
from agent_comms.storage.locked_store import RootFile
from agent_comms.storage.maintenance_barrier import MaintenanceBarrier, MaintenanceHolder
from cutover.carry_attempt_resolutions import AttemptResolutions
from cutover.carry_order_corrections import OrderCorrections
from cutover.carry_todo_stories import INLINE_FIELDS, TodoStories


def carried_connections(value: JsonValue) -> JsonValue:
    """Rewrite only missing connection declarations in retained remote scopes."""
    if isinstance(value, list):
        return [carried_connections(item) for item in value]
    if not isinstance(value, dict):
        return value
    carried = {key: carried_connections(item) for key, item in value.items()}
    scopes = RemoteOperationScope.members_with(RemoteOperationScope)
    if carried.get(RemoteOperationScope.family_discriminator) not in {
        scope.declared_name for scope in scopes
    }:
        return carried
    transport_key = FieldCodec.record_key(RemoteOperationScope, "transport")
    transport = carried[transport_key]
    if not isinstance(transport, dict):
        raise ValueError("Retained remote scope needs its SSH transport record")
    connection_key = FieldCodec.record_key(SshTransport, "connection")
    if connection_key not in transport:
        transport[connection_key] = FieldCodec.encode(DirectSshConnection())
        # Decode the carried transport only: do not check files, connect, or
        # reinterpret commands/targets using today's remote session.
        FieldCodec.decode(SshTransport, transport)
    return carried


class SshConnections(Carry):
    opened_files: ClassVar[tuple[type[RootFile], ...]] = (TodoStoreFile,)
    precedes = (OrderCorrections, TodoStories, AttemptResolutions)

    def carry(self, *, apply: bool) -> Carried:
        path = TodoStore.path_in(self.root)
        self.require_confined(path)
        if not path.exists():
            return Carried(0)
        # Inline histories are the retired external schema owned by TodoStories;
        # carry them before that step decodes them into append-only stories.
        pending = []
        with closing(TodoStore.read_snapshot(path)) as db:
            for row, columns in (
                (Todo, ("order", *INLINE_FIELDS)),
                (StoredOrderStory, ("event",)),
            ):
                if not row.present(db):
                    continue
                present = row.stored_columns(db)
                keys = tuple(field.name for field in row._fields if field.column.primary_key)
                for column in columns:
                    if column not in present:
                        continue
                    updates = []
                    for stored, *key in db.execute(
                        f'SELECT "{column}",{row._column_list(keys)} '
                        f'FROM "{row.declared_name}"'
                    ):
                        before = FieldCodec.parse(stored)
                        after = carried_connections(before)
                        if after != before:
                            updates.append((json.dumps(after), *key))
                    if updates:
                        pending.append((row, column, keys, updates))
        changed = sum(len(updates) for _, _, _, updates in pending)
        if apply and changed:
            MaintenanceBarrier(RegistryStore.path_in(self.root)).read().require_held_by(
                MaintenanceHolder.current(), "Carry retained SSH order connections"
            )
            with closing(TodoStore.writer(path)) as db, TodoStore.write_transaction(db):
                for row, column, keys, updates in pending:
                    if column in INLINE_FIELDS:
                        # Retired inline columns have no current FieldPlan. Todo
                        # is mutable; append-only story writes use rewrite_stored.
                        where = " AND ".join(f'"{key}"=?' for key in keys)
                        db.executemany(
                            f'UPDATE "{row.declared_name}" SET "{column}"=? WHERE {where}',
                            updates,
                        )
                    else:
                        self.rewrite_stored(db, row, FieldCodec.field_plan(row, column), updates)
        return Carried(
            changed,
            detail={"stored_values": changed},
            rewritten=(path.relative_to(self.root),) if apply and changed else (),
        )
