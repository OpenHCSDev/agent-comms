"""Thread read answers own comparison, retry and status projection."""
import sqlite3
import sys
from dataclasses import replace
from types import CodeType, FrameType
from itertools import product

import pytest

from agent_comms.coordination.assignment_states import DeferredAssignment
from agent_comms.coordination.cohort import sealed_cohort_assignments
from agent_comms.coordination.coordinator import Coordination
from agent_comms.execution.input_disposition import ScopedInputDispositions
from agent_comms.messaging.message_notification import NotificationPass
from agent_comms.messaging.notification_assignment import (
    AssignmentSource,
    NotificationAssignmentBatch,
)
from agent_comms.messaging.notification_read import NotificationsRead
from agent_comms.messaging.notification_reads import LiveNotificationRead
from agent_comms.messaging.read_ledger import ReadLedger
from agent_comms.planning.goal_actions import PausedGoalAction, SetGoalAction
from agent_comms.presentation import WireRevision
from agent_comms.projects.checkouts import Checkout
from agent_comms.registry.thread_presentation import NoThreadPresentation
from agent_comms.registry.thread_text import GivenThreadText
from agent_comms.registry.threads import NativeThread
from agent_comms.transcript.transcript_wire import (
    AcquiredThreadPresentation,
    NotifiedThreadPresentation,
)
from agent_comms.ui_model.observation import (
    ObserveThreads,
    ThreadBusy,
    ThreadPresented,
    ThreadsObserved,
    ThreadUnavailable,
    UnreadableHistory,
)
from agent_comms.ui_model.observation_service import (
    ObservationLifetime,
    ThreadReading,
)
from agent_comms.ui_model.status import OpenThreadStatus, ThreadStatusModel
from conftest import accept_initial, publish_initial
from test_coordinated_runtime import _root


def answers():
    return (ThreadPresented(ThreadStatusModel.pending('saved').presentation),
            ThreadUnavailable(UnreadableHistory.capture(ValueError('broken'))), ThreadBusy(),
            ThreadPresented(NoThreadPresentation()))


def observed(results):
    return ThreadsObserved(WireRevision.empty(), results, frozenset(results), {})


def test_result_transitions_and_missing_keys():
    values = answers()
    for left, right in product(range(4), repeat=2):
        current, previous = observed({'saved': values[left]}), observed({'saved': values[right]})
        assert current.changed_since(previous) == (frozenset() if left == right else frozenset({'saved'}))
    assert observed({'saved': values[0]}).changed_since(observed({})) == {'saved'}
    assert observed({}).changed_since(observed({'saved': values[0]})) == {'saved'}


def test_status_projection_and_busy_retains_the_canonical_row():
    status = OpenThreadStatus(lambda callback: callback())
    presentation = ThreadStatusModel.pending('saved').presentation
    status.observed(observed({'saved': ThreadPresented(presentation)}))
    before = status.open('saved')
    status.observed(observed({'saved': ThreadBusy()}))
    assert status.open('saved') is before
    failure = answers()[1]
    status.observed(observed({'saved': failure}))
    assert 'broken' in status.open('saved').lines[0]
    status.observed(observed({'saved': ThreadPresented(NoThreadPresentation())}))
    shown = status.open('saved').presentation
    assert isinstance(shown, NoThreadPresentation)
    assert shown.same_status(ThreadStatusModel.retired('saved').presentation)


def test_changed_interest_retains_one_results_mapping_and_starts_empty():
    first = ThreadReading(ObserveThreads(frozenset({'one'})))
    assert first.observed.results == {}
    first.observed = observed({'one': ThreadBusy()})
    assert ObservationLifetime().for_interest(first) is first
    assert first.for_interest(ThreadReading(ObserveThreads(frozenset({'one'})))) is first
    next_read = first.for_interest(ThreadReading(ObserveThreads(frozenset({'one', 'two'}))))
    assert next_read.observed is first.observed
    assert next_read.initial == {'two'}


def test_thread_presentation_batch_preserves_each_capture_failure(
    private_directory, monkeypatch,
):
    _root_path, _root_id, comms, _initial, _people = _root(private_directory, direct=True)
    original = comms.views.transcripts.capture_page_window

    def capture(name, **kwargs):
        if name == 'beta':
            raise ValueError('beta transcript unavailable')
        return original(name, **kwargs)

    monkeypatch.setattr(comms.views.transcripts, 'capture_page_window', capture)
    names = frozenset(('alpha', 'beta'))
    results = {}
    batch = comms.views.thread_presentations(names)

    tuple(ThreadReading.presented(batch.readings(names), results))

    assert type(results['alpha']) is ThreadPresented
    assert type(results['beta']) is ThreadUnavailable
    assert 'beta transcript unavailable' in str(results['beta'].error)


