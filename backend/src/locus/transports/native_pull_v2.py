"""In-process pull boundary used by the headless native client."""

from __future__ import annotations

from typing import Any, Mapping

from locus.contracts.models_v2 import WireAgentContextRequest


class NativePullTransportV2:
    """Binds one authenticated local channel; callers never choose identity."""

    def __init__(self, executor: Any, *, binding_ref: str) -> None:
        self._executor = executor
        self._binding_ref = binding_ref

    def request(self, request: WireAgentContextRequest | Mapping[str, object]):
        wire = (
            request
            if isinstance(request, WireAgentContextRequest)
            else WireAgentContextRequest.model_validate(request)
        )
        return self._executor.execute(
            self._binding_ref,
            wire,
            transport="native_pull",
        )

    def acknowledge(self, *, delivery_id: str, serialized_hash: str):
        return self._executor.acknowledge(
            self._binding_ref,
            delivery_id=delivery_id,
            serialized_hash=serialized_hash,
        )
