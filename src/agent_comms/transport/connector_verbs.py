"""Connector CLI verb base and endpoint options, independent of the HTTP/forkserver server."""

from __future__ import annotations

import argparse
from abc import abstractmethod
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, ClassVar, Self

from agent_comms.cli_verbs.declared_verb import DeclaredOptions, DeclaredVerb
from agent_comms.host_services import HostService
from agent_comms.nominal.field_codec import Argument, FieldCodec, PathText
from agent_comms.planning.command import Command
from agent_comms.transport.connector_store import ConnectorStore


LOOPBACK = "127.0.0.1"
PORT = 18766


@dataclass(frozen=True, kw_only=True)
class ConnectorRootFields(DeclaredOptions):
    """Shared `--root` option declaration for connector verbs and systemd endpoints."""

    root: Annotated[
        Path,
        PathText,
        Argument(flags=("--root",), options={"help": "Explicit Comms root"}),
    ]


@dataclass(frozen=True, kw_only=True)
class ServeEndpoint(ConnectorRootFields):
    """Concrete endpoint CLI options shared by systemd service management and `ConnectorOptions`."""

    program: ClassVar[str] = "agent-comms-connector"
    serve_name: ClassVar[str] = "serve"

    port: Annotated[
        int,
        Argument(
            flags=("--port",), options={"help": "The loopback port it listens on"}
        ),
    ] = PORT
    issuer: Annotated[
        str,
        Argument(
            flags=("--issuer",), options={"help": "Public origin the OAuth metadata names"}
        ),
    ] = f"http://{LOOPBACK}:{PORT}"

    @classmethod
    def parse_serve(cls, argv: Sequence[str]) -> Self:
        parser = argparse.ArgumentParser(prog=cls.program)
        subparsers = parser.add_subparsers(dest="command", required=True)
        serve_parser = subparsers.add_parser(cls.serve_name)
        cls.add_arguments(serve_parser)
        return cls.from_arguments(parser.parse_args(argv))

    def _option_arguments(self) -> tuple[str, ...]:
        return tuple(
            word
            for plan in FieldCodec.field_plans(type(self))
            for word in (
                Argument.declared(plan.annotation).flags_for(plan.name)[0],
                str(plan.current(self)),
            )
        )

    def command_arguments(self) -> tuple[str, ...]:
        return (self.serve_name, *self._option_arguments())


class ConnectorVerb(
    DeclaredVerb, Command[ConnectorStore, int | str],
    affix="Verb", discovery_package=HostService.__module__,
):
    """One connector command: its options are its fields, and its parser comes from them."""

    program: ClassVar[str] = ServeEndpoint.program

    @abstractmethod
    def apply(self, ctx: ConnectorStore) -> int | str: ...

    @classmethod
    def tool(cls) -> str:
        return cls.program


@dataclass(frozen=True, kw_only=True)
class ConnectorRootOptions(ConnectorRootFields, ConnectorVerb, declared_name=None):
    """A connector verb taking `--root`."""


@dataclass(frozen=True, kw_only=True)
class ConnectorOptions(ServeEndpoint, ConnectorRootOptions, declared_name=None):
    """The endpoint's CLI fields and their declared argument spelling."""

    def command_arguments(self) -> tuple[str, ...]:
        return (self.declared_name, *self._option_arguments())
