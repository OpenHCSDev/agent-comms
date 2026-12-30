"""Consolidated cli_verbs behavioral regression suite (5 modules, 22 tests)."""

from pathlib import Path
import pytest
from agent_comms.cli_verbs.cli_command import OneTarget, TargetBatch, TargetCommand
from agent_comms.cli_verbs.fork import ForkCliCommand
from agent_comms.cli_verbs.pin_thread import PinThreadCliCommand
from agent_comms.cli_verbs.start import StartCliCommand
from agent_comms.cli_verbs.stop import StopCliCommand
from agent_comms.messaging.channel_targets import CommandTarget
from agent_comms.projects.checkouts import Checkout
import asyncio
from dataclasses import dataclass, field, replace
from agent_comms.execution.config_options import ServiceTierConfigOption
from agent_comms.registry.threads import ShellAuthority
from agent_comms.cli_verbs.archive import ArchiveCliCommand
from agent_comms.cli_verbs.cli_command import (
    OneTarget,
    TargetActionCommand,
    TargetBatch,
    TargetBatchResult,
    TargetCommand,
    TargetCompleted,
    TargetFailed,
)
from agent_comms.cli_verbs.cli_commands import ThreadStoppedResult
from agent_comms.cli_verbs.cli_result import ResultShower
from agent_comms.cli_verbs.new import NewThreadCliCommand
from agent_comms.cli_verbs.queue_restart import QueueRestartCliCommand
from agent_comms.cli_verbs.restart import RestartCliCommand
from agent_comms.execution.pi_vocabulary import ServiceTier
from agent_comms.messaging.channel_targets import (
    CommandTarget,
    IncarnationThreadTarget,
    ProjectTarget, UnregisteredThreadError,
)
from python_introspect.nominal.field_codec import FieldCodec
from agent_comms.projects.checkouts import Checkout, LaunchCheckout
from agent_comms.registry.thread_identity import RecordedThreadIncarnation
from agent_comms.registry.thread_settings import ThreadSettings
from agent_comms.registry.thread_status import (
    ArchivedThreadStatus,
    RunningThreadStatus,
    StoppedThreadStatus,
    ThreadStatus,
)
from agent_comms.registry.threads import NativeThread
import socket
from agent_comms.cli_verbs.configure import ConfigureCliCommand
from agent_comms.cli_verbs.target_fields import ChoiceTargetField
from agent_comms.execution.config_options import ModelConfigOption, ThinkingLevelConfigOption
from agent_comms.installer.model_listing import CatalogChoice
from agent_comms.execution.runtime_observations import AgentInfo
from agent_comms.registry.thread_model import CliInboxThreadModel, DeclaredModel, UndeclaredModel
from agent_comms.registry.threads import ChosenModel, CliInboxModelChoice, ExternalThread, ForkThread, NativeThread
from agent_comms.transport.tools.sidebar import CommsPrepareTargetActionTool, CommsTargetActionsTool
from agent_comms.ui_model.observation import (
    CoreReadAnswered,
    CoreReadOperation,
    ReadNotifications,
    ViewerEnd,
)
from agent_comms.ui_model.observation_service import (
    ObservationService,
    ServiceEnd,
)
from agent_comms.messaging.notification_reads import LiveNotificationRead
from conftest import ui_core_read
from observation_pass_fixture import watched_pass
import json
from dataclasses import dataclass
from agent_comms.cli_verbs.cli_command import TargetAction
from agent_comms.execution.pi_vocabulary import (
    HighThinkingLevel,
    NoThinkingOverride,
    ThinkingLevelField,
)
from python_introspect.nominal.field_codec import FieldCodec, SingleFieldValue, compile_decoder
from agent_comms.registry.thread_model import UndeclaredModel
from agent_comms.registry.threads import ExternalThread, Thread
from agent_comms.cli_verbs.cli_commands import (
    TagRenamedResult,
    TargetReadResult,
    ThreadArchivedResult,
    ThreadPinnedResult,
    ThreadStoppedResult,
    ThreadTagsResult,
    ViewDeletedResult,
)
from agent_comms.cli_verbs.cli_result import TargetEditResult
from agent_comms.cli_verbs.read_target import ReadTargetCliCommand
from agent_comms.comms import wire
from agent_comms.execution.config_option import CatalogOffer
from agent_comms.execution.owner_lifecycle import OwnerStartResult
from agent_comms.messaging.tag_edits import TagChangeResult
from agent_comms.messaging.channels import Channel
from agent_comms.transport.tools.sidebar import (
    CommsPrepareTargetActionTool,
    CommsTargetActionsTool,
    CommsTargetEditTool,
    TargetActionsRead,
)
from agent_comms.cli_verbs.channel_activity import ChannelActivityCliCommand
from agent_comms.cli_verbs.cli_command import (
    PreparedTargetAction,
    TargetAction,
    TargetActionCommand,
    TargetBatchResult,
    TargetEdit,
    TargetSelection,
)
from agent_comms.cli_verbs.pin_channel import PinChannelCliCommand
from agent_comms.messaging.channel_targets import (
    ChannelSelection,
    CommandTarget,
    NoChannel,
    OneChannel,
    PerTargetChannels,
    SurroundingChannel,
)
from python_introspect.nominal.field_codec import FieldCodec, MalformedRecord


