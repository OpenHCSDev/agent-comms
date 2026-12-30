from agent_comms.installer.model_listing import CatalogModel
"""Consolidated execution behavioral regression suite (15 modules, 55 tests)."""

import subprocess
import sys
import pytest
from agent_comms.execution.acp_extension import decode_updates
from agent_comms.execution.acp_failure import (
    BackendDeliveryFailure,
    FailedNativeTurnOutcome,
    InputFailedUpdate,
    RequestACPFailure,
    RequestFailedUpdate,
    RequestFailure,
)
from agent_comms.execution.controller import NO_CONTROLLER
from agent_comms.execution.runtime_observations import (
    NativeSessionPathObservation,
    ReportedNativeSessionPath,
    UnobservedNativeSessionPath,
)
from agent_comms.execution.session_updates import encode_updates
from agent_comms.execution.text_route_update import TextRouteUpdate
from agent_comms.nominal.field_codec import AcpSessionId
from agent_comms.transport.native_tool_transport import AcpUpdateSink
import json
from abc import abstractmethod
from dataclasses import dataclass
from metaclass_registry.declared_family import DeclaredFamily
from agent_comms.execution.launch_runtime import ImportPath, NoImportPath, SpecifiedImportPath
from agent_comms.execution.native_runtime_input import (
    NativeClaimEpoch,
    RecordedNativeClaim,
    UnrecordedNativeClaim,
)
from agent_comms.execution.selected.triage import (
    AbsentTriageDecisionRecord,
    DecidedTriageRecord,
    IgnoreSelectedTriage,
    TriageDecisionRecord,
)
from python_introspect.nominal.field_codec import (
    Argument,
    FieldCodec,
    JsonShapeFamily,
    JsonShapeMember,
    MalformedRecord,
    SingleFieldValue,
)
from agent_comms.nominal.field_codec import StatusExclude
from agent_comms.execution.launch_root import LaunchRoot
import asyncio
from contextlib import closing
import sqlite3
import time
from dataclasses import replace
from pathlib import Path
from agent_comms.execution.acp import CommsAgent
from agent_comms.comms import Comms, wire
from agent_comms.coordination.database import CoordinationStore
from agent_comms.execution.drain_failures import drain_failures
from agent_comms.installer.native_package import VerifiedNativePackage
from agent_comms.nominal.field_codec import AcpSessionId, TurnId
from agent_comms.registry.activity import (
    NativeInputDrainDiagnostic,
    StoppedDrainDiagnostic,
    UnavailableDrainDiagnostic,
)
from agent_comms.team.standing import InboxUnavailable, UnitDeaf
from native_backend_fixture import wait_for as until
from test_acp_private_nk_delivery import _private_comms, _session
from test_coordinated_runtime import tmp_path as private_root_fixture
from asked_person_fixture import run_permission_question
from agent_comms.execution.owner_protocol import OwnerLine, OwnerQuestion
from agent_comms.execution.questions import PermissionQuestion
from agent_comms.execution.pi_wire import LiveStatusClaim, McpLiveAcknowledgement
from python_introspect.nominal.field_codec import FieldCodec
from agent_comms.transport.runtime_server import SocketClient
from dataclasses import dataclass, replace
from typing import Literal
from agent_comms.cli_verbs.new import NewThreadCliCommand
from agent_comms.cli_verbs.target_fields import TargetField
from agent_comms.execution.config_option import CatalogOffer
from agent_comms.execution.config_options import ConfigOptions, ModelConfigOption
from agent_comms.execution.native_arguments import NativeArguments
from agent_comms.execution.runtime_observations import AgentInfo
from agent_comms.installer.harness_install import InstalledHarness
from agent_comms.installer.model_listing import CatalogChoice
from agent_comms.projects.checkouts import Checkout
from agent_comms.comms import ThreadConfiguration
from agent_comms.registry.thread_model import (
    CliInboxSelection,
    DeclaredModel,
    ThreadModel,
)
from agent_comms.registry.threads import ModelChoice, NativeThread
from conftest import installed_comms
import os
from agent_comms.execution.channel_coding_tools import CodingToolSocket
from agent_comms.execution.pi_events import ToolExecutionEnd, ToolExecutionStart
from agent_comms.execution.pi_payloads import (
    AssistantMessage,
    ReportedFlag,
    ReportedParts,
)
from agent_comms.execution.provider_records import (
    ReportedText,
    ToolCallContent,
)
from agent_comms.transport.native_tool_call import ArgumentRefusal
from agent_comms.transport.native_tools import NativeToolDeclaration
from agent_comms.transport.tool_declaration import SelectedToolDenied
from coding_owner_fixture import OwnerDouble, TurnDouble
from agent_comms.coordination.errors import IdentityConflict
from agent_comms.execution.native_arguments import (
    InheritedArguments,
    NamedOption,
    NativeArguments,
    OneShotArgument,
    OptionArgument,
    ProviderArgument,
    SelectedModel,
    ValueArgument,
)
from agent_comms.execution.pi_vocabulary import (
    HighThinkingLevel,
    NoThinkingOverride,
    OffThinkingLevel,
)
from agent_comms.registry.thread_model import (
    DeclaredModel,
    ThreadModel,
    UndeclaredModel,
)
from agent_comms.execution.native_failures import NativePiUnavailable
from agent_comms.execution.native_pi import NativeEmptyAnswer
from agent_comms.execution.tracked_turn import (
    PendingTrackedTerminal,
    UnansweredNotifiedTrackedTerminal,
)
from agent_comms.execution.native_evidence_read import (
    PrivateEvidenceRead,
    VerifiedNativeEvidencePrefix,
)
from agent_comms.storage.file_observation import FileRevision
from test_native_pi import _evidence
from agent_comms.execution.native_entries import NativeEntry
from agent_comms.execution.pi_wire import PiOmitted
from agent_comms.execution.provider_records import ReportedText, TextContent, UnknownContent
from agent_comms.execution.native_entries import NativeEvidenceScope
from native_proof_cases import write_proof_rows
from test_native_pi import INPUT_ID, _evidence
import shlex
from agent_comms.comms import wire
from agent_comms.execution.fresh_private_session import create_fresh_private_session
from agent_comms.execution.launch_runtime import LaunchRuntime
from agent_comms.execution.native_session_files import ForkedSession
from agent_comms.execution.pi_native_backend import PiNativeBackend
from agent_comms.execution.session_file import RegistrySessionLocation
from agent_comms.registry.threads import NativeThread
from agent_comms.execution import pi_events
from agent_comms.execution.native_arguments import SelectedModel
from agent_comms.execution.turn_failure import (
    ModelRequestFailed,
    NativePiTerminalFailure,
    ProviderRetryExhausted,
)
from agent_comms.execution.backend import TurnOutput
from agent_comms.execution.native_attestation import ObservedAttestation
from agent_comms.execution.native_session_reopen import NativeSessionIdentity, PiSessionId
from agent_comms.execution.pi_payloads import StateData
from agent_comms.execution.pi_rpc import PiRpcChannel
from agent_comms.execution.provider_records import ReportedText


# --- test_fact_publication.py ---

class Destination(AcpUpdateSink):
    def __init__(self, accepted):
        self.accepted = accepted
        self.updates = []

    async def publish_update(self, *, session_id, update):
        self.updates.append((session_id, update))
        return self.accepted


