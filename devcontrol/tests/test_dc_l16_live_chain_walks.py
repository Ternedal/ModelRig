"""The live chain is walked twice, not doubled per layer, and refuses as before (#1682).

A real chain is built by the contracts' own fixture: a reservation at the bottom and
eleven layers above it. Everything here but the class ``NewWalks`` holds for the code
before the change as well, and has been run on it: one lookup of the whole chain made 5,087 checks
there, and makes 41 here.
"""
from __future__ import annotations

import ast
import os
import sys
import unittest
from collections import Counter
from contextlib import contextmanager
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / "devcontrol" / "src" / "kaliv_dev_control"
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

    def test_a_file_changed_after_the_top_has_checked_itself_is_refused(self):
        """The late look reads the disk again; it does not trust the early one."""
        for bad in WITH_FILES[:-1]:
            files, where = [], self.chain.modules[bad]
            real = where._read_bound_file
            with mock.patch.object(where, "_read_bound_file", side_effect=lambda path: files.append(path) or real(path)):
                self.chain.look(bad)
            path = files[0]
            before, mode = path.read_bytes(), path.stat().st_mode
            last = len(self.record) - 1 - self.record[::-1].index(NAMES[-1])

            def change(name, turn):
                if turn == last:
                    path.chmod(0o600)
                    path.write_bytes(before + b" ")
                return False

            try:
                with self.chain.watched(change):
                    self.assertIsNone(self.chain.look(), bad)
            finally:
                path.chmod(0o600)
                path.write_bytes(before)
                path.chmod(mode)
        self.assertIsNotNone(self.chain.look())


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

    def test_only_the_eleven_layers_know_the_one_way_walks(self):
        """A walk one way is half an answer. Nobody else may ask for it."""
        used = {}
        for path in SOURCE.glob("*.py"):
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                name = getattr(node, "attr", None) or getattr(node, "id", None)
                if name in ("_observe_live_upwards", "_observe_live_downwards"):
                    used.setdefault(path.stem.replace("improvement_pilot_exact_task_", ""), set()).add(name)
        self.assertEqual(set(used), set(NAMES[1:]))
        for name in NAMES[1:]:
            tree = ast.parse((SOURCE / f"improvement_pilot_exact_task_{name}.py").read_text(encoding="utf-8"))
            get = next(node for node in ast.walk(tree) if isinstance(node, ast.FunctionDef) and node.name == "get")
            call = get.body[-1].value
            self.assertEqual((len(get.body), call.func.id, len(call.args)), (1, "observe", 3), name)
            ways = [ast.unparse(argument).rsplit(".", 1)[1] for argument in call.args[1:]]
            bottom = ["_get_live_prelaunch_reservation_inputs"] * 2
            self.assertEqual(ways, bottom if name == NAMES[1] else ["_observe_live_upwards", "_observe_live_downwards"])

    def test_a_look_with_nothing_below_gives_nothing(self):
        for name in NAMES[1:]:
            walk = self.chain.modules[name]._observe_live_upwards
            observe = dict(zip(walk.__code__.co_freevars, walk.__closure__))["observe"].cell_contents
            self.assertIsNone(observe(self.chain.objects[name], None, None), name)


if __name__ == "__main__":
    unittest.main()
