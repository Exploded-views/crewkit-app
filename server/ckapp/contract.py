"""Minimal schema validation for the v1 contract (standard library only).

The supported JSON Schema subset is: type (a string or a list, so a nullable field is a list
with "null"), required, properties, additionalProperties set to false, enum, items, and a
relative "$ref" naming a sibling schema file (for example "item.json"). A boolean is never an
integer. Errors never echo the input.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

SCHEMA_NAMES = ("item", "home", "meta", "feed", "needs")
MAJOR_PATTERN = re.compile(r"^crewkit\.owner\.[a-z][a-z0-9-]*/v1$")
_SCHEMA_DIR = Path(__file__).resolve().parents[2] / "schemas" / "v1"


def load_schema(schema_name: str) -> dict:
    """Return the parsed schemas/v1/<schema_name>.json. Unknown names raise ValueError."""
    if schema_name not in SCHEMA_NAMES:
        raise ValueError("unknown schema name")
    with open(_SCHEMA_DIR / f"{schema_name}.json", encoding="utf-8") as handle:
        return json.load(handle)


def validate(doc: dict, schema_name: str) -> None:
    """Validate doc against the named schema; raise ValueError on any violation.

    Also refuses a doc whose "schema" value is not an accepted major (see check_major).
    The message names the path and the rule, never the offending value.
    """
    schema = load_schema(schema_name)
    if not isinstance(doc, dict):
        raise ValueError("$: not an object")
    if "schema" in doc:
        check_major(doc["schema"])
    _check(doc, schema, "$")


def check_major(schema_str: str) -> None:
    """Accept only crewkit.owner.<name>/v1; any other string or major raises ValueError."""
    if not isinstance(schema_str, str) or MAJOR_PATTERN.fullmatch(schema_str) is None:
        raise ValueError("schema major not accepted")


def _type_ok(value: object, name: str) -> bool:
    if name == "null":
        return value is None
    if name == "boolean":
        return isinstance(value, bool)
    if name == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if name == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if name == "string":
        return isinstance(value, str)
    if name == "array":
        return isinstance(value, list)
    if name == "object":
        return isinstance(value, dict)
    raise ValueError("unsupported type in schema")


def _check(value: object, schema: dict, path: str) -> None:
    ref = schema.get("$ref")
    if ref is not None:
        stem = ref[: -len(".json")] if ref.endswith(".json") else ref
        _check(value, load_schema(stem), path)
        return
    types = schema.get("type")
    if types is not None:
        names = [types] if isinstance(types, str) else types
        if not any(_type_ok(value, name) for name in names):
            raise ValueError(f"{path}: wrong type")
    if "enum" in schema:
        if not any(type(value) is type(e) and value == e for e in schema["enum"]):
            raise ValueError(f"{path}: value not allowed")
    if isinstance(value, dict):
        props = schema.get("properties", {})
        for key in schema.get("required", []):
            if key not in value:
                raise ValueError(f"{path}.{key}: required")
        if schema.get("additionalProperties") is False:
            if any(key not in props for key in value):
                raise ValueError(f"{path}: unexpected property")
        for key, sub in props.items():
            if key in value:
                _check(value[key], sub, f"{path}.{key}")
    elif isinstance(value, list) and "items" in schema:
        for pos, element in enumerate(value):
            _check(element, schema["items"], f"{path}[{pos}]")
