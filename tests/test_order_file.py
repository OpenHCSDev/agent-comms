from agent_comms.comms import wire

"""The override scan and the order file at the real order CLI boundary."""

import json
import time
from dataclasses import replace
from inspect import isabstract
from pathlib import Path
from typing import get_type_hints

import pytest
from python_introspect.nominal.field_codec import FieldCodec, MalformedRecord

from agent_comms.planning.order_checks import OrderCheck
from agent_comms.planning.orders import VerdictAudience
from agent_comms.projects.repo import Repo
from agent_comms.storage.recorded_time import RecordedEventTime
from agent_comms.team.forwarder_check import (
    forwarders_added,
    overrides,
)
from agent_comms.team.judge import FixText, RoastText
from agent_comms.team.order import (
    EndVerb,
    InstallVerb,
    OrderFile,
    OrderVerb,
    SessionEndVerb,
    main,
)
from agent_comms.team.request import RequestAddVerb
from agent_comms.team.standing import InstallDue
from agent_comms.team.team_verb import OrderActionResult, ReadOrderAction
from agent_comms.transport.tool_caller import ForkCaller
from test_todos import order, thread

pytest_plugins = ("test_todos", "test_held_problem_orders")


def test_every_concrete_order_verb_returns_the_shared_result_family():
    verbs = tuple(verb for verb in OrderVerb.members_with(OrderVerb) if not isabstract(verb))
    assert verbs
    assert all(get_type_hints(verb.run)["return"] is OrderActionResult for verb in verbs)


def test_unknown_fork_targets_keep_distinct_no_change_identities(held_team, capsys):
    first = EndVerb(fork=ForkCaller("missing-a")).apply(held_team)
    second = EndVerb(fork=ForkCaller("missing-b")).apply(held_team)

    assert isinstance(first, ReadOrderAction)
    assert isinstance(second, ReadOrderAction)
    assert first.lines() != second.lines()
    assert "unregistered_thread=missing-a" in first.lines()[0]
    assert "unregistered_thread=missing-b" in second.lines()[0]
    output = capsys.readouterr().out
    assert first.lines()[0] in output and second.lines()[0] in output


def test_empty_batch_actions_name_their_no_change_result(held_team, monkeypatch, capsys):
    monkeypatch.setattr(InstallDue, "launch_due", lambda comms: ())
    monkeypatch.setattr(ForkCaller, "end_session", lambda comms, forks: ())

    install = InstallVerb().apply(held_team)
    session = SessionEndVerb().apply(held_team)
    unmatched = SessionEndVerb(forks=("missing-a", "missing-b")).apply(held_team)

    assert isinstance(install, ReadOrderAction)
    assert isinstance(session, ReadOrderAction)
    assert isinstance(unmatched, ReadOrderAction)
    output = capsys.readouterr().out.splitlines()
    assert "NO CHANGE install: installs=none" in output
    assert "NO CHANGE session-end: forks=none" in output
    assert unmatched.lines()[0] in output
    assert "unregistered_thread=missing-a" in unmatched.lines()[0]
    assert "unregistered_thread=missing-b" in unmatched.lines()[0]


@pytest.mark.parametrize('definition', [
    'def answer(self): return self.peer.answer()',
    'async def answer(self): return self.peer.answer()',
    'answer = 1',
    'answer: int = 1',
])
def test_override_scan_follows_direct_declarations_through_multiple_parents(definition):
    source = ('class Root:\n    ' + definition + '\n'
              'class Left(Root):\n    pass\n'
              'class Right:\n    pass\n'
              'class Leaf(Left, Right):\n    def answer(self): return self.peer.answer()\n')
    assert overrides((source,)) == {'answer'}
    diff = '+    def answer(self): return self.peer.answer()\n'
    assert forwarders_added(diff, (source,)) == []
    assert forwarders_added(diff, ())


def test_override_scan_excludes_nested_and_qualified_names():
    source = ('class Root:\n'
              '    def other(self):\n        def answer(): pass\n'
              '    field.answer: int = 1\n'
              '    first, answer = (1, 2)\n'
              'class Leaf(package.Root):\n'
              '    def answer(self): return self.peer.answer()\n')
    assert overrides((source, 'class malformed(')) == set()
    assert forwarders_added('+    def answer(self): return self.peer.answer()\n', (source,))


@pytest.mark.parametrize(('diff', 'expected'), [
    ('+\n \n     def owns_projection(self, projection) -> bool:\n'
     '         return self.filter.owns_projection(projection)\n', False),
    ('+ \t\n     def answer(self): return self.peer.answer()\n', False),
    ('+\n     answer = property(lambda self: self.peer.answer)\n', False),
    ('+    def answer(self): return self.peer.answer()\n', True),
    ('+    def answer(self):\n+        return self.peer.answer()\n', True),
    ('+    answer = property(lambda self: self.peer.answer)\n', True),
    ('+    def __getattr__(self, name): return self.peer.lookup(name)\n', True),
    ('+    def answer(self): return self.state.answer(self)\n', False),
    ('+    def answer(self,\n         value): return self.peer.answer(value)\n', False),
    ('+    def answer(self) ->\n         bool: return self.peer.answer()\n', False),
    ('+    def answer(self,\n         value):\n+        return self.peer.answer(value)\n', False),
    ('+    def answer(self) ->\n         bool:\n+        return self.peer.answer()\n', False),
    ('+    def answer(self,\n+               value):\n+        return self.peer.answer(value)\n', True),
    ('+    def answer(self) ->\n+            bool:\n+        return self.peer.answer()\n', True),
])
def test_forwarder_scan_distinguishes_added_source_from_context(diff: str, expected: bool):
    assert bool(forwarders_added(diff)) is expected


