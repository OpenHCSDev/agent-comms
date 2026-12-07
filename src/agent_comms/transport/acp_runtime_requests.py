"""ACP prompt runtime request, kept separate from client goal/context runtime requests."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated

from acp.schema import PromptRequest

from agent_comms.nominal.field_codec import WireName
from agent_comms.registry.thread_identity import ThreadIncarnation
from agent_comms.transport.owner_connection import NoControllerToken
from agent_comms.transport.runtime_request import AttachedResultRuntimeRequest


@dataclass(frozen=True, kw_only=True)
class PromptRuntimeRequest(AttachedResultRuntimeRequest):
    request: PromptRequest
    controller_token: Annotated[str | NoControllerToken, WireName("controllerToken")] = (
        NoControllerToken()
    )

    @classmethod
    def proxy_payload(
        cls, owner: ThreadIncarnation, controller_token: str | NoControllerToken,
        parameters: dict[str, object],
    ) -> dict[str, object]:
        return super().proxy_payload(
            owner, controller_token, {"controllerToken": controller_token, **parameters}
        )
