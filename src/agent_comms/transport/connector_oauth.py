"""Connector OAuth grant, client registration, and metadata records."""

from __future__ import annotations

import base64
import hashlib
import secrets
import time
from abc import abstractmethod
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from typing import ClassVar, Literal, Self, get_args

from aiohttp import web
from metaclass_registry.declared_family import DeclaredFamily, UnknownFamilyMember

from python_introspect.nominal.field_codec import FieldCodec, MalformedRecord
from agent_comms.storage.locked_store import DocumentChange
from agent_comms.transport.connector_store import (
    ConfidentialOAuthClient,
    ConnectorGrants,
    IssuedTokens,
    OAuthClientId,
    OAuthRedirectUri,
    PublicOAuthClient,
    RegisteredClient,
    digest,
)
from agent_comms.transport.mcp_wire import declared


@dataclass
class OAuthError(Exception):
    """An OAuth refusal owns its RFC 6749 response as well as its exception text."""

    error: str
    error_description: str

    def __post_init__(self) -> None:
        super().__init__(self.error_description)

    def response(self) -> web.Response:
        return web.json_response(FieldCodec.encode_record(self), status=400)


TokenEndpointAuthMethod = Literal["none", "client_secret_post", "client_secret_basic"]


@dataclass(frozen=True)
class ClientRegistration:
    """An OAuth client declares its callbacks and token-endpoint authentication method."""

    redirect_uris: tuple[OAuthRedirectUri, ...]
    client_name: str = "unnamed client"
    token_endpoint_auth_method: TokenEndpointAuthMethod = "none"

    def __post_init__(self) -> None:
        if not self.redirect_uris or len(set(self.redirect_uris)) != len(self.redirect_uris):
            raise MalformedRecord("OAuth client registration requires distinct redirect URIs.")

    def issued(
        self, client_id: OAuthClientId, issued_at: int,
    ) -> tuple[RegisteredClient, ClientRegistrationReply]:
        """Issue the registered client and the response member required by its method."""

        common = dict(
            client_id=client_id, client_id_issued_at=issued_at,
            client_name=self.client_name, redirect_uris=self.redirect_uris,
            token_endpoint_auth_method=self.token_endpoint_auth_method,
        )
        if self.token_endpoint_auth_method == "none":
            return (
                RegisteredClient(self.client_name, self.redirect_uris, PublicOAuthClient()),
                ClientRegistrationReply(**common),
            )
        secret = secrets.token_urlsafe(32)
        return (
            RegisteredClient(
                self.client_name, self.redirect_uris, ConfidentialOAuthClient(digest(secret)),
            ),
            ConfidentialClientRegistrationReply(
                **common, client_secret=secret, client_secret_expires_at=0,
            ),
        )


@dataclass(frozen=True, kw_only=True)
class TokenGrant(DeclaredFamily, affix="Grant"):
    family_discriminator: ClassVar[str] = "grant_type"
    client_id: OAuthClientId
    client_secret: str = ""
    resource: str = ""

    @classmethod
    def received(cls, form: Mapping[str, object]) -> Self:
        """The grant a form names, read from that grant's own fields: an OAuth peer may
        send parameters this server does not read, as `register` and `authorize` allow."""
        tag = cls.family_discriminator
        try:
            member = cls.member_named(form.get(tag))
        except UnknownFamilyMember as error:
            raise OAuthError("unsupported_grant_type", str(error)) from error
        return FieldCodec.decode(cls, {tag: form[tag], **declared(member, form)})

    @abstractmethod
    def redeemed(self, grants: ConnectorGrants) -> ConnectorGrants:
        """The grants with this credential spent; refuses a credential it does not hold."""

    def exchange(self, grants: ConnectorGrants) -> DocumentChange[ConnectorGrants, IssuedTokens]:
        try:
            client = grants.clients[self.client_id]
        except KeyError as error:
            raise OAuthError("invalid_client", "The OAuth client credentials are invalid.") from error
        if not client.accepts_secret(self.client_secret):
            raise OAuthError("invalid_client", "The OAuth client credentials are invalid.")
        return self.redeemed(grants).issued(self.client_id)


@dataclass(frozen=True, kw_only=True)
class AuthorizationCodeGrant(TokenGrant):
    code: str
    code_verifier: str
    redirect_uri: OAuthRedirectUri

    def redeemed(self, grants: ConnectorGrants) -> ConnectorGrants:
        challenge = (
            base64.urlsafe_b64encode(hashlib.sha256(self.code_verifier.encode()).digest())
            .rstrip(b"=")
            .decode()
        )
        try:
            issued = grants.codes[digest(self.code)]
        except KeyError as error:
            raise OAuthError(
                "invalid_grant", "The code is unknown, expired or not this client's."
            ) from error
        if not issued.redeemed_by(self.client_id, challenge, self.redirect_uri, time.time()):
            raise OAuthError("invalid_grant", "The code is unknown, expired or not this client's.")
        return replace(grants, codes={k: v for k, v in grants.codes.items() if v is not issued})


@dataclass(frozen=True, kw_only=True)
class RefreshTokenGrant(TokenGrant):
    refresh_token: str

    def redeemed(self, grants: ConnectorGrants) -> ConnectorGrants:
        refresh = dict(grants.refresh)
        if refresh.pop(digest(self.refresh_token), None) != self.client_id:
            raise OAuthError(
                "invalid_grant", "The refresh token is unknown, revoked or not this client's."
            )
        return replace(grants, refresh=refresh)


@dataclass(frozen=True)
class ResourceMetadata:
    resource: str
    authorization_servers: tuple[str, ...]
    bearer_methods_supported: tuple[str, ...] = ("header",)


@dataclass(frozen=True)
class ServerMetadata:
    issuer: str
    authorization_endpoint: str
    token_endpoint: str
    registration_endpoint: str
    response_types_supported: tuple[str, ...] = ("code",)
    grant_types_supported: tuple[str, ...] = field(default_factory=TokenGrant.names)
    code_challenge_methods_supported: tuple[str, ...] = ("S256",)
    token_endpoint_auth_methods_supported: tuple[str, ...] = get_args(TokenEndpointAuthMethod)
    authorization_response_iss_parameter_supported: bool = True


@dataclass(frozen=True, kw_only=True)
class ClientRegistrationReply(ClientRegistration):
    client_id: OAuthClientId
    client_id_issued_at: int
    grant_types: tuple[str, ...] = field(default_factory=TokenGrant.names)
    response_types: tuple[str, ...] = ("code",)


@dataclass(frozen=True, kw_only=True)
class ConfidentialClientRegistrationReply(ClientRegistrationReply):
    client_secret: str = field(repr=False)
    client_secret_expires_at: Literal[0] = 0


@dataclass(frozen=True)
class RegisteredClientCredential:
    """The static client credential returned once; storage retains only its digest."""

    client_id: OAuthClientId
    client_secret: str = field(repr=False)
