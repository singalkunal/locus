"""Single-writer canonical SQLite journal for Gate 2."""

from __future__ import annotations

import errno
import json
import os
import sqlite3
import threading
from collections.abc import Callable, Iterable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from locus.contracts.canonical import canonical_bytes, stable_hash
from locus.contracts.models_v2 import (
    ContextEvidence,
    Episode,
    JournalEvent,
    MemoryPromotion,
    MemoryRelation,
)

from .errors import (
    CheckpointStarvedError,
    IdempotencyConflictError,
    JournalOrderError,
    MissingPayloadError,
    OrphanPayloadError,
    PayloadIntegrityError,
    ProjectionCorruptError,
    StorageBusyError,
    StorageFullError,
    UnsafeSQLiteVersionError,
    WriterAlreadyActiveError,
)
from .guard import DeletionGuard
from .normalizer import normalize_locator, normalize_source
from .projections import AdjacencyHit, ExactHit, FTSHit, ProjectionStore, RebuildResult
from .schema import CANONICAL_SCHEMA, PROJECTION_SCHEMA_VERSION, SCHEMA_VERSION
from .vault import EvidenceVault

MINIMUM_SAFE_SQLITE = (3, 51, 3)
MAX_EVENT_BYTES = 512 * 1024
MAX_PAYLOAD_BYTES = 384 * 1024
MAX_DESCRIPTOR_BYTES = 64 * 1024
MAX_EVIDENCE_LOOKUP_IDS = 12
MAX_EVIDENCE_LOOKUP_BYTES = 128 * 1024

FailureInjector = Callable[[str], None]


def _noop_failpoint(_: str) -> None:
    return None


@dataclass(frozen=True)
class SQLiteEvidence:
    version: str
    version_number: int
    wal_reset_fix: Literal[True]
    compile_options: tuple[str, ...]


@dataclass(frozen=True)
class AppendResult:
    seq: int
    event_id: str
    idempotency_key: str
    outcome: Literal["appended", "duplicate"]


@dataclass(frozen=True)
class CheckpointHealth:
    mode: str
    busy_readers: int
    wal_frames: int
    checkpointed_frames: int
    wal_bytes: int
    threshold_bytes: int
    starved: bool


@dataclass(frozen=True)
class StorageHealth:
    journal_frontier: int
    outbox_pending: int
    projection_frontier: int
    projection_state: str
    projection_hash: str
    correction_epoch: int
    deletion_epoch: int
    wal_bytes: int
    sqlite_version: str


@dataclass(frozen=True)
class AtomicAppend:
    """One event and its Gate 3 sidecar in an atomic append group."""

    event: JournalEvent
    payload: Mapping[str, object]
    promotion: MemoryPromotion | None = None
    relation: MemoryRelation | None = None


@dataclass(frozen=True)
class DeletionPurgeResult:
    closure_ids: tuple[str, ...]
    removed_evidence_ids: tuple[str, ...]
    removed_payload_names: tuple[str, ...]
    exact_rows_removed: int
    fts_rows_removed: int
    adjacency_rows_removed: int


@dataclass(frozen=True)
class StoredEvidence:
    """Bounded canonical evidence returned without exposing storage handles."""

    evidence_id: str
    plaintext: str
    source_ref: str
    source_locator: str
    occurred_at: str
    recorded_at: str
    integrity_hash: str
    author_origin: str
    authority_class: str


@dataclass(frozen=True)
class LatestDeliveryState:
    """Content-free latest canonical state for one governed delivery."""

    delivery_id: str
    state: Literal["successful", "indeterminate", "not_sent"]


