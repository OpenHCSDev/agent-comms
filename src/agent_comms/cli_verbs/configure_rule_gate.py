from __future__ import annotations

from dataclasses import dataclass
from typing import Self

from agent_comms.cli_verbs.cli_verb import CliBus
from agent_comms.cli_support.named import NamedCliCommand
from agent_comms.cli_verbs.cli_command import TargetActionCommand
from agent_comms.cli_verbs.rule_gate import RuleGateCommand, RuleGateConfiguredResult
from agent_comms.messaging.channel_targets import SurroundingChannel
from agent_comms.nominal.field_codec import FieldCodec
from agent_comms.registry.agent_settings import AgentSettings, setting_group
from agent_comms.registry.agent_settings_wire import ThreadSettingsScope
from agent_comms.registry.catalog_document import CatalogAccess
from agent_comms.registry.thread_status import ThreadStatus
from agent_comms.registry.threads import Thread
from agent_comms.team.pi_rule_gate import PiThreadGate
from agent_comms.team.rule_deal import RuleDeal, RuleGateSettings


@dataclass(frozen=True, kw_only=True)
class ThreadRuleGateCliCommand(NamedCliCommand, RuleGateCommand,
                              TargetActionCommand[RuleGateConfiguredResult],
                              declared_name="configure-rule-gate"):
    menu_label = "Rule gate"
    @classmethod
    def thread_bindings(cls, comms: CliBus, thread: Thread, status: ThreadStatus,
                        channel: SurroundingChannel, *, catalog: CatalogAccess) -> tuple[Self, ...]:
        deal = thread.backend.thread_rule_gate(comms, thread)
        if deal is None or not deal.record.exists():
            return ()
        return (cls(name=thread.name, **RuleGateSettings.field_values(deal.current())),)

    def deal(self, ctx: CliBus) -> RuleDeal:
        thread = ctx.registry.require(self.name)
        gate = thread.backend.thread_rule_gate(ctx, thread)
        return PiThreadGate.of(ctx, thread) if gate is None else gate

    def apply(self, ctx: CliBus) -> RuleGateConfiguredResult:
        thread = ctx.registry.require(self.name)
        settings = RuleGateSettings.capture(self)
        group = setting_group(RuleGateSettings)
        AgentSettings.at(ctx.root).update_scope(
            ThreadSettingsScope(thread.project_path.name, thread.name),
            {
                f"{group.name}.{name}": FieldCodec.encode(getattr(settings, name), plan.annotation)
                for name, plan in group.plans.items()
            },
        )
        return super().apply(ctx)
