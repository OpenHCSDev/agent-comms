from dataclasses import replace

import pytest

from agent_comms.execution.acp_failure import NoRetry
from agent_comms.execution.backend import TurnOutput
from agent_comms.execution.input_disposition import InputDispositions
from agent_comms.execution.input_key import TurnInputKey
from agent_comms.execution.native_arguments import SelectedModel
from agent_comms.execution.native_failures import NativePiUnavailable
from agent_comms.execution.native_pi import NativeEmptyAnswer
from agent_comms.execution.native_startup import NativeStartupPolicy
from agent_comms.execution.pi_counts import UsageAccount
from agent_comms.execution.pi_events import NativeRetryEnd
from agent_comms.execution.pi_payloads import FailedProviderRetry, PiMessage, SucceededProviderRetry
from agent_comms.execution.queued_input import AcceptedTurn
from agent_comms.execution.tracked_turn import (
    CompletedTrackedTerminal,
    PendingTrackedTerminal,
    TrackedTurnSession,
)
from agent_comms.execution.turn_failure import (
    ModelRequestFailed,
    NativePiTerminalFailure,
    NoTurnFailure,
    RetryableModelRequestFailure,
)
from agent_comms.execution.turn_goal_permission import OwnerGoalPermission, TurnGoalPermission
from agent_comms.execution.turn_inbox import SteerInputPolicy
from agent_comms.execution.turn_input_source import AcceptedFollowingInput, DeliveredFollowingInput
from agent_comms.execution.turn_watchdog import DEFAULT_MODEL_WAIT, ProgressWatchdog
from agent_comms.nominal.field_codec import InputId, TurnId
from agent_comms.planning.goal_authority import NoGoalAuthority


def tracked_turn(output, terminal):
    turn = object.__new__(TrackedTurnSession)
    turn.output, turn.terminal = output, terminal
    turn.finished = False
    turn.usage, turn.explicit_interrupt = UsageAccount(), False
    turn.watchdog = ProgressWatchdog(DEFAULT_MODEL_WAIT, 1, 1, NativeStartupPolicy())
    turn.watchdog.launching(lambda: 0.0, None)
    return turn


async def test_recovered_native_request_replaces_prior_refusal_terminal():
    turn = tracked_turn(TurnOutput(failure=ModelRequestFailed("provider refusal")),
                        PendingTrackedTerminal())

    event = NativeRetryEnd.from_wire({
        "type": "native_retry_end", "success": True, "attempt": 1
    })
    assert isinstance(event.outcome, SucceededProviderRetry)
    assert event.to_wire() == {
        "type": "native_retry_end", "success": True, "attempt": 1
    }
    await turn.apply_native_event(event)

    assert turn.output.failure == NoTurnFailure()
    assert not turn.finished
    assert turn.output.retry_result == NoRetry()
    assert isinstance(turn.terminal, PendingTrackedTerminal)


@pytest.mark.parametrize("previous", [NoTurnFailure(), ModelRequestFailed("prior refusal")])
async def test_exhausted_native_request_records_required_final_error(previous):
    turn = tracked_turn(TurnOutput(failure=previous), PendingTrackedTerminal())
    event = NativeRetryEnd.from_wire({
        "type": "native_retry_end",
        "success": False,
        "attempt": 3,
        "finalError": "final refusal",
    })

    assert isinstance(event.outcome, FailedProviderRetry)
    assert event.to_wire() == {
        "type": "native_retry_end",
        "success": False,
        "attempt": 3,
        "finalError": "final refusal",
    }
    await turn.apply_native_event(event)

    assert turn.finished
    assert turn.output.declared_failure == ModelRequestFailed("final refusal")
    with pytest.raises(NativePiTerminalFailure) as caught:
        turn.output.raise_if_failed(None, SelectedModel("configured", "model"))
    assert not isinstance(caught.value.failure, RetryableModelRequestFailure)
    message = PiMessage.from_wire({
        "role": "assistant", "content": [], "stopReason": "error",
        "errorMessage": "final refusal",
    })
    [event async for event in message.stop_reason.apply(turn, message)]
    assert turn.output.declared_failure == ModelRequestFailed("final refusal")


