#!/usr/bin/env python3
"""Start ModelRig for the trial of personal memory, apart from everything that is real (U2-M1d).

    python scripts/personal_memory_trial.py --sha <full SHA> --model <a model from "ollama list">

What runs is taken out of that commit, not from the files that happen to lie in the folder, and is
built without the window's Git and Go settings. Everything it stores goes into a new, empty folder, on
ports of its own, and nothing is taken from the window's KALIV_*, MODELRIG_* or other settings. It
refuses to begin if the checkout is not exactly that SHA, if somebody listens on its ports, or if
Ollama does not have the model. This script says nothing to the backend or the worker before the
system's own list of listeners says that the process it started is the only one on that port. The list
is looked at again a few times a second from the moment the worker is there, and if it changes, or can
no longer be read, both processes are stopped. What the backend itself says to the worker in between is
not checked, and Ollama is the rig's own. It stops only what it started, and deletes only the folder it made. It switches nothing
on for the rig itself. The plan is docs/RIGDAG_HUKOMMELSE.md.

It protects against mistakes and other programs' settings, not against a compromised machine.

tests/backend_personal_memory_journey.py starts the two processes through this file as well.
"""
import argparse
import hashlib
import json
import os
import re
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import types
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


# For all that this script asks: straight to this machine, whatever proxy the window or Windows has.
_open = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect).open


def new_folder(base=None):
    folder = Path(tempfile.mkdtemp(prefix=PREFIX, dir=base)).resolve()
    (folder / MARKER).write_text(str(folder), encoding="utf-8")
    return folder


