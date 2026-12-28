from agent_comms.transcript.transcript_events import (
    AssistantTranscript,
    ContextTranscript,
    ThinkingTranscript,
    UserTranscript,
)
from conftest import transcript_records


def test_stream_merge_is_owned_by_event_and_preserves_declaration():
    for kind in (AssistantTranscript, ThinkingTranscript):
        first, continued = transcript_records.event(kind, "start", position=1), transcript_records.event(kind, "start continued", position=1)
        assert first.merge(continued) is continued
        assert first.merge(transcript_records.event(UserTranscript, "start continued", position=1)) is None
    assert transcript_records.event(ContextTranscript, "start", position=1).merge(transcript_records.event(ContextTranscript, "continued", position=1)) is None



def test_tool_transcript_events_inherit_silent_routed_before_abstract_base():
    from agent_comms.transcript.transcript_events import ToolEndTranscript, ToolStartTranscript

    start = ToolStartTranscript(position=1, timestamp=1.0, tool_call_id="c1", tool_name="read_file")
    end = ToolEndTranscript(position=2, timestamp=2.0, tool_call_id="c1", tool_name="read_file", text="ok")
    assert start.routed is False
    assert start.activity_items() == ()
    assert end.routed is False
    assert end.activity_items() == ()
