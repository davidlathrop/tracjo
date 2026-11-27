"""Text templates of one line, as Trac configures them (the ``[notification]
ticket_subject_template`` and ``batch_subject_template`` options).

Trac renders these snippets with Jinja2 (``jinja2template(text, text=True,
line_statement_prefix=None, line_comment_prefix=None)``): plain text in
which ``${expression}`` is replaced by the value of the expression, ``#``
and ``##`` being plain text. Tracjo does not depend on Jinja2; this module
evaluates the expressions of such snippets as Jinja2 does:

* the expressions are Python expressions as far as their syntax goes:
  literals (also ``true``, ``false`` and ``none``), ``and``, ``or``,
  ``not``, ``in``, comparisons, arithmetic, ``x if c else y``, calls,
  ``a.b`` and ``a[b]``, where ``a.b`` falls back on ``a['b']`` and
  ``a['b']`` on ``a.b``, as in Jinja2;
* filters are applied with ``|``: ``${summary|upper}``,
  ``${summary|truncate(30)}`` (see `FILTERS`); tests with ``is``:
  ``${x is defined}``, ``is undefined``, ``is none``;
* an unknown name is undefined: it renders as nothing and is false;
  `None` renders as nothing too;
* ``{# comments #}`` are removed.

Jinja2 statements (``{% if %}``...), the ``~`` operator and the filters and
tests not listed here are not supported: a snippet using them raises a
`TemplateError`. Names starting with an underscore and methods which
change data (``alters_data``, as in Django's templates) are not
accessible.
"""

import ast
import operator

from tracjo.core.exceptions import TracError
from tracjo.utils.text import to_unicode

__all__ = ["FILTERS", "SnippetTemplate", "TemplateError", "snippet_template"]


class TemplateError(TracError):
    """A snippet cannot be parsed or evaluated."""


class _Undefined:
    """The value of what is not defined (Jinja2's ``Undefined``)."""

    __slots__ = ("name",)

    def __init__(self, name):
        self.name = name

    def __str__(self):
        return ""

    def __bool__(self):
        return False

    def __iter__(self):
        return iter(())

    def __len__(self):
        return 0

    def __contains__(self, item):
        return False

    def __eq__(self, other):
        return isinstance(other, _Undefined)

    def __hash__(self):
        return 0

    def __repr__(self):
        return "Undefined"


def _truncate(s, length=255, killwords=False, end="...", leeway=5):
    s = to_unicode(s)
    if len(s) <= length + leeway:
        return s
    if killwords:
        return s[: length - len(end)] + end
    result = s[: length - len(end)].rsplit(" ", 1)[0]
    return result + end


def _default(value, default_value="", boolean=False):
    if isinstance(value, _Undefined) or (boolean and not value):
        return default_value
    return value


def _join(value, d="", attribute=None):
    return to_unicode(d).join(to_unicode(_render(v)) for v in value)


#: The filters a snippet can use, those of Jinja2 of the same name.
FILTERS = {
    "capitalize": lambda s: to_unicode(_render(s)).capitalize(),
    "d": _default,
    "default": _default,
    "first": lambda seq: next(iter(seq), _Undefined("first")),
    "int": lambda value, default=0: _to_int(value, default),
    "join": _join,
    "last": lambda seq: list(seq)[-1] if list(seq) else _Undefined("last"),
    "length": len,
    "count": len,
    "lower": lambda s: to_unicode(_render(s)).lower(),
    "replace": lambda s, old, new, count=-1: to_unicode(_render(s)).replace(
        old, new, count
    ),
    "string": lambda s: to_unicode(_render(s)),
    "title": lambda s: to_unicode(_render(s)).title(),
    "trim": lambda s: to_unicode(_render(s)).strip(),
    "truncate": _truncate,
    "upper": lambda s: to_unicode(_render(s)).upper(),
}

_TESTS = {
    "defined": lambda value: not isinstance(value, _Undefined),
    "undefined": lambda value: isinstance(value, _Undefined),
    "none": lambda value: value is None,
}

_CONSTANTS = {
    "true": True,
    "false": False,
    "none": None,
    "True": True,
    "False": False,
    "None": None,
}

