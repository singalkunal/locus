"""Exact preview/grant authority for Gate 3 mutations."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Callable

from locus.contracts.auth_v2 import ContractAuthorityDenied
from locus.contracts.canonical import stable_hash
from locus.contracts.models_v2 import (
    AuthenticatedAgentContextRequest,
    Grant,
    MemoryPromotion,
    MemoryRelation,
)

from .models import MutationPreview


class MutationAuthority:
    """Keeps proposals immutable and grants exact, live, and single use."""

    def __init__(self, clock: Callable[[], datetime], *, policy_revision: int) -> None:
        self._clock = clock
        self._policy_revision = policy_revision
        self._serial = 0
        self._proposals: dict[str, MutationPreview] = {}
        self._grants: dict[str, Grant] = {}
        self._used: set[str] = set()

    def _id(self, kind: str) -> str:
        self._serial += 1
        return f"locus:{kind}:gate3-{self._serial:06d}"

    @staticmethod
    def _scope(principal: AuthenticatedAgentContextRequest, scope: str) -> None:
        if scope not in principal.effective_scopes:
            raise ContractAuthorityDenied(f"missing effective scope: {scope}")

    def propose_correction(
        self,
        principal: AuthenticatedAgentContextRequest,
        *,
        target_memory_id: str,
        replacement: MemoryPromotion,
        relation: MemoryRelation,
        visible_target: str,
        visible_effect: str,
        correction_epoch: int,
        deletion_epoch: int,
    ) -> MutationPreview:
        self._scope(principal, "memory.propose_correction")
        return self._propose(
            principal,
            action="correct",
            target_ids=(target_memory_id,),
            replacement=replacement,
            relations=(relation,),
            closure=(),
            visible_target=visible_target,
            visible_effect=visible_effect,
            correction_epoch=correction_epoch,
            deletion_epoch=deletion_epoch,
        )

    def propose_deletion(
        self,
        principal: AuthenticatedAgentContextRequest,
        *,
        target_ids: tuple[str, ...],
        deletion_closure_ids: tuple[str, ...],
        visible_target: str,
        visible_effect: str,
        correction_epoch: int,
        deletion_epoch: int,
    ) -> MutationPreview:
        self._scope(principal, "memory.propose_deletion")
        return self._propose(
            principal,
            action="delete",
            target_ids=target_ids,
            replacement=None,
            relations=(),
            closure=deletion_closure_ids,
            visible_target=visible_target,
            visible_effect=visible_effect,
            correction_epoch=correction_epoch,
            deletion_epoch=deletion_epoch,
        )

    def _propose(
        self,
        principal: AuthenticatedAgentContextRequest,
        *,
        action: str,
        target_ids: tuple[str, ...],
        replacement: MemoryPromotion | None,
        relations: tuple[MemoryRelation, ...],
        closure: tuple[str, ...],
        visible_target: str,
        visible_effect: str,
        correction_epoch: int,
        deletion_epoch: int,
    ) -> MutationPreview:
        now = self._clock()
        body = {
            "proposal_id": self._id("proposal"),
            "created_at": now,
            "expires_at": now + timedelta(minutes=2),
            "proposing_client_id": principal.client_id,
            "grantee_principal_id": principal.principal_id,
            "action": action,
            "target_ids": target_ids,
            "replacement": replacement,
            "relation_changes": relations,
            "deletion_closure_ids": closure,
            "visible_target": visible_target,
            "visible_effect": visible_effect,
            "destination": "local_memory",
            "policy_revision": self._policy_revision,
            "observed_correction_epoch": correction_epoch,
            "observed_deletion_epoch": deletion_epoch,
            "state": "pending",
        }
        preview = MutationPreview(**body, proposal_hash=stable_hash(body))
        self._proposals[preview.proposal_id] = preview
        return preview

    def issue_grant(
        self,
        principal: AuthenticatedAgentContextRequest,
        *,
        proposal_id: str,
        proposal_hash: str,
    ) -> Grant:
        self._scope(principal, "grant.issue")
        if principal.authenticated_role != "confirmation_principal":
            raise ContractAuthorityDenied("mutation grant requires confirmation principal")
        proposal = self._proposals.get(proposal_id)
        if proposal is None or proposal.proposal_hash != proposal_hash:
            raise ContractAuthorityDenied("grant requires the exact immutable proposal")
        now = self._clock()
        grant = Grant(
            grant_id=self._id("grant"),
            proposal_id=proposal.proposal_id,
            proposal_hash=proposal.proposal_hash,
            issued_at=now,
            expires_at=now + timedelta(minutes=1),
            issuing_principal=principal.principal_id,
            grantee_principal=proposal.grantee_principal_id,
            action=proposal.action,
            target_ids=proposal.target_ids,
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
    ) -> MutationPreview:
        self._scope(principal, "proposal.commit")
        if principal.authenticated_role != "confirmation_principal":
            raise ContractAuthorityDenied("mutation commit requires confirmation principal")
        proposal = self._proposals.get(proposal_id)
        grant = self._grants.get(grant_id)
        if proposal is None or grant is None or grant_id in self._used:
            raise ContractAuthorityDenied("proposal or unused grant is unavailable")
        now = self._clock()
        if now >= proposal.expires_at or now >= grant.expires_at:
            raise ContractAuthorityDenied("proposal or grant expired")
        if (
            proposal.proposal_hash != proposal_hash
            or grant.proposal_hash != proposal_hash
            or grant.proposal_id != proposal.proposal_id
            or grant.action != proposal.action
            or grant.target_ids != proposal.target_ids
            or grant.destination != proposal.destination
        ):
            raise ContractAuthorityDenied("proposal/grant binding mismatch")
        if (
            proposal.observed_correction_epoch != correction_epoch
            or proposal.observed_deletion_epoch != deletion_epoch
        ):
            raise ContractAuthorityDenied("mutation proposal epoch is stale")
        self._used.add(grant_id)
        committed = proposal.model_copy(update={"state": "committed"})
        self._proposals[proposal_id] = committed
        return committed
