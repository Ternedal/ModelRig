#!/usr/bin/env python3
"""Development evidence for X-A05b1 review P2.1 / N8. NOT a worker dependency.

Checks that the worker's fail-closed JSON Schema subset validator
(app.nexus_capability_catalog._check_subschema) never accepts a schema that
KalivNexus refuses with jsonschema's Draft202012Validator.check_schema.

Run from the repository root in an environment that has jsonschema (tested with
jsonschema 4.26.0), for example a KalivNexus venv:

    python tools/nexus_schema_subset_differential.py [--count 200000] [--seed 1219]

Exit 0: no schema was accepted by ModelRig and refused by Nexus. Exit 1: at
least one was (printed). The seed is fixed so a run can be repeated exactly.
"""
from __future__ import annotations

import argparse
import json
import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "worker"))

from app import nexus_capability_catalog as cat  # noqa: E402

EXTRA_KEYS = ["$ref", "pattern", "oneOf", "$schema", "patternProperties", "not"]
VALUES = [None, True, False, 0, -1, 1, 2.5, -0.5, 1.0, "string", "object", "integer", "", "abc(", ["string"],
          ["string", "string"], [], ["object", "null"], {"type": "string"}, {"type": "bogus"}, {}, [1, 2],
          {"a": {"type": "number"}}, {"a": {"type": 5}}, ["a", "b"], ["a", "a"], [1], "#/defs/x", "^a+$", "http://x"]


def random_schema(rng: random.Random, keys: list[str], depth: int = 0):
    if depth > 3 or rng.random() < 0.15:
        return rng.choice([True, False, {}])
    schema = {}
    for _ in range(rng.randint(0, 4)):
        key = rng.choice(keys)
        if key == "properties" and rng.random() < 0.6:
            schema[key] = {f"p{i}": random_schema(rng, keys, depth + 1) for i in range(rng.randint(0, 2))}
        elif key in ("items", "additionalProperties") and rng.random() < 0.6:
            schema[key] = random_schema(rng, keys, depth + 1)
        else:
            schema[key] = rng.choice(VALUES)
    return schema


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--count", type=int, default=200_000)
    parser.add_argument("--seed", type=int, default=1219)
    args = parser.parse_args()
    from importlib.metadata import version

    from jsonschema import Draft202012Validator
    from jsonschema.exceptions import SchemaError

    rng = random.Random(args.seed)
    keys = sorted(cat._SCHEMA_KEYWORDS) + EXTRA_KEYS
    accepted = refused = mismatches = 0
    for _ in range(args.count):
        schema = random_schema(rng, keys)
        if not isinstance(schema, dict):
            continue
        try:
            cat._check_subschema(schema, "schema")
        except cat.CatalogError:
            refused += 1
            continue
        accepted += 1
        try:
            Draft202012Validator.check_schema(schema)
        except SchemaError as exc:
            mismatches += 1
            print("ACCEPTED BY MODELRIG, REFUSED BY NEXUS:", json.dumps(schema), str(exc).splitlines()[0])
    print(f"jsonschema {version('jsonschema')}, seed {args.seed}: accepted={accepted} refused={refused} "
          f"accepted_but_nexus_refuses={mismatches}")
    return 1 if mismatches else 0


if __name__ == "__main__":
    raise SystemExit(main())
