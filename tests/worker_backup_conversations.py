"""The rig's conversations in the backup (Anders, 29/12, #2541): what is there, what is deleted, and how long.

The first part has files as the backend writes them. The last runs the backend itself on what a restore left, if there is
one at $MODELRIG_BIN; without it that is said. Run: PYTHONPATH=worker python3 tests/worker_backup_conversations.py
"""
import http.client
import io
import json
import os
import random
import shutil
import socket
import subprocess
import sys
import time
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


def event(rev, kind, **more):
    """One line as the backend writes it, in its order."""
    return (json.dumps({"v": 1, "rev": rev, "type": kind, "at": "2026-12-30T12:00:00.123Z", "device": "d", **more}, separators=(",", ":"), ensure_ascii=False) + "\n").encode()


def log(ident, *said):
    lines = [event(1, "created", id=ident, title="Prøve", source="phone", model="qwen2.5-coder:7b")]
    for n, text in enumerate(said, 1):
        lines.append(event(n + 1, "message", seq=n, client_message_id=str(uuid.uuid5(uuid.UUID(ident), str(n))), role="user", content=text))
    return b"".join(lines)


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
rig({f"{A}.jsonl": log(A, "en"), f"{B}.jsonl": log(B, "to"), LIST: gone(C), f"{C}.jsonl": log(C, "slettet"), ".owner.lock": b"", LIST + ".tmp": b"x", "note.jsonl": b"x"})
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
check(there() == {f"{A}.jsonl": log(A, "en"), f"{B}.jsonl": log(B, "to"), LIST: gone(C)}, "an empty rig gets all of it", there())
rig({f"{B}.jsonl": log(B, "to"), LIST: gone(A)})
code, said, wrong = command("restore", whole)
check(code == 0 and set(there()) == {f"{B}.jsonl", LIST} and there()[LIST] == gone(A) + gone(C) and "1 conversations in the backup are deleted since" in said, "what was deleted since stays deleted, and both lists are one", (there(), said, wrong))
newer = {f"{A}.jsonl": log(A, "en", "og mere")}
rig(newer)
backup.restore(whole)
check(there()[f"{A}.jsonl"] == newer[f"{A}.jsonl"], "a log that has gone on since is kept, with its newest messages")
other = {f"{A}.jsonl": log(A, "noget andet"), f"{B}.jsonl": log(B, "to")}
rig(other)
check("already exist" in refused(whole) and there() == other, "one that is another is not replaced without --force")
backup.restore(whole, force=True)
check(there()[f"{A}.jsonl"] == log(A, "en"), "and is with it")
rig({f"{A}.jsonl": log(A, "en")[:200]})
check(f"{A}.jsonl" in refused(whole), "a log here that has less is not taken for one that goes on")

rig({f"{C}.jsonl": log(C, "ny")})
code, said, wrong = command("restore", whole)
check(code == 1 and C in wrong and set(there()) == {f"{C}.jsonl"}, "one that is here, and deleted in the backup, is not deleted without --force", (code, said, wrong))
code, said, wrong = command("restore", whole, "--force")
check(code == 0 and "DELETED HERE: 1" in said and C in said and C in logs.deleted(there()[LIST]), "and it is said when it is", said)
only = [made() for _ in [rig({LIST: gone(A)})]][0]
rig({f"{A}.jsonl": log(A, "en")})
check(A in refused(only) and "DELETED HERE: 1" in command("restore", only, "--force")[1], "also if the backup has only the list")

print("a log that the backend cannot read")
sound, more = log(A, "en"), log(A, "en", "to")
cut = more[:-40]
for what, tail in (("something else after it", b"garbage"), ("a whole line without its end", event(3, "title", title="ny")[:-1])):
    rig({f"{A}.jsonl": sound + tail})
    before = there()
    check(A in refused(whole) and there() == before, f"with {what} it is not called newer")
    code, said, _ = command("restore", whole, "--force")
    check(code == 0 and "REPLACED: 1" in said and "have all that" not in said and there()[f"{A}.jsonl"] == sound, "and is replaced with --force, and that is said", said)
