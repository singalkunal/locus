"""Content-free deletion guard and external watermark plumbing for Gate 2.

Full tombstone, purge, race, restore, and compaction behavior belongs to Gate 3.
This module only durably records hashed owned ids before a future canonical
deletion transaction and advances an injected external watermark.
"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from typing import Protocol

from locus.contracts.canonical import canonical_bytes, stable_hash

from .errors import StaleDeletionGuardError


class DeletionWatermarkProvider(Protocol):
    def current_epoch(self) -> int: ...

    def advance(self, *, epoch: int, guard_hash: str) -> None: ...


def content_free_id_hash(owned_id: str) -> str:
    return f"sha256:{hashlib.sha256(owned_id.encode('utf-8')).hexdigest()}"


class DeletionGuard:
    def __init__(self, path: Path, *, watermark: DeletionWatermarkProvider) -> None:
        self.path = path
        self._watermark = watermark
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        os.chmod(path.parent, 0o700)
        if not path.exists():
            descriptor = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            os.close(descriptor)
            self._fsync_directory(path.parent)
        os.chmod(path, 0o600)
        entries = self.entries()
        guard_epoch = max((int(item["epoch"]) for item in entries), default=0)
        watermark_epoch = watermark.current_epoch()
        if guard_epoch < watermark_epoch:
            raise StaleDeletionGuardError(
                "deletion guard is older than the external watermark"
            )
        if guard_epoch > watermark_epoch:
            watermark.advance(
                epoch=guard_epoch,
                guard_hash=str(entries[-1]["entry_hash"]),
            )

    @staticmethod
    def _fsync_directory(path: Path) -> None:
        flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0)
        descriptor = os.open(path, flags)
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)

    def append(self, *, epoch: int, target_ids: tuple[str, ...]) -> str:
        if epoch <= self._watermark.current_epoch():
            raise ValueError("deletion guard epoch must advance the external watermark")
        if not target_ids:
            raise ValueError("deletion guard requires at least one owned id")
        entry = {
            "epoch": epoch,
            "id_hashes": tuple(sorted({content_free_id_hash(item) for item in target_ids})),
        }
        entry_hash = stable_hash(entry)
        line = canonical_bytes({**entry, "entry_hash": entry_hash}) + b"\n"
        with self.path.open("ab", buffering=0) as stream:
            stream.write(line)
            os.fsync(stream.fileno())
        self._fsync_directory(self.path.parent)
        self._watermark.advance(epoch=epoch, guard_hash=entry_hash)
        return entry_hash

    def entries(self) -> tuple[dict[str, object], ...]:
        result: list[dict[str, object]] = []
        with self.path.open("rb") as stream:
            for raw_line in stream:
                if not raw_line.strip():
                    continue
                value = json.loads(raw_line)
                entry_hash = value.pop("entry_hash")
                if stable_hash(value) != entry_hash:
                    raise ValueError("deletion guard integrity check failed")
                value["entry_hash"] = entry_hash
                result.append(value)
        epochs = [int(item["epoch"]) for item in result]
        if epochs != sorted(set(epochs)):
            raise ValueError("deletion guard epochs are not strictly ordered")
        return tuple(result)

    def contains(self, owned_id: str) -> bool:
        expected = content_free_id_hash(owned_id)
        return any(expected in item["id_hashes"] for item in self.entries())