# --- test_cli_selection.py ---

@pytest.mark.parametrize(('declaration', 'raw', 'kind', 'names'), [
    (ForkCliCommand, (CommandTarget.named('alpha'),), OneTarget, ('alpha',)),
    (ForkCliCommand, (CommandTarget.named('alpha'), CommandTarget.named('alpha')), OneTarget, ('alpha',)),
    (ForkCliCommand, (CommandTarget.named('alpha'), CommandTarget.named('beta')), TargetBatch, ('alpha', 'beta')),
    (PinThreadCliCommand, (CommandTarget.named('alpha'),), TargetBatch, ('alpha',)),
])
def test_the_declaration_owns_the_selection_kind(declaration, raw, kind, names):
    selected = declaration.selected_targets(raw)
    assert type(selected) is kind
    assert tuple(target.name for target in selected.targets) == names


def test_empty_target_input_is_refused():
    with pytest.raises(ValueError):
        ForkCliCommand.selected_targets(())


def test_one_cli_name_for_a_batch_command_is_a_batch():

    for declaration in (StartCliCommand, StopCliCommand):
        selected = declaration.selected_targets(CommandTarget.arguments(('alpha',), Checkout(Path('/p'))))
        assert type(selected) is TargetBatch


# --- test_command_target_catalog.py ---

@dataclass
class RecordingShower(ResultShower):
    done: list[tuple[str, str]] = field(default_factory=list)
    errors: list[tuple[Exception | str, str]] = field(default_factory=list)

    def show_done(self, text: str, title: str) -> None:
        self.done.append((text, title))

    def show_error(self, error: Exception | str, title: str) -> None:
        self.errors.append((error, title))


@pytest.mark.parametrize("target", [
    CommandTarget.named("first"), CommandTarget.named("#team"), ProjectTarget(Checkout(Path("/project"))),
    IncarnationThreadTarget(RecordedThreadIncarnation("first", 1.0)),
])
def test_batch_completed_result_round_trips_with_its_command_result_type(target):
    original = TargetBatchResult((
        TargetCompleted(target, StopCliCommand(name="first"), ThreadStoppedResult("first")),
        TargetFailed(target, UnregisteredThreadError.__name__, "Thread 'missing' is not registered."),
    ))
    decoded = FieldCodec.decode(TargetBatchResult, FieldCodec.encode(original))
    assert decoded == original
    assert decoded.outcomes[0].owner_start().name == target.display_name()
    assert decoded.outcomes[1].owner_start().name == target.display_name()
    assert str(decoded.outcomes[1]).startswith(target.display_name())
    shower = RecordingShower()
    decoded.show(shower, "Stop", "Action")
    assert shower.done == [(f"Stop: {target.display_name()}", "Action")]
    assert shower.errors == [(str(decoded.outcomes[1]), "Action")]


@pytest.fixture
def running_first(comms, tmp_path):
    comms.registry.declare(NativeThread("first", frozenset(), Checkout(tmp_path)), RunningThreadStatus())
    return comms


