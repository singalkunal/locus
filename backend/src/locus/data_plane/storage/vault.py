"""Crash-safe evidence envelopes behind owned identifiers.

This module defines protocol seams only.  It intentionally provides no default
encryption or key implementation: packaging must inject both after the binding
and Keychain lifecycle are selected.  Gate 2 tests use an explicitly named fake
from ``storage.testing`` and make no cryptographic claim.
"""

from __future__ import annotations

import errno
import hashlib
import os
import stat
import tempfile
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Protocol

from locus.contracts.canonical import stable_hash

from .errors import MissingPayloadError, PayloadIntegrityError, StorageFullError

FailureInjector = Callable[[str], None]


class EvidenceKeyProvider(Protocol):
    """Supplies an opaque key handle without exposing storage policy here."""

    def key_handle_for(self, evidence_id: str) -> object: ...


class EvidenceKeyDestroyer(Protocol):
    """Erases a key through the same content-free alias used by recovery."""

    def destroy_key_alias(self, key_alias: str) -> None: ...


class EvidenceEnvelope(Protocol):
    """Seals and opens one evidence payload using an injected key handle."""

    algorithm_label: str

    def seal(self, plaintext: bytes, *, evidence_id: str, key_handle: object) -> bytes: ...

    def open(self, envelope: bytes, *, evidence_id: str, key_handle: object) -> bytes: ...


def _noop_failpoint(_: str) -> None:
    return None