_BINARY_OPERATORS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
    ast.Pow: operator.pow,
}

_COMPARISONS = {
    ast.Eq: operator.eq,
    ast.NotEq: operator.ne,
    ast.Lt: operator.lt,
    ast.LtE: operator.le,
    ast.Gt: operator.gt,
    ast.GtE: operator.ge,
    ast.In: lambda a, b: a in b,
    ast.NotIn: lambda a, b: a not in b,
}


def _to_int(value, default=0):
    try:
        return int(value)
    except TypeError, ValueError:
        return default


def _render(value):
    """Return the text a value renders as (Trac's ``finalize`` renders
    `None` as nothing)."""
    if value is None or isinstance(value, _Undefined):
        return ""
    return value


def _getattr(obj, name):
    """Jinja2's attribute lookup: ``obj.name``, else ``obj[name]``."""
    if isinstance(obj, _Undefined):
        raise TemplateError(f"'{obj.name}' is undefined")
    if name.startswith("_"):
        return _Undefined(name)
    try:
        return getattr(obj, name)
    except AttributeError:
        pass
    try:
        return obj[name]
    except TypeError, LookupError:
        return _Undefined(name)


def _getitem(obj, key):
    """Jinja2's item lookup: ``obj[key]``, else ``obj.key``."""
    if isinstance(obj, _Undefined):
        raise TemplateError(f"'{obj.name}' is undefined")
    try:
        return obj[key]
    except TypeError, LookupError:
        if isinstance(key, str):
            if key.startswith("_"):
                return _Undefined(key)
            try:
                return getattr(obj, key)
            except AttributeError:
                pass
        return _Undefined(str(key))


class _Evaluator:
    """Evaluate the syntax tree of an expression in a context."""

    def __init__(self, context):
        self.context = context

    def eval(self, node):
        method = getattr(self, "eval_" + type(node).__name__, None)
        if method is None:
            raise TemplateError(f"unsupported expression: {ast.unparse(node)}")
        return method(node)

    def eval_Expression(self, node):
        return self.eval(node.body)

    def eval_Constant(self, node):
        return node.value

    def eval_Name(self, node):
        name = node.id
        if name in self.context:
            return self.context[name]
        if name in _CONSTANTS:
            return _CONSTANTS[name]
        return _Undefined(name)

    def eval_Attribute(self, node):
        return _getattr(self.eval(node.value), node.attr)

    def eval_Subscript(self, node):
        return _getitem(self.eval(node.value), self.eval(node.slice))

    def eval_Slice(self, node):
        return slice(
            *(
                None if part is None else self.eval(part)
                for part in (node.lower, node.upper, node.step)
            )
        )

    def eval_Tuple(self, node):
        return tuple(self.eval(elt) for elt in node.elts)

    def eval_List(self, node):
        return [self.eval(elt) for elt in node.elts]

    def eval_Dict(self, node):
        return {
            self.eval(key): self.eval(value)
            for key, value in zip(node.keys, node.values, strict=True)
        }

    def eval_BoolOp(self, node):
        if isinstance(node.op, ast.And):
            value = True
            for operand in node.values:
                value = self.eval(operand)
                if not value:
                    return value
            return value
        value = False
        for operand in node.values:
            value = self.eval(operand)
            if value:
                return value
        return value

    def eval_UnaryOp(self, node):
        value = self.eval(node.operand)
        if isinstance(node.op, ast.Not):
            return not value
        if isinstance(node.op, ast.USub):
            return -value
        if isinstance(node.op, ast.UAdd):
            return +value
        raise TemplateError(f"unsupported expression: {ast.unparse(node)}")

    def eval_BinOp(self, node):
        if isinstance(node.op, ast.BitOr):
            return self._filter(node)
        function = _BINARY_OPERATORS.get(type(node.op))
        if function is None:
            raise TemplateError(f"unsupported expression: {ast.unparse(node)}")
        return function(self.eval(node.left), self.eval(node.right))

    def eval_Compare(self, node):
        left = self.eval(node.left)
        for op, comparator in zip(node.ops, node.comparators, strict=True):
            if isinstance(op, (ast.Is, ast.IsNot)):
                result = self._test(left, comparator)
                if isinstance(op, ast.IsNot):
                    result = not result
                if not result:
                    return False
                continue
            right = self.eval(comparator)
            if not _COMPARISONS[type(op)](left, right):
                return False
            left = right
        return True

    def eval_IfExp(self, node):
        if self.eval(node.test):
            return self.eval(node.body)
        return self.eval(node.orelse)

    def eval_Call(self, node):
        function = self.eval(node.func)
        if isinstance(function, _Undefined):
            raise TemplateError(f"'{function.name}' is undefined")
        if getattr(function, "alters_data", False) or not callable(function):
            raise TemplateError(f"cannot call {ast.unparse(node.func)}")
        args, kwargs = self._arguments(node)
        return function(*args, **kwargs)

    def _arguments(self, node):
        args = [self.eval(arg) for arg in node.args]
        kwargs = {keyword.arg: self.eval(keyword.value) for keyword in node.keywords}
        return args, kwargs

    def _filter(self, node):
        value = self.eval(node.left)
        spec = node.right
        if isinstance(spec, ast.Call) and isinstance(spec.func, ast.Name):
            name = spec.func.id
            args, kwargs = self._arguments(spec)
        elif isinstance(spec, ast.Name):
            name = spec.id
            args, kwargs = [], {}
        else:
            raise TemplateError(f"invalid filter: {ast.unparse(spec)}")
        function = FILTERS.get(name)
        if function is None:
            raise TemplateError(f"no filter named '{name}'")
        return function(value, *args, **kwargs)

    def _test(self, value, spec):
        if isinstance(spec, ast.Constant) and spec.value is None:
            name = "none"
        elif isinstance(spec, ast.Name):
            name = spec.id
        else:
            raise TemplateError(f"invalid test: {ast.unparse(spec)}")
        test = _TESTS.get(name)
        if test is None:
            raise TemplateError(f"no test named '{name}'")
        return test(value)