def test_one_target_stops_a_registered_thread_and_refuses_an_unknown_one(running_first, tmp_path):
    comms = running_first
    with pytest.raises(ValueError):
        StopCliCommand.execute_target(comms, OneTarget((CommandTarget.named("ghost"),)), {},
                                      authority=ShellAuthority(), project=str(tmp_path))
    assert not comms.registry.status("first").stopped_items(True)
    result = StopCliCommand.execute_target(comms, OneTarget((CommandTarget.named("first"),)), {},
                                           authority=ShellAuthority(), project=str(tmp_path))
    assert result.stopped == "first"
    assert comms.registry.status("first").stopped_items(True)


def test_target_batch_reports_an_unknown_target_as_a_failed_outcome(running_first, tmp_path):
    comms = running_first
    missed = StopCliCommand.execute_target(comms, TargetBatch((CommandTarget.named("ghost"),)), {},
                                           authority=ShellAuthority(), project=str(tmp_path))
    assert type(missed) is TargetBatchResult and not missed.successful
    assert type(missed.outcomes[0]) is TargetFailed
    assert not comms.registry.status("first").stopped_items(True)
    stopped = StopCliCommand.execute_target(comms, TargetBatch((CommandTarget.named("first"),)), {},
                                            authority=ShellAuthority(), project=str(tmp_path))
    assert stopped.successful and stopped.outcomes[0].result.stopped == "first"
    assert comms.registry.status("first").stopped_items(True)


def test_batch_capability_owns_selection_catalog_and_execution(comms, tmp_path):
    names = ("first", "second")
    for name in names:
        comms.registry.declare(NativeThread(name, frozenset(), Checkout(tmp_path)),
                               StoppedThreadStatus())
    selected = TargetCommand.selected_targets(tuple(CommandTarget.named(name) for name in names))
    catalog = TargetCommand.target_catalog(comms, selected, project=Checkout(tmp_path))
    assert any(action.declaration is ArchiveCliCommand for action in catalog)
    assert all(action.declaration is not QueueRestartCliCommand for action in catalog)
    with pytest.raises(ValueError, match="single target"):
        RestartCliCommand.execute_target(comms, RestartCliCommand.selected_targets(tuple(CommandTarget.named(name) for name in names)), {}, authority=ShellAuthority(), project=str(tmp_path))
    assert all(comms.registry.status(name) == StoppedThreadStatus() for name in names)
    result = ArchiveCliCommand.execute_target(
        comms, ArchiveCliCommand.selected_targets(tuple(CommandTarget.named(name) for name in names)), {}, confirmed=True, authority=ShellAuthority(), project=str(tmp_path))
    assert len(result.outcomes) == 2 and result.exit_code() == 0
    assert tuple(outcome.target for outcome in result.outcomes) == tuple(
        CommandTarget.named(name) for name in names)
    assert all(comms.registry.status(name) == ArchivedThreadStatus() for name in names)


@pytest.mark.parametrize("presence,allowed", [
    ("running", True), ("idle", True), ("stopped", True),
    ("archived", False), ("deleting", False),
])
def test_channel_pin_filters_hidden_thread_presence(comms, tmp_path, presence, allowed):
    comms.registry.declare(
        NativeThread("first", frozenset({"team"}), Checkout(tmp_path)),
        ThreadStatus.member_named(presence)(),
    )
    if allowed:
        comms.channels.set_thread_pinned("#team", "first", True)
        assert "first" in comms.channels.catalog.read().pinned_members().get("#team", frozenset())
    else:
        with pytest.raises(ValueError, match="not a member"):
            comms.channels.set_thread_pinned("#team", "first", True)
        assert "first" not in comms.channels.catalog.read().pinned_members().get("#team", frozenset())