rig({f"{A}.jsonl": cut, f"{B}.jsonl": log(B, "to")})
backup.restore(whole)
check(there()[f"{A}.jsonl"] == cut, "a write that was cut off is no damage")
rig({f"{A}.jsonl": sound + b"garbage"})
code, said, _ = command("create", "--out", str(OUT))
hurt = str(max(OUT.glob("*.tar.gz"), key=lambda path: path.stat().st_mtime_ns))
check(code == 0 and "cannot be read by Kaliv" in said and backup.verify(hurt)["unreadable"] == [f"{A}.jsonl"], "a backup of one says so", said)
rig({f"{A}.jsonl": sound})
_, said, _ = command("restore", hurt, "--force")
check(there()[f"{A}.jsonl"] == sound and "take the place of nothing" in said, "and it takes the place of nothing", said)
with mock.patch.object(logs, "MAX_ALL", len(sound) + 10):
    rig({f"{C}.jsonl": log(C, "x")})
    lone = [made() for _ in [rig({f"{A}.jsonl": sound})]][0]
    rig({f"{B}.jsonl": log(B, "to")})
    check("more than Kaliv reads" in refused(lone, force=True) and set(there()) == {f"{B}.jsonl"}, "more than the backend can read together is refused")

for what, archive_log in (("a list as its type", log(A).replace(b'"created"', b"[]")), ("an object as its type", log(A).replace(b'"created"', b"{}")), ("a field of another kind of event", log(A).replace(b"}", b',"media_jobs":[{"unknown":"field"}]}')), ("a number that is too great", log(A).replace(b"}", b',"seq":9223372036854775808}')), ("no whole line", log(A)[:50])):
    rig({f"{A}.jsonl": archive_log})
    hurt = made()
    rig({f"{A}.jsonl": sound})
    backup.restore(hurt, force=True)
    check(there()[f"{A}.jsonl"] == sound and backup.verify(hurt)["unreadable"] == [f"{A}.jsonl"], f"one in the backup with {what} does not take the place of a sound one, with --force")
for tail in (b'{"v":\\', b'{"v":1,\xc3', b'{"type":[]}\n', b'{"type":{}}\n'):
    rig({f"{A}.jsonl": sound + tail})
    check(A in refused(whole) and backup.restore(whole, force=True)["replaced"] == [A], f"{tail} is no write that was cut off")
with mock.patch.object(logs, "MAX_IDS", 2):
    for files, fits in (({LIST: gone(A) + gone(B)}, True), ({LIST: gone(A), f"{B}.jsonl": log(B)}, True), ({LIST: gone(A) + gone(B), f"{A}.jsonl": log(A)}, True), ({LIST: gone(A) + gone(B), f"{C}.jsonl": log(C)}, False)):
        rig(files | {".owner.lock": b""})
        why = refused(made(), force=True)
        check(("more than Kaliv reads" in why) is not fits, f"{len(files)} files with {'just as many' if fits else 'more'} ids {'are put back on their own rig' if fits else 'are refused'}", why)

print("the same file by another name")
NOTES = DATA / "notes"


def clean():
    if NOTES.exists():
        shutil.rmtree(NOTES)
    NOTES.mkdir()


for how in (os.link,) if os.name == "nt" else (os.link, os.symlink):
    for deleted_too in (False, True):  # the backend can have deleted one whose log it could not take away yet
        clean()
        rig({f"{A}.jsonl": sound, **({LIST: gone(A)} if deleted_too else {})})
        how(HERE / f"{A}.jsonl", NOTES / "min kopi.txt")
        (NOTES / "min.md").write_bytes(b"min")
        archive = made()
        check(filed(archive, "notes") == ["min.md"] and backup.verify(archive)["left_out"] == ["notes/min kopi.txt"], f"{how.__name__}: a log is not taken in as a note, deleted {deleted_too}", filed(archive, "notes"))
# One is deleted between the look at what there is and the look at which files they are, and a note is the same file.
for start in (b"hurt", b""):
    clean()
    rig({f"{A}.jsonl": start + sound})
    os.link(HERE / f"{A}.jsonl", NOTES / "min kopi.txt")

    def and_deleted(real=backup._backends_files):
        listed = real()
        (HERE / LIST).write_bytes(gone(A))
        (HERE / f"{A}.jsonl").unlink(missing_ok=True)
        return listed

    with mock.patch.object(backup, "_backends_files", and_deleted):
        archive = made()
    archive = aged(archive, 50 if start else 51)
    backup.prune(str(OUT))
    check(not Path(archive).exists(), f"one that is deleted meanwhile, {'hurt' if start else 'whole'}, does not outlive the 30 days as a note")
