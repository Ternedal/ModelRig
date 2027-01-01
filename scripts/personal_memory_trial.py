#!/usr/bin/env python3
"""Start ModelRig for the trial of personal memory, apart from everything that is real (U2-M1d).

    python -I scripts/personal_memory_trial.py --sha <full SHA> --model <a model from "ollama list">

What runs is taken out of that commit, not from the files that happen to lie in the folder, and is
built without the window's Git and Go settings. Everything it stores goes into a new, empty folder, on
ports of its own, and nothing is taken from the window's KALIV_*, MODELRIG_* or other settings. It
refuses to begin if the checkout is not exactly that SHA, if somebody listens on its ports, or if
Ollama does not have the model. This script says nothing to the backend or the worker before the
system's own list of listeners says that the process it started is the only one on that port. The list
is looked at again a few times a second from the moment the worker is there, and if it changes, or can
no longer be read, both processes are stopped. What the backend itself says to the worker in between is
not checked, and Ollama is the rig's own. It stops only what it started, and deletes only the folder it
made, and not while a process it started there lives. It switches nothing on for the rig itself. The plan
is docs/RIGDAG_HUKOMMELSE.md.

-I is not optional: without it Python looks for its own modules in this folder first, and a file here
that Git does not mention would run before anything is checked.

It protects against mistakes and other programs' settings, not against a compromised machine.

tests/backend_personal_memory_journey.py starts the two processes through this file as well.
"""
import sys

if __name__ == "__main__" and not sys.flags.isolated:  # before any import that a file here could answer
    sys.exit("STOPPET: Start med: python -I scripts/personal_memory_trial.py --sha <SHA> --model <model>")

import argparse
import decimal
import hashlib
import http.client
import json
import math
import os
import re
import secrets
import shutil
import socket
import subprocess
import tempfile
import threading
import time
import types
import unicodedata
import urllib.error
import urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
PREFIX, MARKER = "kaliv-hukommelse-", "KUN-TIL-HUKOMMELSESPROEVEN.txt"
OLLAMA = "http://127.0.0.1:11434"
PORT = 8180
NOT_OURS = {8080, 8099, 11434}  # the rig's own backend and worker, and Ollama
APPS = ("android", "desktop", "vr", "renderers")  # not taken out of the commit: the rig does not run them
MEMORY_SWITCHES = ("KALIV_MEMORY4_CHAT_ENABLED", "KALIV_MEMORY4_CHAT_WRITE_ENABLED", "KALIV_MEMORY4_CONTEXT_ENABLED",
                   "KALIV_MEMORY4_WRITE_ENABLED", "KALIV_PERSONAL_MEMORY_API", "KALIV_CONVERSATIONS_API")
# What a process needs of its surroundings to run at all. No setting of ours is among them.
KEPT = {"PATH", "PATHEXT", "SYSTEMROOT", "WINDIR", "SYSTEMDRIVE", "COMSPEC", "TEMP", "TMP", "TMPDIR", "HOME", "USERPROFILE",
        "HOMEDRIVE", "HOMEPATH", "APPDATA", "PROGRAMDATA", "PROGRAMFILES", "PROGRAMFILES(X86)", "PROGRAMW6432", "USERNAME",
        "NUMBER_OF_PROCESSORS", "PROCESSOR_ARCHITECTURE", "LANG", "LC_ALL", "VIRTUAL_ENV", "LD_LIBRARY_PATH"}


class Refused(Exception):
    """Said to the person at the rig as it is."""


def surroundings(**more):
    return {**{k: v for k, v in os.environ.items() if k.upper() in KEPT}, **more}


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *_args):
        return None  # the redirect is then the answer, as an HTTPError


# For Ollama, and for the first question to each process: straight to this machine, whatever proxy the window or Windows has.
_open = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect).open


def new_folder(base=None):
    folder = Path(tempfile.mkdtemp(prefix=PREFIX, dir=base)).resolve()
    (folder / MARKER).write_text(str(folder), encoding="utf-8")
    return folder


_living = {}  # every process that was started and not yet seen to end, and the folders it needs


def end(process):
    """Raises if it could not be seen to end. Then it is still in [_living]."""
    if process.poll() is None:
        process.terminate()
    try:
        process.wait(15)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(15)
    _living.pop(process, None)


def delete_folder(folder):
    """Only one that [new_folder] made, that is still where it was made, and that nothing we started still uses."""
    folder = Path(folder)
    marker = folder / MARKER
    if (folder.is_symlink() or not folder.name.startswith(PREFIX) or not marker.is_file()
            or marker.read_text(encoding="utf-8") != str(folder.resolve())):
        raise Refused(f"{folder} er ikke lavet af denne prøve og bliver ikke slettet.")
    for process, used in list(_living.items()):
        if any(path.is_relative_to(folder.resolve()) for path in used):
            raise Refused(f"Proces {process.pid} lever stadig i {folder}. Den bliver ikke slettet.")
    shutil.rmtree(folder)


def clean_up(*folders):
    """Whether all is gone. What is not is named, with its process, so that it can be ended by hand."""
    gone = True
    for process in list(_living):  # once more, if ending it failed before
        try:
            end(process)
        except Exception as why:
            gone = False
            print(f"ADVARSEL: Proces {process.pid} kunne ikke stoppes ({why}).", file=sys.stderr)
    for folder in folders:
        try:
            delete_folder(folder)
        except (Refused, OSError) as why:
            gone = False
            print(f"ADVARSEL: Mappen {folder} er ikke slettet: {why}", file=sys.stderr)
    return gone


