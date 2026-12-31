"""The live chain is walked twice, not doubled per layer, and refuses as before (#1682).

A real chain is built by the contracts' own fixture: a reservation at the bottom and
eleven layers above it. ``SameAnswers`` and ``LetGo`` hold for the code before the
change as well, and have been run on it: one lookup of the whole chain made 5,087 checks
there, and makes 41 here.
"""
from __future__ import annotations

import ast
import gc
import os
import re
import sys
import tempfile
import unittest
import weakref
from collections import Counter
from contextlib import contextmanager
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
PACKAGE = "devcontrol/src/kaliv_dev_control/improvement_pilot_exact_task_"
for entry in (ROOT / "tests" / "support", ROOT / "devcontrol" / "src"):
    if str(entry) not in sys.path:
        sys.path.insert(0, str(entry))

# From the bottom up: the key in the inputs, the module, its public lookup.
LAYERS = (
    ("prelaunch_reservation", "prelaunch_reservation", "_get_live_prelaunch_reservation_inputs"),
    ("execution_transaction", "execution_transaction", "_get_live_execution_transaction_inputs"),
    ("post_execution_evaluation", "post_execution_evaluation", "_get_live_post_execution_evaluation_inputs"),
    ("local_commit_plan", "local_commit_plan", "_get_live_local_commit_plan_inputs"),
    ("local_commit_object_identity", "local_commit_object_identity", "_get_live_local_commit_object_identity_inputs"),
    ("local_commit_write_authorization", "local_commit_write_authorization", "_get_live_local_commit_write_authorization_inputs"),
    ("local_commit_transaction", "local_commit_transaction", "_get_live_local_commit_transaction_inputs"),
    ("post_commit_integration_evaluation", "post_commit_integration_evaluation", "_get_live_post_commit_integration_evaluation_inputs"),
    ("integration_readiness", "integration_readiness", "_get_live_integration_readiness_inputs"),
    ("remote_publication_plan", "remote_publication_plan", "_get_live_remote_publication_plan_inputs"),
    ("remote_state_observation", "remote_state_observation", "_get_live_remote_state_observation_inputs"),
    ("remote_publication_authorization", "remote_publication_authorization", "_get_live_remote_publication_authorization_inputs"),
)
NAMES = tuple(name for name, _, _ in LAYERS)
WITH_FILES = (
    "prelaunch_reservation", "execution_transaction", "local_commit_write_authorization",
    "local_commit_transaction", "remote_publication_authorization",
)


def module(name):
    return __import__(f"kaliv_dev_control.improvement_pilot_exact_task_{name}", fromlist=["x"])


