"""Minimal stateless MCP 2026-07-28 JSON-RPC server for local stdio."""

from __future__ import annotations

import json
from typing import Any, Mapping, TextIO

from pydantic import ValidationError

from locus.contracts.canonical import canonical_bytes, stable_hash
from locus.contracts.models_v2 import OperationV2, WireAgentContextRequest


MCP_PROTOCOL_VERSION = "2026-07-28"


def _object_schema(properties: Mapping[str, object], required: tuple[str, ...]) -> dict[str, object]:
    return {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "type": "object",
        "properties": dict(properties),
        "required": list(required),
        "additionalProperties": False,
    }


_TOOLS: tuple[dict[str, object], ...] = (
    {
        "name": "locus.current",
        "title": "Locus Current Context",
        "description": "Compile one bounded governed current-context package.",
        "inputSchema": _object_schema(
            {
                "current_context": {"type": "object"},
                "filters": {"type": "object"},
                "requested_item_budget": {"type": "integer", "minimum": 0, "maximum": 6},
                "requested_token_budget": {"type": "integer", "minimum": 1, "maximum": 8000},
            },
            ("current_context",),
        ),
        "annotations": {"readOnlyHint": True, "destructiveHint": False},
    },
    {
        "name": "locus.inspect",
        "title": "Locus Inspect Memory",
        "description": "Inspect one explicit owned memory or evidence identifier.",
        "inputSchema": _object_schema(
            {
                "item_id": {"type": "string", "pattern": "^locus:"},
                "requested_token_budget": {"type": "integer", "minimum": 1, "maximum": 8000},
            },
            ("item_id",),
        ),
        "annotations": {"readOnlyHint": True, "destructiveHint": False},
    },
    {
        "name": "locus.recall",
        "title": "Locus Recall",
        "description": "Recall bounded governed memory without raw archive access.",
        "inputSchema": _object_schema(
            {"request": {"type": "object"}, "filters": {"type": "object"}},
            ("request",),
        ),
        "annotations": {"readOnlyHint": True, "destructiveHint": False},
    },
    {
        "name": "locus.acknowledge_delivery",
        "title": "Acknowledge Locus Delivery",
        "description": "Acknowledge the exact hash for a delivery made on this binding.",
        "inputSchema": _object_schema(
            {
                "delivery_id": {"type": "string", "pattern": "^locus:delivery:"},
                "serialized_hash": {"type": "string", "pattern": "^sha256:"},
            },
            ("delivery_id", "serialized_hash"),
        ),
        "annotations": {"readOnlyHint": True, "destructiveHint": False},
    },
)