def free_port(besides=()):
    """One that nobody has now, and that is none of the rig's: Windows can be set up to hand those out too."""
    for _ in range(200):
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        if port not in {*NOT_OURS, PORT, *besides}:
            return port
    raise Refused("Der er ingen ledig port til prøven.")


def windows_table(source):
    """The table that the egress lock's admission reads too, IPv4 and IPv6. Read once, from the source
    that is tried, and kept: what happens to a file later does not change who is asked."""
    path = Path(source) / "worker" / "app" / "ollama_egress_probe_windows.py"
    table = types.ModuleType("_listeners")
    exec(compile(path.read_bytes(), str(path), "exec"), table.__dict__)
    return table


def _linux_listeners(port):
    found = []
    for table in ("tcp", "tcp6"):
        try:
            rows = Path("/proc/net", table).read_text().splitlines()[1:]
        except FileNotFoundError:  # no IPv6 here
            continue
        found += [row.split()[9] for row in rows if row.split()[3] == "0A" and int(row.split()[1].rsplit(":", 1)[1], 16) == port]
    return found


def _linux_sockets(pid):
    links = []
    for fd in Path("/proc", str(pid), "fd").iterdir():
        try:
            links.append(os.readlink(fd))
        except OSError:  # closed meanwhile
            pass
    return {m[1] for m in map(re.compile(r"socket:\[(\d+)\]").fullmatch, links) if m}


