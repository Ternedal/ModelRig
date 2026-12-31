"""Read a document's own nested document once (#1682).

A ``from_mapping`` reads its nested document and builds the object. The ordinary
constructor then reads the nested object again, because it cannot know who made it.
With one such layer on top of another the work doubles per layer.

These two helpers let a ``from_mapping`` skip that second read for the one object it
has just made itself, from a private copy of plain JSON. Nothing is remembered between
calls, and an object that comes from a caller never comes this way.
"""
from __future__ import annotations

from typing import Any, Callable, Iterator, TypeVar

_T = TypeVar("_T")

# Far above a real document: the largest that comes this way has 732 values and is 18
# deep. Anything beyond is left to the ordinary way, which
# refuses it for what is wrong with it.
_PLAIN_MAX_VALUES = 4096
_PLAIN_MAX_DEPTH = 64


class _NotPlainJson(Exception):
    """The input is not a small document of exact built-in JSON values."""


def _copy(value: Any, *, budget: Iterator[int], depth: int = 0) -> Any:
    if next(budget, None) is None or depth > _PLAIN_MAX_DEPTH:
        raise _NotPlainJson
    if type(value) is dict:
        copied = {}
        for key, item in dict(value).items():
            if type(key) is not str:
                raise _NotPlainJson
            copied[key] = _copy(item, budget=budget, depth=depth + 1)
        return copied
    if type(value) is list:
        return [_copy(item, budget=budget, depth=depth + 1) for item in list(value)]
    if value is None or type(value) in (str, bool, int, float):
        return value
    raise _NotPlainJson


def plain_json_copy(value: Any) -> Any:
    """Copy exact built-in JSON values, or give None for anything else."""
    try:
        return _copy(value, budget=iter(range(_PLAIN_MAX_VALUES)))
    except _NotPlainJson:
        return None


def build_checked(
    cls: type[_T], data: dict[str, Any], require_nested: Callable[[Any], Any]
) -> _T:
    """Build a frozen dataclass from all its fields and run its own checks.

    Only for a ``from_mapping`` whose nested object was read on the line before.
    """
    built = object.__new__(cls)
    for name in cls.__dataclass_fields__:  # type: ignore[attr-defined]
        object.__setattr__(built, name, data[name])
    built._check(require_nested)  # type: ignore[attr-defined]
    return built
