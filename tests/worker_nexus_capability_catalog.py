#!/usr/bin/env python3
"""X-A05b1: display-only catalog of KalivNexus-approved capabilities.

Run: PYTHONPATH=worker python3 tests/worker_nexus_capability_catalog.py
"""
from __future__ import annotations

import ast
import copy
import gzip
import io
import json
import os
import sqlite3
import sys
import tempfile
import threading
import unittest
from contextlib import closing, redirect_stderr, redirect_stdout
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "worker"))

from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app import nexus_capability_catalog as cat  # noqa: E402
from app.control_center_api import build_control_center_router  # noqa: E402
from app.nexus_capability_catalog import (  # noqa: E402
    CatalogError,
    CatalogStore,
    build_control_center_nexus_catalog,
    validate_manifest_v0_1,
    verify_snapshot,
)

ROOT = Path(__file__).resolve().parents[1]
FIXTURE_BYTES = (ROOT / "tests" / "fixtures" / "nexus_capability_snapshot_v0.json").read_bytes()
FIXTURE = json.loads(FIXTURE_BYTES)
OTHER_SOURCE = "0f6b8f8e-2c4f-4a7e-9d61-3f1c2b7a9e10"


def rehash(snapshot):
    body = {k: v for k, v in snapshot.items() if k != "snapshot_sha256"}
    snapshot["snapshot_sha256"] = cat.sha256_of(body)
    return snapshot


