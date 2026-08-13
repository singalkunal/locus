"""Synthetic transport-derived identity bindings used by Phase 1 conformance."""

from __future__ import annotations

from dataclasses import dataclass

from locus.contracts.models import (
    AuthenticatedAgentContextRequest,
    Role,
    WireAgentContextRequest,
)

ALL_SCOPES = (
    "current.read",
    "grant.issue",
    "memory.admin",
    "memory.assert",
    "memory.inspect",
    "memory.propose_correction",
    "memory.propose_deletion",
    "memory.search",
    "observation.admit",
    "policy.evaluate",
    "proposal.commit",
)


@dataclass(frozen=True)
class TransportBinding:
    binding_ref: str
    client_id: str
    principal_id: str
    role: Role
    session_ref: str


ROLE_SCOPES: dict[Role, tuple[str, ...]] = {
    Role.ORDINARY_CLIENT: (
        "current.read",
        "memory.search",
        "memory.inspect",
        "memory.assert",
        "memory.propose_correction",
        "memory.propose_deletion",
        "policy.evaluate",
    ),
    Role.ACQUISITION_PRODUCER: ("observation.admit",),
    Role.CONFIRMATION_PRINCIPAL: ("grant.issue", "proposal.commit", "policy.evaluate"),
    Role.MAINTAINER: ("memory.admin", "memory.inspect", "policy.evaluate"),
    Role.HEADLESS_FIXTURE: ALL_SCOPES,
}


class TransportIdentityResolver:
    """Resolve a local authenticated channel binding into owned identity and scopes.

    Binding references are out-of-band fixture handles, never accepted from wire JSON.
    """

    def __init__(self) -> None:
        self._bindings: dict[str, TransportBinding] = {}
        for client in ("locus_app", "codex", "claude_code", "cursor", "hermes"):
            self._bindings[f"fixture-binding-{client}"] = TransportBinding(
                binding_ref=f"fixture-binding-{client}",
                client_id=client,
                principal_id=f"locus:principal:{client.replace('_', '-')}-ordinary",
                role=Role.ORDINARY_CLIENT,
                session_ref=f"locus:session:{client.replace('_', '-')}-001",
            )
        self._bindings["fixture-binding-locus-producer"] = TransportBinding(
            binding_ref="fixture-binding-locus-producer",
            client_id="locus_app",
            principal_id="locus:principal:locus-producer",
            role=Role.ACQUISITION_PRODUCER,
            session_ref="locus:session:locus-producer-001",
        )
        self._bindings["fixture-binding-locus-confirmation"] = TransportBinding(
            binding_ref="fixture-binding-locus-confirmation",
            client_id="locus_app",
            principal_id="locus:principal:locus-confirmation",
            role=Role.CONFIRMATION_PRINCIPAL,
            session_ref="locus:session:locus-confirmation-001",
        )
        self._bindings["fixture-binding-maintainer"] = TransportBinding(
            binding_ref="fixture-binding-maintainer",
            client_id="fixture",
            principal_id="locus:principal:fixture-maintainer",
            role=Role.MAINTAINER,
            session_ref="locus:session:fixture-maintainer-001",
        )

    def authenticate(
        self, binding_ref: str, request: WireAgentContextRequest
    ) -> AuthenticatedAgentContextRequest:
        try:
            binding = self._bindings[binding_ref]
        except KeyError as exc:
            raise ValueError("unrecognized transport binding") from exc
        scopes = ROLE_SCOPES[binding.role]
        return AuthenticatedAgentContextRequest(
            wire_request=request,
            client_id=binding.client_id,
            principal_id=binding.principal_id,
            authenticated_role=binding.role,
            effective_scopes=scopes,
            transport_session_ref=binding.session_ref,
        )
