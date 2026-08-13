"""Deterministic, model-free first-party projections."""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Callable, Literal

from locus.contracts.canonical import canonical_bytes
from locus.contracts.models_v2 import Episode, JournalEvent, MemoryPromotion, MemoryRelation

from .errors import MissingFTS5Error, ProjectionCorruptError, StaleFrontierError
from .normalizer import (
    NORMALIZER_VERSION,
    bounded_fts_query,
    logical_rows_hash,
    normalize_locator,
    normalize_source,
    normalize_text,
)
from .schema import DROP_PROJECTIONS, PROJECTION_SCHEMA, PROJECTION_SCHEMA_VERSION


@dataclass(frozen=True)
class ExactHit:
    item_id: str
    item_type: str
    source_ref: str | None
    source_locator: str | None
    occurred_at: str | None
    statement: str
    evidence_refs: tuple[str, ...]
    source_seq: int


@dataclass(frozen=True)
class FTSHit:
    item_id: str
    item_type: str
    source_ref: str | None
    source_locator: str | None
    score: float
    snippet: str


@dataclass(frozen=True)
class AdjacencyHit:
    relation_id: str
    from_type: str
    from_id: str
    to_type: str
    to_id: str
    relation_type: str
    origin: str
    evidence_refs: tuple[str, ...]
    source_seq: int


@dataclass(frozen=True)
class RebuildResult:
    source_seq: int
    exact_count: int
    fts_count: int
    adjacency_count: int
    logical_hash: str


def _json_tuple(raw: bytes | str) -> tuple[str, ...]:
    return tuple(json.loads(raw))


