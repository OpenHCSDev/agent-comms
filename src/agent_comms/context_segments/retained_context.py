"""Build a turn's saved context from one checked read of its authored records."""

from collections.abc import Mapping
from dataclasses import dataclass

from agent_comms.context_segments.retained import RetainedSegment
from agent_comms.messaging.exporting import WireExportFormat
from agent_comms.messaging.messages import Message
from agent_comms.nominal.field_codec import FieldCodec


@dataclass(frozen=True)
class RetainedFormat(WireExportFormat):
    """Write instruction text using the checked record that supplied its wording."""

    segment: RetainedSegment

    def header_payload(self, header: Mapping[str, object]) -> Mapping[str, object]:
        return header

    def format_header(self, encoded_metadata: str, header: Mapping[str, object]) -> str:
        del header
        return (
            "# Authored retained context\n"
            f"# metadata: {encoded_metadata}\n\n"
        )

    def row(self, message: Message) -> bytes:
        original = self.segment.retained.original_text_source(message.reference)
        provenance = dict(declaration=FieldCodec.encode(message.reference),
                          **message.task.original_wording_provenance(original),
                          task=FieldCodec.encode(message.task))
        return (f"# source: {self.json_record(provenance)}\n"
                + message.task.original_wording(original) + "\n\n").encode()
