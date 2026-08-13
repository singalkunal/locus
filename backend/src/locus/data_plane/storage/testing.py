"""Synthetic-only Gate 2 test doubles.

``DeterministicFakeEnvelopeNotCryptography`` deliberately preserves plaintext
and provides no confidentiality, integrity, key-management, or cryptographic
claim.  It is permitted only for synthetic fixtures and tests.  Production must
inject a reviewed envelope and Keychain-backed provider.
"""

from __future__ import annotations

import errno
from dataclasses import dataclass


class DeterministicFakeKeyProviderNotKeychain:
    def key_handle_for(self, evidence_id: str) -> object:
        return f"SYNTHETIC-FAKE-KEY-HANDLE:{evidence_id}"


class DeterministicFakeEnvelopeNotCryptography:
    algorithm_label = "DETERMINISTIC_FAKE_ENVELOPE_NOT_CRYPTOGRAPHY"
    _prefix = b"LOCUS-SYNTHETIC-FAKE-ENVELOPE-V1\n"

    def seal(self, plaintext: bytes, *, evidence_id: str, key_handle: object) -> bytes:
        del key_handle
        return self._prefix + evidence_id.encode("utf-8") + b"\n" + plaintext

    def open(self, envelope: bytes, *, evidence_id: str, key_handle: object) -> bytes:
        del key_handle
        expected = self._prefix + evidence_id.encode("utf-8") + b"\n"
        if not envelope.startswith(expected):
            raise ValueError("synthetic fake envelope framing mismatch")
        return envelope[len(expected) :]


class InMemoryFakeDeletionWatermarkNotKeychain:
    def __init__(self) -> None:
        self.epoch = 0
        self.guard_hash: str | None = None

    def current_epoch(self) -> int:
        return self.epoch

    def advance(self, *, epoch: int, guard_hash: str) -> None:
        if epoch <= self.epoch:
            raise ValueError("synthetic watermark must advance monotonically")
        self.epoch = epoch
        self.guard_hash = guard_hash


@dataclass
class OneShotFailurePlan:
    """Raise exactly once at a named synthetic failpoint."""

    point: str | None = None
    exception: BaseException | None = None
    fired: bool = False

    def __call__(self, point: str) -> None:
        if self.point == point and not self.fired:
            self.fired = True
            if self.exception is not None:
                raise self.exception
            raise RuntimeError(f"synthetic crash at {point}")


def synthetic_disk_full_plan(point: str) -> OneShotFailurePlan:
    return OneShotFailurePlan(point=point, exception=OSError(errno.ENOSPC, "synthetic disk full"))
