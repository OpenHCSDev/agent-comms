import pickle

import pytest

from agent_comms.registry.thread_model import DeclaredModel
from agent_comms.registry.threads import ChosenModel


@pytest.mark.parametrize("cls", [DeclaredModel, ChosenModel])
def test_named_model_survives_pickle_round_trip(cls):
    value = cls("antigravity/claude-opus-5-5")
    restored = pickle.loads(pickle.dumps(value))
    assert restored == value
    assert type(restored) is cls
    with pytest.raises(AttributeError):
        restored.text = "other"
