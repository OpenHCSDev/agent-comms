"""Real native Pi and owner socket: cancelled goals need an explicit fresh grant."""
import asyncio
import json
import os

import pytest
from acp.schema import SessionNotification

from agent_comms.coordination.errors import Refused
from agent_comms.execution.input_attempt import StartedInput
from agent_comms.execution.input_key import AcpInputKey
from agent_comms.nominal.field_codec import FieldCodec, GoalId, InputId
from agent_comms.planning.goal_attempts import GoalAttemptStore
from agent_comms.planning.goal_generation import (
    BlockedGeneration,
    ReadyGeneration,
    ReservedGeneration,
)
from agent_comms.planning.goal_states import (
    ActiveGoal,
    PausedGoal,
)
from agent_comms.planning.goals import Goal
from agent_comms.transport.native_tool_transport import AcpUpdateSink
from compaction_loopback import LoopbackProvider
from native_backend_fixture import native_backend_fixture
from stored_inputs import stored_inputs

UNCERTAIN_SENTINEL_KEY = AcpInputKey(InputId.mint())


class PausedChunksProvider(LoopbackProvider):
    completion_gate: asyncio.Event

    async def after_chunk(self) -> None:
        await self.completion_gate.wait()


@pytest.mark.skipif(os.name == "nt", reason="POSIX owner socket")
async def test_native_cancelled_goal_resume_requires_retry_before_fresh_input(tmp_path, native_runtime_package):
    async with native_backend_fixture(
        tmp_path, package=native_runtime_package, provider_type=PausedChunksProvider,
    ) as native:
        release, finish_goal = asyncio.Event(), asyncio.Event()
        first_chunk, continued = asyncio.Event(), asyncio.Event()
        updates = []

        class Client(AcpUpdateSink):
            async def publish_update(self, session_id, update):
                value = SessionNotification(session_id=session_id, update=update).update.model_dump(
                    by_alias=True, exclude_none=True,
                )
                updates.append(value)
                text = value.get("content", {}).get("text", "")
                if "CANCELLED_RESPONSE" in text:
                    first_chunk.set()
                if "FRESH_RESPONSE" in text:
                    continued.set()
                return True

        provider = native.provider
        provider.text = "CANCELLED_RESPONSE"
        provider.completion_gate = release
        requests = provider.requests
        async with native.open_owner(auto_wake=True, client=Client()) as (owner, session):
            comms = owner._comms
            proxy = owner._create_runtime_proxy(comms.registry.require(session), session)
            await proxy.subscribe()
            thread = comms.registry.require(session).name
            owner.inputs.dispositions.record(
                UNCERTAIN_SENTINEL_KEY, seq=None, owner=thread, claim_scope=1,
                target=thread, text="UNCERTAIN_INPUT_MUST_NOT_REPLAY",
            )
            sentinel_before = stored_inputs(owner.inputs.dispositions.root).rows.get(
                UNCERTAIN_SENTINEL_KEY)
            # Human prompts are independent inputs, not goal attempts. Exercise
            # the actual goal scheduler through Set Goal and explicit Retry.
            objective = "Continue the owner objective"
            created = await proxy.request("set_goal", text=objective)
            goal_id = FieldCodec.decode(GoalId, created["goal"]["id"])
            store = comms.goals.open_goal_store()
            turn = fresh_turn = None
            try:
                await asyncio.wait_for(first_chunk.wait(), 15)
                turn = owner.inputs.state(session).wake_task
                assert turn is not None
                claimed = store.snapshot(goal_id)
                assert claimed.lifecycle == ReservedGeneration()
                assert len(requests) == 1
                await asyncio.wait_for(proxy.request("cancel"), 10)
                await asyncio.wait_for(asyncio.gather(turn, return_exceptions=True), 10)
                assert turn.done() and not owner.turns.session_busy(session)
                release.set()
                paused = comms.registry.require(session).goal
                failed = GoalAttemptStore.at(store.root).snapshot(goal_id)
                assert isinstance(paused.state, PausedGoal)
                assert failed.lifecycle == BlockedGeneration() and failed.attempt_id == claimed.attempt_id
                with pytest.raises(Refused):
                    await proxy.request(
                        "update_goal", status="active", goal_id=goal_id,
                        expected_revision=paused.revision,
                    )
                # The ledger's BlockedGeneration owns the block; the refusal writes no registry copy.
                assert comms.registry.require(session).goal == paused
                assert store.snapshot(goal_id) == failed
                assert len(requests) == 1
                provider.text = "FRESH_RESPONSE"
                provider.completion_gate = finish_goal
                retried = await proxy.request(
                    "retry_goal", goal_id=goal_id, expected_revision=paused.revision,
                )
                assert isinstance(FieldCodec.decode(Goal, retried["goal"]).state, ActiveGoal)
                await asyncio.wait_for(continued.wait(), 15)
                fresh_turn = owner.inputs.state(session).wake_task
                assert fresh_turn is not None
                fresh_claim = store.snapshot(goal_id)
                assert fresh_claim.number == failed.number + 1
                assert fresh_claim.lifecycle == ReservedGeneration()
                assert fresh_claim.attempt_id != failed.attempt_id
                current = comms.registry.require(session).goal
                await proxy.request(
                    "update_goal", status="paused", goal_id=goal_id,
                    expected_revision=current.revision,
                )
                finish_goal.set()
                await asyncio.wait_for(fresh_turn, 10)
                assert not owner.turns.session_busy(session)
                final = GoalAttemptStore.at(store.root).snapshot(goal_id)
                assert final.number == fresh_claim.number + 1 and final.lifecycle == ReadyGeneration()
                assert len(requests) == 2
                assert (stored_inputs(owner.inputs.dispositions.root).rows.get(
                    UNCERTAIN_SENTINEL_KEY) == sentinel_before)
                assert "UNCERTAIN_INPUT_MUST_NOT_REPLAY" not in json.dumps(requests)
                accepted = [row for row in stored_inputs(owner.inputs.dispositions.root).rows.values()
                            if isinstance(row, StartedInput)]
                assert len(accepted) == 2
                assert len({row.native_id for row in accepted}) == 2
                users = native.saved_inputs()
                assert len(users) == 2
                assert all(objective in json.dumps(row) for row in users)
                assert not any("[agent error]" in row.get("content", {}).get("text", "") for row in updates)
            finally:
                release.set()
                finish_goal.set()
                await owner.shutdown()
                await asyncio.gather(*(task for task in (turn, fresh_turn) if task), return_exceptions=True)
                await proxy.close()