class Trial:
    LOGS = ("worker.log", "backend.log")

    def __init__(self, folder, backend, *, model, admin_key, source=REPO, ollama=OLLAMA, host="127.0.0.1", port=PORT, worker_port=None, memory=True):
        self.folder, self.backend, self.port, self.worker_port = Path(folder), backend, port, free_port({port}) if worker_port is None else worker_port
        if (not all(type(p) is int and 0 < p < 65536 for p in (self.port, self.worker_port))
                or self.port in NOT_OURS or self.worker_port in {*NOT_OURS, PORT, self.port}):
            raise Refused(f"Prøven må ikke bruge port {self.port} og {self.worker_port}.")
        self.admin, self.lost, self._table = {"X-Admin-Key": admin_key}, None, windows_table(source)
        self._reader = None, None  # id and token of the script's own device
        self._persons = {}  # those that this trial has made: name and id
        self._root = self._which_folder()  # this very one, also if something else gets its name
        self.backups = {}  # those that this trial has made: name and sha256
        self._uses = [Path(path).resolve() for path in (folder, source, backend)]
        # All that were started and not yet seen to end, and those of them that have been found alone on their port.
        self.processes, self._approved = [], []
        # [_life] is held for the whole of a start and the whole of an ending, so a stop is over only when a
        # start it met is too. [_changing] is for the list of processes, which the watch may end as well.
        self._life, self._changing, self._ending, self._watcher = threading.Lock(), threading.RLock(), threading.Event(), None
        inside = lambda name: str(self.folder / name)  # noqa: E731
        self.env = surroundings(**{
            # Every file of the worker without a name of its own lands in the data root.
            "KALIV_DATA_DIR": inside("data"), "LOCALAPPDATA": inside("local"), "XDG_DATA_HOME": inside("local"),
            "MODELRIG_DB": inside("rag.db"), "KALIV_AGENT3_MEMORY_DB": inside("memory.db"), "KALIV_AGENT3_MEMORY_STORE": "legacy",
            "MODELRIG_DATA": inside("devices.json"), "MODELRIG_CONVERSATIONS_DIR": inside("conversations"),
            "KALIV_TOOLS_DIR": inside("notes"),  # or notes would be written to, and restored over, the real ones in Documents
            # Or the worker looks for persons from older versions in this machine's own folders, and stops if there are any.
            "KALIV_PERSONS_STORE": inside(os.path.join("data", "persons-registry.json")),
            "MODELRIG_HOST": host, "MODELRIG_PORT": str(port), "MODELRIG_WORKER_URL": f"http://127.0.0.1:{self.worker_port}",
            "MODELRIG_OLLAMA_URL": ollama, "MODELRIG_GEN_MODEL": model, "MODELRIG_ADMIN_KEY": admin_key,
            "KALIV_PERSONAL_MEMORY_GRANT_ADMIN": "1", "KALIV_CONVERSATIONS_GRANT_ADMIN": "1",
            "NO_PROXY": "*",  # without it, Python asks Windows for a proxy, also to reach this machine
            "PYTHONPATH": str(Path(source) / "worker"), "PYTHONDONTWRITEBYTECODE": "1", "PYTHONUTF8": "1",
        })
        if memory:
            self.env.update(dict.fromkeys(MEMORY_SWITCHES, "1"))

    def commands(self):
        python, more = sys.executable, {}
        if os.name == "nt" and sys._base_executable != sys.executable:
            # A venv's python.exe only starts the real one, which would then be a process we did not
            # start. As multiprocessing does it: the real one, told which venv it is in.
            python, more = sys._base_executable, {"__PYVENV_LAUNCHER__": sys.executable}
        self._python = [python], {**self.env, **more}
        return (([python, "-m", "uvicorn", "app.entrypoint:app", "--host", "127.0.0.1", "--port", str(self.worker_port)],
                 self.worker_port, {**self.env, **more}),
                ([str(self.backend)], self.port, self.env))

    def who_listens(self, port, pid=None):
        """"nobody", "ours" when [pid] is the only one, or "others", by the system's list and not by any answer."""
        if os.name == "nt":
            found, own = [owner for owner, _address in self._table.listeners(port)], {pid}
        elif sys.platform == "linux":
            found = _linux_listeners(port)
            try:
                own = _linux_sockets(pid) if found and pid else set()
            except OSError:  # it has ended
                own = set()
        else:
            raise Refused("Prøven kan kun køre på Windows og Linux.")
        return "nobody" if not found else "ours" if all(one in own for one in found) else "others"

    def start(self):
        if not self._life.acquire(blocking=False):
            raise Refused("Prøven er ved at starte eller stoppe.")
        try:
            if self.processes or self._watcher:
                raise Refused("Prøven er allerede startet.")
            self.lost, self._approved, self._ending = None, [], threading.Event()
            try:
                self._begin()
            except BaseException:
                self._finish()
                raise
        finally:
            self._life.release()
        return self

    def _begin(self):
        for port in (self.worker_port, self.port):
            if self.who_listens(port) != "nobody":
                raise Refused(f"Noget lytter allerede på port {port}. Intet er startet.")
        apart = {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP} if os.name == "nt" else {"start_new_session": True}
        # The trial's folder is also where they stand, for whatever has a path of its own idea.
        # A log each: on Windows two processes with one file write over each other's lines.
        for (command, port, env), name in zip(self.commands(), self.LOGS):
            with self._changing, open(self.folder / name, "a", encoding="utf-8") as log:
                self._must_go_on()  # the worker, still, when it is the backend's turn
                process = subprocess.Popen(command, cwd=self.folder, env=env, stdin=subprocess.DEVNULL,
                                           stdout=log, stderr=subprocess.STDOUT, **apart)
                _living[process] = self._uses
                self.processes.append((process, port))
            self._wait_for(process, port, name)
            self._approved.append((process, port))
            if not self._watcher:
                watcher = threading.Thread(target=self._watch, args=(self._ending,), daemon=True)
                watcher.start()
                self._watcher = watcher
        self.may_be_asked()

    def _wrong(self):
        for process, port in list(self._approved):
            alone = self.who_listens(port, process.pid) == "ours"
            if process.poll() is not None:  # after the look: until here its number cannot have been given to another
                return "En af prøvens egne processer er stoppet."
            if not alone:
                return f"Port {port} hører ikke længere kun til prøvens egen proces."
        return None

    def _must_go_on(self):
        wrong = (self.lost or ("Prøven er stoppet." if self._ending.is_set() else None)
                 or ("Overvågningen er stoppet." if self._watcher and not self._watcher.is_alive() else None) or self._wrong())
        if wrong:
            raise Refused(wrong)

    def may_be_asked(self):
        """Before anything at all is sent to the backend, by whoever sends it."""
        self._must_go_on()
        if len(self._approved) != 2 or not self._watcher:
            raise Refused("Prøven kører ikke.")

    def _wait_for(self, process, port, log):
        until = time.monotonic() + 90
        while time.monotonic() < until:
            self._must_go_on()  # and those that were approved before
            if process.poll() is not None:
                raise Refused("Prøvens egen proces stoppede:\n" + self.written(log)[-3000:])
            who = self.who_listens(port, process.pid)
            if who == "others":
                raise Refused(f"En anden proces lytter på port {port}. Den er ikke spurgt om noget.")
            if who == "ours":  # and not before
                try:
                    with _open(f"http://127.0.0.1:{port}/healthz", timeout=2):
                        return
                except OSError:
                    pass
            time.sleep(0.1)
        raise Refused("Den svarer ikke:\n" + self.written(log)[-3000:])

    def _watch(self, ending):
        """The backend must not go on when its worker has gone, when someone shares a port, or when
        nobody can see whether that is so: whatever ends this, but an ending, ends both processes."""
        try:
            wrong = None
            while not wrong:
                if ending.wait(0.25):
                    return
                wrong = self._wrong()
        except BaseException as why:
            wrong = f"Det kan ikke længere ses, hvem der lytter ({type(why).__name__}: {why})."
        if ending.is_set():
            return
        self.lost = wrong + " Prøven er slut."
        try:
            self._end()
            print(f"\nSTOPPET: {self.lost} Begge processer er stoppet. Skriv: stop", file=sys.stderr, flush=True)
        except Refused as why:
            print(f"\nADVARSEL: {self.lost} {why} Skriv: stop", file=sys.stderr, flush=True)

    def _end(self):
        """Ends all that were started, the backend first. One that cannot be ended is still ours, and does not save the others."""
        left = []
        with self._changing:
            for entry in reversed(list(self.processes)):
                try:
                    end(entry[0])
                    self.processes.remove(entry)
                except Exception as why:
                    left.append(f"Proces {entry[0].pid} kunne ikke stoppes ({why}).")
        if left:
            raise Refused(" ".join(left))

    def _finish(self):
        self._ending.set()
        try:
            self._end()
        finally:
            if self._watcher:
                self._watcher.join()  # it never waits for [_life], and [_changing] is free
                self._watcher = None

    def stop(self):
        """When this returns, nothing that was started lives, nor will anything of a start that was under way."""
        self._ending.set()
        with self._life:
            self._finish()

    __enter__ = start

    def __exit__(self, *_exc):
        self.stop()

    def written(self, *names):
        files = [self.folder / name for name in names or self.LOGS]
        return "".join(f.read_text(encoding="utf-8", errors="replace") for f in files if f.exists())

    def ask(self, method, path, body=None, token=None, headers=None):
        self.may_be_asked()
        # Not by urllib, which asks the backend to hang up at once: what it has then not read of a refused
        # question makes Windows throw the answer away, now and then. This has no proxy and no redirects.
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=60)
        try:
            connection.request(method, path, None if body is None else json.dumps(body).encode(),
                               {**(headers or {}), **({"Authorization": f"Bearer {token}"} if token else {})})
            answer = connection.getresponse()
            return answer.status, answer.read().decode()
        finally:
            connection.close()

    def pairing_code(self):
        status, body = self.ask("POST", "/api/v1/pair/start", headers=self.admin)
        if status != 200:
            raise Refused(f"Ingen parringskode ({status}).")
        code = _with(_read(body), code=str)["code"]
        if not PAIRING_CODE.fullmatch(code):
            raise Refused("Riggens parringskode har ikke den form, den skal have.")
        return code

    def grant(self, device, give=True, what="personal-memory"):
        return self.ask("PUT" if give else "DELETE", f"/api/v1/admin/devices/{device}/grants/{what}", headers=self.admin)[0]

    def _which_folder(self):
        """As personal_memory_trial_backup.root_of reads it, when the tool is to begin."""
        if not self.folder.is_dir():
            return ""
        there = os.stat(self.folder)
        return f"{there.st_dev}:{there.st_ino}:{os.path.realpath(self.folder)}"

    def _backup_tool(self, *args):
        """The rig's own tool, on the trial's files and no others: personal_memory_trial_backup.py. What came of it, and its own words."""
        self.commands()
        python, env = self._python
        unknown = {"result": UNKNOWN}
        try:
            done = subprocess.run([*python, "-P", str(Path(__file__).resolve().with_name("personal_memory_trial_backup.py")), str(self.folder), self._root, *args], cwd=self.folder,
                                  env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=600)
        except subprocess.TimeoutExpired:
            return unknown, "Ikke færdig efter ti minutter, og stoppet. Hvor langt den nåede, vides ikke."
        except OSError as why:
            return unknown, f"Værktøjet kunne ikke køres: {why}"
        told, mark, last = done.stdout.decode("utf-8", "replace").rpartition("\x1eresult ")
        try:
            came = read_json(last) if mark and done.returncode == 0 else None
        except ValueError:
            came = None
        if not isinstance(came, dict) or came.get("result") not in RESULTS:
            return unknown, (told or last) + f"\nVærktøjet sagde ikke, hvordan det gik ({done.returncode})."
        return came, told

    def back_up(self):
        """While both run, as the scheduled one does."""
        came, told = self._backup_tool("create")
        if came["result"] in (WHOLE, PARTLY):
            self.backups[came["archive"]] = came["sha256"]
            told += f"\nBackup: {came['archive']}\nsha256: {came['sha256']}"
        return came["result"], told

    def restore(self, name, say):
        """That backup, and only one that this trial has made, over what is there. Whether it can be is seen before
        anything is stopped. What came of it is said before both are started again, which can go wrong too."""
        if name not in self.backups:
            say(REFUSED, "\n".join(["Skriv gendan og så navnet. Prøvens egne backups:", *(self.backups or ["(ingen endnu)"])]))
            return
        archive = str(self.folder / "backups" / name), self.backups[name]
        came, told = self._backup_tool("look", *archive)
        if came["result"] != WHOLE:
            say(came["result"], told + "\nIntet er stoppet, og intet er lagt tilbage.")
            return
        self.stop()
        try:
            came, told = self._backup_tool("restore", *archive)
            say(came["result"], f"Fra {name}\nsha256: {archive[1]}\n{told}")
        finally:
            self.start()

    def _paired(self):
        """The devices as the backend has written them down; or [Refused], and then it is not known who has what."""
        file = Path(self.env["MODELRIG_DATA"])
        try:
            said = _with(_read(file.read_text(encoding="utf-8"))) if file.exists() else {}
        except (OSError, ValueError) as why:
            raise Refused(f"Enhedslisten kan ikke læses ({type(why).__name__}).") from why
        found = said.get("devices")
        if found is not None and type(found) is not list:
            raise Refused("Enhedslisten har ikke den form, den skal have.")
        for one in found or []:
            _with(one, id=str, name=str)
            may = one.get("grants")
            if not one["id"] or may is not None and (type(may) is not list or any(type(grant) is not str for grant in may)):
                raise Refused("Enhedslisten har ikke den form, den skal have.")
        if len({one["id"] for one in found or []}) != len(found or []):
            raise Refused("Den samme enhed står to gange på enhedslisten.")
        return found or []

    def devices(self):
        """Id, name and saved access of each but the script's own, from one reading: the words of the prompt."""
        return [(d["id"], d["name"], [word for word, (_, written) in ACCESS.items() if written in (d.get("grants") or [])])
                for d in self._paired() if d["id"] != self._reader[0]]

    def _told(self, method, path, body=None, token=None, headers=None, good=200):
        """What the rig says, or [Refused]: half an answer is none."""
        where = f"{method} {path.partition('?')[0]}"
        try:
            status, answer = self.ask(method, path, body, token, headers)
            said = read_json(answer) if status == good else None
        except (http.client.HTTPException, OSError, ValueError) as why:
            raise Refused(f"Intet helt svar på {where} ({type(why).__name__}).") from why
        if not isinstance(said, dict):
            raise Refused(f"Riggen svarede {status} på {where}.")
        return said

    def begin_reading(self):
        """The script's own device, for [on_the_rig]: one for the whole trial, paired before the prompt opens. Whatever
        goes wrong here ends the trial, and it goes with the folder, so there is never one that nobody knows about."""
        said = _with(self._told("POST", "/api/v1/pair/claim", {"device_name": "scriptet selv", "code": self.pairing_code()}), device_id=str, token=str)
        if not said["device_id"] or not said["token"]:
            raise Refused("Riggen svarede ikke, hvem scriptet er.")
        self._reader = said["device_id"], said["token"]
        for grant, written in ACCESS.values():
            given = _with(self._told("PUT", f"/api/v1/admin/devices/{self._reader[0]}/grants/{grant}", headers=self.admin), device_id=str, grant=str, enabled=bool)
            if (given["device_id"], given["grant"], given["enabled"]) != (self._reader[0], written, True):
                raise Refused("Riggen bekræftede ikke scriptets egen adgang.")

    def choose_person(self, answers):
        """The trial's own person chosen, or one with nothing activated, which to the rig is nobody: there is no way to
        choose nobody again. Made the first time. Returns only when the rig itself says it is so."""
        def made(path, body):
            return self._told("POST", f"/api/v1/persons{path}", body, self._reader[1], good=201)

        name = PERSON if answers else NOBODY
        if name not in self._persons:
            who = _with(made("", {"display_name": name}), person_id=str)["person_id"]
            if answers:
                body, voice, text = (_with(made(f"/{who}/{kind}-revisions", said), id=str)["id"] for kind, said in (
                    ("body", {"source_id": "unbound"}), ("voice", {"source_id": "unbound"}),
                    ("personality", {"system_instructions": PERSON_TEXT, "default_language": "dansk"})))
                whole = _with(made(f"/{who}/person-revisions", {
                    "body": body, "voice": voice, "personality": text, "reviewer": "scriptet selv", "note": "kun til prøven",
                    "review": dict.fromkeys(("body_voice", "voice_personality", "body_personality", "overall"), True)}), id=str)["id"]
                self._told("POST", f"/api/v1/persons/{who}/activate", {"person_revision": whole}, self._reader[1])
            self._persons[name] = who
        who = self._persons[name]
        self._told("POST", "/api/v1/persons/select", {"person_id": who}, self._reader[1])
        now = self._told("GET", "/api/v1/persons/active", token=self._reader[1])
        if "active" not in now:  # null is an answer; nothing said is none
            raise Refused("Riggen siger ikke, om nogen er aktiv.")
        active = now["active"]
        if now.get("selected_person_id") != who or (
                active is not None if not answers else not isinstance(active, dict) or active.get("person_id") != who
                or not isinstance(active.get("personality"), dict) or active["personality"].get("system_instructions") != PERSON_TEXT):
            raise Refused("Riggen siger ikke, at det er blevet sådan.")

    def _all_memories(self):
        found, cursor, seen = [], "", set()
        while True:
            page = _with(self._told("POST", "/api/v1/memories/list", {"cursor": cursor}, self._reader[1]), memories=list, next_cursor=str)
            found += [_with(one, id=str, version=str, value=str) for one in page["memories"]]
            cursor = page["next_cursor"]
            if not cursor:
                break
            if cursor in seen or not page["memories"]:
                raise Refused("Riggens liste over minder kommer ikke til en ende.")
            seen.add(cursor)
        if not all(one["id"] and one["version"] for one in found) or len({one["id"] for one in found}) != len(found):
            raise Refused("Riggens liste over minder hænger ikke sammen.")
        return found

    def memories_on_the_rig(self):
        """Id, version and value of every memory, as [on_the_rig]: read to the end twice, and the same both times."""
        found = self._all_memories()
        for _ in range(3):
            before, found = found, self._all_memories()
            if _same(before, found):
                return [(one["id"], one["version"], one["value"]) for one in found]
        raise Refused("Minderne ændrer sig, mens der spørges. Vent lidt, og skriv: minder")

    def _listed(self):
        page = _with(self._told("GET", "/api/v1/conversations?limit=500", token=self._reader[1]), schema=str, conversations=list, has_more=bool, next_cursor=str)
        found = {}
        for one in map(_about, page["conversations"]):
            if one["id"] in found:
                raise Refused("Riggens liste over samtaler hænger ikke sammen.")
            found[one["id"]] = one
        if page["schema"] != SCHEMA or page["has_more"] or page["next_cursor"]:  # the rig says both ways that there is more: neither may
            raise Refused("Listen er ikke hele listen. Der er flere end 500 samtaler, eller riggen modsiger sig selv.")
        return found

    def _whole(self, ident):
        said = _with(self._told("GET", f"/api/v1/conversations/{ident}/messages?limit=500", token=self._reader[1]),
                     schema=str, conversation=dict, messages=list, has_more=bool, next_after_seq=int)
        about, messages = _about(said["conversation"]), [_with(one, seq=int, revision=int, role=str, content=str) for one in said["messages"]]
        revisions = [1, *(one["revision"] for one in messages), about["revision"] + 1]  # the first one made the conversation
        if (said["schema"] != SCHEMA or said["has_more"] or about["id"] != ident or not about["message_count"] == said["next_after_seq"] == len(messages)
                or [one["seq"] for one in messages] != list(range(1, len(messages) + 1)) or revisions != sorted(set(revisions))
                or any(one["role"] not in ROLES for one in messages)):
            raise Refused(f"Samtalen {ident} kom ikke hel.")
        return about, [(one["role"], one["content"]) for one in messages]

    def on_the_rig(self):
        """Every conversation as the rig has it, whole, and all from the same moment: id, revision, title and messages. The
        script has no copy to show instead. The rig tells of each three times: in a list before, with its messages, and in
        a list after. All that it tells must be the same all three times, not only what is shown."""
        for _ in range(3):
            before = self._listed()
            try:
                found = [self._whole(ident) for ident in before]
            except Refused:
                if _same(self._listed(), before):  # and not one that was deleted meanwhile
                    raise
                continue
            if _same({about["id"]: about for about, _ in found}, before) and _same(self._listed(), before):
                return [(about["id"], about["revision"], about["title"], messages) for about, messages in found]
        raise Refused("Samtalerne ændrer sig, mens der spørges, eller riggen modsiger sig selv. Vent, til svarene er færdige, og skriv: samtaler")