clean()
rig({f"{A}.jsonl": sound})
check("unsure" not in backup._read_manifest(made()), "and nothing is unsure in a backup where nothing went")
if os.name != "nt":
    outside = DATA / "00000000-0000-4000-8000-0000000000ff.jsonl"
    outside.write_bytes(b"helt almindelig")
    (HERE / "min note.txt").symlink_to(outside)
    (HERE / "alias.txt").symlink_to(HERE / f"{A}.jsonl")
    with mock.patch.dict(os.environ, {"KALIV_TOOLS_DIR": str(HERE)}):
        archive = made()
    check(filed(archive, "notes") == ["min note.txt"] and backup.verify(archive)["left_out"] == ["notes/alias.txt"], "a link to a file that only is called as one is a note, and one to a real one is said", (filed(archive, "notes"), backup.verify(archive)["left_out"]))
    outside.unlink()
clean()
rig({})
(NOTES / "kopi.txt").write_bytes(sound)
archive = aged(made(), 43)
check(backup.holds_personal_memory(archive) is True, "a copy of one among the notes has 30 days too")
clean()
if os.name != "nt":
    for order in ("made before the link", "made with it"):
        clean()
        rig({f"{A}.jsonl": sound})
        (NOTES / "liste.txt").write_bytes(b"")
        old = made()
        (HERE / LIST).symlink_to(NOTES / "liste.txt")
        if order == "made with it":
            old = made()
        (HERE / f"{A}.jsonl").unlink()
        (NOTES / "liste.txt").write_bytes(gone(A))
        for time_ in (1, 2):
            refused(old, force=True)
            check(A in logs.deleted((HERE / LIST).read_bytes()) and not (HERE / f"{A}.jsonl").exists(), f"a list that is a link to a note: restore {time_} of a backup {order} brings nothing back")
clean()

many = [b"".join(gone(str(uuid.UUID(int=n, version=4))) for n in range(start, start + 20000)) for start in (0, 10000)]
began = time.monotonic()
check(len(logs.deleted(logs.both(*many))) == 30000 and time.monotonic() - began < 20, "two long lists are one without being read again for each", time.monotonic() - began)

print("a list that cannot be read")
torn = gone(A)[:60]
rig({LIST: torn})
backup.restore(whole)
check(set(logs.deleted(there()[LIST])) == {A, C} and there()[LIST].endswith(b"\n") and set(there()) == {f"{B}.jsonl", LIST}, "a last line that was cut off counts, if it says which", there())
twice = f'{{"id":"{A}","ID":"{B}","at":"2026-12-30T12:00:00Z","device":"d"}}'.encode()
for what, content in (("no text", gone(C).replace(b"2026", b"\xff026")), ("a time that is none", gone(C).replace(b"2026-12-30", b"2026-13-30")), ("no time", gone(C).replace(b"2026-12-30T12", b"0001-01-01T00")), ("a field in other letters", twice + b"\n"),
                      ("one in the last line", twice), ("a field more", gone(C).replace(b"}", b',"x":1}')), ("a line in it", b"{}\n" + gone(C)), ("its end", gone(C) + b'{"id":"12'), ("an id that is none", gone(C).replace(C.encode(), b"x"))):
    bad = {LIST: content}
    rig(bad)
    check("cannot be read" in refused(whole, force=True) , f"{what} is not guessed at")
    check(there() == bad, "and nothing is changed")
    rig(bad | {f"{A}.jsonl": log(A, "en")})
    code, said, wrong = command("create", "--out", str(OUT))
    hurt = str(max(OUT.glob("*.tar.gz"), key=lambda path: path.stat().st_mtime_ns))
    check(code == 1 and "DAMAGED conversations" in wrong, "a backup of such a rig says so", (said, wrong))
    rig({})
    with mock.patch.object(backup, "_files_of", side_effect=lambda manifest, real=backup._files_of: [about.pop("damaged", None) for about in manifest["files"].values()] and real(manifest)):
        check("damaged in the backup" in refused(hurt), "it is seen in the list itself, whatever the archive says of it")
    check("damaged in the backup" in refused(hurt), "it does not put conversations back that may be deleted")
    clean()
    (NOTES / "min.md").write_bytes(b"min")
    rig(bad)
    with_note = made()
    (NOTES / "min.md").unlink()
    rig({})
    backup.restore(with_note, skip_damaged=True)
    check((NOTES / "min.md").read_bytes() == b"min" and there() == {}, "and a note in the same backup is put back without them")
    clean()
    backup.restore(hurt, skip_damaged=True)
    check(there() == {}, "but the rest can be")

