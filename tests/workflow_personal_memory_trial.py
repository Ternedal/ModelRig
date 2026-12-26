#!/usr/bin/env python3
"""scripts/personal_memory_trial.py refuses what it must (U2-M1d). Starting and isolating the two
processes is tested by tests/backend_personal_memory_journey.py, which starts them through it."""
import os
import socket
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import personal_memory_trial as trial  # noqa: E402


class Folder(unittest.TestCase):
    def setUp(self):
        self.base = Path(tempfile.mkdtemp())

    def test_each_is_new_and_its_own_is_deleted(self):
        one, two = trial.new_folder(self.base), trial.new_folder(self.base)
        self.assertNotEqual(one, two)
        self.assertEqual([f.name for f in one.iterdir()], [trial.MARKER])
        trial.delete_folder(one)
        self.assertEqual([f for f in self.base.iterdir()], [two])

    def test_nothing_else_is_deleted(self):
        mine = trial.new_folder(self.base)
        plain = self.base / "Kaliv"
        named = self.base / (trial.PREFIX + "gammel")
        moved = self.base / (trial.PREFIX + "flyttet")
        for folder in (plain, named, moved):
            folder.mkdir()
            (folder / "data.db").write_text("real")
        for folder in (plain, moved):  # a marker copied from somewhere else says where that was
            (folder / trial.MARKER).write_text((mine / trial.MARKER).read_text())
        link = self.base / (trial.PREFIX + "link")
        link.symlink_to(mine, target_is_directory=True)
        for folder in (plain, named, moved, link, self.base / "none"):
            with self.assertRaises(trial.Refused, msg=str(folder)):
                trial.delete_folder(folder)
        self.assertTrue(all((f / "data.db").read_text() == "real" for f in (plain, named, moved)) and mine.is_dir())


class Surroundings(unittest.TestCase):
    def test_no_setting_of_the_window_comes_along(self):
        hostile = {"KALIV_DATA_DIR": "/real", "kaliv_audit_db": "/real/a", "MODELRIG_CONVERSATIONS_DIR": "/real/c", "MODELRIG_WORKER_URL": "http://real",
                   "OLLAMA_HOST": "real", "PYTHONPATH": "/real", "PYTHONHOME": "/real", "LOCALAPPDATA": "/real", "XDG_DATA_HOME": "/real",
                   "HTTP_PROXY": "http://real", "KALIV_SOMETHING_NEW": "1"}
        with mock.patch.dict(os.environ, hostile):
            env = trial.Trial("/trial", "backend", model="m", admin_key="k").env
        self.assertFalse([k for k, v in env.items() if "real" in v or k in ("KALIV_SOMETHING_NEW", "kaliv_audit_db")])
        for name in ("KALIV_DATA_DIR", "MODELRIG_CONVERSATIONS_DIR", "MODELRIG_DATA", "MODELRIG_DB", "KALIV_AGENT3_MEMORY_DB", "LOCALAPPDATA"):
            self.assertEqual(Path(env[name]).parent, Path("/trial"), name)

    def test_the_switches_are_all_on_or_all_off(self):
        on, off = (trial.Trial("/trial", "backend", model="m", admin_key="k", memory=m).env for m in (True, False))
        self.assertEqual({on[s] for s in trial.MEMORY_SWITCHES}, {"1"})
        self.assertFalse(set(trial.MEMORY_SWITCHES) & set(off))


class Start(unittest.TestCase):
    def test_a_port_in_use_stops_it_before_anything_is_started(self):
        for host in ("127.0.0.1", "0.0.0.0"):
            for which in ("port", "worker_port"):
                with socket.socket() as taken, mock.patch.object(subprocess, "Popen") as popen:
                    taken.bind((host, 0))
                    taken.listen()
                    with self.assertRaises(trial.Refused):
                        trial.Trial(tempfile.mkdtemp(), "backend", model="m", admin_key="k",
                                    **{"port": free(), "worker_port": free(), which: taken.getsockname()[1]}).start()
                    popen.assert_not_called()

    def test_one_that_ends_at_once_is_not_taken_for_running(self):
        folder = trial.new_folder()
        it = trial.Trial(folder, "backend", model="m", admin_key="k", port=free(), worker_port=free())
        with mock.patch.object(sys, "executable", sys.executable), mock.patch.dict(it.env, {"PYTHONPATH": "/nowhere"}):
            with self.assertRaises(trial.Refused):
                it.start()
        self.assertEqual(it.processes, [])
        trial.delete_folder(folder)


class Checks(unittest.TestCase):
    def test_exactly_the_sha_and_nothing_changed(self):
        repo = Path(tempfile.mkdtemp())
        git = lambda *a: subprocess.run(["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t", *a], check=True, capture_output=True, text=True).stdout.strip()  # noqa: E731
        git("init", "-q")
        (repo / "a").write_text("1")
        git("add", "a")
        git("commit", "-qm", "one")
        sha = git("rev-parse", "HEAD")
        trial.check_checkout(sha, repo)
        for wrong in (sha[:12], "0" * 40, "HEAD", ""):
            with self.assertRaises(trial.Refused):
                trial.check_checkout(wrong, repo)
        (repo / "b").write_text("not in it")
        with self.assertRaises(trial.Refused):
            trial.check_checkout(sha, repo)

    def test_the_model_must_be_there(self):
        class Tags(BaseHTTPRequestHandler):
            log_message = lambda *a: None  # noqa: E731

            def do_GET(self):
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b'{"models":[{"name":"qwen3:14b"}]}')
        server = HTTPServer(("127.0.0.1", 0), Tags)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        at = f"http://127.0.0.1:{server.server_port}"
        trial.check_model("qwen3:14b", at)
        with self.assertRaises(trial.Refused):
            trial.check_model("qwen3", at)
        server.shutdown()
        server.server_close()
        with self.assertRaises(trial.Refused):
            trial.check_model("qwen3:14b", at)


class AtTheRig(unittest.TestCase):
    def test_a_name_must_name_one_device(self):
        it = mock.Mock()
        it.devices.return_value = {"1": "Telefon", "2": "pc", "3": "pc"}
        it.grant.side_effect = [200, 503]
        typed, said = iter(["adgang telefon", "adgang pc", "adgang ur", "adgang", "fratag Telefon", "hjælp", "stop"]), []
        trial.at_the_rig(it, say=said.append, read=lambda _p: next(typed))
        self.assertEqual(it.grant.call_args_list, [mock.call("1", give=True), mock.call("1", give=False)])
        self.assertIn("  Gjort.", said)
        self.assertTrue(any("Ikke bekræftet (503)" in line for line in said))


def free():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


if __name__ == "__main__":
    unittest.main(verbosity=1)
