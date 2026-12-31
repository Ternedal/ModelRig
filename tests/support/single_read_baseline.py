"""What the code before #1682 said about one document, and a way to ask again.

``single_read_baseline.json`` was written by this file with the package from commit
951a93d37a88e3a0c5c395aaf5f2691361ebecde, the last one before the change:

    git worktree add --detach /tmp/before 951a93d37a88e3a0c5c395aaf5f2691361ebecde
    PYTHONPATH=/tmp/before/devcontrol/src python3 tests/support/single_read_baseline.py --write

The document that is stored is kept, and asked about again; without one a new is made.

It holds one whole document, in which all ten types are found, and for each type a
digest of every verdict and how often the nested document was read. The tests ask the
code as it is now the same questions. They share no code with it but the questions.
"""
from __future__ import annotations

import copy
import hashlib
import importlib
import inspect
import json
import subprocess
import sys
from collections import OrderedDict, UserDict
from dataclasses import replace
from pathlib import Path
from types import MappingProxyType
from unittest import mock

BASELINE = Path(__file__).with_name("single_read_baseline.json")
COMMIT = "951a93d37a88e3a0c5c395aaf5f2691361ebecde"
_OUTER = ("packet", "execution_authorization_proof", "authorization", "execution_requirements")
_MIDDLE = _OUTER + ("admission_attestation_proof", "attestation")
_INNER = _MIDDLE + ("packet", "admission_requirements")
_START = _INNER + ("start_receipt", "authorization_proof", "authorization")

# class -> module, nested field, where the document is found in the whole one
TYPES = {
    "PilotRuntimePreflightAttestation": (
        "_improvement_pilot_runtime_preflight_attestation_impl", "packet",
        _START + ("preflight_proof", "attestation")),
    "PilotExecutionAdmissionRequirements": (
        "improvement_pilot_execution_admission_requirements", "start_receipt", _INNER),
    "PilotExecutionAdmissionObservationPacket": (
        "improvement_pilot_execution_admission_observation", "admission_requirements", _MIDDLE + ("packet",)),
    "PilotExecutionAdmissionAttestation": (
        "_improvement_pilot_execution_admission_attestation_impl", "packet", _MIDDLE),
    "PilotExactTaskExecutionAdmissionRequirements": (
        "improvement_pilot_exact_task_execution_admission_requirements", "admission_attestation_proof", _OUTER),
    "PilotExactTaskExecutionRevalidationObservationPacket": (
        "improvement_pilot_exact_task_execution_revalidation_observation", "execution_authorization_proof", ("packet",)),
    "PilotExactTaskExecutionRevalidationAttestation": (
        "_improvement_pilot_exact_task_execution_revalidation_attestation_impl", "packet", ()),
    "PilotIntegrationHumanSelection": (
        "_improvement_pilot_integration_human_selection_impl", "candidate_proof",
        _START + ("preflight_proof", "attestation", "packet", "selection_proof", "selection")),
    "PilotStartAuthorization": (
        "_improvement_pilot_start_authorization_impl", "preflight_proof", _START),
    "PilotExactTaskExecutionAuthorization": (
        "_improvement_pilot_exact_task_execution_authorization_impl", "execution_requirements",
        ("packet", "execution_authorization_proof", "authorization")),
}

WRONG = [None, True, False, 1, 1.0, "x", "0" * 64, "2027-01-01T00:00:00Z", ["x"], ("x",), {}, float("nan")]


class Text(str):
    """Equal to everything, as a hostile subclass could be."""

    def __eq__(self, other):
        return True

    def __ne__(self, other):
        return False

    __hash__ = str.__hash__


class Dict(dict):
    pass


ODD_MAPPINGS = {"OrderedDict": OrderedDict, "UserDict": UserDict, "dict subclass": Dict, "proxy": MappingProxyType}


def places(value, path=()):
    yield path, value
    if isinstance(value, dict):
        for key in value:
            yield from places(value[key], path + (key,))
    elif isinstance(value, list):
        for index, item in enumerate(value):
            yield from places(item, path + (index,))


def changed(document, path, change):
    out = copy.deepcopy(document)
    where = out
    for step in path[:-1]:
        where = where[step]
    change(where, path[-1])
    return out


def put(value):
    return lambda where, key: where.__setitem__(key, value)


def gone(where, key):
    where.pop(key)


def excess():
    """Input far beyond any real document."""
    deep, circle = [], []
    for _ in range(5000):
        deep = [deep]
    circle.extend([circle, circle])
    return {"too deep": deep, "a circle": circle, "too many": [0] * 100_000, "too many keys": dict.fromkeys(map(str, range(50_000)))}


