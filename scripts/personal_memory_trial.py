#!/usr/bin/env python3
"""Start ModelRig for the trial of personal memory, apart from everything that is real (U2-M1d).

    python scripts/personal_memory_trial.py --sha <full SHA> --model <a model from "ollama list">

The backend is built from this checkout and the worker is run from it. Everything they store goes
into a new, empty folder, and nothing is taken from the window's KALIV_*, MODELRIG_* or other
settings. It refuses to begin if the checkout is not exactly that SHA, if somebody listens on the
ports already, or if Ollama does not have the model. It stops only what it started, and deletes only
the folder it made. It switches nothing on for the rig itself. The plan is docs/RIGDAG_HUKOMMELSE.md.

tests/backend_personal_memory_journey.py starts the two processes through this file as well.
"""
import argparse
import json
import os
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
PREFIX, MARKER = "kaliv-hukommelse-", "KUN-TIL-HUKOMMELSESPROEVEN.txt"
OLLAMA = "http://127.0.0.1:11434"
MEMORY_SWITCHES = ("KALIV_MEMORY4_CHAT_ENABLED", "KALIV_MEMORY4_CHAT_WRITE_ENABLED", "KALIV_MEMORY4_CONTEXT_ENABLED",
                   "KALIV_MEMORY4_WRITE_ENABLED", "KALIV_PERSONAL_MEMORY_API", "KALIV_CONVERSATIONS_API")
# What a process needs of its surroundings to run at all. No setting of ours is among them.
KEPT = {"PATH", "PATHEXT", "SYSTEMROOT", "WINDIR", "SYSTEMDRIVE", "COMSPEC", "TEMP", "TMP", "TMPDIR", "HOME", "USERPROFILE",
        "HOMEDRIVE", "HOMEPATH", "APPDATA", "PROGRAMDATA", "PROGRAMFILES", "PROGRAMFILES(X86)", "PROGRAMW6432", "USERNAME",
        "NUMBER_OF_PROCESSORS", "PROCESSOR_ARCHITECTURE", "LANG", "LC_ALL", "VIRTUAL_ENV", "LD_LIBRARY_PATH"}


class Refused(Exception):
    """Said to the person at the rig as it is."""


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


def nobody_listens(port):
    with socket.socket() as s:
        s.settimeout(1)
        if s.connect_ex(("127.0.0.1", port)) == 0:
            return False
    with socket.socket() as s:
        try:
            s.bind(("0.0.0.0", port))
        except OSError:
            return False
    return True


