"""First-party Gate 2 persistence and model-free projections."""

from .guard import DeletionGuard, DeletionWatermarkProvider, content_free_id_hash
from .projections import AdjacencyHit, ExactHit, FTSHit, RebuildResult
from .vault import EvidenceEnvelope, EvidenceKeyProvider, EvidenceVault
from .writer import (
    AppendResult,
    CanonicalJournalWriter,
    CheckpointHealth,
    SQLiteEvidence,
    StorageHealth,
)

__all__ = [
    "AdjacencyHit",
    "AppendResult",
    "CanonicalJournalWriter",
    "CheckpointHealth",
    "DeletionGuard",
    "DeletionWatermarkProvider",
    "EvidenceEnvelope",
    "EvidenceKeyProvider",
    "EvidenceVault",
    "ExactHit",
    "FTSHit",
    "RebuildResult",
    "SQLiteEvidence",
    "StorageHealth",
    "content_free_id_hash",
]