def test_failed_native_retry_end_requires_final_error_at_decode():
    with pytest.raises(ValueError):
        NativeRetryEnd.from_wire({
            "type": "native_retry_end", "success": False, "attempt": 3
        })


def following(kind):
    values = dict(keys=(), acceptance=AcceptedTurn(InputId.mint()),
                  goal_permission=TurnGoalPermission(OwnerGoalPermission(NoGoalAuthority())))
    return kind(**values, origins=()) if kind is DeliveredFollowingInput else kind(**values)


@pytest.mark.parametrize("kind", [AcceptedFollowingInput, DeliveredFollowingInput])
def test_following_display_uses_the_first_record_or_the_supplied_text(tmp_path, kind):
    dispositions = InputDispositions(tmp_path)
    source = following(kind)
    assert source.display(dispositions, "fallback") == "fallback"
    key = TurnInputKey(TurnId.mint())
    source = replace(source, keys=(key,))
    assert source.display(dispositions, "fallback") == "fallback"
    dispositions.record(key, seq=None, owner="worker", claim_scope=1,
                        target="worker", text="saved source")
    assert source.display(dispositions, "wrapped input") == "saved source"
    missing = TurnInputKey(TurnId.mint())
    assert replace(source, keys=(missing, key)).display(dispositions, "fallback") == "fallback"


@pytest.mark.parametrize("text", ["", '{"decision":"IGNORE"}', "Background answer"])
def test_delivered_notice_preserves_original_but_real_steering_can_revise(text):
    notice = following(DeliveredFollowingInput)
    steering = following(AcceptedFollowingInput)
    assert notice.when_busy is SteerInputPolicy
    assert steering.when_busy is SteerInputPolicy
    response = notice.continue_response(CompletedTrackedTerminal("Requested answer"), ["Requested answer"])
    response = response.tool_round().append(text)
    assert response.require_response([text]) == "Requested answer"
    response = notice.continue_response(response, [text]).append("Another background answer")
    assert response.require_response(["Another background answer"]) == "Requested answer"
    response = steering.continue_response(response, []).append("Revised requested answer")
    assert response.require_response(["Revised requested answer"]) == "Revised requested answer"


@pytest.mark.parametrize("response,parts", [
    (CompletedTrackedTerminal("Unmatched original"), ["Different streamed text"]),
])
@pytest.mark.parametrize("text", ["", '{"decision":"IGNORE"}', "Background answer"])
def test_notice_cannot_supply_an_unproved_original_answer(response, parts, text):
    response = following(DeliveredFollowingInput).continue_response(response, parts)
    response = response.tool_round().append(text)
    failure = NativeEmptyAnswer if not text else NativePiUnavailable
    with pytest.raises(failure):
        response.require_response([text])
    response = following(AcceptedFollowingInput).continue_response(response, [text])
    response = response.append("Real user requested this answer")
    assert response.require_response(["Real user requested this answer"]) == "Real user requested this answer"


def test_midtool_delivered_message_does_not_erase_pending_selected_answer():
    # Pi starts the steered DM after the bash result and before the only final.
    # The original selected message and the DM share this completed response;
    # the response publisher already links a started same-route DM once.
    pending = PendingTrackedTerminal().tool_round()
    pending = following(DeliveredFollowingInput).continue_response(pending, [])
    with pytest.raises(NativePiUnavailable):
        pending.require_response([])
    completed = pending.append("Shared final answer")
    assert completed.require_response(["Shared final answer"]) == "Shared final answer"


async def test_successful_provider_recovery_does_not_discard_retained_requested_answer():
    turn = tracked_turn(TurnOutput(failure=ModelRequestFailed("503 overloaded")),
                        following(DeliveredFollowingInput).continue_response(
                            CompletedTrackedTerminal("Requested answer"), ["Requested answer"]))
    await turn.apply_native_event(NativeRetryEnd.from_wire({
        "type": "native_retry_end", "success": True, "attempt": 1,
    }))
    assert turn.output.failure == NoTurnFailure()
    turn.terminal = turn.terminal.append("")
    assert turn.terminal.require_response([]) == "Requested answer"