def _about(one):
    """What the rig tells of a conversation, the same in a list and with its messages; or [Refused]."""
    _with(one, id=str, revision=int, title=str, message_count=int, last_seq=int, unavailable=bool,
          source=str, model=str, created_at=str, updated_at=str, created_by_device=str)
    if not CONVERSATION.fullmatch(one["id"]) or one["revision"] < 1 or not 0 <= one["message_count"] == one["last_seq"]:
        raise Refused("Det, riggen siger om en samtale, hænger ikke sammen.")
    if one["unavailable"]:
        raise Refused(f"Riggen kan ikke læse samtalen {one['id']}.")
    return one


def read_json(text):
    """As Python reads it, but what it says is kept whole, or it is a ValueError: no name twice in the same object, of
    which Python would keep the last, no number that is not JSON, and none that Python would make into another."""
    def once(pairs):
        if len(dict(pairs)) != len(pairs):
            raise ValueError("a name is there twice")
        return dict(pairs)

    def no(name):
        raise ValueError(f"{name} is not JSON")

    def same(text):
        number = float(text)
        try:
            if math.isfinite(number) and decimal.Decimal(repr(number)) == decimal.Decimal(text):
                return number
        except ArithmeticError:
            pass
        raise ValueError("a number that cannot be kept as it is")
    try:
        return json.loads(text, object_pairs_hook=once, parse_constant=no, parse_float=same)
    except RecursionError as why:
        raise ValueError("it lies too deep") from why