print("nobody has it open")
rig({f"{B}.jsonl": log(B, "to")})
held = logs.hold(str(HERE))
if os.name != "nt":  # there the backend opens it so that nobody else can, and that is tried with the backend below
    check("stop Kaliv" in refused(whole, force=True), "a restore does not go under a backend with another device list")
held.close()
backup.restore(whole, force=True)
check(f"{A}.jsonl" in there(), "and goes when it has ended")

shutil.rmtree(HERE)
seen_locked = []
real_beside = backup._beside


def tries(*args):
    try:
        logs.hold(str(HERE)).close() if os.name != "nt" else os.remove(HERE / ".owner.lock")
        seen_locked.append(False)
    except (logs.InUse, PermissionError):
        seen_locked.append(True)
    return real_beside(*args)


with mock.patch.object(backup, "_beside", tries):
    backup.restore(whole)
check(seen_locked and all(seen_locked) and f"{A}.jsonl" in there(), "a folder that was not there is locked before anything is put in it", seen_locked)

print("notes")
with mock.patch.dict(os.environ, {"KALIV_TOOLS_DIR": str(AROUND)}):
    check(refused(made()) == "", "conversations alone in a folder of notes are not in the way of a restore", refused(made()))
(AROUND / "min.md").write_bytes(b"min")
(HERE / "ogsaa min.md").write_bytes(b"min")
(HERE / ".owner.lock").write_bytes(b"")
with mock.patch.dict(os.environ, {"KALIV_TOOLS_DIR": str(AROUND)}):
    around = made()
    check(filed(around, "notes") == ["conversations/ogsaa min.md", "min.md"] and filed(around), "a folder of notes around them does not take them in a second time", filed(around, "notes"))
rig({})
tools = DATA / "notes"
(tools / "conversations").mkdir(parents=True)
(tools / "conversations" / f"{A}.jsonl").write_bytes(log(A, "en note"))
note = made()
with mock.patch.dict(os.environ, {"MODELRIG_CONVERSATIONS_DIR": str(tools / "conversations")}):
    (tools / "conversations" / f"{A}.jsonl").unlink()
    check("as a conversation" in refused(note, force=True), "and a note is not put in as one")
shutil.rmtree(tools / "conversations")  # with the lock, which on Windows is a file

print("thirty days")
for archive in OUT.glob("*.tar.gz"):
    archive.unlink()
