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
import re
import socket
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests" / "support"))
from source_code import code_of  # noqa: E402

spec = importlib.util.spec_from_file_location("trial_kit", ROOT / "scripts" / "trial_kit.py")
kit = importlib.util.module_from_spec(spec)
spec.loader.exec_module(kit)
# The trial itself: what it starts with is what ready may call ready.
sys.path.insert(0, str(ROOT / "scripts"))
import personal_memory_trial as trial  # noqa: E402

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
        "files that are a list of the names": lambda d: d.update(files=["android", "windows"]),
        "an app that is text": lambda d: d["files"].update(android="x"),
    }.items():
        check(refused(lambda: kit.check(fresh(manifest=change), A)), f"a manifest with {what} is refused")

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
    head, status = ("git", "rev-parse", "HEAD"), ("git", "status", "--porcelain", "--ignored=no")
    answers.update({head: A + "\n", status: ""})
    check(kit.look_checkout(A)[0], "a clean checkout on the SHA is ready")
    check(not kit.look_checkout(B)[0], "a checkout on another SHA is not")
    answers[status] = "?? worker/new.py\n"
    check(not kit.look_checkout(A)[0], "a checkout with a new file is not")
    answers[status] = None
    check(not kit.look_checkout(A)[0], "git that does not answer is not ready")
    answers[status] = ""

    def version(command, text):
        answers[command] = text
        pattern, least = (r"go(\d+\.\d+)", (1, 23)) if command[0] == "go" else (r'version "(\d+(?:\.\d+)?)', (21,))
        return kit.look_version(command, pattern, least, "fix")[0]

    go, java = ("go", "version"), ("java", "-version")
    check(version(go, "go version go1.23.4 windows/amd64"), "Go 1.23 is enough")
    check(not version(go, "go version go1.9 windows/amd64"), "Go 1.9 is older than 1.23")
    check(not version(go, None), "no Go is not ready")
    check(version(java, 'openjdk version "21.0.5" 2024-10-15'), "Java 21 is enough")
    check(version(java, 'openjdk version "21" 2023-09-19'), "Java 21 without a minor number is enough")
    check(not version(java, 'java version "1.8.0_401"'), "Java 8, which calls itself 1.8, is not")

    phones = ("adb", "devices")
    for text, want in (("List of devices attached\nR5\tdevice\n\n", True), ("List of devices attached\n\n", False), (None, False),
                       ("List of devices attached\nR5\tunauthorized\n", False),
                       ("List of devices attached\nR5\tdevice\nR6\tdevice\n", False)):
        answers[phones] = text
        check(kit.look_phone()[0] is want, f"adb {text!r} is {'ready' if want else 'not ready'}")

    with socket.socket() as busy:
        busy.bind(("127.0.0.1", 0))
        busy.listen()
        port = busy.getsockname()[1]
        check(not kit.look_port(port)[0], "a port something answers on is not free")
    check(kit.look_port(port)[0], "the same port is free afterwards")

    class Ollama(BaseHTTPRequestHandler):
        body = json.dumps({"models": [{"name": "qwen:7b"}, {"name": "plain:latest"}]}).encode()

        def do_GET(self):
            self.send_response(200)
            self.end_headers()
            self.wfile.write(self.body)

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Ollama)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    at = f"http://127.0.0.1:{server.server_port}"
    check(kit.look_model("qwen:7b", at)[0], "a model Ollama has is ready")
    for name in ("qwen:7b", "plain:latest", "plain", "qwen", "QWEN:7b", ""):
        try:
            trial.check_model(name, at)
            starts = True
        except trial.Refused:
            starts = False
        check(kit.look_model(name, at)[0] is starts, f"{name!r}: ready says what the trial does, {starts}")
    check(kit.look_model("plain:latest", at)[0] and not kit.look_model("plain", at)[0], "the tag has to be written")
    check(not kit.look_model("qwen", at)[0], "another tag of the model is not")
    for body in (b"{}", b"[]", b"no", b'{"models":[1]}'):
        Ollama.body = body
        check(not kit.look_model("qwen:7b", at)[0], f"the answer {body!r} is not ready and does not crash")
    server.shutdown()
    server.server_close()
    check(not kit.look_model("qwen:7b", at)[0], "no Ollama is not ready")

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

    # ready() as a whole: 0 only when every line is OK.
    real = {name: getattr(kit, name) for name in ("look_packages", "look_model", "look_port")}
    answers.update({go: "go version go1.24.0 x", java: 'version "21.0.1"', phones: "x\nR5\tdevice\n"})
    for name in real:
        setattr(kit, name, lambda *a: (True, "x"))
    lines: list[str] = []
    check(kit.ready(A, "m", good, say=lines.append) == 0 and lines[-1] == "Klar til prøven.", "everything there: ready")
    check(kit.ready(A, "m", None, say=lines.append) == 1, "without the kit: not ready")
    answers[phones] = None
    check(kit.ready(A, "m", good, say=lines.append) == 1, "one thing missing: not ready")
    answers[phones] = "x\nR5\tdevice\n"
    kit.look_model = lambda name: (name != kit.EMBED, "x")
    check(kit.ready(A, "m", good, say=lines.append) == 0, "the documents' model is not asked for without --documents")
    check(kit.ready(A, "m", good, documents=True, say=lines.append) == 1, "with --documents it is")
    kit.look_packages = lambda name: (name == base, "x")
    check(kit.ready(A, "m", good, say=lines.append) == 0, "speech is not asked for without --speech")
    check(kit.ready(A, "m", good, speech=True, say=lines.append) == 1, "with --speech it is")
    real_ready, kit.ready = kit.ready, lambda *given: given
    got = [kit.main(["ready", "--sha", A, "--model", "m", *more])[3:] for more in ([], ["--documents"], ["--speech"])]
    check(got == [(False, False), (True, False), (False, True)], "each flag asks for its own")
    kit.ready = real_ready
    for name, value in real.items():
        setattr(kit, name, value)
    kit.said = real_said
    check(kit.said("a-program-nobody-has") is None, "a program that is not there is None")