@pytest.mark.asyncio
@pytest.mark.parametrize("accepted", [False, True])
@pytest.mark.parametrize("text", [None, "", "original input"])
async def test_failed_turn_keeps_fact_order_and_destination_result(accepted, text):
    destination = Destination(accepted)
    failure = RequestACPFailure(-32603, "original failure")
    original = FailedNativeTurnOutcome(RequestFailure(failure, False), failed_input_text=text)
    result = await original.publish(destination, "session")
    assert result.request.notification_published is accepted
    assert not original.request.notification_published
    [(session, update)] = destination.updates
    assert session == "session"
    expected = (TextRouteUpdate(), RequestFailedUpdate(failure, original.source))
    if text:
        expected += (InputFailedUpdate(text, failure),)
    assert decode_updates(update.field_meta) == expected
    assert update.model_dump(mode="json", by_alias=True, exclude_none=True) == {
        "sessionUpdate": "agent_message_chunk",
        "content": {"type": "text", "text": ""},
        "_meta": encode_updates(*expected),
    }


@pytest.mark.asyncio
async def test_already_encoded_metadata_is_published_without_reencoding():
    destination = Destination(True)
    metadata = {"futureExtension": {"value": [1, "two", None]}}
    assert await destination.publish_metadata(
        session_id=AcpSessionId("session"), metadata=metadata,
    )
    [(_, update)] = destination.updates
    assert update.field_meta == metadata


@pytest.mark.asyncio
async def test_no_controller_still_validates_before_declining_publication():
    assert not await NO_CONTROLLER.publish_facts(
        TextRouteUpdate(), session_id=AcpSessionId("session"),
    )
    invalid = InputFailedUpdate(7, BackendDeliveryFailure("failure"))
    with pytest.raises(TypeError, match="str"):
        await NO_CONTROLLER.publish_facts(invalid, session_id=AcpSessionId("session"))


def test_headless_fact_encoding_and_publication_do_not_load_acp():
    result = subprocess.run([sys.executable, "-c", """
import asyncio
import sys
from agent_comms.execution.controller import NO_CONTROLLER
from agent_comms.nominal.field_codec import AcpSessionId
from agent_comms.execution.text_route_update import TextRouteUpdate; from agent_comms.execution.session_updates import encode_updates
assert encode_updates(TextRouteUpdate())['agentComms']
assert asyncio.run(NO_CONTROLLER.publish_facts(
    TextRouteUpdate(), session_id=AcpSessionId('headless'))) is False
assert 'acp.schema' not in sys.modules
"""], capture_output=True, text=True, timeout=20)
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize("source, expected_type, attached", [
    (None, UnobservedNativeSessionPath, ()),
    ("", ReportedNativeSessionPath, ()),
    ("/observed/native.jsonl", ReportedNativeSessionPath, ("/observed/native.jsonl",)),
])
async def test_native_path_observation_preserves_presence_and_attachment(source, expected_type, attached):
    report = NativeSessionPathObservation.from_native(source)
    assert type(report) is expected_type
    observed = []

    async def attach(path):
        observed.append(path)

    await report.attach(attach)
    assert tuple(observed) == attached


# --- test_json_shape_field_codec.py ---

class ExternalValue(DeclaredFamily, JsonShapeFamily, affix="Value"):
    @abstractmethod
    def render(self): ...


@dataclass(frozen=True)
class ObjectValue(JsonShapeMember, ExternalValue):
    value: dict[str, ExternalValue]

    def render(self):
        return tuple(item.render() for item in self.value.values())


@dataclass(frozen=True)
class ArrayValue(JsonShapeMember, ExternalValue):
    value: tuple[ExternalValue, ...]

    def render(self):
        return tuple(item.render() for item in self.value)


@dataclass(frozen=True)
class TextValue(JsonShapeMember, ExternalValue):
    value: str

    def render(self):
        return self.value


@dataclass(frozen=True)
class IntegerValue(JsonShapeMember, ExternalValue):
    value: int

    def render(self):
        return str(self.value)


@dataclass(frozen=True)
class BooleanValue(JsonShapeMember, ExternalValue):
    value: bool

    def render(self):
        return str(self.value)


@dataclass(frozen=True)
class NullValue(JsonShapeMember, ExternalValue):
    value: None

    def render(self):
        return ""


def test_external_shape_family_uses_one_codec_for_children_and_new_cases():
    raw = {"details": ["failure", {"code": 400}, False, None]}
    value = FieldCodec.decode(ExternalValue, raw)
    assert isinstance(value, ObjectValue)
    assert isinstance(value.value["details"], ArrayValue)
    assert isinstance(value.value["details"].value[1].value["code"], IntegerValue)
    assert isinstance(value.value["details"].value[2], BooleanValue)
    assert isinstance(value.value["details"].value[3], NullValue)
    assert value.render() == (("failure", ("400",), "False", ""),)
    assert value.to_wire() == raw
    assert json.loads(json.dumps(value.to_wire())) == raw
    assert FieldCodec.encode(value) == raw
    assert FieldCodec.project(value, StatusExclude) == raw
    assert ExternalValue.member_named("text") is TextValue
    assert FieldCodec.decode(type[ExternalValue], "text") is TextValue
    for invalid in (object(), {1: "bad key"}, float("nan")):
        with pytest.raises((TypeError, ValueError)):
            FieldCodec.decode(ExternalValue, invalid)

    @dataclass(frozen=True)
    class FloatValue(JsonShapeMember, ExternalValue):
        value: float

        def render(self):
            return str(self.value)

    assert FieldCodec.decode(ExternalValue, 1.5) == FloatValue(1.5)
    assert FieldCodec.encode(FloatValue(1.5)) == 1.5
    with pytest.raises(ValueError):
        FieldCodec.decode(ExternalValue, float("nan"))


def test_one_field_encoding_preserves_distinct_cli_argument_contracts():
    @dataclass(frozen=True)
    class ScalarArgument(SingleFieldValue):
        value: int

    assert ScalarArgument(5).to_wire() == 5
    assert ScalarArgument.from_wire(5) == ScalarArgument(5)
    argument = Argument(flags=("--x",))
    assert ScalarArgument.argument_options(argument) == {"type": int}
    assert ExternalValue.argument_options(argument) == {}
    assert ImportPath.argument_options(argument) == {}
    assert NativeClaimEpoch.argument_options(argument) == {}


def test_semantic_members_stay_out_of_shape_selection():
    class Meaning(DeclaredFamily, JsonShapeFamily, affix="Meaning"):
        pass

    @dataclass(frozen=True)
    class DecodedMeaning(Meaning):
        value: str

    @dataclass(frozen=True)
    class TextMeaning(JsonShapeMember, Meaning):
        value: str

        @classmethod
        def from_json_value(cls, value):
            return DecodedMeaning(value)

    assert FieldCodec.decode(Meaning, "typed") == DecodedMeaning("typed")
    assert FieldCodec.encode(DecodedMeaning("typed")) == "typed"


@pytest.mark.parametrize(("family", "wire", "expected", "refused"), [
    (NativeClaimEpoch, None, UnrecordedNativeClaim(), "5"),
    (NativeClaimEpoch, 5, RecordedNativeClaim(5), "5"),
    (TriageDecisionRecord, None, AbsentTriageDecisionRecord(), 1),
    (TriageDecisionRecord, "ignore", DecidedTriageRecord(IgnoreSelectedTriage), "IGNORE"),
    (ImportPath, None, NoImportPath(), 1),
    (ImportPath, "/opt/lib", SpecifiedImportPath("/opt/lib"), 1),
])
def test_shape_family_decodes_each_member_and_refuses_an_unowned_type(family, wire, expected, refused):
    assert FieldCodec.decode(family, wire) == expected
    assert expected.to_wire() == wire
    with pytest.raises(MalformedRecord):
        FieldCodec.decode(family, refused)