rig({f"{A}.jsonl": log(A, "en")})
with_one = aged(made(), 40)
rig({LIST: gone(A)})
only_list = aged(made(), 41)
rig({f"{A}.jsonl": log(A, "en")})
recent = aged(made(), 20)
rig({f"{A}.jsonl": log(A, "en")})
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
        # Not by urllib, as in scripts/personal_memory_trial.py: it asks the backend to hang up at once, and what the
        # backend has then not read of the question makes Windows throw the answer away, now and then.
        connection = http.client.HTTPConnection("127.0.0.1", PORT, timeout=10)
        try:
            connection.request(method, path, None if body is None else json.dumps(body).encode(),
                               {"Content-Type": "application/json", **({"Authorization": f"Bearer {token}"} if token else {})})
            answer = connection.getresponse()
            return answer.status, answer.read().decode()
        finally:
            connection.close()

    # What is called sound here must be read there. The other way it may be stricter, but not for what the backend writes.
    base, m = log(A, "en", "to"), dict(seq=1, client_message_id=str(uuid.UUID(int=9, version=4)), role="user", content="x")
    job = {"job_id": "a" * 32, "kind": "image"}

    def first(**more):
        return event(1, "created", **{"id": A, "title": "x", "source": "s", "model": "m", **more})

    def then(rev=2, kind="message", **more):
        return first() + event(rev, kind, **{**m, **more})

    good = {"whole": base, "a title": base + event(4, "title", title="Æ 😀"), "media": then(content="", media_jobs=[job]), "without title": event(1, "created", id=A),
            "signs": then(content='"\\ \n\t\u2028 < > & \x7f'), "longest title": first(title="æ" * 200), "longest text": then(content="x" * (256 << 10))}
    good |= {f"cut off at {n}": base + event(4, "message", **{**m, "seq": 3, "client_message_id": str(uuid.uuid4()), "content": 'æ\\"\u2028', "media_jobs": [job]})[:n] for n in range(1, 330, 7)}
    bad = {
        "garbage": base + b"garbage", "whole without end": base + event(4, "title", title="x")[:-1], "wrong rev": then(3), "wrong seq": then(seq=2), "twice created": first() + first(),
        "another id": first(id=B), "v": base.replace(b'"v":1', b'"v":2', 1), "bool": base.replace(b'"v":1', b'"v":true', 1), "float": base.replace(b'"rev":2', b'"rev":2.0'), "role": then(role="system"),
        "same id": first() + event(2, "message", **m) + event(3, "message", **{**m, "seq": 2}), "empty": then(content=""), "too long": then(content="x" * ((256 << 10) + 1)), "long title": first(title="x" * 201),
        "control": first(title="a\tb"), "label": first(model="a b"), "long label": first(model="x" * 101), "job": then(media_jobs=[{"job_id": "x", "kind": "image"}]), "two jobs": then(media_jobs=[job, job]),
        "kind": then(kind="other"), "unknown field": then(more="x"), "time": base.replace(b"2026-12-30", b"2026-02-30"), "no time": base.replace(b"2026-12-30T12:00:00.123Z", b"0001-01-01T00:00:00Z"), "hour": base.replace(b"T12:", b"T24:"),
        "device": base.replace(b'"device":"d"', b'"device":""'), "empty line": base + b"\n", "array": b"[]\n", "no text": first() + event(2, "message", **{k: v for k, v in m.items() if k != "content"}), "bad inside": base + b'{"v":1,xx',
        "a job of another kind of event": first(media_jobs=[{"unknown": "field"}]), "numbers as jobs": first(media_jobs=[1]), "seq too great": first(seq=2**63), "id as number": then(media_jobs=[{"job_id": 1, "kind": "image"}]),
        "escape outside a text": base + b'{"v":\\', "half a sign outside a text": base + b'{"v":1,\xc3', "no such escape": base + b'{"v":"\\x', "leading zero": base + b'{"v":01', "half a word": base + b'{"v":tx',
        "closed twice": base + b'{"v":1}}', "carriage": base.replace(b"}\n", b"}\r\n", 1) + b"x",
    }
    # Every kind of value in every field, of every kind of event, and of a media job.
    kinds = {"null": b"null", "true": b"true", "a number": b"7", "a fraction": b"1.5", "a text": b'"x"', "a list": b"[]", "a list in a list": b"[[]]", "an object": b"{}", "an object in a list": b"[{}]"}
    three = {"created": first(), "message": then(media_jobs=[job]), "title": first() + event(2, "title", title="y")}
    swapped = {}
    for name, content in three.items():
        *before, last = content.splitlines()
        fields = json.loads(last)
        places = [(fields, key) for key in fields] + [(one, key) for one in fields.get("media_jobs", []) for key in one]
        for holder, key in places:
            was, holder[key] = holder[key], "HERE"
            for kind, value in kinds.items():
                swapped[f"{kind} as {key} in {name}"] = b"".join(line + b"\n" for line in (*before, json.dumps(fields, separators=(",", ":"), ensure_ascii=False).encode().replace(b'"HERE"', value)))
            holder[key] = was
    lots, files = {}, {}
    for number, (what, content) in enumerate([*good.items(), *bad.items()]):
        ident = str(uuid.UUID(int=1000 + number, version=4))
        lots[ident], files[f"{ident}.jsonl"] = what, content.replace(A.encode(), ident.encode())
    rig(files)
    here = {ident: logs.is_sound(ident, files[f"{ident}.jsonl"]) for ident in lots}
    lists = {"one": gone(A), "two": gone(A) + gone(B), "twice": gone(A) + gone(A), "cut off": gone(A) + gone(B)[:70], "whole without end": gone(A) + gone(B)[:-1], "none": b"",
             "time": gone(A).replace(b"2026-12-30", b"2026-13-30"), "no time": gone(A).replace(b"2026-12-30T12", b"0001-01-01T00"), "names none": gone(A) + b'{"id":"12', "field": gone(A).replace(b"}", b',"x":1}'),
             "no text": gone(A).replace(b"2026", b"\xff026"), "no text, last": gone(A).replace(b"2026", b"\xff026")[:-1],
             "in other letters": twice + b"\n", "in other letters, last": twice, "id": gone(A).replace(A.encode(), b"x"), "empty line": gone(A) + b"\n", "offset": gone(A).replace(b"00Z", b"00+01:00")}
    # And logs that are hurt by chance. None may be called sound here that is not read there.
    chance, whole_one = random.Random(3), then(content='æ\\" x', media_jobs=[job]) + event(3, "title", title="Ø") + event(4, "message", **{**m, "seq": 2, "client_message_id": str(uuid.uuid4())})
    bits = [b"\\", b'"', b"{", b"}", b"[", b"]", b",", b":", b"\n", b"\xc3", b"\x00", b"0", b"9" * 20, b"null", b"tru", b"-", b"1e5", b".5", b"\\u12", b'"media_jobs":[{"a":1}],', b'"seq":7,', b'"V":2,', b" "]
    hurt_ones = {}
    for number in range(700):
        raw, ident = bytearray(whole_one), str(uuid.UUID(int=5000 + number, version=4))
        if chance.random() < 0.5:
            del raw[chance.randrange(1, len(raw)):]
        for _ in range(chance.randint(0, 2)):
            at = chance.randrange(len(raw))
            raw[at:at + chance.choice((0, 0, 1, 1, chance.randint(2, 30)))] = chance.choice(bits)
        hurt_ones[f"{ident}.jsonl"] = bytes(raw).replace(A.encode(), ident.encode())
    strict = {"in other letters", "in other letters, last", "no text, last", "offset"}  # the backend reads these, and never writes them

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
    kept = there()
    swapped = {str(uuid.UUID(int=9000 + number, version=4)): (what, content) for number, (what, content) in enumerate(swapped.items())}
    swapped = {ident: (what, content.replace(A.encode(), ident.encode())) for ident, (what, content) in swapped.items()}
    rig(files | hurt_ones | {f"{ident}.jsonl": content for ident, (_, content) in swapped.items()})
    with Backend():
        read, cursor = {}, ""
        while True:
            _, got = ask("GET", f"/api/v1/conversations?limit=100&cursor={cursor}", token=token)
            page = json.loads(got)
            read |= {one["id"]: not one["unavailable"] for one in page["conversations"]}
            cursor = page.get("next_cursor") or ""
            if not cursor:
                break
    by_chance = {name[:-6]: logs.is_sound(name[:-6], content) for name, content in hurt_ones.items()}
    wrongly = [what for ident, (what, content) in swapped.items() if logs.is_sound(ident, content) and not read.get(ident)]
    check(not wrongly and len(swapped) > 200, f"{len(swapped)} with a value of another kind in a field: none is called sound that is not read there", wrongly)
    wrongly = [hurt_ones[f"{ident}.jsonl"][-90:] for ident, sound_here in by_chance.items() if sound_here and not read.get(ident)]
    stricter = [hurt_ones[f"{ident}.jsonl"] for ident, sound_here in by_chance.items() if not sound_here and read.get(ident)]
    check(not wrongly and 100 < sum(by_chance.values()) < 600, f"{len(by_chance)} hurt by chance: {sum(by_chance.values())} are sound here and there, {len(stricter)} only there", (wrongly[:3], sum(by_chance.values())))
    read = {ident: is_read for ident, is_read in read.items() if ident in here}
    check(here == read and [lots[ident] for ident in here if here[ident]] == list(good), f"{len(lots)} logs are read here as the backend reads them", [(lots[i], here[i], read.get(i)) for i in here if here[i] != read.get(i)])
    for what, content in lists.items():
        rig({LIST: content, f"{A}.jsonl": sound, f"{B}.jsonl": log(B, "to")})
        try:
            mine = sorted(logs.deleted(content))
        except logs.ListUnreadable:
            mine = None
        with Backend():
            answers = [ask("GET", f"/api/v1/conversations/{ident}", token=token)[0] for ident in (A, B)]
        its = None if 503 in answers else sorted(ident for ident, status in zip((A, B), answers) if status == 410)
        check(mine == its or (mine is None and what in strict), f"the list '{what}' is read here as the backend reads it", (mine, its, answers))
    # The other way round: a backend with another device list that starts on the same folder while a restore is at it.
    (DATA / "another").mkdir(exist_ok=True)
    shutil.copyfile(DATA / "devices.json", DATA / "another" / "devices.json")
    shutil.rmtree(HERE)
    met = []

    def meanwhile_starts(*args):
        if not met:
            with mock.patch.dict(os.environ, {"MODELRIG_DATA": str(DATA / "another" / "devices.json")}), Backend():
                met.append(ask("GET", f"/api/v1/conversations/{A}", token=token)[0])
        return real_beside(*args)

    with mock.patch.object(backup, "_beside", meanwhile_starts):
        backup.restore(running, force=True)
    check(met == [503] and f"{A}.jsonl" in there(), "a backend that starts during a restore to a folder that was not there does not get the conversations", met)

    rig(kept)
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
