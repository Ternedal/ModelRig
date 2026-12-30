"""The rig's conversations in the backup (Anders, 29/12, #2541): what is there, what is deleted, and how long.

The first part has files as the backend writes them. The last runs the backend itself on what a restore left, if there is
one at $MODELRIG_BIN; without it that is said. Run: PYTHONPATH=worker python3 tests/worker_backup_conversations.py
"""
import io
import json
import os
import shutil
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
import uuid
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "worker"), str(ROOT / "tests")]

from support import own_rig  # noqa: E402,I001  before anything of the worker
from app import backup, conversation_logs as logs  # noqa: E402

DATA = Path(own_rig.DATA)
os.environ["MODELRIG_DATA"] = str(DATA / "devices.json")
AROUND, OUT = DATA / "around", DATA / "backups"
HERE = AROUND / "conversations"
AROUND.mkdir()
[by_itself] = [it.path for it in backup.items() if it.key == "conversations"]
os.environ["MODELRIG_CONVERSATIONS_DIR"] = str(HERE)
passed = failed = 0


def check(condition, name, detail=""):
    global passed, failed
    passed += bool(condition)
    failed += not condition
    print(f"  {'PASS' if condition else 'FAIL'}: {name}" + ("" if condition else f"  {detail!r}"), flush=True)


def command(*args):
    said, wrong = io.StringIO(), io.StringIO()
    with redirect_stdout(said), redirect_stderr(wrong):
        code = backup.main(list(args))
    return code, said.getvalue(), wrong.getvalue()


def line(text):
    return (json.dumps({"text": text}) + "\n").encode()


def gone(ident):
    return (json.dumps({"id": ident, "at": "2026-12-30T12:00:00Z", "device": "d"}, separators=(",", ":")) + "\n").encode()


def rig(files):
    HERE.mkdir(exist_ok=True)
    for path in HERE.iterdir():
        path.unlink()
    for name, content in files.items():
        (HERE / name).write_bytes(content)


def there():
    return {path.name: path.read_bytes() for path in HERE.iterdir() if path.name != ".owner.lock"}


def made():
    return backup.create(str(OUT))


def filed(archive, key="conversations"):
    return sorted(backup._read_manifest(archive)["files"].get(key, {}).get("files", {}))


def refused(archive, **how):
    try:
        backup.restore(archive, **how)
    except (ValueError, OSError, RuntimeError) as why:
        return str(why)
    return ""


def aged(archive, days):
    new = Path(archive).with_name(f"kaliv-backup-{time.strftime('%Y%m%d-%H%M%S', time.localtime(time.time() - days * 86400))}.tar.gz")
    Path(archive).rename(new)
    backup._remember(str(OUT), made={new.name: backup._which(os.stat(new))})
    return str(new)


A, B, C = (str(uuid.UUID(int=n, version=4)) for n in (1, 2, 3))
LIST = logs.DELETED

print("what is in it")
check("conversations" not in backup._read_manifest(made())["files"], "a rig without conversations has none in the backup")
rig({f"{A}.jsonl": line("en"), f"{B}.jsonl": line("to"), LIST: gone(C), f"{C}.jsonl": line("slettet"), ".owner.lock": b"", LIST + ".tmp": b"x", "note.jsonl": b"x"})
whole = made()
check(filed(whole) == sorted([f"{A}.jsonl", f"{B}.jsonl", LIST]), "the logs and the list are, and what is deleted or not the backend's is not", filed(whole))
check(backup.verify(whole)["restorable"], "and it can be restored")
with mock.patch.dict(os.environ, {"MODELRIG_CONVERSATIONS_DIR": f"  {DATA / 'andre'} "}):
    [item] = [it for it in backup.items() if it.key == "conversations"]
    check(item.path == str(DATA / "andre") and by_itself == str(DATA / "conversations"), "the folder is where the backend has it, also if it is set", (item.path, by_itself))

real_read, asked = logs.read, []


def deleted_meanwhile(path):
    asked.append(path)
    content = real_read(path)
    if path.endswith(f"{A}.jsonl"):  # the backend writes the list first, and then takes the log away
        (HERE / LIST).write_bytes((HERE / LIST).read_bytes() + gone(A) + gone(B))
        (HERE / f"{B}.jsonl").unlink()
    return content


with mock.patch.object(logs, "read", deleted_meanwhile):
    meanwhile = made()
rig({})
backup.restore(meanwhile)
check(set(there()) == {LIST} and set(logs.deleted(there()[LIST])) == {A, B, C}, "one that is deleted while the backup is made does not come back", there())

