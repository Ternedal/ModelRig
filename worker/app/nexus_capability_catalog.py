"""Read-only catalog of capabilities approved in KalivNexus (X-A05b1).

The operator imports a snapshot file exported by KalivNexus
(``kaliv-nexus-capability-snapshot/v0``). The catalog is DISPLAY DATA for the
Control Center and nothing else:

* nothing here is registered in ToolGate or the code registry (tools.py rule 1:
  the registry is code);
* nothing here is put in a prompt, a system prompt, RAG, memory or any other
  model input;
* nothing here calls Nexus, a provider or the network.

Trust model (KalivNexus docs/PROPOSAL_CAPABILITY_SNAPSHOT.md, decided option A,
Anders 2026-12-19, ModelRig #2541): the hashes prove internal consistency, not
who made the file. The operator's import is the v0 trust boundary; there is no
signing. A forged snapshot can at most show a wrong catalog entry.

Invariants checked here: 1-5 (``verify_snapshot``), 6 rollback per
``source_id`` and ``generation``, and 7 one durable, atomic state
(``CatalogStore``). Manifests are checked by a strict, vendored validator for the
frozen v0.1 envelope (Anders 2026-12-19: no new worker dependency).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import sqlite3
import sys
import time
import unicodedata
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from . import paths

FORMAT = "kaliv-nexus-capability-snapshot/v0"
REGISTRY = "persistent_registry"
PROJECTION_SCHEMA = "kaliv-control-center-nexus-catalog/v1"
DB_NAME = "nexus-capability-catalog.db"
DB_ENV = "KALIV_NEXUS_CATALOG_DB"
MAX_SNAPSHOT_BYTES = 4 * 1024 * 1024
MAX_CAPABILITIES = 500
# The projection contract's size (#2648 P2.2c): the backend and the desktop both
# accept at most 4 MiB. The worker refuses at import a snapshot whose compact
# projection could exceed that once its metadata has grown to its largest
# (age_seconds at 2^63-1), keeping 1 KiB of margin.
MAX_PROJECTION_BYTES = 4 * 1024 * 1024 - 1024

_TOP_KEYS = {
    "format", "source_id", "generation", "generated_at", "execution",
    "source", "capabilities", "snapshot_sha256",
}
_SOURCE_KEYS = {"registry", "nexus_commit"}
_ENTRY_KEYS = {"capability_id", "lifecycle_status", "manifest_sha256", "manifest", "review"}
_REVIEW_KEYS = {"review_id", "decision", "reviewer", "manifest_sha256", "occurred_at"}
_SHA256 = re.compile(r"[0-9a-f]{64}")
_COMMIT = re.compile(r"[0-9a-f]{40}")
# The projection contract (#2648 P2.2b): ASCII digits only ([0-9], never \d, which
# matches every Unicode digit in Python), years 0001-9999, real dates and times.
_GENERATED_AT = re.compile(r"([0-9]{4})-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z")
# KalivNexus writes review times with SQLite strftime('%Y-%m-%dT%H:%M:%fZ').
_REVIEWED_AT = re.compile(r"(([0-9]{4})-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2})(?:\.[0-9]{1,6})?Z")


class CatalogError(ValueError):
    """The snapshot, or the requested catalog change, is refused."""


# --------------------------------------------------------------------------
# Canonical JSON and strict parsing (same rules as KalivNexus)
# --------------------------------------------------------------------------

def canonical(value: Any) -> bytes:
    """KalivNexus' registry serializer, with non-finite numbers refused."""
    try:
        text = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
    except ValueError as exc:
        raise CatalogError("Non-finite number cannot be serialized") from exc
    return text.encode("utf-8")


def sha256_of(value: Any) -> str:
    return hashlib.sha256(canonical(value)).hexdigest()


def _refuse_constant(name: str):
    raise CatalogError(f"Non-finite number is not JSON: {name}")


