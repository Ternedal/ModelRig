#!/usr/bin/env python3
"""The candidate's apps in one folder, and what the rig lacks the day before.

    python -I scripts/trial_kit.py check <folder> --sha <full SHA>
    python -I scripts/trial_kit.py ready --sha <full SHA> --model <Ollama model> --kit <folder> --documents --speech
    python -I scripts/trial_kit.py phone <folder> --sha <full SHA>
    python -I scripts/trial_kit.py pc <folder> --sha <full SHA> --data <folder for the app's data>

``check`` says whether the folder is the kit the workflow ``trial-kit`` built from that
commit, whole and unchanged. ``ready`` looks at this machine and says what is missing for
the trial in docs/RIGDAG_UNIFIED.md. What the trial itself demands is asked of the trial's own
script, scripts/personal_memory_trial.py, and not of a copy here; last, ``ready`` runs the trial
itself to its prompt and stops it, in the trial's own folder, which the trial deletes, or names when it
cannot. With --speech the worker also fetches the recogniser to the rig's common folder for it, where it
stays. Neither is evidence, and a kit is not signed: the sums show a damaged or mixed folder, not who made it.

``phone`` and ``pc`` put the kit's apps to use without touching the daily ones' data: the phone must not
have Kaliv in any profile, and the Windows app gets a home folder of its own, which is asked of the JVM first.

``write`` is for the workflow.
"""
from __future__ import annotations

import sys

sys.dont_write_bytecode = True

import argparse  # noqa: E402
import contextlib  # noqa: E402
import hashlib  # noqa: E402
import importlib.util  # noqa: E402
import io  # noqa: E402
import json  # noqa: E402
import os  # noqa: E402
import re  # noqa: E402
import shutil  # noqa: E402
import stat  # noqa: E402
import subprocess  # noqa: E402
import types  # noqa: E402
from importlib import metadata  # noqa: E402
from pathlib import Path  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
SCHEMA = "kaliv-trial-kit/v1"
SHA = re.compile(r"[0-9a-f]{40}")
VERSION = re.compile(r"[0-9]+\.[0-9]+\.[0-9]+")
MANIFEST = "KIT.json"
KEYS = {"schema", "commit", "version", "run", "files", "evidence"}
EMBED = "nomic-embed-text:latest"  # the worker asks for it without the tag, and Ollama reads that as latest
# The trial's own backend, and the appliance, which has to be stopped.
APP = "dk.ternedal.modelrig"
MARK = "KALIV-PROEVE.txt"  # in the folder that ``pc`` makes
ANDROID = 28  # Android 9, the first whose installer knows -R: do not replace
START = "Prøven kan starte"
VOICE = "Pakkerne til tale"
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


def only_once(pairs: list[tuple[str, object]]) -> dict:
    if len({key for key, _ in pairs}) != len(pairs):
        raise ValueError("et navn står to gange")
    return dict(pairs)


def check(folder: Path, sha: str) -> dict:
    """The kit in the folder, if it is whole and from that commit. Nothing else may lie there."""
    try:
        kit = json.loads((folder / MANIFEST).read_text(encoding="utf-8"), object_pairs_hook=only_once)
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
    if type(kit["run"]) is not str or not re.fullmatch(r"[0-9]+", kit["run"]):
        raise KitError("kørslen i kittet har en forkert form")
    want = names(sha, kit["version"])
    if type(kit["files"]) is not dict or set(kit["files"]) != set(want):
        raise KitError("kittet har ikke netop telefonens og Windows' app")
    for app, name in want.items():
        entry, path = kit["files"][app], folder / name
        if type(entry) is not dict or set(entry) != {"name", "bytes", "sha256"} or entry["name"] != name \
                or type(entry["bytes"]) is not int or entry["bytes"] < 1:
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

_spec = importlib.util.spec_from_file_location("personal_memory_trial", ROOT / "scripts" / "personal_memory_trial.py")
trial = importlib.util.module_from_spec(_spec)


def load_trial() -> None:
    """The trial's own rules. Not for ``write`` and ``check``, which need none of them."""
    if not hasattr(trial, "Trial"):
        _spec.loader.exec_module(trial)


def said(*command: str, timeout: int = 30) -> str | None:
    """What a program says about itself, or None when it is not there or does not answer."""
    found = shutil.which(command[0])
    if found is None:
        return None
    try:
        done = subprocess.run([found, *command[1:]], capture_output=True, text=True, encoding="utf-8",
                              errors="replace", timeout=timeout, cwd=ROOT)
    except (OSError, subprocess.SubprocessError):
        return None
    return done.stdout + done.stderr if done.returncode == 0 else None


