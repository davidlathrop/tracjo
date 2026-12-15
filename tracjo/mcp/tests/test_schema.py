from typing import Annotated, Literal

import pytest

from tracjo.mcp.schema import signature_schema, validate


def example(
    self,
    ctx,
    name: Annotated[str, "A name.", {"minLength": 1}],
    count: Annotated[int, {"minimum": 1, "maximum": 3}] = 1,
    kind: Literal["a", "b"] = "a",
    values: dict[str, str | bool | None] | None = None,
    items: Annotated[list[int] | None, "Numbers."] = None,
):
    pass


SCHEMA = signature_schema(example)


def test_signature_schema():
    assert SCHEMA == {
        "type": "object",
        "properties": {
            "name": {"type": "string", "description": "A name.", "minLength": 1},
            "count": {"type": "integer", "minimum": 1, "maximum": 3, "default": 1},
            "kind": {"type": "string", "enum": ["a", "b"], "default": "a"},
            "values": {
                "type": ["object", "null"],
                "additionalProperties": {"type": ["string", "boolean", "null"]},
            },
            "items": {
                "type": ["array", "null"],
                "items": {"type": "integer"},
                "description": "Numbers.",
            },
        },
        "required": ["name"],
        "additionalProperties": False,
    }


@pytest.mark.parametrize(
    "arguments",
    [
        {"name": "x"},
        {"name": "x", "count": 2.0},
        {"name": "x", "kind": "b", "items": [1, 2], "values": None},
        {"name": "x", "values": {"a": "b", "c": True, "d": None}},
    ],
)
def test_valid(arguments):
    assert validate(arguments, SCHEMA) == []


@pytest.mark.parametrize(
    ("arguments", "problem"),
    [
        ({}, "Missing argument 'name'."),
        ({"name": ""}, "'name' must not be empty."),
        ({"name": 1}, "'name' must be of type string."),
        ({"name": "x", "count": 4}, "'count' must be at most 3."),
        ({"name": "x", "count": 0}, "'count' must be at least 1."),
        ({"name": "x", "count": True}, "'count' must be of type integer."),
        ({"name": "x", "count": 1.5}, "'count' must be of type integer."),
        ({"name": "x", "kind": "c"}, "'kind' must be one of 'a', 'b'."),
        ({"name": "x", "items": ["y"]}, "'items[0]' must be of type integer."),
        (
            {"name": "x", "values": {"a": 1}},
            "'values.a' must be of type string or boolean or null.",
        ),
        (
            {"name": "x", "nam": 1},
            "Unknown argument 'nam' (known: name, count, kind, values, items).",
        ),
    ],
)
def test_invalid(arguments, problem):
    assert validate(arguments, SCHEMA) == [problem]
