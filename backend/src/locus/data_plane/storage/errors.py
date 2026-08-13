"""Visible storage failures for the Gate 2 data plane.

The persistence boundary never converts these failures into success or an
unbounded fallback.  The control plane may translate them into its safe error
contract later.
"""

from __future__ import annotations


class StorageError(RuntimeError):
    """Base class for first-party persistence failures."""


class UnsafeSQLiteVersionError(StorageError):
    """The loaded SQLite build cannot prove the WAL-reset fix is present."""


class MissingFTS5Error(StorageError):
    """The required model-free FTS5 projection is unavailable."""


class WriterAlreadyActiveError(StorageError):
    """Another application writer owns the journal lease."""


class StorageBusyError(StorageError):
    """A bounded SQLite lock wait expired."""


class StorageFullError(StorageError):
    """The filesystem or SQLite reported quota exhaustion."""


class IdempotencyConflictError(StorageError):
    """An idempotency key was reused for different canonical input."""


class JournalOrderError(StorageError):
    """A canonical event sequence is missing, duplicated, or out of order."""


class PayloadIntegrityError(StorageError):
    """Evidence or a journal payload failed its declared integrity check."""


class MissingPayloadError(StorageError):
    """Canonical metadata references an evidence envelope that is absent."""


class OrphanPayloadError(StorageError):
    """An evidence envelope has no committed canonical record."""


class CheckpointStarvedError(StorageError):
    """The WAL exceeded its bound and a reader prevented truncation."""


class StaleDeletionGuardError(StorageError):
    """The content-free guard is older than the external deletion watermark."""


class ProjectionError(StorageError):
    """Base class for rebuildable projection failures."""


class ProjectionCorruptError(ProjectionError):
    """The disposable projection failed integrity validation."""


class StaleFrontierError(ProjectionError):
    """Canonical state advanced while a projection was being built."""