def delete_folder(folder):
    """Only one that [new_folder] made, and that is still where it was made."""
    folder = Path(folder)
    marker = folder / MARKER
    if (folder.is_symlink() or not folder.name.startswith(PREFIX) or not marker.is_file()
            or marker.read_text(encoding="utf-8") != str(folder.resolve())):
        raise Refused(f"{folder} er ikke lavet af denne prøve og bliver ikke slettet.")
    shutil.rmtree(folder)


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
        self.folder, self.backend, self.port, self.worker_port = Path(folder), backend, port, worker_port or free_port({port})
        if self.port == self.worker_port or {self.port, self.worker_port} & NOT_OURS:
            raise Refused(f"Prøven må ikke bruge port {self.port} og {self.worker_port}.")
        self.admin, self.lost, self._table = {"X-Admin-Key": admin_key}, None, windows_table(source)
        # All that were started and not yet seen to end, and those of them that have been found alone on their port.
        self.processes, self._approved = [], []
        self._changing, self._stopped, self._watcher = threading.RLock(), threading.Event(), None
        inside = lambda name: str(self.folder / name)  # noqa: E731
        self.env = surroundings(**{
            # Every file of the worker without a name of its own lands in the data root.
            "KALIV_DATA_DIR": inside("data"), "LOCALAPPDATA": inside("local"), "XDG_DATA_HOME": inside("local"),
            "MODELRIG_DB": inside("rag.db"), "KALIV_AGENT3_MEMORY_DB": inside("memory.db"), "KALIV_AGENT3_MEMORY_STORE": "legacy",
            "MODELRIG_DATA": inside("devices.json"), "MODELRIG_CONVERSATIONS_DIR": inside("conversations"),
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
        for port in (self.worker_port, self.port):
            if self.who_listens(port) != "nobody":
                raise Refused(f"Noget lytter allerede på port {port}. Intet er startet.")
        self.lost, self._approved, self._stopped = None, [], threading.Event()
        apart = {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP} if os.name == "nt" else {"start_new_session": True}
        try:
            # The trial's folder is also where they stand, for whatever has a path of its own idea.
            # A log each: on Windows two processes with one file write over each other's lines.
            for (command, port, env), name in zip(self.commands(), self.LOGS):
                with self._changing, open(self.folder / name, "a", encoding="utf-8") as log:
                    self._must_be_ours()  # the worker, still, when it is the backend's turn
                    process = subprocess.Popen(command, cwd=self.folder, env=env, stdin=subprocess.DEVNULL,
                                               stdout=log, stderr=subprocess.STDOUT, **apart)
                    self.processes.append((process, port))
                self._wait_for(process, port, name)
                self._approved.append((process, port))
                if not self._watcher:
                    self._watcher = threading.Thread(target=self._watch, args=(self._stopped,), daemon=True)
                    self._watcher.start()
            self._must_be_ours()
        except BaseException:
            self.stop()
            raise
        return self

    def _wrong(self):
        for process, port in list(self._approved):
            if process.poll() is not None:
                return "En af prøvens egne processer er stoppet."
            if self.who_listens(port, process.pid) != "ours":
                return f"Port {port} hører ikke længere kun til prøvens egen proces."
        return None

    def _must_be_ours(self):
        wrong = self.lost or self._wrong()
        if wrong:
            raise Refused(wrong)

    def _wait_for(self, process, port, log):
        until = time.monotonic() + 90
        while time.monotonic() < until:
            self._must_be_ours()  # those that were approved before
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

    def _watch(self, stopped):
        """The backend must not go on when its worker has gone, when someone shares a port, or when
        nobody can see whether that is so: whatever ends this, but [stop], ends both processes."""
        try:
            wrong = None
            while not wrong:
                if stopped.wait(0.25):
                    return
                wrong = self._wrong()
        except Exception as why:
            wrong = f"Det kan ikke længere ses, hvem der lytter ({type(why).__name__}: {why})."
        if stopped.is_set():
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
                process = entry[0]
                try:
                    if process.poll() is None:
                        process.terminate()
                    try:
                        process.wait(15)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait(15)
                    self.processes.remove(entry)
                except (OSError, subprocess.SubprocessError) as why:
                    left.append(f"Proces {process.pid} kunne ikke stoppes ({why}).")
        if left:
            raise Refused(" ".join(left))

    def stop(self):
        self._stopped.set()
        try:
            self._end()
        finally:
            if self._watcher:
                self._watcher.join()
                self._watcher = None

    __enter__ = start

    def __exit__(self, *_exc):
        self.stop()

    def written(self, *names):
        files = [self.folder / name for name in names or self.LOGS]
        return "".join(f.read_text(encoding="utf-8", errors="replace") for f in files if f.exists())

    def ask(self, method, path, body=None, token=None, headers=None):
        self._must_be_ours()
        if len(self._approved) != 2 or self._stopped.is_set():
            raise Refused("Prøven kører ikke.")
        request = urllib.request.Request(
            f"http://127.0.0.1:{self.port}{path}", method=method, data=None if body is None else json.dumps(body).encode(),
            headers={**(headers or {}), **({"Authorization": f"Bearer {token}"} if token else {})})
        try:
            with _open(request, timeout=60) as answer:
                return answer.status, answer.read().decode()
        except urllib.error.HTTPError as refused:
            return refused.code, refused.read().decode()

    def pairing_code(self):
        status, body = self.ask("POST", "/api/v1/pair/start", {}, headers=self.admin)
        if status != 200:
            raise Refused(f"Ingen parringskode ({status}).")
        return json.loads(body)["code"]

    def grant(self, device, give=True, what="personal-memory"):
        return self.ask("PUT" if give else "DELETE", f"/api/v1/admin/devices/{device}/grants/{what}", headers=self.admin)[0]

    def devices(self):
        file = Path(self.env["MODELRIG_DATA"])
        return {d["id"]: d["name"] for d in json.loads(file.read_text(encoding="utf-8")).get("devices") or []} if file.exists() else {}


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


def check_checkout(sha, repo=REPO):
    if not os.path.samefile(_word(repo, "rev-parse", "--show-toplevel"), repo):
        raise Refused(f"{repo} er ikke roden af et checkout.")
    head = _word(repo, "rev-parse", "HEAD")
    if len(sha) != 40 or head != sha.lower():
        raise Refused(f"Mappen står på {head}, ikke på {sha}.")
    if _word(repo, "status", "--porcelain"):
        raise Refused("Mappen har ændringer, der ikke er i den SHA. Brug et rent checkout.")


def take_out(sha, folder, repo=REPO):
    """Writes all but the apps, object by object as the commit names them, and checks each against its name.

    So no ignored, hidden or changed file comes along, none is missing, and no attribute or filter of
    the checkout has a say, as it has with git archive.
    """
    source, wanted = Path(folder) / "source", []
    for line in _git(repo, "ls-tree", "-r", "-z", "--full-tree", sha).split(b"\0")[:-1]:
        (mode, kind, name), path = line.split(b"\t")[0].split(), line.split(b"\t", 1)[1].decode("utf-8")
        parts = path.split("/")
        if parts[0] in APPS:
            continue
        if mode not in (b"100644", b"100755") or kind != b"blob" or {"", ".", ".."} & set(parts) or set(path) & set('\\:'):
            raise Refused(f"{path} i den SHA er ikke en almindelig fil.")
        wanted.append((name, source.joinpath(*parts)))
    objects, at = _git(repo, "cat-file", "--batch", send=b"".join(name + b"\n" for name, _ in wanted)), 0
    for name, file in wanted:
        end = objects.index(b"\n", at)
        size = int(objects[at:end].split()[2])
        content, at = objects[end + 1:end + 1 + size], end + size + 2
        if hashlib.new("sha256" if len(name) == 64 else "sha1", b"blob %d\0" % size + content).hexdigest().encode() != name:
            raise Refused(f"{file.relative_to(source)} er ikke, hvad den SHA siger.")
        file.parent.mkdir(parents=True, exist_ok=True)
        with open(file, "xb") as new:  # two names that are one to Windows are not both written
            new.write(content)
    this = Path("scripts", Path(__file__).name)
    if (source / this).read_bytes() != (Path(repo) / this).read_bytes().replace(b"\r\n", b"\n"):
        raise Refused("Dette script er ikke det, der er i den SHA.")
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
            names = [m["name"] for m in json.load(answer)["models"]]
    except (OSError, ValueError, KeyError):
        raise Refused(f"Ollama svarer ikke på {ollama}.") from None
    if model not in names:
        raise Refused(f"Ollama har ikke {model}. Den har: {', '.join(names) or 'ingen'}.")


HELP = """
  par              ny parringskode (én til hver enhed)
  enheder          hvem der er parret
  adgang <navn>    giv enheden adgang til hukommelsen
  fratag <navn>    tag adgangen tilbage
  genstart         stop og start backend og worker
  husket           hvad der kom ud af de seneste beskeder (ikke hvad der stod i dem)
  stop             stop det hele og ryd op
"""


def at_the_rig(trial, say=print, read=input):
    say(HELP)
    while True:
        try:
            word, _, name = read("prøve> ").strip().partition(" ")
        except (EOFError, KeyboardInterrupt):
            return
        if word == "stop":
            return
        elif trial.lost:
            raise Refused(trial.lost)
        elif word == "par":
            say(f"  Kode: {trial.pairing_code()}")
        elif word == "enheder":
            say("\n".join(f"  {name}" for name in trial.devices().values()) or "  Ingen endnu.")
        elif word in ("adgang", "fratag"):
            found = [i for i, n in trial.devices().items() if n.casefold() == name.strip().casefold()]
            if len(found) != 1:
                say(f"  {len(found)} enheder hedder {name!r}. Skriv: enheder")
                continue
            status = trial.grant(found[0], give=word == "adgang")
            say("  Gjort." if status == 200 else f"  Ikke bekræftet ({status}). Prøv igen.")
        elif word == "genstart":
            trial.stop()
            trial.start()
            say("  Startet igen.")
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
    trial = folder = None
    try:
        check_checkout(options.sha)
        check_model(options.model)
        folder = new_folder()
        print("Bygger backenden (et par minutter første gang) ...", flush=True)
        source = take_out(options.sha, folder)
        trial = Trial(folder, build(source, folder), model=options.model, admin_key=secrets.token_hex(16), source=source, host="0.0.0.0")
        trial.start()
        print(f"Kører {options.sha} med {options.model} på port {trial.port}. Alt ligger i {folder}")
        at_the_rig(trial)
        return 0
    except (Refused, OSError) as why:
        print(f"STOPPET: {why}", file=sys.stderr)
        return 1
    finally:
        stopped = True
        if trial:
            try:
                trial.stop()
            except Refused as why:
                stopped = False
                print(f"ADVARSEL: {why} Mappen {folder} er ikke slettet.", file=sys.stderr)
        if folder and stopped:
            try:
                delete_folder(folder)
                print("Prøvens egne processer er stoppet, og dens mappe er slettet.")
            except (Refused, OSError) as why:
                print(f"Processerne er stoppet, men mappen {folder} blev ikke slettet helt: {why}", file=sys.stderr)


if __name__ == "__main__":
    sys.exit(main())