@pytest.mark.parametrize("annotations", [
    {"value": str}, {"value": int, "other": int}, {"value": complex},
])
def test_bad_shape_declaration_fails_when_the_member_is_defined(annotations):
    class Meaning(DeclaredFamily, JsonShapeFamily, affix="BadMeaning"):
        pass

    @dataclass(frozen=True)
    class TextMeaning(JsonShapeMember, Meaning):
        value: str

    with pytest.raises(TypeError):
        type("BadMember", (JsonShapeMember, Meaning), {"__annotations__": annotations})


# --- test_launch_root_argument_scope.py ---

def test_a_child_command_flag_does_not_select_the_parents_root(tmp_path):
    """A `--` ends this process's options; a child's --comms-root belongs to the child.

    Reading it here selected the child's root for this process, which then failed
    with an unrelated thread-registration error instead of naming the real mistake.
    """
    mine, child = tmp_path / "mine", tmp_path / "child"
    mine.mkdir()
    child.mkdir()
    published = LaunchRoot.from_path(mine)
    arguments = ["--", "prog", "--comms-root", str(child)]

    root = LaunchRoot.startup(arguments, lambda: published)

    assert root.path == mine.absolute()
    assert arguments == ["--", "prog", "--comms-root", str(child)], (
        "the child's own arguments are left exactly as written"
    )


def test_this_processes_own_root_flag_is_still_read_and_removed(tmp_path):
    mine = tmp_path / "mine"
    mine.mkdir()
    arguments = ["--comms-root", str(mine), "--thread", "reader"]

    root = LaunchRoot.startup(arguments, lambda: LaunchRoot.from_path(tmp_path / "wrong"))

    assert root.path == mine.absolute()
    assert arguments == ["--thread", "reader"]


def test_a_root_path_holding_a_placeholder_is_refused(tmp_path, monkeypatch):
    """`--root {root}` from a checkout must not initialise a bus beside it.

    On 2026-11-05 a literal `{root}/` appeared at a checkout root carrying a full
    bus (bus_message, bus_addressed, bus_claimed) because Path("{root}").absolute()
    accepted the template as a destination; a checkpoint then adopted it."""
    import pytest

    monkeypatch.chdir(tmp_path)
    with pytest.raises(ValueError, match="placeholder"):
        LaunchRoot.from_path("{root}")
    assert not (tmp_path / "{root}").exists()


# --- test_live_drain_failure.py ---

tmp_path = private_root_fixture


@pytest.fixture
async def owned_session(
    tmp_path: Path, native_runtime_package: VerifiedNativePackage,
) -> tuple[Comms, CommsAgent, AcpSessionId]:
    """A published native session with its real package and allocated drain owner."""
    comms, agent, _, session_id = _session(tmp_path)
    agent.inputs.acquire_owner(
        session_id, agent.inputs.configuration,
        comms.registry.snapshot().owner_identity("beta"),
    )
    return comms, agent, session_id


def owner_view(comms):
    return next(
        view for view in wire(comms.root).views.thread_views() if view.thread.name == "beta"
    )


@pytest.mark.parametrize("broken", ["missing", "drifted"])
async def test_live_drain_schema_failure_visible_until_real_recovery(tmp_path, broken, owned_session):
    comms, agent, *_ = owned_session
    path = comms.root / "coordination.sqlite3"
    saved = tmp_path / "current-schema.sqlite3"
    CoordinationStore.copy_file(path, saved)
    if broken == "missing":
        path.unlink()
        with closing(sqlite3.connect(path)):
            pass
    else:
        with closing(sqlite3.connect(path)) as db:
            db.execute("DROP TABLE participants")
    with closing(sqlite3.connect(path)) as db:
        broken_schema = db.execute("SELECT name, sql FROM sqlite_master ORDER BY name").fetchall()
    try:
        agent.inputs.ensure_live_drain(AcpSessionId("beta"))
        await until(lambda: agent.inputs.state(AcpSessionId("beta")).observation_watcher is not None)
        await until(
            lambda: owner_view(comms).activity.readiness.source_diagnostic().holds_event_current()
        )
        failed = owner_view(comms)
        diagnostic = failed.activity.readiness.source_diagnostic()
        assert isinstance(diagnostic, UnavailableDrainDiagnostic)
        assert failed.presentation.status.details == (diagnostic.summary,)
        assert not failed.presentation.status.is_working()
        documents = list((comms.root / "diagnostics").glob("drain-*.json"))
        assert documents
        encoded_diagnostics = [
            json.loads(document.read_text())["drain"] for document in documents
        ]
        assert all("recorded_at" not in encoded for encoded in encoded_diagnostics)
        assert all(encoded["kind"] == "unavailable_drain" for encoded in encoded_diagnostics)
        # Without a real dependency change, failure neither retries nor repairs the schema.
        observed = comms.agents.activity.current("beta", active=True)
        await asyncio.sleep(1.3)
        assert comms.agents.activity.current("beta", active=True) == observed
        with closing(sqlite3.connect(path)) as db:
            assert db.execute("SELECT name, sql FROM sqlite_master ORDER BY name").fetchall() == broken_schema
        # Age and an unrelated turn may not turn this persistent failure into Ready.
        comms.agents.activity.emit(
            replace(failed.activity.source_event(), timestamp=time.time() - 1000)
        )
        assert owner_view(comms).presentation.status.details == (diagnostic.summary,)
        lease = comms.agents.begin_turn(
            "beta", TurnId('8cd49e85997e272cc5c54e3ea84e658d')
        ).turn_lease
        comms.agents.finish_turn(lease)
        assert owner_view(comms).presentation.status.details == (diagnostic.summary,)
        # An explicit operator restores the actual current schema; readers do no repair.
        CoordinationStore.copy_file(saved, path)
        CoordinationStore.publish_change(path)
        await until(
            lambda: not owner_view(comms).activity.readiness.source_diagnostic().holds_event_current()
        )
        assert not owner_view(comms).presentation.status.details
        recovered = comms.agents.activity.current("beta", active=True)
        await asyncio.sleep(1.3)
        assert comms.agents.activity.current("beta", active=True) == recovered
    finally:
        await agent.shutdown()


async def test_successful_drain_clears_failure_during_active_turn(tmp_path, owned_session):
    comms, agent, *_ = owned_session
    owner = comms.registry.snapshot().owner_identity("beta")

    with pytest.raises(OSError):
        async with drain_failures(comms, "beta", owner):
            raise OSError("past drain failed")
    lease = comms.agents.begin_turn("beta", TurnId('028a74a690b644b1557f0f9b70b9d9a2')).turn_lease
    try:
        async with drain_failures(comms, "beta", owner):
            await agent.inputs.drain_inbox(AcpSessionId("beta"))
        current = owner_view(comms)
        assert not current.activity.readiness.source_diagnostic().holds_event_current()
        assert current.thread.executing
        assert current.presentation.status.is_working()
        assert not current.presentation.status.details
        activity = comms.agents.activity.current("beta", active=True)
        async with drain_failures(comms, "beta", owner):
            await agent.inputs.drain_inbox(AcpSessionId("beta"))
        assert comms.agents.activity.current("beta", active=True) == activity
    finally:
        comms.agents.finish_turn(lease)
        await agent.shutdown()


