"""Export the language-neutral v1 JSON Schemas."""

from __future__ import annotations

import json
import re
from pathlib import Path

from .models import EXPORTED_MODELS, RESERVED_WIRE_FIELDS, WireAgentContextRequest

ROOT = Path(__file__).resolve().parents[4]
SCHEMA_DIR = ROOT / "contracts" / "v1"


def schema_filename(model_name: str) -> str:
    snake = re.sub(r"(?<!^)(?=[A-Z])", "_", model_name).lower()
    return f"{snake}.schema.json"


def export_schemas(output_dir: Path = SCHEMA_DIR) -> tuple[Path, ...]:
    output_dir.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    for model in sorted(EXPORTED_MODELS, key=lambda item: item.__name__):
        path = output_dir / schema_filename(model.__name__)
        schema = model.model_json_schema(mode="validation")
        if model is WireAgentContextRequest:
            reserved_rule = {"not": {"enum": sorted(RESERVED_WIRE_FIELDS)}}
            schema.setdefault("$defs", {})["WirePayloadValue"] = {
                "anyOf": [
                    {"type": ["string", "number", "integer", "boolean", "null"]},
                    {"type": "array", "items": {"$ref": "#/$defs/WirePayloadValue"}},
                    {
                        "type": "object",
                        "propertyNames": reserved_rule,
                        "additionalProperties": {"$ref": "#/$defs/WirePayloadValue"},
                    },
                ]
            }
            schema["properties"]["payload"] = {
                "type": "object",
                "propertyNames": reserved_rule,
                "additionalProperties": {"$ref": "#/$defs/WirePayloadValue"},
                "title": "Payload",
            }
        schema["$schema"] = "https://json-schema.org/draft/2020-12/schema"
        schema["$id"] = f"https://locus.local/contracts/v1/{path.name}"
        path.write_text(
            json.dumps(schema, indent=2, sort_keys=True, ensure_ascii=False) + "\n"
        )
        written.append(path)
    return tuple(written)


def main() -> int:
    paths = export_schemas()
    print(f"exported {len(paths)} schemas to {SCHEMA_DIR}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
