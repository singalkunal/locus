"""Deterministic transport identity and exact promotion-grant gate for v2 fixtures."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Callable

from locus.contracts.canonical import stable_hash
from locus.contracts.models_v2 import (
    AuthenticatedAgentContextRequest,
    Grant,
    PromotionProposalPreview,
    WireAgentContextRequest,
)


class ContractAuthorityDenied(ValueError):
    pass


@dataclass(frozen=True)
class FixtureTransportBindingV2:
    client_id: str
    principal_id: str
    authenticated_role: str
    transport_session_ref: str


ROLE_SCOPES_V2 = {
    "ordinary_client": (
        "current.read",
        "memory.search",
        "memory.inspect",
        "memory.propose_save",
        "memory.propose_correction",
        "memory.propose_deletion",
        "policy.evaluate",
    ),
    "acquisition_producer": ("observation.admit",),
    "confirmation_principal": (
        "grant.issue",
        "proposal.commit",
        "reflection.policy.version",
        "reflection.feedback.record",
    ),
    "maintainer": ("memory.admin", "memory.inspect"),
}


class FixtureTransportIdentityResolverV2:
    """Derive fixture identity exclusively from an out-of-band binding handle."""

    def __init__(self) -> None:
        self._bindings = {
            "fixture-binding-codex-v2": FixtureTransportBindingV2(
                client_id="codex",
                principal_id="locus:principal:codex-v2",
                authenticated_role="ordinary_client",
                transport_session_ref="locus:session:codex-v2",
            ),
            "fixture-binding-confirmation-v2": FixtureTransportBindingV2(
                client_id="locus_app",
                principal_id="locus:principal:user-confirmation",
                authenticated_role="confirmation_principal",
                transport_session_ref="locus:session:confirmation-v2",
            ),
            "fixture-binding-producer-v2": FixtureTransportBindingV2(
                client_id="locus_app",
                principal_id="locus:principal:acquisition-v2",
                authenticated_role="acquisition_producer",
                transport_session_ref="locus:session:acquisition-v2",
            ),
        }

    def authenticate(
        self, binding_ref: str, wire_request: WireAgentContextRequest
    ) -> AuthenticatedAgentContextRequest:
        try:
            binding = self._bindings[binding_ref]
        except KeyError as exc:
            raise ContractAuthorityDenied("unrecognized transport binding") from exc
        return AuthenticatedAgentContextRequest(
            wire_request=wire_request,
            client_id=binding.client_id,
            principal_id=binding.principal_id,
            authenticated_role=binding.authenticated_role,
            effective_scopes=ROLE_SCOPES_V2[binding.authenticated_role],
            transport_session_ref=binding.transport_session_ref,
        )


class PromotionAuthorityV2:
    """Immutable preview and single-use exact grant; it never stores memory."""

    def __init__(
        self,
        clock: Callable[[], datetime],
        *,
        policy_revision: int,
        correction_epoch: int,
        deletion_epoch: int,
    ) -> None:
        self._clock = clock
        self._policy_revision = policy_revision
        self._correction_epoch = correction_epoch
        self._deletion_epoch = deletion_epoch
        self._proposals: dict[str, PromotionProposalPreview] = {}
        self._grants: dict[str, Grant] = {}
        self._used_grants: set[str] = set()
        self._serials: dict[str, int] = {}

    def _id(self, kind: str) -> str:
        self._serials[kind] = self._serials.get(kind, 0) + 1
        return f"locus:{kind}:v2-{self._serials[kind]:03d}"

    @staticmethod
    def _require_scope(
        principal: AuthenticatedAgentContextRequest, scope: str
    ) -> None:
        if scope not in principal.effective_scopes:
            raise ContractAuthorityDenied(f"missing effective scope: {scope}")

    def propose(
        self,
        principal: AuthenticatedAgentContextRequest,
        *,
        target_candidate_id: str,
        exact_statement: str,
        evidence_refs: tuple[str, ...],
        visible_target: str,
        visible_effect: str,
    ) -> PromotionProposalPreview:
        self._require_scope(principal, "memory.propose_save")
        if not evidence_refs:
            raise ContractAuthorityDenied("promotion proposal requires evidence")
        created_at = self._clock()
        body = {
            "proposal_id": self._id("proposal"),
            "created_at": created_at,
            "expires_at": created_at + timedelta(minutes=2),
            "proposing_client_id": principal.client_id,
            "grantee_principal_id": principal.principal_id,
            "target_candidate_id": target_candidate_id,
            "exact_statement": exact_statement,
            "evidence_refs": evidence_refs,
            "visible_target": visible_target,
            "visible_effect": visible_effect,
            "destination": "local_memory",
            "policy_decision_id": self._id("policy_decision"),
            "policy_revision": self._policy_revision,
            "observed_correction_epoch": self._correction_epoch,
            "observed_deletion_epoch": self._deletion_epoch,
            "state": "pending",
        }
        proposal = PromotionProposalPreview(**body, proposal_hash=stable_hash(body))
        self._proposals[proposal.proposal_id] = proposal
        return proposal

    def issue_grant(
        self,
        principal: AuthenticatedAgentContextRequest,
        proposal_id: str,
        proposal_hash: str,
    ) -> Grant:
        self._require_scope(principal, "grant.issue")
        if principal.authenticated_role != "confirmation_principal":
            raise ContractAuthorityDenied("grant requires confirmation-principal authority")
        proposal = self._proposals.get(proposal_id)
        if proposal is None or proposal.proposal_hash != proposal_hash:
            raise ContractAuthorityDenied("grant requires the exact immutable proposal")
        issued_at = self._clock()
        grant = Grant(
            grant_id=self._id("grant"),
            proposal_id=proposal.proposal_id,
            proposal_hash=proposal.proposal_hash,
            issued_at=issued_at,
            expires_at=issued_at + timedelta(minutes=1),
            issuing_principal=principal.principal_id,
            grantee_principal=proposal.grantee_principal_id,
            action="promote",
            target_ids=(proposal.target_candidate_id,),
            destination=proposal.destination,
            single_use=True,
        )
        self._grants[grant.grant_id] = grant
        return grant

    def authorize_commit(
        self,
        principal: AuthenticatedAgentContextRequest,
        *,
        proposal_id: str,
        proposal_hash: str,
        grant_id: str,
        correction_epoch: int,
        deletion_epoch: int,
    ) -> PromotionProposalPreview:
        self._require_scope(principal, "proposal.commit")
        if principal.authenticated_role != "confirmation_principal":
            raise ContractAuthorityDenied("promotion commit requires confirmation principal")
        proposal = self._proposals.get(proposal_id)
        grant = self._grants.get(grant_id)
        if proposal is None or grant is None:
            raise ContractAuthorityDenied("proposal or grant is unavailable")
        if grant_id in self._used_grants:
            raise ContractAuthorityDenied("grant is already used")
        if self._clock() >= grant.expires_at or self._clock() >= proposal.expires_at:
            raise ContractAuthorityDenied("proposal or grant expired")
        if (
            proposal.proposal_hash != proposal_hash
            or grant.proposal_hash != proposal_hash
            or grant.proposal_id != proposal.proposal_id
            or grant.target_ids != (proposal.target_candidate_id,)
            or grant.destination != proposal.destination
        ):
            raise ContractAuthorityDenied("proposal/grant binding mismatch")
        if (
            correction_epoch != proposal.observed_correction_epoch
            or deletion_epoch != proposal.observed_deletion_epoch
        ):
            raise ContractAuthorityDenied("promotion proposal epoch is stale")
        self._used_grants.add(grant_id)
        committed = proposal.model_copy(update={"state": "committed"})
        self._proposals[proposal_id] = committed
        return committed