@pytest.mark.parametrize('changed_name, expected', [
    ('beta', {'beta'}), ('outside', set()), ('read', {'beta'}), ('unrelated_read', set()),
    ('expiry', set()),
])
def test_assignment_row_changes_attribute_only_their_view(
    private_directory, changed_name, expected,
):

    root, root_id, comms, initial, _people = _root(private_directory, direct=True)
    for name in ('gamma', 'outside'):
        comms.registry.declare(NativeThread(name, frozenset(), Checkout(private_directory)))
    for name in ('alpha', 'gamma', 'outside'):
        message = publish_initial(comms, 'sender', name, f'Work for {name}')
        with Coordination(str(root / 'coordination.sqlite3')) as store:
            store.participants.register(comms.registry.require(name).incarnation.lookup, committed=True)
            accept_initial(comms.bus, root_id, message.seq, store)
    notification_source = initial.message
    if changed_name in ('read', 'unrelated_read'):
        human = comms.messaging.user_identity(Checkout(private_directory))
        read_source = publish_initial(comms, 'beta' if changed_name == 'read' else 'outside',
                                      human.name, 'Human read receipt')
        if changed_name == 'read':
            notification_source = read_source
    names = frozenset(('alpha', 'beta', 'gamma'))
    getters = (AssignmentSource.coordinator.func.__code__, AssignmentSource.privacy.func.__code__,
               AssignmentSource.registry.func.__code__,
               AssignmentSource.prepare.__code__,
               NotificationAssignmentBatch.capture.__func__.__code__)
    input_snapshot = ScopedInputDispositions.connection.func.__code__
    input_opens: list[ScopedInputDispositions] = []
    ledger_reads: list[ReadLedger] = []
    calls: dict[CodeType, int] = dict.fromkeys(getters, 0)

    def count_acquisition(frame: FrameType, event: str, argument: object) -> None:
        if event == "call" and frame.f_code in calls:
            calls[frame.f_code] += 1
        if event == "call" and frame.f_code is input_snapshot:
            input_opens.append(frame.f_locals["self"])
        if (event == "call" and frame.f_code is ReadLedger.read.__code__
                and isinstance(frame.f_locals["self"], ReadLedger)):
            ledger_reads.append(frame.f_locals["self"])

    prior = sys.getprofile()
    sys.setprofile(count_acquisition)
    try:
        batch = comms.views.thread_presentations(names)
        results = {}
        tuple(ThreadReading.presented(batch.readings(names), results))
    finally:
        sys.setprofile(prior)
    assert tuple(calls.values()) == (1, 1, 0, 1, 1)
    assert len(input_opens) == 1
    assert len(ledger_reads) == 1
    with pytest.raises(sqlite3.ProgrammingError, match="closed database"):
        input_opens[0].connection.execute("SELECT 1")
    revision = comms.views.revision()
    earlier_registry = comms.registry.snapshot()
    activity = comms.views.observed_activity(revision, names)
    previous = ThreadsObserved(revision, results, names, activity)
    notification_window = LiveNotificationRead((notification_source.reference,)).read(comms)
    notification_read = NotificationsRead.of(revision, comms, activity, notification_window)
    if changed_name in ('read', 'unrelated_read'):
        ledger = comms.bus.reads
        basis = ledger.capture(human.name, (read_source,), comms.registry.snapshot(),
                               comms.bus.bus, document=ledger.read())
        ledger.mark_displayed(human.name, basis)
    elif changed_name != 'expiry':
        with Coordination(str(root / 'coordination.sqlite3')) as store:
            assignment, = sealed_cohort_assignments(
                store, comms.registry.require(changed_name).incarnation.lookup,
            )
            store.assignments.transition_preengagement(
                assignment.assignment_id, DeferredAssignment, expected_revision=assignment.revision,
            )
    later = comms.views.revision()
    if changed_name == 'expiry':
        later = replace(later, expiry_tick=revision.expiry_tick + 60)
    assert later != revision
    snapshot = comms.registry.snapshot()
    assert previous.changed_threads(
        later, comms, activity, snapshot, earlier_registry.changed_names_to(snapshot),
        earlier_registry.transcript_sources_changed_to(snapshot, previous.results),
    ).names == expected
    assert notification_read.live_changed(comms, NotificationPass(comms, later)) == bool(expected)


