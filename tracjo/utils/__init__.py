"""General-purpose helpers ported from ``trac.util``."""

__all__ = ["as_bool", "as_float", "as_int", "to_list"]


def as_bool(value, default=False):
    """Convert the given value to a `bool`.

    If `value` is a string, return `True` for any of "yes", "true",
    "enabled", "on" or non-zero numbers, ignoring case. For non-string
    arguments, return the argument converted to a `bool`, or `default`
    if the conversion fails.
    """
    if isinstance(value, str):
        try:
            return bool(float(value))
        except ValueError:
            value = value.strip().lower()
            if value in ("yes", "true", "enabled", "on"):
                return True
            if value in ("no", "false", "disabled", "off"):
                return False
            return default
    try:
        return bool(value)
    except TypeError, ValueError:
        return default


def _as_numeric(numeric_type, s, default, min, max):
    try:
        value = numeric_type(s)
    except TypeError, ValueError:
        return default
    if min is not None and value < min:
        value = numeric_type(min)
    if max is not None and value > max:
        value = numeric_type(max)
    return value


def as_int(s, default=None, min=None, max=None):
    """Convert `s` to an int limited to the given range, or return
    `default` if the conversion fails."""
    return _as_numeric(int, s, default, min, max)


def as_float(s, default=None, min=None, max=None):
    """Convert `s` to a float limited to the given range, or return
    `default` if the conversion fails."""
    return _as_numeric(float, s, default, min, max)


def to_list(splittable, sep=","):
    """Split a string at `sep` and return a list without any empty items."""
    if splittable is None:
        return []
    split = [x.strip() for x in splittable.split(sep)]
    return [item for item in split if item]
