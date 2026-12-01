"""Private native-UI connection data, independent of the HTTP server and its stores."""

from __future__ import annotations

import http.client
import os
import re
import socket
import ssl
from abc import abstractmethod
from dataclasses import dataclass, field
from pathlib import Path
from typing import Annotated, ClassVar, Self

import aiohttp
from aiohttp.abc import AbstractResolver, ResolveResult
from yarl import URL

from agent_comms.execution.host_platform import HostPlatform
from agent_comms.nominal.field_codec import (
    FieldCodec,
    Id128,
    MalformedRecord,
    NominalSpelling,
    NominalText,
    NullMember,
    PathText,
    RootId,
    SingleFieldValue,
    TaggedRecordMember,
    TaggedUnion,
    TextRepresentation,
)
from agent_comms.storage.private_path import PrivateDirectoryRole, PrivateFileRole
from agent_comms.storage.store_files import ExclusiveDirectoryAtomicFile
from agent_comms.ui_model.observation_wire import WEBSOCKET_CONNECT_TIMEOUT


class UiGrantId(Id128):
    """Public revocation identity; it is not the bearer secret."""


class BearerSecret(NominalText):
    """An opaque HTTP bearer credential, never a command-line argument."""


class BearerSecretText(NominalSpelling[BearerSecret]):
    spelling = re.compile(r"[A-Za-z0-9._~+/-]+=*")


class UrlText(TextRepresentation[URL]):
    @classmethod
    def from_text(cls, value: str) -> URL:
        return URL(value)

    @classmethod
    def encode(cls, value: object) -> str:
        if not isinstance(value, URL):
            raise MalformedRecord("Expected a parsed URL")
        return str(value)


@dataclass(frozen=True)
class HttpsMcpEndpoint(SingleFieldValue):
    """An owner-selected public MCP resource; credentials never enter its URL."""

    url: Annotated[URL, UrlText]

    def __post_init__(self) -> None:
        refusal = "The remote MCP endpoint requires HTTPS and no userinfo, query or fragment."
        with MalformedRecord.refusing(refusal):
            self.url.origin()
            permitted = (
                self.url.with_scheme("https").with_user(None)
                .with_query(None).with_fragment(None)
            )
        if self.url != permitted:
            raise MalformedRecord(refusal)

    def connection(self, context: ssl.SSLContext, timeout: float) -> http.client.HTTPSConnection:
        """A connection to this endpoint's origin, which its validation made absolute."""
        match self.url.host:
            case str() as host:
                return ClientHttpsConnection(
                    host, self.url.port, context=context, timeout=timeout)
        raise MalformedRecord(f"The remote MCP endpoint {self.url} names no host.")


class ClientHttpsConnection(http.client.HTTPSConnection):
    """An HTTPS client connection whose TCP socket detects half-open switches quickly
    and sends small request headers and body in one write instead of two."""

    coalesce_body_bytes = 65536

    def connect_address(self) -> tuple[str, int]:
        return (self.host, self.port)

    def connect(self) -> None:
        raw = socket.create_connection(
            self.connect_address(), self.timeout, self.source_address,
        )
        HostPlatform.current().configure_client_socket(raw)
        self.sock = self._context.wrap_socket(raw, server_hostname=self.host)

    def _send_output(self, message_body=None, encode_chunked: bool = False) -> None:
        if (
            not encode_chunked
            and isinstance(message_body, (bytes, bytearray))
            and len(message_body) <= self.coalesce_body_bytes
        ):
            self._buffer.extend((b"", b""))
            msg = b"\r\n".join(self._buffer) + message_body
            del self._buffer[:]
            self.send(msg)
            return
        super()._send_output(message_body, encode_chunked=encode_chunked)


class DialedConnection(ClientHttpsConnection):
    """Dials one address while verifying the certificate of the name it was given.

    `http.client` resolves the host it verifies, which is the same name: on a tailnet whose
    DNS this machine does not accept, that name resolves to tailscale's public ingress and
    the tailnet-only port there answers nothing (TLS EOF, measured 2026-11-07).
    """

    def __init__(self, host: str, address: str, port: int | None, **options) -> None:
        super().__init__(host, port, **options)
        self.address = address

    def connect_address(self) -> tuple[str, int]:
        return (self.address, self.port)


