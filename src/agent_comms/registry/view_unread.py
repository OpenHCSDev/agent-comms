"""Human read positions for native transcripts, independent of inbox delivery."""

from __future__ import annotations

from pathlib import Path
from threading import RLock
from weakref import WeakValueDictionary

from agent_comms.registry.reply_preparation import TranscriptReadState


_shared_lock = RLock()


_shared_states: WeakValueDictionary[str, TranscriptReadState] = WeakValueDictionary()


def transcript_read_state(path: Path) -> TranscriptReadState:
    """Reuse one source index per live wire root, without retaining dead roots."""
    key = str(path.expanduser().resolve())
    with _shared_lock:
        state = _shared_states.get(key)
        if state is None or not state._cleanup.alive:
            state = TranscriptReadState(Path(key))
            _shared_states[key] = state
        return state
