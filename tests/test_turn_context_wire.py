"""Original sealed messaging survives silent context rows through every projection."""
import hashlib
import json
from concurrent.futures import ThreadPoolExecutor
from threading import Event

from python_introspect.nominal.field_codec import FieldCodec

from agent_comms.comms import AwarenessSegment
from agent_comms.context_segments.native_messages import TranscriptSegment
from agent_comms.execution.context_provenance import OwnerProvenance
from agent_comms.execution.context_store import ContextRequest, ContextSegmentVersion
from agent_comms.execution.image_input import ImageInput
from agent_comms.execution.pi_commands import Prompt
from agent_comms.execution.turn_context import (
    ContextManifest,
    RecordedContextTurn,
    SegmentManifest,
    TurnContext,
    UserInputSegment,
)
from agent_comms.nominal.field_codec import InputId, TurnId
from agent_comms.registry.thread_identity import TurnIdentity
from agent_comms.transport.native_tool_mode import OwnerToolConnection
from bus_record_fixture import context_comms
from conftest import publish_initial


def manifest(owner, generation=1):
    source=OwnerProvenance(owner.incarnation, 'original-input-source')
    segment=SegmentManifest(kind=TranscriptSegment,provenance=(source,),sha256=hashlib.sha256(b'PRIVATE INPUT').hexdigest(),utf8_bytes=13,tokens=4)
    return ContextManifest(
        thread=owner.incarnation,
        turn=RecordedContextTurn(
            TurnId('ab87f599dc0a50a56b7c65de71c39426'),
            TurnIdentity(owner.incarnation, generation),
        ),
        segments=(segment,),
        counter='pi.estimateTokens',
    )


def corrupt_context_kind(comms, name, kind):
    """Damage only one owner's stored payload, not its schema or message bus."""

    selected = comms.contexts.page(name, comms.registry).resources[-1]
    with comms.contexts.writing() as db:
        request = ContextRequest.one(db, id=selected.record_id)
        assert request is not None
        version = ContextSegmentVersion.one(db, id=request.versions[0])
        assert version is not None
        encoded = FieldCodec.encode(version.segment)
        encoded['manifest']['kind'] = kind
        db.execute(f'UPDATE {ContextSegmentVersion.declared_name} SET segment=? WHERE id=?',
                   (json.dumps(encoded), version.id))


def test_awareness_inspection_reads_the_committed_source_beside_a_held_writer(tmp_path):


    comms = context_comms(tmp_path)
    publish_initial(comms, 'sender', '#team', '@Alice original question')
    owner = comms.registry.require('Alice')
    original = AwarenessSegment.for_owner(comms.bus.bus, owner, ())
    assert len(original) == 1 and isinstance(original[0], AwarenessSegment)
    before = comms.bus.bus.revision()
    locked, release = Event(), Event()

    def hold_writer():
        with comms.bus.bus.writing():
            locked.set()
            assert release.wait(2)

    with ThreadPoolExecutor(max_workers=1) as worker:
        writer = worker.submit(hold_writer)
        assert locked.wait(1)
        try:
            # Another thread holds the bus write transaction; the reader keeps
            # its committed snapshot instead of waiting or omitting awareness.
            assert AwarenessSegment.for_owner(comms.bus.bus, owner, ()) == original
        finally:
            release.set()
        writer.result(timeout=2)
    inspection = comms.context_for(owner)
    assert original[0] in inspection.segments
    assert comms.bus.bus.revision() == before


def test_rendered_contributors_remain_original_bytes_through_prompt_boundary(tmp_path):
    comms = context_comms(tmp_path)
    owner = comms.registry.require('Alice')
    images = (ImageInput('YQ==', 'image/png'),)
    context = TurnContext.for_owner(owner, manifest(owner).turn, 'Original unicode task π 🙂', (), (), comms.goals)
    rendered = context.render(images=images)
    expected = ''.join(segment.text() for segment in context.segments)
    assert rendered.text == expected
    raw = expected.encode()
    for source in rendered.contributions:
        assert hashlib.sha256(raw[source.offset:source.offset+source.length]).hexdigest() == source.sha256
    assert sum(source.length for source in rendered.contributions) == len(raw)
    assert next(source for source in rendered.contributions if source.kind is UserInputSegment).images == (0,)
    command = Prompt(input_id=InputId('a'*32), message=rendered.text, images=images,
                     context_contributions=rendered.contributions,
                     owner_tools=OwnerToolConnection('/unused', 'a' * 64), tools=('read',))
    decoded = Prompt.from_wire(command.to_rpc())
    assert decoded == command
    assert decoded.message.encode() == raw and decoded.images == images


