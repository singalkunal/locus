"""Gate 5 composition over public Gate 2-4 seams only."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from locus.context_plane import ContextCompilerV2
from locus.control_plane import (
    GovernedRetrievalServiceV2,
    LocalTransportBindingV2,
    RetrievalPolicyV2,
    TransportIdentityResolverV2,
)
from locus.data_plane.correctness import PersistentMemoryCorrectnessPlane
from locus.data_plane.correctness.testing import (
    DeterministicErasableFakeKeyProviderNotKeychain,
)
from locus.data_plane.retrieval import WriterRetrievalAdapter
from locus.data_plane.storage import CanonicalJournalWriter, DeletionGuard, EvidenceVault
from locus.data_plane.storage.testing import (
    DeterministicFakeEnvelopeNotCryptography,
    InMemoryFakeDeletionWatermarkNotKeychain,
)

from .fake_agent import DeterministicFakeAgentSessionAdapter


class DeterministicGate5Clock:
    def __init__(self, value: datetime) -> None:
        self.value = value

    def __call__(self) -> datetime:
        return self.value

    def set(self, value: datetime) -> None:
        if value < self.value:
            raise ValueError("Gate 5 fixture clock cannot move backwards")
        self.value = value


@dataclass
class Gate5Runtime:
    root: Path
    clock: DeterministicGate5Clock
    writer: CanonicalJournalWriter
    correctness: PersistentMemoryCorrectnessPlane
    identities: TransportIdentityResolverV2
    governance: GovernedRetrievalServiceV2
    fake_agent: DeterministicFakeAgentSessionAdapter

    @classmethod
    def open(cls, root: Path, clock: DeterministicGate5Clock) -> "Gate5Runtime":
        root.mkdir(parents=True, exist_ok=True)
        vault = EvidenceVault(
            root / "blobs",
            envelope=DeterministicFakeEnvelopeNotCryptography(),
            key_provider=DeterministicErasableFakeKeyProviderNotKeychain(),
        )
        guard = DeletionGuard(
            root / "recovery" / "deletions.log",
            watermark=InMemoryFakeDeletionWatermarkNotKeychain(),
        )
        writer = CanonicalJournalWriter(root, vault=vault, deletion_guard=guard)
        correctness = PersistentMemoryCorrectnessPlane(writer, clock)
        identities = TransportIdentityResolverV2(
            (
                LocalTransportBindingV2(
                    binding_ref="gate5-native-destination-binding",
                    client_id="codex",
                    principal_id="locus:principal:gate5-fake-codex",
                    authenticated_role="ordinary_client",
                    transport_session_ref="locus:session:gate5-native-push",
                ),
                LocalTransportBindingV2(
                    binding_ref="gate5-native-producer-binding",
                    client_id="locus_app",
                    principal_id="locus:principal:gate5-acquisition",
                    authenticated_role="acquisition_producer",
                    transport_session_ref="locus:session:gate5-acquisition",
                ),
                LocalTransportBindingV2(
                    binding_ref="gate5-native-confirmation-binding",
                    client_id="locus_app",
                    principal_id="locus:principal:gate5-confirmation",
                    authenticated_role="confirmation_principal",
                    transport_session_ref="locus:session:gate5-confirmation",
                ),
            )
        )
        adapter = WriterRetrievalAdapter(writer, correctness)
        governance = GovernedRetrievalServiceV2(
            writer,
            adapter,
            ContextCompilerV2(clock),
            clock,
            policy=RetrievalPolicyV2(policy_revision=1),
        )
        return cls(
            root=root,
            clock=clock,
            writer=writer,
            correctness=correctness,
            identities=identities,
            governance=governance,
            fake_agent=DeterministicFakeAgentSessionAdapter(clock),
        )

    def close(self) -> None:
        self.writer.close()