# --- the workflow builds what it says and can release nothing -----------------------------
code = code_of(ROOT / ".github/workflows/trial-kit.yml")
check(re.findall(r"^\s*permissions:\s*\n((?:\s+\S.*\n)+?)\n", code + "\n", re.M) == ["  contents: read\n"], "the workflow may only read")
check(not re.search(r"secrets\.|gh release|git tag|git push|action-gh-release|: write", code), "it holds no secret and releases nothing")
check(not re.search(r"^\s*(push|schedule|workflow_run|pull_request_target):", code, re.M), "it starts by hand or on its own pull request")
checkouts = code.split("uses: actions/checkout@")[1:]
check(len(checkouts) == 4 and all("persist-credentials: false" in part.split("- ")[0] for part in checkouts), "no checkout keeps a token")
check(code.count("ref: ${{ needs.which.outputs.sha }}") == 2, "both apps are built from the same SHA")
scripts = re.findall(r"run: \|\n((?:(?: {10}.*)?\n)+)", code) + re.findall(r"run: ([^|\n].*)", code)
check(len(scripts) >= 8 and not any("${{" in script for script in scripts), "no input is pasted into a shell command")
check("name: kaliv-trial-kit-${{ needs.which.outputs.sha }}" in code, "the artefact is named after the SHA that was built")

# --- the page's commands fit the tools ----------------------------------------------------
page = code_of(ROOT / "docs/RIGDAG_UNIFIED.md")
used = re.findall(r"trial_kit\.py (.+)", page)
words = [{"$Sha": A, "$Model": "no-such-model", "$Dag\\kit": "x"}.get(w.strip('"'), w) for w in "".join(used).split()]
check(len(used) == 1 and "$" not in "".join(words) and run(*words)[0] == 1, "the page's ready command is one the tool takes")
check("-f sha=$Sha" in page and '"kaliv-trial-kit-$Sha"' in page, "the page asks for and fetches that SHA's kit")
for path in set(re.findall(r"`(docs/[\w.]+\.md)`", page)):
    check((ROOT / path).is_file(), f"{path} is there")
check(trial.PORT in kit.PORTS, "the trial's port is among those looked at")
worker = code_of(ROOT / "worker/app/ollama_client.py")
check(f'"MODELRIG_EMBED_MODEL", "{kit.EMBED.removesuffix(":latest")}"' in worker, "the documents' model is the worker's own")
for rule in ('.github/workflows/trial-kit.yml', '"success"', '"workflow_dispatch"', '"main"'):
    check(rule in page, f"the page takes a kit only from a run with {rule}")

print(f"\n===== TRIAL KIT: {passed} passed, {failed} failed =====")
sys.exit(1 if failed else 0)