def as_bytes(snapshot):
    return json.dumps(snapshot, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def variant(*, generation=None, source_id=None, drop_first=False):
    s = copy.deepcopy(FIXTURE)
    if generation is not None:
        s["generation"] = generation
    if source_id is not None:
        s["source_id"] = source_id
    if drop_first:
        s["capabilities"] = s["capabilities"][1:]
    return as_bytes(rehash(s))


def edge_snapshot_bytes():
    """A snapshot the worker accepts but has to clean: text with control and
    format characters inside, a review time without and with six fraction digits."""
    s = copy.deepcopy(FIXTURE)
    s["generation"] = 2
    a = s["capabilities"][0]
    a["manifest"]["display_name"] = " Kalender \u0007 opret "
    a["manifest"]["description"] = "Opretter \u202ea\u202c en aftale\u0007."
    a["review"]["reviewer"] = "anders \U000e0001"
    a["review"]["occurred_at"] = "2026-12-19T16:28:33Z"
    s["capabilities"][1]["review"]["occurred_at"] = "2026-12-19T16:28:33.123456Z"
    for e in s["capabilities"]:
        e["manifest_sha256"] = e["review"]["manifest_sha256"] = cat.sha256_of(e["manifest"])
    return as_bytes(rehash(s))


def near_limit_snapshot(count=500):
    """A large valid catalog: 500 entries, every displayed text at its limit in
    4-byte characters (X-A05c review P2.3: the description too), and ten long
    hosts each (#2648 P2.2c)."""
    template = FIXTURE["capabilities"][1]
    label = "a" * 63
    entries = []
    for n in range(count):
        e = copy.deepcopy(template)
        m = e["manifest"]
        m["capability_id"] = e["capability_id"] = f"cap.x{n:04d}"
        m["display_name"] = "\U0001d538" * 100
        m["description"] = "<&>" + "\U0001d538" * 997  # 1000 code points; <&> catches HTML escaping
        m["network"]["allowed_https_hosts"] = [f"{label}.{label}.{label}.h{i:03d}.example.com" for i in range(10)]
        e["review"]["reviewer"] = "\U0001d538" * 100
        e["manifest_sha256"] = e["review"]["manifest_sha256"] = cat.sha256_of(m)
        entries.append(e)
    s = copy.deepcopy(FIXTURE)
    s["capabilities"] = entries
    return rehash(s)


def manifest():
    return copy.deepcopy(FIXTURE["capabilities"][1]["manifest"])  # weather.current.read


class NexusParityTests(unittest.TestCase):
    def test_real_nexus_export_verifies(self):
        # Produced by KalivNexus scripts/capability_snapshot.py at e557463 (PR #57).
        snapshot = verify_snapshot(FIXTURE_BYTES)
        self.assertEqual([e["capability_id"] for e in snapshot["capabilities"]],
                         ["calendar.events.write", "weather.current.read"])
        self.assertEqual(snapshot["source"]["nexus_commit"], "e557463700e7cbecdec077ab37197cce78f91f47")
        self.assertEqual(cat.canonical(snapshot), FIXTURE_BYTES)

    def test_every_fixture_manifest_passes_the_vendored_validator(self):
        for entry in FIXTURE["capabilities"]:
            with self.subTest(capability=entry["capability_id"]):
                validate_manifest_v0_1(entry["manifest"])


class ManifestValidatorTests(unittest.TestCase):
    def refuse(self, mutate, message=None):
        m = manifest()
        mutate(m)
        with self.assertRaisesRegex(CatalogError, message or "manifest v0.1"):
            validate_manifest_v0_1(m)

    def test_valid_manifest(self):
        validate_manifest_v0_1(manifest())

    def test_integral_floats_count_as_integers_like_json_schema(self):
        m = manifest()
        m["network"]["timeout_ms"] = 5000.0
        validate_manifest_v0_1(m)

    def test_input_and_output_schemas_must_be_valid_json_schema(self):
        # Review P2.1: Nexus runs Draft202012Validator.check_schema on both. Each of
        # these is refused there too (verified against jsonschema 4.26 offline).
        invalid = [
            {"type": "not-a-valid-json-schema-type"},
            {"type": ["string", "string"]},
            {"type": []},
            {"required": ["a", "a"]},
            {"required": "a"},
            {"minLength": -1},
            {"maxItems": 1.5},
            {"multipleOf": 0},
            {"minimum": "1"},
            {"uniqueItems": 1},
            {"properties": []},
            {"properties": {"a": {"type": "bogus"}}},
            {"items": {"type": 5}},
            {"additionalProperties": "no"},
            {"enum": "a"},
            {"title": 3},
        ]
        for field in ("input_schema", "output_schema"):
            for schema in invalid:
                with self.subTest(field=field, schema=schema):
                    self.refuse(lambda m, f=field, sch=schema: m.update({f: sch}))

    def test_schema_keywords_outside_the_allowlist_are_refused(self):
        # Valid in Nexus, but outside the checked subset: fail closed.
        for schema in ({"$ref": "#/x"}, {"pattern": "^a$"}, {"oneOf": [{}]}, {"$schema": "http://x"}):
            with self.subTest(schema=schema):
                self.refuse(lambda m, sch=schema: m.update(input_schema=sch), "unsupported JSON Schema keywords")

    def test_deeply_nested_schemas_are_refused(self):
        schema = {"type": "object"}
        for _ in range(40):
            schema = {"type": "object", "properties": {"x": schema}}
        self.refuse(lambda m: m.update(input_schema=schema), "nested too deeply")

    def test_valid_schema_subset_is_accepted(self):
        m = manifest()
        m["input_schema"] = {
            "type": "object", "title": "Spørgsmål", "required": ["q"], "additionalProperties": False,
            "properties": {
                "q": {"type": "string", "minLength": 1.0, "maxLength": 200, "description": "tekst"},
                "n": {"type": ["integer", "null"], "minimum": 0, "multipleOf": 0.5, "default": 1},
                "tags": {"type": "array", "items": {"enum": ["a", "b"]}, "uniqueItems": True, "maxItems": 5},
                "anything": True,
            },
        }
        validate_manifest_v0_1(m)

    def test_refusals(self):
        def setp(path, value):
            def f(m):
                target = m
                for key in path[:-1]:
                    target = target[key]
                target[path[-1]] = value
            return f
        cases = {
            "extra key": lambda m: m.update(executable=True),
            "missing key": lambda m: m.pop("retry"),
            "version": setp(["manifest_version"], "0.2"),
            "id pattern": setp(["capability_id"], "Weather"),
            "id trailing newline": setp(["capability_id"], "weather.current.read\n"),
            "id too long": setp(["capability_id"], "a." + "b" * 119),
            "provider": setp(["provider_id"], "Example_Weather"),
            "adapter": setp(["adapter_version"], "1.0"),
            "empty display name": setp(["display_name"], ""),
            "long description": setp(["description"], "x" * 1001),
            "operation": setp(["operation"], "execute"),
            "write without confirmation": setp(["operation"], "write"),
            "approval": setp(["approval"], "none"),
            "enabled by default": setp(["enabled_by_default"], True),
            "auth type": setp(["auth", "type"], "oauth"),
            "secret ref": setp(["auth", "secret_ref"], "plain-secret"),
            "auth extra": lambda m: m["auth"].update(secret="x"),
            "no hosts": setp(["network", "allowed_https_hosts"], []),
            "eleven hosts": setp(["network", "allowed_https_hosts"], [f"h{i}.example.invalid" for i in range(11)]),
            "duplicate hosts": setp(["network", "allowed_https_hosts"], ["a.example.invalid", "a.example.invalid"]),
            "localhost": setp(["network", "allowed_https_hosts"], ["localhost"]),
            "dot local": setp(["network", "allowed_https_hosts"], ["hub.local"]),
            "ipv4": setp(["network", "allowed_https_hosts"], ["10.0.0.1"]),
            "internal suffix": setp(["network", "allowed_https_hosts"], ["api.corp.internal"]),
            "dash label": setp(["network", "allowed_https_hosts"], ["-api.example.invalid"]),
            "uppercase host": setp(["network", "allowed_https_hosts"], ["API.example.invalid"]),
            "redirects": setp(["network", "allow_redirects"], True),
            "timeout low": setp(["network", "timeout_ms"], 99),
            "timeout bool": setp(["network", "timeout_ms"], True),
            "timeout fraction": setp(["network", "timeout_ms"], 5000.5),
            "response bytes": setp(["network", "max_response_bytes"], 1048577),
            "classification": setp(["privacy", "data_classification"], "secret"),
            "transfer not bool": setp(["privacy", "external_transfer"], 1),
            "retention empty": setp(["privacy", "retention"], ""),
            "rpm": setp(["limits", "max_requests_per_minute"], 0),
            "concurrency": setp(["limits", "max_concurrency"], 101),
            "negative cost": setp(["limits", "max_cost_per_call_usd"], -0.01),
            "cost bool": setp(["limits", "max_cost_per_call_usd"], False),
            "attempts": setp(["retry", "max_attempts"], 6),
            "backoff": setp(["retry", "backoff_ms"], -1),
            "idempotent": setp(["retry", "idempotent"], "yes"),
            "input schema": setp(["input_schema"], []),
            "output schema": setp(["output_schema"], "object"),
        }
        for name, mutate in cases.items():
            with self.subTest(case=name):
                self.refuse(mutate)


class VerifyTests(unittest.TestCase):
    def fresh(self):
        return copy.deepcopy(FIXTURE)

    def refuse(self, snapshot, message, *, rehashed=True):
        with self.assertRaisesRegex(CatalogError, message):
            verify_snapshot(as_bytes(rehash(snapshot) if rehashed else snapshot))

    def test_rollback_fields(self):
        u = FIXTURE["source_id"]
        for bad in (None, "", "nope", u.upper(), "{" + u + "}"):
            with self.subTest(source_id=bad):
                s = self.fresh()
                s["source_id"] = bad
                self.refuse(s, "source_id")
        for bad in (True, 0, -1, 7.5, 7.0, "7"):
            with self.subTest(generation=bad):
                s = self.fresh()
                s["generation"] = bad
                self.refuse(s, "generation")
        for bad in ("2026-12-19T16:30:00", "2026-12-19T16:30:00+00:00", "2026-02-30T10:00:00Z", "2026-12-19T16:30:00.5Z"):
            with self.subTest(generated_at=bad):
                s = self.fresh()
                s["generated_at"] = bad
                self.refuse(s, "generated_at")

    def test_execution_must_be_exactly_none(self):
        for bad in ("NONE", "execute", None, False):
            with self.subTest(bad=bad):
                s = self.fresh()
                s["execution"] = bad
                self.refuse(s, "execution")
        s = self.fresh()
        del s["execution"]
        self.refuse(s, "exactly the keys")

    def test_hashes_and_bindings(self):
        s = self.fresh()
        s["generation"] = 2
        self.refuse(s, "snapshot_sha256 does not match", rehashed=False)
        s = self.fresh()
        s["capabilities"][1]["manifest"]["display_name"] = "Changed"
        self.refuse(s, "manifest_sha256 does not match")
        s = self.fresh()
        entry = s["capabilities"][1]
        entry["manifest"]["display_name"] = "Changed"
        entry["manifest_sha256"] = cat.sha256_of(entry["manifest"])
        self.refuse(s, "another manifest")
        s = self.fresh()
        s["capabilities"][1]["capability_id"] = "zzz.other.read"
        self.refuse(s, "manifest.capability_id")

    def test_entry_rules(self):
        for key, value, message in (("lifecycle_status", "revoked", "lifecycle_status"),):
            s = self.fresh()
            s["capabilities"][0][key] = value
            self.refuse(s, message)
        for key, value, message in (("decision", "rejected", "decision"), ("review_id", True, "review_id"),
                                    ("reviewer", " ", "reviewer")):
            with self.subTest(key=key):
                s = self.fresh()
                s["capabilities"][0]["review"][key] = value
                self.refuse(s, message)
        s = self.fresh()
        s["capabilities"].reverse()
        self.refuse(s, "unique and sorted")
        s = self.fresh()
        s["capabilities"][1] = copy.deepcopy(s["capabilities"][0])
        self.refuse(s, "unique and sorted")

    def test_snapshot_with_an_invalid_schema_is_refused_even_with_recomputed_hashes(self):
        s = self.fresh()
        entry = s["capabilities"][1]
        entry["manifest"]["input_schema"] = {"type": "not-a-valid-json-schema-type"}
        entry["manifest_sha256"] = entry["review"]["manifest_sha256"] = cat.sha256_of(entry["manifest"])
        self.refuse(s, "not a JSON Schema type")

    def test_generation_must_fit_a_sqlite_integer(self):
        s = self.fresh()
        s["generation"] = 2**63
        self.refuse(s, "generation")
        s = self.fresh()
        s["generation"] = 2**63 - 1
        verify_snapshot(as_bytes(rehash(s)))

    def test_the_projection_contract_is_enforced_at_import(self):
        # #2648 review P2.2a: the worker refuses what the backend and desktop
        # would refuse, so an imported catalog can always be shown.
        cases = {
            "reviewed_at as ordinary text": ("review", "occurred_at", "ordinary text"),
            "impossible reviewed_at": ("review", "occurred_at", "2026-99-99T99:99:99Z"),
            "reviewed_at on 30 February": ("review", "occurred_at", "2026-02-30T10:00:00.000Z"),
            "reviewed_at with an offset": ("review", "occurred_at", "2026-12-19T16:28:33+00:00"),
            "display_name only a bidi override": ("manifest", "display_name", "\u202e"),
            "description only a control character": ("manifest", "description", "\u0007"),
            "reviewer only a tag character": ("review", "reviewer", "\U000e0001"),
            "reviewer blank once cleaned": ("review", "reviewer", " \u202e "),
        }
        for name, (where, key, value) in cases.items():
            with self.subTest(name):
                s = self.fresh()
                entry = s["capabilities"][1]
                entry[where][key] = value
                entry["manifest_sha256"] = entry["review"]["manifest_sha256"] = cat.sha256_of(entry["manifest"])
                self.refuse(s, "occurred_at must be a UTC time" if key == "occurred_at" else f"{key} has no valid display text")

    def test_display_text_follows_one_rule_after_cleaning(self):
        # #2648 P2.2a (round 3): the text checked at import is exactly the text
        # shown; no truncation afterwards, and the same rule as Go and Kotlin.
        refused = {
            "reviewer of 100 spaces then x": " " * 100 + "x",
            "reviewer only separators": "\u00a0\u2003 ",
            "reviewer with a line separator": "anders\u2028x",
            "reviewer over 100 once cleaned": "x" * 101,
        }
        for name, value in refused.items():
            with self.subTest(name):
                s = self.fresh()
                entry = s["capabilities"][1]
                entry["review"]["reviewer"] = value
                entry["manifest_sha256"] = entry["review"]["manifest_sha256"] = cat.sha256_of(entry["manifest"])
                self.refuse(s, "reviewer has no valid display text")
        s = self.fresh()
        s["capabilities"][1]["manifest"]["description"] = "Vejr\u2029nu"
        entry = s["capabilities"][1]
        entry["manifest_sha256"] = entry["review"]["manifest_sha256"] = cat.sha256_of(entry["manifest"])
        self.refuse(s, "description has no valid display text")
        accepted = ("x" + " " * 99, "\u00a0anders\u00a0", "a\u202e" + "b" * 99)  # last: 100 once cleaned
        for value in accepted:
            with self.subTest(accepted=value):
                s = self.fresh()
                entry = s["capabilities"][1]
                entry["review"]["reviewer"] = value
                entry["manifest_sha256"] = entry["review"]["manifest_sha256"] = cat.sha256_of(entry["manifest"])
                verify_snapshot(as_bytes(rehash(s)))

    def test_times_use_ascii_digits_and_real_dates(self):
        # #2648 P2.2b: one ASCII format, years 0001-9999, real dates and times.
        refused = ["2026-12-19T16:28:33.\u0661Z", "\uff12\uff10\uff12\uff16-12-19T16:28:33Z", "0000-01-01T00:00:00.000Z",
                   "2026-02-29T00:00:00.000Z", "2026-12-19T24:00:00.000Z", "2026-12-19T16:60:00.000Z",
                   "2026-12-19T16:28:60.000Z", "2026-12-19T16:28:33.1234567Z", "2026-12-19T16:28:33.Z"]
        for value in refused:
            with self.subTest(reviewed_at=value):
                s = self.fresh()
                entry = s["capabilities"][1]
                entry["review"]["occurred_at"] = value
                entry["manifest_sha256"] = entry["review"]["manifest_sha256"] = cat.sha256_of(entry["manifest"])
                self.refuse(s, "occurred_at must be a UTC time")
        for value in ("0001-01-01T00:00:00Z", "9999-12-31T23:59:59.999999Z", "2028-02-29T12:00:00.5Z"):
            with self.subTest(accepted=value):
                s = self.fresh()
                entry = s["capabilities"][1]
                entry["review"]["occurred_at"] = value
                entry["manifest_sha256"] = entry["review"]["manifest_sha256"] = cat.sha256_of(entry["manifest"])
                verify_snapshot(as_bytes(rehash(s)))
        for value in ("\uff12\uff10\uff12\uff16-12-19T16:30:00Z", "0000-12-19T16:30:00Z", "2026-02-29T16:30:00Z"):
            with self.subTest(generated_at=value):
                s = self.fresh()
                s["generated_at"] = value
                self.refuse(s, "generated_at")

    def test_strict_json(self):
        data = FIXTURE_BYTES
        self.assertTrue(data.startswith(b'{"capabilities"'))
        with self.assertRaisesRegex(CatalogError, "Duplicate JSON key"):
            verify_snapshot(b'{"execution":"none",' + data[1:])
        target = b'"generation":1'
        self.assertIn(target, data)
        for token in (b"NaN", b"Infinity", b"-Infinity", b"1e400", b"-1e400"):
            with self.subTest(token=token), self.assertRaisesRegex(CatalogError, "Non-finite"):
                verify_snapshot(data.replace(target, b'"generation":' + token))

    def test_canonical_refuses_non_finite_numbers(self):
        for bad in (float("nan"), float("inf"), float("-inf")):
            with self.subTest(bad=bad), self.assertRaisesRegex(CatalogError, "Non-finite"):
                cat.canonical({"x": bad})
        self.assertEqual(cat.canonical({"b": 0.25, "a": "æ"}), '{"a":"æ","b":0.25}'.encode("utf-8"))

    def test_size_and_count_limits(self):
        with self.assertRaisesRegex(CatalogError, "too large"):
            verify_snapshot(b" " * (cat.MAX_SNAPSHOT_BYTES + 1))
        with mock.patch.object(cat, "MAX_CAPABILITIES", 1), self.assertRaisesRegex(CatalogError, "too many"):
            verify_snapshot(FIXTURE_BYTES)


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = str(Path(self.tmp.name) / "catalog.db")
        self.store = CatalogStore(self.path)

    def state(self):
        with closing(sqlite3.connect(self.path)) as db:
            row = db.execute("SELECT source_id, generation, snapshot_sha256 FROM catalog_state").fetchone()
            marks = dict(db.execute("SELECT source_id, high_water FROM source_marks").fetchall())
            events = [r[0] for r in db.execute("SELECT action FROM catalog_events ORDER BY event_id")]
        return row, marks, events

    # positive paths
    def test_first_import(self):
        result = self.store.import_snapshot(FIXTURE_BYTES)
        self.assertEqual(result["result"], "imported")
        row, marks, events = self.state()
        self.assertEqual(row[:2], (FIXTURE["source_id"], 1))
        self.assertEqual(marks, {FIXTURE["source_id"]: 1})
        self.assertEqual(events, ["imported"])

    def test_idempotent_reimport_changes_nothing(self):
        self.store.import_snapshot(FIXTURE_BYTES)
        before = self.state()
        self.assertEqual(self.store.import_snapshot(FIXTURE_BYTES)["result"], "unchanged")
        self.assertEqual(self.state(), before)

    def test_higher_generation_and_a_gap(self):
        self.store.import_snapshot(FIXTURE_BYTES)
        self.store.import_snapshot(variant(generation=4, drop_first=True))
        row, marks, _ = self.state()
        self.assertEqual(row[1], 4)
        self.assertEqual(marks[FIXTURE["source_id"]], 4)

    def test_source_switch_after_reset(self):
        self.store.import_snapshot(FIXTURE_BYTES)
        self.store.reset("moved Nexus to a new database")
        self.store.import_snapshot(variant(source_id=OTHER_SOURCE))
        row, marks, events = self.state()
        self.assertEqual(row[0], OTHER_SOURCE)
        self.assertEqual(marks, {FIXTURE["source_id"]: 1, OTHER_SOURCE: 1})
        self.assertEqual(events, ["imported", "reset", "imported"])

    # refusals (invariant 6)
    def test_lower_generation_is_refused(self):
        self.store.import_snapshot(variant(generation=3))
        before = self.state()
        with self.assertRaisesRegex(CatalogError, "older"):
            self.store.import_snapshot(variant(generation=2))
        self.assertEqual(self.state(), before)

    def test_same_generation_with_another_hash_is_refused(self):
        self.store.import_snapshot(FIXTURE_BYTES)
        with self.assertRaisesRegex(CatalogError, "Same generation"):
            self.store.import_snapshot(variant(generation=1, drop_first=True))

    def test_new_source_without_reset_is_refused(self):
        self.store.import_snapshot(FIXTURE_BYTES)
        with self.assertRaisesRegex(CatalogError, "another source"):
            self.store.import_snapshot(variant(source_id=OTHER_SOURCE))

    def test_former_source_must_exceed_its_kept_mark(self):
        self.store.import_snapshot(variant(generation=5))
        self.store.reset("switching")
        for generation in (1, 5):
            with self.subTest(generation=generation), self.assertRaisesRegex(CatalogError, "not newer"):
                self.store.import_snapshot(variant(generation=generation))
        self.assertEqual(self.store.import_snapshot(variant(generation=6))["result"], "imported")

    def test_reset_needs_a_reason_and_keeps_marks(self):
        self.store.import_snapshot(FIXTURE_BYTES)
        with self.assertRaises(CatalogError):
            self.store.reset("  ")
        self.store.reset("operator reset")
        row, marks, events = self.state()
        self.assertIsNone(row)
        self.assertEqual(marks, {FIXTURE["source_id"]: 1})
        self.assertEqual(events, ["imported", "reset"])

    def test_invalid_snapshot_leaves_state_unchanged(self):
        self.store.import_snapshot(FIXTURE_BYTES)
        before = self.state()
        with self.assertRaises(CatalogError):
            self.store.import_snapshot(FIXTURE_BYTES.replace(b'"execution":"none"', b'"execution":"run"'))
        self.assertEqual(self.state(), before)

    # invariant 7
    def test_failure_between_write_steps_keeps_the_complete_old_state(self):
        self.store.import_snapshot(FIXTURE_BYTES)
        before = self.state()
        real_connect = self.store._connect

        class FailingConnection:
            """Delegates to sqlite, but fails the N-th write inside the transaction."""
            def __init__(self, inner, fail_at):
                self.inner, self.fail_at, self.writes = inner, fail_at, 0

            def execute(self, sql, *args):
                if sql.lstrip().upper().startswith(("INSERT", "DELETE", "UPDATE")):
                    self.writes += 1
                    if self.writes == self.fail_at:
                        raise sqlite3.OperationalError("injected failure")
                return self.inner.execute(sql, *args)

            def close(self):
                self.inner.close()

        for fail_at in (1, 2, 3, 4):
            with self.subTest(fail_at=fail_at):
                with mock.patch.object(self.store, "_connect", lambda f=fail_at: FailingConnection(real_connect(), f)):
                    with self.assertRaises(sqlite3.OperationalError):
                        self.store.import_snapshot(variant(generation=2))
                self.assertEqual(self.state(), before)

    def test_state_survives_a_restart(self):
        self.store.import_snapshot(variant(generation=3))
        reopened = CatalogStore(self.path)
        with self.assertRaisesRegex(CatalogError, "older"):
            reopened.import_snapshot(variant(generation=2))

    def test_durability_settings(self):
        connection = self.store._connect()
        try:
            self.assertEqual(connection.execute("PRAGMA synchronous").fetchone()[0], 2)  # FULL
            self.assertEqual(connection.execute("PRAGMA journal_mode").fetchone()[0], "delete")
        finally:
            connection.close()

    def test_concurrent_imports_cannot_regress_the_generation(self):
        payloads = [variant(generation=g) for g in (2, 3, 4, 5, 6, 7)]
        barrier = threading.Barrier(len(payloads))
        outcomes = []

        def run(data):
            barrier.wait()
            try:
                outcomes.append(CatalogStore(self.path, busy_timeout=10).import_snapshot(data)["generation"])
            except CatalogError:
                outcomes.append("refused")

        threads = [threading.Thread(target=run, args=(p,)) for p in payloads]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        row, marks, _ = self.state()
        self.assertEqual(row[1], 7)
        self.assertEqual(marks[FIXTURE["source_id"]], 7)
        imported = [o for o in outcomes if o != "refused"]
        self.assertEqual(imported, sorted(imported))  # each accepted import was newer than the last

    def test_a_second_import_waits_for_the_first_inside_its_transaction(self):
        # Review N4: pause the first import after it has read the state and before
        # it writes. The second import (an older generation) must wait at BEGIN
        # IMMEDIATE, then see the first import's result and be refused.
        paused, release, second_attempt = threading.Event(), threading.Event(), threading.Event()
        # Review N6: both stores are created (their constructors' own write
        # transactions done) before the first import starts.
        first_store = CatalogStore(self.path, busy_timeout=10)
        second_store = CatalogStore(self.path, busy_timeout=10)
        real_connect = first_store._connect
        second_connect = second_store._connect

        def signalling_connect():
            connection = second_connect()
            second_attempt.set()  # the next call is BEGIN IMMEDIATE in import_snapshot
            return connection

        class PausingConnection:
            def __init__(self, inner):
                self.inner = inner

            def execute(self, sql, *args):
                result = self.inner.execute(sql, *args)
                if sql.startswith("SELECT high_water"):
                    paused.set()
                    release.wait(10)
                return result

            def close(self):
                self.inner.close()

        outcome = {}

        def first():
            with mock.patch.object(first_store, "_connect", lambda: PausingConnection(real_connect())):
                outcome["first"] = first_store.import_snapshot(variant(generation=3))["generation"]

        def second():
            try:
                with mock.patch.object(second_store, "_connect", signalling_connect):
                    second_store.import_snapshot(variant(generation=2))
                outcome["second"] = "imported"
            except CatalogError as exc:
                outcome["second"] = str(exc)

        t1 = threading.Thread(target=first)
        t1.start()
        self.assertTrue(paused.wait(10))
        t2 = threading.Thread(target=second)
        t2.start()
        self.assertTrue(second_attempt.wait(10), "the second import must reach its transaction")
        t2.join(0.3)
        self.assertTrue(t2.is_alive(), "the second import must wait at BEGIN IMMEDIATE while the first holds the lock")
        self.assertNotIn("second", outcome)
        release.set()
        t1.join(10)
        t2.join(10)
        self.assertEqual(outcome["first"], 3)
        self.assertIn("older", outcome["second"])
        self.assertEqual(self.state()[0][1], 3)

    def test_busy_database_is_refused_cleanly(self):
        with closing(sqlite3.connect(self.path, isolation_level=None)) as holder:
            holder.execute("BEGIN IMMEDIATE")
            with self.assertRaisesRegex(CatalogError, "busy"):
                busy = CatalogStore.__new__(CatalogStore)
                busy.path, busy.busy_timeout = self.path, 0.05
                busy.import_snapshot(FIXTURE_BYTES)
            holder.execute("ROLLBACK")
        self.assertIsNone(self.state()[0])


class SurrogateTests(unittest.TestCase):
    # X-A05c N15: a JSON \\u escape can carry an unpaired surrogate past strict UTF-8.
    def test_escaped_lone_surrogates_are_a_catalog_error(self):
        raw = FIXTURE_BYTES
        for target in (b'"anders"', b'"weather.current.read"'):
            for escape in (b"\\ud800", b"\\udfff", b"x\\udc00"):
                with self.subTest(target=target, escape=escape):
                    i = raw.find(target)
                    self.assertGreater(i, 0)
                    bad = raw[:i] + target[:-1] + escape + b'"' + raw[i + len(target):]
                    with self.assertRaises(CatalogError):
                        verify_snapshot(bad)
        # A key may carry one too.
        with self.assertRaises(CatalogError):
            verify_snapshot(raw.replace(b'"format"', b'"format\\ud800"', 1))
        # A valid escaped pair is one character and passes the surrogate check.
        self.assertEqual(json.loads('"\\ud83d\\ude00"'), "\U0001F600")
        cat._check_finite("\U0001F600")

    def test_the_display_rule_refuses_an_unpaired_surrogate(self):
        self.assertFalse(cat.valid_display_text("anders\ud800", 100))
        self.assertTrue(cat.valid_display_text("anders\U0001F600", 100))

    def test_a_lone_surrogate_in_an_allowed_key_is_a_catalog_error(self):
        # X-A05c review P2.2: a key the structure allows (an input_schema property
        # name), so only the recursive key check stands between it and a
        # UnicodeEncodeError at hashing time.
        snapshot = copy.deepcopy(FIXTURE)
        props = snapshot["capabilities"][1]["manifest"]["input_schema"]["properties"]
        props["loc\ud800ation"] = props.pop("location")
        data = json.dumps(snapshot, ensure_ascii=True).encode("ascii")  # \ud800 as an escape
        self.assertIn(b"\\ud800", data)
        with self.assertRaisesRegex(CatalogError, "Unpaired surrogate"):
            verify_snapshot(data)

    def test_a_lone_surrogate_in_a_reset_reason_is_a_catalog_error(self):
        # X-A05c review N22: the operator's reset reason is stored text too.
        with tempfile.TemporaryDirectory() as tmp:
            store = CatalogStore(str(Path(tmp) / "c.db"))
            store.import_snapshot(FIXTURE_BYTES)
            with self.assertRaises(CatalogError):
                store.reset("test\ud800")
            self.assertEqual(build_control_center_nexus_catalog(str(Path(tmp) / "c.db"))["state"], "imported")


class TimeSeamTests(unittest.TestCase):
    # X-A05c N16: the now= test seam goes through the same validator as stored times.
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = str(Path(self.tmp.name) / "catalog.db")

    def test_invalid_now_is_refused_and_nothing_is_written(self):
        for bad in ("", "2026-12-19", "2026-02-30T00:00:00Z", "0000-01-01T00:00:00Z", "2026-12-19T17:00:00+00:00",
                    "2026-12-19T17:00:00.5Z", "٢٠٢٦-12-19T17:00:00Z", 1734627600):
            with self.subTest(bad=bad):
                store = CatalogStore(self.path)
                with self.assertRaises(CatalogError):
                    store.import_snapshot(FIXTURE_BYTES, now=bad)
                self.assertEqual(build_control_center_nexus_catalog(self.path)["state"], "empty")
                store.import_snapshot(FIXTURE_BYTES, now="2026-12-19T17:00:00Z")
                with self.assertRaises(CatalogError):
                    store.reset("test", now=bad)
                self.assertEqual(build_control_center_nexus_catalog(self.path)["state"], "imported")
                store.reset("test", now="2026-12-19T18:00:00Z")
                with closing(sqlite3.connect(self.path)) as db:
                    db.execute("DELETE FROM source_marks")
                    db.commit()

    def test_default_now_is_a_valid_stamp(self):
        self.assertTrue(cat.valid_utc_stamp(cat._utc_now()))
        CatalogStore(self.path).import_snapshot(FIXTURE_BYTES)
        self.assertTrue(cat.valid_utc_stamp(build_control_center_nexus_catalog(self.path)["imported_at"]))


class SizeContractTests(unittest.TestCase):
    """#2648 P2.2c: one size contract along the chain."""

    def test_a_near_limit_catalog_imports_and_its_projection_fits(self):
        snapshot = near_limit_snapshot()
        data = as_bytes(snapshot)
        self.assertLessEqual(len(data), cat.MAX_SNAPSHOT_BYTES)
        with tempfile.TemporaryDirectory() as tmp:
            path = str(Path(tmp) / "c.db")
            CatalogStore(path).import_snapshot(data)
            projection = build_control_center_nexus_catalog(path)
        self.assertEqual(projection["total"], 500)
        size = cat.compact_json_bytes(projection)
        self.assertGreater(size, 2 * 1024 * 1024)  # genuinely large
        self.assertLessEqual(size, cat.largest_projection_bytes(snapshot))
        self.assertLessEqual(cat.largest_projection_bytes(snapshot), cat.MAX_PROJECTION_BYTES)

    def test_the_near_limit_chain_fixture_is_what_the_worker_route_sends(self):
        # X-A05c N19 (review P2.3): one near-maximum, multibyte projection travels
        # worker -> Go -> desktop. This is the worker's end: the exact bytes of the
        # real HTTP response of GET /control-center/nexus-catalog (router, FastAPI
        # serialization), with only the clock fixed. The Go test relays these bytes
        # and pins its own output in nexus_catalog_backend_v1_near_limit.json.gz; the
        # desktop test parses that output and compares it with this file.
        # Set KALIV_REGENERATE_NEXUS_FIXTURES=1 to rewrite.
        snapshot = near_limit_snapshot()
        data = as_bytes(snapshot)
        self.assertGreater(len(data), cat.MAX_SNAPSHOT_BYTES - 256 * 1024)  # the snapshot is near its own limit
        self.assertEqual(len(data), 4_033_374)  # the size docs/NEXUS_CAPABILITY_CATALOG.md states (review N23)
        with tempfile.TemporaryDirectory() as tmp:
            path = str(Path(tmp) / "c.db")
            CatalogStore(path).import_snapshot(data, now="2026-12-19T17:00:00Z")
            generated = datetime(2026, 12, 19, 16, 30, tzinfo=timezone.utc).timestamp()
            provider = lambda: build_control_center_nexus_catalog(path, clock=lambda: generated + 90)  # noqa: E731
            app = FastAPI()
            app.include_router(build_control_center_router(nexus_catalog_provider=provider))
            response = TestClient(app).get("/control-center/nexus-catalog")
            projection = provider()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["content-type"], "application/json")
        body = response.content
        self.assertEqual(json.loads(body), projection)
        self.assertEqual(len(body), cat.compact_json_bytes(projection))
        self.assertGreater(len(body), 3 * 1024 * 1024)  # 3.47 MiB: near the 4 MiB transport limit
        self.assertLessEqual(len(body), cat.MAX_PROJECTION_BYTES)
        self.assertGreater(len(body) - len(body.decode("utf-8")), 1536 * 1024)  # 1.7 MiB of the size is 4-byte text
        fixture = ROOT / "tests" / "fixtures" / "nexus_catalog_projection_v1_near_limit.json.gz"
        if os.environ.get("KALIV_REGENERATE_NEXUS_FIXTURES") == "1":
            fixture.write_bytes(gzip.compress(body, compresslevel=9, mtime=0))
        self.assertEqual(gzip.decompress(fixture.read_bytes()), body)

    def test_a_projection_over_the_limit_is_refused_at_import(self):
        snapshot = near_limit_snapshot(count=50)
        size = cat.largest_projection_bytes(snapshot)
        with mock.patch.object(cat, "MAX_PROJECTION_BYTES", size):
            verify_snapshot(as_bytes(snapshot))
        with mock.patch.object(cat, "MAX_PROJECTION_BYTES", size - 1), \
                self.assertRaisesRegex(CatalogError, "Control Center size limit"):
            verify_snapshot(as_bytes(snapshot))


class ProjectionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = str(Path(self.tmp.name) / "catalog.db")

    def test_missing_database_is_not_created(self):
        projection = build_control_center_nexus_catalog(self.path)
        self.assertEqual(projection["state"], "empty")
        self.assertEqual(projection["capabilities"], [])
        self.assertFalse(os.path.exists(self.path))

    def test_imported_projection_is_display_data_only(self):
        CatalogStore(self.path).import_snapshot(FIXTURE_BYTES, now="2026-12-19T17:00:00Z")
        generated = datetime(2026, 12, 19, 16, 30, tzinfo=timezone.utc).timestamp()
        p = build_control_center_nexus_catalog(self.path, clock=lambda: generated + 90)
        self.assertEqual((p["state"], p["execution"], p["signed"], p["production_activation"]),
                         ("imported", "none", False, False))
        self.assertEqual((p["generation"], p["age_seconds"], p["total"], p["imported_at"]),
                         (1, 90, 2, "2026-12-19T17:00:00Z"))
        calendar = p["capabilities"][0]
        self.assertEqual(calendar["operation"], "write")
        self.assertFalse(calendar["active"])
        self.assertEqual(calendar["reviewer"], "anders")
        self.assertNotIn("\u202e", calendar["description"])  # bidi override removed
        for entry in p["capabilities"]:
            self.assertNotIn("secret_ref", json.dumps(entry))
            self.assertNotIn("input_schema", entry)

    def test_reset_shows_empty(self):
        store = CatalogStore(self.path)
        store.import_snapshot(FIXTURE_BYTES)
        store.reset("test")
        self.assertEqual(build_control_center_nexus_catalog(self.path)["state"], "empty")

    def test_tampered_stored_copy_is_not_shown(self):
        CatalogStore(self.path).import_snapshot(FIXTURE_BYTES)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("UPDATE catalog_state SET snapshot_json=replace(snapshot_json, 'Current weather', 'Tampered')")
        p = build_control_center_nexus_catalog(self.path)
        self.assertEqual((p["state"], p["reason"], p["capabilities"]), ("unavailable", "stored_snapshot_invalid", []))

    def test_older_valid_snapshot_put_back_is_not_shown(self):
        # Review P2.2: generation 1 lists both capabilities; generation 2 drops one
        # (revoked in Nexus). Putting the internally valid generation 1 back into
        # snapshot_json must not bring the revoked one back.
        store = CatalogStore(self.path)
        store.import_snapshot(FIXTURE_BYTES)
        store.import_snapshot(variant(generation=2, drop_first=True))
        self.assertEqual(build_control_center_nexus_catalog(self.path)["total"], 1)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("UPDATE catalog_state SET snapshot_json=?", (FIXTURE_BYTES.decode("utf-8"),))
        p = build_control_center_nexus_catalog(self.path)
        self.assertEqual((p["state"], p["reason"], p["capabilities"]), ("unavailable", "stored_state_inconsistent", []))

    def test_state_that_disagrees_with_the_high_water_mark_is_not_shown(self):
        store = CatalogStore(self.path)
        store.import_snapshot(FIXTURE_BYTES)
        store.import_snapshot(variant(generation=2, drop_first=True))
        with closing(sqlite3.connect(self.path)) as db, db:
            # State and snapshot rolled back together, but the mark still says 2.
            db.execute("UPDATE catalog_state SET snapshot_json=?, generation=1, snapshot_sha256=?",
                       (FIXTURE_BYTES.decode("utf-8"), FIXTURE["snapshot_sha256"]))
        self.assertEqual(build_control_center_nexus_catalog(self.path)["reason"], "stored_state_inconsistent")

    def test_a_generation_mismatch_alone_hides_the_catalog(self):
        # #2648 review N7: snapshot 1 stays, while state.generation and the mark
        # both say 2. Source, hash and generated_at still match, and mark ==
        # state.generation, so only the generation comparison can catch it.
        CatalogStore(self.path).import_snapshot(FIXTURE_BYTES)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("UPDATE catalog_state SET generation=2")
            db.execute("UPDATE source_marks SET high_water=2")
        p = build_control_center_nexus_catalog(self.path)
        self.assertEqual((p["state"], p["reason"], p["capabilities"]), ("unavailable", "stored_state_inconsistent", []))

    def test_a_corrupted_import_time_fails_closed(self):
        # X-A05c N16: the stored imported_at passes the same UTC validator as at import.
        for bad in ("", "2026-12-19 17:00:00Z", "2026-02-30T00:00:00Z", "0000-01-01T00:00:00Z",
                    "2026-12-19T17:00:00", "２０２６-12-19T17:00:00Z", "2026-12-19T24:00:00Z", "x"):
            with self.subTest(bad=bad):
                if os.path.exists(self.path):
                    os.remove(self.path)
                CatalogStore(self.path).import_snapshot(FIXTURE_BYTES, now="2026-12-19T17:00:00Z")
                with closing(sqlite3.connect(self.path)) as db, db:
                    db.execute("UPDATE catalog_state SET imported_at=?", (bad,))
                p = build_control_center_nexus_catalog(self.path)
                self.assertEqual((p["state"], p["reason"], p["capabilities"], p["imported_at"]),
                                 ("unavailable", "stored_state_inconsistent", [], None))

    def test_the_shared_projection_fixture_is_what_the_worker_produces(self):
        # #2648 review N9: Go and desktop tests read this file; keep it honest.
        CatalogStore(self.path).import_snapshot(FIXTURE_BYTES, now="2026-12-19T17:00:00Z")
        generated = datetime(2026, 12, 19, 16, 30, tzinfo=timezone.utc).timestamp()
        produced = build_control_center_nexus_catalog(self.path, clock=lambda: generated + 90)
        shared = json.loads((ROOT / "tests" / "fixtures" / "nexus_catalog_projection_v1.json").read_text(encoding="utf-8"))
        self.assertEqual(produced, shared)

    def test_the_shared_edge_fixture_is_what_the_worker_produces(self):
        # #2648 review P2.2a: Go and desktop must accept this worker-produced projection.
        CatalogStore(self.path).import_snapshot(edge_snapshot_bytes(), now="2026-12-19T17:00:00Z")
        generated = datetime(2026, 12, 19, 16, 30, tzinfo=timezone.utc).timestamp()
        produced = build_control_center_nexus_catalog(self.path, clock=lambda: generated + 90)
        shared = json.loads((ROOT / "tests" / "fixtures" / "nexus_catalog_projection_v1_edge.json").read_text(encoding="utf-8"))
        self.assertEqual(produced, shared)
        first = produced["capabilities"][0]
        self.assertEqual((first["display_name"], first["description"], first["reviewer"]),
                         (" Kalender  opret ", "Opretter a en aftale.", "anders "))

    def test_a_missing_mark_alone_hides_the_catalog(self):
        # Review N7: a fresh, otherwise consistent database; only the mark is gone.
        CatalogStore(self.path).import_snapshot(FIXTURE_BYTES)
        self.assertEqual(build_control_center_nexus_catalog(self.path)["state"], "imported")
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("DELETE FROM source_marks")
        self.assertEqual(build_control_center_nexus_catalog(self.path)["reason"], "stored_state_inconsistent")

    def test_state_metadata_must_match_the_stored_snapshot(self):
        CatalogStore(self.path).import_snapshot(FIXTURE_BYTES)
        # Review N7: each case changes exactly one binding; the mark stays found and
        # equal to the generation, so only the named comparison can hide the catalog.
        for column, value in (("source_id", OTHER_SOURCE), ("snapshot_sha256", "0" * 64), ("generated_at", "2026-12-19T00:00:00Z")):
            with self.subTest(column=column):
                tmp_path = str(Path(self.tmp.name) / f"{column}.db")
                CatalogStore(tmp_path).import_snapshot(FIXTURE_BYTES)
                with closing(sqlite3.connect(tmp_path)) as db, db:
                    db.execute(f"UPDATE catalog_state SET {column}=?", (value,))
                    if column == "source_id":
                        db.execute("UPDATE source_marks SET source_id=?", (value,))
                    row = db.execute("SELECT s.generation, m.high_water FROM catalog_state s "
                                     "JOIN source_marks m ON m.source_id = s.source_id").fetchone()
                    self.assertEqual(row, (1, 1))  # the mark is still found and still matches
                self.assertEqual(build_control_center_nexus_catalog(tmp_path)["reason"], "stored_state_inconsistent")

    def test_projection_never_writes(self):
        CatalogStore(self.path).import_snapshot(FIXTURE_BYTES)
        before = Path(self.path).read_bytes()
        build_control_center_nexus_catalog(self.path)
        self.assertEqual(Path(self.path).read_bytes(), before)