@pytest.mark.parametrize("kind", [
    UnavailableDrainDiagnostic, StoppedDrainDiagnostic, NativeInputDrainDiagnostic,
])
async def test_restarted_observer_recovers_retained_diagnostic(tmp_path, kind, owned_session):
    comms, agent, *_ = owned_session
    owner = comms.registry.snapshot().owner_identity("beta")
    # A different producer recorded this before the observer existed. There is
    # no process-local failure state for the new observer to inherit.
    comms.agents.set_drain_diagnostic(
        "beta", owner, kind(owner, "OSError", "previous observation failed", recorded_at=1.0),
    )
    assert owner_view(comms).activity.readiness.source_diagnostic().holds_event_current()
    try:
        agent.inputs.ensure_live_drain(AcpSessionId("beta"))
        await until(lambda: not owner_view(comms).activity.readiness.source_diagnostic().holds_event_current())
        assert not owner_view(comms).presentation.status.details
        await agent.inputs.state(AcpSessionId("beta")).observer.stop()
        # A new consumer gets its first read even while the shared root is idle.
        agent.inputs.ensure_live_drain(AcpSessionId("beta"))
        await until(lambda: agent.inputs.state(AcpSessionId("beta")).observation_watcher is not None)
        await until(lambda: agent.inputs._quiescent(AcpSessionId("beta")))
    finally:
        await agent.shutdown()


async def test_settled_observer_recovers_another_path_failure(tmp_path, owned_session):
    comms, agent, *_ = owned_session
    owner = comms.registry.snapshot().owner_identity("beta")
    try:
        agent.inputs.ensure_live_drain(AcpSessionId("beta"))
        await until(lambda: agent.inputs._quiescent(AcpSessionId("beta")))
        diagnostic = UnavailableDrainDiagnostic(
            owner, "OSError", "selected wake failed", recorded_at=1.0,
        )
        comms.agents.set_drain_diagnostic("beta", owner, diagnostic)
        assert owner_view(comms).activity.readiness.source_diagnostic() == diagnostic
        # This is the existing failed-wake notification. Unchanged input stores
        # must not make a settled observer skip the actual recovery read.
        agent.inputs.wake_observer(AcpSessionId("beta"))
        await until(lambda: not owner_view(comms).activity.readiness.source_diagnostic().holds_event_current())
        assert not owner_view(comms).presentation.status.details
    finally:
        await agent.shutdown()


@pytest.mark.parametrize("recurs", [False, True])
async def test_successful_earlier_drain_preserves_newer_error(tmp_path, recurs, owned_session):
    comms, agent, *_ = owned_session
    owner = comms.registry.snapshot().owner_identity("beta")
    first = UnavailableDrainDiagnostic(owner, "OSError", "first failure", recorded_at=1.0)
    comms.agents.set_drain_diagnostic("beta", owner, first)

    try:
        async with drain_failures(comms, "beta", owner):
            await agent.inputs.drain_inbox(AcpSessionId("beta"))
            newer = replace(first, reason="different failure", recorded_at=2.0)
            comms.agents.set_drain_diagnostic("beta", owner, newer)
            if recurs:
                # Equality deduplicates repeated retries, but A->B->A is a new
                # observation even when its ordinary diagnostic fields match A.
                newer = replace(first, recorded_at=3.0)
                comms.agents.set_drain_diagnostic("beta", owner, newer)
        retained = owner_view(comms).activity.readiness.source_diagnostic()
        assert retained == newer
        assert retained.recorded_at == newer.recorded_at
        async with drain_failures(comms, "beta", owner):
            await agent.inputs.drain_inbox(AcpSessionId("beta"))
        assert not owner_view(comms).activity.readiness.source_diagnostic().holds_event_current()
    finally:
        await agent.shutdown()


async def test_predecessor_success_cannot_clear_replacement_owner_failure(tmp_path, owned_session):
    comms, agent, *_ = owned_session
    owner = comms.registry.snapshot().owner_identity("beta")
    first = UnavailableDrainDiagnostic(owner, "OSError", "first failure", recorded_at=1.0)
    comms.agents.set_drain_diagnostic("beta", owner, first)

    try:
        async with drain_failures(comms, "beta", owner):
            await agent.inputs.drain_inbox(AcpSessionId("beta"))
            comms.registry.register(comms.registry.require("beta"), new_owner=True)
            successor = comms.registry.snapshot().owner_identity("beta")
            assert successor != owner
            newer = replace(first, owner=successor, recorded_at=2.0)
            comms.agents.set_drain_diagnostic("beta", successor, newer)
        assert owner_view(comms).activity.readiness.source_diagnostic() == newer
    finally:
        await agent.shutdown()


async def test_cancelled_drain_keeps_original_failure(tmp_path, owned_session):
    comms, agent, *_ = owned_session
    owner = comms.registry.snapshot().owner_identity("beta")
    first = UnavailableDrainDiagnostic(owner, "OSError", "first failure", recorded_at=1.0)
    comms.agents.set_drain_diagnostic("beta", owner, first)
    activity = comms.agents.activity.current("beta", active=True)

    try:
        with pytest.raises(asyncio.CancelledError):
            async with drain_failures(comms, "beta", owner):
                raise asyncio.CancelledError()
        assert comms.agents.activity.current("beta", active=True) == activity
        assert owner_view(comms).activity.readiness.source_diagnostic() == first
    finally:
        await agent.shutdown()


@pytest.mark.parametrize("kind, deaf", [
    (UnavailableDrainDiagnostic, True), (StoppedDrainDiagnostic, True),
    (NativeInputDrainDiagnostic, False),
])
def test_deaf_teammate_is_dated_by_the_drain_that_cannot_read_its_inbox(
    tmp_path, monkeypatch, kind, deaf,
):

    comms, _ = _private_comms(tmp_path)
    owner = comms.registry.snapshot().owner_identity("beta")
    assert UnitDeaf.violations(comms) == ()
    diagnostic = kind(owner, "OSError", "inbox read failed", recorded_at=100.0)
    comms.agents.set_drain_diagnostic("beta", owner, diagnostic)
    monkeypatch.setattr(time, "time", lambda: 100.0 + InboxUnavailable.seconds - 1)
    assert UnitDeaf.violations(comms) == ()
    monkeypatch.setattr(time, "time", lambda: 100.0 + InboxUnavailable.seconds + 1)
    found = UnitDeaf.violations(comms)
    beta = comms.registry.require("beta").incarnation.require_recorded()
    assert found == ((UnitDeaf(100.0 + InboxUnavailable.seconds, beta),) if deaf else ())
    if deaf:
        assert found[0].broke_after(100.0)


# --- test_mcp_relay.py ---

def test_live_receipt_rejects_stale_input_malformed_and_ambiguous_claims():
    input_id = "a" * 32
    valid = {
        "version": 1,
        "source": "pi-mcp-client",
        "inputId": input_id,
        "state": "running",
        "lifetime": "turn",
        "servers": [
            {
                "id": "one",
                "scope": "user",
                "state": "ready",
                "calls": "confirm",
                "tools": 1,
                "resources": 0,
                "prompts": 0,
            }
        ],
    }

    assert McpLiveAcknowledgement.from_status(
        LiveStatusClaim.from_optional(json.dumps(valid)), input_id
    ) == FieldCodec.decode(
        McpLiveAcknowledgement,
        valid,
    )
    assert McpLiveAcknowledgement.from_status(
        LiveStatusClaim.from_optional(json.dumps(valid)), "b" * 32
    ) is None
    assert (
        McpLiveAcknowledgement.from_status(
            LiveStatusClaim.from_optional(
                json.dumps(valid).replace('"version": 1', '"version": 1, "version": 1')
            ),
            input_id,
        )
        is None
    )
    valid["servers"][0]["calls"] = "automatic"
    valid["servers"][0]["state"] = "denied"
    assert McpLiveAcknowledgement.from_status(
        LiveStatusClaim.from_optional(json.dumps(valid)), input_id
    ) is None
    valid["servers"][0]["calls"] = "unavailable"
    valid["servers"][0]["id"] = "\x1b[2J"
    assert McpLiveAcknowledgement.from_status(
        LiveStatusClaim.from_optional(json.dumps(valid)), input_id
    ) is None


