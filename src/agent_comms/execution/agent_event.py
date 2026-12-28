"""The original common observation base, below concrete events and turn phases."""


class AgentEvent:
    """Identity and data for one observation, with its constructor owned by its dataclass."""

    def require_preparation_success(self) -> None:
        pass

    def retain_terminal(self, turn) -> None:
        pass

    def phase_after_acp_inbox[Phase](self, phase: Phase) -> Phase:
        return phase

    def record_tool_observation(self, tool_titles, observe) -> None:
        pass

    def observe_context_used(self, previous: int) -> int:
        return previous