class EvidenceVault:
    """Owned-id facade for payload-first, fsync-ordered envelope writes."""

    def __init__(
        self,
        root: Path,
        *,
        envelope: EvidenceEnvelope,
        key_provider: EvidenceKeyProvider,
        failpoint: FailureInjector | None = None,
        max_payload_bytes: int = 2 * 1024 * 1024,
    ) -> None:
        self.root = root
        self._envelope = envelope
        self._key_provider = key_provider
        self._failpoint = failpoint or _noop_failpoint
        self._max_payload_bytes = max_payload_bytes
        self._prepare_directory(root)
        self._staging = root / ".staging"
        self._prepare_directory(self._staging)

    @staticmethod
    def _prepare_directory(path: Path) -> None:
        path.mkdir(parents=True, exist_ok=True, mode=0o700)
        os.chmod(path, 0o700)

    @staticmethod
    def payload_name(evidence_id: str) -> str:
        return f"{hashlib.sha256(evidence_id.encode('utf-8')).hexdigest()}.envelope"

    def _path(self, evidence_id: str) -> Path:
        return self.root / self.payload_name(evidence_id)

    @property
    def envelope_label(self) -> str:
        return self._envelope.algorithm_label

    @staticmethod
    def _fsync_directory(path: Path) -> None:
        flags = os.O_RDONLY
        if hasattr(os, "O_DIRECTORY"):
            flags |= os.O_DIRECTORY
        descriptor = os.open(path, flags)
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)

    def store(self, evidence_id: str, plaintext: bytes) -> str:
        """Durably publish an envelope and return its content-free filename.

        Ordering is: temporary write, file fsync, atomic rename, directory
        fsync.  The caller must begin its canonical transaction only after this
        method returns.
        """

        if not plaintext or len(plaintext) > self._max_payload_bytes:
            raise ValueError("evidence payload is empty or exceeds the configured bound")
        final_path = self._path(evidence_id)
        key_handle = self._key_provider.key_handle_for(evidence_id)
        envelope = self._envelope.seal(
            plaintext, evidence_id=evidence_id, key_handle=key_handle
        )
        if not envelope or len(envelope) > self._max_payload_bytes + 64 * 1024:
            raise ValueError("evidence envelope is empty or exceeds the configured bound")

        if final_path.exists():
            if self._read_envelope(final_path) != envelope:
                raise PayloadIntegrityError("owned evidence id maps to a different envelope")
            # A previous process may have stopped after rename but before the
            # containing-directory fsync.  Retrying the same owned id completes
            # that durability barrier before canonical commit.
            self._fsync_directory(self.root)
            return final_path.name

        temp_path: Path | None = None
        try:
            self._failpoint("before_payload_temp_write")
            descriptor, raw_temp = tempfile.mkstemp(prefix="payload-", dir=self._staging)
            temp_path = Path(raw_temp)
            os.fchmod(descriptor, 0o600)
            try:
                with os.fdopen(descriptor, "wb", closefd=True) as stream:
                    stream.write(envelope)
                    stream.flush()
                    self._failpoint("before_payload_fsync")
                    os.fsync(stream.fileno())
            except Exception:
                # fdopen owns the descriptor once constructed.
                raise
            self._failpoint("after_payload_fsync")
            self._failpoint("before_payload_rename")
            os.replace(temp_path, final_path)
            temp_path = None
            os.chmod(final_path, 0o600)
            self._failpoint("after_payload_rename")
            self._fsync_directory(self.root)
            self._failpoint("after_payload_directory_fsync")
            return final_path.name
        except OSError as error:
            if error.errno in {errno.ENOSPC, errno.EDQUOT}:
                raise StorageFullError("evidence vault is full") from error
            raise
        finally:
            if temp_path is not None:
                try:
                    temp_path.unlink()
                except FileNotFoundError:
                    pass

    def exists(self, evidence_id: str) -> bool:
        return self._path(evidence_id).is_file()

    def _read_envelope(self, path: Path) -> bytes:
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
        try:
            descriptor = os.open(path, flags)
        except FileNotFoundError:
            raise
        except OSError as error:
            raise PayloadIntegrityError("evidence envelope cannot be opened safely") from error
        try:
            metadata = os.fstat(descriptor)
            if not stat.S_ISREG(metadata.st_mode):
                raise PayloadIntegrityError("evidence envelope is not a regular file")
            if stat.S_IMODE(metadata.st_mode) & 0o077:
                raise PayloadIntegrityError("evidence envelope permissions are not restrictive")
            maximum = self._max_payload_bytes + 64 * 1024
            if metadata.st_size <= 0 or metadata.st_size > maximum:
                raise PayloadIntegrityError("evidence envelope size exceeds its configured bound")
            with os.fdopen(descriptor, "rb", closefd=False) as stream:
                envelope = stream.read(maximum + 1)
            if len(envelope) != metadata.st_size:
                raise PayloadIntegrityError("evidence envelope changed while being read")
            return envelope
        finally:
            os.close(descriptor)

    def read(self, evidence_id: str, integrity_hash: str) -> bytes:
        path = self._path(evidence_id)
        try:
            envelope = self._read_envelope(path)
        except FileNotFoundError as error:
            raise MissingPayloadError("canonical evidence payload is missing") from error
        try:
            plaintext = self._envelope.open(
                envelope,
                evidence_id=evidence_id,
                key_handle=self._key_provider.key_handle_for(evidence_id),
            )
        except Exception as error:
            raise PayloadIntegrityError("evidence envelope could not be opened") from error
        try:
            decoded = plaintext.decode("utf-8")
        except UnicodeDecodeError as error:
            raise PayloadIntegrityError("evidence payload is not valid UTF-8") from error
        if stable_hash(decoded) != integrity_hash:
            raise PayloadIntegrityError("evidence payload integrity hash mismatch")
        return plaintext

    def payload_names(self) -> tuple[str, ...]:
        return tuple(sorted(path.name for path in self.root.glob("*.envelope") if path.is_file()))

    @staticmethod
    def key_alias(evidence_id: str) -> str:
        return f"sha256:{hashlib.sha256(evidence_id.encode('utf-8')).hexdigest()}"

    @staticmethod
    def _payload_name_for_alias(key_alias: str) -> str:
        prefix = "sha256:"
        digest = key_alias.removeprefix(prefix)
        if not key_alias.startswith(prefix) or len(digest) != 64:
            raise ValueError("evidence key alias must be a sha256 digest")
        try:
            int(digest, 16)
        except ValueError as error:
            raise ValueError("evidence key alias must be a sha256 digest") from error
        return f"{digest}.envelope"

    def destroy(self, evidence_id: str) -> bool:
        """Erase the key before unlinking one owned evidence envelope.

        Destruction is deliberately unavailable unless the injected key
        provider implements the content-free alias erasure seam.  Gate 2
        providers remain valid for admission/read-only use, while Gate 3 cannot
        accidentally claim deletion with a provider that only supplies keys.
        """

        return bool(self.destroy_guarded((self.key_alias(evidence_id),)))

    def destroy_guarded(self, key_aliases: Iterable[str]) -> tuple[str, ...]:
        """Idempotently erase keys and envelopes selected by recovery aliases."""

        existing = set(self.payload_names())
        targets = tuple(
            sorted(
                (alias, self._payload_name_for_alias(alias))
                for alias in set(key_aliases)
                if self._payload_name_for_alias(alias) in existing
            )
        )
        if not targets:
            return ()
        destroy_key = getattr(self._key_provider, "destroy_key_alias", None)
        if not callable(destroy_key):
            raise RuntimeError(
                "evidence key provider does not support content-free key erasure"
            )
        removed: list[str] = []
        for key_alias, payload_name in targets:
            self._failpoint("before_evidence_key_erasure")
            destroy_key(key_alias)
            self._failpoint("after_evidence_key_erasure")
            path = self.root / payload_name
            self._failpoint("before_evidence_payload_unlink")
            try:
                path.unlink()
            except FileNotFoundError:
                pass
            else:
                removed.append(payload_name)
            self._failpoint("after_evidence_payload_unlink")
        self._fsync_directory(self.root)
        self._failpoint("after_evidence_destroy_directory_fsync")
        return tuple(removed)

    def orphan_names(self, committed_evidence_ids: Iterable[str]) -> tuple[str, ...]:
        expected = {self.payload_name(evidence_id) for evidence_id in committed_evidence_ids}
        return tuple(name for name in self.payload_names() if name not in expected)