async def test_explicit_owner_cancellation_is_not_swallowed_by_socket_permission():
    attached = asyncio.get_running_loop().create_future()
    server = await asyncio.start_server(lambda reader, writer: attached.set_result(writer), "127.0.0.1", 0)
    reader, writer = await asyncio.open_connection(*server.sockets[0].getsockname())
    server_writer = await attached
    subscriber = SocketClient(server_writer)
    try:
        pending = asyncio.create_task(subscriber.put(run_permission_question()))
        for _ in range(10):
            if subscriber.pending:
                break
            await asyncio.sleep(0)
        assert subscriber.pending
        pending.cancel()  # Cancellation can precede the socket handoff's yield.
        with pytest.raises(asyncio.CancelledError):
            await pending
        assert not subscriber.pending
        assert isinstance(OwnerLine.read(await reader.readline()), OwnerQuestion)
    finally:
        writer.close(); server_writer.close()
        await writer.wait_closed(); await server_writer.wait_closed()
        server.close(); await server.wait_closed()


# --- test_model_one_answer.py ---

@pytest.mark.parametrize('wire,arguments', [
    ('test/one', ('--provider', 'test', '--model', 'one')),
    (None, ()),
])
def test_saved_models_and_requests_share_catalog_arguments_without_changing_wire(wire, arguments, tmp_path, monkeypatch):

    for family in (ThreadModel, ModelChoice):
        model = FieldCodec.decode(family, wire)
        assert model.otherwise(None) == wire
        assert model.native(NativeArguments(())).argv == arguments
        assert FieldCodec.encode(model) == wire

    offered = CatalogChoice(name='One', value='test/one')

    async def discovered(option, selection):
        return CatalogOffer((offered,))

    monkeypatch.setattr(ModelConfigOption, 'field_offer', discovered)
    comms = installed_comms(tmp_path / 'wire')
    command = NewThreadCliCommand(name='', project=Checkout(tmp_path),
                                model=FieldCodec.decode(ThreadModel, wire))
    parameter = next(item for item in command.editable_fields if item.name == 'model')
    prepared = asyncio.run(parameter.prepare(comms.configuration_catalogs, command))
    assert offered in prepared.options
    assert prepared.choice_value(prepared.editor_default) == wire
    editor_value = prepared.editor_value(offered.value)
    assert (offered.name, editor_value) in prepared.choices
    assert prepared.plan.editor_payload(editor_value) == offered.value
    assert FieldCodec.decode(ThreadModel, prepared.plan.editor_payload(editor_value)) == DeclaredModel(offered.value)
    transported = FieldCodec.decode(CatalogOffer, FieldCodec.encode(prepared.offer))
    received = replace(parameter, offer=transported)
    assert received.options == prepared.options
    assert received.choices == prepared.choices

    @dataclass
    class FiniteChoice:
        value: Literal['one', 'two'] = 'one'

    plan, = FieldCodec.field_plans(FiniteChoice)
    finite = asyncio.run(TargetField.of(plan, 'one').prepare(comms.configuration_catalogs, command))
    assert tuple(label for label, value in finite.choices) == ('one', 'two')
    for choice in finite.options:
        encoded = finite.editor_value(choice.value)
        assert finite.choice_value(encoded) == choice.value
        assert finite.plan.editor_payload(encoded) in ('one', 'two')


def test_keep_request_preserves_the_existing_model_and_chosen_request_replaces_it(tmp_path):

    thread = NativeThread('worker', frozenset(), Checkout(tmp_path), model=DeclaredModel('test/one'))
    assert FieldCodec.decode(ModelChoice, None).configured(thread) is thread
    updated = FieldCodec.decode(ModelChoice, 'test/two').configured(thread)
    assert updated.model == DeclaredModel('test/two')
    assert thread.model == DeclaredModel('test/one')


def test_serving_root_reuses_catalog_across_read_loops_and_authentication_invalidates_it(tmp_path, monkeypatch):
    import asyncio

    monkeypatch.setattr(InstalledHarness, "installed", classmethod(lambda cls: False))
    comms = installed_comms(tmp_path / "wire")
    project = Checkout(tmp_path)
    selection, = NewThreadCliCommand.project_bindings(comms, project)
    discoveries = []
    fail_next = False

    async def discovered(options, worktree):
        nonlocal fail_next
        discoveries.append(worktree)
        if fail_next:
            fail_next = False
            raise RuntimeError("Discovery interrupted")
        return [CatalogModel(name="One", value="test/one")]

    monkeypatch.setattr(ConfigOptions, "native_choices", discovered)
    listed = [CatalogChoice(name="One", value="test/one", description=None),
              CatalogChoice(name=CliInboxSelection.choice_label, value=CliInboxSelection.wire_value,
                            description=CliInboxSelection.choice_description)]

    def read_catalog():
        return comms.configuration_catalogs.catalog_for(ModelConfigOption)

    first = read_catalog()
    assert asyncio.run(first.choices(selection)) == listed
    assert read_catalog() is first
    assert asyncio.run(read_catalog().choices(selection)) == listed
    assert discoveries == [project.path]
    auth_file = first.owner.launch.configuration.auth_file
    assert auth_file.is_relative_to(tmp_path), "The control may only change its private credentials file"
    auth_file.parent.mkdir(parents=True, exist_ok=True)
    auth_file.write_text("{}")
    assert asyncio.run(read_catalog().choices(selection)) == listed
    assert discoveries == [project.path, project.path]
    fail_next = True
    auth_file.write_text('{"providers": {}}')
    with pytest.raises(RuntimeError, match="Discovery interrupted"):
        asyncio.run(read_catalog().choices(selection))
    assert asyncio.run(read_catalog().choices(selection)) == listed
    assert discoveries == [project.path] * 4


@pytest.mark.asyncio
async def test_menu_reports_the_model_the_runtime_runs(tmp_path, monkeypatch):
    # This declared model catalogue avoids SDK/model discovery; no model runs.
    monkeypatch.setenv("AGENT_COMMS_AGENT_MODELS", "test/one,test/two")
    comms = installed_comms(tmp_path / "w")
    owner = CommsAgent(comms, auto_wake=False)
    try:
        project = tmp_path / "alpha"
        project.mkdir()
        name = owner.sessions.declare_thread(str(project)).name
        reported = AgentInfo(model=DeclaredModel("test/two"))
        comms.agents.observe_runtime_info(name, reported)
        config = owner.sessions.config
        selection = comms.threads.running_selection(name)
        menu = await config.describe(owner.inputs.configuration.catalog_for(ModelConfigOption), selection)
        coordination = ThreadConfiguration(
            comms.root, comms.registry, comms.threads, comms.agents,
        ).answer(name)
        assert comms.registry.require(name).model.otherwise(None) is None
        assert menu.current_value == coordination.model == "test/two"
    finally:
        await owner.shutdown()