def _refuse_duplicates(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise CatalogError(f"Duplicate JSON key: {key}")
        result[key] = value
    return result


_SURROGATE = re.compile("[\ud800-\udfff]")


def _check_finite(value: Any) -> None:
    # parse_constant does not see overflow: 1e400 parses as inf without it.
    if isinstance(value, float) and not math.isfinite(value):
        raise CatalogError("Non-finite number (overflow) is not allowed")
    # X-A05c N15: strict UTF-8 input cannot carry a surrogate, but a JSON \u escape
    # can. Such a str cannot be encoded again (hashing, storing, answering), so it is
    # refused here as a CatalogError instead of escaping later as a UnicodeEncodeError.
    if isinstance(value, str) and _SURROGATE.search(value):
        raise CatalogError("Unpaired surrogate in a string is not allowed")
    if isinstance(value, dict):
        for key, item in value.items():
            _check_finite(key)
            _check_finite(item)
    elif isinstance(value, list):
        for item in value:
            _check_finite(item)


def _strict_loads(text: str) -> Any:
    value = json.loads(text, object_pairs_hook=_refuse_duplicates, parse_constant=_refuse_constant)
    _check_finite(value)
    return value


# --------------------------------------------------------------------------
# Strict validator for the frozen manifest v0.1 envelope
# --------------------------------------------------------------------------
# Mirrors KalivNexus schemas/capability-manifest-v0.1.schema.json and the extra
# host checks in scripts/validate_manifest.py. Deliberate differences, both on
# the fail-closed side (everything accepted here is also accepted by Nexus):
# patterns must match the whole string (a trailing newline is refused), and
# input_schema/output_schema must be valid JSON Schema (Draft 2020-12) built
# from a small allowlist of keywords, each checked against the metaschema rules.
# A schema Nexus accepts that uses another keyword ($ref, pattern, oneOf, ...)
# is refused here. That trades completeness for no new worker dependency.

_CAPABILITY_ID = re.compile(r"[a-z][a-z0-9]*(?:[._-][a-z0-9]+)+")
_PROVIDER_ID = re.compile(r"[a-z][a-z0-9]*(?:-[a-z0-9]+)*")
_ADAPTER_VERSION = re.compile(r"[0-9]+\.[0-9]+\.[0-9]+")
_SECRET_REF = re.compile(r"vault://[a-zA-Z0-9/_-]+")
_HOST = re.compile(r"(?=.{1,253}\Z)(?!localhost\Z)(?!.*\.local\Z)[a-z0-9-]+(?:\.[a-z0-9-]+)+")
_IPV4 = re.compile(r"[0-9]+(?:\.[0-9]+){3}")
_NON_PUBLIC_SUFFIXES = (".localhost", ".internal", ".test", ".local")

_MANIFEST_KEYS = {
    "manifest_version", "capability_id", "provider_id", "adapter_version",
    "display_name", "description", "operation", "approval", "enabled_by_default",
    "auth", "network", "privacy", "limits", "retry", "input_schema", "output_schema",
}


def _is_integer(value: Any) -> bool:
    # JSON Schema "integer": a number with no fractional part; booleans are not numbers.
    if type(value) is int:
        return True
    return type(value) is float and value.is_integer()


def _is_number(value: Any) -> bool:
    return type(value) in (int, float)


def _require(condition: bool, what: str) -> None:
    if not condition:
        raise CatalogError(f"manifest v0.1: {what}")


def _object(value: Any, keys: set[str], what: str) -> dict[str, Any]:
    _require(isinstance(value, dict) and set(value) == keys, f"{what} must have exactly the keys {sorted(keys)}")
    return value


def _string(value: Any, what: str, *, pattern: re.Pattern[str] | None = None,
            min_length: int = 0, max_length: int | None = None) -> None:
    _require(isinstance(value, str), f"{what} must be a string")
    _require(len(value) >= min_length, f"{what} is too short")
    _require(max_length is None or len(value) <= max_length, f"{what} is too long")
    _require(pattern is None or pattern.fullmatch(value) is not None, f"{what} has an invalid form")


def _int_range(value: Any, what: str, low: int, high: int | None = None) -> None:
    _require(_is_integer(value), f"{what} must be an integer")
    _require(value >= low and (high is None or value <= high), f"{what} is out of range")


def _check_host(host: Any) -> None:
    _string(host, "network host", pattern=_HOST)
    _require(_IPV4.fullmatch(host) is None, "network host must not be an IPv4 literal")
    for label in host.split("."):
        _require(not label.startswith("-") and not label.endswith("-"), "network host has an invalid DNS label")
    _require(not host.endswith(_NON_PUBLIC_SUFFIXES), "network host has a non-public suffix")


_SIMPLE_TYPES = {"array", "boolean", "integer", "null", "number", "object", "string"}
_SCHEMA_DEPTH = 32
_NON_NEGATIVE_INT_KEYWORDS = {"minItems", "maxItems", "minLength", "maxLength", "minProperties", "maxProperties"}
_NUMBER_KEYWORDS = {"minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum"}
_STRING_KEYWORDS = {"title", "description", "format"}
_ANY_KEYWORDS = {"const", "default"}
_SCHEMA_KEYWORDS = (
    {"type", "enum", "properties", "required", "additionalProperties", "items", "uniqueItems",
     "multipleOf", "examples"}
    | _NON_NEGATIVE_INT_KEYWORDS | _NUMBER_KEYWORDS | _STRING_KEYWORDS | _ANY_KEYWORDS
)


def _check_subschema(schema: Any, where: str, depth: int = 0) -> None:
    """Fail-closed subset of a JSON Schema Draft 2020-12 metaschema check.

    Every keyword allowed here has its value checked against the metaschema, so
    an accepted schema also passes Draft202012Validator.check_schema. Unknown
    keywords are refused rather than trusted.
    """
    _require(depth <= _SCHEMA_DEPTH, f"{where} is nested too deeply")
    if isinstance(schema, bool):
        return
    _require(isinstance(schema, dict), f"{where} must be a schema object or boolean")
    unknown = set(schema) - _SCHEMA_KEYWORDS
    _require(not unknown, f"{where} uses unsupported JSON Schema keywords {sorted(unknown)}")
    for key, value in schema.items():
        here = f"{where}.{key}"
        if key == "type":
            if isinstance(value, str):
                _require(value in _SIMPLE_TYPES, f"{here} is not a JSON Schema type")
            else:
                _require(isinstance(value, list) and value and all(isinstance(v, str) and v in _SIMPLE_TYPES for v in value)
                         and len(set(value)) == len(value), f"{here} must be a type or a non-empty list of unique types")
        elif key in ("enum", "examples"):
            _require(isinstance(value, list), f"{here} must be an array")
        elif key == "properties":
            _require(isinstance(value, dict), f"{here} must be an object")
            for name, sub in value.items():
                _check_subschema(sub, f"{here}.{name}", depth + 1)
        elif key == "required":
            _require(isinstance(value, list) and all(isinstance(v, str) for v in value)
                     and len(set(value)) == len(value), f"{here} must be an array of unique strings")
        elif key in ("additionalProperties", "items"):
            _check_subschema(value, here, depth + 1)
        elif key == "uniqueItems":
            _require(type(value) is bool, f"{here} must be a boolean")
        elif key == "multipleOf":
            _require(_is_number(value) and value > 0, f"{here} must be a number > 0")
        elif key in _NON_NEGATIVE_INT_KEYWORDS:
            _require(_is_integer(value) and value >= 0, f"{here} must be a non-negative integer")
        elif key in _NUMBER_KEYWORDS:
            _require(_is_number(value), f"{here} must be a number")
        elif key in _STRING_KEYWORDS:
            _require(isinstance(value, str), f"{here} must be a string")
        # _ANY_KEYWORDS ("const", "default") accept any JSON value.


def validate_manifest_v0_1(manifest: Any) -> None:
    """Raise CatalogError unless ``manifest`` is a valid v0.1 manifest envelope."""
    m = _object(manifest, _MANIFEST_KEYS, "manifest")
    _require(m["manifest_version"] == "0.1" and isinstance(m["manifest_version"], str), "manifest_version must be 0.1")
    _string(m["capability_id"], "capability_id", pattern=_CAPABILITY_ID, max_length=120)
    _string(m["provider_id"], "provider_id", pattern=_PROVIDER_ID, max_length=80)
    _string(m["adapter_version"], "adapter_version", pattern=_ADAPTER_VERSION)
    _string(m["display_name"], "display_name", min_length=1, max_length=100)
    _string(m["description"], "description", min_length=1, max_length=1000)
    _require(m["operation"] in ("read", "write", "destructive") and isinstance(m["operation"], str), "operation is invalid")
    _require(m["approval"] in ("modelrig_policy", "explicit_user_confirmation") and isinstance(m["approval"], str),
             "approval is invalid")
    if m["operation"] in ("write", "destructive"):
        _require(m["approval"] == "explicit_user_confirmation", "write and destructive need explicit_user_confirmation")
    _require(m["enabled_by_default"] is False, "enabled_by_default must be false")

    auth = _object(m["auth"], {"type", "secret_ref"}, "auth")
    _require(auth["type"] == "api_key" and isinstance(auth["type"], str), "auth.type must be api_key")
    _string(auth["secret_ref"], "auth.secret_ref", pattern=_SECRET_REF)

    network = _object(m["network"], {"allowed_https_hosts", "allow_redirects", "timeout_ms", "max_response_bytes"}, "network")
    hosts = network["allowed_https_hosts"]
    _require(isinstance(hosts, list) and 1 <= len(hosts) <= 10, "network.allowed_https_hosts must list 1-10 hosts")
    for host in hosts:
        _check_host(host)
    _require(len(set(hosts)) == len(hosts), "network.allowed_https_hosts must be unique")
    _require(network["allow_redirects"] is False, "network.allow_redirects must be false")
    _int_range(network["timeout_ms"], "network.timeout_ms", 100, 30000)
    _int_range(network["max_response_bytes"], "network.max_response_bytes", 1, 1048576)

    privacy = _object(m["privacy"], {"data_classification", "external_transfer", "retention"}, "privacy")
    _require(privacy["data_classification"] in ("public", "location", "personal", "sensitive")
             and isinstance(privacy["data_classification"], str), "privacy.data_classification is invalid")
    _require(type(privacy["external_transfer"]) is bool, "privacy.external_transfer must be a boolean")
    _string(privacy["retention"], "privacy.retention", min_length=1, max_length=200)

    limits = _object(m["limits"], {"max_requests_per_minute", "max_concurrency", "max_cost_per_call_usd"}, "limits")
    _int_range(limits["max_requests_per_minute"], "limits.max_requests_per_minute", 1, 10000)
    _int_range(limits["max_concurrency"], "limits.max_concurrency", 1, 100)
    _require(_is_number(limits["max_cost_per_call_usd"]) and limits["max_cost_per_call_usd"] >= 0,
             "limits.max_cost_per_call_usd must be a number >= 0")

    retry = _object(m["retry"], {"max_attempts", "backoff_ms", "idempotent"}, "retry")
    _int_range(retry["max_attempts"], "retry.max_attempts", 1, 5)
    _int_range(retry["backoff_ms"], "retry.backoff_ms", 0, 30000)
    _require(type(retry["idempotent"]) is bool, "retry.idempotent must be a boolean")

    for field in ("input_schema", "output_schema"):
        _require(isinstance(m[field], dict), f"{field} must be an object")
        _check_subschema(m[field], field)


# --------------------------------------------------------------------------
# Snapshot verification: invariants 1-5
# --------------------------------------------------------------------------

def _exact_keys(obj: Any, keys: set[str], what: str) -> None:
    if not isinstance(obj, dict) or set(obj) != keys:
        raise CatalogError(f"{what} must be an object with exactly the keys {sorted(keys)}")


_SQLITE_MAX_INT = 2**63 - 1


def _positive_int(value: Any) -> bool:
    # bool is a subclass of int; refuse it. The ceiling keeps the value storable
    # as a SQLite INTEGER (stricter than Nexus, which never gets near it).
    return type(value) is int and 1 <= value <= _SQLITE_MAX_INT


def _real_utc_seconds(value: str) -> bool:
    """YYYY-MM-DDTHH:MM:SS in ASCII with year 0001-9999 and a real date and time."""
    try:
        datetime.strptime(value, "%Y-%m-%dT%H:%M:%S")  # year 0000 raises here (datetime starts at 1)
    except ValueError:
        return False
    return True


def valid_utc_stamp(value: Any) -> bool:
    """X-A05c N16: one validator for every stored or injected UTC second stamp
    (generated_at, imported_at, the now= test seam): YYYY-MM-DDTHH:MM:SSZ in ASCII,
    year 0001-9999, a real date and time."""
    return isinstance(value, str) and _GENERATED_AT.fullmatch(value) is not None and _real_utc_seconds(value[:-1])


def _check_now(now: str | None) -> str:
    stamp = _utc_now() if now is None else now
    if not valid_utc_stamp(stamp):
        raise CatalogError("now must be YYYY-MM-DDTHH:MM:SSZ")
    return stamp


def _check_generated_at(value: Any) -> None:
    # X-A05c review N20: the same single validator as imported_at and now=.
    if not valid_utc_stamp(value):
        raise CatalogError("generated_at must be a real UTC time as YYYY-MM-DDTHH:MM:SSZ")


def _check_source_id(value: Any) -> None:
    try:
        canonical_form = str(uuid.UUID(value)) if isinstance(value, str) else None
    except ValueError:
        canonical_form = None
    if canonical_form is None or canonical_form != value:
        raise CatalogError("source_id must be a canonical lowercase UUID")


def _check_entry(entry: Any) -> None:
    _exact_keys(entry, _ENTRY_KEYS, "capability entry")
    capability_id = entry["capability_id"]
    if not isinstance(capability_id, str) or not capability_id:
        raise CatalogError("capability_id must be a non-empty string")
    manifest = entry["manifest"]
    validate_manifest_v0_1(manifest)
    if entry["manifest_sha256"] != sha256_of(manifest):
        raise CatalogError(f"manifest_sha256 does not match the manifest: {capability_id}")
    if manifest["capability_id"] != capability_id:
        raise CatalogError(f"capability_id does not match manifest.capability_id: {capability_id}")
    if entry["lifecycle_status"] != "disabled":
        raise CatalogError(f"lifecycle_status must be disabled: {capability_id}")
    review = entry["review"]
    _exact_keys(review, _REVIEW_KEYS, "review")
    if not _positive_int(review["review_id"]):
        raise CatalogError(f"review_id must be a positive integer: {capability_id}")
    if review["decision"] != "approved":
        raise CatalogError(f"review decision must be approved: {capability_id}")
    if not isinstance(review["reviewer"], str):
        raise CatalogError(f"reviewer must be a string: {capability_id}")
    # One contract for producer and consumers (#2648 P2.2a): the text the projection
    # will show is exactly the cleaned text checked here, by the same rule the
    # backend and the desktop apply, so a catalog the worker imports can be shown.
    for what, value in (("display_name", manifest["display_name"]), ("description", manifest["description"]),
                        ("reviewer", review["reviewer"])):
        if not valid_display_text(_strip_controls(value), _TEXT_LIMITS[what]):
            raise CatalogError(f"{what} has no valid display text: {capability_id}")
    if review["manifest_sha256"] != entry["manifest_sha256"]:
        raise CatalogError(f"review is bound to another manifest: {capability_id}")
    if not _valid_reviewed_at(review["occurred_at"]):
        raise CatalogError(f"review occurred_at must be a UTC time like KalivNexus writes: {capability_id}")


def _valid_reviewed_at(value: Any) -> bool:
    match = _REVIEWED_AT.fullmatch(value) if isinstance(value, str) else None
    return match is not None and _real_utc_seconds(match.group(1))


_TEXT_LIMITS = {"display_name": 100, "description": 1000, "reviewer": 100}
# Cs (X-A05c N15): an unpaired surrogate, possible in a Python str through a JSON
# \u escape, is refused like the hidden categories (Kotlin refuses it the same way).
_HIDDEN_CATEGORIES = ("Cc", "Cf", "Zl", "Zp", "Cs")


def valid_display_text(value: str, limit: int) -> bool:
    """The shared display-text rule (#2648 P2.2a), also in Go and Kotlin:
    1..limit code points, no control, format, line or paragraph separator
    characters, no unpaired surrogate (X-A05c N15), and at least one character
    that is not a separator (Z*)."""
    if not 1 <= len(value) <= limit:
        return False
    categories = [unicodedata.category(ch) for ch in value]
    return not any(c in _HIDDEN_CATEGORIES for c in categories) and any(not c.startswith("Z") for c in categories)


def _strip_controls(value: str) -> str:
    return "".join(ch for ch in value if unicodedata.category(ch) not in ("Cc", "Cf"))


def verify_snapshot(data: bytes) -> dict[str, Any]:
    """Check invariants 1-5. Returns the snapshot or raises CatalogError."""
    if not isinstance(data, (bytes, bytearray)):
        raise CatalogError("Snapshot must be bytes")
    if len(data) > MAX_SNAPSHOT_BYTES:
        raise CatalogError("Snapshot is too large")
    try:
        text = bytes(data).decode("utf-8")
    except UnicodeDecodeError as exc:
        raise CatalogError("Snapshot is not UTF-8") from exc
    try:
        snapshot = _strict_loads(text)
    except json.JSONDecodeError as exc:
        raise CatalogError("Snapshot is not valid JSON") from exc
    _exact_keys(snapshot, _TOP_KEYS, "snapshot")
    if snapshot["format"] != FORMAT:
        raise CatalogError("Unknown snapshot format")
    _check_source_id(snapshot["source_id"])
    if not _positive_int(snapshot["generation"]):
        raise CatalogError("generation must be an integer >= 1 (booleans refused)")
    _check_generated_at(snapshot["generated_at"])
    # JSON yields plain str, so equality is exact: "NONE", null and false fail.
    if snapshot["execution"] != "none":
        raise CatalogError('execution must be exactly "none"')
    source = snapshot["source"]
    _exact_keys(source, _SOURCE_KEYS, "source")
    if source["registry"] != REGISTRY or not isinstance(source["nexus_commit"], str) \
            or not _COMMIT.fullmatch(source["nexus_commit"]):
        raise CatalogError("source must name persistent_registry and a full nexus_commit SHA")
    claimed = snapshot["snapshot_sha256"]
    if not isinstance(claimed, str) or not _SHA256.fullmatch(claimed):
        raise CatalogError("snapshot_sha256 must be 64 lowercase hex")
    body = {key: value for key, value in snapshot.items() if key != "snapshot_sha256"}
    if sha256_of(body) != claimed:
        raise CatalogError("snapshot_sha256 does not match the snapshot")
    capabilities = snapshot["capabilities"]
    if not isinstance(capabilities, list):
        raise CatalogError("capabilities must be a list")
    if len(capabilities) > MAX_CAPABILITIES:
        raise CatalogError("Snapshot lists too many capabilities")
    for entry in capabilities:
        _check_entry(entry)
    identifiers = [entry["capability_id"] for entry in capabilities]
    if any(a >= b for a, b in zip(identifiers, identifiers[1:])):
        raise CatalogError("capability IDs must be unique and sorted")
    if largest_projection_bytes(snapshot) > MAX_PROJECTION_BYTES:
        raise CatalogError("Snapshot's projection would exceed the Control Center size limit")
    return snapshot


def compact_json_bytes(value: Any) -> int:
    """Size of the projection as the worker route sends it (Starlette's compact JSON)."""
    return len(json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8"))


def largest_projection_bytes(snapshot: dict[str, Any]) -> int:
    projection = _empty_projection("imported")
    projection.update({
        "source_id": snapshot["source_id"], "generation": snapshot["generation"],
        "generated_at": snapshot["generated_at"], "imported_at": "9999-12-31T23:59:59Z",
        "age_seconds": _SQLITE_MAX_INT, "total": len(snapshot["capabilities"]),
        "capabilities": [_project_entry(entry) for entry in snapshot["capabilities"]],
    })
    return compact_json_bytes(projection)


# --------------------------------------------------------------------------
# Durable store: invariants 6 (rollback) and 7 (one atomic state)
# --------------------------------------------------------------------------

def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class CatalogStore:
    """The catalog, the active source and the per-source high-water marks.

    All of it lives in one SQLite file and changes in one ``BEGIN IMMEDIATE``
    transaction with ``synchronous=FULL``: a crash leaves the complete old or the
    complete new state, and concurrent imports take turns, so an older generation
    can never overwrite a newer one.
    """

    def __init__(self, path: str, *, busy_timeout: float = 5.0):
        self.path = path
        self.busy_timeout = busy_timeout
        with self._transaction() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS catalog_state (
                singleton INTEGER PRIMARY KEY CHECK(singleton = 1),
                source_id TEXT NOT NULL,
                generation INTEGER NOT NULL CHECK(generation >= 1),
                snapshot_sha256 TEXT NOT NULL,
                generated_at TEXT NOT NULL,
                imported_at TEXT NOT NULL,
                snapshot_json TEXT NOT NULL
            )""")
            db.execute("""CREATE TABLE IF NOT EXISTS source_marks (
                source_id TEXT PRIMARY KEY,
                high_water INTEGER NOT NULL CHECK(high_water >= 1)
            )""")
            db.execute("""CREATE TABLE IF NOT EXISTS catalog_events (
                event_id INTEGER PRIMARY KEY AUTOINCREMENT,
                action TEXT NOT NULL CHECK(action IN ('imported', 'reset')),
                source_id TEXT,
                generation INTEGER,
                snapshot_sha256 TEXT,
                reason TEXT,
                occurred_at TEXT NOT NULL
            )""")

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path, timeout=self.busy_timeout, isolation_level=None)
        connection.execute("PRAGMA journal_mode=DELETE")
        connection.execute("PRAGMA synchronous=FULL")
        return connection

    class _Tx:
        def __init__(self, store: "CatalogStore"):
            self.store = store

        def __enter__(self) -> sqlite3.Connection:
            self.connection = self.store._connect()
            try:
                self.connection.execute("BEGIN IMMEDIATE")
            except sqlite3.OperationalError as exc:
                self.connection.close()
                raise CatalogError("Catalog database is busy; try again") from exc
            return self.connection

        def __exit__(self, exc_type, exc, tb) -> bool:
            try:
                self.connection.execute("ROLLBACK" if exc_type else "COMMIT")
            finally:
                self.connection.close()
            return False

    def _transaction(self) -> "CatalogStore._Tx":
        return CatalogStore._Tx(self)

    def import_snapshot(self, data: bytes, *, now: str | None = None) -> dict[str, Any]:
        """Verify and import. Returns {"result": "imported"|"unchanged", ...} or raises."""
        snapshot = verify_snapshot(data)
        source_id, generation = snapshot["source_id"], snapshot["generation"]
        digest = snapshot["snapshot_sha256"]
        with self._transaction() as db:
            state = db.execute("SELECT source_id, generation, snapshot_sha256 FROM catalog_state").fetchone()
            if state is not None:
                active_source, active_generation, active_digest = state
                if source_id != active_source:
                    raise CatalogError("Snapshot comes from another source; reset the catalog first")
                if generation < active_generation:
                    raise CatalogError("Snapshot is older than the imported generation")
                if generation == active_generation:
                    if digest != active_digest:
                        raise CatalogError("Same generation with a different snapshot is refused")
                    return {"result": "unchanged", "source_id": source_id, "generation": generation}
            mark = db.execute("SELECT high_water FROM source_marks WHERE source_id=?", (source_id,)).fetchone()
            if mark is not None and generation <= mark[0]:
                raise CatalogError("Snapshot is not newer than this source's last imported generation")
            imported_at = _check_now(now)
            db.execute("DELETE FROM catalog_state")
            db.execute(
                "INSERT INTO catalog_state VALUES (1, ?, ?, ?, ?, ?, ?)",
                (source_id, generation, digest, snapshot["generated_at"], imported_at, canonical(snapshot).decode("utf-8")),
            )
            db.execute(
                "INSERT INTO source_marks (source_id, high_water) VALUES (?, ?) "
                "ON CONFLICT(source_id) DO UPDATE SET high_water=excluded.high_water",
                (source_id, generation),
            )
            db.execute(
                "INSERT INTO catalog_events (action, source_id, generation, snapshot_sha256, occurred_at) "
                "VALUES ('imported', ?, ?, ?, ?)",
                (source_id, generation, digest, imported_at),
            )
        return {"result": "imported", "source_id": source_id, "generation": generation,
                "capabilities": len(snapshot["capabilities"])}

    def reset(self, reason: str, *, now: str | None = None) -> None:
        """Clear the catalog and the active source; keep every source's high-water mark."""
        if not isinstance(reason, str) or not reason.strip():
            raise CatalogError("A non-blank reset reason is required")
        if _SURROGATE.search(reason):
            raise CatalogError("Unpaired surrogate in the reset reason is not allowed")
        occurred_at = _check_now(now)
        with self._transaction() as db:
            state = db.execute("SELECT source_id, generation, snapshot_sha256 FROM catalog_state").fetchone()
            db.execute("DELETE FROM catalog_state")
            db.execute(
                "INSERT INTO catalog_events (action, source_id, generation, snapshot_sha256, reason, occurred_at) "
                "VALUES ('reset', ?, ?, ?, ?, ?)",
                (*(state or (None, None, None)), reason.strip(), occurred_at),
            )


def default_db_path(*, create: bool) -> str:
    if create:
        return paths.resolve(DB_NAME, env=DB_ENV)
    return paths.peek_resolve(DB_NAME, env=DB_ENV)


# --------------------------------------------------------------------------
# Control Center projection (read-only, never creates the database)
# --------------------------------------------------------------------------

def _display_text(value: Any) -> str:
    """Plain text for display: control and format characters (incl. bidi) removed."""
    # No truncation: the import already checked this exact cleaned text.
    return _strip_controls(str(value))


def _project_entry(entry: dict[str, Any]) -> dict[str, Any]:
    manifest = entry["manifest"]
    return {
        "capability_id": entry["capability_id"],
        "display_name": _display_text(manifest["display_name"]),
        "description": _display_text(manifest["description"]),
        "provider_id": manifest["provider_id"],
        "operation": manifest["operation"],
        "approval": manifest["approval"],
        "data_classification": manifest["privacy"]["data_classification"],
        "external_transfer": manifest["privacy"]["external_transfer"],
        "allowed_hosts": list(manifest["network"]["allowed_https_hosts"]),
        "manifest_sha256": entry["manifest_sha256"],
        # Decision 4 (Anders 2026-12-19): reviewer identity is shown in the
        # Control Center only and must never be forwarded to client apps.
        "reviewer": _display_text(entry["review"]["reviewer"]),
        "reviewed_at": entry["review"]["occurred_at"],  # checked by _valid_reviewed_at
        "active": False,
    }


def _empty_projection(state: str, reason: str | None = None) -> dict[str, Any]:
    return {
        "schema": PROJECTION_SCHEMA,
        "state": state,
        "reason": reason,
        "execution": "none",
        "signed": False,
        "source_id": None,
        "generation": None,
        "generated_at": None,
        "imported_at": None,
        "age_seconds": None,
        "total": 0,
        "capabilities": [],
        "production_activation": False,
    }


def unavailable_projection(reason: str) -> dict[str, Any]:
    return _empty_projection("unavailable", reason)


def build_control_center_nexus_catalog(path: str | None = None, *, clock=time.time) -> dict[str, Any]:
    """Read-only projection for GET /control-center/nexus-catalog."""
    path = path or default_db_path(create=False)
    if not os.path.exists(path):
        return _empty_projection("empty", "no_snapshot_imported")
    try:
        connection = sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True, timeout=1.0)
        try:
            # One statement, so state, snapshot and mark come from one consistent read.
            row = connection.execute(
                "SELECT s.source_id, s.generation, s.snapshot_sha256, s.generated_at, s.imported_at, "
                "s.snapshot_json, m.high_water FROM catalog_state AS s "
                "LEFT JOIN source_marks AS m ON m.source_id = s.source_id"
            ).fetchone()
        finally:
            connection.close()
    except sqlite3.Error as exc:
        return _empty_projection("unavailable", f"store_error:{type(exc).__name__}")
    if row is None:
        return _empty_projection("empty", "catalog_reset_or_empty")
    source_id, generation, digest, generated_at, imported_at, snapshot_json, high_water = row
    try:
        snapshot = verify_snapshot(snapshot_json.encode("utf-8"))  # re-verify our own stored copy
    except CatalogError:
        return _empty_projection("unavailable", "stored_snapshot_invalid")
    # A stored copy that is internally valid but is not the snapshot the state and
    # the high-water mark record (for example an older generation put back in the
    # database) is not shown.
    if (snapshot["source_id"], snapshot["generation"], snapshot["snapshot_sha256"], snapshot["generated_at"]) \
            != (source_id, generation, digest, generated_at) or high_water != generation:
        return _empty_projection("unavailable", "stored_state_inconsistent")
    # X-A05c N16: the stored import time passes the same validator as at import;
    # a corrupted one fails closed instead of reaching the backend and the desktop.
    if not valid_utc_stamp(imported_at):
        return _empty_projection("unavailable", "stored_state_inconsistent")
    generated = datetime.strptime(snapshot["generated_at"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    projection = _empty_projection("imported")
    projection.update({
        "source_id": snapshot["source_id"],
        "generation": snapshot["generation"],
        "generated_at": snapshot["generated_at"],
        "imported_at": imported_at,
        "age_seconds": max(0, int(clock() - generated.timestamp())),
        "total": len(snapshot["capabilities"]),
        "capabilities": [_project_entry(entry) for entry in snapshot["capabilities"]],
    })
    return projection


# --------------------------------------------------------------------------
# Operator CLI (on the rig): import, reset, show
# --------------------------------------------------------------------------

def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m app.nexus_capability_catalog",
        description="Operator import of a KalivNexus capability snapshot. Display data only; executes nothing.",
    )
    parser.add_argument("--db", help=f"Catalog database (default: data root/{DB_NAME}, or ${DB_ENV})")
    sub = parser.add_subparsers(dest="command", required=True)
    imp = sub.add_parser("import", help="Verify and import a snapshot file")
    imp.add_argument("snapshot")
    rst = sub.add_parser("reset", help="Clear the catalog and active source (high-water marks are kept)")
    rst.add_argument("--reason", required=True)
    sub.add_parser("show", help="Print the Control Center projection")
    args = parser.parse_args(argv)
    try:
        if args.command == "show":
            print(json.dumps(build_control_center_nexus_catalog(args.db), indent=2, ensure_ascii=False))
            return 0
        store = CatalogStore(args.db or default_db_path(create=True))
        if args.command == "import":
            with open(args.snapshot, "rb") as handle:
                data = handle.read(MAX_SNAPSHOT_BYTES + 1)
            result = store.import_snapshot(data)
            print(json.dumps(result, sort_keys=True))
        else:
            store.reset(args.reason)
            print(json.dumps({"result": "reset"}))
    except CatalogError as exc:
        print(f"REFUSED: {exc}", file=sys.stderr)
        return 1
    except OSError as exc:
        print(f"Cannot read snapshot: {type(exc).__name__}", file=sys.stderr)
        return 1
    except sqlite3.Error as exc:
        print(f"REFUSED: catalog store error ({type(exc).__name__}); nothing was changed", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
