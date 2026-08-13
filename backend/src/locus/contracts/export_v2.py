"""Export the language-neutral first-party memory plane v2 JSON Schemas."""

from __future__ import annotations

import json
import re
from pathlib import Path

from .models_v2 import EXPORTED_MODELS_V2, RESERVED_WIRE_FIELDS_V2, WireAgentContextRequest

ROOT = Path(__file__).resolve().parents[4]
SCHEMA_DIR_V2 = ROOT / "contracts" / "v2"


def schema_filename(model_name: str) -> str:
    snake = re.sub(r"(?<!^)(?=[A-Z])", "_", model_name).lower()
    return f"{snake}.schema.json"


def export_v2_schemas(output_dir: Path = SCHEMA_DIR_V2) -> tuple[Path, ...]:
    output_dir.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    for model in sorted(EXPORTED_MODELS_V2, key=lambda item: item.__name__):
        path = output_dir / schema_filename(model.__name__)
        schema = model.model_json_schema(mode="validation")
        if model is WireAgentContextRequest:
            reserved_rule = {"not": {"enum": sorted(RESERVED_WIRE_FIELDS_V2)}}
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
        schema["$id"] = f"https://locus.local/contracts/v2/{path.name}"
        path.write_text(json.dumps(schema, indent=2, sort_keys=True) + "\n")
        written.append(path)
    return tuple(written)


if __name__ == "__main__":
    paths = export_v2_schemas()
    print(f"exported {len(paths)} schemas to {SCHEMA_DIR_V2}")
