"""Out-of-band local transport identity bindings for production v2 retrieval."""

from __future__ import annotations

from dataclasses import dataclass

from locus.contracts.auth_v2 import ContractAuthorityDenied, ROLE_SCOPES_V2
from locus.contracts.models_v2 import (
    AuthenticatedAgentContextRequest,
    AuthenticatedRole,
    WireAgentContextRequest,
)


@dataclass(frozen=True)
class LocalTransportBindingV2:
    binding_ref: str
    client_id: str
    principal_id: str
    authenticated_role: AuthenticatedRole
    transport_session_ref: str


class TransportIdentityResolverV2:
    """Resolves a server-owned channel binding; wire JSON never selects it."""

    def __init__(self, bindings: tuple[LocalTransportBindingV2, ...]) -> None:
        if not bindings or len({item.binding_ref for item in bindings}) != len(bindings):
            raise ValueError("transport bindings must be nonempty and unique")
        self._bindings = {item.binding_ref: item for item in bindings}

    def authenticate(
        self,
        binding_ref: str,
        wire_request: WireAgentContextRequest,
    ) -> AuthenticatedAgentContextRequest:
        try:
            binding = self._bindings[binding_ref]
            scopes = ROLE_SCOPES_V2[binding.authenticated_role]
        except KeyError as error:
            raise ContractAuthorityDenied("unrecognized transport binding") from error
        return AuthenticatedAgentContextRequest(
            wire_request=wire_request,
            client_id=binding.client_id,
            principal_id=binding.principal_id,
            authenticated_role=binding.authenticated_role,
            effective_scopes=scopes,
            transport_session_ref=binding.transport_session_ref,
        )