def _timestamp(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


class ProjectionStore:
    """Projection operations over a caller-owned SQLite connection."""

    def __init__(
        self,
        connection: sqlite3.Connection,
        *,
        evidence_loader: Callable[[str, str], str],
        is_deleted: Callable[[str], bool] | None = None,
    ) -> None:
        self._connection = connection
        self._evidence_loader = evidence_loader
        self._is_deleted = is_deleted or (lambda _: False)

    def _any_deleted(self, *owned_ids: str | None) -> bool:
        return any(item is not None and self._is_deleted(item) for item in owned_ids)

    def _deleted_journal_fts_ids(self) -> set[str]:
        result: set[str] = set()
        for raw_event, raw_payload in self._connection.execute(
            "SELECT event_json, payload_json FROM journal_events ORDER BY seq"
        ):
            event = JournalEvent.model_validate_json(raw_event)
            payload = json.loads(raw_payload)
            fts_items = payload.get("fts_items", ()) if isinstance(payload, dict) else ()
            for item in fts_items:
                if not isinstance(item, dict):
                    continue
                item_id = str(item.get("item_id") or event.subject_ids[0])
                if self._any_deleted(item_id, *event.subject_ids, *event.evidence_refs):
                    result.add(item_id)
        return result

    def require_fts5(self) -> None:
        compile_options = {
            str(row[0]) for row in self._connection.execute("PRAGMA compile_options")
        }
        if "ENABLE_FTS5" not in compile_options:
            raise MissingFTS5Error("SQLite must be compiled with ENABLE_FTS5")
        try:
            self._connection.execute(
                "CREATE VIRTUAL TABLE IF NOT EXISTS temp.gate2_fts_probe USING fts5(content)"
            )
            self._connection.execute("DROP TABLE temp.gate2_fts_probe")
        except sqlite3.OperationalError as error:
            raise MissingFTS5Error("SQLite FTS5 probe failed") from error

    def _execute_script_without_implicit_commit(self, script: str) -> None:
        """Execute DDL without ``executescript``'s implicit pre-commit."""

        statement = ""
        for line in script.splitlines(keepends=True):
            statement += line
            if sqlite3.complete_statement(statement):
                sql = statement.strip()
                statement = ""
                if sql:
                    self._connection.execute(sql)
        if statement.strip():
            raise ProjectionCorruptError("projection schema contains an incomplete SQL statement")

    def create(self) -> None:
        self.require_fts5()
        self._execute_script_without_implicit_commit(PROJECTION_SCHEMA)

    def drop(self) -> None:
        self._execute_script_without_implicit_commit(DROP_PROJECTIONS)

    def _insert_exact(
        self,
        *,
        item_id: str,
        item_type: str,
        source_ref: str | None,
        source_locator: str | None,
        occurred_at: str | None,
        valid_from: str | None,
        valid_to: str | None,
        recorded_from: str,
        recorded_to: str | None,
        statement: str,
        evidence_refs: tuple[str, ...],
        source_seq: int,
    ) -> None:
        self._connection.execute(
            """
            INSERT INTO projection_exact(
                item_id, item_type, source_ref, normalized_source, source_locator,
                normalized_locator, occurred_at, valid_from, valid_to,
                recorded_from, recorded_to, statement, evidence_refs_json, source_seq
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                item_id,
                item_type,
                source_ref,
                normalize_source(source_ref) if source_ref else None,
                source_locator,
                normalize_locator(source_locator) if source_locator else None,
                occurred_at,
                valid_from,
                valid_to,
                recorded_from,
                recorded_to,
                normalize_text(statement),
                canonical_bytes(evidence_refs),
                source_seq,
            ),
        )

    def _insert_fts(
        self,
        *,
        item_id: str,
        item_type: str,
        source_ref: str | None,
        source_locator: str | None,
        content: str,
    ) -> None:
        normalized = normalize_text(content)
        if not normalized:
            return
        self._connection.execute(
            """
            INSERT INTO projection_fts(item_id, item_type, source_ref, source_locator, content)
            VALUES (?, ?, ?, ?, ?)
            """,
            (item_id, item_type, source_ref, source_locator, normalized),
        )

    def replay(self, *, expected_frontier: int, failpoint: Any) -> RebuildResult:
        """Rebuild disposable views in one bounded atomic publication transaction."""

        actual_frontier = int(
            self._connection.execute("SELECT COALESCE(MAX(seq), 0) FROM journal_events").fetchone()[0]
        )
        if expected_frontier != actual_frontier:
            raise StaleFrontierError("projection source frontier is stale before replay")

        self.drop()
        failpoint("after_projection_drop")
        self.create()
        failpoint("after_projection_schema")

        for row in self._connection.execute(
            """
            SELECT evidence_id, source_ref, source_locator, occurred_at, recorded_at,
                   integrity_hash, admitted_event_seq
            FROM evidence_records ORDER BY admitted_event_seq, evidence_id
            """
        ):
            evidence_id, source_ref, locator, occurred_at, recorded_at, integrity_hash, seq = row
            if self._is_deleted(str(evidence_id)):
                continue
            content = self._evidence_loader(evidence_id, integrity_hash)
            self._insert_exact(
                item_id=evidence_id,
                item_type="evidence",
                source_ref=source_ref,
                source_locator=locator,
                occurred_at=occurred_at,
                valid_from=None,
                valid_to=None,
                recorded_from=recorded_at,
                recorded_to=None,
                statement=content,
                evidence_refs=(evidence_id,),
                source_seq=seq,
            )
            self._insert_fts(
                item_id=evidence_id,
                item_type="evidence",
                source_ref=source_ref,
                source_locator=locator,
                content=f"{content} {source_ref} {locator}",
            )

        for row in self._connection.execute(
            "SELECT episode_json, grounded_event_seq FROM episodes ORDER BY grounded_event_seq, episode_id"
        ):
            episode = Episode.model_validate_json(row[0])
            if self._any_deleted(episode.episode_id, *episode.evidence_refs):
                continue
            seq = int(row[1])
            statement = f"{episode.boundary_basis} {episode.grounding_state} {episode.status}"
            self._insert_exact(
                item_id=episode.episode_id,
                item_type="episode",
                source_ref=None,
                source_locator=None,
                occurred_at=_timestamp(episode.started_at),
                valid_from=_timestamp(episode.started_at),
                valid_to=_timestamp(episode.ended_at),
                recorded_from=_timestamp(episode.recorded_at) or "",
                recorded_to=None,
                statement=statement,
                evidence_refs=episode.evidence_refs,
                source_seq=seq,
            )
            self._insert_fts(
                item_id=episode.episode_id,
                item_type="episode",
                source_ref=None,
                source_locator=None,
                content=statement,
            )

        for row in self._connection.execute(
            "SELECT promotion_json, promoted_event_seq FROM memory_promotions ORDER BY promoted_event_seq, memory_id"
        ):
            promotion = MemoryPromotion.model_validate_json(row[0])
            if self._any_deleted(
                promotion.memory_id,
                promotion.candidate_id,
                *promotion.evidence_refs,
                *promotion.episode_refs,
            ):
                continue
            seq = int(row[1])
            self._insert_exact(
                item_id=promotion.memory_id,
                item_type="memory",
                source_ref=None,
                source_locator=None,
                occurred_at=_timestamp(promotion.promoted_at),
                valid_from=_timestamp(promotion.valid_from),
                valid_to=_timestamp(promotion.valid_to),
                recorded_from=_timestamp(promotion.promoted_at) or "",
                recorded_to=None,
                statement=promotion.exact_statement,
                evidence_refs=promotion.evidence_refs,
                source_seq=seq,
            )
            self._insert_fts(
                item_id=promotion.memory_id,
                item_type="memory",
                source_ref=None,
                source_locator=None,
                content=promotion.exact_statement,
            )

        for row in self._connection.execute(
            "SELECT relation_json, source_event_seq FROM memory_relations ORDER BY source_event_seq, relation_id"
        ):
            relation = MemoryRelation.model_validate_json(row[0])
            if self._any_deleted(
                relation.relation_id,
                relation.from_id,
                relation.to_id,
                *relation.evidence_refs,
            ):
                continue
            self._connection.execute(
                """
                INSERT INTO projection_adjacency(
                    relation_id, from_type, from_id, to_type, to_id, relation_type,
                    origin, evidence_refs_json, source_seq
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    relation.relation_id,
                    relation.from_type,
                    relation.from_id,
                    relation.to_type,
                    relation.to_id,
                    relation.relation_type,
                    relation.origin,
                    canonical_bytes(relation.evidence_refs),
                    int(row[1]),
                ),
            )

        # Journal payloads may carry source titles, paths, and policy-admitted
        # excerpts without placing plaintext in evidence metadata.
        for raw_event, raw_payload in self._connection.execute(
            "SELECT event_json, payload_json FROM journal_events ORDER BY seq"
        ):
            event = JournalEvent.model_validate_json(raw_event)
            payload = json.loads(raw_payload)
            fts_items = payload.get("fts_items", ()) if isinstance(payload, dict) else ()
            for index, item in enumerate(fts_items):
                if not isinstance(item, dict):
                    raise ProjectionCorruptError("fts_items must contain objects")
                item_id = str(item.get("item_id") or event.subject_ids[0])
                if self._any_deleted(item_id, *event.subject_ids, *event.evidence_refs):
                    continue
                content = str(item.get("content") or "")
                self._insert_fts(
                    item_id=item_id,
                    item_type=str(item.get("item_type") or "journal"),
                    source_ref=item.get("source_ref"),
                    source_locator=item.get("source_locator"),
                    content=content,
                )
            failpoint(f"after_projection_event_{event.seq}")

        frontier_after = int(
            self._connection.execute("SELECT COALESCE(MAX(seq), 0) FROM journal_events").fetchone()[0]
        )
        if frontier_after != expected_frontier:
            raise StaleFrontierError("projection source frontier advanced during replay")

        logical_hash = self.logical_hash()
        exact_count = int(self._connection.execute("SELECT count(*) FROM projection_exact").fetchone()[0])
        fts_count = int(self._connection.execute("SELECT count(*) FROM projection_fts").fetchone()[0])
        adjacency_count = int(
            self._connection.execute("SELECT count(*) FROM projection_adjacency").fetchone()[0]
        )
        failpoint("before_projection_publish")
        self._connection.execute(
            """
            UPDATE projection_state SET schema_version = ?, normalizer_version = ?,
                source_seq = ?, state = 'active', logical_hash = ? WHERE singleton = 1
            """,
            (PROJECTION_SCHEMA_VERSION, NORMALIZER_VERSION, expected_frontier, logical_hash),
        )
        failpoint("after_projection_publish")
        return RebuildResult(
            source_seq=expected_frontier,
            exact_count=exact_count,
            fts_count=fts_count,
            adjacency_count=adjacency_count,
            logical_hash=logical_hash,
        )

    def purge_deleted(self) -> tuple[int, int, int]:
        """Remove guarded rows from every disposable model-free projection."""

        exact_rowids = tuple(
            row[0]
            for row in self._connection.execute(
                "SELECT rowid, item_id, evidence_refs_json FROM projection_exact"
            )
            if self._any_deleted(str(row[1]), *_json_tuple(row[2]))
        )
        adjacency_ids = tuple(
            str(row[0])
            for row in self._connection.execute(
                """
                SELECT relation_id, from_id, to_id, evidence_refs_json
                FROM projection_adjacency
                """
            )
            if self._any_deleted(str(row[0]), str(row[1]), str(row[2]), *_json_tuple(row[3]))
        )
        deleted_fts_ids = self._deleted_journal_fts_ids()
        fts_rowids = tuple(
            row[0]
            for row in self._connection.execute("SELECT rowid, item_id FROM projection_fts")
            if self._is_deleted(str(row[1])) or str(row[1]) in deleted_fts_ids
        )
        self._connection.executemany(
            "DELETE FROM projection_exact WHERE rowid = ?",
            ((item,) for item in exact_rowids),
        )
        self._connection.executemany(
            "DELETE FROM projection_adjacency WHERE relation_id = ?",
            ((item,) for item in adjacency_ids),
        )
        self._connection.executemany(
            "DELETE FROM projection_fts WHERE rowid = ?",
            ((item,) for item in fts_rowids),
        )
        return len(exact_rowids), len(fts_rowids), len(adjacency_ids)

    def refresh_manifest(self, *, source_seq: int | None = None) -> str:
        """Refresh the active projection hash after a guarded in-place purge."""

        logical_hash = self.logical_hash()
        if source_seq is None:
            self._connection.execute(
                "UPDATE projection_state SET logical_hash = ? WHERE singleton = 1",
                (logical_hash,),
            )
        else:
            self._connection.execute(
                """
                UPDATE projection_state SET source_seq = ?, state = 'active', logical_hash = ?
                WHERE singleton = 1
                """,
                (source_seq, logical_hash),
            )
        return logical_hash

    def logical_hash(self) -> str:
        exact = tuple(
            tuple(row)
            for row in self._connection.execute(
                """
                SELECT item_id, item_type, source_ref, source_locator, occurred_at,
                       valid_from, valid_to, recorded_from, recorded_to, statement,
                       CAST(evidence_refs_json AS TEXT), source_seq
                FROM projection_exact ORDER BY item_type, item_id
                """
            )
        )
        adjacency = tuple(
            tuple(row)
            for row in self._connection.execute(
                """
                SELECT relation_id, from_type, from_id, to_type, to_id, relation_type,
                       origin, CAST(evidence_refs_json AS TEXT), source_seq
                FROM projection_adjacency ORDER BY relation_id
                """
            )
        )
        fts = tuple(
            tuple(row)
            for row in self._connection.execute(
                """
                SELECT item_id, item_type, source_ref, source_locator, content
                FROM projection_fts ORDER BY item_type, item_id, content
                """
            )
        )
        return logical_rows_hash((exact, adjacency, fts))

    def validate(self) -> None:
        try:
            quick = str(self._connection.execute("PRAGMA quick_check").fetchone()[0])
            if quick != "ok":
                raise ProjectionCorruptError("SQLite quick_check failed")
            stored = self._connection.execute(
                "SELECT source_seq, state, logical_hash FROM projection_state WHERE singleton = 1"
            ).fetchone()
            if stored is None or stored[1] != "active" or stored[2] != self.logical_hash():
                raise ProjectionCorruptError("projection manifest does not match logical rows")
        except sqlite3.DatabaseError as error:
            raise ProjectionCorruptError("disposable projection is corrupt") from error

    def exact(
        self,
        *,
        item_id: str | None = None,
        source_ref: str | None = None,
        source_locator: str | None = None,
        occurred_from: str | None = None,
        occurred_to: str | None = None,
        valid_at: str | None = None,
        known_at: str | None = None,
        limit: int = 20,
    ) -> tuple[ExactHit, ...]:
        if not 1 <= limit <= 100:
            raise ValueError("exact lookup limit must be between 1 and 100")
        clauses = ["1 = 1"]
        parameters: list[object] = []
        if item_id is not None:
            clauses.append("item_id = ?")
            parameters.append(item_id)
        if source_ref is not None:
            clauses.append("normalized_source = ?")
            parameters.append(normalize_source(source_ref))
        if source_locator is not None:
            clauses.append("normalized_locator = ?")
            parameters.append(normalize_locator(source_locator))
        if occurred_from is not None:
            clauses.append("occurred_at >= ?")
            parameters.append(occurred_from)
        if occurred_to is not None:
            clauses.append("occurred_at <= ?")
            parameters.append(occurred_to)
        if valid_at is not None:
            clauses.append("valid_from IS NOT NULL AND valid_from <= ? AND (valid_to IS NULL OR valid_to >= ?)")
            parameters.extend((valid_at, valid_at))
        if known_at is not None:
            clauses.append("recorded_from <= ? AND (recorded_to IS NULL OR recorded_to >= ?)")
            parameters.extend((known_at, known_at))
        parameters.append(limit)
        rows = self._connection.execute(
            f"""
            SELECT item_id, item_type, source_ref, source_locator, occurred_at,
                   statement, evidence_refs_json, source_seq
            FROM projection_exact WHERE {' AND '.join(clauses)}
            ORDER BY source_seq, item_type, item_id LIMIT ?
            """,
            parameters,
        )
        return tuple(
            ExactHit(
                item_id=row[0], item_type=row[1], source_ref=row[2],
                source_locator=row[3], occurred_at=row[4], statement=row[5],
                evidence_refs=_json_tuple(row[6]), source_seq=int(row[7])
            )
            for row in rows
            if not self._any_deleted(str(row[0]), *_json_tuple(row[6]))
        )

    def fts(self, query: str, *, limit: int = 10, snippet_tokens: int = 24) -> tuple[FTSHit, ...]:
        if not 1 <= limit <= 50:
            raise ValueError("FTS result limit must be between 1 and 50")
        if not 4 <= snippet_tokens <= 64:
            raise ValueError("FTS snippet token bound must be between 4 and 64")
        expression = bounded_fts_query(query)
        if not expression:
            return ()
        deleted_fts_ids = self._deleted_journal_fts_ids()
        try:
            rows = self._connection.execute(
                """
                SELECT item_id, item_type, source_ref, source_locator,
                       bm25(projection_fts) AS score,
                       snippet(projection_fts, 4, '[', ']', '...', ?) AS excerpt
                FROM projection_fts WHERE projection_fts MATCH ?
                ORDER BY score, item_type, item_id LIMIT ?
                """,
                (snippet_tokens, expression, limit),
            )
            return tuple(
                FTSHit(
                    item_id=row[0], item_type=row[1], source_ref=row[2],
                    source_locator=row[3], score=round(float(row[4]), 8), snippet=row[5]
                )
                for row in rows
                if not self._is_deleted(str(row[0])) and str(row[0]) not in deleted_fts_ids
            )
        except sqlite3.OperationalError as error:
            if "fts5" in str(error).casefold() or "no such table" in str(error).casefold():
                raise MissingFTS5Error("required FTS5 projection is unavailable") from error
            raise

    def adjacent(
        self,
        owned_id: str,
        *,
        direction: Literal["from", "to", "both"] = "both",
        relation_type: str | None = None,
        limit: int = 20,
    ) -> tuple[AdjacencyHit, ...]:
        if not 1 <= limit <= 100:
            raise ValueError("adjacency limit must be between 1 and 100")
        clauses: list[str]
        parameters: list[object]
        if direction == "from":
            clauses, parameters = ["from_id = ?"], [owned_id]
        elif direction == "to":
            clauses, parameters = ["to_id = ?"], [owned_id]
        elif direction == "both":
            clauses, parameters = ["(from_id = ? OR to_id = ?)"], [owned_id, owned_id]
        else:
            raise ValueError("unknown adjacency direction")
        if relation_type is not None:
            clauses.append("relation_type = ?")
            parameters.append(relation_type)
        parameters.append(limit)
        rows = self._connection.execute(
            f"""
            SELECT relation_id, from_type, from_id, to_type, to_id, relation_type,
                   origin, evidence_refs_json, source_seq
            FROM projection_adjacency WHERE {' AND '.join(clauses)}
            ORDER BY relation_type, relation_id LIMIT ?
            """,
            parameters,
        )
        return tuple(
            AdjacencyHit(
                relation_id=row[0], from_type=row[1], from_id=row[2], to_type=row[3],
                to_id=row[4], relation_type=row[5], origin=row[6],
                evidence_refs=_json_tuple(row[7]), source_seq=int(row[8])
            )
            for row in rows
            if not self._any_deleted(
                str(row[0]), str(row[2]), str(row[4]), *_json_tuple(row[7])
            )
        )
