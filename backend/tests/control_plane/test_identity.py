from __future__ import annotations

import pytest

from locus.contracts.models import Operation, WireAgentContextRequest
from locus.control_plane import TransportIdentityResolver


def wire() -> WireAgentContextRequest:
    return WireAgentContextRequest(
        operation=Operation.HEALTH,
        request_id="locus:request:identity-test",
        payload={},
    )


@pytest.mark.parametrize("client", ["locus_app", "codex", "claude_code", "cursor", "hermes"])
def test_identity_and_scopes_are_derived_for_each_client(client: str) -> None:
    principal = TransportIdentityResolver().authenticate(f"fixture-binding-{client}", wire())
    assert principal.client_id == client
    assert principal.authenticated_role == "ordinary_client"
    assert "memory.search" in principal.effective_scopes
    assert "memory.admin" not in principal.effective_scopes
    assert "grant.issue" not in principal.effective_scopes


def test_unknown_transport_binding_is_rejected() -> None:
    with pytest.raises(ValueError, match="unrecognized transport binding"):
        TransportIdentityResolver().authenticate("caller-supplied", wire())
