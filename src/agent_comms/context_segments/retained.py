"""Original authored retained context, independent of its export producer."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from agent_comms.execution.context_provenance import OwnerProvenance, WireProvenance
from agent_comms.execution.turn_context import ContextSegment
from agent_comms.messaging.exporting import (
    AuthoredSourceScope,
    FullLimit,
    WireExportBoundary,
    WireExportProvenance,
    WireTranscriptExporter,
)
from agent_comms.messaging.retained_task_facts import RetainedTaskFacts
from collections.abc import Mapping
from agent_comms.messaging.exporting import WireExportFormat
from agent_comms.messaging.messages import Message
from agent_comms.nominal.field_codec import FieldCodec


@dataclass(frozen=True, kw_only=True)
class RetainedSegment(ContextSegment):
    retained: RetainedTaskFacts
    scope: AuthoredSourceScope
    boundary: WireExportBoundary

    @classmethod
    def capture(cls, retained: RetainedTaskFacts, owner, registry,
                boundary: WireExportBoundary) -> RetainedSegment:
        source = OwnerProvenance(owner.incarnation, retained.source_digest.value)
        sources = {message.reference: message for fact in retained.facts
                   for message in fact.wire_sources()}
        wording_sources = tuple(message.task.original_wording_context_source(
            retained.original_text_source(message.reference)) for message in sources.values())
        return cls(provenance=tuple(dict.fromkeys((source,
                       *(WireProvenance(ref) for ref in sources), *wording_sources))),
                   retained=retained, boundary=boundary,
                   scope=AuthoredSourceScope(tuple(message.reference for message in
                       retained.current_authored_sources(owner, registry))))

    def text(self) -> str:
        return self.retained.text

    def inspection(self) -> dict[str, object]:
        """Authored constraints retain their exact source and narrower export scope."""
        return dict(kind=type(self), text=self.text(),
                    provenance=self.provenance, input_supplied=False,
                    authored=dict(scope="authored declarations and their original pinned inputs only",
                                  sources=self.scope.sources,
                                  facts=self.retained),
                    export_scope="current authored declarations only; never goal, unpinned input, native artifact or failure state")

    def export(self, destination: Path | str, *, overwrite: bool = False) -> WireExportProvenance:
        """Publish this immutable read's selection through the original writer."""

        selected = sorted((source for fact in self.retained.facts
                           for source in fact.wire_sources()
                           if source.reference in self.scope.sources), key=lambda source: source.seq)
        return WireTranscriptExporter(format=RetainedFormat(self), scope=self.scope,
                                      limit=FullLimit(), boundary=self.boundary).export(
            selected, Path(destination).expanduser(), overwrite=overwrite)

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