print("what a restore does")
rig({})
backup.restore(whole)
check(there() == {f"{A}.jsonl": line("en"), f"{B}.jsonl": line("to"), LIST: gone(C)}, "an empty rig gets all of it", there())
rig({f"{B}.jsonl": line("to"), LIST: gone(A)})
code, said, wrong = command("restore", whole)
check(code == 0 and set(there()) == {f"{B}.jsonl", LIST} and there()[LIST] == gone(A) + gone(C) and "1 conversations in the backup are deleted since" in said, "what was deleted since stays deleted, and both lists are one", (there(), said, wrong))
newer = {f"{A}.jsonl": line("en") + line("og mere"), f"{C}.jsonl": line("ny")}
rig(newer)
backup.restore(whole)
check(there()[f"{A}.jsonl"] == newer[f"{A}.jsonl"], "a log that has gone on since is kept, with its newest messages")
other = {f"{A}.jsonl": line("noget andet"), f"{B}.jsonl": line("to")}
rig(other)
check("already exist" in refused(whole) and there() == other, "one that is another is not replaced without --force")
backup.restore(whole, force=True)
check(there()[f"{A}.jsonl"] == line("en"), "and is with it")
rig({f"{A}.jsonl": line("en")[:5]})
check(f"{A}.jsonl" in refused(whole), "a log here that has less is not taken for one that goes on")

many = [b"".join(gone(str(uuid.UUID(int=n, version=4))) for n in range(start, start + 20000)) for start in (0, 10000)]
began = time.monotonic()
check(len(logs.deleted(logs.both(*many))) == 30000 and time.monotonic() - began < 20, "two long lists are one without being read again for each", time.monotonic() - began)

print("a list that cannot be read")
torn = gone(A)[:60]
rig({LIST: torn})
backup.restore(whole)
check(set(logs.deleted(there()[LIST])) == {A, C} and there()[LIST].endswith(b"\n") and set(there()) == {f"{B}.jsonl", LIST}, "a last line that was cut off counts, if it says which", there())
for what, content in (("a line in it", b"{}\n" + gone(C)), ("its end", gone(C) + b'{"id":"12'), ("an id that is none", gone(C).replace(C.encode(), b"x"))):
    bad = {LIST: content}
    rig(bad)
    check("cannot be read" in refused(whole, force=True) or "names none" in refused(whole, force=True), f"{what} is not guessed at")
    check(there() == bad, "and nothing is changed")
    rig(bad | {f"{A}.jsonl": line("en")})
    code, said, wrong = command("create", "--out", str(OUT))
    hurt = str(max(OUT.glob("*.tar.gz"), key=lambda path: path.stat().st_mtime_ns))
    check(code == 1 and "DAMAGED conversations" in wrong, "a backup of such a rig says so", (said, wrong))
    rig({})
    check("damaged in the backup" in refused(hurt), "it does not put conversations back that may be deleted")
    backup.restore(hurt, skip_damaged=True)
    check(there() == {}, "but the rest can be")

print("nobody has it open")
rig({f"{B}.jsonl": line("to")})
held = logs.hold(str(HERE))
if os.name != "nt":  # there the backend opens it so that nobody else can, and that is tried with the backend below
    check("stop Kaliv" in refused(whole, force=True), "a restore does not go under a backend with another device list")
held.close()
backup.restore(whole, force=True)
check(f"{A}.jsonl" in there(), "and goes when it has ended")

print("notes")
(AROUND / "min.md").write_bytes(b"min")
(HERE / "ogsaa min.md").write_bytes(b"min")
(HERE / ".owner.lock").write_bytes(b"")
with mock.patch.dict(os.environ, {"KALIV_TOOLS_DIR": str(AROUND)}):
    around = made()
    check(filed(around, "notes") == ["conversations/ogsaa min.md", "min.md"] and filed(around), "a folder of notes around them does not take them in a second time", filed(around, "notes"))
rig({})
tools = DATA / "notes"
(tools / "conversations").mkdir(parents=True)
(tools / "conversations" / f"{A}.jsonl").write_bytes(line("en note"))
note = made()
with mock.patch.dict(os.environ, {"MODELRIG_CONVERSATIONS_DIR": str(tools / "conversations")}):
    (tools / "conversations" / f"{A}.jsonl").unlink()
    check("as a conversation" in refused(note, force=True), "and a note is not put in as one")
shutil.rmtree(tools / "conversations")  # with the lock, which on Windows is a file

print("thirty days")
for archive in OUT.glob("*.tar.gz"):
    archive.unlink()