@pytest.mark.asyncio
async def test_menu_offers_the_catalog_when_the_running_model_left_it(tmp_path, monkeypatch):
    # The host's CLIs would add their models to the menu; this test has none.
    monkeypatch.setattr(InstalledHarness, "installed", classmethod(lambda cls: False))
    monkeypatch.setenv("AGENT_COMMS_AGENT_MODELS", "test/one,test/two")
    comms = installed_comms(tmp_path / "w")
    owner = CommsAgent(comms, auto_wake=False)
    try:
        project = tmp_path / "alpha"
        project.mkdir()
        name = owner.sessions.declare_thread(str(project)).name
        comms.agents.observe_runtime_info(
            name, AgentInfo(model=DeclaredModel("gone/model")))
        menu = await owner.sessions.config.describe(
            owner.inputs.configuration.catalog_for(ModelConfigOption),
            comms.threads.running_selection(name),
        )
        assert menu.current_value == "gone/model"
        assert [(choice.name, choice.value) for choice in menu.options] == [
            ("gone/model (unavailable)", "gone/model"),
            ("test/one", "test/one"),
            ("test/two", "test/two"),
            (CliInboxSelection.choice_label, CliInboxSelection.wire_value),
        ]
    finally:
        await owner.shutdown()


# --- test_native_argument_refusal.py ---

@pytest.mark.parametrize("name, arguments, encoded", [
    ("bash", {"command": "pwd", "timeout": None}, {"command": "pwd"}),
    ("read", {"path": "x", "offset": None, "limit": None}, {"path": "x"}),
])
def test_pi_optional_nulls_are_omitted_by_the_existing_codec(name, arguments, encoded):
    call = NativeToolDeclaration.decode("optional-null", name, arguments)
    assert call.allowed_claim() is None
    assert call.arguments == encoded


@pytest.mark.parametrize("request_first", [False, True])
async def test_refused_arguments_complete_without_an_owner_callback(
        tmp_path, request_first, tool_listener, undealt_gate):
    class Owner(OwnerDouble):
        async def allow(self, round_number, call):
            raise AssertionError("invalid arguments must never acquire authority")

    socket = CodingToolSocket(tool_listener(tmp_path, "a" * 64), Owner(), undealt_gate, pid=os.getpid())
    socket.turn = TurnDouble.at(tmp_path)
    args = {"command": False}
    raw = (json.dumps({"token": socket.listener.token, "call_id": "bad", "name": "bash",
                       "arguments": {"command": "false"}}) + "\n").encode()
    pending = asyncio.create_task(socket.handle_request(raw)) if request_first else None
    if request_first:
        await asyncio.sleep(0)
    socket.announce(AssistantMessage(content=ReportedParts((
        ToolCallContent(id="bad", name="bash", arguments=args),
    ))))
    socket.tool_started(ToolExecutionStart(tool_call_id=ReportedText("bad"), tool_name=ReportedText("bash"), args=args))
    with pytest.raises(SelectedToolDenied) as denied:
        await (pending if pending is not None else socket.handle_request(raw))
    assert "received bool" in socket.failure_response(denied.value)["error"]
    assert isinstance(socket.calls.require(0, "bad").progress.claim_scope, ArgumentRefusal)
    socket.tool_finished(ToolExecutionEnd(
        tool_call_id=ReportedText("bad"), tool_name=ReportedText("bash"), is_error=ReportedFlag(True)
    ), "b" * 32)
    socket.assert_complete()
    assert not (tmp_path / "coordination.sqlite3").exists()


# --- test_native_arguments.py ---

@pytest.mark.parametrize("selection", [None, "", "model", "/model", "provider/"])
def test_selected_model_requires_a_complete_qualified_configuration(selection):

    with pytest.raises(IdentityConflict):
        SelectedModel.decode(selection)


def test_selected_model_owns_qualification_and_native_arguments():
    model = SelectedModel.decode("provider/organization/model")
    assert model == SelectedModel("provider", "organization/model")
    assert model.qualified == "provider/organization/model"
    assert model.argv == ("--provider", "provider", "--model", "organization/model")


def test_unconfigured_launch_has_no_provider_or_model_policy():
    arguments = InheritedArguments().configured({})
    assert arguments.argv == ()
    assert ThreadModel.selected_by(arguments) == UndeclaredModel()
    assert arguments.thinking is NoThinkingOverride
    assert ThreadModel.selected_by(InheritedArguments().configured({
        NativeArguments.arguments_key: "--provider user --model selected",
    })) == DeclaredModel("user/selected")


def test_selection_replaces_all_occurrences_preserving_unowned_native_arguments():
    arguments = NativeArguments.parse(
        (
            "--provider",
            "original",
            "--model=old/model",
            "--thinking",
            "low",
            "--thinking=high",
            "--offline",
            "-e",
            "extension.mjs",
        )
    )
    assert ThreadModel.selected_by(arguments) == DeclaredModel("original/old/model")
    assert arguments.thinking is HighThinkingLevel
    selected = arguments.with_model("response-local/fixture").with_thinking(OffThinkingLevel)
    assert ThreadModel.selected_by(selected) == DeclaredModel("response-local/fixture") and selected.thinking is OffThinkingLevel
    assert selected.rpc() == (
        "--offline",
        "--extension",
        "extension.mjs",
        "--provider",
        "response-local",
        "--model",
        "fixture",
        "--thinking",
        "off",
        "--mode",
        "rpc",
    )
    assert selected.with_thinking(NoThinkingOverride).thinking is NoThinkingOverride
    assert ThreadModel.selected_by(arguments) == DeclaredModel("original/old/model")
    assert ThreadModel.selected_by(NativeArguments.parse(("--model", "local/fixture"))) == DeclaredModel("local/fixture")


def test_entries_answer_selection_and_replacement_for_themselves():
    arguments = NativeArguments.parse(
        ("--provider", "p1", "--model", "m1", "--offline", "--thinking", "low", "--provider", "p2")
    )
    assert arguments.provider == ProviderArgument("p2")
    assert ThreadModel.selected_by(arguments) == DeclaredModel("p2/m1")
    assert arguments.with_model("p3/m3").argv == (
        "--offline", "--thinking", "low", "--provider", "p3", "--model", "m3",
    )
    assert arguments.with_thinking(HighThinkingLevel).argv == (
        "--provider", "p1", "--model", "m1", "--offline", "--provider", "p2", "--thinking", "high",
    )
    assert NativeArguments.parse(("--mode", "rpc", "--offline")).rpc() == (
        "--offline", "--mode", "rpc",
    )


@pytest.mark.parametrize("argv", [("--thinking", "unknown"), ("--thinking=unknown",)])
def test_unknown_thinking_fails_at_argument_parse(argv):
    with pytest.raises(ValueError):
        NativeArguments.parse(argv)


def test_option_declaration_extends_consumption_rendering_and_mode_validation():
    class FixtureValueArgument(NamedOption, ValueArgument):
        def validate_rpc(self):
            if self.value != "allowed":
                raise ValueError("fixture denied")

    arguments = NativeArguments.parse(("--fixture-value=allowed", "--mode=rpc"))
    assert arguments.rpc() == ("--fixture-value", "allowed", "--mode", "rpc")
    with pytest.raises(ValueError):
        NativeArguments.parse(("--fixture-value=denied",)).rpc()
    for member in OptionArgument.members_with(OneShotArgument):
        with pytest.raises(ValueError) as declared:
            member().validate_rpc()
        for flag in (member.flag(), *member.shorts):
            with pytest.raises(ValueError):
                NativeArguments.parse((flag,)).rpc()
    for mode in (("--mode", "text"), ("--mode=json",), ("--mode",)):
        with pytest.raises(ValueError):
            NativeArguments.parse(mode).rpc()


# --- test_native_empty_answer.py ---

