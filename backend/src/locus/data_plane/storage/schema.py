"""Canonical Gate 2 SQLite schema.

Canonical tables contain the immutable v2 journal, its replay inputs, durable
governance/outbox records, and evidence metadata.  Tables prefixed with
``projection_`` plus the FTS virtual table are disposable and rebuildable.
"""

from __future__ import annotations

SCHEMA_VERSION = 2
PROJECTION_SCHEMA_VERSION = "gate2-projection-v1"

CANONICAL_SCHEMA = """
CREATE TABLE IF NOT EXISTS schema_metadata (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
) STRICT;

CREATE TABLE IF NOT EXISTS journal_events (
    seq INTEGER PRIMARY KEY CHECK(seq >= 1),
    event_id TEXT NOT NULL UNIQUE,
    event_type TEXT NOT NULL,
    schema_version TEXT NOT NULL CHECK(schema_version = 'v2'),
    occurred_at TEXT NOT NULL,
    recorded_at TEXT NOT NULL,
    actor_origin TEXT NOT NULL,
    actor_role TEXT NOT NULL,
    subject_ids_json BLOB NOT NULL,
    idempotency_key TEXT NOT NULL UNIQUE,
    authority_class TEXT NOT NULL,
    payload_ref TEXT NOT NULL,
    payload_hash TEXT NOT NULL,
    payload_json BLOB NOT NULL,
    evidence_refs_json BLOB NOT NULL,
    correction_epoch INTEGER NOT NULL CHECK(correction_epoch >= 0),
    deletion_epoch INTEGER NOT NULL CHECK(deletion_epoch >= 0),
    policy_revision INTEGER NOT NULL CHECK(policy_revision >= 1),
    event_json BLOB NOT NULL
) STRICT;

CREATE INDEX IF NOT EXISTS journal_events_type_seq
    ON journal_events(event_type, seq);
CREATE INDEX IF NOT EXISTS journal_events_recorded_seq
    ON journal_events(recorded_at, seq);

CREATE TABLE IF NOT EXISTS event_subjects (
    event_seq INTEGER NOT NULL REFERENCES journal_events(seq) ON DELETE RESTRICT,
    ordinal INTEGER NOT NULL CHECK(ordinal >= 0),
    subject_id TEXT NOT NULL,
    PRIMARY KEY(event_seq, ordinal),
    UNIQUE(event_seq, subject_id)
) STRICT;
CREATE INDEX IF NOT EXISTS event_subjects_subject
    ON event_subjects(subject_id, event_seq);

CREATE TABLE IF NOT EXISTS event_evidence_refs (
    event_seq INTEGER NOT NULL REFERENCES journal_events(seq) ON DELETE RESTRICT,
    ordinal INTEGER NOT NULL CHECK(ordinal >= 0),
    evidence_id TEXT NOT NULL,
    PRIMARY KEY(event_seq, ordinal),
    UNIQUE(event_seq, evidence_id)
) STRICT;
CREATE INDEX IF NOT EXISTS event_evidence_refs_evidence
    ON event_evidence_refs(evidence_id, event_seq);

CREATE TABLE IF NOT EXISTS evidence_records (
    evidence_id TEXT PRIMARY KEY,
    observation_id TEXT NOT NULL,
    source_ref TEXT NOT NULL,
    normalized_source TEXT NOT NULL,
    source_locator TEXT NOT NULL,
    normalized_locator TEXT NOT NULL,
    occurred_at TEXT NOT NULL,
    recorded_at TEXT NOT NULL,
    modality TEXT NOT NULL,
    payload_ref TEXT NOT NULL UNIQUE,
    integrity_hash TEXT NOT NULL,
    envelope_label TEXT NOT NULL,
    author_origin TEXT NOT NULL,
    authority_class TEXT NOT NULL,
    acquired_by TEXT NOT NULL,
    transformation_chain_json BLOB NOT NULL,
    source_coordinates_json BLOB,
    policy_decision_id TEXT NOT NULL,
    retention_class TEXT NOT NULL,
    admitted_event_seq INTEGER NOT NULL REFERENCES journal_events(seq) ON DELETE RESTRICT,
    descriptor_json BLOB NOT NULL
) STRICT;
CREATE INDEX IF NOT EXISTS evidence_source_locator_time
    ON evidence_records(normalized_source, normalized_locator, occurred_at, evidence_id);
CREATE INDEX IF NOT EXISTS evidence_observation
    ON evidence_records(observation_id, evidence_id);

CREATE TABLE IF NOT EXISTS episodes (
    episode_id TEXT PRIMARY KEY,
    started_at TEXT NOT NULL,
    ended_at TEXT NOT NULL,
    recorded_at TEXT NOT NULL,
    boundary_basis TEXT NOT NULL,
    grounding_state TEXT NOT NULL,
    status TEXT NOT NULL,
    grounded_event_seq INTEGER NOT NULL REFERENCES journal_events(seq) ON DELETE RESTRICT,
    episode_json BLOB NOT NULL
) STRICT;

CREATE TABLE IF NOT EXISTS episode_observations (
    episode_id TEXT NOT NULL REFERENCES episodes(episode_id) ON DELETE RESTRICT,
    ordinal INTEGER NOT NULL CHECK(ordinal >= 0),
    observation_id TEXT NOT NULL,
    PRIMARY KEY(episode_id, ordinal),
    UNIQUE(episode_id, observation_id)
) STRICT;

CREATE TABLE IF NOT EXISTS episode_evidence (
    episode_id TEXT NOT NULL REFERENCES episodes(episode_id) ON DELETE RESTRICT,
    ordinal INTEGER NOT NULL CHECK(ordinal >= 0),
    evidence_id TEXT NOT NULL REFERENCES evidence_records(evidence_id) ON DELETE RESTRICT,
    PRIMARY KEY(episode_id, ordinal),
    UNIQUE(episode_id, evidence_id)
) STRICT;

CREATE TABLE IF NOT EXISTS memory_promotions (
    memory_id TEXT PRIMARY KEY,
    candidate_id TEXT,
    promoted_at TEXT NOT NULL,
    idempotency_key TEXT NOT NULL UNIQUE,
    promoted_event_seq INTEGER NOT NULL REFERENCES journal_events(seq) ON DELETE RESTRICT,
    promotion_json BLOB NOT NULL
) STRICT;

CREATE TABLE IF NOT EXISTS memory_relations (
    relation_id TEXT PRIMARY KEY,
    from_type TEXT NOT NULL,
    from_id TEXT NOT NULL,
    to_type TEXT NOT NULL,
    to_id TEXT NOT NULL,
    relation_type TEXT NOT NULL,
    origin TEXT NOT NULL,
    status TEXT NOT NULL,
    recorded_from TEXT NOT NULL,
    recorded_to TEXT,
    source_event_seq INTEGER NOT NULL REFERENCES journal_events(seq) ON DELETE RESTRICT,
    relation_json BLOB NOT NULL
) STRICT;
CREATE INDEX IF NOT EXISTS relations_from
    ON memory_relations(from_id, relation_type, relation_id);
CREATE INDEX IF NOT EXISTS relations_to
    ON memory_relations(to_id, relation_type, relation_id);

CREATE TABLE IF NOT EXISTS policy_records (
    policy_record_id TEXT PRIMARY KEY,
    event_seq INTEGER NOT NULL UNIQUE REFERENCES journal_events(seq) ON DELETE RESTRICT,
    event_type TEXT NOT NULL,
    policy_revision INTEGER NOT NULL,
    record_hash TEXT NOT NULL,
    record_json BLOB NOT NULL
) STRICT;

CREATE TABLE IF NOT EXISTS feedback_records (
    feedback_id TEXT PRIMARY KEY,
    event_seq INTEGER NOT NULL UNIQUE REFERENCES journal_events(seq) ON DELETE RESTRICT,
    idempotency_key TEXT NOT NULL UNIQUE,
    record_hash TEXT NOT NULL,
    record_json BLOB NOT NULL
) STRICT;

CREATE TABLE IF NOT EXISTS delivery_records (
    delivery_id TEXT NOT NULL,
    state_ordinal INTEGER NOT NULL CHECK(state_ordinal >= 0),
    event_seq INTEGER NOT NULL UNIQUE REFERENCES journal_events(seq) ON DELETE RESTRICT,
    event_type TEXT NOT NULL,
    state TEXT NOT NULL,
    record_hash TEXT NOT NULL,
    record_json BLOB NOT NULL,
    PRIMARY KEY(delivery_id, state_ordinal)
) STRICT;
CREATE INDEX IF NOT EXISTS delivery_records_latest
    ON delivery_records(delivery_id, state_ordinal DESC);

CREATE TABLE IF NOT EXISTS durable_outbox (
    outbox_id TEXT PRIMARY KEY,
    topic TEXT NOT NULL,
    object_id TEXT NOT NULL,
    source_event_seq INTEGER NOT NULL REFERENCES journal_events(seq) ON DELETE RESTRICT,
    state TEXT NOT NULL CHECK(state IN ('pending', 'published')),
    attempts INTEGER NOT NULL DEFAULT 0 CHECK(attempts >= 0),
    created_at TEXT NOT NULL,
    published_at TEXT,
    payload_hash TEXT NOT NULL,
    payload_json BLOB NOT NULL,
    UNIQUE(topic, object_id, source_event_seq)
) STRICT;
CREATE INDEX IF NOT EXISTS durable_outbox_pending
    ON durable_outbox(state, source_event_seq, outbox_id);

CREATE TABLE IF NOT EXISTS deletion_guard_frontier (
    singleton INTEGER PRIMARY KEY CHECK(singleton = 1),
    deletion_epoch INTEGER NOT NULL CHECK(deletion_epoch >= 0),
    guard_hash TEXT
) STRICT;
INSERT OR IGNORE INTO deletion_guard_frontier(singleton, deletion_epoch, guard_hash)
VALUES (1, 0, NULL);

CREATE TABLE IF NOT EXISTS projection_state (
    singleton INTEGER PRIMARY KEY CHECK(singleton = 1),
    schema_version TEXT NOT NULL,
    normalizer_version TEXT NOT NULL,
    source_seq INTEGER NOT NULL CHECK(source_seq >= 0),
    state TEXT NOT NULL,
    logical_hash TEXT NOT NULL
) STRICT;
INSERT OR IGNORE INTO projection_state(
    singleton, schema_version, normalizer_version, source_seq, state, logical_hash
) VALUES (1, 'gate2-projection-v1', 'gate2-nfkc-ws-v1', 0, 'empty',
          'sha256:e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855');
"""


