"""Synthetic-only erasable key provider for Gate 3 tests and fixtures."""

from __future__ import annotations


class DeterministicErasableFakeKeyProviderNotKeychain:
    """Tracks content-free erased aliases without making a Keychain claim."""

    def __init__(self) -> None:
        self.erased_aliases: set[str] = set()

    def key_handle_for(self, evidence_id: str) -> object:
        return f"SYNTHETIC-ERASABLE-FAKE-KEY:{evidence_id}"

    def destroy_key_alias(self, key_alias: str) -> None:
        self.erased_aliases.add(key_alias)
