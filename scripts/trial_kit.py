#!/usr/bin/env python3
"""The candidate's apps in one folder, and what the rig lacks the day before.

    python -I scripts/trial_kit.py check <folder> --sha <full SHA>
    python -I scripts/trial_kit.py ready --sha <full SHA> --model <Ollama model> --kit <folder> --documents --speech

``check`` says whether the folder is the kit the workflow ``trial-kit`` built from that
commit, whole and unchanged. ``ready`` looks at this machine and says what is missing for
the trial in docs/RIGDAG_UNIFIED.md. Both only read. Neither is evidence, and a kit is not
signed: the sums show a damaged or mixed folder, not who made it.

``write`` is for the workflow.
"""
from __future__ import annotations

import sys

sys.dont_write_bytecode = True

import argparse  # noqa: E402
import hashlib  # noqa: E402
import json  # noqa: E402
import re  # noqa: E402
import shutil  # noqa: E402
import socket  # noqa: E402
import subprocess  # noqa: E402
import urllib.error  # noqa: E402
import urllib.request  # noqa: E402
from importlib import metadata  # noqa: E402
from pathlib import Path  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
SCHEMA = "kaliv-trial-kit/v1"
SHA = re.compile(r"[0-9a-f]{40}")
VERSION = re.compile(r"[0-9]+\.[0-9]+\.[0-9]+")
MANIFEST = "KIT.json"
KEYS = {"schema", "commit", "version", "run", "files", "evidence"}
OLLAMA = "http://127.0.0.1:11434"
EMBED = "nomic-embed-text:latest"  # the worker asks for it without the tag, and Ollama reads that as latest
# The trial's own backend, and the appliance, which has to be stopped.
PORTS = {8180: "prøvens backend", 8080: "appliancens backend", 8099: "appliancens worker"}


class KitError(Exception):
    """The kit is not what it should be. The text is for the person at the rig."""


def names(sha: str, version: str) -> dict[str, str]:
    return {"android": f"kaliv-{version}-{sha[:10]}.apk", "windows": f"kaliv-desktop-{version}-{sha[:10]}.jar"}


def digest(path: Path) -> str:
    total = hashlib.sha256()
    with path.open("rb") as source:
        for block in iter(lambda: source.read(1 << 20), b""):
            total.update(block)
    return total.hexdigest()


def full_sha(text: str) -> str:
    if not SHA.fullmatch(text):
        raise argparse.ArgumentTypeError("det skal være hele SHA'en, 40 tegn")
    return text