def _read(text):
    try:
        return read_json(text)
    except ValueError as why:
        raise Refused(f"Riggens svar kan ikke læses: {why}") from why


def _with(said, **fields):
    """[said], if it is an object that has each of these, of exactly that type. All that is used of an answer has been through here."""
    if type(said) is not dict or any(type(said.get(name)) is not kind for name, kind in fields.items()):
        raise Refused(f"Riggens svar kan ikke læses. Det skulle have {', '.join(fields)}.")
    return said


def _same(one, other):
    """As JSON, and so also for a field that is not known here: to Python 1, 1.0 and True are equal."""
    return json.dumps(one, sort_keys=True) == json.dumps(other, sort_keys=True)


def as_shown(there, only=""):
    """What was seen, as one text: all of it is ready before the first word is shown. [only] is an id: that conversation, uncut."""
    if only and only not in [ident for ident, *_ in there]:
        return f"  Riggen har ikke samtalen {only}. I alt {len(there)}."
    lines = []
    for ident, revision, title, messages in there:
        if only and ident != only:
            continue
        lines.append(f"  {title or '(uden titel)'}: {len(messages)} beskeder (id {ident}, revision {revision})")
        for role, text in messages if only else messages[-2:]:
            text = " ".join(text.split())
            lines.append(f"    {ROLES[role]}: {text if only or len(text) <= 100 else text[:100] + ' ...'}")
    return "\n".join([*lines, f"  I alt {len(there)}." if there else "  Riggen har ingen samtaler."])


