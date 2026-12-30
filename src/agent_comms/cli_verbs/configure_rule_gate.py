from __future__ import annotations

from dataclasses import dataclass
from typing import Self

from agent_comms.cli_verbs.cli_verb import CliBus
from agent_comms.cli_verbs.cli_verb import NamedCliCommand
from agent_comms.cli_verbs.cli_command import TargetActionCommand
from agent_comms.cli_verbs.rule_gate import RuleGateCommand, ThreadRuleGateConfiguredResult
from agent_comms.execution.native_arguments import NativeArguments
from agent_comms.messaging.channel_targets import SurroundingChannel
from python_introspect.nominal.field_codec import FieldCodec
from agent_comms.registry.agent_settings import AgentSettings, setting_group
from agent_comms.registry.agent_settings_wire import ThreadSettingsScope
from agent_comms.registry.catalog_document import CatalogAccess
from agent_comms.registry.thread_status import ThreadStatus
from agent_comms.registry.threads import Thread
from agent_comms.team.rule_deal import RuleGateSettings, UndealtRecord


@dataclass(frozen=True, kw_only=True)
class ThreadRuleGateCliCommand(NamedCliCommand, RuleGateCommand,
                              TargetActionCommand[ThreadRuleGateConfiguredResult],
                              declared_name="configure-rule-gate"):
    """Edit a thread's rule gate in its Settings scope. Every backend's deal applies that scope
    live when it reads its record, so the edit reaches a Pi, Antigravity or Claude CLI session
    without touching the record."""

    menu_label = "Rule gate"

    @classmethod
    def thread_bindings(cls, comms: CliBus, thread: Thread, status: ThreadStatus,
                        channel: SurroundingChannel, *, catalog: CatalogAccess) -> tuple[Self, ...]:
        return (cls(name=thread.name, **RuleGateSettings.field_values(cls.effective(comms, thread))),)

    @staticmethod
    def effective(comms: CliBus, thread: Thread) -> RuleGateSettings:
        """The thread's settings as its Settings scope resolves them over its model's defaults."""
        provider = thread.model.native(NativeArguments(())).provider_type
        return RuleGateSettings.capture(AgentSettings.at(comms.root).apply_rule_gate_overrides(
            UndealtRecord().for_model(provider),
            ThreadSettingsScope(thread.project_path.name, thread.name),
        ))

    def apply(self, ctx: CliBus) -> ThreadRuleGateConfiguredResult:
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
        return ThreadRuleGateConfiguredResult(thread.name, self.effective(ctx, thread))
