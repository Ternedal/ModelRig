"""The trial kit says no to everything that is not that commit's two apps, whole.

A kit that is accepted wrongly costs the rig day it was made to save: the trial would run on
another commit's app. So each way a folder can be wrong is built here and must be refused,
and each thing the rig can lack is played by a stand-in.

Run: python3 tests/workflow_trial_kit.py
"""
from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests" / "support"))
from source_code import code_of  # noqa: E402

spec = importlib.util.spec_from_file_location("trial_kit", ROOT / "scripts" / "trial_kit.py")
kit = importlib.util.module_from_spec(spec)
spec.loader.exec_module(kit)
kit.load_trial()
trial = kit.trial  # the trial's own script: what it starts with is what ready may call ready
MUST_RUN = os.environ.get("KALIV_TRIAL_MUST_RUN") == "1"  # on Windows in CI, with the worker's packages and Go

passed = failed = 0
A, B = "a" * 40, "b" * 40


def check(cond, msg):
    global passed, failed
    passed, failed = passed + bool(cond), failed + (not cond)
    print(f"  {'PASS' if cond else 'FAIL'}: {msg}")


def refused(call, part=""):
    try:
        call()
    except kit.KitError as exc:
        return part in str(exc)
    return False


def says_no(call, part=""):
    try:
        call()
    except trial.Refused as why:
        return part in str(why)
    return False


