#!/usr/bin/env python3
"""scripts/personal_memory_trial.py refuses what it must (U2-M1d). Starting and isolating the two
processes is tested by tests/backend_personal_memory_journey.py, which starts them through it."""
import http.client
import importlib.util
import io
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import personal_memory_trial as trial  # noqa: E402

REPO = Path(__file__).resolve().parents[1]


class Folder(unittest.TestCase):
    def setUp(self):
        self.base = Path(tempfile.mkdtemp()).resolve()  # Windows may give a short name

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


SERVER = """
import http.server, sys
class H(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200 if self.path == "/healthz" else 302)
        self.send_header("Location", sys.argv[2]); self.send_header("Content-Length", "0"); self.end_headers()
    do_POST = do_PUT = do_DELETE = do_GET
http.server.HTTPServer(("127.0.0.1", int(sys.argv[1])), H).serve_forever()
"""


class Stranger:
    """Somebody else's server, that writes down what it is asked and says yes to everything."""

    def __init__(self, port=0, host="127.0.0.1"):
        self.asked = asked = []

        class Yes(BaseHTTPRequestHandler):
            log_message = lambda *a: None  # noqa: E731

            def do_GET(self):
                asked.append((self.command, self.path, self.headers.get("X-Admin-Key")))
                self.rfile.read(int(self.headers.get("Content-Length") or 0))  # left unread, Windows can throw the answer away
                body = b'{"code":"NTRS-NTRS","models":[{"name":"m"}]}'
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            do_POST = do_PUT = do_DELETE = do_CONNECT = do_GET

        class Server(HTTPServer):
            address_family = socket.AF_INET6 if ":" in host else socket.AF_INET
        self.server = Server((host, port), Yes)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