class Chain:
    """The real objects, and a record of every time a layer checked itself."""

    def __init__(self):
        import rsi_pilot_exact_task_remote_publication_authorization_contract as contract

        fixture = contract._live_observation()
        (*self.temps, identity, transaction, _, _, _, live, index, commit, _, observation, good) = fixture
        self.keep = fixture
        ledger_temp, ledger = contract._ledger("live-chain-walks-")
        self.temps.append(ledger_temp)
        _, reader = contract._evaluation_reader(
            workspace=live["workspace"], local_ref=transaction.local_head_ref, base_sha=identity.base_sha,
            predicted_commit_sha=identity.predicted_commit_sha, root_tree_sha=identity.root_tree_sha,
            commit_payload=commit, index_payload=index,
        )
        times = iter(("2026-09-15T06:41:30Z", "2026-09-15T06:41:31Z"))
        with mock.patch.object(live["git_runner"], "run", side_effect=reader):
            top = contract.publication_auth._authorize_verified_pilot_exact_task_remote_publication(
                remote_state_observation=observation, ledger=ledger,
                observer=contract._Observer(tuple(dict(good) for _ in range(4))), now_provider=lambda: next(times),
            )
        self.modules = {name: module(name) for name in NAMES}
        self.gets = {name: getattr(self.modules[name], get) for name, _, get in LAYERS}
        inputs = self.gets[NAMES[-1]](top)
        self.objects = {name: inputs[name] for name in NAMES[:-1]}
        self.objects[NAMES[-1]] = top

    def close(self):
        for temp in self.temps:
            temp.cleanup()

    def look(self, name=NAMES[-1]):
        return self.gets[name](self.objects[name])

    def files(self, name):
        """The files a layer is bound to, in the order it reads them."""
        read, where = [], self.modules[name]
        real = where._read_bound_file
        with mock.patch.object(where, "_read_bound_file", new=lambda path: read.append(path) or real(path)):
            assert self.look(name) is not None
        return read[:2]

    @contextmanager
    def bottom_asked(self, act):
        """Call ``act`` each time the chain asks for the plan below the reservation."""
        boundary = self.modules[NAMES[0]].plan_boundary
        real = boundary._get_live_execution_plan_inputs

        def ask(plan):
            act()
            return real(plan)

        with mock.patch.object(boundary, "_get_live_execution_plan_inputs", new=ask):
            yield

    @contextmanager
    def after_own_checks(self, name, act):
        """Call ``act`` once, when the layer asked has been down once and done its own checks.

        For a layer with files that is when its last file has been read; for the others when
        its digest has been compared after the walk down. The late look has not begun then.
        """
        state = {"down": False, "done": False}

        def once():
            if state["down"] and not state["done"]:
                state["done"] = True
                act()

        with self.bottom_asked(lambda: state.update(down=True)):
            if name in WITH_FILES:
                last, where = self.files(name)[1], self.modules[name]
                real = where._read_bound_file
                state["down"] = False

                def read(path):
                    payload = real(path)
                    if path == last:
                        once()
                    return payload

                with mock.patch.object(where, "_read_bound_file", new=read):
                    yield state
            else:
                kind = type(self.objects[name])
                real = kind.sha256.fget

                def sha256(this):
                    digest = real(this)
                    once()
                    return digest

                with mock.patch.object(kind, "sha256", property(sha256)):
                    yield state

    @contextmanager
    def watched(self, wrong=lambda name, turn: False, error=None):
        """Record each layer's own check; ``wrong`` makes it fail at a turn of the record."""
        seen = []
        patches = []
        for name in NAMES:
            kind = type(self.objects[name])
            real = kind.sha256.fget

            def sha256(this, name=name, real=real):
                frame = sys._getframe(1)
                code = frame.f_code
                if code.co_name not in ("get", "observe") or frame.f_locals.get(code.co_varnames[0]) is not this:
                    return real(this)
                seen.append(name)
                if wrong(name, len(seen) - 1):
                    if error is not None:
                        raise error
                    return "0" * 64
                return real(this)

            patches.append(mock.patch.object(kind, "sha256", property(sha256)))
        for patch in patches:
            patch.start()
        try:
            yield seen
        finally:
            for patch in patches:
                patch.stop()


