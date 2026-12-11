"""One HUD row retains its presentation role until a reader chooses a format."""

from dataclasses import dataclass

from rich.text import Text

from agent_comms.task_attachments.disclosure_text import HudTone, PlainTone


@dataclass(frozen=True)
class HudLine:
    text: str
    tone: type[HudTone] = PlainTone

    def __rich__(self) -> Text:
        return Text(self.text, style=self.tone.style)

    def terminal_text(self, colour: bool) -> str:
        return self.tone.paint(self.text, colour)