class RouteTests(unittest.TestCase):
    def client(self, provider):
        app = FastAPI()
        app.include_router(build_control_center_router(nexus_catalog_provider=provider))
        return TestClient(app)

    def test_route_returns_the_projection(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = str(Path(tmp.name) / "catalog.db")
        CatalogStore(path).import_snapshot(FIXTURE_BYTES)
        body = self.client(lambda: build_control_center_nexus_catalog(path)).get("/control-center/nexus-catalog").json()
        self.assertEqual((body["state"], body["total"]), ("imported", 2))

    def test_provider_failure_fails_closed(self):
        def boom():
            raise RuntimeError("secret detail")
        for provider in (boom, lambda: {"schema": "other"}, lambda: ["not", "a", "mapping"]):
            with self.subTest(provider=provider):
                body = self.client(provider).get("/control-center/nexus-catalog").json()
                self.assertEqual((body["state"], body["capabilities"]), ("unavailable", []))
                self.assertNotIn("secret detail", json.dumps(body))

    def test_route_is_loopback_only(self):
        app = FastAPI()
        app.include_router(build_control_center_router(
            nexus_catalog_provider=lambda: build_control_center_nexus_catalog("/nonexistent"),
            loopback_allowed=lambda request: False))
        self.assertEqual(TestClient(app).get("/control-center/nexus-catalog").status_code, 403)


class CliTests(unittest.TestCase):
    def run_cli(self, argv):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = cat.main(argv)
        return code, out.getvalue(), err.getvalue()

    def test_store_errors_are_refused_without_a_traceback(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        snap = Path(tmp.name) / "s.json"
        snap.write_bytes(FIXTURE_BYTES)
        code, _, err = self.run_cli(["--db", tmp.name, "import", str(snap)])  # a directory, not a database
        self.assertEqual(code, 1)
        self.assertIn("REFUSED: catalog store error", err)

    def test_import_show_reset(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        db, snap = str(Path(tmp.name) / "c.db"), Path(tmp.name) / "s.json"
        snap.write_bytes(FIXTURE_BYTES)
        self.assertEqual(self.run_cli(["--db", db, "import", str(snap)])[0], 0)
        code, out, _ = self.run_cli(["--db", db, "show"])
        self.assertEqual((code, json.loads(out)["total"]), (0, 2))
        snap.write_bytes(variant(generation=1, drop_first=True))
        code, _, err = self.run_cli(["--db", db, "import", str(snap)])
        self.assertEqual(code, 1)
        self.assertIn("REFUSED", err)
        self.assertEqual(self.run_cli(["--db", db, "reset", "--reason", "test"])[0], 0)


class IsolationTests(unittest.TestCase):
    """The catalog never becomes a tool or model input."""

    def test_catalog_module_imports_no_tool_model_or_network_code(self):
        tree = ast.parse((ROOT / "worker" / "app" / "nexus_capability_catalog.py").read_text(encoding="utf-8"))
        absolute, relative = set(), set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                absolute |= {alias.name.split(".")[0] for alias in node.names}
            elif isinstance(node, ast.ImportFrom) and node.level == 0:
                absolute.add(node.module.split(".")[0])
            elif isinstance(node, ast.ImportFrom):
                relative |= {f"{node.module or ''}:{alias.name}" for alias in node.names}
        self.assertEqual(absolute & {"httpx", "socket", "urllib", "requests", "subprocess", "fastapi"}, set())
        self.assertEqual(relative, {":paths"})  # nothing from tools, models, RAG or memory

    def test_only_the_control_center_router_uses_the_catalog(self):
        users = []
        for path in (ROOT / "worker" / "app").rglob("*.py"):
            if path.name == "nexus_capability_catalog.py":
                continue
            if "nexus_capability_catalog" in path.read_text(encoding="utf-8"):
                users.append(path.relative_to(ROOT).as_posix())
        self.assertEqual(users, ["worker/app/control_center_api.py"])


if __name__ == "__main__":
    result = unittest.main(exit=False, verbosity=1).result
    print(f"===== NEXUS CAPABILITY CATALOG: {result.testsRun} tests, "
          f"{len(result.failures) + len(result.errors)} failed =====")
    sys.exit(0 if result.wasSuccessful() else 1)