def _parse(source):
    """Split a snippet into its text and its expressions, returning a list
    of strings and compiled expressions."""
    parts = []
    text = []
    pos = 0
    length = len(source)
    while pos < length:
        if source.startswith("{#", pos):
            end = source.find("#}", pos + 2)
            if end < 0:
                raise TemplateError("unterminated comment")
            pos = end + 2
        elif source.startswith("{%", pos):
            raise TemplateError("statements ({% ... %}) are not supported")
        elif source.startswith("${", pos):
            end = _expression_end(source, pos + 2)
            expression = source[pos + 2 : end]
            try:
                tree = ast.parse(f"({expression}\n)", mode="eval")
            except SyntaxError as e:
                raise TemplateError(
                    f"invalid expression ${{{expression}}}: {e.msg}"
                ) from None
            if text:
                parts.append("".join(text))
                text = []
            parts.append(tree)
            pos = end + 1
        else:
            text.append(source[pos])
            pos += 1
    if text:
        parts.append("".join(text))
    return parts


def _expression_end(source, pos):
    """Return the position of the ``}`` closing the expression starting at
    `pos`, skipping string literals and nested brackets."""
    depth = 0
    quote = None
    while pos < len(source):
        char = source[pos]
        if quote:
            if char == "\\":
                pos += 1
            elif char == quote:
                quote = None
        elif char in "'\"":
            quote = char
        elif char in "([{":
            depth += 1
        elif char in ")]":
            depth -= 1
        elif char == "}":
            if depth == 0:
                return pos
            depth -= 1
        pos += 1
    raise TemplateError("unterminated expression")


class SnippetTemplate:
    """A snippet, compiled: ``SnippetTemplate(text).render(**data)``."""

    def __init__(self, source):
        self.source = source
        self._parts = _parse(source)

    def render(self, *args, **kwargs):
        context = dict(*args, **kwargs)
        evaluator = _Evaluator(context)
        output = []
        for part in self._parts:
            if isinstance(part, str):
                output.append(part)
            else:
                output.append(to_unicode(_render(evaluator.eval(part))))
        return "".join(output)


def snippet_template(source):
    """Compile a snippet (Trac's ``_template_from_string``)."""
    return SnippetTemplate(source)