@unittest.skipIf(os.name == "nt", "the contracts' live fixture is for POSIX")
class LiveChain(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.chain = Chain()
        cls.addClassCleanup(cls.chain.close)
        with cls.chain.watched() as seen:
            assert cls.chain.look() is not None
        cls.record = list(seen)


class SameAnswers(LiveChain):
    def test_each_layer_gives_the_very_objects_below_it(self):
        for level, name in enumerate(NAMES):
            inputs = self.chain.look(name)
            for below in NAMES[:level]:
                self.assertIs(inputs[below], self.chain.objects[below], (name, below))
            self.assertNotIn(name, inputs)

    def test_a_layer_that_is_wrong_is_refused_by_itself_and_by_all_above(self):
        for level, bad in enumerate(NAMES):
            with self.chain.watched(lambda name, turn: name == bad):
                for above, name in enumerate(NAMES):
                    self.assertEqual(self.chain.look(name) is None, above >= level, (bad, name))
        self.assertIsNotNone(self.chain.look())

    def test_an_error_in_a_layers_own_check_comes_out_as_before(self):
        for bad in NAMES:
            with self.chain.watched(lambda name, turn: name == bad, error=LookupError("a check that breaks")):
                with self.assertRaisesRegex(LookupError, "a check that breaks"):
                    self.chain.look()

    def test_a_bound_file_that_is_changed_on_disk_is_refused(self):
        for bad in WITH_FILES:
            files, where = [], self.chain.modules[bad]
            real = where._read_bound_file
            with mock.patch.object(where, "_read_bound_file", side_effect=lambda path: files.append(path) or real(path)):
                self.assertIsNotNone(self.chain.look(bad))
            self.assertEqual(len(set(files)), 2, bad)
            for path in set(files):
                before, mode = path.read_bytes(), path.stat().st_mode
                try:
                    path.chmod(0o600)
                    path.write_bytes(before + b" ")
                    for above, name in enumerate(NAMES):
                        self.assertEqual(self.chain.look(name) is None, above >= NAMES.index(bad), (bad, name))
                finally:
                    path.write_bytes(before)
                    path.chmod(mode)
        self.assertIsNotNone(self.chain.look())

    def test_the_plan_below_the_reservation_is_asked_early_and_late(self):
        boundary = self.chain.modules[NAMES[0]].plan_boundary
        real = boundary._get_live_execution_plan_inputs
        with mock.patch.object(boundary, "_get_live_execution_plan_inputs", side_effect=real) as asked:
            self.assertIsNotNone(self.chain.look())
        for turn in (0, asked.call_count - 1):
            answers = iter(range(10**6))
            with mock.patch.object(boundary, "_get_live_execution_plan_inputs",
                                   side_effect=lambda plan, t=turn: None if next(answers) == t else real(plan)):
                self.assertIsNone(self.chain.look(), turn)

    def test_another_process_is_refused_at_every_layer(self):
        with mock.patch.object(os, "getpid", return_value=os.getpid() + 1):
            for name in NAMES:
                self.assertIsNone(self.chain.look(name), name)

    def test_an_object_that_is_only_equal_is_refused(self):
        import copy

        for name in NAMES:
            self.assertIsNone(self.chain.gets[name](copy.copy(self.chain.objects[name])), name)

    def test_the_first_and_the_last_check_of_each_layer_come_in_the_same_order(self):
        """First from the bottom up, but for the three that ask themselves first; last from the top down."""
        firsts = list(dict.fromkeys(self.record))
        early = [NAMES[11], NAMES[6], NAMES[5]]
        self.assertEqual(firsts, early + [name for name in NAMES if name not in early])
        lasts = list(dict.fromkeys(reversed(self.record)))
        self.assertEqual(lasts, list(NAMES))

    def test_all_below_is_checked_both_before_and_after_every_check_of_a_layer(self):
        # Three layers ask about themselves before the layer below, as they always did.
        early = {"local_commit_write_authorization", "local_commit_transaction", "remote_publication_authorization"}
        for turn, name in enumerate(self.record):
            for below in NAMES[:NAMES.index(name)]:
                self.assertIn(below, self.record[turn + 1:], (turn, name, below))
                if name not in early:
                    self.assertIn(below, self.record[:turn], (turn, name, below))

    def test_what_changes_while_a_lookup_runs_is_refused(self):
        """Wrong from a moment on, until a moment, and the bottom after all else is done."""
        for bad in NAMES:
            turns = [turn for turn, name in enumerate(self.record) if name == bad]
            # At most six here. The code before the change has up to 2,560.
            for turn in turns[:3] + turns[-3:]:
                with self.chain.watched(lambda name, now, t=turn: name == bad and now >= t):
                    self.assertIsNone(self.chain.look(), (bad, "from", turn))
            with self.chain.watched(lambda name, now, t=turns[0]: name == bad and now <= t):
                self.assertIsNone(self.chain.look(), (bad, "until", turns[0]))

    def test_every_layer_that_is_asked_refuses_what_was_wrong_only_early_or_only_late(self):
        boundary = self.chain.modules[NAMES[0]].plan_boundary
        real = boundary._get_live_execution_plan_inputs
        for name in NAMES[1:]:
            with mock.patch.object(boundary, "_get_live_execution_plan_inputs", side_effect=real) as asked:
                self.assertIsNotNone(self.chain.look(name))
            for turn in (0, asked.call_count - 1):
                now = iter(range(10**6))
                with mock.patch.object(boundary, "_get_live_execution_plan_inputs",
                                       side_effect=lambda plan, t=turn: None if next(now) == t else real(plan)):
                    self.assertIsNone(self.chain.look(name), (name, turn))

    def test_a_file_changed_after_the_asking_layers_own_checks_is_read_again_and_refused(self):
        """Tied to the end of the asking layer's own checks, and to the read that sees it."""
        for level, asking in enumerate(NAMES):
            for bad in [name for name in WITH_FILES if NAMES.index(name) < level]:
                for path in self.chain.files(bad):
                    before, mode, after = path.read_bytes(), path.stat().st_mode, []
                    changed = before + b" "

                    def change():
                        path.chmod(0o600)
                        path.write_bytes(changed)

                    where = self.chain.modules[bad]
                    real = where._read_bound_file
                    try:
                        with self.chain.after_own_checks(asking, change) as state:
                            inner = where._read_bound_file

                            def read(asked):
                                payload = inner(asked)
                                if state["done"] and asked == path:
                                    after.append(payload)
                                return payload

                            with mock.patch.object(where, "_read_bound_file", new=read):
                                self.assertIsNone(self.chain.look(asking), (asking, bad))
                        self.assertTrue(state["done"], (asking, bad))
                        self.assertEqual(after, [changed], (asking, bad))
                    finally:
                        path.chmod(0o600)
                        path.write_bytes(before)
                        path.chmod(mode)
                    self.assertIs(where._read_bound_file, real)
            self.assertIsNotNone(self.chain.look(asking))

    def test_a_file_that_is_wrong_early_is_refused_before_the_asking_layers_files_are_read(self):
        for level, asking in enumerate(NAMES):
            if asking not in WITH_FILES:
                continue
            for bad in [name for name in WITH_FILES if NAMES.index(name) < level]:
                for path in self.chain.files(bad):
                    before, mode = path.read_bytes(), path.stat().st_mode

                    own, where = [], self.chain.modules[asking]
                    real = where._read_bound_file
                    try:
                        path.chmod(0o600)
                        path.write_bytes(before + b" ")
                        with mock.patch.object(where, "_read_bound_file", new=lambda asked: own.append(asked) or real(asked)):
                            self.assertIsNone(self.chain.look(asking), (asking, bad))
                        self.assertEqual(own, [], (asking, bad))
                    finally:
                        path.chmod(0o600)
                        path.write_bytes(before)
                        path.chmod(mode)

    def test_the_early_look_keeps_nothing_alive_for_the_late_one(self):
        """At the late question no object has more owners than it had at the early one."""
        for asking in NAMES[1:]:
            owners = []

            def count():
                owners.append([sys.getrefcount(self.chain.objects[name]) for name in NAMES])

            with self.chain.bottom_asked(count):
                self.assertIsNotNone(self.chain.look(asking))
            for name, early, late in zip(NAMES, owners[0], owners[-1], strict=True):
                self.assertLessEqual(late, early, (asking, name))


@unittest.skipIf(os.name == "nt", "the contracts' live fixture is for POSIX")
class LetGo(unittest.TestCase):
    """An object its owner lets go between the two looks is gone for the late one.

    The chain is used up from the top, so it has one of its own.
    """

    def test_an_object_let_go_after_the_own_checks_is_refused(self):
        chain = Chain()
        self.addCleanup(chain.close)
        # The fixture keeps everything in tables of its own. Here chain.objects is the one
        # owner of the layers, and ``ground`` of what the reservation rests on.
        chain.keep = None
        ground = chain.look(NAMES[0])
        self.assertFalse(set(ground) & set(NAMES))
        for name, holder in list(sys.modules.items()):
            if name.startswith("rsi_"):
                for kept in [value for key, value in vars(holder).items() if key.endswith("_KEEPALIVES")]:
                    kept.clear()
        gc.collect()
        self.assertIsNotNone(chain.look())
        # The nearest layer below is held by the lookup itself, as it always was.
        for asking, lost in ((11, 9), (8, 6), (5, 3), (2, 0)):
            asking, lost = NAMES[asking], NAMES[lost]
            self.assertIsNotNone(chain.look(asking), asking)
            gone = weakref.ref(chain.objects[lost])
            alive = []

            def let_go():
                del chain.objects[lost]
                gc.collect()
                alive.append(gone() is not None)

            with chain.after_own_checks(asking, let_go) as state:
                self.assertIsNone(chain.look(asking), (asking, lost))
            self.assertTrue(state["done"], asking)
            self.assertEqual(alive, [False], (asking, lost))


class NewWalks(LiveChain):
    def test_every_pair_is_asked_twice_and_not_once_more_per_layer(self):
        """Up and down, and the commit transaction's own question about the identity."""
        count = Counter(self.record)
        for name in NAMES[5:-1]:
            self.assertEqual(count[name], 2, name)
        self.assertEqual(count[NAMES[-1]], 1)
        # The commit transaction also asks about the identity on its own, in both walks: a
        # whole lookup, with one check of the identity and two of everything below it.
        self.assertEqual(count[NAMES[4]], 4)
        for name in NAMES[:4]:
            self.assertEqual(count[name], 6, name)

    def test_a_refusal_stops_the_walk(self):
        with self.chain.watched(lambda name, turn: name == NAMES[0]) as seen:
            self.assertIsNone(self.chain.look(NAMES[4]))
        self.assertEqual(seen, [NAMES[0]])

    def test_the_walk_upwards_answers_yes_or_no(self):
        for name in NAMES[1:]:
            up = self.chain.modules[name]._observe_live_upwards
            self.assertIs(up(self.chain.objects[name]), True, name)
            self.assertIs(up(object()), False, name)

    def test_a_look_with_nothing_below_gives_nothing(self):
        for name in NAMES[1:]:
            walk = self.chain.modules[name]._observe_live_upwards
            observe = dict(zip(walk.__code__.co_freevars, walk.__closure__))["observe"].cell_contents
            self.assertIsNone(observe(self.chain.objects[name], None, None), name)


WAYS = ("_observe_live_upwards", "_observe_live_downwards")
# What a layer is called in its own lookup, and what it calls the layer below.
CALLED = {
    "execution_transaction": ("receipt", "prelaunch_boundary"),
    "post_execution_evaluation": ("receipt", "transaction_boundary"),
    "local_commit_plan": ("plan", "evaluation_boundary"),
    "local_commit_object_identity": ("identity", "commit_plan_boundary"),
    "local_commit_write_authorization": ("receipt", "identity_boundary"),
    "local_commit_transaction": ("receipt", "authorization_boundary"),
    "post_commit_integration_evaluation": ("receipt", "transaction_boundary"),
    "integration_readiness": ("receipt", "evaluation_boundary"),
    "remote_publication_plan": ("plan", "readiness_boundary"),
    "remote_state_observation": ("receipt", "plan_boundary"),
    "remote_publication_authorization": ("receipt", "observation_boundary"),
}


def production(root=ROOT):
    """Every Python file under the root that is not a test, also in folders made later."""
    out = {}
    for folder, inside, files in os.walk(root):
        inside[:] = [name for name in inside if name not in ("tests", "node_modules", "__pycache__") and name[0] != "."]
        for name in files:
            if name.endswith(".py"):
                path = Path(folder, name)
                out[path.relative_to(root).as_posix()] = path.read_text(encoding="utf-8")
    return out


def bindings(tree, name):
    """Every way a name is given a meaning in a piece of code, and what it is given."""
    out = []
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            out += [("from", node.module, node.level, item.name) for item in node.names
                    if item.name == "*" or (item.asname or item.name) == name]
        elif isinstance(node, ast.Import):
            out += [("import", item.name) for item in node.names if (item.asname or item.name.split(".")[0]) == name]
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            out += [(type(node).__name__,)] if node.name == name else []
        elif isinstance(node, ast.Name):
            out += [(type(node.ctx).__name__,)] if node.id == name and not isinstance(node.ctx, ast.Load) else []
        elif isinstance(node, ast.arg):
            out += [("argument",)] if node.arg == name else []
        elif isinstance(node, (ast.ExceptHandler, ast.MatchAs, ast.MatchStar)):
            out += [("caught",)] if node.name == name else []
        elif isinstance(node, ast.MatchMapping):
            out += [("caught",)] if node.rest == name else []
        elif isinstance(node, (ast.Global, ast.Nonlocal)):
            out += [("from outside",)] if name in node.names else []
    return out


def allowed(name):
    """The four pieces of a layer that may touch a walk one way, exactly."""
    this, below = CALLED[name]
    if name == NAMES[1]:
        up, down = "reservation_is_live", f"{below}.{LAYERS[0][2]}"
        bottom = f"""
def reservation_is_live(reservation: Any) -> bool:
    return {down}(reservation) is not None
"""
    else:
        up, down, bottom = f"{below}.{WAYS[0]}", f"{below}.{WAYS[1]}", ""
    answer = "Mapping[str, Any] | None"
    return ast.parse(f"""{bottom}
def get({this}: Any) -> {answer}:
    return observe({this}, {up}, {down})

def upwards({this}: Any) -> bool:
    return observe({this}, {up}, None) is not None

def downwards({this}: Any) -> {answer}:
    return observe({this}, None, {down})
""").body


def faults(sources):
    """Every use of a walk one way that is not on the list."""
    out = []
    layers = {f"{PACKAGE}{name}.py": (name, NAMES[level]) for level, name in enumerate(NAMES[1:])}
    for path, text in sources.items():
        written = len(re.findall("_observe_live_", text))
        if path not in layers:
            if written:
                out.append(f"{path}: not one of the eleven layers")
            continue
        name, neighbour = layers[path]
        # Two where they are made, and two each in get, upwards and downwards.
        if written != (2 if name == NAMES[1] else 6):
            out.append(f"{path}: {written} uses in the text")
        tree = ast.parse(text)
        registry = [node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == "_live_registry"]
        functions = {}
        for node in registry[0].body:
            if isinstance(node, ast.FunctionDef):
                functions.setdefault(node.name, []).append(node)
        want = allowed(name)
        for node in want:
            if [ast.dump(found) for found in functions.get(node.name, [])] != [ast.dump(node)]:
                out.append(f"{path}: {node.name} is not as reviewed")
        calls = [node for node in ast.walk(tree) if isinstance(node, ast.Name) and node.id == "observe"]
        if len(functions.get("observe", [])) != 1 or len(calls) != 3:
            out.append(f"{path}: observe is used elsewhere")
        made = [[part.id for part in node.targets[0].elts] for node in tree.body
                if isinstance(node, ast.Assign) and isinstance(node.value, ast.Call)
                and isinstance(node.value.func, ast.Name) and node.value.func.id == "_live_registry"]
        if len(made) != 1 or made[0][1:] != [LAYERS[NAMES.index(name)][2], *WAYS]:
            out.append(f"{path}: the registry is not unpacked as reviewed")
        ends = [[part.id for part in node.value.elts] for node in registry[0].body if isinstance(node, ast.Return)]
        if len(registry) != 1 or ends != [["mark", "get", "upwards", "downwards"]]:
            out.append(f"{path}: the registry does not return as reviewed")
        alias = CALLED[name][1]
        if bindings(tree, alias) != [("from", None, 1, f"improvement_pilot_exact_task_{neighbour}")]:
            out.append(f"{path}: {alias} is not only {neighbour}")
        if bindings(tree, "_live_registry") != [("FunctionDef",)] or bindings(tree, LAYERS[NAMES.index(name)][2]) != [("Store",)]:
            out.append(f"{path}: the registry or its lookup is bound again")
        for inner in ("observe", "get", "upwards", "downwards", *(node.name for node in want)):
            if bindings(registry[0], inner) != [("FunctionDef",)]:
                out.append(f"{path}: {inner} is bound again")
    if set(layers) - set(sources):
        out.append("a layer is missing")
    return out


class OnlyTheseUses(unittest.TestCase):
    """A walk one way is half an answer. A new use of one needs a review of its own.

    This guards against a mistake. It is not a border against code that wants past it.
    """

    @classmethod
    def setUpClass(cls):
        cls.sources = production()

    def test_nothing_but_the_reviewed_uses_is_there(self):
        self.assertGreater(len(self.sources), 500)
        self.assertEqual(faults(self.sources), [])

    def test_a_new_use_is_found(self):
        name = "remote_publication_plan"
        path = f"{PACKAGE}{name}.py"
        text = self.sources[path]
        up, down = (f"readiness_boundary.{way}" for way in WAYS)
        full = f"observe(\n            plan,\n            {up},\n            {down},\n        )"
        self.assertEqual(text.count(full), 1)
        inside = {
            "both ways up": text.replace(full, full.replace(down, up)),
            "the ways swapped": text.replace(full, full.replace(up, "@").replace(down, up).replace("@", down)),
            "get without the late one": text.replace(full, full.replace(down, "None")),
            "get without the early one": text.replace(full, full.replace(up, "None")),
            "another neighbour": text.replace("import improvement_pilot_exact_task_integration_readiness as", "import improvement_pilot_exact_task_local_commit_plan as"),
            "the neighbour bound again": text + "\nreadiness_boundary = None\n",
            "the neighbour imported again": text + "\nimport math as readiness_boundary\n",
            "the neighbour imported again from elsewhere": text + "\nfrom math import pi as readiness_boundary\n",
            "the neighbour imported by its own name": text + "\nimport readiness_boundary.deep\n",
            "the neighbour perhaps in a star": text + "\nfrom math import *\n",
            "the neighbour imported inside a function": text + "\ndef f():\n    import math as readiness_boundary\n",
            "the neighbour as a function": text + "\ndef readiness_boundary():\n    pass\n",
            "the neighbour as a class": text + "\nclass readiness_boundary:\n    pass\n",
            "the neighbour in a loop": text + "\nfor readiness_boundary in ():\n    pass\n",
            "the neighbour in a with": text + "\nwith open('x') as readiness_boundary:\n    pass\n",
            "the neighbour as an error": text + "\ntry:\n    pass\nexcept ValueError as readiness_boundary:\n    pass\n",
            "the neighbour in a match": text + "\nmatch 1:\n    case readiness_boundary:\n        pass\n",
            "the neighbour deleted": text + "\ndel readiness_boundary\n",
            "the neighbour as an argument": text.replace("        plan: Any,\n        below_is_live", "        plan: Any,\n        readiness_boundary: Any,\n        below_is_live"),
            "get bound to half": text.replace("    return mark, get, upwards", "    get = upwards\n    return mark, get, upwards"),
            "get imported": text.replace("    return mark, get, upwards", "    import math as get\n    return mark, get, upwards"),
            "the registry bound again": text + "\nimport math as _live_registry\n",
            "the lookup bound again": text + "\nimport math as _get_live_remote_publication_plan_inputs\n",
            "one more use": text + f"\nhalf = {up}\n",
            "its own way used": text + f"\nhalf = {WAYS[0]}\n",
            "observe used elsewhere": text.replace("    return mark, get, upwards", "    half = observe\n    return mark, get, upwards"),
            "the walks returned in another order": text.replace("return mark, get, upwards, downwards", "return mark, get, downwards, upwards"),
            "half handed out as get": text.replace("return mark, get, upwards, downwards", "return mark, upwards, upwards, downwards"),
        }
        for label, changed in inside.items():
            self.assertNotEqual(changed, text, label)
            self.assertNotEqual(faults({**self.sources, path: changed}), [], label)
        package = "kaliv_dev_control.improvement_pilot_exact_task_remote_publication_plan"
        for label, use in {
            "import from": f"from {package} import {WAYS[0]}",
            "import from, renamed": f"from {package} import {WAYS[1]} as full",
            "attribute": f"import {package} as plan\nplan.{WAYS[0]}(1)",
            "getattr": f"import {package} as plan\ngetattr(plan, '{WAYS[0]}')(1)",
        }.items():
            for where in ("devcontrol/src/kaliv_dev_control/new.py", "devcontrol/src/kaliv_dev_control/deep/er/new.py",
                          "devcontrol/src/kaliv_dev_control/__init__.py", "worker/app/new.py", "scripts/new.py",
                          "a_new_folder/new.py", "new.py"):
                self.assertNotEqual(faults({**self.sources, where: use}), [], (label, where))

    def test_a_new_folder_and_a_file_at_the_root_are_seen(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for name in ("new.py", "a_new_folder/new.py", "a_new_folder/deep/er/new.py", "tests/a.py",
                         "a_new_folder/tests/a.py", ".hidden/a.py", "node_modules/a.py"):
                (root / name).parent.mkdir(parents=True, exist_ok=True)
                (root / name).write_text("x = 1\n", encoding="utf-8")
            self.assertEqual(set(production(root)), {"new.py", "a_new_folder/new.py", "a_new_folder/deep/er/new.py"})


if __name__ == "__main__":
    unittest.main()