def test_a_project_menu_offers_a_new_thread(comms, tmp_path):
    """Toad's "+ New Session" opens the project's new-thread action; the catalog lists it."""
    project = Checkout(tmp_path)
    actions = TargetActionCommand.target_catalog(
        comms, TargetActionCommand.selected_targets((ProjectTarget(project),)), project=project)
    assert [action.declaration for action in actions] == [NewThreadCliCommand]
    action, = actions
    command, = action.bound
    tier_field, = (entry for entry in action.editable_fields
                   if entry.name == ServiceTierConfigOption.declared_field().name)
    assert tier_field.catalog is ServiceTierConfigOption
    prepared = asyncio.run(tier_field.prepare(comms.configuration_catalogs, command))
    assert tuple(choice.value for choice in prepared.offer.options) == tuple(
        tier.value for tier in ServiceTier
    )
    for tier in ServiceTier:
        selected = replace(command, name=f"new-{tier.value}", service_tier=tier)
        spec = selected.spec_type.from_task(
            name=selected.name, project=LaunchCheckout(tmp_path),
            **ThreadSettings.field_values(selected))
        stored = comms.registry.declare(spec.declaration())
        read_back = comms.registry.require(stored.name)
        assert ThreadSettings.capture(read_back) == ThreadSettings.capture(selected)
        fork = ForkCliCommand.thread_binding(read_back)
        assert ThreadSettings.capture(fork) == ThreadSettings.capture(read_back)


# --- test_configure_catalog_selection.py ---

@pytest.mark.parametrize("reported", [False, True])
async def test_configure_form_keeps_its_thread_context_and_observer(comms, tmp_path, monkeypatch, reported):
    project = Checkout(tmp_path)
    model = DeclaredModel("test/old")
    thread = NativeThread("settings-subject", frozenset(), project, model=UndeclaredModel() if reported else model)
    comms.registry.declare(thread)
    if reported:
        comms.agents.observe_runtime_info(thread.name, AgentInfo(model=model))
    original = comms.registry.require(thread.name)

    async def models(option, selection):
        assert selection.project_path == project.path
        assert selection.model == model
        return [CatalogChoice("Old", "test/old"), CatalogChoice("New", "test/new")]

    async def thinking(option, selection):
        assert selection.project_path == project.path
        assert selection.model == model
        return [CatalogChoice("Default", None)]

    monkeypatch.setattr(ModelConfigOption, "discover", models)
    monkeypatch.setattr(ThinkingLevelConfigOption, "discover", thinking)
    action = ConfigureCliCommand(name=thread.name).describe(comms, CommandTarget.named(thread.name), project)
    service_socket, viewer_socket = socket.socketpair()
    with ServiceEnd(service_socket.detach()) as service_end, ViewerEnd(viewer_socket.detach()) as viewer:
        service = ObservationService(comms, service_end)
        try:
            viewer.send(CoreReadOperation(str(comms.root), CommsPrepareTargetActionTool(action=action), request_id=1))
            service.receive()
            await watched_pass(service)
            replies = []
            while viewer.poll():
                replies.append(viewer.recv())
            answer, = (reply for reply in replies if isinstance(reply, CoreReadAnswered))
            from agent_comms.cli_verbs.cli_command import PreparedTargetAction
            prepared = FieldCodec.decode(PreparedTargetAction, answer.wire)
            assert {field.name for field in prepared.editable_fields} == {
                "context_edit_policy", "max_context", "model", "thinking_level", "service_tier",
            }
            max_context = next(field for field in prepared.fields if field.name == "max_context")
            assert max_context.label == "Max context"
            assert max_context.editor_default == "null"
            for field in prepared.fields:
                if not isinstance(field, ChoiceTargetField):
                    continue
                assert field.choice_value(field.editor_default) is None
                assert None in {choice.value for choice in field.options}
            viewer.send(ReadNotifications(str(comms.root), LiveNotificationRead(()), request_id=2))
            service.receive()
            await watched_pass(service)
            assert not service.closed
            assert comms.registry.require(thread.name) == original
        finally:
            service.retire()
            comms.views.transcript_reads.close()