def test_empty_final_and_notifications_keep_the_model_outcome():
    terminal = PendingTrackedTerminal().append("")
    for _ in range(6):
        terminal = terminal.notification([]).append("")
    with pytest.raises(NativeEmptyAnswer) as caught:
        terminal.require_response([])
    assert not isinstance(caught.value, NativePiUnavailable)
    assert terminal.append("Actual answer").require_response(["Actual answer"]) == "Actual answer"


def test_empty_final_after_unanswered_notice_is_not_missing_response():
    terminal = UnansweredNotifiedTrackedTerminal().append("")
    with pytest.raises(NativeEmptyAnswer):
        terminal.notification([]).require_response([])


# --- test_native_evidence_append.py ---

APPEND = (json.dumps({"type": "custom", "timestamp": "2026-10-01T00:00:00.000Z", "id": "concurrent-append",
                      "customType": "isolated-evidence-check", "data": {}}) + "\n").encode()


@pytest.fixture
def session(tmp_path):
    """The evidence fixture's private session transcript."""
    return _evidence(tmp_path).path


def append_to(path):
    with path.open("ab", buffering=0) as stream:
        stream.write(APPEND)


def test_unchanged_verified_revision_reads_no_bytes(session, monkeypatch):
    with PrivateEvidenceRead.open(session) as source:
        assert len(tuple(source.rows())) == 2

        def unexpected_read(*_args):
            raise AssertionError("unchanged verified prefix must not be read again")

        monkeypatch.setattr(os, "pread", unexpected_read)
        assert tuple(source.rows()) == ()


def test_append_checks_only_new_tail_byte(session, monkeypatch):
    with PrivateEvidenceRead.open(session) as source:
        assert len(tuple(source.rows())) == 2
        append_to(session)
        real_pread = os.pread
        read = []

        def counted(fd, size, offset):
            raw = real_pread(fd, size, offset)
            read.append((offset, len(raw)))
            return raw

        monkeypatch.setattr(os, "pread", counted)
        assert tuple(source.rows())[0]["id"] == "concurrent-append"
        assert read == [(source.size - 1, 1)]


def test_non_growth_revision_change_reverifies_prefix(session):
    with PrivateEvidenceRead.open(session) as source:
        assert len(tuple(source.rows())) == 2
        session.write_bytes(session.read_bytes().replace(b"separate", b"changed!"))
        with pytest.raises(NativePiUnavailable):
            tuple(source.rows())
        assert source.stream.closed


def test_next_decode_cannot_reuse_prefetched_bytes(session):
    first, old, new = b'{"id":"first"}\n', b'{"id":"old"}\n', b'{"id":"new"}\n'
    session.write_bytes(first + old)
    with PrivateEvidenceRead.open(session) as source:
        assert tuple(source._decode_captured(len(first)))[0]["id"] == "first"
        with session.open("r+b", buffering=0) as writer:
            os.pwrite(writer.fileno(), new, len(first))
        source.prefix = VerifiedNativeEvidencePrefix(
            len(first),
            FileRevision.from_stat(os.fstat(source.stream.fileno())),
        )
        # This fixture consumed record one; verification and decode positions
        # are separate now that an identity read can verify without decoding.
        source.decoded_through = len(first)
        assert tuple(source._decode_captured(len(first + new)))[0]["id"] == "new"


def test_growth_during_tail_check_keeps_the_captured_entries(session, monkeypatch):
    with PrivateEvidenceRead.open(session) as source:
        pread = os.pread
        appended = False

        def grow_after_captured_tail(fd, size, offset):
            nonlocal appended
            raw = pread(fd, size, offset)
            if not appended:
                append_to(session)
                appended = True
            return raw

        monkeypatch.setattr(os, "pread", grow_after_captured_tail)
        assert len(tuple(source.rows())) == 2
        assert tuple(source.rows())[0]["id"] == "concurrent-append"


def test_append_during_decoding_is_read_on_the_next_observation(session):
    original = session.read_bytes()
    with PrivateEvidenceRead.open(session) as source:
        rows = source.rows()
        first = next(rows)
        append_to(session)
        assert len((first, *rows)) == 2
        assert source.size == len(original)
        assert tuple(source.rows())[0]["id"] == "concurrent-append"


# --- test_native_evidence_boundary.py ---

def test_original_header_preserves_project_and_fork_lineage(tmp_path):
    sessions = tmp_path / "sessions"
    sessions.mkdir(mode=0o700)
    file = sessions / "child.jsonl"
    raw = {
        "type": "session", "version": 3, "id": "child-session",
        "timestamp": "2026-10-01T00:00:00.000Z",
        "cwd": str(tmp_path / "original-project"),
        "parentSession": str(sessions / "original-parent.jsonl"),
    }
    file.write_text(json.dumps(raw) + "\n")
    file.chmod(0o600)
    before = file.read_bytes()
    with NativeEntry.open_evidence(file) as evidence:
        header, entries = evidence.observe()
        assert entries == (header,)
        assert header.cwd == ReportedText(raw["cwd"])
        assert header.parent_session == raw["parentSession"]
        encoded = header.to_wire()
        assert all(encoded[name] == value for name, value in raw.items())
    assert file.read_bytes() == before
    incomplete = NativeEntry.from_evidence({"type": "session", "timestamp": "2026-10-01T00:00:00.000Z", "id": "unrecorded"})
    assert incomplete.cwd == incomplete.parent_session == PiOmitted()


@pytest.mark.parametrize(
    "part",
    [
        {"type": "text", "text": "same", "extra": "not plain text"},
        {"type": "text", "text": "same", "textSignature": None},
        {"type": "extension", "text": "same", "data": {"version": 1}},
    ],
)
def test_unrepresented_content_is_preserved_but_cannot_match_started_text(part):
    entry = NativeEntry.from_evidence(
        {
            "type": "message", "timestamp": "2026-10-01T00:00:00.000Z",
            "id": "entry",
            "message": {
                "role": "user",
                "inputId": "a" * 32,
                "inputDigest": "b" * 64,
                "content": [part],
            },
        }
    )
    assert entry.require_tracked_user() is entry
    assert entry.message.parts != (TextContent("same"),)
    assert isinstance(entry.message.parts[0], UnknownContent)
    assert entry.message.parts[0].to_wire() == part


@pytest.mark.parametrize("role", ["assistant", "toolResult", "extension"])
def test_non_user_tracked_identity_cannot_disappear_into_display_fallback(role):
    raw = {"type": "message", "timestamp": "2026-10-01T00:00:00.000Z", "id": "entry", "message": {
        "role": role, "content": [], "inputId": "a" * 32,
    }}
    # Pi requires assistant content; omission fails before tracked-role ownership.
    # Both original history and input-proof projection must reject this same ID.
    for decode in (NativeEntry.from_evidence, NativeEntry.wire_member(raw).input_evidence):
        with pytest.raises(ValueError):
            decode(raw)


def test_every_entry_kind_contributes_its_input_evidence_in_one_shape():
    stamp = "2026-10-01T00:00:00.000Z"
    rows = (
        {"type": "session", "timestamp": stamp, "id": "sid", "version": 3},
        {"type": "message", "timestamp": stamp, "id": "first",
         "message": {"role": "user", "inputId": "a" * 32, "inputDigest": "b" * 64}},
        {"type": "message", "timestamp": stamp, "id": "second", "message": {"role": "user"}},
        {"type": "model_change"}, {"type": "compaction"}, {"type": "thinking_level_change"},
    )
    evidence = [entry for raw in rows for entry in NativeEntry.wire_member(raw).input_evidence(raw)]
    assert [type(entry).__name__ for entry in evidence] == ["SessionEntry", "MessageEntry"]
    inputs = {}
    for position, entry in enumerate(evidence):
        entry.index_into(inputs, position)
    assert list(inputs.values()) == [1]


