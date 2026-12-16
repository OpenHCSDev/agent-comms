"""Original recorded message clocks, below destination and persistence initialization."""


from agent_comms.storage.recorded_time import Timestamped
from agent_comms.registry.thread_identity import ThreadRole




class MessageClockSource(Timestamped):
    __slots__ = ()

    sender_role: type[ThreadRole]
