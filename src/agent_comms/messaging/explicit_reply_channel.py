"""Channels whose selected work does not automatically publish a final reply."""


class ExplicitReplyChannel:
    def require_explicit_selected_reply(self) -> None:
        """A reply here must be an explicit send, not automatic completion."""