def write(out: Path, sha: str, version: str, run: str, built: dict[str, Path]) -> dict:
    """Put the two apps in an empty folder under names that carry the commit."""
    if not SHA.fullmatch(sha) or not VERSION.fullmatch(version) or not re.fullmatch(r"[0-9]+", run):
        raise KitError("commit, version eller kørsel har en forkert form")
    out.mkdir(parents=True)
    files = {}
    for app, name in names(sha, version).items():
        if not built[app].is_file() or built[app].stat().st_size == 0:
            raise KitError(f"{app} er ikke bygget: {built[app]}")
        shutil.copyfile(built[app], out / name)
        files[app] = {"name": name, "bytes": (out / name).stat().st_size, "sha256": digest(out / name)}
    kit = {"schema": SCHEMA, "commit": sha, "version": version, "run": run, "files": files, "evidence": False}
    (out / MANIFEST).write_text(json.dumps(kit, indent=2, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
    check(out, sha)
    return kit


def check(folder: Path, sha: str) -> dict:
    """The kit in the folder, if it is whole and from that commit. Nothing else may lie there."""
    try:
        kit = json.loads((folder / MANIFEST).read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise KitError(f"{MANIFEST} er ikke i {folder}") from None
    except (OSError, ValueError) as exc:
        raise KitError(f"{MANIFEST} kan ikke læses: {exc}") from None
    if type(kit) is not dict or set(kit) != KEYS or kit["schema"] != SCHEMA or kit["evidence"] is not False:
        raise KitError(f"{MANIFEST} er ikke et prøvekit")
    if kit["commit"] != sha:
        raise KitError(f"kittet er bygget fra {kit['commit']}, ikke fra {sha}")
    if type(kit["version"]) is not str or not VERSION.fullmatch(kit["version"]):
        raise KitError("versionen i kittet har en forkert form")
    want = names(sha, kit["version"])
    if type(kit["files"]) is not dict or set(kit["files"]) != set(want):
        raise KitError("kittet har ikke netop telefonens og Windows' app")
    for app, name in want.items():
        entry, path = kit["files"][app], folder / name
        if type(entry) is not dict or set(entry) != {"name", "bytes", "sha256"} or entry["name"] != name:
            raise KitError(f"{app} er ikke beskrevet rigtigt i {MANIFEST}")
        if path.is_symlink() or not path.is_file():
            raise KitError(f"{name} mangler")
        if path.stat().st_size != entry["bytes"] or digest(path) != entry["sha256"]:
            raise KitError(f"{name} er ændret eller kun hentet delvist")
    extra = sorted({item.name for item in folder.iterdir()} - {MANIFEST, *want.values()})
    if extra:
        raise KitError("der ligger mere i mappen end kittet: " + ", ".join(extra))
    return kit


# --- what the rig lacks ------------------------------------------------------------------


def said(*command: str) -> str | None:
    """What a program says about itself, or None when it is not there or does not answer."""
    found = shutil.which(command[0])
    if found is None:
        return None
    try:
        done = subprocess.run([found, *command[1:]], capture_output=True, text=True, encoding="utf-8",
                              errors="replace", timeout=30, cwd=ROOT)
    except (OSError, subprocess.SubprocessError):
        return None
    return done.stdout + done.stderr if done.returncode == 0 else None


def look_checkout(sha: str) -> tuple[bool, str]:
    head, changed = said("git", "rev-parse", "HEAD"), said("git", "status", "--porcelain", "--ignored=no")
    if head is None or changed is None:
        return False, "git svarer ikke i denne mappe"
    if head.strip() != sha:
        return False, f"mappen står på {head.strip()[:10]}, ikke på {sha[:10]}: git fetch origin; git checkout --detach {sha}"
    return (False, "mappen har ændringer eller nye filer: git status") if changed.strip() else (True, f"ren og på {sha[:10]}")


def look_version(command: tuple[str, ...], pattern: str, least: tuple[int, ...], fix: str) -> tuple[bool, str]:
    text = said(*command)
    found = re.search(pattern, text or "")
    if not found:
        return False, f"findes ikke eller svarer ikke: {fix}"
    have = tuple(int(part) for part in found[1].split(".")[:2])
    shown = ".".join(map(str, have))
    return (True, shown) if have >= least else (False, f"{shown} er for gammel: {fix}")


def look_packages(name: str) -> tuple[bool, str]:
    """The packages of one list in this very Python, at the versions the candidate pins."""
    wrong = []
    for line in (ROOT / "worker" / name).read_text(encoding="utf-8").splitlines():
        line = line.split("#")[0].strip()
        if not line:
            continue
        pinned = re.fullmatch(r'([A-Za-z0-9_.-]+)==([^\s;]+)(?:\s*;\s*sys_platform == "(\w+)")?', line)
        if not pinned:
            return False, f"{name} har en linje, der ikke kan kontrolleres: {line}"
        if pinned[3] not in (None, sys.platform):
            continue
        try:
            have = metadata.version(pinned[1])
        except metadata.PackageNotFoundError:
            have = "mangler"
        if have != pinned[2]:
            wrong.append(f"{pinned[1]} {have}, skal være {pinned[2]}")
    if wrong:
        return False, "; ".join(wrong) + f": {sys.executable} -m pip install -r worker/{name}"
    return True, f"som i worker/{name}"


def look_port(port: int) -> tuple[bool, str]:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.settimeout(2)
        if probe.connect_ex(("127.0.0.1", port)) == 0:
            return False, f"noget svarer på port {port}: stop appliancen og gamle prøver"
    return True, "fri"


def look_model(model: str, ollama: str = OLLAMA) -> tuple[bool, str]:
    """The name has to be in Ollama's list as it is written: the trial's check_model starts with no other."""
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(ollama + "/api/tags", timeout=10) as answer:
            have = [entry["name"] for entry in json.loads(answer.read(1 << 20))["models"]]
    except (OSError, ValueError, KeyError, TypeError) as exc:
        return False, f"Ollama svarer ikke rigtigt ({type(exc).__name__}): start Ollama"
    if model in have:
        return True, model
    return False, f"{model} står ikke sådan på listen. Ollama har: {', '.join(have) or 'ingen'}"


def look_phone() -> tuple[bool, str]:
    text = said("adb", "devices")
    if text is None:
        return False, "adb findes ikke: installér platform-tools, eller læg APK'en på telefonen på en anden måde"
    found = re.findall(r"^(\S+)\t(\S+)$", text, re.M)
    ready = [serial for serial, state in found if state == "device"]
    if len(ready) == 1:
        return True, "én telefon er klar"
    return False, "adb ser " + (", ".join(f"{serial} ({state})" for serial, state in found) or "ingen telefon") + "; der skal være én"


def ready(sha: str, model: str, kit: Path | None, documents: bool = False, speech: bool = False, say=print) -> int:
    def look_kit() -> tuple[bool, str]:
        if kit is None:
            return False, "ikke kontrolleret: giv mappen med --kit"
        try:
            return True, f"{check(kit, sha)['version']} fra {sha[:10]}"
        except KitError as exc:
            return False, str(exc)

    looks = [
        ("Kittet", look_kit),
        ("Checkout", lambda: look_checkout(sha)),
        ("Go", lambda: look_version(("go", "version"), r"go(\d+\.\d+)", (1, 23), "installér Go 1.23 eller nyere")),
        ("Workerens pakker", lambda: look_packages("requirements.txt")),
        ("Java til Windows-appen", lambda: look_version(("java", "-version"), r'version "(\d+(?:\.\d+)?)', (21,), "installér Java 21 eller nyere")),
        ("Modellen", lambda: look_model(model)),
        ("Telefonen", look_phone),
        *([("Modellen til dokumenter", lambda: look_model(EMBED))] if documents else []),
        *([("Pakkerne til tale", lambda: look_packages("requirements-release-voice.txt"))] if speech else []),
        *((f"Port {port}, {use}", lambda port=port: look_port(port)) for port, use in PORTS.items()),
    ]
    missing = 0
    for name, look in looks:
        good, text = look()
        missing += not good
        say(f"{'OK    ' if good else 'MANGLER'} {name}: {text}")
    say("Klar til prøven." if not missing else f"{missing} ting mangler. Ret dem, og kør igen.")
    return 1 if missing else 0


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description="Prøvekittet og riggen før en rigdag. Læser kun.")
    does = parser.add_subparsers(dest="does", required=True)
    one = does.add_parser("check", help="er mappen kittet fra den SHA?")
    one.add_argument("folder", type=Path)
    one.add_argument("--sha", type=full_sha, required=True)
    two = does.add_parser("ready", help="hvad mangler riggen?")
    two.add_argument("--sha", type=full_sha, required=True)
    two.add_argument("--model", required=True)
    two.add_argument("--kit", type=Path)
    two.add_argument("--documents", action="store_true", help="også det, trinnene med dokumenter kræver")
    two.add_argument("--speech", action="store_true", help="også det, trinnene med tale kræver")
    three = does.add_parser("write", help="til workflowet trial-kit")
    three.add_argument("--sha", type=full_sha, required=True)
    for name in ("version", "run"):
        three.add_argument(f"--{name}", required=True)
    for name in ("apk", "jar", "out"):
        three.add_argument(f"--{name}", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        if args.does == "ready":
            return ready(args.sha, args.model, args.kit, args.documents, args.speech)
        if args.does == "write":
            kit = write(args.out, args.sha, args.version, args.run, {"android": args.apk, "windows": args.jar})
        else:
            kit = check(args.folder, args.sha)
    except (KitError, OSError) as exc:
        print(f"STOP: {exc}", file=sys.stderr)
        return 1
    print(f"Kittet er helt: {kit['version']} fra {kit['commit']}, kørsel {kit['run']}.")
    for app in kit["files"].values():
        print(f"  {app['sha256']}  {app['name']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