def test_configure_merges_cli_inbox_into_model_picker_and_removes_standalone_menu_verbs(
    comms, tmp_path, monkeypatch,
):
    """Both native Pi and independent CLI-inbox threads use Configure's model picker to switch
    between Pi models and CLI inbox; subagents do not, and cli-inbox/native-thread are no longer
    separate right-click menu actions."""
    project = Checkout(tmp_path)
    native = comms.registry.declare(NativeThread(
        "native-subject", frozenset(), project, model=DeclaredModel("test/old")))
    cli = comms.registry.declare(ExternalThread("cli-subject", frozenset(), project))
    comms.agents.observe_runtime_info(cli.name, AgentInfo(model=DeclaredModel("claude-opus-5-5")))
    comms.registry.register_child("cli-child", cli.name, ForkThread, comms.goals)
    child = comms.registry.require("cli-child")

    def offered(thread) -> list[str]:
        menu = ui_core_read(comms, CommsTargetActionsTool(
            project=project, targets=CommandTarget.arguments((thread.name,), project)))
        return [action.declaration.declared_name for action in menu.actions]

    native_menu = offered(native)
    cli_menu = offered(cli)
    assert "configure" in native_menu
    assert "configure" in cli_menu
    assert "cli-inbox" not in native_menu
    assert "native-thread" not in cli_menu
    assert "configure" not in offered(child)

    # Opening Configure on an external CLI reporting a non-Pi model sees CliInboxThreadModel
    # and skips Pi thinking-level discovery instead of failing.
    assert comms.threads.running_selection(cli.name).model == CliInboxThreadModel()

    async def fake_models(option, selection):
        return [
            CatalogChoice("Old", "test/old"),
            CatalogChoice("New", "test/new"),
            CatalogChoice("CLI inbox", "cli-inbox", "External CLI or MCP session on this thread's inbox"),
        ]

    thinking_calls = 0

    async def fake_thinking(option, selection):
        nonlocal thinking_calls
        if not selection.model.discovers_thinking_levels:
            return []
        thinking_calls += 1
        return [CatalogChoice("Default", None)]

    monkeypatch.setattr(ModelConfigOption, "discover", fake_models)
    monkeypatch.setattr(ThinkingLevelConfigOption, "discover", fake_thinking)

    # Switch Native Pi -> CLI inbox through Configure's model picker.
    to_cli = ConfigureCliCommand(name=native.name, model=CliInboxModelChoice()).apply(comms)
    assert to_cli.model == CliInboxThreadModel()
    assert isinstance(comms.registry.require(native.name), ExternalThread)
    assert thinking_calls == 0

    # Switch CLI inbox -> Native Pi with a chosen model forks onto the native backend (#5635).
    to_native = ConfigureCliCommand(name=cli.name, model=ChosenModel("test/new")).apply(comms)
    assert to_native.model == DeclaredModel("test/new")
    assert to_native.configured != cli.name
    restored = comms.registry.require(to_native.configured)
    assert isinstance(restored, NativeThread)
    assert restored.model == DeclaredModel("test/new")

    # Round-trip FieldCodec decoding for "cli-inbox" in both ThreadModel and ModelChoice.
    assert FieldCodec.decode(CliInboxThreadModel, "cli-inbox") == CliInboxThreadModel()
    assert FieldCodec.decode(CliInboxModelChoice, "cli-inbox") == CliInboxModelChoice()
    assert FieldCodec.encode(CliInboxThreadModel()) == "cli-inbox"
    assert FieldCodec.encode(CliInboxModelChoice()) == "cli-inbox"

    # Creating a new thread with model=CliInboxThreadModel() declares an ExternalThread directly.
    from agent_comms.projects.checkouts import LaunchCheckout
    from agent_comms.registry.thread_management import NewThreadSpec
    from agent_comms.registry.thread_status import NoBridgeThreadStatus
    created = comms.threads.create(NewThreadSpec(
        name="fresh-cli",
        project=LaunchCheckout(tmp_path),
        model=CliInboxThreadModel(),
        thinking_level=native.thinking_level,
    ))
    assert isinstance(created, ExternalThread)
    assert isinstance(comms.registry.status("fresh-cli"), NoBridgeThreadStatus)


# --- test_editor_defaults.py ---

@pytest.mark.parametrize('annotation,value,encoded', (
    (type[Thread], ExternalThread, ExternalThread.declared_name),
    (ThinkingLevelField, NoThinkingOverride, None),
    (ThinkingLevelField, HighThinkingLevel, 'high'),
    (type(None), None, None),
    (str | None, None, None),
    (bool, True, True),
    (tuple[int, ...], (1, 2), [1, 2]),
))
def test_declared_default_editor_round_trip(annotation, value, encoded):
    decoder = compile_decoder(annotation)
    assert decoder.target == annotation
    text = decoder.encode_editor(value)
    assert text == json.dumps(encoded)
    assert FieldCodec.decode(annotation, decoder.decode_editor(text)) == value


