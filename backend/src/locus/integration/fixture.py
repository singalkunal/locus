"""Byte-stable Gate 5 fixture driver."""

from __future__ import annotations

import json
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Any

from .models import NativeGate5RequestV2
from .service import Gate5E2EService


FIXTURE_PATH = (
    Path(__file__).resolve().parents[4]
    / "fixtures"
    / "gate5"
    / "synthetic-native-e2e.json"
)


def load_gate5_fixture(path: Path = FIXTURE_PATH) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def _confirmation(disclosure: dict[str, Any]) -> dict[str, Any]:
    return {
        "confirmed": True,
        "preview_id": disclosure["preview_id"],
        "preview_hash": disclosure["preview_hash"],
        "destination_id": disclosure["destination_id"],
        "session_ref": disclosure["session_ref"],
        "workspace_ref": disclosure["workspace_ref"],
    }


def run_gate5_e2e_fixture(*, root: Path | None = None) -> dict[str, Any]:
    fixture = load_gate5_fixture()

    def run(directory: Path) -> dict[str, Any]:
        service = Gate5E2EService(
            directory,
            clock_start=datetime.fromisoformat(fixture["clock_start"]),
        )
        try:
            prepared = service.handle(
                NativeGate5RequestV2(
                    request_id="locus:request:gate5-prepare",
                    operation="prepare",
                    payload={"ingress": fixture["ingress"]},
                )
            )
            initial_disclosure = prepared.payload["disclosure"]
            initial = service.handle(
                NativeGate5RequestV2(
                    request_id="locus:request:gate5-confirm",
                    operation="confirm_dispatch",
                    payload=_confirmation(initial_disclosure),
                )
            )
            expansion_disclosure = initial.payload["expansion_disclosure"]
            expansion = service.handle(
                NativeGate5RequestV2(
                    request_id="locus:request:gate5-expansion",
                    operation="confirm_expansion",
                    payload=_confirmation(expansion_disclosure),
                )
            )
            cancel_prepared = service.handle(
                NativeGate5RequestV2(
                    request_id="locus:request:gate5-cancel-prepare",
                    operation="prepare_cancel",
                )
            )
            cancelled = service.handle(
                NativeGate5RequestV2(
                    request_id="locus:request:gate5-cancel-confirm",
                    operation="confirm_cancel",
                    payload=_confirmation(cancel_prepared.payload["disclosure"]),
                )
            )
            if (
                initial.payload["delivery_state"] != "successful"
                or expansion.payload["delivery_state"] != "successful"
                or cancelled.payload["delivery_state"] != "indeterminate"
            ):
                raise RuntimeError("Gate 5 fake delivery classification is incorrect")
            final = service.handle(
                NativeGate5RequestV2(
                    request_id="locus:request:gate5-finish",
                    operation="finish_correctness",
                )
            )
            return final.payload
        finally:
            service.close()

    if root is not None:
        return run(root)
    with tempfile.TemporaryDirectory(prefix=".locus-gate5-fixture-", dir=Path.cwd()) as temp:
        return run(Path(temp) / "memory")