class Trial:
    def __init__(self, folder, backend, *, model, admin_key, ollama=OLLAMA, host="127.0.0.1", port=8080, worker_port=8099, memory=True):
        self.folder, self.backend, self.port, self.worker_port = Path(folder), backend, port, worker_port
        self.admin, self.processes = {"X-Admin-Key": admin_key}, []
        inside = lambda name: str(self.folder / name)  # noqa: E731
        self.env = {k: v for k, v in os.environ.items() if k.upper() in KEPT}
        self.env.update({
            # Every file of the worker without a name of its own lands in the data root.
            "KALIV_DATA_DIR": inside("data"), "LOCALAPPDATA": inside("local"), "XDG_DATA_HOME": inside("local"),
            "MODELRIG_DB": inside("rag.db"), "KALIV_AGENT3_MEMORY_DB": inside("memory.db"), "KALIV_AGENT3_MEMORY_STORE": "legacy",
            "MODELRIG_DATA": inside("devices.json"), "MODELRIG_CONVERSATIONS_DIR": inside("conversations"),
            "MODELRIG_HOST": host, "MODELRIG_PORT": str(port), "MODELRIG_WORKER_URL": f"http://127.0.0.1:{worker_port}",
            "MODELRIG_OLLAMA_URL": ollama, "MODELRIG_GEN_MODEL": model, "MODELRIG_ADMIN_KEY": admin_key,
            "KALIV_PERSONAL_MEMORY_GRANT_ADMIN": "1", "KALIV_CONVERSATIONS_GRANT_ADMIN": "1",
            "PYTHONPATH": str(REPO / "worker"), "PYTHONDONTWRITEBYTECODE": "1", "PYTHONUTF8": "1",
        })
        if memory:
            self.env.update(dict.fromkeys(MEMORY_SWITCHES, "1"))

    def start(self):
        for port in (self.worker_port, self.port):
            if not nobody_listens(port):
                raise Refused(f"Noget lytter allerede på port {port}. Stop appliancen først. Intet er startet.")
        apart = {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP} if os.name == "nt" else {"start_new_session": True}
        worker = [sys.executable, "-m", "uvicorn", "app.entrypoint:app", "--host", "127.0.0.1", "--port", str(self.worker_port)]
        try:
            # The trial's folder is also where they stand, for whatever has a path of its own idea.
            for command, port in ((worker, self.worker_port), ([str(self.backend)], self.port)):
                with open(self.folder / "rig.log", "a", encoding="utf-8") as log:
                    self.processes.append(subprocess.Popen(command, cwd=self.folder, env=self.env, stdin=subprocess.DEVNULL,
                                                           stdout=log, stderr=subprocess.STDOUT, **apart))
                self._wait_for(port)
            if self.ask("POST", "/api/v1/pair/start", {}, headers={"X-Admin-Key": "not-" + self.admin["X-Admin-Key"]})[0] == 200:
                raise Refused("Den backend, der svarer, er ikke prøvens egen.")
        except BaseException:
            self.stop()
            raise
        return self

    def _wait_for(self, port):
        until = time.monotonic() + 90
        while True:
            if any(p.poll() is not None for p in self.processes):
                raise Refused("Prøvens egen proces stoppede:\n" + self.written()[-3000:])
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/healthz", timeout=2):
                    return
            except OSError:
                if time.monotonic() > until:
                    raise Refused("Den svarer ikke:\n" + self.written()[-3000:]) from None
                time.sleep(0.1)

    def stop(self):
        while self.processes:
            process = self.processes.pop()
            if process.poll() is None:
                process.terminate()
            try:
                process.wait(15)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(15)

    __enter__ = start

    def __exit__(self, *_exc):
        self.stop()

    def written(self):
        return (self.folder / "rig.log").read_text(encoding="utf-8", errors="replace")

    def ask(self, method, path, body=None, token=None, headers=None):
        request = urllib.request.Request(
            f"http://127.0.0.1:{self.port}{path}", method=method, data=None if body is None else json.dumps(body).encode(),
            headers={**(headers or {}), **({"Authorization": f"Bearer {token}"} if token else {})})
        try:
            with urllib.request.urlopen(request, timeout=60) as answer:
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


def check_checkout(sha, repo=REPO):
    def git(*args):
        return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, check=True).stdout.strip()
    if len(sha) != 40 or git("rev-parse", "HEAD") != sha.lower():
        raise Refused(f"Mappen står på {git('rev-parse', 'HEAD')}, ikke på {sha}.")
    if git("status", "--porcelain"):
        raise Refused("Mappen har ændringer, der ikke er i den SHA. Brug et rent checkout.")


def check_model(model, ollama=OLLAMA):
    try:
        with urllib.request.urlopen(ollama + "/api/tags", timeout=5) as answer:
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
        backend = folder / ("modelrig-server.exe" if os.name == "nt" else "modelrig-server")
        subprocess.run(["go", "build", "-trimpath", "-o", str(backend), "./cmd/modelrig-server"], cwd=REPO / "backend", check=True)
        trial = Trial(folder, backend, model=options.model, admin_key=secrets.token_hex(16), host="0.0.0.0")
        trial.start()
        print(f"Kører {options.sha} med {options.model}. Alt ligger i {folder}")
        at_the_rig(trial)
        return 0
    except (Refused, OSError, subprocess.CalledProcessError) as why:
        print(f"STOPPET: {why}", file=sys.stderr)
        return 1
    finally:
        if trial:
            trial.stop()
        if folder:
            try:
                delete_folder(folder)
                print("Prøvens egne processer er stoppet, og dens mappe er slettet.")
            except (Refused, OSError) as why:
                print(f"Processerne er stoppet, men mappen {folder} blev ikke slettet helt: {why}", file=sys.stderr)


if __name__ == "__main__":
    sys.exit(main())