class CanonicalJournalWriter:
    """Exclusive application writer plus model-free lookup facade.

    SQLite serializes writers too, but that is insufficient to enforce the
    application's one-writer topology.  A non-blocking lock file lease protects
    the journal root, while each SQLite transaction uses ``BEGIN IMMEDIATE`` and
    a bounded busy timeout.
    """

    def __init__(
        self,
        root: Path,
        *,
        vault: EvidenceVault,
        deletion_guard: DeletionGuard,
        failpoint: FailureInjector | None = None,
        busy_timeout_ms: int = 750,
        checkpoint_pages: int = 256,
        wal_max_bytes: int = 8 * 1024 * 1024,
        sqlite_minimum: tuple[int, int, int] = MINIMUM_SAFE_SQLITE,
    ) -> None:
        if not 1 <= busy_timeout_ms <= 10_000:
            raise ValueError("busy timeout must be bounded between 1ms and 10s")
        if not 1 <= checkpoint_pages <= 4096:
            raise ValueError("checkpoint page bound must be between 1 and 4096")
        if wal_max_bytes < 64 * 1024:
            raise ValueError("WAL bound must be at least 64 KiB")

        self.root = root
        self.db_path = root / "journal.sqlite"
        self._vault = vault
        self._deletion_guard = deletion_guard
        self._failpoint = failpoint or _noop_failpoint
        self._busy_timeout_ms = busy_timeout_ms
        self._checkpoint_pages = checkpoint_pages
        self._wal_max_bytes = wal_max_bytes
        self._closed = False
        self._owner_thread = threading.get_ident()
        self._connection: sqlite3.Connection | None = None

        root.mkdir(parents=True, exist_ok=True, mode=0o700)
        os.chmod(root, 0o700)
        self._lease = self._acquire_writer_lease(root / ".writer.lock")
        try:
            self.sqlite_evidence = self._verify_sqlite(sqlite_minimum)
            self._connection = sqlite3.connect(
                self.db_path,
                timeout=busy_timeout_ms / 1000,
                isolation_level=None,
                check_same_thread=True,
            )
            os.chmod(self.db_path, 0o600)
            self._connection.row_factory = sqlite3.Row
            self._configure_connection(self._connection)
            self._initialize_schema()
            self._enable_defensive_mode()
            self._projection = ProjectionStore(
                self._connection,
                evidence_loader=lambda evidence_id, integrity_hash: self._vault.read(
                    evidence_id, integrity_hash
                ).decode("utf-8"),
                is_deleted=self._deletion_guard.contains,
            )
            self._projection.require_fts5()
            self._import_deletion_guard()
            # A process never becomes ready to serve reads when canonical
            # evidence is missing or an uncommitted envelope is present.
            self.verify_payloads()
            projection_state = self._connection.execute(
                "SELECT state FROM projection_state WHERE singleton = 1"
            ).fetchone()[0]
            if projection_state == "active":
                self._projection.validate()
        except Exception:
            if self._connection is not None:
                self._connection.close()
            self._lease.close()
            raise

    @staticmethod
    def _acquire_writer_lease(path: Path):
        import fcntl

        path.touch(mode=0o600, exist_ok=True)
        os.chmod(path, 0o600)
        stream = path.open("r+b", buffering=0)
        try:
            fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as error:
            stream.close()
            if error.errno in {errno.EACCES, errno.EAGAIN}:
                raise WriterAlreadyActiveError("canonical journal writer lease is already held") from error
            raise
        return stream

    @staticmethod
    def _verify_sqlite(minimum: tuple[int, int, int]) -> SQLiteEvidence:
        version = tuple(int(part) for part in sqlite3.sqlite_version.split("."))
        if version < minimum:
            required = ".".join(str(part) for part in minimum)
            raise UnsafeSQLiteVersionError(
                f"SQLite {sqlite3.sqlite_version} is below required WAL-reset-safe {required}; "
                "no fixed-backport attestation was provided"
            )
        connection = sqlite3.connect(":memory:")
        try:
            compile_options = tuple(
                sorted(str(row[0]) for row in connection.execute("PRAGMA compile_options"))
            )
        finally:
            connection.close()
        version_number = version[0] * 1_000_000 + version[1] * 1_000 + version[2]
        return SQLiteEvidence(
            version=sqlite3.sqlite_version,
            version_number=version_number,
            wal_reset_fix=True,
            compile_options=compile_options,
        )

    def _configure_connection(self, connection: sqlite3.Connection) -> None:
        connection.execute(f"PRAGMA busy_timeout={self._busy_timeout_ms}")
        journal_mode = str(connection.execute("PRAGMA journal_mode=WAL").fetchone()[0]).casefold()
        if journal_mode != "wal":
            raise RuntimeError("canonical journal failed to enter WAL mode")
        settings: tuple[tuple[str, str], ...] = (
            ("foreign_keys", "ON"),
            ("synchronous", "FULL"),
            ("fullfsync", "ON"),
            ("checkpoint_fullfsync", "ON"),
            ("wal_autocheckpoint", "0"),
            ("trusted_schema", "OFF"),
            ("recursive_triggers", "OFF"),
            ("temp_store", "MEMORY"),
            ("mmap_size", "0"),
            ("journal_size_limit", str(self._wal_max_bytes)),
            ("cache_size", "-8192"),
        )
        for name, value in settings:
            connection.execute(f"PRAGMA {name}={value}")
        if int(connection.execute("PRAGMA foreign_keys").fetchone()[0]) != 1:
            raise RuntimeError("SQLite foreign keys are not active")
        if int(connection.execute("PRAGMA synchronous").fetchone()[0]) != 2:
            raise RuntimeError("SQLite synchronous mode is not FULL")
        self._page_size = int(connection.execute("PRAGMA page_size").fetchone()[0])

    def _initialize_schema(self) -> None:
        self._connection.executescript(CANONICAL_SCHEMA)
        with self._transaction():
            current = self._connection.execute("PRAGMA user_version").fetchone()[0]
            if current not in {0, SCHEMA_VERSION}:
                raise RuntimeError(f"unsupported canonical schema version {current}")
            self._connection.execute(f"PRAGMA user_version={SCHEMA_VERSION}")
            metadata = {
                "canonical_schema_version": str(SCHEMA_VERSION),
                "projection_schema_version": PROJECTION_SCHEMA_VERSION,
                "sqlite_minimum": ".".join(str(part) for part in MINIMUM_SAFE_SQLITE),
            }
            self._connection.executemany(
                "INSERT OR REPLACE INTO schema_metadata(key, value) VALUES (?, ?)",
                tuple(sorted(metadata.items())),
            )

    def _enable_defensive_mode(self) -> None:
        required = (
            (sqlite3.SQLITE_DBCONFIG_DEFENSIVE, True),
            (sqlite3.SQLITE_DBCONFIG_DQS_DDL, False),
            (sqlite3.SQLITE_DBCONFIG_DQS_DML, False),
            (sqlite3.SQLITE_DBCONFIG_ENABLE_LOAD_EXTENSION, False),
            (sqlite3.SQLITE_DBCONFIG_ENABLE_QPSG, True),
            (sqlite3.SQLITE_DBCONFIG_TRUSTED_SCHEMA, False),
            (sqlite3.SQLITE_DBCONFIG_WRITABLE_SCHEMA, False),
        )
        for setting, value in required:
            self._connection.setconfig(setting, value)
            if bool(self._connection.getconfig(setting)) is not value:
                raise RuntimeError(f"SQLite defensive setting {setting} was not applied")

    @staticmethod
    def _guard_id_hashes(entries: Iterable[Mapping[str, object]]) -> tuple[str, ...]:
        return tuple(
            sorted(
                {
                    str(item)
                    for entry in entries
                    for item in entry.get("id_hashes", ())
                }
            )
        )

    def _import_deletion_guard(self) -> None:
        entries = self._deletion_guard.entries()
        guard_epoch = max((int(item["epoch"]) for item in entries), default=0)
        guard_hash = entries[-1]["entry_hash"] if entries else None
        row = self._connection.execute(
            "SELECT deletion_epoch FROM deletion_guard_frontier WHERE singleton = 1"
        ).fetchone()
        canonical_epoch = int(row[0])
        roots = tuple(
            item for item in self._known_owned_ids() if self._deletion_guard.contains(item)
        )
        closure = self.deletion_closure(roots) if roots else ()
        projection_state = self._connection.execute(
            "SELECT state FROM projection_state WHERE singleton = 1"
        ).fetchone()[0]
        if guard_epoch > canonical_epoch or closure:
            with self._transaction():
                self._connection.execute(
                    "UPDATE deletion_guard_frontier SET deletion_epoch = ?, guard_hash = ? WHERE singleton = 1",
                    (guard_epoch, guard_hash),
                )
                if closure:
                    self._purge_canonical_sidecars(closure)
                if projection_state == "active":
                    self._projection.purge_deleted()
                    self._projection.refresh_manifest()
        self._vault.destroy_guarded(self._guard_id_hashes(entries))

    def _assert_owner(self) -> None:
        if self._closed:
            raise RuntimeError("canonical writer is closed")
        if threading.get_ident() != self._owner_thread:
            raise WriterAlreadyActiveError("canonical writer is bound to its owner thread")

    @contextmanager
    def _transaction(self) -> Iterator[None]:
        self._assert_owner()
        try:
            self._connection.execute("BEGIN IMMEDIATE")
            yield
            self._failpoint("before_canonical_commit")
            self._connection.execute("COMMIT")
            self._failpoint("after_canonical_commit")
        except sqlite3.OperationalError as error:
            if self._connection.in_transaction:
                self._connection.execute("ROLLBACK")
            message = str(error).casefold()
            if "locked" in message or "busy" in message:
                raise StorageBusyError("canonical SQLite transaction exceeded its busy bound") from error
            if "full" in message:
                raise StorageFullError("canonical SQLite storage is full") from error
            raise
        except OSError as error:
            if self._connection.in_transaction:
                self._connection.execute("ROLLBACK")
            if error.errno in {errno.ENOSPC, errno.EDQUOT}:
                raise StorageFullError("canonical SQLite storage is full") from error
            raise
        except Exception:
            if self._connection.in_transaction:
                self._connection.execute("ROLLBACK")
            raise

    @staticmethod
    def _bounded_bytes(value: object, maximum: int, label: str) -> bytes:
        encoded = canonical_bytes(value)
        if len(encoded) > maximum:
            raise ValueError(f"{label} exceeds its configured transaction bound")
        return encoded

    def _prior_append(self, event: JournalEvent, event_json: bytes) -> AppendResult | None:
        row = self._connection.execute(
            "SELECT seq, event_id, event_json FROM journal_events WHERE idempotency_key = ?",
            (event.idempotency_key,),
        ).fetchone()
        if row is None:
            return None
        if bytes(row["event_json"]) != event_json:
            raise IdempotencyConflictError("journal idempotency key changed canonical event")
        return AppendResult(
            seq=int(row["seq"]),
            event_id=str(row["event_id"]),
            idempotency_key=event.idempotency_key,
            outcome="duplicate",
        )

    def append_event(
        self,
        event: JournalEvent,
        payload: Mapping[str, object],
        *,
        episode: Episode | None = None,
        promotion: MemoryPromotion | None = None,
        relation: MemoryRelation | None = None,
        policy_record: Mapping[str, object] | None = None,
        feedback_record: Mapping[str, object] | None = None,
        delivery_record: Mapping[str, object] | None = None,
        outbox_topic: str = "projection_replay",
    ) -> AppendResult:
        """Append one v2 event and its normalized canonical records atomically."""

        self._assert_owner()
        event_json = self._bounded_bytes(event, MAX_EVENT_BYTES, "journal event")
        payload_json = self._bounded_bytes(payload, MAX_PAYLOAD_BYTES, "journal payload")
        if stable_hash(payload) != event.payload_hash:
            raise PayloadIntegrityError("journal payload hash does not match its envelope")
        required_sidecar = {
            "ObservationAdmitted": (False, "use admit_evidence for ObservationAdmitted"),
            "EpisodeGrounded": (episode is not None, "EpisodeGrounded requires its episode"),
            "MemoryPromoted": (promotion is not None, "MemoryPromoted requires its promotion"),
            "PolicyChanged": (policy_record is not None, "PolicyChanged requires its policy record"),
            "ReflectionPolicyVersioned": (
                policy_record is not None,
                "ReflectionPolicyVersioned requires its policy record",
            ),
            "ReflectionFeedbackRecorded": (
                feedback_record is not None,
                "ReflectionFeedbackRecorded requires its feedback record",
            ),
            "DeliveryAttempted": (
                delivery_record is not None,
                "DeliveryAttempted requires its delivery record",
            ),
            "DeliveryFinalized": (
                delivery_record is not None,
                "DeliveryFinalized requires its delivery record",
            ),
        }.get(event.event_type)
        if required_sidecar is not None and not required_sidecar[0]:
            raise ValueError(required_sidecar[1])
        prior = self._prior_append(event, event_json)
        if prior is not None:
            self._verify_duplicate_sidecars(
                event,
                episode=episode,
                promotion=promotion,
                relation=relation,
                policy_record=policy_record,
                feedback_record=feedback_record,
                delivery_record=delivery_record,
            )
            return prior
        frontier = int(
            self._connection.execute("SELECT COALESCE(MAX(seq), 0) FROM journal_events").fetchone()[0]
        )
        if event.seq != frontier + 1:
            raise JournalOrderError(
                f"journal event seq {event.seq} does not extend frontier {frontier}"
            )

        with self._transaction():
            self._connection.execute(
                """
                INSERT INTO journal_events(
                    seq, event_id, event_type, schema_version, occurred_at, recorded_at,
                    actor_origin, actor_role, subject_ids_json, idempotency_key,
                    authority_class, payload_ref, payload_hash, payload_json,
                    evidence_refs_json, correction_epoch, deletion_epoch,
                    policy_revision, event_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    event.seq, event.event_id, event.event_type, event.schema_version,
                    event.occurred_at.isoformat(), event.recorded_at.isoformat(),
                    event.actor_origin, event.actor_role, canonical_bytes(event.subject_ids),
                    event.idempotency_key, event.authority_class, event.payload_ref,
                    event.payload_hash, payload_json, canonical_bytes(event.evidence_refs),
                    event.correction_epoch, event.deletion_epoch, event.policy_revision, event_json,
                ),
            )
            self._connection.executemany(
                "INSERT INTO event_subjects(event_seq, ordinal, subject_id) VALUES (?, ?, ?)",
                tuple((event.seq, index, item) for index, item in enumerate(event.subject_ids)),
            )
            self._connection.executemany(
                "INSERT INTO event_evidence_refs(event_seq, ordinal, evidence_id) VALUES (?, ?, ?)",
                tuple((event.seq, index, item) for index, item in enumerate(event.evidence_refs)),
            )
            if episode is not None:
                self._persist_episode(event, episode)
            if promotion is not None:
                self._persist_promotion(event, promotion)
            if relation is not None:
                self._persist_relation(event, relation)
            if policy_record is not None:
                self._persist_governance_record("policy", event, policy_record)
            if feedback_record is not None:
                self._persist_governance_record("feedback", event, feedback_record)
            if delivery_record is not None:
                self._persist_governance_record("delivery", event, delivery_record)
            outbox_id = f"locus:outbox:{event.seq:016d}"
            outbox_payload = {"event_id": event.event_id, "source_seq": event.seq}
            self._connection.execute(
                """
                INSERT INTO durable_outbox(
                    outbox_id, topic, object_id, source_event_seq, state, created_at,
                    payload_hash, payload_json
                ) VALUES (?, ?, ?, ?, 'pending', ?, ?, ?)
                """,
                (
                    outbox_id, outbox_topic, event.event_id, event.seq,
                    event.recorded_at.isoformat(), stable_hash(outbox_payload),
                    canonical_bytes(outbox_payload),
                ),
            )
        self._checkpoint_after_write()
        return AppendResult(event.seq, event.event_id, event.idempotency_key, "appended")

    def _verify_duplicate_sidecars(
        self,
        event: JournalEvent,
        *,
        episode: Episode | None,
        promotion: MemoryPromotion | None,
        relation: MemoryRelation | None,
        policy_record: Mapping[str, object] | None,
        feedback_record: Mapping[str, object] | None,
        delivery_record: Mapping[str, object] | None,
    ) -> None:
        comparisons: list[tuple[str, str, object, object]] = []
        if episode is not None:
            comparisons.append(("episodes", "episode_id", episode.episode_id, episode))
        if promotion is not None:
            comparisons.append(("memory_promotions", "memory_id", promotion.memory_id, promotion))
        if relation is not None:
            comparisons.append(("memory_relations", "relation_id", relation.relation_id, relation))
        for table, key_column, key, model in comparisons:
            json_column = {
                "episodes": "episode_json",
                "memory_promotions": "promotion_json",
                "memory_relations": "relation_json",
            }[table]
            row = self._connection.execute(
                f"SELECT {json_column} FROM {table} WHERE {key_column} = ?", (key,)
            ).fetchone()
            if row is None or bytes(row[0]) != canonical_bytes(model):
                raise IdempotencyConflictError("journal duplicate changed its canonical sidecar")

        governance: list[tuple[str, str, object]] = []
        if policy_record is not None:
            governance.append(("policy_records", "event_seq", policy_record))
        if feedback_record is not None:
            governance.append(("feedback_records", "event_seq", feedback_record))
        if delivery_record is not None:
            governance.append(("delivery_records", "event_seq", delivery_record))
        for table, key_column, record in governance:
            row = self._connection.execute(
                f"SELECT record_json FROM {table} WHERE {key_column} = ?", (event.seq,)
            ).fetchone()
            if row is None or bytes(row[0]) != canonical_bytes(record):
                raise IdempotencyConflictError("journal duplicate changed its governance record")

    def admit_evidence(
        self,
        *,
        event: JournalEvent,
        evidence: ContextEvidence,
        payload: str,
        observation_id: str,
        occurred_at: str,
        recorded_at: str,
        modality: str,
        acquired_by: str,
        transformation_chain: tuple[str, ...],
        policy_decision_id: str,
        retention_class: Literal["rolling", "episode", "explicit"],
        event_payload: Mapping[str, object],
        source_coordinates: Mapping[str, object] | None = None,
    ) -> AppendResult:
        """Persist evidence payload before acknowledging the canonical admission."""

        if event.event_type != "ObservationAdmitted":
            raise ValueError("evidence admission requires ObservationAdmitted")
        if observation_id not in event.subject_ids:
            raise ValueError("journal event must name the admitted observation")
        if evidence.evidence_id not in event.evidence_refs:
            raise ValueError("journal event must cite admitted evidence")
        if occurred_at != event.occurred_at.isoformat():
            raise ValueError("evidence occurred_at must match its admission event")
        if recorded_at != event.recorded_at.isoformat():
            raise ValueError("evidence recorded_at must match its admission transaction")
        if stable_hash(payload) != evidence.integrity_hash:
            raise PayloadIntegrityError("evidence plaintext does not match its integrity hash")
        if stable_hash(event_payload) != event.payload_hash:
            raise PayloadIntegrityError("journal payload hash does not match its envelope")

        event_json = self._bounded_bytes(event, MAX_EVENT_BYTES, "journal event")
        prior = self._prior_append(event, event_json)
        if prior is not None:
            row = self._connection.execute(
                """
                SELECT observation_id, source_ref, source_locator, occurred_at, recorded_at,
                       modality, integrity_hash, author_origin, authority_class, acquired_by,
                       transformation_chain_json, source_coordinates_json, policy_decision_id,
                       retention_class
                FROM evidence_records WHERE evidence_id = ?
                """,
                (evidence.evidence_id,),
            ).fetchone()
            expected = (
                observation_id,
                evidence.source_ref,
                evidence.source_locator,
                occurred_at,
                recorded_at,
                modality,
                evidence.integrity_hash,
                evidence.author_origin,
                evidence.authority_class,
                acquired_by,
                canonical_bytes(transformation_chain),
                canonical_bytes(source_coordinates) if source_coordinates is not None else None,
                policy_decision_id,
                retention_class,
            )
            if row is None or tuple(row) != expected:
                raise IdempotencyConflictError("admission duplicate changed canonical evidence metadata")
            self._vault.read(evidence.evidence_id, evidence.integrity_hash)
            return prior

        frontier = int(
            self._connection.execute("SELECT COALESCE(MAX(seq), 0) FROM journal_events").fetchone()[0]
        )
        if event.seq != frontier + 1:
            raise JournalOrderError(
                f"journal event seq {event.seq} does not extend frontier {frontier}"
            )
        payload_ref = self._vault.payload_name(evidence.evidence_id)
        descriptor = {
            "evidence_id": evidence.evidence_id,
            "observation_id": observation_id,
            "source_ref": evidence.source_ref,
            "source_locator": evidence.source_locator,
            "occurred_at": occurred_at,
            "recorded_at": recorded_at,
            "modality": modality,
            "payload_ref": payload_ref,
            "integrity_hash": evidence.integrity_hash,
            "envelope_label": self._vault.envelope_label,
            "author_origin": evidence.author_origin,
            "authority_class": evidence.authority_class,
            "acquired_by": acquired_by,
            "transformation_chain": transformation_chain,
            "source_coordinates": source_coordinates,
            "policy_decision_id": policy_decision_id,
            "retention_class": retention_class,
        }
        descriptor_json = self._bounded_bytes(
            descriptor, MAX_DESCRIPTOR_BYTES, "evidence descriptor"
        )
        transformation_json = self._bounded_bytes(
            transformation_chain, MAX_DESCRIPTOR_BYTES, "transformation chain"
        )
        coordinates_json = (
            self._bounded_bytes(source_coordinates, MAX_DESCRIPTOR_BYTES, "source coordinates")
            if source_coordinates is not None
            else None
        )
        stored_payload_ref = self._vault.store(evidence.evidence_id, payload.encode("utf-8"))
        if stored_payload_ref != payload_ref:
            raise PayloadIntegrityError("evidence vault returned an unexpected owned payload ref")
        self._failpoint("after_payload_durable_before_transaction")
        try:
            with self._transaction():
                # Reuse the event insertion implementation through bounded local
                # helpers; nesting a transaction is intentionally prohibited.
                self._insert_event_rows(event, event_payload, event_json)
                self._connection.execute(
                    """
                    INSERT INTO evidence_records(
                        evidence_id, observation_id, source_ref, normalized_source,
                        source_locator, normalized_locator, occurred_at, recorded_at,
                        modality, payload_ref, integrity_hash, envelope_label,
                        author_origin, authority_class, acquired_by,
                        transformation_chain_json, source_coordinates_json,
                        policy_decision_id, retention_class, admitted_event_seq, descriptor_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        evidence.evidence_id, observation_id, evidence.source_ref,
                        normalize_source(evidence.source_ref), evidence.source_locator,
                        normalize_locator(evidence.source_locator), occurred_at, recorded_at,
                        modality, payload_ref, evidence.integrity_hash,
                        self._vault.envelope_label, evidence.author_origin,
                        evidence.authority_class, acquired_by,
                        transformation_json, coordinates_json, policy_decision_id,
                        retention_class, event.seq, descriptor_json,
                    ),
                )
                outbox_id = f"locus:outbox:{event.seq:016d}"
                outbox_payload = {"event_id": event.event_id, "source_seq": event.seq}
                self._connection.execute(
                    """
                    INSERT INTO durable_outbox(
                        outbox_id, topic, object_id, source_event_seq, state, created_at,
                        payload_hash, payload_json
                    ) VALUES (?, 'projection_replay', ?, ?, 'pending', ?, ?, ?)
                    """,
                    (
                        outbox_id, event.event_id, event.seq, event.recorded_at.isoformat(),
                        stable_hash(outbox_payload), canonical_bytes(outbox_payload),
                    ),
                )
        except Exception:
            # The payload may now be an orphan.  It is never acknowledged and is
            # detected explicitly by verify_payloads/restart.  Gate 3 owns safe
            # cleanup sequencing with deletion races.
            raise
        self._checkpoint_after_write()
        return AppendResult(event.seq, event.event_id, event.idempotency_key, "appended")

    def _insert_event_rows(
        self, event: JournalEvent, payload: Mapping[str, object], event_json: bytes
    ) -> None:
        payload_json = self._bounded_bytes(payload, MAX_PAYLOAD_BYTES, "journal payload")
        self._connection.execute(
            """
            INSERT INTO journal_events(
                seq, event_id, event_type, schema_version, occurred_at, recorded_at,
                actor_origin, actor_role, subject_ids_json, idempotency_key,
                authority_class, payload_ref, payload_hash, payload_json,
                evidence_refs_json, correction_epoch, deletion_epoch,
                policy_revision, event_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                event.seq, event.event_id, event.event_type, event.schema_version,
                event.occurred_at.isoformat(), event.recorded_at.isoformat(),
                event.actor_origin, event.actor_role, canonical_bytes(event.subject_ids),
                event.idempotency_key, event.authority_class, event.payload_ref,
                event.payload_hash, payload_json, canonical_bytes(event.evidence_refs),
                event.correction_epoch, event.deletion_epoch, event.policy_revision, event_json,
            ),
        )
        self._connection.executemany(
            "INSERT INTO event_subjects(event_seq, ordinal, subject_id) VALUES (?, ?, ?)",
            tuple((event.seq, index, item) for index, item in enumerate(event.subject_ids)),
        )
        self._connection.executemany(
            "INSERT INTO event_evidence_refs(event_seq, ordinal, evidence_id) VALUES (?, ?, ?)",
            tuple((event.seq, index, item) for index, item in enumerate(event.evidence_refs)),
        )

    def _insert_projection_outbox(self, event: JournalEvent) -> None:
        outbox_id = f"locus:outbox:{event.seq:016d}"
        outbox_payload = {"event_id": event.event_id, "source_seq": event.seq}
        self._connection.execute(
            """
            INSERT INTO durable_outbox(
                outbox_id, topic, object_id, source_event_seq, state, created_at,
                payload_hash, payload_json
            ) VALUES (?, 'projection_replay', ?, ?, 'pending', ?, ?, ?)
            """,
            (
                outbox_id,
                event.event_id,
                event.seq,
                event.recorded_at.isoformat(),
                stable_hash(outbox_payload),
                canonical_bytes(outbox_payload),
            ),
        )

    def append_atomically(self, appends: tuple[AtomicAppend, ...]) -> tuple[AppendResult, ...]:
        """Append a bounded correction/assertion/relation group in one transaction."""

        self._assert_owner()
        if not 2 <= len(appends) <= 8:
            raise ValueError("atomic append group must contain between 2 and 8 events")
        event_jsons: list[bytes] = []
        prior: list[AppendResult | None] = []
        for item in appends:
            if (item.event.event_type == "MemoryPromoted") != (item.promotion is not None):
                raise ValueError("atomic MemoryPromoted append requires exactly one promotion")
            if item.relation is not None and item.relation.relation_id not in item.event.subject_ids:
                raise ValueError("atomic relation append must name its relation subject")
            event_json = self._bounded_bytes(item.event, MAX_EVENT_BYTES, "journal event")
            self._bounded_bytes(item.payload, MAX_PAYLOAD_BYTES, "journal payload")
            if stable_hash(item.payload) != item.event.payload_hash:
                raise PayloadIntegrityError("journal payload hash does not match its envelope")
            event_jsons.append(event_json)
            prior.append(self._prior_append(item.event, event_json))
        if any(prior):
            if not all(prior):
                raise IdempotencyConflictError("atomic append group was only partially committed")
            for item in appends:
                self._verify_duplicate_sidecars(
                    item.event,
                    episode=None,
                    promotion=item.promotion,
                    relation=item.relation,
                    policy_record=None,
                    feedback_record=None,
                    delivery_record=None,
                )
            return tuple(item for item in prior if item is not None)

        frontier = self.journal_frontier
        expected = tuple(range(frontier + 1, frontier + 1 + len(appends)))
        if tuple(item.event.seq for item in appends) != expected:
            raise JournalOrderError("atomic append group does not extend the journal frontier")
        with self._transaction():
            for item, event_json in zip(appends, event_jsons, strict=True):
                self._insert_event_rows(item.event, item.payload, event_json)
                if item.promotion is not None:
                    self._persist_promotion(item.event, item.promotion)
                if item.relation is not None:
                    self._persist_relation(item.event, item.relation)
                self._insert_projection_outbox(item.event)
        self._checkpoint_after_write()
        return tuple(
            AppendResult(
                item.event.seq,
                item.event.event_id,
                item.event.idempotency_key,
                "appended",
            )
            for item in appends
        )

    def replay_promotions(self) -> tuple[tuple[MemoryPromotion, int], ...]:
        """Return canonical promotion sidecars in journal order for rebuildable views."""

        return tuple(
            (MemoryPromotion.model_validate_json(row[0]), int(row[1]))
            for row in self._connection.execute(
                """
                SELECT promotion_json, promoted_event_seq FROM memory_promotions
                ORDER BY promoted_event_seq, memory_id
                """
            )
        )

    def replay_relations(self) -> tuple[tuple[MemoryRelation, int], ...]:
        """Return canonical relation sidecars in journal order for rebuildable views."""

        return tuple(
            (MemoryRelation.model_validate_json(row[0]), int(row[1]))
            for row in self._connection.execute(
                """
                SELECT relation_json, source_event_seq FROM memory_relations
                ORDER BY source_event_seq, relation_id
                """
            )
        )

    def is_deleted(self, owned_id: str) -> bool:
        return self._deletion_guard.contains(owned_id)

    def owned_id_exists(self, owned_id: str) -> bool:
        return owned_id in self._known_owned_ids()

    def _known_owned_ids(self) -> tuple[str, ...]:
        result: set[str] = set()
        for row in self._connection.execute(
            "SELECT evidence_id, observation_id FROM evidence_records"
        ):
            result.update((str(row[0]), str(row[1])))
        for row in self._connection.execute("SELECT episode_json FROM episodes"):
            episode = Episode.model_validate_json(row[0])
            result.add(episode.episode_id)
            result.update(episode.observation_ids)
            result.update(episode.evidence_refs)
        for promotion, _ in self.replay_promotions():
            result.add(promotion.memory_id)
            if promotion.candidate_id is not None:
                result.add(promotion.candidate_id)
            result.update(promotion.evidence_refs)
            result.update(promotion.episode_refs)
        for relation, _ in self.replay_relations():
            result.update((relation.relation_id, relation.from_id, relation.to_id))
            result.update(relation.evidence_refs)
        for row in self._connection.execute(
            "SELECT subject_ids_json, evidence_refs_json FROM journal_events"
        ):
            result.update(str(item) for item in json.loads(row[0]))
            result.update(str(item) for item in json.loads(row[1]))
        return tuple(sorted(result))

    def deletion_closure(self, target_ids: Iterable[str]) -> tuple[str, ...]:
        """Compute the deterministic owned-id closure of a destructive request."""

        closure = {str(item) for item in target_ids}
        evidence_rows = tuple(
            (str(row[0]), str(row[1]))
            for row in self._connection.execute(
                "SELECT evidence_id, observation_id FROM evidence_records"
            )
        )
        episodes = tuple(
            Episode.model_validate_json(row[0])
            for row in self._connection.execute("SELECT episode_json FROM episodes")
        )
        promotions = tuple(item[0] for item in self.replay_promotions())
        relations = tuple(item[0] for item in self.replay_relations())
        changed = True
        while changed:
            before = len(closure)
            for evidence_id, observation_id in evidence_rows:
                if observation_id in closure:
                    closure.add(evidence_id)
                if evidence_id in closure and all(
                    item_id in closure
                    for item_id, owner_id in evidence_rows
                    if owner_id == observation_id
                ):
                    closure.add(observation_id)
            for episode in episodes:
                if (
                    episode.episode_id in closure
                    or closure.intersection(episode.observation_ids)
                    or closure.intersection(episode.evidence_refs)
                ):
                    closure.add(episode.episode_id)
            for promotion in promotions:
                if (
                    promotion.memory_id in closure
                    or (promotion.candidate_id is not None and promotion.candidate_id in closure)
                    or closure.intersection(promotion.evidence_refs)
                    or closure.intersection(promotion.episode_refs)
                ):
                    closure.add(promotion.memory_id)
                    if promotion.candidate_id is not None:
                        closure.add(promotion.candidate_id)
            for relation in relations:
                if (
                    relation.relation_id in closure
                    or relation.from_id in closure
                    or relation.to_id in closure
                    or closure.intersection(relation.evidence_refs)
                ):
                    closure.add(relation.relation_id)
            changed = len(closure) != before
        return tuple(sorted(closure))

    def prepare_deletion(self, *, epoch: int, target_ids: tuple[str, ...]) -> tuple[str, tuple[str, ...]]:
        """Write the content-free guard before any canonical tombstone transaction."""

        self._assert_owner()
        closure = self.deletion_closure(target_ids)
        if not closure:
            raise ValueError("deletion requires at least one target")
        guard_hash = self._deletion_guard.append(epoch=epoch, target_ids=closure)
        self._failpoint("after_deletion_guard_durable")
        return guard_hash, closure

    def _purge_canonical_sidecars(self, closure_ids: Iterable[str]) -> tuple[str, ...]:
        closure = tuple(sorted(set(closure_ids)))
        if not closure:
            return ()
        placeholders = ",".join("?" for _ in closure)
        evidence_ids = tuple(
            str(row[0])
            for row in self._connection.execute(
                f"SELECT evidence_id FROM evidence_records WHERE evidence_id IN ({placeholders})",
                closure,
            )
        )
        self._connection.execute(
            f"DELETE FROM memory_relations WHERE relation_id IN ({placeholders})", closure
        )
        self._connection.execute(
            f"DELETE FROM memory_promotions WHERE memory_id IN ({placeholders})", closure
        )
        self._connection.execute(
            f"DELETE FROM episode_evidence WHERE episode_id IN ({placeholders})", closure
        )
        self._connection.execute(
            f"DELETE FROM episode_observations WHERE episode_id IN ({placeholders})", closure
        )
        self._connection.execute(
            f"DELETE FROM episodes WHERE episode_id IN ({placeholders})", closure
        )
        if evidence_ids:
            evidence_placeholders = ",".join("?" for _ in evidence_ids)
            self._connection.execute(
                f"DELETE FROM episode_evidence WHERE evidence_id IN ({evidence_placeholders})",
                evidence_ids,
            )
            self._connection.execute(
                f"DELETE FROM evidence_records WHERE evidence_id IN ({evidence_placeholders})",
                evidence_ids,
            )
        return tuple(sorted(evidence_ids))

    def commit_tombstone(
        self,
        event: JournalEvent,
        payload: Mapping[str, object],
        *,
        closure_ids: tuple[str, ...],
    ) -> tuple[AppendResult, DeletionPurgeResult]:
        """Commit a tombstone and purge canonical/projection content atomically."""

        self._assert_owner()
        if event.event_type != "DeletionRequested":
            raise ValueError("tombstone commit requires DeletionRequested")
        if not closure_ids or any(not self.is_deleted(item) for item in closure_ids):
            raise ValueError("tombstone closure must already be durable in the deletion guard")
        event_json = self._bounded_bytes(event, MAX_EVENT_BYTES, "journal event")
        self._bounded_bytes(payload, MAX_PAYLOAD_BYTES, "journal payload")
        if stable_hash(payload) != event.payload_hash:
            raise PayloadIntegrityError("journal payload hash does not match its envelope")
        prior = self._prior_append(event, event_json)
        frontier = self.journal_frontier
        if prior is None and event.seq != frontier + 1:
            raise JournalOrderError(
                f"journal event seq {event.seq} does not extend frontier {frontier}"
            )
        projection = self._connection.execute(
            "SELECT source_seq, state FROM projection_state WHERE singleton = 1"
        ).fetchone()
        projection_was_current = str(projection[1]) == "active" and int(projection[0]) == frontier
        published_frontier = event.seq if prior is None else frontier
        entries = self._deletion_guard.entries()
        guard_epoch = max(int(item["epoch"]) for item in entries)
        if event.deletion_epoch != guard_epoch:
            raise ValueError("tombstone epoch must match the durable deletion guard")
        with self._transaction():
            if prior is None:
                self._insert_event_rows(event, payload, event_json)
                self._insert_projection_outbox(event)
            removed_evidence = self._purge_canonical_sidecars(closure_ids)
            exact_count = fts_count = adjacency_count = 0
            if str(projection[1]) == "active":
                exact_count, fts_count, adjacency_count = self._projection.purge_deleted()
                self._projection.refresh_manifest(
                    source_seq=published_frontier if projection_was_current else None
                )
            self._connection.execute(
                """
                UPDATE deletion_guard_frontier SET deletion_epoch = ?, guard_hash = ?
                WHERE singleton = 1
                """,
                (event.deletion_epoch, entries[-1]["entry_hash"]),
            )
            if projection_was_current and prior is None:
                self._connection.execute(
                    """
                    UPDATE durable_outbox SET state = 'published', published_at = ?
                    WHERE source_event_seq = ? AND topic = 'projection_replay'
                    """,
                    (event.recorded_at.isoformat(), event.seq),
                )
        self._failpoint("after_tombstone_commit_before_payload_destroy")
        removed_payloads = self._vault.destroy_guarded(
            self._guard_id_hashes(self._deletion_guard.entries())
        )
        self._checkpoint_after_write()
        append_result = prior or AppendResult(
            event.seq, event.event_id, event.idempotency_key, "appended"
        )
        return append_result, DeletionPurgeResult(
            closure_ids=tuple(sorted(closure_ids)),
            removed_evidence_ids=removed_evidence,
            removed_payload_names=removed_payloads,
            exact_rows_removed=exact_count,
            fts_rows_removed=fts_count,
            adjacency_rows_removed=adjacency_count,
        )

    def _persist_episode(self, event: JournalEvent, episode: Episode) -> None:
        if event.event_type != "EpisodeGrounded" or episode.episode_id not in event.subject_ids:
            raise ValueError("episode is not bound to its EpisodeGrounded event")
        missing = [
            item for item in episode.evidence_refs
            if self._connection.execute(
                "SELECT 1 FROM evidence_records WHERE evidence_id = ?", (item,)
            ).fetchone() is None
        ]
        if missing:
            raise MissingPayloadError("episode references evidence absent from canonical storage")
        self._connection.execute(
            """
            INSERT INTO episodes(
                episode_id, started_at, ended_at, recorded_at, boundary_basis,
                grounding_state, status, grounded_event_seq, episode_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                episode.episode_id, episode.started_at.isoformat(), episode.ended_at.isoformat(),
                episode.recorded_at.isoformat(), episode.boundary_basis,
                episode.grounding_state, episode.status, event.seq,
                self._bounded_bytes(episode, MAX_PAYLOAD_BYTES, "episode"),
            ),
        )
        self._connection.executemany(
            "INSERT INTO episode_observations(episode_id, ordinal, observation_id) VALUES (?, ?, ?)",
            tuple((episode.episode_id, index, item) for index, item in enumerate(episode.observation_ids)),
        )
        self._connection.executemany(
            "INSERT INTO episode_evidence(episode_id, ordinal, evidence_id) VALUES (?, ?, ?)",
            tuple((episode.episode_id, index, item) for index, item in enumerate(episode.evidence_refs)),
        )

    def _persist_promotion(self, event: JournalEvent, promotion: MemoryPromotion) -> None:
        if event.event_type != "MemoryPromoted" or promotion.memory_id not in event.subject_ids:
            raise ValueError("promotion is not bound to its MemoryPromoted event")
        missing = [
            item for item in promotion.evidence_refs
            if self._connection.execute(
                "SELECT 1 FROM evidence_records WHERE evidence_id = ?", (item,)
            ).fetchone() is None
        ]
        if missing:
            raise MissingPayloadError("promotion references evidence absent from canonical storage")
        self._connection.execute(
            """
            INSERT INTO memory_promotions(
                memory_id, candidate_id, promoted_at, idempotency_key,
                promoted_event_seq, promotion_json
            ) VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                promotion.memory_id, promotion.candidate_id, promotion.promoted_at.isoformat(),
                promotion.idempotency_key, event.seq,
                self._bounded_bytes(promotion, MAX_PAYLOAD_BYTES, "memory promotion"),
            ),
        )

    def _persist_relation(self, event: JournalEvent, relation: MemoryRelation) -> None:
        if relation.relation_id not in event.subject_ids:
            raise ValueError("relation is not bound to its journal event")
        self._connection.execute(
            """
            INSERT INTO memory_relations(
                relation_id, from_type, from_id, to_type, to_id, relation_type,
                origin, status, recorded_from, recorded_to, source_event_seq, relation_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                relation.relation_id, relation.from_type, relation.from_id,
                relation.to_type, relation.to_id, relation.relation_type, relation.origin,
                relation.status, relation.recorded_from.isoformat(),
                relation.recorded_to.isoformat() if relation.recorded_to else None,
                event.seq, self._bounded_bytes(relation, MAX_PAYLOAD_BYTES, "memory relation"),
            ),
        )

    def _persist_governance_record(
        self, kind: Literal["policy", "feedback", "delivery"], event: JournalEvent,
        record: Mapping[str, object]
    ) -> None:
        raw = self._bounded_bytes(record, MAX_PAYLOAD_BYTES, f"{kind} record")
        record_hash = stable_hash(record)
        if kind == "policy":
            record_id = str(record["policy_record_id"])
            self._connection.execute(
                """
                INSERT INTO policy_records(policy_record_id, event_seq, event_type,
                    policy_revision, record_hash, record_json) VALUES (?, ?, ?, ?, ?, ?)
                """,
                (record_id, event.seq, event.event_type, event.policy_revision, record_hash, raw),
            )
        elif kind == "feedback":
            feedback_id = str(record["feedback_id"])
            self._connection.execute(
                """
                INSERT INTO feedback_records(feedback_id, event_seq, idempotency_key,
                    record_hash, record_json) VALUES (?, ?, ?, ?, ?)
                """,
                (feedback_id, event.seq, event.idempotency_key, record_hash, raw),
            )
        else:
            delivery_id = str(record["delivery_id"])
            ordinal = int(
                self._connection.execute(
                    "SELECT count(*) FROM delivery_records WHERE delivery_id = ?", (delivery_id,)
                ).fetchone()[0]
            )
            self._connection.execute(
                """
                INSERT INTO delivery_records(delivery_id, state_ordinal, event_seq,
                    event_type, state, record_hash, record_json) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    delivery_id, ordinal, event.seq, event.event_type,
                    str(record["state"]), record_hash, raw,
                ),
            )

    @property
    def journal_frontier(self) -> int:
        return int(self._connection.execute("SELECT COALESCE(MAX(seq), 0) FROM journal_events").fetchone()[0])

    def replay_events(self) -> tuple[JournalEvent, ...]:
        rows = self._connection.execute("SELECT event_json FROM journal_events ORDER BY seq")
        events = tuple(JournalEvent.model_validate_json(row[0]) for row in rows)
        expected = tuple(range(1, len(events) + 1))
        if tuple(event.seq for event in events) != expected:
            raise JournalOrderError("canonical journal contains a sequence gap")
        return events

    def latest_delivery_states(
        self, *, maximum_results: int = 256
    ) -> tuple[LatestDeliveryState, ...]:
        """Return bounded, validated delivery ids and latest states only.

        This deliberately exposes neither governance record JSON nor delivery
        item/destination metadata.  If the canonical inventory cannot be
        represented completely within the hard result cap, recovery fails
        closed rather than returning a partial external-copy inventory.
        """

        if maximum_results < 1 or maximum_results > 256:
            raise ValueError("delivery state result bound is invalid")
        total = int(
            self._connection.execute(
                "SELECT COUNT(DISTINCT delivery_id) FROM delivery_records"
            ).fetchone()[0]
        )
        if total > maximum_results:
            raise ValueError("delivery state result bound exceeded")
        rows = self._connection.execute(
            """
            SELECT delivery_id, state_ordinal, event_type, state, record_hash, record_json
            FROM delivery_records
            ORDER BY delivery_id, state_ordinal
            """
        ).fetchall()
        histories: dict[str, list[tuple[int, str, str]]] = {}
        for row in rows:
            delivery_id = str(row["delivery_id"])
            if not delivery_id.startswith("locus:delivery:"):
                raise ValueError("canonical delivery state is invalid")
            try:
                record = json.loads(bytes(row["record_json"]))
            except (json.JSONDecodeError, UnicodeDecodeError, TypeError) as error:
                raise ValueError("canonical delivery state is invalid") from error
            state = str(row["state"])
            if (
                not isinstance(record, dict)
                or stable_hash(record) != str(row["record_hash"])
                or record.get("delivery_id") != delivery_id
                or record.get("state") != state
            ):
                raise ValueError("canonical delivery state is invalid")
            histories.setdefault(delivery_id, []).append(
                (int(row["state_ordinal"]), str(row["event_type"]), state)
            )

        allowed = {"successful", "indeterminate", "not_sent"}
        result: list[LatestDeliveryState] = []
        for delivery_id in sorted(histories):
            history = histories[delivery_id]
            ordinals = tuple(item[0] for item in history)
            event_types = tuple(item[1] for item in history)
            states = tuple(item[2] for item in history)
            if (
                ordinals != tuple(range(len(history)))
                or len(history) not in {1, 2}
                or any(state not in allowed for state in states)
                or states[0] != "indeterminate"
                or event_types[0] != "DeliveryAttempted"
                or (len(event_types) == 2 and event_types[1] != "DeliveryFinalized")
                or (len(states) == 2 and states[1] == "indeterminate")
            ):
                raise ValueError("canonical delivery state is invalid")
            result.append(
                LatestDeliveryState(delivery_id=delivery_id, state=states[-1])
            )
        return tuple(result)

    def evidence_lookup(
        self,
        evidence_ids: tuple[str, ...],
        *,
        expected_deletion_epoch: int,
    ) -> tuple[StoredEvidence, ...]:
        """Read a bounded explicit evidence set with deletion-race closure.

        The caller must already hold an authorized query plan.  This method
        deliberately has no scan, query, locator, or archive mode: it accepts
        only exact owned evidence ids and returns them in the supplied order.
        """

        self._assert_owner()
        if (
            not evidence_ids
            or len(evidence_ids) > MAX_EVIDENCE_LOOKUP_IDS
            or len(set(evidence_ids)) != len(evidence_ids)
        ):
            raise ValueError("evidence lookup bounds exceeded")

        def current_guard_epoch() -> int:
            return max(
                (int(item["epoch"]) for item in self._deletion_guard.entries()),
                default=0,
            )

        if expected_deletion_epoch != current_guard_epoch():
            raise ValueError("stale deletion epoch")
        if any(self._deletion_guard.contains(item) for item in evidence_ids):
            raise ValueError("evidence lookup unavailable")

        placeholders = ",".join("?" for _ in evidence_ids)
        rows = {
            str(row["evidence_id"]): row
            for row in self._connection.execute(
                f"""
                SELECT evidence_id, source_ref, source_locator, occurred_at,
                       recorded_at, integrity_hash, author_origin, authority_class
                FROM evidence_records
                WHERE evidence_id IN ({placeholders})
                """,
                evidence_ids,
            )
        }
        if len(rows) != len(evidence_ids):
            raise ValueError("evidence lookup unavailable")

        result: list[StoredEvidence] = []
        payload_bytes = 0
        for evidence_id in evidence_ids:
            if (
                expected_deletion_epoch != current_guard_epoch()
                or self._deletion_guard.contains(evidence_id)
            ):
                raise ValueError("evidence lookup unavailable")
            row = rows[evidence_id]
            plaintext_bytes = self._vault.read(evidence_id, str(row["integrity_hash"]))
            payload_bytes += len(plaintext_bytes)
            if payload_bytes > MAX_EVIDENCE_LOOKUP_BYTES:
                raise ValueError("evidence lookup payload bound exceeded")
            try:
                plaintext = plaintext_bytes.decode("utf-8")
            except UnicodeDecodeError as error:
                raise PayloadIntegrityError("evidence payload is not valid UTF-8") from error
            if (
                expected_deletion_epoch != current_guard_epoch()
                or self._deletion_guard.contains(evidence_id)
            ):
                raise ValueError("evidence lookup unavailable")
            result.append(
                StoredEvidence(
                    evidence_id=evidence_id,
                    plaintext=plaintext,
                    source_ref=str(row["source_ref"]),
                    source_locator=str(row["source_locator"]),
                    occurred_at=str(row["occurred_at"]),
                    recorded_at=str(row["recorded_at"]),
                    integrity_hash=str(row["integrity_hash"]),
                    author_origin=str(row["author_origin"]),
                    authority_class=str(row["authority_class"]),
                )
            )

        if expected_deletion_epoch != current_guard_epoch() or any(
            self._deletion_guard.contains(item) for item in evidence_ids
        ):
            raise ValueError("evidence lookup unavailable")
        return tuple(result)

    def verify_payloads(self, *, reject_orphans: bool = True) -> dict[str, tuple[str, ...]]:
        evidence_rows = tuple(
            self._connection.execute(
                "SELECT evidence_id, integrity_hash FROM evidence_records ORDER BY evidence_id"
            )
        )
        missing: list[str] = []
        for row in evidence_rows:
            evidence_id, integrity_hash = str(row[0]), str(row[1])
            if self.is_deleted(evidence_id):
                continue
            if not self._vault.exists(evidence_id):
                missing.append(evidence_id)
                continue
            self._vault.read(evidence_id, integrity_hash)
        orphans = self._vault.orphan_names(str(row[0]) for row in evidence_rows)
        if missing:
            raise MissingPayloadError(f"{len(missing)} canonical evidence payload(s) are missing")
        if reject_orphans and orphans:
            raise OrphanPayloadError(f"{len(orphans)} uncommitted evidence envelope(s) found")
        return {"missing_evidence_ids": tuple(missing), "orphan_payload_names": orphans}

    def rebuild_projections(self, *, expected_frontier: int | None = None) -> RebuildResult:
        frontier = self.journal_frontier if expected_frontier is None else expected_frontier
        with self._transaction():
            result = self._projection.replay(
                expected_frontier=frontier, failpoint=self._failpoint
            )
            self._connection.execute(
                """
                UPDATE durable_outbox SET state = 'published', published_at =
                    (SELECT recorded_at FROM journal_events WHERE seq = durable_outbox.source_event_seq)
                WHERE topic = 'projection_replay' AND source_event_seq <= ?
                """,
                (frontier,),
            )
        return result

    def validate_projections(self) -> None:
        self._projection.validate()

    def exact_lookup(self, **kwargs: Any) -> tuple[ExactHit, ...]:
        self._assert_projection_current()
        return self._projection.exact(**kwargs)

    def fts_lookup(self, query: str, **kwargs: Any) -> tuple[FTSHit, ...]:
        self._assert_projection_current()
        return self._projection.fts(query, **kwargs)

    def adjacency_lookup(self, owned_id: str, **kwargs: Any) -> tuple[AdjacencyHit, ...]:
        self._assert_projection_current()
        return self._projection.adjacent(owned_id, **kwargs)

    def _assert_projection_current(self) -> None:
        row = self._connection.execute(
            "SELECT source_seq, state FROM projection_state WHERE singleton = 1"
        ).fetchone()
        if row is None or row[1] != "active" or int(row[0]) != self.journal_frontier:
            raise ProjectionCorruptError("model-free projection is absent or stale")

    def checkpoint(self, mode: Literal["PASSIVE", "RESTART", "TRUNCATE"] = "PASSIVE") -> CheckpointHealth:
        self._assert_owner()
        if mode not in {"PASSIVE", "RESTART", "TRUNCATE"}:
            raise ValueError("unsupported checkpoint mode")
        try:
            busy, wal_frames, checkpointed = (
                int(item) for item in self._connection.execute(f"PRAGMA wal_checkpoint({mode})").fetchone()
            )
        except sqlite3.OperationalError as error:
            if "locked" in str(error).casefold() or "busy" in str(error).casefold():
                raise StorageBusyError("checkpoint exceeded its lock bound") from error
            raise
        wal_path = Path(f"{self.db_path}-wal")
        wal_bytes = wal_path.stat().st_size if wal_path.exists() else 0
        starved = bool(busy) or (wal_frames > checkpointed and wal_bytes > self._wal_max_bytes)
        health = CheckpointHealth(
            mode=mode,
            busy_readers=busy,
            wal_frames=wal_frames,
            checkpointed_frames=checkpointed,
            wal_bytes=wal_bytes,
            threshold_bytes=self._wal_max_bytes,
            starved=starved,
        )
        if starved:
            raise CheckpointStarvedError(
                "WAL exceeded its bound while a reader prevented checkpoint progress"
            )
        return health

    def _checkpoint_after_write(self) -> None:
        wal_path = Path(f"{self.db_path}-wal")
        if wal_path.exists() and wal_path.stat().st_size >= self._checkpoint_pages * self._page_size:
            self.checkpoint("PASSIVE")

    def backup(self, destination: Path) -> str:
        """Create a consistent snapshot through SQLite's online backup API."""

        self._assert_owner()
        destination.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        if destination.exists():
            raise FileExistsError("backup destination already exists")
        target = sqlite3.connect(destination, isolation_level=None)
        try:
            self._connection.backup(target, pages=128, sleep=0.01)
            if str(target.execute("PRAGMA integrity_check").fetchone()[0]) != "ok":
                raise RuntimeError("SQLite backup integrity check failed")
        finally:
            target.close()
        os.chmod(destination, 0o600)
        descriptor = os.open(destination, os.O_RDONLY)
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)
        return self.snapshot_logical_hash(destination)

    @staticmethod
    def snapshot_logical_hash(path: Path) -> str:
        source = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        try:
            rows = tuple(
                tuple(row)
                for row in source.execute(
                    "SELECT seq, event_id, payload_hash, CAST(event_json AS TEXT) FROM journal_events ORDER BY seq"
                )
            )
            return stable_hash(rows)
        finally:
            source.close()

    def health(self) -> StorageHealth:
        projection = self._connection.execute(
            "SELECT source_seq, state, logical_hash FROM projection_state WHERE singleton = 1"
        ).fetchone()
        epochs = self._connection.execute(
            """
            SELECT COALESCE(MAX(correction_epoch), 0),
                   MAX(COALESCE(MAX(deletion_epoch), 0),
                       (SELECT deletion_epoch FROM deletion_guard_frontier WHERE singleton = 1))
            FROM journal_events
            """
        ).fetchone()
        wal_path = Path(f"{self.db_path}-wal")
        return StorageHealth(
            journal_frontier=self.journal_frontier,
            outbox_pending=int(
                self._connection.execute(
                    "SELECT count(*) FROM durable_outbox WHERE state = 'pending'"
                ).fetchone()[0]
            ),
            projection_frontier=int(projection[0]),
            projection_state=str(projection[1]),
            projection_hash=str(projection[2]),
            correction_epoch=int(epochs[0]),
            deletion_epoch=int(epochs[1]),
            wal_bytes=wal_path.stat().st_size if wal_path.exists() else 0,
            sqlite_version=self.sqlite_evidence.version,
        )

    def compile_option_report(self) -> dict[str, object]:
        return {
            "sqlite_version": self.sqlite_evidence.version,
            "sqlite_version_number": self.sqlite_evidence.version_number,
            "wal_reset_fix": self.sqlite_evidence.wal_reset_fix,
            "compile_options": self.sqlite_evidence.compile_options,
        }

    def close(self) -> None:
        if self._closed:
            return
        try:
            self.checkpoint("PASSIVE")
        finally:
            self._connection.close()
            self._lease.close()
            self._closed = True

    def __enter__(self) -> "CanonicalJournalWriter":
        return self

    def __exit__(self, exc_type: object, exc: object, traceback: object) -> None:
        self.close()