def test_fork_default_retains_annotated_thinking_representation(source_repository):
    command = ForkCliCommand(name='', parent='saved', project=LaunchCheckout.checked(source_repository.checkout),
                             model=UndeclaredModel(), thinking_level=NoThinkingOverride)
    editable = {entry.name: entry for entry in command.editable_fields}
    decoder = compile_decoder(editable['thinking_level'].plan.annotation)
    assert decoder.encode_editor(HighThinkingLevel) == '"high"'
    assert editable['thinking_level'].editor_default == 'null'
    payload = FieldCodec.encode(command)
    payload.update(command.editor_arguments({'thinking_level': '"high"'}))
    assert FieldCodec.decode(ForkCliCommand, payload).thinking_level is HighThinkingLevel
    assert compile_decoder(str).encode_editor('literal text') == 'literal text'


def test_new_thread_project_edits_are_path_text_not_json(tmp_path):
    command, = NewThreadCliCommand.project_bindings(None, Checkout(tmp_path))
    action = TargetAction((command,), (), NewThreadCliCommand)
    values = {field.name: field.editor_default for field in action.editable_fields}
    assert values["max_context"] == "null"
    project = tmp_path / 'a project with "quotes"'
    values.update(name='new-child', task='Keep the original task text', project=str(project))
    edited, = action.edited(values).bound
    assert edited.project.path == project
    assert (edited.name, edited.task) == ('new-child', 'Keep the original task text')
    field = next(field for field in edited.editable_fields if field.name == 'project')
    assert field.editor_default == str(project)
    assert FieldCodec.encode(edited.project) == str(project)
    with pytest.raises(ValueError, match='Project path must not be empty'):
        action.edited({**values, 'project': ''})


def test_single_field_editor_derives_the_original_fields_editor():
    @dataclass(frozen=True)
    class Text(SingleFieldValue):
        value: str

    @dataclass(frozen=True)
    class Numbers(SingleFieldValue):
        value: tuple[int, ...]

    for value, text in ((Text('unquoted "text"'), 'unquoted "text"'),
                        (Numbers((1, 2)), '[1, 2]')):
        decoder = compile_decoder(type(value))
        assert decoder.encode_editor(value) == text
        assert FieldCodec.decode(type(value), decoder.decode_editor(text)) == value


# --- test_target_menu_codec.py ---

def test_a_surrounding_channel_keeps_its_wire_form_as_a_member_of_every_selection():
    assert FieldCodec.encode(NoChannel(), SurroundingChannel) is None
    assert FieldCodec.encode(OneChannel("ops"), SurroundingChannel) == "ops"
    for value in (NoChannel(), OneChannel("ops"), PerTargetChannels({"worker": ("ops", "dev")})):
        assert FieldCodec.decode(ChannelSelection, FieldCodec.encode(value, ChannelSelection)) == value
    with pytest.raises(MalformedRecord):
        FieldCodec.decode(SurroundingChannel, {"worker": ["ops"]})


def test_a_selection_and_its_edit_cross_as_themselves():
    project = Checkout(Path("/project"))
    for declaration in (StopCliCommand, ArchiveCliCommand):
        selection = declaration.selected_targets(CommandTarget.arguments(("worker",), project))
        assert FieldCodec.decode(TargetSelection, FieldCodec.encode(selection, TargetSelection)) == selection
        edit = TargetEdit(declaration, selection, {"name": "worker"}, False, NoChannel(), project=project)
        assert FieldCodec.decode(TargetEdit, FieldCodec.encode(edit, TargetEdit)) == edit


def test_a_prepared_action_offers_the_choices_it_was_prepared_with():
    action = TargetAction((StopCliCommand(name="worker"),), ("worker",), StopCliCommand, OneChannel("ops"))
    assert FieldCodec.decode(TargetAction, FieldCodec.encode(action, TargetAction)) == action
    offered = tuple(CatalogOffer((CatalogChoice("A", "a"),)) for _ in action.editable_fields)
    prepared = PreparedTargetAction(action.bound, action.targets, action.declaration, action.channels,
                                    offered=offered)
    received = FieldCodec.decode(PreparedTargetAction, FieldCodec.encode(prepared, PreparedTargetAction))
    assert received == prepared
    fields = received.fields
    assert tuple(item.name for item in fields) == tuple(item.name for item in action.editable_fields)