rig({f"{A}.jsonl": line("en")})
with_one = aged(made(), 40)
rig({LIST: gone(A)})
only_list = aged(made(), 41)
rig({f"{A}.jsonl": line("en")})
recent = aged(made(), 20)
rig({f"{A}.jsonl": line("en")})
new = made()
check(backup.holds_personal_memory(with_one) is True and backup.holds_personal_memory(only_list) is False, "a backup with a conversation has 30 days, and one with only the list has no end")
backup.prune(str(OUT))
check(not Path(with_one).exists() and Path(only_list).exists() and Path(recent).exists() and Path(new).exists(), "the old one is deleted, and no other", sorted(p.name for p in OUT.iterdir()))

print("the backend itself")
BIN = os.environ.get("MODELRIG_BIN", "/tmp/modelrig-server")
if not os.access(BIN, os.X_OK):
    print("  (WITHOUT the backend: there is none at $MODELRIG_BIN)")
else:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        PORT = s.getsockname()[1]

    class Backend:
        def __enter__(self):
            self.log = open(DATA / "backend.log", "ab")
            self.it = subprocess.Popen([BIN], cwd=DATA, stdout=self.log, stderr=subprocess.STDOUT, env={
                **os.environ, "MODELRIG_HOST": "127.0.0.1", "MODELRIG_PORT": str(PORT), "KALIV_CONVERSATIONS_API": "1", "KALIV_CONVERSATIONS_SCOPE": "installation"})
            for _ in range(200):
                try:
                    if ask("GET", "/health")[0]:
                        return self
                except OSError:
                    time.sleep(0.05)
            raise AssertionError((DATA / "backend.log").read_text(errors="replace")[-2000:])

        def __exit__(self, *_):
            self.it.kill()
            self.it.wait()
            self.log.close()

    def ask(method, path, body=None, token=""):
        request = urllib.request.Request(f"http://127.0.0.1:{PORT}{path}", method=method, data=None if body is None else json.dumps(body).encode(),
                                         headers={"Content-Type": "application/json", **({"Authorization": f"Bearer {token}"} if token else {})})
        try:
            with urllib.request.urlopen(request, timeout=10) as answer:
                return answer.status, answer.read().decode()
        except urllib.error.HTTPError as error:
            return error.code, error.read().decode()

    rig({})
    with Backend():
        _, code = ask("POST", "/api/v1/pair/start", {})
        _, got = ask("POST", "/api/v1/pair/claim", {"device_name": "prøve", "code": json.loads(code)["code"]})
        token = json.loads(got)["token"]
        for ident, text in ((A, "Solsikke"), (B, "Kornblomst")):
            status, got = ask("PUT", f"/api/v1/conversations/{ident}", {"title": text}, token)
            check(status == 201, "a conversation is made", (status, got))
            status, got = ask("POST", f"/api/v1/conversations/{ident}/messages", {"client_message_id": str(uuid.uuid4()), "role": "user", "content": text}, token)
            check(status == 201, "and has a message", (status, got))
        running = made()
        check(filed(running) == [f"{A}.jsonl", f"{B}.jsonl"], "a backup is made while it runs", filed(running))
        with mock.patch.dict(os.environ, {"KALIV_TOOLS_DIR": str(AROUND)}):
            check(filed(made(), "notes") == ["min.md"], "also with a folder of notes around them, where its lock is")
        ask("DELETE", f"/api/v1/conversations/{B}", token=token)
        ask("POST", f"/api/v1/conversations/{A}/messages", {"client_message_id": str(uuid.uuid4()), "role": "user", "content": "efter backuppen"}, token)
        with mock.patch.dict(os.environ, {"MODELRIG_DATA": str(DATA / "another" / "devices.json"), "MODELRIG_CONVERSATIONS_DIR": str(HERE)}):
            check("stop Kaliv" in refused(running, force=True), "a restore does not go under it, also with another device list")
    backup.restore(running, force=True)
    with Backend():
        status, got = ask("GET", f"/api/v1/conversations/{A}/messages", token=token)
        check(status == 200 and "Solsikke" in got and "efter backuppen" in got, "after a restore on the same rig it has what came later too", (status, got))
        check(ask("GET", f"/api/v1/conversations/{B}", token=token)[0] == 410, "and what was deleted is deleted")
    rig({})
    backup.restore(running, force=True)
    with Backend():
        got = [ask("GET", f"/api/v1/conversations/{ident}/messages", token=token) for ident in (A, B)]
        check([status for status, _ in got] == [200, 200] and "Solsikke" in got[0][1] and "Kornblomst" in got[1][1], "on a rig without any it reads both", got)

print(f"\n===== BACKUP CONVERSATIONS: {passed} passed, {failed} failed =====")
sys.exit(1 if failed else 0)
