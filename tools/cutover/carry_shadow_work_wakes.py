"""Retire shadow redeal timers without dropping assignments or confirmed positions."""
from dataclasses import replace
from pathlib import Path
from typing import ClassVar

from pydantic import JsonValue
from python_introspect.nominal.field_codec import FieldCodec

from agent_comms.installer.probes.carry import Carried, Carry
from agent_comms.messaging.bus import Bus
from agent_comms.registry.relationship_file import RelationshipFile
from agent_comms.registry.relationship_store import (
    RelationshipDocument,
    RelationshipStore,
    ShadowRelation,
)
from agent_comms.storage.locked_store import BusStoreFile, RootFile
from agent_comms.storage.store_files import AtomicFile
from agent_comms.team.shadow_watch import ShadowCursorDocument, ShadowCursorStore


class ShadowWorkWakes(Carry):
    opened_files: ClassVar[tuple[type[RootFile], ...]] = (RelationshipFile, ShadowCursorStore, BusStoreFile)

    def carry(self, *, apply: bool) -> Carried:
        planned: dict[Path, str] = {}
        assignments: dict[Path, RelationshipDocument] = {}
        cursor_inputs: dict[Path, dict[str, JsonValue]] = {}
        for path in self.input_files():
            if path.name == BusStoreFile.filename:
                continue
            document = FieldCodec.decode(dict[str, JsonValue], FieldCodec.parse(path.read_text()))
            if path.name == RelationshipStore.filename:
                key = FieldCodec.record_key(RelationshipDocument, 'shadows')
                shadows = FieldCodec.decode(list[dict[str, JsonValue]], document.get(key, []))
                boundary_key = FieldCodec.record_key(ShadowRelation, 'start_bus_seq')
                if any(boundary_key not in shadow for shadow in shadows):
                    boundary = Bus(BusStoreFile.path_in(path.parent)).revision()
                    for shadow in shadows:
                        shadow.setdefault(boundary_key, boundary)
                for shadow in shadows:
                    shadow.pop('redeal_every_seconds', None)
                document[key] = shadows
                current = FieldCodec.decode(RelationshipDocument, document)
                assignments[path.parent] = current
                encoded = FieldCodec.compact(FieldCodec.encode(current))
                if encoded != FieldCodec.compact(FieldCodec.parse(path.read_text())):
                    planned[path] = encoded
            else:
                key = FieldCodec.record_key(ShadowCursorDocument, 'cursors')
                cursors = FieldCodec.decode(list[dict[str, JsonValue]], document.get(key, []))
                for cursor in cursors:
                    cursor.pop('last_redealt_at', None)
                document[key] = cursors
                cursor_inputs[path] = document
        for path, document in cursor_inputs.items():
            cursor_document = FieldCodec.decode(ShadowCursorDocument, document)
            relation_document = assignments.get(path.parent, RelationshipDocument())
            relations = {relation.pair_identity: relation for relation in relation_document.shadows}
            carried_cursors = tuple(replace(cursor, shadow_relation=relations[cursor.shadow_relation.pair_identity])
                                    if cursor.shadow_relation.created_at == 0 and cursor.shadow_relation.pair_identity in relations else cursor
                                    for cursor in cursor_document.cursors)
            cursor_document = replace(cursor_document, cursors=carried_cursors)
            encoded = FieldCodec.compact(FieldCodec.encode(cursor_document))
            if encoded != FieldCodec.compact(FieldCodec.parse(path.read_text())):
                planned[path] = encoded
        if apply:
            for path, encoded in planned.items():
                AtomicFile(path).write_text(encoded)
        return Carried(len(planned), rewritten=tuple(path.relative_to(self.root) for path in planned) if apply else ())