def test_duplicate_input_ids_are_not_silently_projected_away(tmp_path):
    sessions = tmp_path / "sessions"
    sessions.mkdir(mode=0o700)
    session = sessions / "s.jsonl"
    rows = [{"type": "session", "timestamp": "2026-10-01T00:00:00.000Z", "id": "sid", "version": 3}] + [
        {"type": "message", "timestamp": "2026-10-01T00:00:00.000Z", "id": entry_id, "message": {"role": "user", "inputId": "a" * 32, "inputDigest": "b" * 64}}
        for entry_id in ("first", "second")]
    session.write_text("".join(json.dumps(row) + "\n" for row in rows))
    session.chmod(0o600)
    with pytest.raises(NativePiUnavailable), NativeEntry.open_evidence(session) as evidence:
        evidence.observe()


# --- test_native_input_evidence_index.py ---

@pytest.mark.parametrize('newest_first', [True, False])
def test_shared_input_reader_indexes_the_whole_committed_cut(tmp_path, newest_first):
    files = _evidence(tmp_path)
    session = files.session
    newer = 'e' * 32
    user = json.loads(session.read_text().splitlines()[1])
    user['id'] = 'newer'
    user['message']['inputId'] = newer
    offsets = {INPUT_ID: len(session.read_bytes().splitlines(keepends=True)[0]),
               newer: session.stat().st_size}
    with session.open('a') as stream:
        stream.write(json.dumps(user) + '\n')
    write_proof_rows(files, [dict(
        schema=2, type='context_committed', sessionId='sid', inputId=input_id,
        sessionEntryId=entry_id, requestGeneration=generation,
        llmContextDigest='c' * 64, committedAtMs=1_791_964_800_001 + generation,
    ) for generation, (input_id, entry_id) in enumerate(((INPUT_ID, 'entry'), (newer, 'newer')), 1)])
    before = session.read_bytes()
    with NativeEvidenceScope() as scope:
        evidence = scope.for_source(session)
        evidence.session_identity()
        order = (newer, INPUT_ID) if newest_first else (INPUT_ID, newer)
        proofs = [evidence.context_proof(files, input_id,
                                                  session_entry_start=offsets[input_id])
                  for input_id in order]
        assert {proof.input_id for proof in proofs} == {INPUT_ID, newer}
        assert set(evidence.inputs) == {INPUT_ID, newer}
        assert evidence.tracked(INPUT_ID).id == 'entry'
        assert evidence.tracked(newer).id == 'newer'
    assert session.read_bytes() == before


# --- test_native_owner_launcher_resolution.py ---

async def test_fork_runs_selected_python_before_copying_saved_history(
    tmp_path, monkeypatch, native_runtime_package, *, thread_registration
):

    package = native_runtime_package
    comms = wire(tmp_path / "wire")
    LaunchRoot.from_path(comms.root).install()
    selected = tmp_path / "selected-core"
    (selected / "bin").mkdir(parents=True)
    marker = tmp_path / "selected-python"
    interpreter = selected / "bin/python"
    interpreter.write_text(
        "#!/bin/sh\n"
        f"printf %s {shlex.quote(str(selected))} > {shlex.quote(str(marker))}\n"
        "unset PYTHONPATH\n"
        f"exec {shlex.quote(str(Path(sys.executable)))} \"$@\"\n"
    )
    interpreter.chmod(0o700)
    (selected / "bin/pi-comms-native").symlink_to(LaunchRuntime.running().native_entrypoint)
    configuration = tmp_path / "native-config"
    configuration.mkdir(mode=0o700)
    monkeypatch.setenv("PI_CODING_AGENT_DIR", str(configuration))
    monkeypatch.setenv("AGENT_COMMS_NATIVE_CONFIG_DIR", str(configuration))
    parent = create_fresh_private_session(tmp_path / "sessions", worktree=tmp_path)
    original = parent.path.read_bytes()
    copied = await PiNativeBackend.fork(
        NativeThread('parent', tags=frozenset(), worktree=Checkout(tmp_path), session_file=RegistrySessionLocation.from_path(parent.session_file, comms.root)),
        str(package.cli), LaunchRuntime(interpreter), comms.root,
    )
    assert marker.read_text() == str(selected)
    assert Path(copied.path).is_file() and copied.path != parent.session_file
    assert Path(copied.path).parent == ForkedSession.prepared_directory(comms.root).resolve()
    assert parent.path.read_bytes() == original


# --- test_native_refusal_recovery.py ---

@pytest.mark.asyncio
async def test_exhausted_provider_retries_become_typed_provider_failure():
    reason = "503 overloaded after native provider retries"
    output = TurnOutput()
    event = pi_events.NativeRetryEnd.from_wire({
        "type": "native_retry_end",
        "success": False,
        "attempt": 3,
        "finalError": reason,
    })
    output.retry_result = event.outcome.result(event.attempt, output.redact)
    # Retry metadata alone is not a failed assistant terminal. Its existing
    # output owner refines the actual native terminal when that arrives.
    output.record_failure(ModelRequestFailed(reason))
    with pytest.raises(NativePiTerminalFailure) as caught:
        output.raise_if_failed(None, SelectedModel("provider", "model"))
    assert reason in str(caught.value)
    assert caught.value.failure == ProviderRetryExhausted(reason)


# --- test_native_snapshot_identity.py ---

def snapshot(command, data):
    return PiRpcChannel.decode_record(
        json.dumps({"type": "response", "command": command, "success": True, "data": data}).encode()
        + b"\n",
        strict=True,
    ).data


@pytest.mark.parametrize("command", ["get_state", "get_session_stats"])
@pytest.mark.parametrize(
    "partial,conflict",
    [
        ({}, False),
        ({"sessionId": None, "sessionFile": None}, False),
        ({"sessionId": "", "sessionFile": ""}, False),
        ({"sessionId": "selected"}, False),
        ({"sessionFile": "/selected.jsonl"}, False),
        ({"sessionId": "foreign"}, True),
        ({"sessionFile": "/foreign.jsonl"}, True),
        ({"sessionId": "foreign", "sessionFile": ""}, True),
        ({"sessionId": None, "sessionFile": "/foreign.jsonl"}, True),
    ],
)
def test_partial_native_snapshot_only_conflicts_on_known_components(command, partial, conflict):
    selected = StateData(
        session_id=ReportedText("selected"), session_file=ReportedText("/selected.jsonl")
    )
    observed = snapshot(command, partial)
    assert not observed.identity.present()
    assert observed.conflicts(selected) is conflict
    assert selected.conflicts(observed) is conflict
    assert ObservedAttestation(selected).conflicts(observed) is conflict
    # Complementary observations do not silently synthesize a complete identity.
    assert not snapshot(command, {"sessionId": "foreign"}).conflicts(
        snapshot(command, {"sessionFile": "/selected.jsonl"})
    )


@pytest.mark.parametrize("command", ["get_state", "get_session_stats"])
def test_complete_native_snapshot_uses_existing_identity_owner(command):
    observed = snapshot(command, {"sessionId": "selected", "sessionFile": "/selected.jsonl"})
    assert observed.identity == NativeSessionIdentity(PiSessionId("selected"), "/selected.jsonl")
    assert not observed.conflicts(observed)
    assert type(observed).from_wire(observed.to_wire()) == observed


