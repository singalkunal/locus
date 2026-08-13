"""Strict bounded DTOs for the local Gate 5 native seam."""

from __future__ import annotations

import base64
import binascii
import hashlib
from typing import Any, Literal

from pydantic import AwareDatetime, Field, model_validator

from locus.contracts.models_v2 import Hash, NonEmptyText, OwnedId, StrictModelV2
from locus.transports.native_gate5_v2 import (
    MAX_REQUEST_LINE_BYTES,
    MAX_RESPONSE_LINE_BYTES,
    PROTOCOL_VERSION,
)


_RESERVED_AUTHORITY_FIELDS = {
    "authenticated_role",
    "capability_token",
    "client_id",
    "effective_scopes",
    "principal_id",
    "role",
    "scope",
    "scopes",
    "transport_session_ref",
}


def _find_reserved(value: Any) -> str | None:
    if isinstance(value, dict):
        for key, item in value.items():
            if key in _RESERVED_AUTHORITY_FIELDS:
                return key
            found = _find_reserved(item)
            if found:
                return found
    elif isinstance(value, (list, tuple)):
        for item in value:
            found = _find_reserved(item)
            if found:
                return found
    return None


class NativeEvidenceV2(StrictModelV2):
    evidence_id: OwnedId
    observation_id: OwnedId
    source_ref: OwnedId
    source_locator: NonEmptyText = Field(max_length=512)
    application_bundle_id: NonEmptyText = Field(max_length=255)
    occurred_at: AwareDatetime
    content: NonEmptyText = Field(max_length=16_384)
    content_encoding: Literal["plain_utf8", "base64"]
    content_sha256: Hash
    modality: Literal["visual_checkpoint", "selected_text", "pixels_only"]
    author_origin: Literal["source", "acquisition"]
    authority_class: Literal["observation", "source_statement"]
    transformation_chain: tuple[NonEmptyText, ...] = Field(min_length=1, max_length=4)

    def plaintext(self) -> str:
        if self.content_encoding == "plain_utf8":
            raw = self.content.encode("utf-8")
        else:
            try:
                raw = base64.b64decode(self.content, validate=True)
            except binascii.Error as error:
                raise ValueError("native evidence encoding is invalid") from error
        if len(raw) > 12 * 1024:
            raise ValueError("native evidence content bound exceeded")
        actual = "sha256:" + hashlib.sha256(raw).hexdigest()
        if actual != self.content_sha256:
            raise ValueError("native evidence integrity mismatch")
        try:
            return raw.decode("utf-8")
        except UnicodeDecodeError as error:
            raise ValueError("native synthetic evidence must be UTF-8") from error


class NativeIngressV2(StrictModelV2):
    interaction_id: OwnedId
    instruction: NonEmptyText = Field(max_length=2_000)
    checkpoint: NativeEvidenceV2
    referents: tuple[NativeEvidenceV2, NativeEvidenceV2]

    @model_validator(mode="after")
    def distinct_two_app_graph(self) -> "NativeIngressV2":
        if len({item.application_bundle_id for item in self.referents}) != 2:
            raise ValueError("native ingress requires exactly two distinct applications")
        ids = (self.checkpoint.evidence_id, *(item.evidence_id for item in self.referents))
        if len(set(ids)) != 3:
            raise ValueError("native ingress evidence ids must be distinct")
        return self


class NativeGate5RequestV2(StrictModelV2):
    protocol_version: Literal["locus.native_gate5.v2"] = PROTOCOL_VERSION
    request_id: OwnedId
    operation: Literal[
        "prepare",
        "confirm_dispatch",
        "confirm_expansion",
        "prepare_cancel",
        "confirm_cancel",
        "finish_correctness",
    ]
    payload: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="before")
    @classmethod
    def reject_caller_authority(cls, value: Any) -> Any:
        if isinstance(value, dict):
            found = _find_reserved(value.get("payload", {}))
            if found:
                raise ValueError("caller authority fields are forbidden")
        return value


class NativeGate5ErrorV2(StrictModelV2):
    code: NonEmptyText
    message: NonEmptyText


class NativeGate5ResponseV2(StrictModelV2):
    protocol_version: Literal["locus.native_gate5.v2"] = PROTOCOL_VERSION
    request_id: OwnedId
    operation: NonEmptyText
    outcome: Literal["succeeded", "denied"]
    payload: dict[str, Any] = Field(default_factory=dict)
    error: NativeGate5ErrorV2 | None = None


class DisclosureDTO(StrictModelV2):
    preview_id: OwnedId
    preview_hash: Hash
    destination_id: OwnedId
    destination_label: NonEmptyText
    session_ref: OwnedId
    workspace_ref: OwnedId
    action_preview: NonEmptyText
    bundle_id: OwnedId
    context_receipt_id: OwnedId
    serialized_hash: Hash
    compiled_at: AwareDatetime
    token_count: int = Field(ge=0, le=4_000)
    current_item_ids: tuple[OwnedId, ...] = Field(max_length=12)
    memory_item_ids: tuple[OwnedId, ...] = Field(max_length=6)
    evidence_item_ids: tuple[OwnedId, ...] = Field(max_length=12)
    included_labels: tuple[NonEmptyText, ...] = Field(max_length=20)
    omissions: tuple[NonEmptyText, ...] = Field(max_length=16)
    confirmed: bool = False