def reachable_types(root: object) -> set[str]:
    """Class names of every instance reachable from root, not following classes,
    modules or functions."""
    import gc
    import types

    seen, names, frontier = set(), set(), [root]
    skipped = (type, types.ModuleType, types.FunctionType, types.BuiltinFunctionType,
               types.MethodType)
    while frontier:
        item = frontier.pop()
        if id(item) in seen or isinstance(item, skipped):
            continue
        seen.add(id(item))
        names.add(type(item).__name__)
        frontier.extend(gc.get_referents(item))
    return names


def pickled_types(value: object) -> set[str]:
    """Class names of every object the transport pickles for value."""
    import io
    import pickle

    names: set[str] = set()

    class Recording(pickle.Pickler):
        def reducer_override(self, obj):
            names.add(type(obj).__name__)
            return NotImplemented

    Recording(io.BytesIO(), protocol=pickle.HIGHEST_PROTOCOL).dump(value)
    return names


ACQUIRED_EVIDENCE = {
    "AcquiredThreadPresentation", "CapturedNotificationWindow", "NotificationAssignmentRead",
    "SourceEvidence", "WakeAssignment", "AssignmentActivityEvidence", "HarnessDelivery",
    "Delivered", "NotificationReadMark",
}


def test_thread_reading_keeps_acquired_evidence_and_publishes_its_projection(
    private_directory, monkeypatch,
):
    import pickle


    _path, _root_id, comms, initial, _people = _root(private_directory, direct=True)
    comms.goals.update_goal('beta', SetGoalAction(text='Initial painted goal'))
    reading = ThreadReading(ObserveThreads(frozenset({'beta'})))
    status = OpenThreadStatus(lambda flush: None)
    status.open('beta')

    def observe() -> ThreadsObserved:
        published = [step for step in reading.read(comms, comms.views.revision())
                     if type(step) is ThreadsObserved]
        assert len(published) == 1
        status.observed(published[0])
        status.rows.flush()
        return published[0]

    first = observe()
    retained = reading.observed.results['beta'].presentation
    assert type(retained) is AcquiredThreadPresentation
    assert retained.incoming_references
    outgoing = first.results['beta'].presentation
    assert type(outgoing) is NotifiedThreadPresentation
    assert outgoing == retained.published()
    assert outgoing.status_display() == retained.status_display()
    assert outgoing.read_identity is retained.read_identity
    assert outgoing.notifications == retained.notifications
    incoming = [item for item in outgoing.notifications if item.message.seq == initial.message.seq]
    assert incoming and all(item.message == initial.envelope for item in incoming)
    assert not ACQUIRED_EVIDENCE & pickled_types(first)
    with pytest.raises(TypeError, match="published"):
        pickle.dumps(replace(first, results={'beta': ThreadPresented(retained)}))
    assert (ThreadStatusModel.known('beta', outgoing).lines
            == ThreadStatusModel.known('beta', retained).lines)

    with monkeypatch.context() as patch:
        patch.setattr(
            comms.views.transcripts,
            "capture_page_window",
            lambda *_args, **_kwargs: pytest.fail(
                "status-only change reopened transcript and notification sources"),
        )
        comms.registry.register(replace(
            comms.registry.require('beta'), title=GivenThreadText('Painted title'),
        ))
        title_painted = observe()
        title_retained = reading.observed.results['beta'].presentation
        assert title_retained.notification_window is retained.notification_window
        assert title_retained.read_identity is retained.read_identity
        assert title_retained.notifications == retained.notifications
        assert title_painted.results['beta'].presentation.title == 'Painted title'
        comms.goals.update_goal('beta', PausedGoalAction(progress='Paint this changed progress'))
        painted = observe()
    painted_retained = reading.observed.results['beta'].presentation
    assert painted_retained.notification_window is title_retained.notification_window
    assert painted_retained.read_identity is title_retained.read_identity
    assert painted_retained.notifications == title_retained.notifications
    assert (painted.results['beta'].presentation.status_display()
            != title_painted.results['beta'].presentation.status_display())

    publish_initial(comms, 'sender', 'beta', 'A later message for beta')
    second = observe()
    assert second.results['beta'].presentation != outgoing
    assert reading.observed.results['beta'].presentation is not painted_retained
    # The UI's current and last-published rows hold projections only; the old acquired
    # value is reachable from neither.
    assert status.rows._published == status.rows.rows
    assert not ACQUIRED_EVIDENCE & reachable_types(status.rows)
    assert type(status.rows.rows['beta'].presentation) is NotifiedThreadPresentation