def _git(repo, *args, send=None):
    # No GIT_* of the window, no settings of the machine or the user, and no replaced objects.
    env = surroundings(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull, GIT_NO_REPLACE_OBJECTS="1", GIT_TERMINAL_PROMPT="0")
    done = subprocess.run(["git", "-c", f"safe.directory={Path(repo).as_posix()}", "-c", "core.fsmonitor=false", "-C", str(repo), *args],
                          env=env, input=send, capture_output=True)
    if done.returncode:
        raise Refused(f"git {args[0]}: {done.stderr.decode('utf-8', 'replace').strip()}")
    return done.stdout


def _word(repo, *args):
    return _git(repo, *args).decode("utf-8").strip()


def _objects(repo, kind, names):
    """The content of each, if it is what its name says: a name is the hash of kind, length and content."""
    names = list(dict.fromkeys(names))
    out, at, found = _git(repo, "cat-file", "--batch", send="".join(name + "\n" for name in names).encode()), 0, {}
    for name in names:
        head, _, _ = out[at:at + 200].partition(b"\n")
        said = head.decode("ascii", "replace").split()
        if len(said) != 3 or said[:2] != [name, kind] or not said[2].isdigit():
            raise Refused(f"Git har ikke {kind} {name}.")
        begin = at + len(head) + 1
        content, at = out[begin:begin + int(said[2])], begin + int(said[2]) + 1
        if hashlib.sha1(f"{kind} {len(content)}\0".encode() + content, usedforsecurity=False).hexdigest() != name:
            raise Refused(f"Indholdet af {kind} {name} er ikke det, navnet siger.")
        found[name] = content
    return found


def _entries(tree):
    at = 0
    while at < len(tree):
        space, zero = tree.index(b" ", at), tree.index(b"\0", at)
        yield tree[at:space], tree[space + 1:zero].decode("utf-8"), tree[zero + 1:zero + 21].hex()
        at = zero + 21


# Names that Windows does not keep as they are, or that mean something else there.
_ODD = re.compile(r'[<>:"/\\|?*\x00-\x1f]|[. ]$|~\d|^(con|prn|aux|nul|conin\$|conout\$|(com|lpt)[0-9¹²³]) *(\.|$)', re.IGNORECASE)