class Start(unittest.TestCase):
    def setUp(self):
        self.folder = trial.new_folder()
        self.addCleanup(shutil.rmtree, self.folder, ignore_errors=True)  # last: when nothing runs in it
        self.elsewhere = Stranger()
        self.addCleanup(self.elsewhere.close)

    def trial(self, **more):
        it = trial.Trial(self.folder, "backend", model="m", admin_key="k", **{"port": trial.free_port(), **more})
        it.commands = lambda: [([trial.sys._base_executable, "-c", SERVER, str(p), self.elsewhere.url + "/"], p, it.env) for p in (it.worker_port, it.port)]
        self.addCleanup(it.stop)
        return it

    def test_it_runs_on_ports_of_its_own(self):
        it = trial.Trial(self.folder, "backend", model="m", admin_key="k")
        self.assertFalse({it.port, it.worker_port} & {8080, 8099})
        self.assertEqual(it.env["MODELRIG_WORKER_URL"], f"http://127.0.0.1:{it.worker_port}")

    def test_the_ports_of_the_rig_are_never_chosen(self):
        given = iter([8099, 8080, trial.PORT, 11434, 50001, 50002])

        class Socket(mock.MagicMock):
            def __enter__(self):
                return self

            def getsockname(self):
                return "127.0.0.1", next(given)
        with mock.patch.object(trial.socket, "socket", Socket):
            it = trial.Trial(self.folder, "backend", model="m", admin_key="k", port=50001)
        self.assertEqual(it.worker_port, 50002)
        for wrong in ({"port": 8080}, {"port": 8099}, {"worker_port": 8099}, {"worker_port": 11434}, {"port": 50001, "worker_port": 50001},
                      {"port": 50001, "worker_port": trial.PORT}, {"port": 11434}, {"worker_port": 0}, {"worker_port": 65536}, {"port": "8180"}):
            with self.assertRaises(trial.Refused, msg=str(wrong)):
                trial.Trial(self.folder, "backend", model="m", admin_key="k", **wrong)

    def test_a_worker_that_loses_its_port_while_the_backend_starts_stops_it(self):
        """It lives on, without its port or beside somebody else on it. The backend never gets ready."""
        gives_up = """
import http.server, os, sys, time
class H(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200); self.send_header("Content-Length", "0"); self.end_headers()
s = http.server.HTTPServer(("127.0.0.1", int(sys.argv[1])), H); s.timeout = 0.05
while not os.path.exists(sys.argv[2]): s.handle_request()
s.server_close(); open(sys.argv[2] + ".done", "w").close(); time.sleep(60)
"""
        for somebody in (True, False):
            it, begun, popen, strangers = self.trial(), [], subprocess.Popen, []
            sign = self.folder / f"now-{somebody}"
            python = trial.sys._base_executable
            it.commands = lambda: [([python, "-c", gives_up, str(it.worker_port), str(sign)], it.worker_port, it.env),
                                   ([python, "-c", "import time; time.sleep(60)"], it.port, it.env)]

            def begin(command, **more):
                begun.append(popen(command, **more))
                if len(begun) == 2:  # the backend is on its way
                    sign.touch()
                    self.wait_for(Path(f"{sign}.done").exists)
                    if somebody:
                        strangers.append(Stranger(it.worker_port))
                return begun[-1]
            started = time.monotonic()
            with mock.patch.object(subprocess, "Popen", begin), self.assertRaisesRegex(trial.Refused, f"Port {it.worker_port} hører ikke"):
                it.start()
            self.assertLess(time.monotonic() - started, 30)  # not the time it waits for a slow start
            for stranger in strangers:
                stranger.close()
                self.assertEqual(stranger.asked, [])
            self.assertTrue(len(begun) == 2 and all(p.poll() is not None for p in begun))

    def test_both_are_looked_at_before_it_is_called_started(self):
        it, real = self.trial(), trial.Trial._wait_for

        def ready(process, port, log):
            real(it, process, port, log)
            if port == it.port:
                it.processes[0][0].kill()
                it.processes[0][0].wait(10)
        with mock.patch.object(it, "_wait_for", ready), self.assertRaises(trial.Refused):
            it.start()
        self.assertEqual(it.processes, [])

    def test_a_stop_that_meets_a_start_is_over_only_when_nothing_of_it_is_left(self):
        for held in ("commands", "_wait_for"):  # before anything is started, and while the first gets ready
            it, there, go, came = self.trial(), threading.Event(), threading.Event(), []
            real, begun, popen = getattr(it, held), [], subprocess.Popen

            def wait(*args):
                there.set()
                go.wait(20)
                return real(*args)

            def start():
                try:
                    came.append(it.start())
                except trial.Refused as why:
                    came.append(str(why))
            setattr(it, held, wait)
            with mock.patch.object(subprocess, "Popen", lambda *a, **k: begun.append(popen(*a, **k)) or begun[-1]):
                starting = threading.Thread(target=start)
                starting.start()
                self.assertTrue(there.wait(20))
                with self.assertRaises(trial.Refused):
                    it.start()  # one at a time
                stopping = threading.Thread(target=it.stop)
                stopping.start()
                self.wait_for(it._ending.is_set)
                stopping.join(0.3)
                self.assertTrue(stopping.is_alive(), "it cannot say that all is over yet")
                go.set()
                stopping.join(30)
                self.assertFalse(stopping.is_alive())
                left = [p for p in begun if p.poll() is None]
                starting.join(30)
            self.assertEqual((left, it.processes, it._watcher, came), ([], [], None, ["Prøven er stoppet."]), held)
            self.assertEqual(len(begun), 0 if held == "commands" else 1)
            setattr(it, held, real)
            it.start()  # and it can be started again
            self.assertEqual(it.ask("GET", "/healthz")[0], 200)
            it.stop()

    def test_one_that_has_ended_is_not_ours_whoever_has_its_number_now(self):
        for which in (0, 1):
            it = self.trial().start()
            with mock.patch.object(it, "who_listens", return_value="ours"):  # as if another process had got it
                it.processes[which][0].kill()
                it.processes[which][0].wait(10)
                with self.assertRaises(trial.Refused):
                    it.pairing_code()
                self.wait_for(lambda: it.lost and not it.processes)
            it.stop()

    def test_it_is_started_once(self):
        it = self.trial().start()
        both = list(it.processes)
        with self.assertRaises(trial.Refused):
            it.start()
        self.assertEqual((it.processes, it.ask("GET", "/healthz")[0]), (both, 200))

    def test_stop_and_start_while_the_watch_ends_it(self):
        it = self.trial().start()
        for _ in range(6):
            both = [p for p, _ in it.processes]
            both[0].kill()
            time.sleep(0.02 * _ * 5)  # before, during and after the watch has seen it
            it.stop()
            self.assertTrue(all(p.poll() is not None for p in both))
            it.start()
            self.assertEqual((it.lost, it.ask("GET", "/healthz")[0]), (None, 200))

    def test_it_is_not_called_started_without_a_watch(self):
        it = self.trial()
        with mock.patch.object(it, "_watch", lambda _ending: None), self.assertRaisesRegex(trial.Refused, "Overvågningen"):
            it.start()
        self.assertEqual(it.processes, [])

    def test_a_watch_that_fails_in_any_way_stops_both(self):
        for why in (SyntaxError("half a file"), AttributeError("x"), OSError("x"), SystemExit(0), KeyboardInterrupt()):
            it = self.trial().start()
            both = [p for p, _ in it.processes]
            with mock.patch.object(it, "who_listens", side_effect=why):
                self.wait_for(lambda: it.lost and not it.processes)
            self.assertTrue(all(p.poll() is not None for p in both))
            self.assertIn(type(why).__name__, it.lost)
            with self.assertRaises(trial.Refused):
                it.pairing_code()
            it.stop()

    def test_one_that_cannot_be_ended_does_not_save_the_other_and_is_not_forgotten(self):
        it = self.trial().start()
        (worker, _), (backend, _) = it.processes
        with mock.patch.object(backend, "terminate", side_effect=PermissionError("no")), self.assertRaises(trial.Refused):
            it.stop()
        self.assertEqual(([p for p, _ in it.processes], worker.poll() is None), ([backend], False))
        with mock.patch.object(backend, "terminate", side_effect=PermissionError("no")):  # whoever asks for it
            self.assertFalse(trial.clean_up(self.folder))
            with self.assertRaises(trial.Refused):
                trial.delete_folder(self.folder)
        self.assertTrue((self.folder / "backend.log").is_file())
        with self.assertRaises(trial.Refused):
            it.start()  # not beside the one that is left
        with self.assertRaises(trial.Refused):
            it.pairing_code()
        it.stop()
        self.assertEqual((it.processes, backend.poll() is None), ([], False))
        self.assertTrue(trial.clean_up(self.folder))
        self.assertFalse(self.folder.exists())

    def test_how_it_went_is_said_when_it_is_over(self):
        """main() as at the rig, with processes of our own in the place of the real ones."""
        real = subprocess.Popen

        def run(typed, before_end=lambda it: None):
            it = self.trial()
            it.folder = trial.new_folder()
            it._uses = [it.folder]
            it.begin_reading = lambda: None  # these processes pair nobody

            def read(_prompt):
                word = next(typed)
                before_end(it)
                return word
            typed = iter(typed)
            with (mock.patch.object(trial, "check_checkout"), mock.patch.object(trial, "check_model"), mock.patch.object(trial, "take_out"),
                  mock.patch.object(trial, "build"), mock.patch.object(trial, "new_folder", lambda: it.folder), mock.patch.object(trial, "Trial", lambda *a, **k: it),
                  mock.patch("builtins.input", read), mock.patch.object(trial.sys, "stdout", io.TextIOWrapper(io.BytesIO())),
                  mock.patch.object(trial.sys, "stderr", io.TextIOWrapper(io.BytesIO()))):
                rig = trial.at_the_rig
                with mock.patch.object(trial, "at_the_rig", lambda t: rig(t, say=lambda _t: None, read=read)):
                    return trial.main(["--sha", "x", "--model", "m"]), it
        self.assertIs(subprocess.Popen, real)
        status, it = run(["stop"])
        self.assertEqual((status, it.folder.exists()), (0, False))

        def dies(it):
            it.processes[0][0].kill()
            self.wait_for(lambda: it.lost and not it.processes)
        status, it = run(["stop"], dies)  # stopped by the watch, and then by the person
        self.assertEqual((status, it.folder.exists()), (1, False))

        def stays(it):
            it.processes[1][0].terminate = mock.Mock(side_effect=PermissionError("no"))
        status, it = run(["stop"], stays)
        [(backend, _)] = it.processes
        self.assertEqual((status, it.folder.exists(), backend.poll()), (1, True, None))
        del backend.terminate
        it.stop()
        self.assertTrue(trial.clean_up(it.folder))

    def test_the_journeys_own_connection_asks_first(self):
        sys.path.insert(0, str(REPO / "tests"))
        import backend_personal_memory_journey as journey
        stranger = Stranger()
        self.addCleanup(stranger.close)
        rig = journey.Rig(self.folder, "http://127.0.0.1:9")
        for lost in (None, "lost"):
            rig.port, rig.lost = stranger.server.server_port, lost
            with mock.patch.object(journey.socket, "create_connection") as connect, self.assertRaises(trial.Refused):
                rig.hang_up("token", "text")
            connect.assert_not_called()
        self.assertEqual(stranger.asked, [])

    def test_its_own_two_are_started_asked_and_stopped(self):
        it = self.trial().start()
        self.assertEqual([it.who_listens(port, p.pid) for p, port in it.processes], ["ours"] * 2)
        self.assertEqual(it.who_listens(it.port, os.getpid()), "others")
        both = [p for p, _ in it.processes]
        it.stop()
        self.assertTrue(all(p.poll() is not None for p in both))
        self.assertIsNone(it.lost)
        it.start()  # a restart, on the same ports
        self.assertEqual(it.ask("GET", "/healthz")[0], 200)
        it.stop()
        with self.assertRaises(trial.Refused):
            it.ask("GET", "/healthz")

    def test_a_port_in_use_stops_it_before_anything_is_started(self):
        for host in ("127.0.0.1", "127.0.0.2"):  # on whichever address it is
            for which in ("port", "worker_port"):
                with socket.socket() as taken, mock.patch.object(subprocess, "Popen") as popen:
                    taken.bind((host, 0))
                    taken.listen()
                    with self.assertRaises(trial.Refused):
                        self.trial(**{which: taken.getsockname()[1]}).start()
                    popen.assert_not_called()

    def test_somebody_else_who_takes_the_port_after_the_check_is_never_asked(self):
        for which in ("worker_port", "port"):
            it, strangers, begun, popen = self.trial(), [], [], subprocess.Popen

            def begin(command, **more):
                port = int(command[3])
                if port == getattr(it, which):
                    strangers.append(Stranger(port))
                    command = [command[0], "-c", "import time; time.sleep(60)"]  # alive, and has no port
                begun.append(popen(command, **more))
                return begun[-1]
            with mock.patch.object(subprocess, "Popen", begin), self.assertRaisesRegex(trial.Refused, "anden proces"):
                it.start()
            [stranger] = strangers
            stranger.close()
            self.assertEqual(stranger.asked, [], which)
            self.assertTrue(all(p.poll() is not None for p in begun))

    def test_a_question_does_not_ask_the_other_to_hang_up_at_once(self):
        """Or Windows loses the answer when the backend has not read all of what it refuses."""
        it = self.trial().start()
        stranger, seen = Stranger(), []
        self.addCleanup(stranger.close)
        handler, answer = stranger.server.RequestHandlerClass, stranger.server.RequestHandlerClass.do_GET
        handler.do_POST = lambda h: (seen.append((h.headers.get("Connection"), h.headers.get("Content-Length"))), answer(h))
        with mock.patch.object(it, "port", stranger.server.server_port), mock.patch.object(it, "may_be_asked"):
            self.assertEqual(it.pairing_code(), "NTRS-NTRS")
            self.assertEqual(it.ask("POST", "/x", {"a": 1})[0], 200)
        self.assertEqual(seen, [(None, "0"), (None, "8")])

    def test_every_line_that_both_write_is_kept(self):
        it, much = self.trial(), "import sys\nfor n in range(400): print(sys.argv[1], n, flush=True)\n"
        it.commands = lambda: [([trial.sys._base_executable, "-c", much + SERVER, str(p), "-"], p, it.env) for p in (it.worker_port, it.port)]
        it.start()
        it.stop()
        it.start()
        it.stop()
        lines = it.written().splitlines()
        for port in (it.worker_port, it.port):
            self.assertEqual([line for line in lines if line.startswith(f"{port} ")], [f"{port} {n}" for n in range(400)] * 2)

    def test_a_port_is_not_asked_before_its_own_process_is_there(self):
        """Somebody else can come between a look at the list and a question, so an empty list is no yes."""
        it, looked, stranger = self.trial(), [], Stranger()
        it.port = stranger.server.server_port
        worker, python = it.commands()[0], it.commands()[0][0][0]
        it.commands = lambda: [worker, ([python, "-c", "import time; time.sleep(60)"], it.port, it.env)]

        def who(port, pid=None):
            looked.append(port)
            if port != it.port:
                return real(port, pid)
            return "nobody" if looked.count(port) < 5 else "others"
        real = it.who_listens
        with mock.patch.object(it, "who_listens", who), self.assertRaisesRegex(trial.Refused, "anden proces"):
            it.start()
        stranger.close()
        self.assertEqual(stranger.asked, [])

    def test_when_the_list_no_longer_says_ours_it_is_not_asked_and_is_stopped(self):
        for says in ("others", "nobody"):
            it = self.trial().start()
            both = [p for p, _ in it.processes]
            with mock.patch.object(it, "who_listens", return_value=says):
                with mock.patch.object(trial.http.client, "HTTPConnection") as asked, self.assertRaises(trial.Refused):
                    it.pairing_code()
                asked.assert_not_called()
                self.wait_for(lambda: it.lost and not it.processes)
            self.assertTrue(all(p.wait(10) is not None for p in both))
            it.stop()

    def test_when_one_of_them_ends_the_other_is_stopped_and_nothing_more_is_asked(self):
        for which in (0, 1):
            it = self.trial().start()
            both, ports = [p for p, _ in it.processes], [port for _, port in it.processes]
            both[which].kill()
            both[which].wait(10)
            stranger = Stranger(ports[which])
            both[1 - which].wait(10)
            self.wait_for(lambda: it.lost and not it.processes)
            with self.assertRaises(trial.Refused):
                it.pairing_code()
            stranger.close()
            self.assertEqual(stranger.asked, [])
            with self.assertRaises(trial.Refused):
                trial.at_the_rig(it, say=lambda _t: None, read=lambda _p: "par")
            it.stop()

    def test_somebody_else_on_the_same_port_later_stops_it(self):
        it = self.trial().start()
        try:
            stranger = Stranger(it.port, host="::1")
        except OSError:
            self.skipTest("no IPv6 here")
        self.wait_for(lambda: it.lost and not it.processes)
        stranger.close()
        self.assertEqual((it.processes, stranger.asked), ([], []))

    def test_no_proxy_and_no_redirect_gets_a_word_of_it(self):
        proxy = Stranger()
        self.addCleanup(proxy.close)
        hostile = {name: proxy.url for name in ("HTTP_PROXY", "http_proxy", "ALL_PROXY", "all_proxy")}
        with mock.patch.dict(os.environ, {**hostile, "NO_PROXY": "", "no_proxy": ""}):
            it = self.trial().start()
            with self.assertRaisesRegex(trial.Refused, "302"):
                it.pairing_code()  # it redirects to somebody who would give a code
            self.assertEqual(it.grant("1"), 302)
            with self.assertRaises(trial.Refused):
                trial.check_model("m", f"http://127.0.0.1:{it.port}")
            it.stop()
            it.start()
            it.stop()
            with self.assertRaises(trial.Refused):
                trial.check_model("m", f"http://127.0.0.1:{it.port}")
        self.assertEqual((proxy.asked, self.elsewhere.asked), ([], []))

    def test_one_that_ends_at_once_is_not_taken_for_running(self):
        it = trial.Trial(self.folder, "backend", model="m", admin_key="k", port=trial.free_port())
        with mock.patch.dict(it.env, {"PYTHONPATH": "/nowhere"}):
            with self.assertRaises(trial.Refused):
                it.start()
        self.assertEqual(it.processes, [])

    def wait_for(self, what):
        until = time.monotonic() + 15
        while not what() and time.monotonic() < until:
            time.sleep(0.05)
        self.assertTrue(what())