MCP_PATH = "/mcp"
SHORT_MCP_PATH = f"{MCP_PATH}/short"  # the same protocol, listing only the ShortListed tools
"""Where a connector serves MCP: its own route, the resource its metadata names and the
endpoint a profile points at are one fact. A profile minted for the bare origin posts to /
and is answered 404 (Tristan, 2026-11-07: "i either get 404 or ...")."""


OBSERVE_PATH = "/observe"
"""Where a connector serves the observation socket. A remote UI derives its own URL from the
endpoint and this, so the two spellings cannot drift apart."""


class PinnedResolver(AbstractResolver):
    """Answers every lookup with one address, keeping the asked-for name for TLS.

    aiohttp resolves the URL's host itself, so a client session reaching a tailnet-only
    endpoint by name lands on tailscale's public ingress exactly as `http.client` did
    (Tristan, 2026-11-07: "ClientConnectorError: ts-gaming.tail553874.t..."). The returned
    hostname is what verifies the certificate; the host is what the socket connects to.
    """

    def __init__(self, address: str) -> None:
        self.address = address

    async def resolve(self, host: str, port: int = 0,
                      family: socket.AddressFamily = socket.AF_INET) -> list[ResolveResult]:
        return [ResolveResult(hostname=host, host=self.address, port=port,
                              family=family, proto=0, flags=0)]

    async def close(self) -> None:
        """Nothing is held open to close."""


class EndpointRoute(TaggedUnion, affix="Route"):
    """How this machine reaches a declared endpoint. The endpoint says where a bus is; this
    says how to get there from here, which is the client's fact and not the bus's.

    Both transports ask: the calls go over `http.client` and the observation socket over
    aiohttp, and a route that only taught one of them left the observation resolving a name
    that goes somewhere else.
    """

    @abstractmethod
    def connection(self, endpoint: HttpsMcpEndpoint, context: ssl.SSLContext,
                   timeout: float) -> http.client.HTTPSConnection:
        """A connection to that endpoint by this route."""

    def socket_connector(self, *, ssl: ssl.SSLContext | None = None) -> aiohttp.TCPConnector:
        """The TCP connector reaching the endpoint by this route."""
        return aiohttp.TCPConnector(ssl=ssl if ssl is not None else True)

    def socket_session(
        self,
        *,
        timeout: aiohttp.ClientTimeout = WEBSOCKET_CONNECT_TIMEOUT,
        ssl: ssl.SSLContext | None = None,
    ) -> aiohttp.ClientSession:
        """The session an observation or streamed request opens on, reaching the endpoint by this route."""
        return aiohttp.ClientSession(connector=self.socket_connector(ssl=ssl), timeout=timeout)

    def reaches(self, address: str) -> bool:
        """Whether this route goes to that address, so a UI can tell that a profile it holds
        and a machine the tailnet reports are one bus rather than two rows."""
        return False


@dataclass(frozen=True)
class ResolvedRoute(NullMember, EndpointRoute):
    """Resolve the endpoint's own name, which is what a public endpoint needs and what every
    profile did before an endpoint could be tailnet-only."""

    def connection(self, endpoint: HttpsMcpEndpoint, context: ssl.SSLContext,
                   timeout: float) -> http.client.HTTPSConnection:
        return endpoint.connection(context, timeout)


@dataclass(frozen=True)
class ReachedRoute(TaggedRecordMember, EndpointRoute):
    """Dial this address and verify the endpoint's name against its certificate: the address
    is how the asking machine reached the peer, recorded by the machine that knows it."""

    address: str

    def connection(self, endpoint: HttpsMcpEndpoint, context: ssl.SSLContext,
                   timeout: float) -> http.client.HTTPSConnection:
        match endpoint.url.host:
            case str() as host:
                return DialedConnection(host, self.address, endpoint.url.port,
                                        context=context, timeout=timeout)
        raise MalformedRecord(f"The remote MCP endpoint {endpoint.url} names no host.")

    def socket_connector(self, *, ssl: ssl.SSLContext | None = None) -> aiohttp.TCPConnector:
        return aiohttp.TCPConnector(
            resolver=PinnedResolver(self.address),
            ssl=ssl if ssl is not None else True,
        )

    def reaches(self, address: str) -> bool:
        return self.address == address


UI_GRANT_SECONDS = 7 * 24 * 3600
"""The longest a UI grant lasts. It is minted by the host owner (grant-ui on the host) and
revocable by its ID, so it may outlive an OAuth access token."""