def files_of(sha, repo):
    """Path to blob, for all but the apps, from the commit down: commit and folders are checked against
    their names too, so nothing but what the SHA stands for can say which files there are."""
    [commit] = _objects(repo, "commit", [sha]).values()
    first = commit.split(b"\n", 1)[0].decode("ascii", "replace").split()
    if len(first) != 2 or first[0] != "tree":
        raise Refused(f"{sha} er ikke en commit.")
    files, spelled, folders = {}, {}, [("", first[1])]
    while folders:
        trees, deeper = _objects(repo, "tree", [name for _, name in folders]), []
        for folder, tree in folders:
            for mode, part, name in _entries(trees[tree]):
                path = folder + part
                if path in APPS:
                    continue
                if not part or part == ".." or _ODD.search(part) or mode not in (b"40000", b"100644", b"100755"):
                    raise Refused(f"{path} i den SHA er ikke en almindelig fil eller mappe.")
                if spelled.setdefault(unicodedata.normalize("NFC", path).casefold(), path) != path or path in files:
                    raise Refused(f"{path} i den SHA er den samme som en anden på Windows.")
                if mode == b"40000":
                    deeper.append((path + "/", name))
                else:
                    files[path] = name
        folders = deeper
    return files


def check_checkout(sha, repo=REPO):
    if not os.path.samefile(_word(repo, "rev-parse", "--show-toplevel"), repo):
        raise Refused(f"{repo} er ikke roden af et checkout.")
    head = _word(repo, "rev-parse", "HEAD")
    if len(sha) != 40 or head != sha.lower():
        raise Refused(f"Mappen står på {head}, ikke på {sha}.")
    if _word(repo, "status", "--porcelain"):
        raise Refused("Mappen har ændringer, der ikke er i den SHA. Brug et rent checkout.")
    this = f"scripts/{Path(__file__).name}"
    blob = files_of(head, repo).get(this)
    if not blob or _objects(repo, "blob", [blob])[blob] != (Path(repo) / this).read_bytes().replace(b"\r\n", b"\n"):
        raise Refused("Dette script er ikke det, der er i den SHA.")


def take_out(sha, folder, repo=REPO):
    """Writes all but the apps as the commit has it. So no ignored, hidden or changed file comes along, none
    is missing, and no attribute or filter of the checkout has a say, as it has with git archive."""
    source, files = Path(folder) / "source", files_of(sha.lower(), repo)
    content = _objects(repo, "blob", files.values())
    for path, name in files.items():
        file = source / path
        file.parent.mkdir(parents=True, exist_ok=True)
        with open(file, "xb") as new:
            new.write(content[name])
    if {f.relative_to(source).as_posix() for f in source.rglob("*") if not f.is_dir()} != set(files):
        raise Refused("Det, der blev skrevet, er ikke det, der er i den SHA.")
    return source


def build(source, folder):
    """The backend has no dependencies to fetch, so this needs no network, and no setting of the window's."""
    backend = Path(folder) / ("modelrig-server.exe" if os.name == "nt" else "modelrig-server")
    env = surroundings(GOENV="off", GOWORK="off", GOFLAGS="-mod=readonly", GOPROXY="off", GOTOOLCHAIN="local",
                       GOCACHE=str(Path(folder) / "go-cache"), GOPATH=str(Path(folder) / "go"))
    try:
        subprocess.run(["go", "build", "-trimpath", "-buildvcs=false", "-o", str(backend), "./cmd/modelrig-server"],
                       cwd=Path(source) / "backend", env=env, check=True)
    except (OSError, subprocess.CalledProcessError) as why:
        raise Refused(f"Backenden kunne ikke bygges: {why}") from None
    return backend


def check_model(model, ollama=OLLAMA):
    try:
        with _open(ollama + "/api/tags", timeout=5) as answer:
            names = [m["name"] for m in read_json(answer.read())["models"]]
    except (OSError, ValueError, KeyError, TypeError):
        raise Refused(f"Ollama svarer ikke på {ollama}.") from None
    if model not in names:
        raise Refused(f"Ollama har ikke {model}. Den har: {', '.join(names) or 'ingen'}.")


# The two are given and taken each for itself: the word of the prompt, the name in the address, and the name in the file.
ACCESS = {"samtaler": ("conversations", "conversations"), "hukommelse": ("personal-memory", "personal_memory")}
ROLES = {"user": "spurgt", "assistant": "svaret"}  # all that a conversation can have
SCHEMA = "kaliv-conversation/v1"
WHOLE, PARTLY, REFUSED, UNKNOWN = "hel", "delvis", "afvist", "ukendt"
RESULTS = {  # of a backup and of a restore; there is one that is good
    WHOLE: "Gjort, og det er hele backuppen.", PARTLY: "IKKE BESTÅET: kun en del. Læs linjerne ovenfor.",
    REFUSED: "IKKE BESTÅET: afvist. Læs linjerne ovenfor.", UNKNOWN: "IKKE BESTÅET: det vides ikke, hvad der er gjort."}
PERSON, NOBODY = "Freja (prøve)", "Ingen (prøve)"
MARK = "Kornmod"  # no answer has it by chance, so it is seen, and heard, who answered
PERSON_TEXT = f"Du er Freja. Det allerførste ord i hvert eneste svar er {MARK}, uanset hvad du bliver spurgt om. Svar derefter kort og roligt på dansk."
PAIRING_CODE = re.compile(r"[2-9A-HJKMNP-Z]{4}-[2-9A-HJKMNP-Z]{4}")  # backend/internal/pairing
CONVERSATION = re.compile(r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}")

HELP = """
  par                         ny parringskode (én til hver enhed)
  enheder                     hvem der er parret, og hvilken adgang der er gemt for dem
  adgang samtaler <navn>      giv enheden adgang til samtalerne på riggen
  adgang hukommelse <navn>    giv enheden adgang til hukommelsen
  fratag samtaler <navn>      tag den ene adgang tilbage; den anden bliver
  fratag hukommelse <navn>    (hele navnet; hedder flere det samme, så brug id'et, som enheder viser)
  samtaler                    de samtaler, riggen selv har nu, spurgt uden om appene (scriptet har sin egen enhed til det)
  minder                      de minder, riggen selv har nu, spurgt på samme måde
  samtaler <id>               den ene af dem, med alle beskeder i fuld længde
  person til                  vælg prøvens egen person, Freja: hendes svar begynder med Kornmod
  person fra                  ingen person: appens egen tekst gælder igen
  genstart                    stop og start backend og worker
  backup                      tag en backup af prøvens egne data, mens det hele kører
  gendan <navn>               stop, læg den backup tilbage, og start igen (navnet står, hvor den blev lavet)
  husket                      hvad der kom ud af de seneste beskeder (ikke hvad der stod i dem)
  stop                        stop det hele og ryd op
"""