def look_checkout(sha: str) -> tuple[bool, str]:
    trial.check_checkout(sha, ROOT)
    return True, f"ren og på {sha[:10]}"


def java_at(home: Path) -> list[str]:
    """The command that starts Java with [home] as its home folder, when the JVM itself says that it does.

    The variable _JAVA_OPTIONS wins over the command line, so neither is believed. [java_env] lets none of Java's
    variables through, and the JVM is asked before any app of ours opens a file."""
    java = shutil.which("java")
    if java is None:
        raise KitError("Java findes ikke: installér Java 21 eller nyere")
    command = [java, f"-Duser.home={home}"]
    done = subprocess.run([*command, "-XshowSettings:properties", "-version"], capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=60, env=java_env(), stdin=subprocess.DEVNULL)
    told = dict(re.findall(r"^ {4}(\S+) = (.*?)\r?$", done.stderr, re.M))
    version = told.get("java.specification.version", "")
    if done.returncode != 0 or not version:
        raise KitError("Java svarer ikke, som den skal")
    if not version.isdigit() or int(version) < 21:
        raise KitError(f"Java {version} er for gammel: installér Java 21 eller nyere")
    if told.get("user.home") != str(home):
        raise KitError(f"Java vil bruge {told.get('user.home')} som hjemmemappe og ikke {home}")
    return command


def java_env() -> dict[str, str]:
    """What a program needs to run at all, by the trial's own list: no option for Java, no address, no key."""
    load_trial()
    return trial.surroundings()


def look_java() -> tuple[bool, str]:
    java_at(ROOT / "ikke-en-mappe")
    return True, "Java 21 eller nyere, og den bruger den hjemmemappe, den får"


def is_ours(folder: Path) -> str:
    """What the mark in a folder of ours says: which folder it is, by its place and by the disk's own number for it.
    So a mark that was copied, or written by somebody else, is no mark."""
    there = os.lstat(folder)
    return f"Data fra en prøve af Kaliv. Mappen kan slettes.\n{folder}\n{there.st_dev}:{there.st_ino}\n"


