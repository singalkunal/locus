"""Versioned, bounded local stdio/JSONL framing for Gate 5."""

from __future__ import annotations

import json
from typing import Any, BinaryIO, Mapping, Protocol

from locus.contracts.canonical import canonical_bytes


PROTOCOL_VERSION = "locus.native_gate5.v2"
MAX_REQUEST_LINE_BYTES = 64 * 1024
MAX_RESPONSE_LINE_BYTES = 64 * 1024


class NativeGate5JSONHandlerV2(Protocol):
    """Injected composition handler; transports never import a product plane."""

    def handle_json(self, value: object) -> Mapping[str, Any]: ...


class NativeGate5JSONLServerV2:
    """Finite local stream; identity is injected behind the handler boundary."""

    def __init__(self, handler: NativeGate5JSONHandlerV2) -> None:
        self._handler = handler

    @staticmethod
    def _denied(request_id: str, operation: str, code: str, message: str) -> dict[str, Any]:
        return {
            "protocol_version": PROTOCOL_VERSION,
            "request_id": request_id,
            "operation": operation,
            "outcome": "denied",
            "payload": {},
            "error": {"code": code, "message": message},
        }

    def _handle_line(self, raw: bytes) -> Mapping[str, Any]:
        if not raw or len(raw) > MAX_REQUEST_LINE_BYTES or not raw.endswith(b"\n"):
            return self._denied(
                "locus:request:gate5-invalid",
                "invalid",
                "request_bound",
                "request line is missing or exceeds the configured bound",
            )
        try:
            decoded = json.loads(raw)
        except (json.JSONDecodeError, UnicodeDecodeError):
            return self._denied(
                "locus:request:gate5-invalid",
                "invalid",
                "invalid_request",
                "invalid Gate 5 v2 request",
            )
        try:
            return self._handler.handle_json(decoded)
        except (ValueError, RuntimeError):
            request_id = (
                decoded.get("request_id")
                if isinstance(decoded, dict)
                and isinstance(decoded.get("request_id"), str)
                and decoded["request_id"].startswith("locus:request:")
                else "locus:request:gate5-invalid"
            )
            operation = (
                decoded.get("operation", "invalid") if isinstance(decoded, dict) else "invalid"
            )
            return self._denied(
                request_id,
                str(operation),
                "operation_denied",
                "Gate 5 operation failed closed",
            )

    def serve(self, source: BinaryIO, destination: BinaryIO) -> int:
        requests = 0
        while requests < 8:
            raw = source.readline(MAX_REQUEST_LINE_BYTES + 1)
            if raw == b"":
                return 0
            requests += 1
            response = self._handle_line(raw)
            encoded = canonical_bytes(response) + b"\n"
            if len(encoded) > MAX_RESPONSE_LINE_BYTES:
                encoded = canonical_bytes(
                    self._denied(
                        str(response.get("request_id", "locus:request:gate5-invalid")),
                        str(response.get("operation", "invalid")),
                        "response_bound",
                        "response exceeds the configured bound",
                    )
                ) + b"\n"
            destination.write(encoded)
            destination.flush()
        if source.read(1):
            response = self._denied(
                "locus:request:gate5-invalid",
                "invalid",
                "request_count_bound",
                "request count exceeds the configured bound",
            )
            destination.write(canonical_bytes(response) + b"\n")
            destination.flush()
            return 2
        return 0