def at_the_rig(trial, say=print, read=input):
    say(HELP)
    while True:
        try:
            word, _, name = read("prøve> ").strip().partition(" ")
        except (EOFError, KeyboardInterrupt):
            return
        if trial.lost:
            raise Refused(trial.lost)
        elif word == "stop":
            return
        elif word == "par":
            try:
                told = f"  Kode: {trial.pairing_code()}"
            except Refused as why:
                if trial.lost:
                    raise
                told = f"  Ingen kode: {why}"
            say(told)
        elif word == "enheder":
            try:
                paired = trial.devices()
            except Refused as why:
                say(f"  Ikke set: {why}")
                continue
            names = [name.casefold() for _, name, _ in paired]
            say("\n".join(f"  {name}{f' (id {device})' if names.count(name.casefold()) > 1 else ''}: {' og '.join(may) or 'ingen adgang'}"
                          for device, name, may in paired) or "  Ingen endnu.")
        elif word == "samtaler":
            try:
                told = as_shown(trial.on_the_rig(), name.strip().casefold())
            except Refused as why:
                if trial.lost:
                    raise
                told = f"  Ikke set: {why}"
            say(told)
        elif word in ("adgang", "fratag"):
            what, _, name = name.strip().partition(" ")
            if what.casefold() not in ACCESS:
                say(f"  Skriv, hvad det gælder, og så hele navnet: {word} samtaler <navn> eller {word} hukommelse <navn>")
                continue
            what = what.casefold()
            name = name.strip()
            try:
                found = [i for i, n, _ in trial.devices() if name and (i == name or n.casefold() == name.casefold())]
            except Refused as why:
                say(f"  Ikke gjort: {why}")
                continue
            if len(found) != 1:
                say(f"  {len(found)} enheder hedder {name!r}. Skriv: enheder")
                continue
            if word == "adgang":  # before it is given: it is the condition for giving it (#2541)
                say("  Et svar, der bygger på et minde, bliver i samtalen. Alle enheder med adgang til samtaler kan læse"
                    " det, også dem uden adgang til hukommelsen, og også efter at mindet er glemt.")
            status = trial.grant(found[0], give=word == "adgang", what=ACCESS[what][0])
            say("  Gjort." if status == 200 else f"  Ikke bekræftet ({status}). Prøv igen.")
        elif word == "person":
            if name.strip().casefold() not in ("til", "fra"):
                say("  Skriv: person til eller person fra")
                continue
            try:
                trial.choose_person(name.strip().casefold() == "til")
                told = f"  Gjort. Freja svarer fra næste besked; svaret skal begynde med {MARK}." if name.strip().casefold() == "til" else "  Gjort. Ingen person er aktiv."
            except Refused as why:
                if trial.lost:
                    raise
                told = f"  Ikke bekræftet: {why} Skriv det igen."
            say(told)
        elif word == "genstart":
            trial.stop()
            trial.start()
            say("  Startet igen.")
        elif word in ("backup", "gendan"):
            def came(result, told):
                say("\n".join("  " + line for line in [*told.splitlines(), RESULTS[result]]))
            if word == "backup":
                came(*trial.back_up())
            else:
                trial.restore(name.strip(), came)
        elif word == "minder":
            try:
                there = trial.memories_on_the_rig()
            except Refused as why:
                if trial.lost:
                    raise
                say(f"  Ikke set: {why}")
                continue
            say("\n".join([*(f"  {value} (id {ident}, version {version})" for ident, version, value in there), f"  I alt {len(there)}." if there else "  Riggen har ingen minder."]))
        elif word == "husket":
            say("\n".join("  " + line for line in trial.written().splitlines() if "audit=personal_memory_turn" in line) or "  Intet endnu.")
        elif word:
            say(HELP)


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description="Prøve af personlig hukommelse, adskilt fra riggens rigtige data.")
    parser.add_argument("--sha", required=True)
    parser.add_argument("--model", required=True)
    options = parser.parse_args(argv)
    trial, folder, status = None, None, 1
    try:
        check_checkout(options.sha)
        check_model(options.model)
        folder = new_folder()
        print("Bygger backenden (et par minutter første gang) ...", flush=True)
        source = take_out(options.sha, folder)
        trial = Trial(folder, build(source, folder), model=options.model, admin_key=secrets.token_hex(16), source=source, host="0.0.0.0")
        trial.start()
        trial.begin_reading()
        print(f"Kører {options.sha} med {options.model} på port {trial.port}. Alt ligger i {folder}")
        at_the_rig(trial)
        status = 0
    except (Refused, OSError) as why:
        print(f"STOPPET: {why}", file=sys.stderr)
    finally:  # and only then is it known how it went
        try:
            if trial:
                trial.stop()
                status = status or bool(trial.lost)
        except Refused as why:
            status = 1
            print(f"ADVARSEL: {why}", file=sys.stderr)
        if folder:
            if clean_up(folder):
                print("Prøvens egne processer er stoppet, og dens mappe er slettet.")
            else:
                status = 1
    return int(status)


if __name__ == "__main__":
    sys.exit(main())