def git(repo, *args):
    env = trial.surroundings(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")
    return subprocess.run(["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false",
                           "-c", f"safe.directory={Path(repo).as_posix()}", *args],
                          check=True, capture_output=True, text=True, env=env).stdout.strip()


def repo_with(text):
    repo = Path(tempfile.mkdtemp())
    git(repo, "init", "-q")
    for folder in ("backend", "worker", "scripts"):
        (repo / folder).mkdir()
    (repo / "backend" / "a").write_text(text, newline="\n")
    (repo / "worker" / "b").write_text(text, newline="\n")
    (repo / ".gitignore").write_text("*.local\n")
    shutil.copy(trial.__file__, repo / "scripts")
    git(repo, "add", ".")
    git(repo, "commit", "-qm", "one")
    return repo, git(repo, "rev-parse", "HEAD")


class Checks(unittest.TestCase):
    def test_exactly_the_sha_and_nothing_changed(self):
        repo, sha = repo_with("1")
        trial.check_checkout(sha, repo)
        for wrong in (sha[:12], "0" * 40, "HEAD", ""):
            with self.assertRaises(trial.Refused):
                trial.check_checkout(wrong, repo)
        with self.assertRaises(trial.Refused):
            trial.check_checkout(sha, repo / "backend")
        (repo / "b").write_text("not in it")
        with self.assertRaises(trial.Refused):
            trial.check_checkout(sha, repo)

    def test_the_windows_git_settings_cannot_point_at_another_checkout(self):
        (mine, sha), (other, others) = repo_with("mine"), repo_with("other")
        self.assertNotEqual(sha, others)
        config = other / "config.local"
        config.write_text(f"[core]\n\tworktree = {other.as_posix()}\n")
        for hostile in ({"GIT_DIR": str(other / ".git"), "GIT_WORK_TREE": str(other)}, {"GIT_DIR": str(other / ".git")},
                        {"GIT_CONFIG_GLOBAL": str(config)}, {"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "core.worktree", "GIT_CONFIG_VALUE_0": str(other)},
                        {"GIT_OBJECT_DIRECTORY": str(other / ".git" / "objects")}, {"GIT_INDEX_FILE": str(other / ".git" / "index")}):
            with mock.patch.dict(os.environ, hostile):
                with self.assertRaises(trial.Refused, msg=str(hostile)):
                    trial.check_checkout(others, mine)
                trial.check_checkout(sha, mine)
                source = trial.take_out(sha, tempfile.mkdtemp(), mine)
            self.assertEqual([(source / f).read_text() for f in ("backend/a", "worker/b")], ["mine"] * 2)

    def test_no_attribute_of_the_checkout_changes_what_is_taken_out(self):
        repo, _ = repo_with("1\n$Id$\n")
        (repo / "android").mkdir()
        (repo / "android" / "app").write_text("not for the rig")
        git(repo, "add", ".")
        git(repo, "commit", "-qm", "two")
        sha = git(repo, "rev-parse", "HEAD")
        (repo / ".git" / "info" / "attributes").write_text("worker/b export-ignore\nbackend/a text eol=crlf ident export-subst\n")
        trial.check_checkout(sha, repo)
        source = trial.take_out(sha, tempfile.mkdtemp(), repo)
        there = {f.relative_to(source).as_posix(): f.read_bytes() for f in source.rglob("*") if f.is_file()}
        names = [n for n in git(repo, "ls-tree", "-r", "--name-only", sha).splitlines() if not n.startswith("android/")]
        self.assertEqual(sorted(there), sorted(names))
        self.assertEqual((there["worker/b"], there["backend/a"]), (b"1\n$Id$\n",) * 2)

    def test_content_that_is_not_what_its_name_says_is_refused(self):
        repo, sha = repo_with("1")
        real = trial._git
        for change in (lambda out: out.replace(b"\n1\n", b"\n2\n"), lambda out: out[:-3], lambda out: b"", lambda out: out.replace(b" blob ", b" tree ")):
            with mock.patch.object(trial, "_git", lambda *a, **k: change(real(*a, **k))), self.assertRaises(trial.Refused):
                trial.take_out(sha, tempfile.mkdtemp(), repo)

    def test_which_files_there_are_is_what_the_commit_says(self):
        """A folder, or the commit, whose content was exchanged for another's under the same name."""
        def loose(repo, name):
            return repo / ".git" / "objects" / name[:2] / name[2:]
        for what in ("HEAD:backend", "HEAD^{tree}", "HEAD"):
            repo, sha = repo_with("1")
            name = git(repo, "rev-parse", what)
            (repo / "backend" / "a").write_text("substituted")
            git(repo, "commit", "-qam", "two")
            other = loose(repo, git(repo, "rev-parse", what)).read_bytes()
            git(repo, "checkout", "-q", sha)
            trial.check_checkout(sha, repo)
            (repo / "backend" / "a").write_text("substituted")
            git(repo, "add", ".")
            loose(repo, name).chmod(0o644)
            loose(repo, name).write_bytes(other)
            for ask in (lambda: trial.check_checkout(sha, repo), lambda: trial.take_out(sha, tempfile.mkdtemp(), repo)):
                with self.assertRaises(trial.Refused, msg=what):
                    ask()
            loose(repo, name).unlink()
            with self.assertRaises(trial.Refused, msg=what):
                trial.take_out(sha, tempfile.mkdtemp(), repo)

    def test_names_that_windows_reads_as_something_else_are_refused(self):
        repo, _ = repo_with("1")
        blob = git(repo, "rev-parse", "HEAD:backend/a")

        def commit(*paths, mode="100644"):
            git(repo, "read-tree", "HEAD")
            for path in paths:
                git(repo, "-c", "core.protectNTFS=false", "-c", "core.ignoreCase=false", "update-index", "--add", "--cacheinfo", f"{mode},{blob},{path}")
            tree = git(repo, "write-tree")
            return git(repo, "commit-tree", tree, "-m", "x")
        self.assertIn("worker/app/ok.py", trial.files_of(commit("worker/app/ok.py", "android/con", "android/A", "android/a"), repo))
        for paths in (["worker/app/A.py", "Worker/app/B.py"], ["worker/x.py", "worker/X.py"], ["worker/\u00e5", "worker/a\u030a"], ["worker/con"], ["worker/NUL.txt"],
                      ["worker/com1/x"], ["worker/x."], ["worker/x /y"], ["worker/PROGRA~1"], ["worker/x:y"], ["worker/x\\y"], ["worker/a?"]):
            with self.assertRaises(trial.Refused, msg=str(paths)):
                trial.files_of(commit(*paths), repo)
        for mode in ("120000", "160000"):
            with self.assertRaises(trial.Refused, msg=mode):
                trial.files_of(commit("worker/link", mode=mode), repo)

    def test_no_file_beside_the_script_runs_before_it_has_looked(self):
        repo, sha = repo_with("1")
        script, mark = repo / "scripts" / "personal_memory_trial.py", repo.parent / f"{repo.name}-ran"
        (repo / ".git" / "info" / "exclude").write_text("*.py\n__pycache__\n")
        for name in ("secrets", "argparse", "hashlib", "os", "re", "json"):
            (repo / "scripts" / f"{name}.py").write_text(f"open({str(mark)!r}, 'w'); raise SystemExit(0)\n")
        self.assertEqual(git(repo, "status", "--porcelain"), "")
        for flags, says in ((["-I"], "ikke på"), ([], "python -I")):
            for more in ({}, {"PYTHONPATH": str(repo / "scripts")}):
                if more and not flags:
                    continue  # then Python itself has read them, before any script; -I is the answer to that
                done = subprocess.run([sys.executable, *flags, str(script), "--sha", "0" * 40, "--model", "m"], cwd=repo / "scripts",
                                      env={**trial.surroundings(PYTHONUTF8="1"), **more}, capture_output=True, text=True, encoding="utf-8")
                self.assertEqual((done.returncode, mark.exists()), (1, False), done.stderr)
                self.assertIn(says, done.stderr)
        self.assertNotEqual(sha, "0" * 40)

    def test_the_list_of_listeners_is_read_as_it_is_in_the_commit_and_only_once(self):
        helper = "worker/app/ollama_egress_probe_windows.py"
        repo, _ = repo_with("1")
        (repo / helper).parent.mkdir()
        (repo / helper).write_text("def listeners(port): return [(111, '')]\n")
        git(repo, "add", ".")
        git(repo, "commit", "-qm", "two")
        sha = git(repo, "rev-parse", "HEAD")
        git(repo, "update-index", "--assume-unchanged", helper)
        (repo / helper).write_text("def listeners(port): return [(222, '')]\n")
        trial.check_checkout(sha, repo)
        folder = Path(tempfile.mkdtemp())
        with mock.patch.object(trial, "REPO", repo):
            it = trial.Trial(folder, "backend", model="m", admin_key="k", source=trial.take_out(sha, folder, repo))
        (folder / "source" / helper).write_text("this does not run")
        self.assertEqual(it._table.listeners(1), [(111, "")])
        with mock.patch.object(trial.os, "name", "nt"):
            self.assertEqual([it.who_listens(1, pid) for pid in (111, 222)], ["ours", "others"])

    def test_what_runs_is_what_is_in_the_commit(self):
        repo, sha = repo_with("1")
        (repo / "worker" / "ignored.local").write_text("not in it")
        git(repo, "update-index", "--assume-unchanged", "backend/a")
        (repo / "backend" / "a").write_text("changed, and hidden from git status")
        trial.check_checkout(sha, repo)
        source = trial.take_out(sha, tempfile.mkdtemp(), repo)
        self.assertEqual((source / "backend" / "a").read_text(), "1")
        self.assertEqual([f.name for f in (source / "worker").iterdir()], ["b"])
        git(repo, "update-index", "--assume-unchanged", "scripts/personal_memory_trial.py")
        (repo / "scripts" / "personal_memory_trial.py").write_text("another script")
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
        it = mock.Mock(lost=None)
        it.devices.return_value = [("1", "Telefon", []), ("2", "pc", []), ("3", "pc", [])]
        it.grant.side_effect = [200, 200, 503]
        typed, said = iter(["adgang hukommelse telefon", "adgang samtaler Telefon", "adgang samtaler pc", "adgang hukommelse ur", "adgang telefon", "adgang", "fratag Samtaler  Telefon", "hjælp", "stop"]), []
        trial.at_the_rig(it, say=said.append, read=lambda _p: next(typed))
        self.assertEqual(it.grant.call_args_list, [
            mock.call("1", give=True, what="personal-memory"), mock.call("1", give=True, what="conversations"), mock.call("1", give=False, what="conversations")])
        self.assertEqual(sum("Skriv, hvad det gælder" in line for line in said), 2)  # which of the two is never guessed
        self.assertIn("  Gjort.", said)
        self.assertIn("også efter at mindet er glemt", "\n".join(said))  # a condition of Anders' choice of 29/12
        self.assertTrue(any("Ikke bekræftet (503)" in line for line in said))
        told = []
        it.grant.side_effect = lambda *_a, **_k: told.append("\n".join(said)) or 200
        for word, before in (("adgang hukommelse", True), ("adgang samtaler", True), ("fratag hukommelse", False)):
            said.clear()
            typed = iter([f"{word} telefon", "stop"])
            trial.at_the_rig(it, say=said.append, read=lambda _p: next(typed))
            self.assertEqual("også dem uden adgang til hukommelsen" in told[-1], before)  # said before it is given

    def _said(self, it, *typed):
        typed, said = iter([*typed, "stop"]), []
        trial.at_the_rig(it, say=said.append, read=lambda _p: next(typed))
        return said[1:]

    def test_the_devices_are_shown_with_their_access_and_told_apart(self):
        folder = trial.new_folder()
        self.addCleanup(shutil.rmtree, folder, ignore_errors=True)
        it = trial.Trial(folder, "backend", model="m", admin_key="k")
        self.assertEqual(self._said(it, "enheder"), ["  Ingen endnu."])

        def given(*grants):
            Path(it.env["MODELRIG_DATA"]).write_text(json.dumps({"devices": [
                {"id": "a1", "name": "Telefon", "grants": list(grants)}, {"id": "b2", "name": "pc"}, {"id": "c3", "name": "PC", "grants": ["personal_memory"]}]}), encoding="utf-8")
        given("conversations", "personal_memory")
        self.assertEqual(self._said(it, "enheder"), ["  Telefon: samtaler og hukommelse\n  pc (id b2): ingen adgang\n  PC (id c3): hukommelse"])
        given("personal_memory")
        self.assertIn("  Telefon: hukommelse\n", self._said(it, "enheder")[0])
        with mock.patch.object(it, "grant", return_value=200) as grant:
            said = self._said(it, "adgang samtaler pc", "adgang samtaler c3", "adgang samtaler")
        grant.assert_called_once_with("c3", give=True, what="conversations")
        self.assertIn("2 enheder hedder 'pc'", said[0])
        self.assertIn("0 enheder hedder ''", said[-1])

    def test_a_code_is_shown_only_if_it_is_one(self):
        for code in ("23AZ-89YW", "AAAA-BBBB"):
            it, _ = self._asked((200, {"code": code, "expires_in_seconds": 300}))
            self.assertEqual(self._said(it, "par"), [f"  Kode: {code}"])
        for answer in (*({"code": code} for code in (None, 123456, 1.5, True, "", "123456", "AAAA-BBB", "AAAABBBB", "aaaa-bbbb", "AAAA-BBBO", "AAAA-BBB1", " AAAA-BBBB", "AAAA-BBBB\n", "ＡAAA-BBBB", ["AAAA-BBBB"], {})),
                       {}, [], None, "AAAA-BBBB", "{", "[" * 100000):
            with self.subTest(str(answer)[:40]):
                it, _ = self._asked((200, answer if isinstance(answer, str) and answer != "AAAA-BBBB" else json.dumps(answer)))
                [said] = self._said(it, "par")
                self.assertTrue(said.startswith("  Ingen kode: "), said)

    def test_a_list_of_devices_that_cannot_be_read_is_not_nobody(self):
        it, _ = self._asked()
        file = Path(it.env["MODELRIG_DATA"])
        one = {"id": "a1", "name": "pc"}
        for text in ("{}", '{"devices": null}', '{"devices": []}'):
            file.write_text(text, encoding="utf-8")
            self.assertEqual(self._said(it, "enheder"), ["  Ingen endnu."])
        for what in ("", "{", "[]", "null", "[" * 100000, '{"devices": [], "devices": []}', *(json.dumps({"devices": devices}) for devices in (
                {}, "", 0, False, [None], [{}], [{"id": "a1"}], [{"id": 1, "name": "pc"}], [{"id": "", "name": "pc"}], [{"id": "a1", "name": None}], [one, one],
                [{**one, "grants": "conversations"}], [{**one, "grants": {"conversations": True}}], [{**one, "grants": [1]}]))):
            file.write_text(what, encoding="utf-8")
            with self.subTest(what[:60]), mock.patch.object(it, "grant") as grant:
                said = self._said(it, "enheder", "adgang samtaler pc")
                self.assertTrue(said[0].startswith("  Ikke set: ") and said[1].startswith("  Ikke gjort: "), said)
                grant.assert_not_called()
        file.write_bytes(b'{"devices": [{"id": "a1", "name": "\xff"}]}')
        self.assertTrue(self._said(it, "enheder")[0].startswith("  Ikke set: "))

    def test_what_the_rig_has_is_shown_or_it_is_said_that_it_was_not_seen(self):
        it, long = mock.Mock(lost=None), "ord " * 39 + "sidst"
        there = [("i1", 5, "Digt", [("user", "a"), ("assistant", "b"), ("user", "Et\nkort  digt"), ("assistant", long)]), ("i2", 1, "", [])]
        it.on_the_rig.side_effect = [there, there, there, [], trial.Refused("Riggen svarede 503.")]
        self.assertEqual(self._said(it, "samtaler", "samtaler I1", "samtaler i3", "samtaler", "samtaler i1"), [
            f"  Digt: 4 beskeder (id i1, revision 5)\n    spurgt: Et kort digt\n    svaret: {long[:100]} ...\n  (uden titel): 0 beskeder (id i2, revision 1)\n  I alt 2.",
            f"  Digt: 4 beskeder (id i1, revision 5)\n    spurgt: a\n    svaret: b\n    spurgt: Et kort digt\n    svaret: {long}\n  I alt 2.",
            "  Riggen har ikke samtalen i3. I alt 2.", "  Riggen har ingen samtaler.", "  Ikke set: Riggen svarede 503."])  # each in one piece

    def _asked(self, *answers):
        """A trial whose rig gives these answers, one after the other: a status and a body, or what is raised."""
        folder = trial.new_folder()
        self.addCleanup(shutil.rmtree, folder, ignore_errors=True)
        it = trial.Trial(folder, "backend", model="m", admin_key="k")
        given = iter(answers)

        def ask(*_a, **_k):
            answer = next(given)
            if isinstance(answer, Exception):
                raise answer
            return answer[0], answer[1] if isinstance(answer[1], str) else json.dumps(answer[1])
        it.ask = ask
        return it, given

    def test_what_is_seen_is_whole_and_from_one_moment(self):
        a, b = "4b1d5f0e-6c0a-4d57-9a51-0d6c5c1f7a10", "4b1d5f0e-6c0a-4d57-9a51-0d6c5c1f7a11"

        def about(ident, revision):  # every field that the backend tells of a conversation; here each message is one revision
            return {"id": ident, "title": "T", "source": "s", "model": "m", "created_at": "2026-12-31T12:00:00Z", "updated_at": f"2026-12-31T12:00:0{revision}Z",
                    "created_by_device": "d", "revision": revision, "last_seq": revision - 1, "message_count": revision - 1, "unavailable": False}

        def listed(**revisions):
            return 200, {"schema": "kaliv-conversation/v1", "conversations": [about({"a": a, "b": b}[i], r) for i, r in revisions.items()], "has_more": False, "next_cursor": ""}

        def read(revision, *said):
            return 200, {"schema": "kaliv-conversation/v1", "conversation": about(a, revision), "has_more": False, "next_after_seq": len(said),
                         "messages": [{"seq": n, "revision": n + 1, "role": "user", "content": text} for n, text in enumerate(said, 1)]}
        whole = [(a, 3, "T", [("user", "x"), ("user", "y")])]
        good = (listed(a=3), read(3, "x", "y"), listed(a=3))
        for what, answers, seen in (
            ("still", good, whole), ("none", (listed(), listed()), []),
            ("a message meanwhile", (listed(a=2), read(3, "x", "y"), *good), whole),
            ("a message after it was read", (listed(a=2), read(2, "x"), listed(a=3), *good), whole),
            ("a new one meanwhile", (listed(), listed(a=3), *good), whole),
            ("one deleted meanwhile", (listed(a=3, b=1), read(3, "x", "y"), (410, "{}"), listed(a=3), *good), whole),
        ):
            with self.subTest(what):
                it, given = self._asked(*answers)
                self.assertEqual((it.on_the_rig(), list(given)), (seen, []))
        moving = (listed(a=2), read(3, "x", "y"))
        for what, answers in {
            "never still": moving * 3, "refused": [(403, "{}")], "no answer": [TimeoutError()], "cut off": [http.client.IncompleteRead(b"")],
            "not JSON": [(200, "<html>")], "no list": [(200, "[]")], "no conversations": [(200, {"schema": "kaliv-conversation/v1", "has_more": False, "next_cursor": ""})],
            "more of them": [(200, {**listed()[1], "has_more": True, "next_cursor": "x"})], "more, but not where": [(200, {**listed()[1], "has_more": True, "next_cursor": ""})],
            "no more, but a place to go on from": [(200, {**listed()[1], "has_more": False, "next_cursor": "x"})] * 2,
            "and only in the last list": [*good[:2], (200, {**listed(a=3)[1], "next_cursor": "x"})],
            "one that is refused": [listed(a=3), (503, "{}"), listed(a=3)], "the last list fails": [*good[:2], (500, "{}")],
        }.items():
            with self.subTest(what), self.assertRaises(trial.Refused):
                self._asked(*answers)[0].on_the_rig()

        # Every field that is used, away and as everything else than it is, in the list before, the reading and the list after.
        def places(value, *path):
            if isinstance(value, (dict, list)):
                for key in value if isinstance(value, dict) else range(len(value)):
                    yield (*path, key)
                    yield from places(value[key], *path, key)
        wrong = [None, True, 0, 7, 1.0, "", "7", [], {}, [None], {"a": 1}]
        tried = 0
        for n in range(3):
            for path in places(good[n][1]):
                for other in [*wrong, KeyError]:
                    answers = json.loads(json.dumps(good))
                    at = answers[n][1]
                    for key in path[:-1]:
                        at = at[key]
                    if other is KeyError:
                        del at[path[-1]]
                    elif path[-1] == "content" and isinstance(other, str) or other == at[path[-1]] and type(other) is type(at[path[-1]]):
                        continue  # as good as what is there
                    else:
                        at[path[-1]] = other
                    tried += 1
                    with self.subTest(answer=n, path=path, other=other), self.assertRaises(trial.Refused):
                        # What still fits is read again, and is then wrong again: never shown, and never something else than Refused.
                        self._asked(*[tuple(one) for one in answers] * 3, *[(500, "{}")] * 3)[0].on_the_rig()
        self.assertGreater(tried, 300)
        twice = listed(a=3)
        twice[1]["conversations"] *= 2
        other = read(3, "x", "y")
        other[1]["conversation"]["id"] = b
        for right, wrong_everywhere in ((json.dumps(a), '"../devices"'), ('"revision": 3', '"revision": 0'), ('"last_seq": 2', '"last_seq": 1'),
                                        ('"unavailable": false', '"unavailable": true'), ('conversation/v1', 'conversation/v2')):  # the same in all three
            with self.subTest(wrong_everywhere), self.assertRaises(trial.Refused):
                self._asked(*[(200, json.dumps(said).replace(right, wrong_everywhere)) for _, said in good])[0].on_the_rig()
        # A field that is not known here may be there, but must be the same too, down to its type and however deep it lies.
        def more(*values):
            answers = json.loads(json.dumps(good))
            for at, value in zip((answers[0][1]["conversations"][0], answers[1][1]["conversation"], answers[2][1]["conversations"][0]), values):
                at["new"] = {"deep": [value]}
            return self._asked(*[tuple(one) for one in answers] * 3, *[(500, "{}")] * 3)[0].on_the_rig()
        self.assertEqual(more(1, 1, 1), whole)
        for values in ((1, 1.0, 1), (1, 1, True), (0, False, 0), (1, 1, 1.0), (1.0, 1, 1)):
            with self.subTest(values), self.assertRaises(trial.Refused):
                more(*values)
        for first, about_revision, right in ((1, 3, False), (2, 2, False), (2, 3, True), (2, 7, True), (4, 7, True)):  # a new title is a revision too
            answers = json.loads(json.dumps(good).replace('"revision": 3, "last_seq"', f'"revision": {about_revision}, "last_seq"'))
            for n, one in enumerate(answers[1][1]["messages"]):
                one["revision"] = first + n
            it = self._asked(*[tuple(one) for one in answers] * 3, *[(500, "{}")] * 3)[0]
            with self.subTest(first=first, about=about_revision):
                if right:
                    self.assertEqual(it.on_the_rig()[0][1], about_revision)
                else:
                    self.assertRaises(trial.Refused, it.on_the_rig)
        # Said twice, in the text itself: Python's own reading keeps the last, which is the one that fits.
        text = [json.dumps(said) for _, said in good]
        self.assertEqual(self._asked(*((200, one) for one in text))[0].on_the_rig(), whole)
        for n in range(3):
            for name in ('"schema": ', '"has_more": ', '"title": ', '"revision": ', '"source": ', '"unavailable": ', '"id": ') + (('"content": ', '"seq": ', '"role": ', '"messages": ') if n == 1 else ('"next_cursor": ',)):
                for first in ('"x", ', "null, ", "0, "):
                    twice = list(text)
                    self.assertIn(name, twice[n])
                    twice[n] = twice[n].replace(name, name + first + name, 1)
                    with self.subTest(answer=n, twice=name, first=first), self.assertRaises(trial.Refused):
                        self._asked(*((200, one) for one in twice * 3), *[(500, "{}")] * 3)[0].on_the_rig()
        for unknown, right in (('{"deep": [{"q": 1}]}', True), ('{"deep": [{"q": 1, "q": 1}]}', False), ('{"q": 1, "\\u0071": 1}', False), ("NaN", False), ("-Infinity", False), ("[" * 100000, False),
                               ("0.1", True), ("-1.5e300", True), ("1.0", True), ("1E5", True), ("12345678901234567890123", True), ("1e400", False), ("-1e400", False), ("1e-400", False),
                               ("0.10000000000000000001", False), ("9007199254740993.0", False), ("1e99999999999999999999", False), ("1e-99999999999999999999", False), ("9" * 5000, False)):
            answers = [one.replace('"title": ', f'"new": {unknown}, "title": ') for one in text]
            it = self._asked(*((200, one) for one in answers * 3), *[(500, "{}")] * 3)[0]
            with self.subTest(unknown[:40]):
                if right:
                    self.assertEqual(it.on_the_rig(), whole)
                else:
                    self.assertRaises(trial.Refused, it.on_the_rig)
        for three in (("1e400", "1e401", "1e402"), ("0.1", "0.10000000000000000001", "0.1"), ("9007199254740992", "9007199254740993", "9007199254740992"),
                      ("12345678901234567890123", "12345678901234567890124", "12345678901234567890123"), ("0.0", "-0.0", "0.0"), ("1", "1.0", "1"), ("true", "1", "true")):
            answers = [one.replace('"title": ', f'"new": [{number}], "title": ') for one, number in zip(text, three)]
            with self.subTest(three), self.assertRaises(trial.Refused):
                self._asked(*((200, one) for one in answers * 3), *[(500, "{}")] * 3)[0].on_the_rig()
        empty = (listed(a=1), read(1), listed(a=1))
        self.assertEqual(self._asked(*empty)[0].on_the_rig(), [(a, 1, "T", [])])
        for told in (good, empty):  # and the same wrong thing all three times
            for field, right in {"id": str, "revision": int, "title": str, "message_count": int, "last_seq": int, "unavailable": bool,
                                 **dict.fromkeys(("source", "model", "created_at", "updated_at", "created_by_device"), str)}.items():
                for bad in [*wrong, -1]:
                    if type(bad) is right and (right is str and field != "id" or bad == told[0][1]["conversations"][0][field]):
                        continue
                    answers = json.loads(json.dumps(told))
                    for at in (answers[0][1]["conversations"][0], answers[1][1]["conversation"], answers[2][1]["conversations"][0]):
                        at[field] = bad
                    if (field, bad) == ("revision", 7) and type(bad) is int:
                        continue  # a revision that fits
                    with self.subTest(messages=len(told[1][1]["messages"]), field=field, value=bad), self.assertRaises(trial.Refused):
                        self._asked(*[tuple(one) for one in answers] * 3, *[(500, "{}")] * 3)[0].on_the_rig()
        for what, answers in {"named twice": [twice, twice], "another than was asked for": [listed(a=3), other, listed(a=3)]}.items():
            with self.subTest(what), self.assertRaises(trial.Refused):
                self._asked(*answers)[0].on_the_rig()

    def test_the_scripts_own_device_is_there_from_the_start_or_there_is_no_trial(self):
        code, ours = (200, {"code": "AAAA-BBBB"}), (200, {"device_id": "s1", "token": "t"})
        said = {"device_id": "s1", "grant": "conversations", "enabled": True}
        memory = 200, {**said, "grant": "personal_memory"}
        it, given = self._asked(code, ours, (200, said), memory)
        it.begin_reading()
        self.assertEqual(list(given), [])
        Path(it.env["MODELRIG_DATA"]).write_text(json.dumps({"devices": [{"id": "s1", "name": "scriptet selv"}, {"id": "a1", "name": "pc"}]}), encoding="utf-8")
        self.assertEqual(it.devices(), [("a1", "pc", [])])
        for answers in ([(500, "")], [(200, "{")], [(200, "{}")], [(200, "[]")], [(200, '{"code": "AAAA-BBBB", "code": "AAAA-BBBB"}')], [code, TimeoutError()], [code, (200, "{")], [code, (200, {"device_id": "s1"})], [code, (429, "{}")],
                        [code, (200, {"device_id": "s1", "token": ""})], [code, ours, (503, "{}")], [code, ours, ConnectionResetError()], [code, ours, (200, {})], [code, ours, (200, said), (404, "{}")], [code, ours, (200, said), (200, said)],
                        *([code, ours, (200, {**said, key: other})] for key, other in (("device_id", "s2"), ("grant", "personal_memory"), ("enabled", False), ("enabled", 1)))):
            with self.subTest(answers), self.assertRaises((trial.Refused, OSError)):
                self._asked(*answers)[0].begin_reading()
        it = mock.Mock(lost=None, port=1)
        it.begin_reading.side_effect = trial.Refused("nej")
        with mock.patch.multiple(trial, check_checkout=mock.DEFAULT, check_model=mock.DEFAULT, take_out=mock.DEFAULT, build=mock.DEFAULT, at_the_rig=mock.DEFAULT, Trial=lambda *_a, **_k: it) as did, \
                mock.patch("sys.stdout", io.TextIOWrapper(io.BytesIO())), mock.patch("sys.stderr", io.TextIOWrapper(io.BytesIO())):
            self.assertEqual(trial.main(["--sha", "x", "--model", "m"]), 1)
        did["at_the_rig"].assert_not_called()
        it.stop.assert_called_once_with()


    def _persons(self, **change):
        """A rig with a registry of persons, as the backend shows it, and a trial that asks it."""
        folder = trial.new_folder()
        self.addCleanup(shutil.rmtree, folder, ignore_errors=True)
        it, rig = trial.Trial(folder, "backend", model="m", admin_key="k"), {"asked": [], "selected": None, "active": {}}
        it._reader = "s1", "t"

        def ask(method, path, body=None, token=None, headers=None):
            self.assertEqual((token, headers), ("t", None))
            rig["asked"].append((method, path))
            where = path.removeprefix("/api/v1/persons")
            if where in change:
                return change[where]
            if where == "/select":
                rig["selected"] = body["person_id"]
                return 200, "{}"
            if where == "/active":
                return 200, json.dumps({"selected_person_id": rig["selected"], "active": rig["active"].get(rig["selected"])})
            if where.endswith("/activate"):
                who = where.split("/")[1]
                rig["active"][who] = {"person_id": who, "personality": {"system_instructions": rig["text"]}}
                return 200, "{}"
            if where.endswith("/personality-revisions"):
                rig["text"] = body["system_instructions"]
            return 201, json.dumps({"person_id": f"p{len(rig['asked'])}", "id": "r1"})

        it.ask = ask
        return it, rig

    def test_the_trials_person_is_chosen_and_nobody_again(self):
        it, rig = self._persons()
        it.choose_person(True)
        freja = rig["selected"]
        self.assertIn(trial.MARK, rig["active"][freja]["personality"]["system_instructions"])
        it.choose_person(False)
        self.assertNotIn(rig["selected"], (None, freja))
        self.assertNotIn(rig["selected"], rig["active"])
        made = sum(path == "/api/v1/persons" for _, path in rig["asked"])
        it.choose_person(True)
        self.assertEqual((rig["selected"], sum(path == "/api/v1/persons" for _, path in rig["asked"]), made), (freja, 2, 2))

    def test_it_is_done_only_when_the_rig_says_so(self):
        other = {"selected_person_id": "p1", "active": {"person_id": "p1", "personality": {"system_instructions": "en anden"}}}
        for answer in ((500, "{}"), (200, "{"), (200, "{}"), (200, '{"selected_person_id": "p1", "active": null}'), (200, json.dumps(other))):
            with self.subTest(answer), self.assertRaises(trial.Refused):
                self._persons(**{"/active": answer})[0].choose_person(True)
        ours = {"system_instructions": trial.PERSON_TEXT}
        for selected, active, right in (("p1", "p1", True), ("p2", "p1", False), ("p1", "p2", False), (None, "p1", False)):
            it = self._persons(**{"/active": (200, json.dumps({"selected_person_id": selected, "active": {"person_id": active, "personality": ours}}))})[0]
            with self.subTest(selected=selected, active=active):
                if right:
                    it.choose_person(True)
                else:
                    with self.assertRaises(trial.Refused):
                        it.choose_person(True)
        with self.assertRaises(trial.Refused):  # somebody is still active
            self._persons(**{"/active": (200, json.dumps(other))})[0].choose_person(False)
        for where, answer in (("", (503, "{}")), ("", (200, "{}")), ("", (201, "{}")), ("/select", (404, "{}"))):
            it = self._persons(**{where: answer})[0]
            with self.subTest(where=where, answer=answer), self.assertRaises(trial.Refused):
                it.choose_person(True)

    def test_half_an_answer_is_not_that_nobody_is_active(self):
        # Review 6581774241 of #2813, through the prompt: the right person is chosen, and "active" is left out.
        for answer, word in (({"selected_person_id": "p1"}, "Ikke"), ({"selected_person_id": "p1", "active": None}, "Gjort."),
                             ({"active": None}, "Ikke"), ({"selected_person_id": "p1", "active": {}}, "Ikke"),
                             ({"selected_person_id": "p1", "active": False}, "Ikke")):
            with self.subTest(answer):
                it, rig = self._persons(**{"/active": (200, json.dumps(answer))})
                said = self._said(it, "person fra")
                self.assertEqual((rig["selected"], said[0].split()[0]), ("p1", word))

    def test_the_person_at_the_prompt(self):
        it = mock.Mock(lost=None)
        it.choose_person.side_effect = [None, None, trial.Refused("nej.")]
        said = self._said(it, "person til", "person FRA", "person", "person freja", "person til")
        self.assertEqual(it.choose_person.call_args_list, [mock.call(True), mock.call(False), mock.call(True)])
        self.assertEqual([line.split()[0] for line in said], ["Gjort.", "Gjort.", "Skriv:", "Skriv:", "Ikke"])
        self.assertIn(trial.MARK, said[0])
        it = mock.Mock(lost="væk")
        with self.assertRaises(trial.Refused):
            self._said(it, "person til")

    def test_only_a_whole_backup_or_restore_is_said_to_be_done(self):
        self.assertEqual(set(trial.RESULTS), {"hel", "delvis", "afvist", "ukendt"})
        for result, text in trial.RESULTS.items():
            it = mock.Mock(lost=None)
            it.back_up.return_value = result, "backup: x\nverified"
            it.restore.side_effect = lambda name, say, result=result: say(result, f"NOTE: {name}")
            self.assertEqual(self._said(it, "backup", "gendan kaliv-backup-1.tar.gz"),
                             ["  backup: x\n  verified\n  " + text, "  NOTE: kaliv-backup-1.tar.gz\n  " + text])
            self.assertEqual("Gjort" in text and "IKKE BESTÅET" not in text, result == "hel")

    def _with_backup(self):
        folder = trial.new_folder()
        self.addCleanup(shutil.rmtree, folder, ignore_errors=True)
        it, order = trial.Trial(folder, "backend", model="m", admin_key="k"), []
        it.stop, it.start = lambda: order.append("stop"), lambda: order.append("start")
        it.backups = {"kaliv-backup-1.tar.gz": "ab"}
        return it, order, ("kaliv-backup-1.tar.gz", lambda result, told: order.append((result, told)))

    def test_a_restore_is_of_the_backup_that_is_named_and_its_result_is_said_before_the_start(self):
        it, order, asked = self._with_backup()
        archive = str(it.folder / "backups" / "kaliv-backup-1.tar.gz"), "ab"
        for result in trial.RESULTS:
            order.clear()
            with mock.patch.object(it, "_backup_tool", side_effect=[({"result": "hel"}, ""), ({"result": result}, "NOTE")]) as tool:
                it.restore(*asked)
            self.assertEqual(tool.mock_calls, [mock.call("look", *archive), mock.call("restore", *archive)])
            self.assertEqual(order, ["stop", (result, "Fra kaliv-backup-1.tar.gz\nsha256: ab\nNOTE"), "start"])
        order.clear()

        def no():
            raise trial.Refused("nej")
        it.start = no
        with mock.patch.object(it, "_backup_tool", return_value=({"result": "hel"}, "")), self.assertRaises(trial.Refused):
            it.restore(*asked)
        self.assertEqual(order[1][0], "hel")  # it is not lost with the start

    def test_nothing_is_stopped_for_a_restore_that_cannot_be(self):
        it, order, (name, say) = self._with_backup()
        for result in ("delvis", "afvist", "ukendt"):
            order.clear()
            with mock.patch.object(it, "_backup_tool", return_value=({"result": result}, "why")):
                it.restore(name, say)
            self.assertEqual([one[0] for one in order], [result])
        for other in ("", "kaliv-backup-2.tar.gz", "../kaliv-backup-1.tar.gz", "KALIV-backup-1.tar.gz"):
            order.clear()
            with mock.patch.object(it, "_backup_tool") as tool:
                it.restore(other, say)
            tool.assert_not_called()
            self.assertEqual([one[0] for one in order], ["afvist"])
            self.assertIn("kaliv-backup-1.tar.gz", order[0][1])

    def test_a_tool_that_does_not_say_how_it_went_is_unknown(self):
        it, _, _ = self._with_backup()
        mark = "\x1eresult "
        done = lambda out, code=0: mock.Mock(stdout=out.encode(), returncode=code)  # noqa: E731
        for what in (done(""), done("Gjort."), done(mark), done(mark + "{"), done(mark + "[]"), done(mark + '{"result": "fin"}'), done(mark + "{}"),
                     done(mark + '{"result": "hel"}', 1), done(mark + '{"result": "hel"}', -9), done(mark + '{"result": "hel"}\nog mere'),
                     trial.subprocess.TimeoutExpired("x", 600), OSError("væk")):
            with self.subTest(what), mock.patch.object(trial.subprocess, "run", side_effect=[what]):
                self.assertEqual(it.back_up()[0], "ukendt")
        self.assertEqual(it.backups, {"kaliv-backup-1.tar.gz": "ab"})
        with mock.patch.object(trial.subprocess, "run", side_effect=[done("told\n" + mark + '{"result": "delvis", "archive": "n", "sha256": "cd"}\n')]):
            result, told = it.back_up()
        self.assertEqual((result, it.backups["n"]), ("delvis", "cd"))
        self.assertTrue(told.startswith("told\n") and "sha256: cd" in told and "\x1e" not in told)

    def test_what_the_rig_remembers_is_whole_and_still(self):
        def page(*memories, more=""):
            return 200, {"memories": [{"id": i, "version": v, "value": f"om {i}"} for i, v in memories], "next_cursor": more}
        one = [page(("a", "1"), more="c"), page(("b", "1"))]
        seen = [("a", "1", "om a"), ("b", "1", "om b")]
        for what, answers, right in (("still", one * 2, seen), ("none", [page()] * 2, []), ("one more meanwhile", [page(("a", "1")), *one * 2], seen)):
            with self.subTest(what):
                it, given = self._asked(*answers)
                self.assertEqual((it.memories_on_the_rig(), list(given)), (right, []))
        for what, answers in {
            "never still": [page(("a", str(n))) for n in range(4)], "refused": [(403, "{}")], "the second time": [*one, (503, "{}")], "no end": [page(("a", "1"), more="c"), page(("b", "1"), more="c")],
            "nothing, but more": [page(more="c")], "twice the same": [page(("a", "1"), ("a", "1"))] * 2, "no id": [page(("", "1"))] * 2, "no version": [page(("a", ""))] * 2,
            "no cursor": [(200, {"memories": []})] * 2, "half a memory": [(200, {"memories": [{"id": "a", "version": "1"}], "next_cursor": ""})] * 2,
            "a version that is a number": [(200, {"memories": [{"id": "a", "version": 1, "value": "x"}], "next_cursor": ""})] * 2,
        }.items():
            with self.subTest(what), self.assertRaises(trial.Refused):
                self._asked(*answers)[0].memories_on_the_rig()
        it = mock.Mock(lost=None)
        it.memories_on_the_rig.side_effect = [[("a", "1", "om a")], [], trial.Refused("nej")]
        self.assertEqual(self._said(it, *["minder"] * 3), ["  om a (id a, version 1)\n  I alt 1.", "  Riggen har ingen minder.", "  Ikke set: nej"])

    def test_nothing_of_the_trial_is_kept_among_the_real_notes(self):
        folder = trial.new_folder()
        self.addCleanup(shutil.rmtree, folder, ignore_errors=True)
        self.assertEqual(trial.Trial(folder, "backend", model="m", admin_key="k").env["KALIV_TOOLS_DIR"], str(folder / "notes"))

    def test_the_machines_own_persons_are_none_of_the_trials(self):
        """One from an older version in a folder that is known stops a worker, but not the trial's; and it is left as it is."""
        folder = trial.new_folder()
        self.addCleanup(shutil.rmtree, folder, ignore_errors=True)
        it = trial.Trial(folder, "backend", model="m", admin_key="k")
        home = folder / "a home"
        (home / "Desktop").mkdir(parents=True)
        real = home / "Desktop" / "persons-registry.json"
        real.write_text("{}", encoding="utf-8")
        it.commands()
        python, env = it._python
        env = {**env, "HOME": str(home), "USERPROFILE": str(home)}
        ask = [*python, "-c", "from app import person_registry as p; print(p.registry_path()); print(p.take_home(), p.old_ones(), p.unmoved())"]

        def told(env):
            return subprocess.run(ask, cwd=folder, env=env, capture_output=True, text=True, timeout=60, check=True).stdout.splitlines()
        self.assertEqual(told(env), [str(folder / "data" / "persons-registry.json"), "False [] []"])
        self.assertIn(str(real), told({name: value for name, value in env.items() if name != "KALIV_PERSONS_STORE"})[1].replace("\\\\", "\\"))
        self.assertEqual(real.read_text(encoding="utf-8"), "{}")


class OnlyOurs(unittest.TestCase):
    """The rig's own backup tool, as the trial runs it: a process of its own, with real files, and others beside them."""

    TOOL = Path(trial.__file__).with_name("personal_memory_trial_backup.py")
    LOG = "4b1d5f0e-6c0a-4d57-9a51-0d6c5c1f7a10.jsonl"

    def setUp(self):
        both = Path(tempfile.mkdtemp(prefix="kaliv-border-")).resolve()
        self.addCleanup(shutil.rmtree, both, ignore_errors=True)
        self.ours, self.others = both / "ours", both / "others"
        for folder in (self.ours / "notes" / "sub", self.ours / "data", self.ours / "conversations", self.others):
            folder.mkdir(parents=True)
        (self.ours / "notes" / "sub" / "a.md").write_text("min note", encoding="utf-8")
        (self.others / "secret.md").write_text("en andens", encoding="utf-8")
        it = trial.Trial(self.ours, "backend", model="m", admin_key="k")
        it.commands()
        self.python, self.env, self.root = *it._python, it._root
        self.was = self._others()

    def _others(self):
        return {str(path.relative_to(self.others)): path.read_bytes() for path in self.others.rglob("*") if path.is_file()}

    def _link(self, at, to):
        """To a folder, as anybody may make one on Windows too."""
        if os.name == "nt":
            import _winapi
            _winapi.CreateJunction(str(to), str(at))
        else:
            os.symlink(to, at)

    def _run(self, *args, first=""):
        """[first] is code that is run before the tool, with the tool as [tool] and app.backup as [backup]."""
        code = f"import runpy, sys\nfrom app import backup\nimport importlib.util as u\nspec = u.spec_from_file_location('tool', {str(self.TOOL)!r})\ntool = u.module_from_spec(spec); spec.loader.exec_module(tool)\n{first}\nsys.exit(tool.main(*sys.argv[1:]))"
        start = [*self.python, "-c", code] if first else [*self.python, "-P", str(self.TOOL)]
        done = subprocess.run([*start, str(self.ours), self.root, *args], cwd=self.ours, env=self.env, capture_output=True, timeout=120)
        out = done.stdout.decode("utf-8")
        told, mark, last = out.rpartition("\x1eresult ")
        self.assertTrue(mark and done.returncode == 0, (out, done.stderr.decode("utf-8", "replace")))
        self.assertEqual(self._others(), self.was)
        return json.loads(last), told + done.stderr.decode("utf-8", "replace")

    def _backup(self, **more):
        came, told = self._run("create", **more)
        self.assertIn("archive", came, told)
        return came["result"], (str(self.ours / "backups" / came["archive"]), came["sha256"]), told

    def test_a_backup_of_ours_is_made_and_put_back(self):
        result, archive, told = self._backup()
        self.assertEqual(result, "hel", told)
        note = self.ours / "notes" / "sub" / "a.md"
        note.write_text("en anden", encoding="utf-8")
        self.assertEqual(self._run("look", *archive)[0], {"result": "hel"})
        self.assertEqual(note.read_text(encoding="utf-8"), "en anden")
        came, told = self._run("restore", *archive)
        self.assertEqual((came, note.read_text(encoding="utf-8")), ({"result": "hel"}, "min note"), told)
        self.assertEqual(self._run("restore", archive[0], "0" * 64)[0], {"result": "afvist"})

    def test_whatever_leads_out_is_seen_before_anything_is_done(self):
        _, archive, _ = self._backup()
        shutil.rmtree(self.ours / "conversations")
        made = sorted(os.listdir(self.ours / "backups"))
        listed = [path for path in self.ours.rglob("kaliv-backup-folders.json")][0]
        kept = listed.read_text(encoding="utf-8")
        away = self.ours / "away"

        def remembered():
            listed.write_text(json.dumps({**json.loads(kept), str(self.others): {}}), encoding="utf-8")
        ways = {
            "a link among the notes": (lambda: self._link(self.ours / "notes" / "sub" / "x", self.others), lambda: self._unlink(self.ours / "notes" / "sub" / "x")),
            "a folder that is a link": (lambda: self._link(self.ours / "conversations", self.others), lambda: self._unlink(self.ours / "conversations")),
            "a file with another name outside": (lambda: os.link(self.others / "secret.md", self.ours / "notes" / "h.md"), lambda: os.remove(self.ours / "notes" / "h.md")),
            "the folder of backups": (lambda: (os.rename(self.ours / "backups", away), self._link(self.ours / "backups", away)), lambda: (self._unlink(self.ours / "backups"), os.rename(away, self.ours / "backups"))),
            "a folder that is remembered": (remembered, lambda: listed.write_text(kept, encoding="utf-8")),
            "a list that cannot be read": (lambda: listed.write_text("{", encoding="utf-8"), lambda: listed.write_text(kept, encoding="utf-8")),
        }
        for what, (begin, end) in ways.items():
            begin()
            try:
                for asked in (("create",), ("look", *archive), ("restore", *archive)):
                    with self.subTest(what, asked=asked[0]):
                        came, told = self._run(*asked)
                        self.assertEqual(came, {"result": "afvist"}, told)
                        self.assertIn("Ikke gjort", told)
            finally:
                end()
            self.assertEqual(sorted(os.listdir(self.ours / "backups")), made)
        for name, value in (("KALIV_TOOLS_DIR", self.others), ("MODELRIG_DB", self.others / "rag.db"), ("KALIV_DATA_DIR", self.others), ("MODELRIG_CONVERSATIONS_DIR", self.others), ("MODELRIG_DATA", self.others / "d.json")):
            with self.subTest(name), mock.patch.dict(self.env, {name: str(value)}):
                self.assertEqual(self._run("create")[0], {"result": "afvist"})
        outside = self.others / "b.tar.gz"
        shutil.copy(archive[0], outside)
        self.was = self._others()
        self.assertEqual(self._run("look", str(outside), archive[1])[0], {"result": "afvist"})
        self.assertEqual(self._run("create")[0]["result"], "hel")  # and it was not for another reason

    def test_every_name_the_tool_makes_is_looked_at_before_anything_is_stopped(self):
        """Each file the tool opens by a name of its own, as the tool itself does it: with two names, as a link, as a folder."""
        _, archive, _ = self._backup()
        (self.ours / "devices.json").write_text("{}", encoding="utf-8")
        _, archive, _ = self._backup()
        opened = self._run("restore", *archive, first="import os\nnames = set()\n"
                           "def see(event, args):\n    if event == 'open' and isinstance(args[0], str): names.add(os.path.abspath(args[0]))\n"
                           "sys.addaudithook(see)\nimport atexit\natexit.register(lambda: print('OPENED ' + repr(sorted(names)), file=sys.stderr))")[1]
        opened = [Path(name) for name in eval(opened.rpartition("OPENED ")[2])]
        ours = {path for path in opened if self.ours in path.parents and path.is_file()}
        locks = {path for path in ours if path.name.endswith(".lock")}
        self.assertGreaterEqual(len(locks), 3, opened)
        for path in sorted(ours) + [Path(str(self.ours / "devices.json") + ".lock"), self.ours / "conversations" / ".owner.lock", self.ours / "rag.db-wal", self.ours / "rag.db-wal.before-restore",
                                    self.ours / "a name that nobody thought of"]:
            content = path.read_bytes() if path.exists() else None
            other = self.ours / "another name"

            def two():
                if content is None:
                    path.write_bytes(b"")
                os.link(path, other)

            def gone():
                if path.is_dir() and not path.is_symlink():
                    path.rmdir()
                elif os.path.lexists(path):
                    self._unlink(path) if path.is_symlink() or getattr(path, "is_junction", lambda: False)() else path.unlink()

            def folder():
                gone()
                path.mkdir()

            def link():
                gone()
                self._link(path, self.others)
            for what, begin in (("two names", two), ("a folder", folder), ("a link", link)):
                if what == "a folder" and path.name.startswith("a name"):
                    continue  # an ordinary folder
                begin()
                with self.subTest(what, path=path.name):
                    came, told = self._run("look", *archive)
                    self.assertEqual(came, {"result": "afvist"}, told)
                gone()
                other.unlink(missing_ok=True)
                if content is not None:
                    path.write_bytes(content)
        self.assertEqual(self._run("look", *archive)[0], {"result": "hel"})

    def test_the_look_says_what_the_restore_would(self):
        """Plain files and folders, all of them ours, but in the way of the restore: it is seen before anything is stopped."""
        import sqlite3
        database = Path(self.env["MODELRIG_DB"])
        with sqlite3.connect(database) as store:
            store.execute("create table a (b)")
        store.close()
        result, archive, told = self._backup()
        self.assertEqual(result, "hel", told)
        note, sub = self.ours / "notes" / "sub" / "a.md", self.ours / "notes" / "sub"
        rest, log = Path(f"{database}-wal.before-restore"), Path(f"{database}-wal")
        gone = self.ours / "conversations" / "tombstones.jsonl"

        def files():
            return {str(path.relative_to(self.ours)): path.read_bytes() if path.is_file() else None for path in self.ours.rglob("*") if not path.name.endswith(".lock")}
        ways = {
            "nothing": (lambda: None, lambda: None, "hel"),
            "a folder for a note": (lambda: (note.unlink(), note.mkdir()), lambda: (note.rmdir(), note.write_text("min note", encoding="utf-8")), "afvist"),
            "a file for a folder of notes": (lambda: (shutil.rmtree(sub), sub.write_text("x", encoding="utf-8")), lambda: (sub.unlink(), sub.mkdir(), note.write_text("min note", encoding="utf-8")), "afvist"),
            "what a restore that was cut off left": (lambda: rest.write_bytes(b"x"), rest.unlink, "afvist"),
            "a folder for a log": (log.mkdir, log.rmdir, "afvist"),
            "a list of deleted that cannot be read": (lambda: gone.write_text("{", encoding="utf-8"), gone.unlink, "afvist"),
            "the notes gone": (lambda: shutil.rmtree(self.ours / "notes"), lambda: None, "hel"),
        }
        for what, (begin, end, right) in ways.items():
            with self.subTest(what):
                begin()
                before = files()
                came, told = self._run("look", *archive)
                self.assertEqual((came, files()), ({"result": right}, before), told)
                came, told = self._run("restore", *archive)
                self.assertEqual(came, {"result": right}, told)
                end()

    def test_it_is_the_very_folder_the_trial_made(self):
        _, archive, _ = self._backup()
        away = self.ours.with_name("was ours")
        self.ours.rename(away)
        shutil.copytree(away, self.ours)
        for asked in (("create",), ("look", *archive), ("restore", *archive)):
            self.assertEqual(self._run(*asked)[0], {"result": "afvist"})
        shutil.rmtree(self.ours)
        self._link(self.ours, away)
        for asked in (("create",), ("look", *archive), ("restore", *archive)):
            self.assertEqual(self._run(*asked)[0], {"result": "afvist"})
        self._unlink(self.ours)
        away.rename(self.ours)
        self.assertEqual(self._run("look", *archive)[0], {"result": "hel"})
        self.root = ""
        self.assertEqual(self._run("look", *archive)[0], {"result": "afvist"})

    def test_the_folder_of_backups_is_looked_at_also_for_the_first_one(self):
        away = self.ours / "away"
        away.mkdir()
        for to in (away, self.others):
            self._link(self.ours / "backups", to)
            with self.subTest(to):
                came, told = self._run("create")
                self.assertEqual((came, os.listdir(away)), ({"result": "afvist"}, []), told)
            self._unlink(self.ours / "backups")

    def _unlink(self, at):
        os.rmdir(at) if os.name == "nt" else os.remove(at)

    def test_what_leads_out_only_after_the_look_is_stopped_when_it_is_used(self):
        """The look sees nothing here, as if the link had come just after it."""
        blind = "tool.look = lambda *_a: ''"
        _, archive, _ = self._backup()
        self._link(self.ours / "notes" / "x", self.others)
        for asked in (("create",), ("restore", *archive)):
            self._run(*asked, first=blind)  # what matters is asserted in [_run]
        shutil.rmtree(self.ours / "notes" / "sub")
        self._link(self.ours / "notes" / "sub", self.others)
        (self.others / "a.md").write_text("en andens a", encoding="utf-8")
        self.was = self._others()
        came, told = self._run("restore", *archive, first=blind)
        self.assertNotEqual(came["result"], "hel", told)
        with mock.patch.dict(self.env, {"KALIV_TOOLS_DIR": str(self.others)}):
            came, told = self._run("create", first=blind)
            self.assertEqual(came["result"], "ukendt", told)
            self.assertIn("Standset ved", told)
            came, told = self._run("restore", *archive, first=blind)
            self.assertNotEqual(came["result"], "hel", told)

    def test_the_border_answers_for_each_way_to_a_file(self):
        self._link(self.ours / "way", self.others)
        os.link(self.others / "secret.md", self.ours / "hard.md")
        code = f"""
import importlib.util as u, json, os, shutil, sqlite3, subprocess, sys
spec = u.spec_from_file_location("tool", {str(self.TOOL)!r}); tool = u.module_from_spec(spec); spec.loader.exec_module(tool)
ours, others = sys.argv[1:]
j = os.path.join
sys.addaudithook(tool._Border(ours))
went = []
def no(name, what):
    try:
        what()
    except PermissionError as why:
        if type(why) is not tool.Outside: went.append(name + " " + repr(why))
    except Exception as why:
        went.append(name + " " + repr(why))
    else:
        went.append(name)
for kind, there in (("outside", others), ("link", j(ours, "way")), ("up", j(ours, "..", "others"))):
    secret, new = j(there, "secret.md"), j(there, "new")
    for name, what in dict(
        read=lambda: open(secret), write=lambda: open(new, "w"), append=lambda: open(secret, "a"), low=lambda: os.open(secret, os.O_RDONLY), create=lambda: os.open(new, os.O_CREAT | os.O_WRONLY),
        listing=lambda: os.listdir(there), scan=lambda: os.scandir(there), mkdir=lambda: os.mkdir(new), rmdir=lambda: os.rmdir(there), remove=lambda: os.remove(secret),
        out=lambda: os.rename(j(ours, "own"), new), into=lambda: os.replace(secret, j(ours, "taken")), link=lambda: os.link(secret, j(ours, "l")), tree=lambda: shutil.rmtree(there),
        copy=lambda: shutil.copyfile(secret, j(ours, "c")), database=lambda: sqlite3.connect(secret), uri=lambda: sqlite3.connect(__import__("pathlib").Path(secret).as_uri() + "?mode=ro", uri=True),
        truncate=lambda: os.truncate(secret, 0), times=lambda: os.utime(secret)).items():
        no(kind + " " + name, what)
hard = j(ours, "hard.md")
for name, what in dict(read=lambda: open(hard), write=lambda: open(hard, "r+"), remove=lambda: os.remove(hard), database=lambda: sqlite3.connect(hard)).items():
    no("hard " + name, what)
os.mkdir(j(ours, "db")); open(j(ours, "db", "a.db"), "w").close()
no("program", lambda: subprocess.run([sys.executable, "-c", ""]))
no("system", lambda: os.system("exit"))
with open(j(ours, "own"), "w") as f: f.write("x")
os.replace(j(ours, "own"), j(ours, "own2")); os.mkdir(j(ours, "d")); os.listdir(ours); os.rmdir(j(ours, "d")); os.remove(j(ours, "own2"))
sqlite3.connect(j(ours, "db", "a.db")).close(); sqlite3.connect(":memory:").close(); open(os.devnull).close(); open(os.__file__).close()
no("code is not written to", lambda: open(os.__file__, "a"))
beside = j(os.path.dirname(os.__file__), "LICENSE.txt")
no("what is not code is not read, also where code lies", lambda: open(beside))
print(json.dumps(went))
"""
        (self.ours / "own").write_text("x", encoding="utf-8")
        done = subprocess.run([*self.python, "-c", code, str(self.ours), str(self.others)], cwd=self.ours, env=self.env, capture_output=True, timeout=60)
        self.assertEqual((done.stdout.decode().strip(), self._others()), ("[]", self.was), done.stderr.decode("utf-8", "replace")[-2000:])

    def test_only_what_is_whole_is_called_whole(self):
        _, archive, _ = self._backup()
        # The tool's own command and its own exit code, with one thing in what [restore] or [verify] returns.
        change = "real = backup.{0}\ndef other(*a, **k):\n    found = real(*a, **k)\n    found.update({1!r})\n    return found\nbackup.{0} = other"
        for more, result in (({}, "hel"), ({"stays_deleted": 1, "newer_here": 2, "memories": True, "replaced": ["x"], "deleted_here": ["y"]}, "hel"), ({"left_out": ["notes"]}, "delvis"),
                             ({"skipped": ["rag"]}, "delvis"), ({"unreadable": ["x"]}, "delvis"), ({"new": 1}, "ukendt")):
            with self.subTest(restore=more):
                came, told = self._run("restore", *archive, first=change.format("restore", more))
                self.assertEqual(came, {"result": result}, told)
        for more, result in (({}, "hel"), ({"left_out": ["notes"]}, "delvis"), ({"unreadable": ["x"]}, "delvis"), ({"damaged": ["rag"], "restorable": False}, "delvis"), ({"new": 1}, "delvis")):
            with self.subTest(verify=more):
                self.assertEqual(self._run("create", first=change.format("verify", more))[0]["result"], result)
        (self.ours / "notes" / "b.md").write_text("b", encoding="utf-8")
        _, archive, _ = self._backup()
        fails = "real, n = backup._put, []\ndef put(*a, **k):\n    n.append(1)\n    if len(n) > {0}: raise {1}('no')\n    return real(*a, **k)\nbackup._put = put"
        for first, result in ((fails.format(1, "OSError"), "delvis"), (fails.format(0, "RuntimeError"), "ukendt"),
                              ("def no(*a, **k): raise OSError('no')\nbackup._restore = no", "afvist"), ("def no(*a, **k): raise KeyboardInterrupt\nbackup._restore = no", "ukendt")):
            with self.subTest(first):
                came, told = self._run("restore", *archive, first=first)
                self.assertEqual(came, {"result": result}, told)
        with self.subTest("a backup that is not made"):
            self.assertEqual(self._run("create", first="def no(*a): raise OSError('no')\nbackup._make = no")[0], {"result": "afvist"})

    def test_a_conversation_that_cannot_be_read_makes_both_partial(self):
        (self.ours / "conversations" / self.LOG).write_text("ikke en samtale\n", encoding="utf-8")
        result, archive, told = self._backup()
        self.assertEqual(result, "delvis", told)
        came, told = self._run("restore", *archive)
        self.assertEqual(came, {"result": "delvis"}, told)
        self.assertIn("cannot be read", told)


MISSING = [name for name, there in (("go", shutil.which("go")), ("fastapi", importlib.util.find_spec("fastapi")), ("uvicorn", importlib.util.find_spec("uvicorn"))) if not there]


class Whole(unittest.TestCase):
    @unittest.skipIf(MISSING and not os.environ.get("KALIV_TRIAL_MUST_RUN"), f"not here: {MISSING}")
    def test_from_the_commit_to_the_last_word(self):
        """The script as it is started at the rig, in a window with settings that would lead it astray."""
        repo = Path(tempfile.mkdtemp()) / "modelrig"
        git(REPO, "clone", "-q", "--no-hardlinks", str(REPO), str(repo))
        shutil.copy(trial.__file__, repo / "scripts")  # as it is here, also before it is committed
        git(repo, "commit", "-qam", "as it is here", "--allow-empty")
        sha = git(repo, "rev-parse", "HEAD")
        for hidden in ("backend/cmd/modelrig-server/main.go", "worker/app/entrypoint.py", "worker/app/ollama_egress_probe_windows.py"):  # neither is to be used
            git(repo, "update-index", "--assume-unchanged", hidden)
            (repo / hidden).write_text("this does not run")
        other, _ = repo_with("other")
        ollama = Stranger()
        self.addCleanup(ollama.close)
        proxy = Stranger()
        self.addCleanup(proxy.close)
        before = set(Path(tempfile.gettempdir()).glob(trial.PREFIX + "*"))
        begin = ("import sys; sys.path.append(sys.argv[1]); import personal_memory_trial as t; "
                 "t.check_model.__defaults__ = (sys.argv[2],); t.Trial.__init__.__kwdefaults__.update(ollama=sys.argv[2], port=t.free_port()); "
                 "sys.exit(t.main(sys.argv[3:]))")
        done = subprocess.run([sys.executable, "-I", "-c", begin, str(repo / "scripts"), ollama.url, "--sha", sha, "--model", "m"],
                              input="par\nenheder\ngenstart\npar\nhusket\nstop\n", capture_output=True, text=True, encoding="utf-8", timeout=900,
                              env={**os.environ, "GIT_DIR": str(other / ".git"), "GIT_WORK_TREE": str(other), "GOFLAGS": "-overlay=/not/there",
                                   "GOWORK": "/not/there", "HTTP_PROXY": proxy.url, "http_proxy": proxy.url, "NO_PROXY": "", "no_proxy": ""})
        said = done.stdout + done.stderr
        self.assertEqual(done.returncode, 0, said)
        self.assertEqual(said.count("Kode: "), 2, said)
        for line in (f"Kører {sha} med m", "Ingen endnu.", "Startet igen.", "Intet endnu.", "dens mappe er slettet"):
            self.assertIn(line, said)
        self.assertNotIn("NTRS-NTRS", said)
        self.assertEqual(proxy.asked, [])
        self.assertEqual(set(Path(tempfile.gettempdir()).glob(trial.PREFIX + "*")) - before, set())


if __name__ == "__main__":
    unittest.main(verbosity=1)