@dataclass(frozen=True)
class ScopedUiGrant:
    """A UI grant record carrying its grant identifier and namespace: the server's stored
    grant and the profile a client holds both are one."""

    grant_id: UiGrantId
    namespace: RootId
    offered_seconds: ClassVar[int] = UI_GRANT_SECONDS
    """What a profile handed to a machine the tailnet admitted lasts (`offer-ui`), and what a
    renewal lasts: the longest a grant may, since tailscale vouched for the caller and an
    expired grant cannot ask for a new one through the connector it was refused by (Tristan,
    2026-11-07: a bus on his own tailnet should just connect). The holder renews against the
    same number, so the server's issue and the client's schedule cannot disagree."""


class IssueTime(TaggedUnion, affix="Issue"):
    """When a UI grant was issued, as far as its record says: where half its life falls."""

    @abstractmethod
    def halfway(self, expires_at: float, offered_seconds: int) -> float:
        """The moment past which a grant expiring at ``expires_at`` is due for renewal."""


@dataclass(frozen=True)
class UnrecordedIssue(NullMember, IssueTime):
    """A grant issued before grants recorded when (the phone's week-long profile among them).
    Its lifetime is unknown, so it is taken to be the offered week, which those were."""

    def halfway(self, expires_at: float, offered_seconds: int) -> float:
        return expires_at - offered_seconds / 2


@dataclass(frozen=True)
class RecordedIssue(TaggedRecordMember, IssueTime):
    issued_at: float

    def halfway(self, expires_at: float, offered_seconds: int) -> float:
        return self.issued_at + (expires_at - self.issued_at) / 2


@dataclass(frozen=True, kw_only=True)
class GrantIssue:
    """When a grant was issued: the server's stored grant and the credential it hands out
    carry the same fact."""

    issued: IssueTime = UnrecordedIssue()


@dataclass(frozen=True)
class UiGrant(GrantIssue, ScopedUiGrant):
    """Which UI grant was issued, for which bus root, when, and when it expires."""

    expires_at: float

    def renewal_due(self, now: float) -> bool:
        """Past half its own lifetime, so the holder renews while this grant still answers: an
        expired one is refused before any tool runs (2026-11-30, every phone request answered
        401). An hour-long grant is due after half an hour, not at once: due at once, a
        short grant became a self-renewing week the moment its client connected, and a second
        process on the same profile met the revoked original (the APK's shipped run)."""
        return now >= self.issued.halfway(self.expires_at, self.offered_seconds)


@dataclass(frozen=True)
class UiCredential(UiGrant):
    """The one returned secret and immutable issuance facts, not client-side authority."""

    token: BearerSecret = field(repr=False)


@dataclass(frozen=True)
class UiConnectionProfile:
    """Local UI configuration. The server still decides expiry, scope and revocation."""

    endpoint: HttpsMcpEndpoint
    credential: UiCredential
    route: EndpointRoute = ResolvedRoute()
    """How this machine reaches that endpoint; resolving its name unless told otherwise."""

    def connection(self, context: ssl.SSLContext, timeout: float) -> http.client.HTTPSConnection:
        """A connection to this profile's bus, by the route it was held with."""
        return self.route.connection(self.endpoint, context, timeout)

    def write_new(self, path: Path) -> Path:
        """Publish privately and atomically; never replace an existing credential."""
        path = path.expanduser()
        path = path.parent.resolve() / path.name
        PrivateDirectoryRole.make_parents(path.parent)
        refusal = ValueError("The UI profile requires an owner-only private directory")
        with PrivateDirectoryRole.reading(path.parent, refusal) as directory:
            ExclusiveDirectoryAtomicFile(path=path, directory=directory).write_text(
                FieldCodec.compact(FieldCodec.encode(self), allow_nan=False))
        return path

    @classmethod
    def read(cls, path: Path) -> Self:
        """Decode once from a private regular file, without following a leaf symlink."""
        with PrivateFileRole.stream(
            path.expanduser(), ValueError("The UI profile is not a private credential file"),
        ) as source:
            return FieldCodec.decode(cls, FieldCodec.parse(source.read().decode("utf-8")))


@dataclass(frozen=True)
class UiGrantSummary(UiGrant):
    """Safe console output: the credential itself exists only in the private profile."""

    profile: Annotated[Path, PathText]
