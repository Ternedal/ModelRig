#!/usr/bin/env python3
"""How old a proof is, all the way from what was observed to the last verdict.

Each report on the way (campaign, final gate, receipt) has a `generated_at` of its own, and
each used to be judged by that alone. Trials that were 167 hours old gave a PASS that could
be used for another week (#2751, review 6528728471). So the time of the oldest observation
travels along as `evidence_from`, and everyone who passes a verdict judges that.

The time is carried, not an expiry: the limit belongs to whoever judges.
"""
from __future__ import annotations

from collections.abc import Iterable, Mapping
from datetime import datetime, timedelta, timezone
from typing import Any

FIELD = "evidence_from"
MAX_AGE_HOURS = 168.0
#: The campaign has always accepted a report dated up to a quarter of an hour ahead.
AHEAD = timedelta(minutes=15)


def moment(raw: object) -> datetime | None:
    """An ISO time with a zone, or None."""
    if not isinstance(raw, str):
        return None
    try:
        value = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None
    return value.astimezone(timezone.utc) if value.tzinfo is not None else None


def oldest(times: Iterable[object]) -> str | None:
    """The earliest of them; None when one is missing, because then the age is unknown."""
    found = [moment(raw) for raw in times]
    if not found or None in found:
        return None
    return min(value for value in found if value is not None).isoformat()


def of_items(evidence: object, names: Iterable[str]) -> str | None:
    """The oldest observation behind the named items of a campaign report."""
    if not isinstance(evidence, Mapping):
        return None
    items = [evidence.get(name) for name in names]
    return oldest(item.get(FIELD) if isinstance(item, Mapping) else None for item in items)


def problem(raw: object, *, now: datetime, max_age_hours: float) -> str | None:
    """Why evidence from this time does not count now, or None when it does."""
    since = moment(raw)
    if since is None:
        return "do not all say when they were observed"
    if since > now + AHEAD:
        return "are from the future"
    age = now - since
    if age > timedelta(hours=max_age_hours):
        return f"are {age.total_seconds() / 3600:.1f}h old; max is {max_age_hours:.1f}h"
    return None


def require(errors: list[str], label: str, raw: Any, *, now: datetime, max_age_hours: float) -> None:
    found = problem(raw, now=now, max_age_hours=max_age_hours)
    if found:
        errors.append(f"{label} {found}")
