"""Provider-login terminal records shared by Core and its UI clients.

Only the provider identifier and terminal size cross the launch boundary. Core
chooses the installed native command; a client never supplies a command or env.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import ClassVar

from agent_comms.execution.child_outcome import ChildOutcome
from agent_comms.execution.provider_account import DEFAULT_PROVIDER_ACCOUNT, ProviderAccount
from agent_comms.nominal.field_codec import TaggedRecordMember, TaggedUnion

PROVIDER_LOGIN_PATH = "/provider-login"


@dataclass(frozen=True)
class LoginGeometry:
    width: int
    height: int

    def __post_init__(self) -> None:
        if not (0 < self.width <= 65535 and 0 < self.height <= 65535):
            raise ValueError("Terminal dimensions must fit positive POSIX window dimensions")


@dataclass(frozen=True)
class OpenProviderLogin:
    provider: str
    geometry: LoginGeometry
    account: ProviderAccount = DEFAULT_PROVIDER_ACCOUNT
    action: str = "login"


class LoginTerminal(ABC):
    @abstractmethod
    async def write(self, text: str) -> None: ...

    @abstractmethod
    def resize(self, geometry: LoginGeometry) -> None: ...


class ProviderLoginInput(TaggedUnion, affix="LoginInput"):
    @abstractmethod
    async def apply(self, terminal: LoginTerminal) -> None: ...


@dataclass(frozen=True)
class WriteLoginInput(TaggedRecordMember, ProviderLoginInput):
    text: str

    async def apply(self, terminal: LoginTerminal) -> None:
        await terminal.write(self.text)


@dataclass(frozen=True)
class ResizeLoginInput(TaggedRecordMember, ProviderLoginInput):
    geometry: LoginGeometry

    async def apply(self, terminal: LoginTerminal) -> None:
        terminal.resize(self.geometry)


class ProviderLoginOutput(TaggedUnion, affix="LoginOutput"):
    """Terminal output and the original child outcome, never credential records."""

    finished: ClassVar[bool] = False


@dataclass(frozen=True)
class TextLoginOutput(TaggedRecordMember, ProviderLoginOutput):
    text: str


@dataclass(frozen=True)
class ExitedLoginOutput(TaggedRecordMember, ProviderLoginOutput):
    finished = True
    outcome: ChildOutcome
