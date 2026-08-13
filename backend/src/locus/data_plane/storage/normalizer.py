"""Deterministic normalization shared by canonical storage and projections."""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable

from locus.contracts.canonical import canonical_bytes, stable_hash
from locus.contracts.models_v2 import JournalEvent

NORMALIZER_VERSION = "gate2-nfkc-ws-v1"
MAX_QUERY_CHARACTERS = 256
MAX_QUERY_TERMS = 16
_WHITESPACE = re.compile(r"\s+")
_FTS_TERM = re.compile(r"[^\W_]+(?:[-'][^\W_]+)*", re.UNICODE)


def normalize_text(value: str) -> str:
    """Normalize Unicode and whitespace without erasing source-visible case."""

    return _WHITESPACE.sub(" ", unicodedata.normalize("NFKC", value)).strip()


def normalize_source(value: str) -> str:
    """Normalize an owned source identifier for exact matching."""

    return normalize_text(value).casefold()


def normalize_locator(value: str) -> str:
    """Normalize a source locator while preserving case-sensitive meaning."""

    return normalize_text(value)


def bounded_fts_query(value: str) -> str:
    """Turn untrusted query text into a bounded literal-token FTS5 query."""

    normalized = normalize_text(value[:MAX_QUERY_CHARACTERS])
    terms = _FTS_TERM.findall(normalized)[:MAX_QUERY_TERMS]
    # Quoting each token prevents callers from injecting FTS operators.  A
    # doubled quote is FTS5's literal quote escape.
    return " OR ".join(f'"{term.replace(chr(34), chr(34) * 2)}"' for term in terms)


def normalize_replay_events(events: Iterable[JournalEvent]) -> tuple[JournalEvent, ...]:
    """Deduplicate exact retries and restore canonical sequence order."""

    by_seq: dict[int, JournalEvent] = {}
    by_key: dict[str, JournalEvent] = {}
    for event in events:
        previous_seq = by_seq.get(event.seq)
        if previous_seq is not None and canonical_bytes(previous_seq) != canonical_bytes(event):
            raise ValueError("journal sequence conflict")
        previous_key = by_key.get(event.idempotency_key)
        if previous_key is not None and canonical_bytes(previous_key) != canonical_bytes(event):
            raise ValueError("journal idempotency conflict")
        by_seq[event.seq] = event
        by_key[event.idempotency_key] = event

    ordered = tuple(by_seq[seq] for seq in sorted(by_seq))
    if ordered and tuple(event.seq for event in ordered) != tuple(
        range(ordered[0].seq, ordered[-1].seq + 1)
    ):
        raise ValueError("journal replay frontier contains a sequence gap")
    return ordered


def logical_rows_hash(rows: Iterable[object]) -> str:
    """Hash normalized logical rows rather than SQLite's physical bytes."""

    return stable_hash(tuple(rows))