def test_every_action_result_crosses_by_shape_and_keeps_its_cli_form():

    answer = TargetEditResult | Channel
    for result in (ThreadStoppedResult("w"), ThreadArchivedResult("w"),
                   ThreadTagsResult("w", frozenset({"a"})), ThreadPinnedResult("w", True),
                   TagRenamedResult("a", "b"), ViewDeletedResult("v"), TargetReadResult("w"),
                   OwnerStartResult("w", 12, True), TagChangeResult("a", False), TargetBatchResult(())):
        encoded = FieldCodec.encode(result, answer)
        assert encoded == result.to_wire()
        assert FieldCodec.decode(answer, encoded) == result


def test_a_ui_lists_and_applies_a_menu_action_through_core(tmp_path):
    """A channel's menu and its edit go through the same core.call a remote UI sends, and both
    answers arrive as themselves."""

    comms = wire(tmp_path / "wire")
    project = Checkout(tmp_path)
    targets = CommandTarget.arguments(("#all",), project)
    # one child per read; see ui_core_read

    menu = ui_core_read(comms, CommsTargetActionsTool(project=project, targets=targets))
    assert FieldCodec.decode(TargetActionsRead, FieldCodec.encode(menu)) == menu
    assert [action.declaration.declared_name for action in menu.actions] == ["read-target"]

    edit = TargetEdit(ReadTargetCliCommand, ReadTargetCliCommand.selected_targets(targets), {}, project=project)
    answer = ui_core_read(comms, CommsTargetEditTool(edit=edit))
    received = FieldCodec.decode(TargetEditResult | Channel, FieldCodec.encode(answer, TargetEditResult | Channel))
    assert received == answer


def test_an_opened_action_is_prepared_through_core(tmp_path):
    """Opening an action, or editing it, asks Core for the choices it offers."""

    comms = wire(tmp_path / "wire")
    project = Checkout(tmp_path)
    # one child per read; see ui_core_read
    (action,) = ui_core_read(comms, CommsTargetActionsTool(
        project=project, targets=CommandTarget.arguments(("#all",), project))).actions
    prepared = ui_core_read(comms, CommsPrepareTargetActionTool(action=action.edited({})))
    assert FieldCodec.decode(PreparedTargetAction, FieldCodec.encode(prepared)) == prepared
    assert tuple(item.name for item in prepared.fields) == tuple(item.name for item in action.editable_fields)


def test_every_target_action_command_declares_a_short_menu_label():
    members = TargetActionCommand.members_with(TargetActionCommand)
    assert members
    for member in members:
        assert member.menu_label, f"{member.__name__} must declare menu_label"
        assert len(member.menu_label) <= 20, f"{member.__name__}.menu_label is too verbose: {member.menu_label!r}"

    pin_channel = TargetAction((PinChannelCliCommand(name="ops", pinned=True),), ("#ops",), PinChannelCliCommand)
    unpin_channel = TargetAction((PinChannelCliCommand(name="ops", pinned=False),), ("#ops",), PinChannelCliCommand)
    pin_thread = TargetAction((PinThreadCliCommand(name="worker", channel="#ops", pinned=True),), ("worker",), PinThreadCliCommand)
    unpin_thread = TargetAction((PinThreadCliCommand(name="worker", channel="#ops", pinned=False),), ("worker",), PinThreadCliCommand)
    mixed_pin = TargetAction(
        (PinChannelCliCommand(name="ops", pinned=True), PinThreadCliCommand(name="worker", channel="#ops", pinned=False)),
        ("#ops", "worker"),
        PinThreadCliCommand,
    )
    assert pin_channel.label == "Pin"
    assert unpin_channel.label == "Unpin"
    assert pin_thread.label == "Pin"
    assert unpin_thread.label == "Unpin"
    assert mixed_pin.label == "Pin / Unpin"

    activity_all = TargetAction((ChannelActivityCliCommand(name="ops", enabled=True),), ("#ops",), ChannelActivityCliCommand)
    activity_mentions = TargetAction((ChannelActivityCliCommand(name="ops", enabled=False),), ("#ops",), ChannelActivityCliCommand)
    assert activity_all.label == "Activity: all"
    assert activity_mentions.label == "Activity: mentions"