class LocalMCPServerV2:
    """MCP tool boundary whose binding is supplied by the hosting process."""

    def __init__(self, executor: Any, *, binding_ref: str) -> None:
        self._executor = executor
        self._binding_ref = binding_ref

    @staticmethod
    def _error(request_id: object, code: int, message: str) -> dict[str, object]:
        return {
            "jsonrpc": "2.0",
            "id": request_id,
            "error": {"code": code, "message": message},
        }

    @staticmethod
    def _validate_meta(params: Mapping[str, object]) -> None:
        meta = params.get("_meta")
        if not isinstance(meta, Mapping):
            raise ValueError("required MCP request metadata is missing")
        if meta.get("io.modelcontextprotocol/protocolVersion") != MCP_PROTOCOL_VERSION:
            raise ValueError("unsupported MCP protocol version")
        client = meta.get("io.modelcontextprotocol/clientInfo")
        capabilities = meta.get("io.modelcontextprotocol/clientCapabilities")
        if (
            not isinstance(client, Mapping)
            or not isinstance(client.get("name"), str)
            or not isinstance(client.get("version"), str)
            or not isinstance(capabilities, Mapping)
        ):
            raise ValueError("required MCP client metadata is missing")

    @staticmethod
    def _request_id(rpc_id: object, tool_name: str) -> str:
        digest = stable_hash({"rpc_id": rpc_id, "tool": tool_name}).split(":", 1)[1][:24]
        return f"locus:request:mcp-{digest}"

    @staticmethod
    def _tool_result(value: object, *, is_error: bool = False) -> dict[str, object]:
        serialized = canonical_bytes(value).decode("utf-8")
        return {
            "resultType": "complete",
            "content": ({"type": "text", "text": serialized},),
            "structuredContent": value,
            "isError": is_error,
        }

    def handle(self, request: Mapping[str, object]) -> dict[str, object]:
        rpc_id = request.get("id")
        if request.get("jsonrpc") != "2.0" or "id" not in request:
            return self._error(rpc_id, -32600, "Invalid Request")
        method = request.get("method")
        params = request.get("params", {})
        if not isinstance(method, str) or not isinstance(params, Mapping):
            return self._error(rpc_id, -32600, "Invalid Request")
        try:
            self._validate_meta(params)
        except ValueError as error:
            return self._error(rpc_id, -32602, str(error))

        if method == "server/discover":
            return {
                "jsonrpc": "2.0",
                "id": rpc_id,
                "result": {
                    "resultType": "complete",
                    "supportedVersions": (MCP_PROTOCOL_VERSION,),
                    "capabilities": {"tools": {"listChanged": False}},
                    "_meta": {
                        "io.modelcontextprotocol/serverInfo": {
                            "name": "locus-local-memory",
                            "version": "2.0.0",
                        }
                    },
                    "instructions": "Read-only bounded governed Locus memory retrieval.",
                    "ttlMs": 300000,
                    "cacheScope": "private",
                },
            }
        if method == "tools/list":
            if set(params) - {"_meta"}:
                return self._error(rpc_id, -32602, "Invalid tools/list parameters")
            return {
                "jsonrpc": "2.0",
                "id": rpc_id,
                "result": {
                    "resultType": "complete",
                    "tools": _TOOLS,
                    "ttlMs": 300000,
                    "cacheScope": "private",
                },
            }
        if method != "tools/call":
            return self._error(rpc_id, -32601, "Method not found")
        if set(params) - {"name", "arguments", "_meta"}:
            return self._error(rpc_id, -32602, "Invalid tools/call parameters")

        tool_name = params.get("name")
        arguments = params.get("arguments", {})
        if not isinstance(tool_name, str) or not isinstance(arguments, Mapping):
            return self._error(rpc_id, -32602, "Invalid tools/call parameters")
        operation = {
            "locus.current": OperationV2.CURRENT_CONTEXT,
            "locus.inspect": OperationV2.INSPECT,
            "locus.recall": OperationV2.RECALL,
        }.get(tool_name)
        if tool_name == "locus.acknowledge_delivery":
            if set(arguments) != {"delivery_id", "serialized_hash"}:
                return self._error(rpc_id, -32602, "Invalid acknowledgement parameters")
            try:
                receipt = self._executor.acknowledge(
                    self._binding_ref,
                    delivery_id=str(arguments["delivery_id"]),
                    serialized_hash=str(arguments["serialized_hash"]),
                )
            except (ValueError, RuntimeError):
                return {
                    "jsonrpc": "2.0",
                    "id": rpc_id,
                    "result": self._tool_result(
                        {"outcome": "denied", "error": "delivery acknowledgement denied"},
                        is_error=True,
                    ),
                }
            value = receipt.model_dump(mode="json", exclude_none=True)
            return {"jsonrpc": "2.0", "id": rpc_id, "result": self._tool_result(value)}
        if operation is None:
            return self._error(rpc_id, -32602, "Unknown tool")
        try:
            wire = WireAgentContextRequest(
                operation=operation,
                request_id=self._request_id(rpc_id, tool_name),
                payload=dict(arguments),
            )
        except ValidationError:
            return {
                "jsonrpc": "2.0",
                "id": rpc_id,
                "result": self._tool_result(
                    {"outcome": "denied", "error": "invalid v2 retrieval request"},
                    is_error=True,
                ),
            }
        response = self._executor.execute(
            self._binding_ref,
            wire,
            transport="mcp_stdio",
        )
        value = response.model_dump(mode="json", exclude_none=True)
        return {
            "jsonrpc": "2.0",
            "id": rpc_id,
            "result": self._tool_result(value, is_error=response.outcome != "succeeded"),
        }

    def serve(self, stdin: TextIO, stdout: TextIO) -> None:
        """Serve newline-delimited stdio JSON-RPC until EOF."""

        for line in stdin:
            try:
                value = json.loads(line)
                if not isinstance(value, Mapping):
                    raise ValueError
                response = self.handle(value)
            except (json.JSONDecodeError, ValueError):
                response = self._error(None, -32700, "Parse error")
            stdout.write(canonical_bytes(response).decode("utf-8") + "\n")
            stdout.flush()
