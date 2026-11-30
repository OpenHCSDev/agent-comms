"""Both ends of an observation are ours: a record one does not declare means they were built apart."""
import pickle
from pathlib import Path

import pytest

from agent_comms.nominal.field_codec import FieldCodec, MalformedRecord
from agent_comms.projects.checkouts import Checkout
from agent_comms.ui_model.observation import ObserveSidebar, ViewerEnd
from agent_comms.ui_model.observation_service import ServiceEnd
from agent_comms.ui_model.observation_wire import PeerRecordUnreadable


def test_a_field_this_end_does_not_know_says_which_to_update():
    """2026-11-30: the bus sent rows with a new field, and the older phone app logged the bare
    record problem again and again without saying what to do."""
    request = ObserveSidebar(Checkout(Path("/project")), False, False)
    sent = FieldCodec.encode_document(request, ViewerEnd.sends)
    assert ServiceEnd.decode(FieldCodec.compact(sent).encode()) == request
    with pytest.raises(PeerRecordUnreadable) as refused:
        ServiceEnd.decode(FieldCodec.compact({**sent, "a_newer_field": 1, "another": 2}).encode())
    said = str(refused.value)
    assert "built from different versions" in said and "update the older one" in said
    assert ("a_newer_field" in said) is not ("another" in said), "one problem names the skew"
    assert "\n" not in said and len(said) < 250
    assert isinstance(refused.value, MalformedRecord)
    assert str(pickle.loads(pickle.dumps(refused.value))) == said, "the read process carries it to the app"
