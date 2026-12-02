"""Minimal schema validation for the v1 contract (standard library only).

The supported JSON Schema subset is: type (a string or a list, so a nullable field is a list
with "null"), required, properties, additionalProperties set to false, enum, items, and a
relative "$ref" naming a sibling schema file (for example "item.json"). A boolean is never an
integer. Errors never echo the input.
"""
from __future__ import annotations

import re

SCHEMA_NAMES = ("item", "home", "meta", "feed")
MAJOR_PATTERN = re.compile(r"^crewkit\.owner\.[a-z][a-z0-9-]*/v1$")


def load_schema(schema_name: str) -> dict:
    """Return the parsed schemas/v1/<schema_name>.json. Unknown names raise ValueError."""
    raise NotImplementedError


def validate(doc: dict, schema_name: str) -> None:
    """Validate doc against the named schema; raise ValueError on any violation.

    Also refuses a doc whose "schema" value is not an accepted major (see check_major).
    The message names the path and the rule, never the offending value.
    """
    raise NotImplementedError


def check_major(schema_str: str) -> None:
    """Accept only crewkit.owner.<name>/v1; any other string or major raises ValueError."""
    raise NotImplementedError
