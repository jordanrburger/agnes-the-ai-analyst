"""Print the chat WebSocket frame protocol as an OpenAPI components document.

Usage: python scripts/generate_chat_frames_schema.py > tests/snapshots/chat_frames.json
"""

import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from pydantic import TypeAdapter

from app.chat.frames import PROTOCOL_UNIONS

_REF_TEMPLATE = "#/components/schemas/{model}"


def build_document() -> dict[str, object]:
    schemas: dict[str, object] = {}
    for name, union in PROTOCOL_UNIONS.items():
        schema = TypeAdapter(union).json_schema(ref_template=_REF_TEMPLATE, mode="validation")
        for def_name, definition in schema.pop("$defs", {}).items():
            if schemas.setdefault(def_name, definition) != definition:
                raise SystemExit(f"two frame models share the schema name {def_name!r}")
        schemas[name] = schema
    return {
        "openapi": "3.1.0",
        "info": {"title": "Agnes chat WebSocket frames", "version": "1"},
        "paths": {},
        "components": {"schemas": dict(sorted(schemas.items()))},
    }


if __name__ == "__main__":
    json.dump(build_document(), sys.stdout, indent=2, sort_keys=True)
    sys.stdout.write("\n")