def run(*argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = kit.main(list(argv))
        except SystemExit as exc:
            code = exc.code
    return code, out.getvalue() + err.getvalue()


with tempfile.TemporaryDirectory() as temp:
    temp = Path(temp)
    built = {"android": temp / "android.apk", "windows": temp / "windows.jar"}
    built["android"].write_bytes(b"phone" * 100)
    built["windows"].write_bytes(b"desktop" * 100)
    count = 0

    def fresh(change=None, manifest=None):
        """A good kit, then one thing about it changed."""
        global count
        count += 1
        folder = temp / f"kit{count}"
        kit.write(folder, A, "2.0.24", "77", built)
        if change:
            change(folder)
        if manifest:
            data = json.loads((folder / kit.MANIFEST).read_text(encoding="utf-8"))
            manifest(data)
            (folder / kit.MANIFEST).write_text(json.dumps(data), encoding="utf-8")
        return folder

    good = fresh()
    apk, jar = kit.names(A, "2.0.24").values()
    check(kit.check(good, A)["version"] == "2.0.24", "a whole kit from that commit is accepted")
    check(A[:10] in apk and A[:10] in jar, "both file names carry the commit that was built")
    code, text = run("check", str(good), "--sha", A)
    check(code == 0 and apk in text and jar in text, "check prints both sums and ends with 0")
    code, text = run("check", str(good), "--sha", B)
    check(code == 1 and "STOP" in text, "check ends with 1 for another commit")
    check(run("check", str(good), "--sha", A[:10])[0] == 2, "a short SHA is not accepted")
    check(run("check", str(good), "--sha", A + "\n")[0] == 2, "a SHA with a line break is not accepted")

    def flip(name):
        def change(folder):
            data = bytearray((folder / name).read_bytes())
            data[7] ^= 1
            (folder / name).write_bytes(data)
        return change

    check(refused(lambda: kit.check(good, B), "ikke fra"), "another commit's kit is refused")
    for name in (apk, jar):
        check(refused(lambda: kit.check(fresh(flip(name)), A), "ændret"), f"one changed byte in {name[-3:]} is refused")
        check(refused(lambda: kit.check(fresh(lambda f: (f / name).unlink()), A), "mangler"), f"a missing {name[-3:]} is refused")
    check(refused(lambda: kit.check(fresh(lambda f: (f / apk).write_bytes(b"phone")), A), "ændret"), "a half download is refused")
    check(refused(lambda: kit.check(fresh(lambda f: (f / "old.apk").write_bytes(b"x")), A), "old.apk"), "another app beside the kit is refused")
    check(refused(lambda: kit.check(temp / "nothing", A), kit.MANIFEST), "a folder that is not there is refused")
    check(refused(lambda: kit.check(fresh(lambda f: (f / kit.MANIFEST).write_bytes(b"\xff{")), A), "læses"), "an unreadable manifest is refused")
    check(refused(lambda: kit.check(fresh(lambda f: (f / kit.MANIFEST).write_text("[]")), A), "prøvekit"), "a manifest that is a list is refused")
    for what, change in {
        "evidence: true": lambda d: d.update(evidence=True),
        "an unknown key": lambda d: d.update(more=1),
        "another schema": lambda d: d.update(schema="x"),
        "only one app": lambda d: d["files"].pop("windows"),
        "a path as a name": lambda d: d["files"]["android"].update(name="../" + apk),
        "a version that is not one": lambda d: d.update(version="../2"),
        "a version that is a number": lambda d: d.update(version=2),
        "a wrong size": lambda d: d["files"]["android"].update(bytes=1),
        "a size that is text": lambda d: d["files"]["android"].update(bytes=str(d["files"]["android"]["bytes"])),
        "a run that is null": lambda d: d.update(run=None),
        "a run that is a number": lambda d: d.update(run=77),
        "a run that is a word": lambda d: d.update(run="x"),
        "files that are a list of the names": lambda d: d.update(files=["android", "windows"]),
        "an app that is text": lambda d: d["files"].update(android="x"),
    }.items():
        check(refused(lambda: kit.check(fresh(manifest=change), A)), f"a manifest with {what} is refused")

    twice = fresh()
    (twice / kit.MANIFEST).write_text((twice / kit.MANIFEST).read_text(encoding="utf-8").replace("{", '{"run": "1",', 1), encoding="utf-8")
    check(refused(lambda: kit.check(twice, A), "to gange"), "a manifest that says a thing twice is refused")
    void = fresh(lambda f: (f / jar).write_bytes(b""), lambda d: d["files"]["windows"].update(bytes=0, sha256=kit.hashlib.sha256(b"").hexdigest()))
    check(refused(lambda: kit.check(void, A), "beskrevet"), "an empty app is refused, also when the manifest says it is empty")
    check(refused(lambda: kit.write(temp / "w1", A, "2.0.24", "77", {**built, "windows": temp / "no"}), "windows"), "no kit without the Windows app")
    (temp / "empty").write_bytes(b"")
    check(refused(lambda: kit.write(temp / "w2", A, "2.0.24", "77", {**built, "android": temp / "empty"}), "android"), "no kit from an empty app")
    check(refused(lambda: kit.write(temp / "w3", A, "2.0", "77", built)), "no kit with a broken version")
    code, _ = run("write", "--sha", A, "--version", "2.0.24", "--run", "1", "--apk", str(built["android"]),
                  "--jar", str(built["windows"]), "--out", str(good))
    check(code == 1 and kit.check(good, A)["run"] == "77", "an existing folder is not written over")

    # --- what the rig lacks -----------------------------------------------------------
    answers: dict[tuple[str, ...], str | None] = {}
    real_said, kit.said = kit.said, lambda *command: answers.get(command)
    # A small repository that has the trial's script, as its own check demands.
    repo = temp / "repo"
    (repo / "scripts").mkdir(parents=True)
    (repo / "scripts" / "personal_memory_trial.py").write_bytes(
        (ROOT / "scripts" / "personal_memory_trial.py").read_bytes().replace(b"\r\n", b"\n"))

    def git(*args):
        return subprocess.run(["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t", "-c", "core.autocrlf=false",
                               "-c", "commit.gpgsign=false", *args], check=True, capture_output=True, text=True).stdout.strip()

    git("init", "-q")
    git("add", ".")
    git("commit", "-qm", "x")
    sha, real_root, kit.ROOT = git("rev-parse", "HEAD"), kit.ROOT, repo
    check(kit.look_checkout(sha)[0], "a clean checkout on the SHA is ready")
    check(says_no(lambda: kit.look_checkout(B), "ikke på"), "a checkout on another SHA is not")
    (repo / "new.py").write_text("x")
    check(says_no(lambda: kit.look_checkout(sha), "ændringer"), "a checkout with a new file is not")
    (repo / "new.py").unlink()
    kit.ROOT = real_root

    # Java, for real: the variable that wins over the command line is set, and must not get through.
    def kit_says_no(call, part=""):
        try:
            call()
        except kit.KitError as why:
            return part in str(why)
        return False

    daily, before = temp / "daily", dict(os.environ)
    (daily / ".modelrig").mkdir(parents=True)
    (daily / ".modelrig" / "modelrig.db").write_bytes(b"mine")
    def lead(link, to):
        """A folder that is another: a junction on Windows, which anybody may make, and a link elsewhere."""
        if os.name == "nt":
            subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(to)], check=True, capture_output=True)
        else:
            link.symlink_to(to, target_is_directory=True)

    def made(name):
        """A folder as ``pc`` makes it, with what the app leaves in it."""
        folder = (temp / name).resolve()
        (folder / ".modelrig" / "deep").mkdir(parents=True)
        (folder / ".modelrig" / "modelrig.db").write_bytes(b"trial")
        (folder / kit.MARK).write_text(kit.is_ours(folder), encoding="utf-8", newline="\n")
        return folder

    def own(folder):
        kit.own_folder(kit.real_place(folder))
        return True

    check(own(made("d1")) and (temp / "d1" / ".modelrig" / "modelrig.db").read_bytes() == b"trial", "the trial's own folder can be used again")
    check(own(temp / "new" / "pc") and [path.name for path in (temp / "new" / "pc").iterdir()] == [kit.MARK] and own(temp / "new" / "pc"),
          "a folder that is not there is made, with its mark, and can be used again")
    for what, where in (("the data folder", ".modelrig"), ("a folder deep in it", ".modelrig/deep")):
        folder = made("link" + str(len(where)))
        shutil.rmtree(folder / where)
        lead(folder / where, daily / ".modelrig")
        check(kit_says_no(lambda: own(folder), "peger ud"), f"{what} that is another folder is refused")
    folder = made("hard")
    (folder / ".modelrig" / "modelrig.db").unlink()
    os.link(daily / ".modelrig" / "modelrig.db", folder / ".modelrig" / "modelrig.db")
    check(kit_says_no(lambda: own(folder), "peger ud"), "a database that is the daily one under a second name is refused")
    if os.name != "nt":
        folder = made("soft")
        (folder / ".modelrig" / "modelrig.db-wal").symlink_to(daily / ".modelrig" / "nothing-yet")
        check(kit_says_no(lambda: own(folder), "peger ud"), "a link to a file that is not there yet is refused")
    lead(temp / "whole", made("target"))
    check(kit_says_no(lambda: own(temp / "whole"), "genvej"), "a folder that as a whole is another is refused")
    if os.name != "nt":
        (temp / "nowhere").symlink_to(temp / "not-there-yet")
        check(kit_says_no(lambda: own(temp / "nowhere"), "genvej"), "and so is a link to a folder that is not there yet")
    shutil.copytree(made("first"), temp / "copy")
    check(kit_says_no(lambda: own(temp / "copy"), "ikke lavet af"), "a copied mark is no mark")
    (temp / "first").rename(temp / "moved")
    check(kit_says_no(lambda: own(temp / "moved"), "ikke lavet af"), "nor is the mark of a folder that was moved")
    shutil.copytree(temp / "moved", temp / "first")
    check(kit_says_no(lambda: own(temp / "first"), "ikke lavet af"), "nor one in another folder at the same place")
    for text in ("", "Data fra en prøve af Kaliv. Mappen kan slettes.\n"):
        folder = made(f"mark{len(text)}")
        (folder / kit.MARK).write_text(text, encoding="utf-8")
        check(kit_says_no(lambda: own(folder), "ikke lavet af"), f"a mark that only says {text!r} is no mark")
    (temp / "x").write_text("x")
    check(kit_says_no(lambda: own(temp / "x"), "ikke lavet af"), "a file is no folder")
    (temp / "bare").mkdir()
    check(kit_says_no(lambda: own(temp / "bare"), "ikke lavet af") and not any((temp / "bare").iterdir()), "an empty folder somebody else made gets no mark")
    folder = made("marklink")
    (folder / kit.MARK).rename(temp / "elsewhere")
    os.link(temp / "elsewhere", folder / kit.MARK)
    check(kit_says_no(lambda: own(folder), "ikke lavet af"), "a mark under a second name is no mark")
    folder = made("markbig")
    (folder / kit.MARK).write_bytes(kit.is_ours(folder).encode() + b" " * 5000)
    check(kit_says_no(lambda: own(folder), "ikke lavet af"), "a mark with more in it is no mark")
    if os.name != "nt":
        folder = made("markpipe")
        (folder / kit.MARK).unlink()
        os.mkfifo(folder / kit.MARK)
        check(kit_says_no(lambda: own(folder), "ikke lavet af"), "a mark that is a pipe is refused, and not waited for")

    if shutil.which("java") and shutil.which("javac") and shutil.which("jar"):
        os.environ.update({name: f"-Duser.home={daily}" for name in ("_JAVA_OPTIONS", "JAVA_TOOL_OPTIONS", "JDK_JAVA_OPTIONS")})
        os.environ.update(MODELRIG_LOCAL_URL="http://daily", OLLAMA_API_KEY="k", KALIV_X="1")
        plain = subprocess.run([shutil.which("java"), f"-Duser.home={temp}", "-XshowSettings:properties", "-version"], capture_output=True, text=True).stderr
        check(f"user.home = {daily}" in plain, "a plain java -Duser.home goes to the daily folder when _JAVA_OPTIONS says so")
        # A small app that does what ours does: it opens a file in user.home at once, and tells what it was given.
        source = temp / "App.java"
        source.write_text("""public class App { public static void main(String[] a) throws Exception {
            var home = java.nio.file.Path.of(System.getProperty("user.home"), ".modelrig");
            java.nio.file.Files.createDirectories(home);
            java.nio.file.Files.writeString(home.resolve("modelrig.db"), String.join(",", new java.util.TreeSet<>(System.getenv().keySet())));
            System.exit(7); } }""", encoding="utf-8")
        for command in (["javac", "-d", str(temp / "classes"), str(source)],
                        ["jar", "--create", "--file", str(temp / "app.jar"), "--main-class", "App", "-C", str(temp / "classes"), "."]):
            subprocess.run([shutil.which(command[0]), *command[1:]], check=True, capture_output=True, env=trial.surroundings())
        kit.write(temp / "javakit", A, "2.0.24", "77", {**built, "windows": temp / "app.jar"})
        try:
            version_ok = kit.look_java()[0]
        except kit.KitError as why:
            version_ok = "for gammel" in str(why) and not MUST_RUN
        check(version_ok, "the Java here is looked at by its own word")
        pc_data = temp / "pc data"
        code, text = run("pc", str(temp / "javakit"), "--sha", A, "--data", str(pc_data))
        if code != 7 and not MUST_RUN and "for gammel" in text:
            print("  (the Java here is older than 21: the start is not tried)")
        else:
            given = (pc_data / ".modelrig" / "modelrig.db").read_text() if (pc_data / ".modelrig").is_dir() else "nothing"
            check(code == 7 and given != "nothing", f"the app runs with its data in the folder it was given {code} {text}")
            check(not re.search("JAVA|MODELRIG|KALIV|OLLAMA", given), f"it is given no option, address or key: {given[:60]}")
            check(run("pc", str(temp / "javakit"), "--sha", A, "--data", str(pc_data))[0] == 7, "it can be started again on the same data")
        check((daily / ".modelrig" / "modelrig.db").read_bytes() == b"mine", "the daily data is as it was")
        code, text = run("pc", str(temp / "javakit"), "--sha", A, "--data", str(daily))
        check(code == 1 and "ikke lavet af prøven" in text and (daily / ".modelrig" / "modelrig.db").read_bytes() == b"mine", "a folder that is there already is refused")
        if (pc_data / ".modelrig").is_dir():  # the same, with the trial's own folder leading to the daily one
            shutil.rmtree(pc_data / ".modelrig")
            lead(pc_data / ".modelrig", daily / ".modelrig")
            code, text = run("pc", str(temp / "javakit"), "--sha", A, "--data", str(pc_data))
            check(code == 1 and "peger ud" in text and (daily / ".modelrig" / "modelrig.db").read_bytes() == b"mine",
                  "the trial's own folder with a link to the daily data: the app is not started, and the data is as it was")
        check(run("pc", str(temp / "javakit"), "--sha", B, "--data", str(temp / "other"))[0] == 1 and not (temp / "other").exists(), "another SHA's kit is not started")
        real_env, kit.java_env = kit.java_env, lambda: {**trial.surroundings(), "_JAVA_OPTIONS": f"-Duser.home={daily}"}
        code, text = run("pc", str(temp / "javakit"), "--sha", A, "--data", str(temp / "fresh"))
        check(code == 1 and ("hjemmemappe" in text or "for gammel" in text) and not (temp / "fresh").exists(), "should an option get through, the JVM's own word stops it before the app")
        kit.java_env = real_env

        # What comes while Java is asked, which takes its time, is seen too.
        real_java = kit.java_at

        def meanwhile(happens):
            def java_at(home):
                command = real_java(home)
                happens(home)
                return command
            return java_at

        def foreign(home):
            (home / ".modelrig").mkdir(parents=True)
            (home / ".modelrig" / "modelrig.db").write_bytes(b"foreign")

        def turned(home):
            shutil.rmtree(home / ".modelrig", ignore_errors=True)
            lead(home / ".modelrig", daily / ".modelrig")

        def swapped(home):
            home.rename(temp / "aside")
            lead(home, daily)

        if (pc_data / ".modelrig").exists():
            for name, happens, known, part in (("came", foreign, False, "ikke lavet af"), ("turned", turned, True, "peger ud"), ("swapped", swapped, True, "genvej")):
                home = temp / f"while {name}"
                check(not known or run("pc", str(temp / "javakit"), "--sha", A, "--data", str(home))[0] == 7, f"{name}: the folder was good before")
                kit.java_at = meanwhile(happens)
                code, text = run("pc", str(temp / "javakit"), "--sha", A, "--data", str(home))
                kit.java_at = real_java
                check(code == 1 and part in text and (daily / ".modelrig" / "modelrig.db").read_bytes() == b"mine"
                      and (known or (home / ".modelrig" / "modelrig.db").read_bytes() == b"foreign"), f"a folder that {name} while Java was asked: the app is not started, and nothing in it is touched")
        os.environ.clear()
        os.environ.update(before)
    else:
        check(not MUST_RUN, "no JDK on this machine: the start of the Windows app is not tried")

    def java_says(text, code=0):
        kit.subprocess = type("Sub", (), {"run": staticmethod(lambda *a, **k: subprocess.CompletedProcess(a, code, "", text)), "DEVNULL": None})
        real_which, kit.shutil.which = kit.shutil.which, lambda name: name
        try:
            return kit.look_java()[0]
        except kit.KitError:
            return False
        finally:
            kit.subprocess, kit.shutil.which = subprocess, real_which

    home = f"    user.home = {kit.ROOT / 'ikke-en-mappe'}\n"
    for version, want in (("21", True), ("25", True), ("17", False), ("1.8", False)):
        check(java_says(f"    java.specification.version = {version}\n{home}") is want, f"Java {version} is {'enough' if want else 'too old'}")
    check(not java_says(home) and not java_says(f"    java.specification.version = 21\n{home}", 1) and not java_says("    java.specification.version = 21\n"),
          "a Java that does not say its version or its home, or fails, is not ready")

    # The phone: every profile has to answer in full, and none may have Kaliv or its data.
    phones, sdk = ("adb", "devices"), ("adb", "-s", "R5", "shell", "getprop", "ro.build.version.sdk")

    def asks(*ask):
        return ("adb", "-s", "R5", "shell", "pm", "list", *ask)

    def phone_says(users="Users:\n\tUserInfo{0:Ejer:c13} running\n", **apps):
        for key in [key for key in answers if key[0] == "adb"]:
            del answers[key]
        answers[phones] = "List of devices attached\nR5\tdevice\n\n"
        answers[asks("users")] = users
        answers[sdk] = "34\r\n"
        for user in ("0", "10"):
            answers[asks("packages", "-u", "--user", user)] = apps.get("u" + user, "package:android\r\npackage:dk.ternedal.modelrig.a425f\r\n")

    def phone_ready():
        try:
            return kit.look_phone()[0]
        except kit.KitError:
            return False

    two = "Users:\n\tUserInfo{0:Ejer:c13} running\n\tUserInfo{10:Arbejde {x}:30} running\n"
    phone_says()
    check(phone_ready(), "one phone without Kaliv is ready")
    for text in ("List of devices attached\n\n", None, "List of devices attached\nR5\tunauthorized\n", "List of devices attached\nR5\tdevice\nR6\tdevice\n",
                 "List of devices attached\nR5\tdevice\nR6\toffline\n"):
        answers[phones] = text
        check(not phone_ready(), f"adb {text!r} is not ready")
    for level, want in (("28\n", True), ("36\n", True), ("27\n", False), ("26\n", False), ("", False), (None, False), ("x\n", False), ("34\nx\n", False)):
        phone_says()
        answers[sdk] = level
        check(phone_ready() is want, f"a device that says API {level!r} is {'ready' if want else 'not ready'}")
    phone_says(two)
    check(phone_ready(), "two profiles that both answer, without Kaliv, are ready")
    mine = "package:android\npackage:dk.ternedal.modelrig\n"
    for what, says in {"Kaliv in the first profile": {"u0": mine}, "Kaliv in the other profile": {"u10": mine},
                       "a profile that may not be seen": {"u10": "Error: Cannot access user 10\npackage:android\n"},
                       "a profile with a line that is no app": {"u0": "package:android\nwarning\n"},
                       "a profile that does not answer": {"u10": None}, "an empty list": {"u10": ""},
                       "a list without android": {"u0": "package:a.b\n"}}.items():
        phone_says(two, **says)
        check(not phone_ready(), f"{what}: not ready")
    for users in (None, "", "Users:\n", "Users:\n\tUserInfo{10:x:30} running\n", "Users:\n\tUserInfo{0:x:13} running\nError: no\n", "\tUserInfo{0:x:13}\n", "Warning\n\tUserInfo{0:x:13}\n"):
        phone_says(users)
        check(not phone_ready(), f"the profiles {users!r} are not ready")

    def install(answer, **says):
        phone_says(two, **says)
        tried: list[tuple[str, ...]] = []

        def play(*command, timeout=30):
            if "install" in command:
                tried.append(command)
                return answer
            return answers.get(command)

        kit.said = play
        code, _ = run("phone", str(good), "--sha", A)
        return code, tried

    code, tried = install("Performing Streamed Install\nSuccess\n")
    check(code == 0 and tried == [("adb", "-s", "R5", "install", "-R", "--user", "0", str((good / apk).absolute()))],
          "the kit's app is put on the phone that was looked at, and may not replace another")
    check(install(None)[0] == 1 and install("Failure [INSTALL_FAILED_ALREADY_EXISTS]\n")[0] == 1, "a phone that refuses is a stop")
    code, tried = install("Success\n", u10=mine)
    check(code == 1 and not tried, "with Kaliv in a profile, nothing is installed")
    kit.said = lambda *command: answers.get(command)
    phone_says()
    gradle = code_of(ROOT / "android/app/build.gradle.kts")
    check(f'applicationId = "{kit.APP}"' in gradle, "the app looked for is the one that is built")

    def listening(family, address):
        busy = socket.socket(family, socket.SOCK_STREAM)
        if family == socket.AF_INET6:
            busy.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 1)
        busy.bind((address, 0))
        busy.listen()
        return busy

    for family, address in ((socket.AF_INET, "127.0.0.1"), (socket.AF_INET, "0.0.0.0"), (socket.AF_INET6, "::1"), (socket.AF_INET6, "::")):
        try:
            busy = listening(family, address)
        except OSError:
            check(not MUST_RUN and family == socket.AF_INET6, f"no IPv6 on this machine: {address} is not tried")
            continue
        with busy:
            port = busy.getsockname()[1]
            check(not kit.look_port(port)[0], f"a port somebody listens on at {address} is not free")
        check(kit.look_port(port)[0], f"the port at {address} is free afterwards")

    class Ollama(BaseHTTPRequestHandler):
        body = json.dumps({"models": [{"name": "qwen:7b"}, {"name": "plain:latest"}]}).encode()

        def do_GET(self):
            if self.path == "/moved/api/tags":
                self.send_response(302)
                self.send_header("Location", "/api/tags")
                self.end_headers()
                return
            self.send_response(200)
            self.end_headers()
            self.wfile.write(self.body)

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Ollama)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    at = f"http://127.0.0.1:{server.server_port}"
    check(kit.look_model("qwen:7b", at)[0], "a model Ollama has is ready")
    check(kit.look_model("plain:latest", at)[0] and says_no(lambda: kit.look_model("plain", at)), "the tag has to be written")
    check(says_no(lambda: kit.look_model("qwen", at)), "another tag of the model is not ready")
    check(says_no(lambda: kit.look_model("qwen:7b", at + "/moved")), "an Ollama that sends the question on is not ready")
    for body in (b"{}", b"[]", b"no", b'{"models":[1]}', b'{"models":[{"name":"x","name":"qwen:7b"}]}',
                 b'{"models":[{"name":"qwen:7b","size":NaN}]}'):
        Ollama.body = body
        check(says_no(lambda: kit.look_model("qwen:7b", at)), f"the answer {body!r} is refused")
    server.shutdown()
    server.server_close()
    check(says_no(lambda: kit.look_model("qwen:7b", at)), "no Ollama is not ready")

    real_version, real_platform = kit.metadata.version, sys.platform
    base, voice = "requirements.txt", "requirements-release-voice.txt"
    pins = {name: value for file in (base, voice)
            for name, value in re.findall(r"^([\w.-]+)==([^\s;]+)", (ROOT / "worker" / file).read_text(encoding="utf-8"), re.M)}
    here = dict(pins)

    def installed(name):
        if name not in here:
            raise kit.metadata.PackageNotFoundError(name)
        return here[name]

    kit.metadata.version = installed
    check(pins and kit.look_packages(base)[0] and kit.look_packages(voice)[0], "the pinned packages are ready")
    here["fastapi"] = "0.1"
    check(not kit.look_packages(base)[0] and "fastapi 0.1" in kit.look_packages(base)[1], "another version is named")
    del here["nvidia-cublas-cu12"]
    for platform, want in (("win32", False), ("linux", True)):
        sys.platform = platform
        check(kit.look_packages(voice)[0] is want, f"a package for Windows alone is {'not ' if want else ''}asked for on {platform}")
    sys.platform = real_platform
    kit.metadata.version, real_root, kit.ROOT = real_version, kit.ROOT, temp
    (temp / "worker").mkdir()
    (temp / "worker" / "odd.txt").write_text("thing>=1\n", encoding="utf-8")
    check(not kit.look_packages("odd.txt")[0], "a line that cannot be checked is not ready")
    kit.ROOT = real_root

    # look_start: the trial's own main, with its parts played. What main does is not repeated in the tool.
    done: list[str] = []

    def fake(name, fails="", result=None, why=None):
        def step(*args, **more):
            done.append(name)
            if name == fails:
                raise why or trial.Refused(f"nej til {name}")
            return result
        return step

    def start(fails="", gone=True, lost=None, why=None, speech=False):
        done.clear()
        play = lambda name, result=None: fake(name, fails, result, why)  # noqa: E731
        running = type("Running", (), {"lost": lost, "port": 1, **{n: staticmethod(play(n)) for n in ("start", "begin_reading", "stop")}})()
        mine = {"check_checkout": play("checkout"), "check_model": play("model"), "new_folder": play("folder", temp), "take_out": play("take_out", temp),
                "build": play("build", temp), "Trial": play("trial", running), "clean_up": play("clean_up", gone)}
        before = {name: getattr(trial, name) for name in (*mine, "at_the_rig")}
        for name, value in mine.items():
            setattr(trial, name, value)
        try:
            return kit.look_start(A, "m", speech)
        finally:
            check(trial.at_the_rig is before["at_the_rig"], "the trial's prompt is its own again")
            for name, value in before.items():
                setattr(trial, name, value)

    steps = ["checkout", "model", "folder", "take_out", "build", "trial", "start", "begin_reading", "stop", "clean_up"]
    check(start()[0] is True and done == steps, "the trial goes the whole way to its prompt, is stopped and deleted")
    for number, at_step in enumerate(steps[:-1]):
        good_start, text = start(at_step)
        want = steps[:number + 1] + ([] if number < 3 else ["clean_up"] if number < 6 else ["stop", "clean_up"] if number < 8 else ["clean_up"])
        check(not good_start and f"nej til {at_step}" in text and done == want, f"{at_step} is refused: not ready, it says why, and what was made is cleaned up")
    check(start("begin_reading", why=OSError("væk"))[0] is False and done[-2:] == ["stop", "clean_up"], "the same when the pairing ends in an OSError")
    check(start(gone=False)[0] is False, "a folder that is left behind is not ready")
    check(start(lost="x")[0] is False, "a trial that was lost on the way is not ready")
    real_main, trial.main = trial.main, lambda argv: 0
    check(kit.look_start(A, "m")[0] is False, "a main that never came to its prompt is not ready")
    trial.main = real_main

    # --speech: one sentence said and heard by the worker's own functions, in the trial's own surroundings.
    def speaking(tts, asr, worker=None):
        """A run whose worker has these two functions, or the real one's."""
        home = Path(tempfile.mkdtemp(dir=temp))
        if worker is None:
            worker = home / "worker"
            (worker / "app").mkdir(parents=True)
            (worker / "app" / "__init__.py").write_text("")
            (worker / "app" / "voice_tts.py").write_text("def synthesize_to_wav(text, out_path):\n    " + tts, encoding="utf-8")
            (worker / "app" / "voice_asr.py").write_text("def transcribe_wav(path):\n    " + asr, encoding="utf-8")
        more = {**trial.surroundings(PYTHONPATH=str(worker), PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1"), "HOME": str(home), "USERPROFILE": str(home)}
        return type("Run", (), {"folder": home, "_python": ([sys.executable], more), "commands": lambda self: None})()

    says, hears = "open(out_path, 'w').write(text)", "return {'text': open(path).read()}"
    try:
        kit.speak(speaking(says, hears))
        check(True, "what was said is heard: speech is ready")
    except trial.Refused as why:
        check(False, f"what was said is heard: {why}")
    for what, tts, asr, part in (("no voice file", "raise RuntimeError('ingen\\nstemme')", hears, "RuntimeError: ingen stemme"),
                                 ("no recogniser", says, "raise OSError('cublas')", "OSError: cublas"),
                                 ("nothing heard", says, "return {'text': ' . '}", "ikke hørt et ord"),
                                 ("a worker that dies", says, "import os; os._exit(3)", "virker ikke"),
                                 ("a worker that dies after the word", says, "print('HEARD x', flush=True); import os; os._exit(3)", "virker ikke")):
        check(says_no(lambda: kit.speak(speaking(tts, asr)), part), f"{what}: not ready, and it says why")
    try:
        kit.speak(speaking("", "", ROOT / "worker"))
        check(False, "the real worker without a voice is not ready")
    except trial.Refused as why:
        check("piper" in str(why).lower(), f"the real worker without a voice is not ready, in its own words: {str(why)[:90]}")
    real_speak, spoken = kit.speak, []
    kit.speak = lambda run: spoken.append(run)
    check(start()[0] and not spoken and start(speech=True)[0] and len(spoken) == 1, "the trial speaks only with --speech")

    def dumb(run):
        raise trial.Refused("stum")

    kit.speak = dumb
    good_start, text = start(speech=True)
    check(not good_start and "stum" in text and done == steps, "a trial that cannot speak is not ready, and is stopped and deleted")
    kit.speak = real_speak

    # ready() as a whole: 0 only when every line is OK.
    names = ("look_checkout", "look_packages", "look_java", "look_model", "look_phone", "look_port", "look_start")
    real = {name: getattr(kit, name) for name in names}
    lines: list[str] = []
    started: list[int] = []

    def rig(**other):
        for name in names:
            setattr(kit, name, lambda *a: (True, "x"))
        kit.look_start = lambda *a: (started.append(1) or True, "x")
        for name, value in other.items():
            setattr(kit, name, value)
        started.clear()
        lines.clear()

    def no(why):
        def look(*_args):
            raise why
        return look

    rig()
    check(kit.ready(A, "m", good, say=lines.append) == 0 and lines[-1] == "Klar til prøven." and started, "everything there: ready, and it was started")
    check(kit.ready(A, "m", None, say=lines.append) == 1, "without the kit: not ready")
    for name in names:
        for why, said_why in ((trial.Refused("nej"), ": nej"), (kit.KitError("nej"), ": nej"), (RuntimeError("?"), "(RuntimeError: ?)")):
            rig(**{name: no(why)})
            check(kit.ready(A, "m", good, say=lines.append) == 1 and "Klar til prøven." not in lines and any(line.endswith(said_why) for line in lines),
                  f"{name} that ends in {type(why).__name__}: not ready, and it says why")
            check(name in ("look_java", "look_phone") and started or not started and any(line.startswith(f"MANGLER {kit.START}") for line in lines),
                  f"{name}: the trial is {'still tried' if name in ('look_java', 'look_phone') else 'not started'}")
    rig(look_port=lambda port: (port != 8099, "x"))
    check(kit.ready(A, "m", good, say=lines.append) == 1 and started, "the appliance's port alone does not keep the start from being tried")
    rig(look_model=lambda name: (name != kit.EMBED, "x"))
    check(kit.ready(A, "m", good, say=lines.append) == 0, "the documents' model is not asked for without --documents")
    check(kit.ready(A, "m", good, documents=True, say=lines.append) == 1, "with --documents it is")
    rig(look_packages=lambda name: (name == base, "x"))
    check(kit.ready(A, "m", good, say=lines.append) == 0, "speech is not asked for without --speech")
    started.clear()
    check(kit.ready(A, "m", good, speech=True, say=lines.append) == 1 and not started, "with --speech it is, and nothing is started without its packages")
    asked_for: list[bool] = []
    rig(look_start=lambda sha, model, speech: (asked_for.append(speech) or True, "x"))
    kit.ready(A, "m", good, say=lines.append)
    kit.ready(A, "m", good, speech=True, say=lines.append)
    check(asked_for == [False, True], "the start is told whether it has to speak")
    real_ready, kit.ready = kit.ready, lambda *given: given
    got = [kit.main(["ready", "--sha", A, "--model", "m", *more])[3:] for more in ([], ["--documents"], ["--speech"])]
    check(got == [(False, False), (True, False), (False, True)], "each flag asks for its own")
    kit.ready = real_ready
    for name, value in real.items():
        setattr(kit, name, value)
    kit.said = real_said
    check(kit.said("a-program-nobody-has") is None, "a program that is not there is None")

if MUST_RUN:  # the real thing: this commit, built, started, looked at in the system's own list, and stopped
    check(kit.look_packages("requirements.txt")[0], "the worker's packages are here")
    here_sha = subprocess.run(["git", "-C", str(ROOT), "rev-parse", "HEAD"], check=True, capture_output=True, text=True).stdout.strip()
    check(kit.look_checkout(here_sha)[0], "this checkout is clean")
    old = set(Path(tempfile.gettempdir()).glob(trial.PREFIX + "*"))

    def nothing_left():
        return kit.look_port(trial.PORT)[0] and not trial._living and set(Path(tempfile.gettempdir()).glob(trial.PREFIX + "*")) == old

    def start_here(speech=False):
        real_check, trial.check_model = trial.check_model, lambda _model: None  # no Ollama here; it is tried above
        try:
            return kit.look_start(here_sha, "m", speech)
        finally:
            trial.check_model = real_check

    for when in ("starts from this commit, comes to its prompt and stops", "does so again right after"):
        good_start, text = start_here()
        check(good_start and nothing_left(), f"the trial {when}, and nothing is left of it: {text}")
    good_start, text = start_here(speech=True)  # these machines have no voice, so the real worker has to say so
    check(not good_start and "piper" in text.lower() and nothing_left(), f"the rig that runs has no voice: not ready, and nothing is left of it: {text[:120]}")
    for what, name in (("pairing", "pairing_code"), ("access", "_told")):
        real_step = getattr(trial.Trial, name)

        def refuse(self, *args, **more):
            if name == "pairing_code" or "/grants/" in args[1]:
                raise trial.Refused(f"nej til {name}")
            return real_step(self, *args, **more)

        setattr(trial.Trial, name, refuse)
        good_start, text = start_here()
        setattr(trial.Trial, name, real_step)
        check(not good_start and f"nej til {name}" in text and nothing_left(), f"the rig that runs refuses the {what}: not ready, and nothing is left of it")
    with socket.socket() as busy:
        if os.name != "nt":  # there the port's old connections would be in the way of this test, and only of it
            busy.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        busy.bind(("127.0.0.1", trial.PORT))
        busy.listen()
        good_start, text = start_here()
        check(not good_start and str(trial.PORT) in text, "it does not start on a port that is taken")

# --- the workflow builds what it says and can release nothing -----------------------------
code = code_of(ROOT / ".github/workflows/trial-kit.yml")
check(re.findall(r"^\s*permissions:\s*\n((?:\s+\S.*\n)+?)\n", code + "\n", re.M) == ["  contents: read\n"], "the workflow may only read")
check(not re.search(r"secrets\.|gh release|git tag|git push|action-gh-release|: write", code), "it holds no secret and releases nothing")
check(not re.search(r"^\s*(push|schedule|workflow_run|pull_request_target):", code, re.M), "it starts by hand or on its own pull request")
checkouts = code.split("uses: actions/checkout@")[1:]
check(len(checkouts) == 6 and all("persist-credentials: false" in part.split("- ")[0] for part in checkouts), "no checkout keeps a token")
check(code.count("ref: ${{ needs.which.outputs.sha }}") == 2, "both apps are built from the same SHA")
scripts = re.findall(r"run: \|\n((?:(?: {10}.*)?\n)+)", code) + re.findall(r"run: ([^|\n].*)", code)
check(len(scripts) >= 8 and not any("${{" in script for script in scripts), "no input is pasted into a shell command")
check("name: kaliv-trial-kit-${{ needs.which.outputs.sha }}" in code, "the artefact is named after the SHA that was built")

day = code[code.index("\n  rehearse-the-day:"):]
check("needs: [which, kit]" in day and "name: kaliv-trial-kit-${{ needs.which.outputs.sha }}" in day and "-KitSha $env:SHA" in day,
      "every kit is rehearsed, and it is that kit")
check(not re.search(r"^ {4}(?:if|continue-on-error):|^ {6,8}(?:- )?(?:if|continue-on-error):", day, re.M), "the rehearsal is never left out, and its fault is the run's")
played = code_of(ROOT / "tests/support/rehearse_unified_day/day.ps1")
check('"$Root\\docs\\RIGDAG_UNIFIED.md"' in played and all(f"$Blocks[{n}]" in played for n in range(4)) and "$Blocks.Count -eq 4" in played,
      "the rehearsal runs the page's own four blocks")

check("$Receipt.rehearsed -cne $env:SHA" in day and day.index("day.ps1") < day.index("$Receipt ="), "the run asks for the rehearsal's receipt afterwards")
check(played.rstrip().endswith("exit 0") and played.index("if ($script:Wrong.Count) { exit 1 }") < played.index("Set-Content $Receipt"), "the receipt is the last thing written, and not when something was wrong")

wants = re.findall(r"^( *)(?:Want \(|Judge \$Out )", played, re.M)
count = re.search(r"\$Receipt\.good -ne (\d+)", day)
# One Want is the Judge's own, and the one for the holes in the first block is asked three times.
check(count and int(count[1]) == len(wants) - 1 + 2, f"the receipt has to name every check there is: {len(wants) + 1}")

# --- what the rehearsal calls good, tried with what is not ---------------------------------
HERE = ROOT / "tests/support/rehearse_unified_day"
spec = importlib.util.spec_from_file_location("judge", HERE / "judge.py")
judge = importlib.util.module_from_spec(spec)
spec.loader.exec_module(judge)
VOICE = (r"STOPPET: talen virker ikke: RuntimeError: Piper voice 'da_DK-talesyntese-medium' not found in C:\Users\x/.kaliv/piper-voices. "
         "Download it once with: python -m piper_tts.download_voices da_DK-talesyntese-medium (run from C:/x, or set TTS_VOICES_DIR)")
CARD = ("STOPPET: talen virker ikke: Warning: You are sending unauthenticated requests to the HF Hub. RuntimeError: failed to load ASR model 'large-v3' on "
        "cuda/int8: CUDA failed with error CUDA driver version is insufficient for CUDA runtime version. On a machine without a GPU, set ALVA_ASR_DEVICE=cpu ALVA_ASR_COMPUTE=int8.")


def answer(documents=True, speech=True, lacks=None, leave=(), last=None):
    lacks = lacks or {}
    names = [*judge.LINES, *(["Modellen til dokumenter"] if documents else []), *(["Pakkerne til tale"] if speech else []), *judge.PORTS, judge.START]
    lines = [f"{'MANGLER' if name in lacks else 'OK    '} {name}: {lacks.get(name, 'x')}" for name in names if name not in leave]
    return "\n".join([*lines, last or (f"{len(lacks)} ting mangler. Ret dem, og kør igen." if lacks else "Klar til prøven.")]) + "\n"


def judged(text, documents=True, speech=True, **lacks):
    return not judge.ready(text, documents, speech, {judge.START if key == "start" else "Modellen til dokumenter": why for key, why in lacks.items()})


check(judged(answer()) and judged(answer(False, False), False, False), "a day with everything is good")
check(judged(answer().replace("\n", "\r\n")), "also with the line ends of Windows")
check(judged(answer(lacks={judge.START: VOICE}), start="no-voice") and judged(answer(lacks={judge.START: CARD}), start="no-card"), "the two faults that are waited for are known")
check(not judged(answer(False, True, {judge.START: VOICE}), start="no-voice"), "a page without --documents is seen, though only the voice is missing")
check(not judged(answer(True, False)), "a page without --speech is seen")
check(not judged(answer(lacks={judge.START: VOICE, "Modellen": "x"}), start="no-voice"), "one more thing missing is seen")
check(not judged(answer(), start="no-voice"), "a fault that is waited for and does not come is seen")
check(not judged(answer(lacks={judge.START: VOICE}), start="no-card") and not judged(answer(lacks={judge.START: CARD}), start="no-voice"), "the one is not taken for the other")
for why in ("failed to load ASR model 'large-v3' on cuda/int8: An error happened while trying to locate the files on the Hub. On a machine without a GPU, set ALVA_ASR_DEVICE=cpu ALVA_ASR_COMPUTE=int8.",
            "failed to load ASR model 'large-v3' on cuda/int8: Invalid model size 'large-v3'. On a machine without a GPU, set ALVA_ASR_DEVICE=cpu.",
            "failed to load ASR model on CUDA: Library cublas64_12.dll is not found or cannot be loaded",
            "failed to load ASR model 'small' on cuda/int8: CUDA failed with error CUDA driver version is insufficient for CUDA runtime version. On a machine",
            "failed to load ASR model 'large-v3' on cuda/int8: CUDA failed with error out of memory. On a machine without a GPU"):
    check(not judged(answer(lacks={judge.START: "STOPPET: talen virker ikke: RuntimeError: " + why}), start="no-card"), f"no card is not: {why[:75]}")
check(judged(answer(lacks={judge.START: VOICE, "Modellen til dokumenter": "nomic-embed-text:latest står ikke"}), start="no-voice", model="no-embedder"), "a missing model for documents is known")
check(not judged(answer(lacks={judge.START: VOICE}), start="no-voice", model="no-embedder"), "and when it is not missed, that is seen")
check(not judged(answer(lacks={"Modellen": "x"}, last="Klar til prøven.")), "a line that says MANGLER is seen, whatever the last line says")
check(not judged(answer(lacks={judge.START: VOICE}).replace("MANGLER", "OK    "), start="no-voice"), "OK with the words of a fault is no fault")
check(not judged(answer(leave=["Testenheden"])) and not judged(answer(last="x")), "a line too few and another last line are seen")

for more in ("MANGLER noget uden kolon", "MANGLER", "  MANGLER Modellen: x", " OK     Modellen: x", "Traceback (most recent call last):", "advarsel"):
    check(not judged(more + "\n" + answer()), f"a line that is none of ready's is seen: {more!r}")
check(judged("Bygger og starter prøven for at se, om den kan. Det tager et par minutter ...\n" + answer()), "the line before the start is one of them")

GOOD = "help\n\nprøve>   Ingen endnu.\nprøve>   Kode: HMJ8-PXN7\nprøve>   Riggen har ingen samtaler.\nprøve>   Startet igen.\nprøve>   created C:\\x\\kaliv-backup-1-2.tar.gz (4 files, verified)\n  \n" \
       "  Backup: kaliv-backup-1-2.tar.gz\n  sha256: " + "a" * 64 + "\n  Gjort, og det er hele backuppen.\nprøve> Prøvens egne processer er stoppet, og dens mappe er slettet.\n"
check(not judge.trial(GOOD) and not judge.trial(GOOD.replace("\n", "\r\n")), "a good trial is known")
for was, now in (("Ingen endnu.", "Ikke set: x"), ("Kode: HMJ8-PXN7", "Ingen kode: x"), ("Riggen har ingen samtaler.", "Ikke set: x"), ("  Startet igen.", "  "),
                 ("det er hele backuppen", "IKKE BESTÅET"), ("og dens mappe er slettet", "men mappen er der"), ("help", "ADVARSEL: x"), ("prøve>   Startet igen.\n", "")):
    check(judge.trial(GOOD.replace(was, now)), f"a trial with {now!r} for {was!r} is seen")
check(judge.trial(GOOD + "prøve> x\n"), "one answer too many is seen")
check(not judge.speech("Warning: x\nHEARD Hej, jeg hedder Caliv. Hvad kan jeg hjælpe med dig?\n"), "the sentence is known, though the name is heard otherwise")
check(judge.speech("") and judge.speech("HEARD Tak fordi du så med.\n"), "no word and another sentence are seen")
check(judge.speech("HEARD Hej, jeg hedder Kaliv. Hvad kan jeg hjælpe med?\n" * 2), "the sentence is heard once")
check(judge.speech("HEARD Hjælpe hedder hej.\n") and judge.speech("HEARD Hej, jeg hedder Kaliv. Tak fordi du så med.\n") and judge.speech("HEARD Hej, hvad hedder du? Ingen kan hjælpe.\n") and judge.speech("HEARD Hejsa, hedder du hjælper?\n"), "the words in another order, or in others, are not the sentence")

with tempfile.TemporaryDirectory() as temp:
    temp = Path(temp)
    for name in ("adb.py", "gh.py", "ollama.py", "book.py"):
        shutil.copyfile(HERE / name, temp / name)
    (temp / "kaliv-2.0.23-aaaaaaaaaa.apk").write_bytes(b"PK")
    (temp / "other.apk").write_bytes(b"PK")
    (temp / "kaliv-2.0.23-dddddddddd.apk").mkdir()  # and cccccccccc is not there
    (temp / "kaliv-2.0.23-bbbbbbbbbb.apk").write_bytes(b"<html>")
    book, right = temp / "unknown.txt", ["-s", "TAB1", "install", "-R", "--user", "0", str(temp / "kaliv-2.0.23-aaaaaaaaaa.apk")]

    def ask_of(program, *asked):
        """Whether the played program took it, whether the question was written down, and what it said."""
        book.unlink(missing_ok=True)
        env = {**os.environ, "PLAY_SHA": A, "PLAY_KIT": str(temp / "fetched"), "PLAY_TO": str(temp / "to")}
        done = subprocess.run([sys.executable, str(temp / program), *asked], capture_output=True, text=True, env=env)
        return done.returncode == 0, book.exists(), done.stdout

    def tablet(*asked):
        return ask_of("adb.py", *asked)[:2]

    ask = ["-s", "TAB1", "shell", "pm", "list", "packages", "-u", "--user", "0"]
    for asked in (["devices"], ["-s", "TAB1", "shell", "getprop", "ro.build.version.sdk"], ["-s", "TAB1", "shell", "pm", "list", "users"], ask):
        check(tablet(*asked) == (True, False), f"the played tablet knows {asked[-1]}")
    for asked in ([*right, "--more"], [*right[:3], *right[4:]], [*right[:-1], str(temp / "other.apk")], [*right[:-1], str(temp / "kaliv-2.0.23-bbbbbbbbbb.apk")],
                  [*right[:-1], str(temp / "kaliv-2.0.23-cccccccccc.apk")], [*right[:-1], str(temp / "kaliv-2.0.23-dddddddddd.apk")], [" ".join(right)], ["-s", "TAB2", *right[2:]], right[2:],
                  ["devices", "-l"], ask[:-1], [*ask[:6], *ask[7:]], [*ask, "-f"], []):
        check(tablet(*asked) == (False, True), f"the played tablet refuses and writes down {' '.join(asked).replace(str(temp), '')!r}")
    check(tablet(*right) == (True, False) and tablet(*right) == (False, True), "it takes the app once")

    (temp / "fetched").mkdir()
    (temp / "fetched" / "KIT.json").write_text("x")
    repo, api = ["-R", "Ternedal/ModelRig"], "repos/Ternedal/ModelRig/actions"
    order = ["workflow", "run", "trial-kit.yml", *repo, "--ref", "main", "-f", f"sha={A}"]
    fetch = ["run", "download", "1", *repo, "-n", f"kaliv-trial-kit-{A}", "-D", str(temp / "to")]
    listed = ["api", f"{api}/artifacts?name=kaliv-trial-kit-{A}&per_page=100"]
    check(ask_of("gh.py", *order)[:2] == (True, False) and (temp / "ordered.txt").read_text() == A + "\n", "the played GitHub takes the order")
    for asked in ([" ".join(order)], [*order[:7], f"-f sha={A}"], [*order[:3], " ".join(repo), *order[5:]], order[:-2], [*order, "x"], [*order[:-1], f"sha={B}"],
                  [" ".join(listed)], [listed[1]], [*listed, "--paginate"], ["api", listed[1].replace("&", " &")], ["api", f"{api}/runs/10"], ["api", f"{api}/runs/0"], ["api", f"{api}/runs/1/jobs"],
                  [" ".join(fetch)], [*fetch[:-1], str(temp / "elsewhere")], ["run", "download", "3", *fetch[3:]], []):
        check(ask_of("gh.py", *asked)[:2] == (False, True), f"and refuses and writes down {asked!r}".replace(str(temp), "").replace(A, "<sha>"))
    check((temp / "ordered.txt").read_text() == A + "\n", "a refused order is no order")
    given = json.loads(ask_of("gh.py", *listed)[2])["artifacts"]
    newest = [one["workflow_run"]["id"] for one in sorted(given, key=lambda one: one["created_at"], reverse=True)]
    check(newest == [9, 8, 7, 6, 5, 4, 3, 2, 1] and [one["workflow_run"]["id"] for one in given] != newest, "it offers eight newer kits before the right one, and not in order")
    fit = []
    for one in given:
        run_id = one["workflow_run"]["id"]
        told, jobs = (json.loads(ask_of("gh.py", "api", f"{api}/runs/{run_id}{more}")[2]) for more in ("", "/jobs?per_page=100"))
        faults = [one["expired"], told["conclusion"] != "success", told["path"] != ".github/workflows/trial-kit.yml", told["event"] != "workflow_dispatch", told["head_branch"] != "main",
                  {"name": "rehearse-the-day", "conclusion": "success"} not in jobs["jobs"]]
        fit += [run_id] if not any(faults) else []
        check(sum(faults) == (run_id != 1), f"run {run_id} has {'one fault' if run_id != 1 else 'none'}")
    check(fit == [1], "and only one of them is right")
    check(ask_of("gh.py", *fetch)[:2] == (True, False) and (temp / "to" / "KIT.json").is_file(), "it gives the kit")
    check(ask_of("gh.py", *fetch)[:2] == (False, True), "but not on top of another, and that is written down too")

    with socket.socket() as free:
        free.bind(("127.0.0.1", 0))
        port = free.getsockname()[1]
    server = subprocess.Popen([sys.executable, str(temp / "ollama.py"), str(port)])
    try:
        def models(method, path):
            book.unlink(missing_ok=True)
            request = urllib.request.Request(f"http://127.0.0.1:{port}{path}", method=method)
            for _ in range(100):
                try:
                    with urllib.request.urlopen(request, timeout=5) as got:
                        return got.status, [one["name"] for one in json.loads(got.read())["models"]], book.exists()
                except urllib.error.HTTPError as why:
                    return why.code, [], book.exists()
                except urllib.error.URLError:
                    time.sleep(0.1)
            return 0, [], False

        check(models("GET", "/api/tags") == (200, ["played:7b", "nomic-embed-text:latest"], False), "the played Ollama gives its list")
        for method, path in (("GET", "/"), ("GET", "/api/tag"), ("GET", "/api/tags?x=1"), ("GET", "/api/tags/"), ("GET", "//api/tags"), ("GET", "///api/tags"), ("POST", "/api/tags"), ("POST", "/api/chat"), ("DELETE", "/api/delete"),
                             ("PATCH", "/api/tags"), ("OPTIONS", "/api/tags"), ("HEAD", "/api/tags"), ("TRACE", "/api/tags"), ("BREW", "/api/tags")):
            check(models(method, path) == (404 if method == "GET" else 501, [], True), f"the played Ollama refuses and writes down {method} {path}")
        book.unlink(missing_ok=True)
        for sent in (b"what is this?\r\n\r\n", b"\r\n", b"GET  /api/tags HTTP/1.1\r\n\r\n", b"GET /api/tags\r\n\r\n", b"GET http://127.0.0.1/api/tags HTTP/1.1\r\n\r\n"):
            book.unlink(missing_ok=True)
            with socket.create_connection(("127.0.0.1", port), timeout=5) as raw:
                raw.sendall(sent)
                while raw.recv(1000):
                    pass
            check(book.exists(), f"and {sent!r}, which is no question of a good day")
        # The same by the tool's own way to Ollama: an address that was put together wrongly is seen.
        for base, known in (("", True), ("/", False)):
            book.unlink(missing_ok=True)
            try:
                kit.look_model("played:7b", f"http://127.0.0.1:{port}{base}")
            except trial.Refused:
                pass
            check(book.exists() is not known, f"the tool asks for the list with {base!r} before it: {'known' if known else 'written down'}")
        (temp / "no-embedder").write_text("")
        check(models("GET", "/api/tags") == (200, ["played:7b"], False), "it can be without the documents' model")
    finally:
        server.terminate()
        server.wait()

# --- the page's commands fit the tools ----------------------------------------------------
page = code_of(ROOT / "docs/RIGDAG_UNIFIED.md")
used = re.findall(r"trial_kit\.py (.+)", page)
check([one.split()[0] for one in used] == ["ready", "phone", "pc"], "the page uses ready, phone and pc")
for one in used:
    words = [{"$Sha": A, "$Model": "no-such-model", "$Dag\\kit": "x", "$Dag\\pc": "y"}.get(w.strip('"'), w) for w in one.split()]
    check("$" not in "".join(words) and run(*words)[0] == 1, f"the page's {words[0]} command is one the tool takes")
for name in ("RIGDAG_UNIFIED.md", "RIGDAG_SAMME_KALIV.md", "RIGDAG_HUKOMMELSE.md"):
    blocks = "\n".join(re.findall(r"```powershell\n(.*?)```", code_of(ROOT / "docs" / name), re.S))
    check(not re.search(r"^\s*(?:&\s+)?(?:adb|java)\b|-jar", blocks, re.M), f"{name} installs and starts no app past the tool")
check(used[0].endswith(" --documents --speech"), "the day before looks for all that the trials need")
check("-f sha=$Sha" in page and '"kaliv-trial-kit-$Sha"' in page, "the page asks for and fetches that SHA's kit")
for path in set(re.findall(r"`(docs/[\w.]+\.md)`", page)):
    check((ROOT / path).is_file(), f"{path} is there")
check(trial.PORT in kit.PORTS, "the trial's port is among those looked at")
worker = code_of(ROOT / "worker/app/ollama_client.py")
check(f'"MODELRIG_EMBED_MODEL", "{kit.EMBED.removesuffix(":latest")}"' in worker, "the documents' model is the worker's own")
for rule in ('.github/workflows/trial-kit.yml', '"success"', '"workflow_dispatch"', '"main"', '/jobs?per_page=100"', '"rehearse-the-day" -and $_.conclusion -eq "success"'):
    check(rule in page, f"the page takes a kit only from a run with {rule}")

print(f"\n===== TRIAL KIT: {passed} passed, {failed} failed =====")
sys.exit(1 if failed else 0)