@pytest.mark.parametrize("command_path", (False, True))
@pytest.mark.parametrize("in_channel", (False, True))
def test_verdict_reaches_its_named_holder_without_changing_channel_membership(
        pr_team, command_path, in_channel):
    ctx = pr_team
    worker = thread('outside', ctx.root, 3.0)
    if in_channel:
        ctx.comms.registry.register(replace(worker, tags=frozenset({'comms'})))
    wire(ctx.root).channels.create_tag('comms')
    before = ctx.comms.registry.require(worker.name)
    audience = VerdictAudience((ctx.actor_name, worker.name, worker.name))
    text = 'Reviewed the actual holder without enrolling it in a channel.'
    if command_path:
        primary = ctx.published(audience, text)
        assert primary.target == '#comms'
    else:
        audience.publish(ctx.comms.goals, ctx.incarnation, text)
    messages = tuple(message for message in ctx.comms.bus.bus.message_history()
                     if text in message.body)
    assert tuple(message.target for message in messages) == (
        ('#comms',) if in_channel else ('#comms', worker.name))
    reached = tuple(tuple(recipient.canonical_thread
                          for recipient in ctx.comms.bus.bus.delivery(message.seq).recipients)
                    for message in messages)
    assert (worker.name in reached[0]) == in_channel
    if not in_channel:
        assert reached[1] == (worker.name,)
        assert '@outside' not in messages[0].body
    assert ctx.comms.registry.require(worker.name).tags == before.tags


def test_problem_and_send_share_field_refusals_and_record_only_valid_documents(pr_team):
    ctx = pr_team.model_copy(update={
        'repos': (*pr_team.repos, Repo.of(Path(__file__).resolve().parents[1])),
    })
    ctx.comms.registry.register(thread('worker', ctx.root, 2.0))
    wire(ctx.root).channels.create_tag('comms')
    RequestAddVerb(text='Repair the copied order workflow without changing original retained state').run(ctx)
    now = time.time()
    planned = replace(order(ctx.repos[0]),
        check=OrderCheck(ctx.repos[0].checkout, 'false'),
        at=RecordedEventTime(now), first_call_deadline=RecordedEventTime(now + 120))
    document = OrderFile(planned,
        'The copied workflow still contains an unfinished decision that prevents completion',
        'This is stupid because a stale decision prevents the existing owner from finishing',
        unplanned_reason='This isolated workflow verifies order recording rather than advancing the production plan.')
    path = ctx.root / 'order.json'
    wrong_fields = (
        (('defect',), '', 'defect'),
        (('why_stupid',), '', 'why_stupid'),
        (('order', 'scope'), {'kind': 'fix', 'shape': {'parents': [], 'members': []}}, 'parents'),
        (('order', 'check', 'command'), 'git checkout main', 'checkout'),
        (('order', 'edits'), [], 'edits'),
        (('order', 'banned'), [], 'banned'),
        (('order', 'report'), '', 'order text'),
        (('order', 'run'), {'kind': 'not-a-run'}, 'not-a-run'),
        (('slop',), [{'pattern': 'NOT-A-PATTERN'}], 'slop'),
    )
    for command in ('problem', 'send'):
        for fields, value, error in wrong_fields:
            payload = FieldCodec.encode(document)
            target = payload
            for field in fields[:-1]:
                target = target[field]
            target[fields[-1]] = value
            path.write_text(json.dumps(payload))
            before = tuple(ctx.todos())
            args = (['problem', str(path), '--to', 'worker', '--where', planned.owner.to_wire()]
                    if command == 'problem' else ['send', 'worker', str(path), '--clean'])
            with pytest.raises(SystemExit, match=error):
                main(args, ctx)
            assert tuple(ctx.todos()) == before
        path.write_text(json.dumps(FieldCodec.encode(document)))
        if command == 'problem':
            main(['problem', str(path), '--to', 'worker', '--where', planned.owner.to_wire()], ctx)
            created, = ctx.todos()
            assert created.holder == 'worker' and created.strike_count == 0
            document = replace(document, problems=(created.id,))
            original_message = created.latest_message
        else:
            main(['send', 'worker', str(path), '--clean'], ctx)
            resent, = ctx.todos()
            assert resent.holder == 'worker' and resent.strike_count == 0
            assert resent.latest_message != original_message
            main(['send', 'worker', str(path), '--reassign',
                  'The old attempt failed before recording the required source change'], ctx)
            assert ctx.comms.goals.todos.get(created.id).strike_count == 0
            main(['send', 'worker', str(path)], ctx)
            assert ctx.comms.goals.todos.get(created.id).strike_count == 1
            main(['send', 'worker', str(path)], ctx)
            assert ctx.comms.goals.todos.get(created.id).strike_count == 1


def test_concise_order_prose_and_judge_roast_fix_do_not_require_word_counts_or_magic_strings(pr_team):
    planned = order(pr_team.repos[0])
    concise = OrderFile(planned, "Copied slop breaks sync.", "Two stores disagree.")
    assert concise.problems_found(clean=False) == []
    assert RoastText.from_text("duplicate state") == "duplicate state"
    assert FixText.from_text("inherit Base") == "inherit Base"
    with pytest.raises(MalformedRecord):
        RoastText.from_text("   ")
    with pytest.raises(MalformedRecord):
        FixText.from_text("")