def lies_here(path: Path, disk: int) -> os.stat_result:
    """The file or folder itself, when it is on this disk and not a way to somewhere else."""
    there = os.lstat(path)
    reparse = getattr(there, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    whole = stat.S_ISDIR(there.st_mode) or stat.S_ISREG(there.st_mode) and there.st_nlink == 1
    if reparse or not whole or there.st_dev != disk:
        raise KitError(f"{path} peger ud af prøvens mappe. Den bliver ikke brugt")
    return there


def nothing_leads_out(folder: Path, disk: int) -> None:
    """Nothing below is a link, a junction, a file with a second name, or on another disk."""
    for path in folder.iterdir():
        if stat.S_ISDIR(lies_here(path, disk).st_mode):
            nothing_leads_out(path, disk)


def real_place(data: Path) -> Path:
    place = data.resolve()
    if os.path.normcase(data.parent.resolve() / data.name) != os.path.normcase(place):
        raise KitError(f"{data} er en genvej til en anden mappe")
    return place


def own_folder(data: Path) -> None:
    """Make the folder, or know it again as the one this tool made. There is no third way out of here."""
    if real_place(data) != data:
        raise KitError(f"{data} er ikke længere, hvor den var")
    try:
        data.parent.mkdir(parents=True, exist_ok=True)
        data.mkdir()  # not if it is there, whenever it came
    except FileExistsError:
        pass
    else:
        with (data / MARK).open("x", encoding="utf-8", newline="\n") as mark:
            mark.write(is_ours(data))
    disk = os.lstat(data).st_dev
    try:
        ours = lies_here(data / MARK, disk).st_size < 4096 and (data / MARK).read_bytes() == is_ours(data).encode()
    except (OSError, KitError):
        ours = False
    if not ours:
        raise KitError(f"{data} er der i forvejen og er ikke lavet af prøven")
    nothing_leads_out(data, disk)


def start_pc(folder: Path, sha: str, data: Path) -> int:
    """The kit's Windows app on data of its own, until it is closed. Java is asked first, since that takes its
    time; the kit and the folder are looked at after it, and the app is the next thing that happens."""
    data = real_place(data)
    command = java_at(data)
    jar = (folder / check(folder, sha)["files"]["windows"]["name"]).resolve()
    own_folder(data)
    print(f"Starter prøvens app med data i {data}. Første gang skal den være tom og ikke parret.", flush=True)
    return subprocess.run([*command, "-jar", str(jar)], env=java_env(), cwd=data, stdin=subprocess.DEVNULL).returncode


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
    """By the system's own list, IPv4 and IPv6 and every address, as the trial looks before it starts."""
    if trial.Trial.who_listens(types.SimpleNamespace(_table=trial.windows_table(ROOT)), port) != "nobody":
        return False, "noget lytter på porten: stop appliancen og gamle prøver"
    return True, "fri"


def look_model(model: str, ollama: str | None = None) -> tuple[bool, str]:
    trial.check_model(model, ollama or trial.OLLAMA)
    return True, model


# The worker's own two functions, in a process with the trial's own surroundings: whatever voice, model and card
# the trial would speak and listen with. What is missing there, a file or a library, is missing here too.
SPEAK = """
import sys
from app import voice_asr, voice_tts
try:
    voice_tts.synthesize_to_wav("Hej, jeg hedder Kaliv. Hvad kan jeg hjælpe med?", sys.argv[1])
    heard = voice_asr.transcribe_wav(sys.argv[1])["text"]
except Exception as why:
    sys.exit(f"{type(why).__name__}: {why}")
print("HEARD", " ".join(heard.split()))
"""


def speak(run) -> None:
    """Let the trial that runs say one sentence and hear it again. The first time, the recogniser is fetched."""
    run.commands()
    python, env = run._python
    try:
        done = subprocess.run([*python, "-P", "-c", SPEAK, str(run.folder / "tale.wav")], cwd=run.folder, env=env,
                              stdin=subprocess.DEVNULL, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=3600)
    except subprocess.TimeoutExpired:
        raise trial.Refused("talen blev ikke færdig på en time") from None
    heard = re.search(r"^HEARD (.*\w.*)$", done.stdout, re.M)
    if done.returncode != 0 or not heard:
        raise trial.Refused(f"talen virker ikke: {' '.join(done.stderr.split())[-600:] or 'der blev ikke hørt et ord'}")


def look_start(sha: str, model: str, speech: bool = False) -> tuple[bool, str]:
    """The trial itself, by its own ``main``, with somebody at the prompt who only says stop. So there is no
    second account here of what belongs to a start: what is added to the trial's is tried here too."""
    asked: list[str] = []
    prompt = trial.at_the_rig
    heard, wrong = (io.TextIOWrapper(io.BytesIO(), encoding="utf-8", write_through=True) for _ in range(2))

    def stop(question: str) -> str:
        asked.append(question)
        return "stop"

    def at_the_rig(run):
        if speech:
            speak(run)
        return prompt(run, say=lambda _text: None, read=stop)

    try:
        trial.at_the_rig = at_the_rig
        with contextlib.redirect_stdout(heard), contextlib.redirect_stderr(wrong):
            status = trial.main(["--sha", sha, "--model", model])
    finally:
        trial.at_the_rig = prompt
    diagnosis = wrong.buffer.getvalue()
    if status != 0 or len(asked) != 1 or diagnosis:
        return False, " ".join(diagnosis.decode("utf-8", "replace").split()) or "den kom ikke til sin prompt og sagde ikke hvorfor"
    return True, "bygget, startet, klar ved prompten og stoppet igen" + (", og den kunne tale og høre" if speech else "")


def one_phone() -> str:
    """The one device that is connected, when no profile on it has Kaliv, or has kept data from it.

    The trial changes the app's pairing and settings, and an older APK put back does not bring them back. So every
    profile has to answer, with a whole list and nothing else: what cannot be read may be the daily app."""
    text = said("adb", "devices")
    if text is None:
        raise KitError("adb findes ikke eller svarer ikke: installér platform-tools")
    found = re.findall(r"^(\S+)\t(\S+)\s*$", text, re.M)
    if [state for _, state in found] != ["device"]:
        raise KitError("adb ser " + (", ".join(f"{serial} ({state})" for serial, state in found) or "ingen enhed") + "; der skal være netop én")
    serial = found[0][0]

    level = (said("adb", "-s", serial, "shell", "getprop", "ro.build.version.sdk") or "").strip()
    if not re.fullmatch(r"[0-9]{1,3}", level) or int(level) < ANDROID:
        raise KitError(f"enheden skal have Android 9 eller nyere (den siger API {level or 'ingenting'}): før det kan en installation ikke "
                       "få forbud mod at erstatte en app")

    def lines(*ask: str) -> list[str]:
        return [line.strip() for line in (said("adb", "-s", serial, "shell", "pm", "list", *ask) or "").splitlines() if line.strip()]

    head, *rest = lines("users") or [""]
    users = [re.fullmatch(r"UserInfo\{(\d+):.*\}(?: running)?", line) for line in rest]
    if head != "Users:" or not users or not all(users) or "0" not in [user[1] for user in users]:
        raise KitError("enheden siger ikke klart, hvilke brugerprofiler den har")
    for user in (user[1] for user in users):
        apps = lines("packages", "-u", "--user", user)  # -u: also those that are gone, but left their data
        if "package:android" not in apps or not all(re.fullmatch(r"package:[\w.]+", app) for app in apps):
            raise KitError(f"enheden viser ikke alle apps i profil {user}, så Kaliv kan være der. Brug en enhed uden den profil")
        if f"package:{APP}" in apps:
            raise KitError(f"enheden har Kaliv eller dens data i forvejen (profil {user}). Brug en anden enhed")
    return serial


def look_phone() -> tuple[bool, str]:
    one_phone()
    return True, "én enhed er klar, og ingen profil på den har Kaliv"


def put_on_phone(folder: Path, sha: str) -> None:
    """The kit's app on the device that was looked at, and never in place of another: -R forbids it, which the
    installer else does by itself. An Android that does not know -R refuses the whole command."""
    apk = folder / check(folder, sha)["files"]["android"]["name"]
    serial = one_phone()
    done = said("adb", "-s", serial, "install", "-R", "--user", "0", str(apk.absolute()), timeout=600)
    if done is None or not re.search(r"^Success\s*$", done, re.M):
        raise KitError("enheden tog ikke imod appen. Installér den ikke på en anden måde")
    print("Prøvens app er på enheden.")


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
        ("Workerens pakker", lambda: look_packages("requirements.txt")),
        ("Java til Windows-appen", look_java),
        ("Modellen", lambda: look_model(model)),
        ("Testenheden", look_phone),
        *([("Modellen til dokumenter", lambda: look_model(EMBED))] if documents else []),
        *([(VOICE, lambda: look_packages("requirements-release-voice.txt"))] if speech else []),
        *((f"Port {port}, {use}", lambda port=port: look_port(port)) for port, use in PORTS.items()),
    ]
    load_trial()
    missing: list[str] = []

    def line(name: str, look) -> None:
        try:
            good, text = look()
        except (trial.Refused, KitError) as why:
            good, text = False, str(why)
        except Exception as why:  # what could not be looked at is not there
            good, text = False, f"kunne ikke kontrolleres ({type(why).__name__}: {why})"
        if not good:
            missing.append(name)
        say(f"{'OK    ' if good else 'MANGLER'} {name}: {text}")

    for name, look in looks:
        line(name, look)
    if {"Checkout", "Workerens pakker", "Modellen", VOICE, f"Port {trial.PORT}, {PORTS[trial.PORT]}"} & set(missing):
        line(START, lambda: (False, "ikke forsøgt, før checkout, pakker, model og port er på plads"))
    else:
        say("Bygger og starter prøven for at se, om den kan. Det tager et par minutter"
            + (", og første gang hentes talegenkendelsen, som fylder flere GB" if speech else "") + " ...")
        line(START, lambda: look_start(sha, model, speech))
    say("Klar til prøven." if not missing else f"{len(missing)} ting mangler. Ret dem, og kør igen.")
    return 1 if missing else 0


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description="Prøvekittet og riggen før en rigdag.")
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
    phone = does.add_parser("phone", help="læg kittets app på en enhed, der ikke har Kaliv")
    pc = does.add_parser("pc", help="start kittets Windows-app med sin egen mappe til data")
    for command in (phone, pc):
        command.add_argument("folder", type=Path)
        command.add_argument("--sha", type=full_sha, required=True)
    pc.add_argument("--data", type=Path, required=True)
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
        if args.does == "pc":
            return start_pc(args.folder, args.sha, args.data)
        if args.does == "phone":
            put_on_phone(args.folder, args.sha)
            return 0
        if args.does == "write":
            kit = write(args.out, args.sha, args.version, args.run, {"android": args.apk, "windows": args.jar})
        else:
            kit = check(args.folder, args.sha)
    except (KitError, OSError, subprocess.SubprocessError) as exc:
        print(f"STOP: {exc}", file=sys.stderr)
        return 1
    print(f"Kittet er helt: {kit['version']} fra {kit['commit']}, kørsel {kit['run']}.")
    for app in kit["files"].values():
        print(f"  {app['sha256']}  {app['name']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
