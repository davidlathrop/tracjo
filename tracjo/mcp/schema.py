"""JSON Schemas of the arguments of tools.

`signature_schema` derives the schema of a tool from the signature of the
function that implements it::

    def get_page(self, ctx, name: Annotated[str, "Name of the page."],
                 version: Annotated[int | None, "A version number."] = None):

and `validate` checks arguments against it. Both cover the part of JSON
Schema that such signatures need: strings, integers, numbers, booleans,
lists, dictionaries, literals and "or `None`".
"""

import inspect
import types
import typing

__all__ = ["signature_schema", "validate"]

_TYPES = {str: "string", int: "integer", float: "number", bool: "boolean"}

_CHECKS = {
    "string": lambda value: isinstance(value, str),
    "integer": lambda value: (
        (isinstance(value, int) and not isinstance(value, bool))
        or (isinstance(value, float) and value.is_integer())
    ),
    "number": lambda value: (
        isinstance(value, (int, float)) and not isinstance(value, bool)
    ),
    "boolean": lambda value: isinstance(value, bool),
    "array": lambda value: isinstance(value, list),
    "object": lambda value: isinstance(value, dict),
    "null": lambda value: value is None,
}


def _annotation_schema(annotation):
    origin = typing.get_origin(annotation)
    args = typing.get_args(annotation)
    if origin is typing.Annotated:
        schema = _annotation_schema(args[0])
        for extra in args[1:]:
            schema.update({"description": extra} if isinstance(extra, str) else extra)
        return schema
    if origin is typing.Literal:
        return {"type": "string", "enum": list(args)}
    if origin in (typing.Union, types.UnionType):
        schemas = [_annotation_schema(arg) for arg in args if arg is not type(None)]
        names = [schema["type"] for schema in schemas]
        if len(args) > len(schemas):
            names.append("null")
        merged = {key: value for schema in schemas for key, value in schema.items()}
        if "enum" in merged and "null" in names:
            merged["enum"] = [*merged["enum"], None]
        return {**merged, "type": names}
    if origin is list:
        return {"type": "array", "items": _annotation_schema(args[0])}
    if origin is dict:
        return {"type": "object", "additionalProperties": _annotation_schema(args[1])}
    return {"type": _TYPES[annotation]}


def signature_schema(function):
    """Return the JSON Schema of the arguments of `function`, a method
    whose first parameters are ``self`` and the context."""
    hints = typing.get_type_hints(function, include_extras=True)
    properties = {}
    required = []
    for name, parameter in list(inspect.signature(function).parameters.items())[2:]:
        schema = properties[name] = _annotation_schema(hints[name])
        if parameter.default is parameter.empty:
            required.append(name)
        elif parameter.default is not None:
            schema["default"] = parameter.default
    result = {
        "type": "object",
        "properties": properties,
        "additionalProperties": False,
    }
    if required:
        result["required"] = required
    return result


def validate(value, schema, path=""):
    """Return the list of what is wrong with `value`, as sentences that
    help to correct it. The list is empty if `value` fits the `schema`."""
    where = f"'{path}'" if path else "The arguments"
    expected = schema.get("type")
    if expected is not None:
        names = [expected] if isinstance(expected, str) else expected
        if not any(_CHECKS[name](value) for name in names):
            return [f"{where} must be of type {' or '.join(names)}."]
    if "enum" in schema and value not in schema["enum"]:
        choices = ", ".join(repr(choice) for choice in schema["enum"])
        return [f"{where} must be one of {choices}."]
    problems = []
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if "minimum" in schema and value < schema["minimum"]:
            problems.append(f"{where} must be at least {schema['minimum']}.")
        if "maximum" in schema and value > schema["maximum"]:
            problems.append(f"{where} must be at most {schema['maximum']}.")
    if isinstance(value, str) and len(value) < schema.get("minLength", 0):
        problems.append(f"{where} must not be empty.")
    if isinstance(value, list):
        if len(value) < schema.get("minItems", 0):
            problems.append(f"{where} must not be empty.")
        for index, item in enumerate(value):
            problems += validate(item, schema.get("items", {}), f"{path}[{index}]")
    if isinstance(value, dict):
        properties = schema.get("properties", {})
        others = schema.get("additionalProperties", True)
        problems += [
            f"Missing argument '{name}'."
            for name in schema.get("required", ())
            if name not in value
        ]
        for name, item in value.items():
            item_path = f"{path}.{name}" if path else name
            if name in properties:
                problems += validate(item, properties[name], item_path)
            elif others is False:
                known = ", ".join(properties) or "none"
                problems.append(f"Unknown argument '{item_path}' (known: {known}).")
            elif isinstance(others, dict):
                problems += validate(item, others, item_path)
    return problems
