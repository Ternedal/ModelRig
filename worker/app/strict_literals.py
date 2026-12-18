"""Boolean literals that refuse numbers (#2595).

Used across worker/app since 17/12 (owner decision: the authority and activation pins).

Pydantic validates ``Literal[False]`` by equality, and ``0 == False`` in Python, so a
field typed ``Literal[False]`` accepts ``0`` and ``0.0`` and stores ``False``, also on a
model with ``strict=True``. The value stored is harmless, but the contract no longer
refuses a wrongly typed authority or activation field: it repairs it.

``StrictFalse`` and ``StrictTrue`` accept only the boolean itself (``False``/``True`` in
Python, ``false``/``true`` in JSON). The JSON schema is unchanged: ``{"const": false,
"type": "boolean"}``, which is what the thought engine sends to Ollama as ``format``.
"""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BeforeValidator


def _exactly(expected: bool) -> BeforeValidator:
    def check(value: object) -> object:
        # Identity, not equality: 0, 0.0, 1 and 1.0 compare equal to the booleans.
        if value is not expected:
            raise ValueError(f"must be the boolean {str(expected).lower()}")
        return value

    return BeforeValidator(check)


StrictFalse = Annotated[Literal[False], _exactly(False)]
StrictTrue = Annotated[Literal[True], _exactly(True)]