PROJECTION_SCHEMA = """
CREATE TABLE IF NOT EXISTS projection_exact (
    item_id TEXT NOT NULL,
    item_type TEXT NOT NULL,
    source_ref TEXT,
    normalized_source TEXT,
    source_locator TEXT,
    normalized_locator TEXT,
    occurred_at TEXT,
    valid_from TEXT,
    valid_to TEXT,
    recorded_from TEXT NOT NULL,
    recorded_to TEXT,
    statement TEXT NOT NULL,
    evidence_refs_json BLOB NOT NULL,
    source_seq INTEGER NOT NULL,
    PRIMARY KEY(item_type, item_id)
) STRICT;
CREATE INDEX IF NOT EXISTS projection_exact_source_locator_time
    ON projection_exact(normalized_source, normalized_locator, occurred_at, item_type, item_id);
CREATE INDEX IF NOT EXISTS projection_exact_valid_time
    ON projection_exact(valid_from, valid_to, item_type, item_id);
CREATE INDEX IF NOT EXISTS projection_exact_recorded_time
    ON projection_exact(recorded_from, recorded_to, item_type, item_id);

CREATE TABLE IF NOT EXISTS projection_adjacency (
    relation_id TEXT PRIMARY KEY,
    from_type TEXT NOT NULL,
    from_id TEXT NOT NULL,
    to_type TEXT NOT NULL,
    to_id TEXT NOT NULL,
    relation_type TEXT NOT NULL,
    origin TEXT NOT NULL,
    evidence_refs_json BLOB NOT NULL,
    source_seq INTEGER NOT NULL
) STRICT;
CREATE INDEX IF NOT EXISTS projection_adjacency_from
    ON projection_adjacency(from_id, relation_type, relation_id);
CREATE INDEX IF NOT EXISTS projection_adjacency_to
    ON projection_adjacency(to_id, relation_type, relation_id);

CREATE VIRTUAL TABLE IF NOT EXISTS projection_fts USING fts5(
    item_id UNINDEXED,
    item_type UNINDEXED,
    source_ref UNINDEXED,
    source_locator UNINDEXED,
    content,
    tokenize = 'unicode61 remove_diacritics 2'
);
"""


DROP_PROJECTIONS = """
DROP TABLE IF EXISTS projection_fts;
DROP TABLE IF EXISTS projection_adjacency;
DROP TABLE IF EXISTS projection_exact;
"""