class List(list):
    pass


def odd_notes():
    """Notes are a list in the document and a tuple in the object."""
    return {
        "none": [], "one": ["a note"], "sixteen": [str(n) for n in range(16)], "seventeen": [str(n) for n in range(17)],
        "far too many": [str(n) for n in range(5000)], "twice the same": ["a", "a"], "an empty one": [""],
        "space around": [" a "], "a zero byte": ["a\x00"], "as long as may be": ["æ" * 1024], "too long": ["æ" * 1024 + "a"],
        "not text": [1], "nothing in it": [None], "a list in it": [["a"]], "a document in it": [{"a": 1}],
        "a tuple": ("a note",), "text": "a note", "list subclass": List(["a note"]), "text subclass in it": [Text("a note")],
        "a set": {"a note"}, "missing": None,
    }


def verdict(call):
    """The object, or the whole chain of errors with type and text."""
    try:
        out = call()
    except Exception as exc:  # noqa: BLE001 - the whole chain is compared
        chain = []
        while exc is not None:
            chain.append([type(exc).__name__, str(exc)])
            exc = exc.__cause__
        return chain
    return {"type": type(out).__name__, "document": out.to_dict(), "sha256": out.sha256}


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()[:16]


class Subject:
    """One of the ten types, with its part of the stored document."""

    def __init__(self, name, whole):
        module, self.field, path = TYPES[name]
        self.module = importlib.import_module(f"kaliv_dev_control.{module}")
        self.kind = getattr(self.module, name)
        document = whole
        for step in path:
            document = document[step]
        self.document = document
        self.value = self.kind.from_mapping(copy.deepcopy(document))
        self.nested = type(getattr(self.value, self.field))
        self.hash_field = self.field + "_sha256"
        self.builder = next(
            value for key, value in vars(self.module).items()
            if key.startswith("build_") and inspect.signature(value).return_annotation == name
        )

    def build(self, nested=None, **other):
        """The type's own builder, with the content of the real object."""
        arguments = {}
        for position, name in enumerate(inspect.signature(self.builder).parameters):
            if position == 0:
                arguments[name] = getattr(self.value, self.field) if nested is None else nested
            elif name in ("results", "evidence_sha256"):
                names = self.module.RESULT_FIELDS if name == "results" else self.module.EVIDENCE_FIELDS
                arguments[name] = {item: getattr(self.value, item) for item in names}
            else:
                arguments[name] = getattr(self.value, name)
        return self.builder(**{**arguments, **other})

    def altered_nested(self):
        nested = copy.copy(getattr(self.value, self.field))
        object.__setattr__(nested, "schema", "changed")
        return nested

    def fields(self):
        return {name: getattr(self.value, name) for name in self.kind.__dataclass_fields__}

    def children(self):
        """Subclasses that could exist today, each with a way of its own."""
        kind = self.kind

        def must_not_be_called(self, *args, **kwargs):
            raise AssertionError("a subclass method with this name is not the parent's to call")

        def after(self):
            kind.__post_init__(self)
            raise LookupError("the subclass's own check")

        return {
            "passive": type("Child", (kind,), {}),
            "has its own _check": type("Child", (kind,), {"_check": must_not_be_called}),
            "has a _check that lets all through": type("Child", (kind,), {"_check": lambda self, *a, **k: None}),
            "adds to __post_init__": type("Child", (kind,), {"__post_init__": after}),
            "replaces __post_init__": type("Child", (kind,), {"__post_init__": lambda self: None}),
        }

    def questions(self):
        """(group, whether the nested document is read for real, call)"""
        doc, kind, field = self.document, self.kind, self.field
        read = kind.from_mapping
        yield "the real document", True, lambda: read(copy.deepcopy(doc))
        for name in doc:
            if name != field:
                for wrong in WRONG:
                    yield f"wrong {name}", False, lambda n=name, w=wrong: read(changed(doc, (n,), put(w)))
                yield f"wrong {name}", False, lambda n=name: read(changed(changed(doc, (n,), put(7)), (self.hash_field,), put("wrong")))
            else:
                for wrong in WRONG:
                    yield f"wrong {name}", True, lambda n=name, w=wrong: read(changed(doc, (n,), put(w)))
            yield f"without {name}", False, lambda n=name: read(changed(doc, (n,), gone))
        for name, much in excess().items():
            yield f"{name} at the root", False, lambda m=much: read({**doc, self.hash_field: m})
            yield f"{name} inside", True, lambda m=much: read({**doc, field: {**doc[field], "schema": m}})
            yield f"{name} as an extra field inside", True, lambda m=much: read({**doc, field: {**doc[field], "extra": m}})
        yield "one too many", False, lambda: read({**doc, "extra": 1})
        inner = [path for path, _ in places(doc) if len(path) == 2]
        for path in inner[:: max(1, len(inner) // 6)]:
            yield "wrong inside", True, lambda p=path: read(changed(doc, p, put(None)))
            yield "wrong inside", True, lambda p=path: read(changed(doc, p, gone))
        for name, odd in ODD_MAPPINGS.items():
            yield f"root is {name}", False, lambda o=odd: read(o(copy.deepcopy(doc)))
            yield f"nested is {name}", False, lambda o=odd: read({**doc, field: o(copy.deepcopy(doc[field]))})
        yield "text subclass at the root", False, lambda: read({**doc, "schema": Text(doc["schema"])})
        yield "text subclass as a key", False, lambda: read({Text(key) if key == "schema" else key: doc[key] for key in doc})
        yield "text subclass inside", False, lambda: read({**doc, field: {**doc[field], "schema": Text(doc[field]["schema"])}})
        yield "not a mapping", False, lambda: read([doc])
        for name, child in self.children().items():
            yield f"child {name}: read", False, lambda c=child: c.from_mapping(copy.deepcopy(doc))
            yield f"child {name}: built", False, lambda c=child: c(**self.fields())
            yield f"child {name}: wrong", False, lambda c=child: c.from_mapping({**doc, self.hash_field: "0" * 64})
        yield "constructor", False, lambda: kind(**self.fields())
        yield "constructor, altered nested", True, lambda: kind(**{**self.fields(), field: self.altered_nested()})
        yield "constructor, nested is a document", False, lambda: kind(**{**self.fields(), field: doc[field]})
        yield "replace, read for real", True, lambda: replace(self.value)
        yield "replace, altered nested", True, lambda: replace(self.value, **{field: self.altered_nested()})
        yield "replace, wrong hash", False, lambda: replace(self.value, **{self.hash_field: "0" * 64})
        yield "builder, read for real", True, self.build
        if "notes" in doc:
            for name, notes in odd_notes().items():
                yield f"notes: {name}", False, lambda n=notes: read({**doc, "notes": n})
                yield f"notes, constructor: {name}", False, lambda n=notes: kind(**{**self.fields(), "notes": n})
                yield f"notes, builder: {name}", False, lambda n=notes: self.build(notes=n)
        yield "builder", False, self.build
        yield "builder, altered nested", True, lambda: self.build(self.altered_nested())
        yield "builder, nested is a document", False, lambda: self.build(doc[field])

    def answers(self):
        """group -> [digest of its verdicts, how often the nested document was read]"""
        out = {}
        for group, real, call in self.questions():
            how = {"wraps": self.nested.from_mapping} if real else {"return_value": getattr(self.value, self.field)}
            with mock.patch.object(self.nested, "from_mapping", **how) as read:
                said = verdict(call)
            verdicts, reads = out.setdefault(group, ([], []))
            verdicts.append(said)
            reads.append(read.call_count)
        return {group: [digest(verdicts), reads] for group, (verdicts, reads) in out.items()}


def load():
    return json.loads(BASELINE.read_text(encoding="utf-8"))


def _write():
    import kaliv_dev_control

    root = Path(kaliv_dev_control.__file__).parents[3]
    head = subprocess.run(["git", "-C", root, "rev-parse", "HEAD"], capture_output=True, text=True, check=True).stdout.strip()
    dirty = subprocess.run(["git", "-C", root, "status", "--porcelain", "devcontrol/src"], capture_output=True, text=True, check=True).stdout
    if head != COMMIT or dirty:
        raise SystemExit(f"the baseline is written with the clean package from {COMMIT}, not {head}")
    if BASELINE.exists():
        whole = load()["document"]
    else:
        import rsi_pilot_exact_task_execution_revalidation_attestation_contract as contract

        temp, *_, packet = contract._material()
        whole = contract._claim(packet).to_dict()
        temp.cleanup()
    answers = {}
    for name in TYPES:
        answers[name] = Subject(name, whole).answers()
        print(name, len(answers[name]), flush=True)
    BASELINE.write_text(
        json.dumps({"commit": COMMIT, "document": whole, "answers": answers}, indent=1) + "\n", encoding="utf-8", newline="\n"
    )


if __name__ == "__main__":
    if sys.argv[1:] != ["--write"]:
        raise SystemExit(__doc__)
    _write()
