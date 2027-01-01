"""Cursor owners preserve source identity and the existing CLI JSON forms."""
import json

import pytest
from python_introspect.nominal.field_codec import FieldCodec

from agent_comms.cli_support.cli_runtime import build_parser
from agent_comms.messaging.page_traversal import (
    HistoryCursor,
    HistorySourceKey,
    LiveCursor,
    NewerTraversal,
    OlderTraversal,
    PageCursor,
)


@pytest.mark.parametrize('cursor,wire,source', [
    (LiveCursor(12), 12, None),
    (HistoryCursor(source=HistorySourceKey('saved'), sequence=12), {'source': 'saved', 'sequence': 12}, 'saved'),
])
def test_cursor_owns_traversal_and_cli_json(cursor, wire, source):
    assert cursor.older() == OlderTraversal(cursor)
    assert cursor.newer() == NewerTraversal(cursor)
    assert cursor.older().source == source
    assert cursor.newer().source == source
    assert FieldCodec.encode(cursor) == wire
    assert FieldCodec.decode(PageCursor, wire) == cursor
    args = build_parser().parse_args(['history', '--before', json.dumps(wire)])
    command = args.command_declaration.from_arguments(args)
    assert command.before == cursor


@pytest.mark.parametrize('wire', [True, False, 1.5, '12', [], {},
    {'source': True, 'sequence': 12}, {'source': 'saved', 'sequence': True}])
def test_cursor_rejects_other_json(wire):
    with pytest.raises((ValueError, TypeError)):
        FieldCodec.decode(PageCursor, wire)
