#!/usr/bin/env python3
"""U2-M1d (#2655): journey J3 on one rig with two devices, through the real processes.

The backend's binary and the whole worker run as they do on the rig, restarted between steps, on
the same files. Only Ollama is a stand-in: it writes down every request, and proposes a memory from
what the user said. What is asserted is what the model was sent and what the rig stores, never a
model's words. The facts are synthetic. This is not the physical run (docs/system/UNIFIED_U2_*).

Run: python3 tests/backend_personal_memory_journey.py   (needs the backend at $MODELRIG_BIN)
"""
import json
import os
import re
import secrets
import socket
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from personal_memory_trial import MARK, PERSON_TEXT, REPO, Trial, as_shown, build, check_checkout, clean_up, free_port, new_folder, take_out  # noqa: E402

BIN = os.environ.get("MODELRIG_BIN", "/tmp/modelrig-server")
SOURCE = REPO  # with KALIV_JOURNEY_SHA, both processes come from that commit instead, as at the rig
MODEL = "qwen2.5-coder:7b"
ADMIN_KEY = "journey-admin-key-0123456789"
FACT = "Husk, at mit testprojekt hedder Solsikke"
CORRECTED = "Husk, at mit testprojekt hedder Kornblomst"
QUESTION = "Hvad hedder mit testprojekt?"
LIST, CORRECT, FORGET = (f"/api/v1/memories/{what}" for what in ("list", "correct", "forget"))

passed = failed = 0


def check(condition, name, detail=""):
    global passed, failed
    passed += bool(condition)
    failed += not condition
    print(f"  {'PASS' if condition else 'FAIL'}: {name}" + ("" if condition else f"  {detail!r}"), flush=True)


class Ollama(BaseHTTPRequestHandler):
    """Local and scripted. The devices' turns are streamed; the worker's proposal of memories is not."""

    turns, proposals = [], []
    may_propose = threading.Event()  # what to remember takes a whole model call; it can be held here
    may_propose.set()

    def log_message(self, *_args):
        pass

    def answer(self, *objects):
        body = "".join(json.dumps(o) + "\n" for o in objects).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/x-ndjson" if len(objects) > 1 else "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        self.answer({"models": [{"name": n, "size": 1, "details": {"format": "gguf"}}
                                for n in (MODEL, "nomic-embed-text:latest")]})

    def do_POST(self):
        raw = self.rfile.read(int(self.headers.get("Content-Length", "0"))).decode()
        body = json.loads(raw)
        if self.path == "/api/show":
            self.answer({"details": {"format": "gguf"}, "modelfile": "FROM local"})
        elif self.path == "/api/embeddings":
            self.answer({"embedding": [1.0] * 26})
        elif self.path == "/api/embed":
            asked = body["input"] if isinstance(body["input"], list) else [body["input"]]
            self.answer({"embeddings": [[1.0] * 26 for _ in asked]})
        elif body.get("stream"):
            self.turns.append(raw)
            # As a real model does: what it was given to know can come out in its answer.
            tells = "Fortæl det" in body["messages"][-1]["content"] and "Pjuske" in raw
            self.answer({"message": {"role": "assistant", "content": "Okay. Den hedder Pjuske." if tells else "Okay."}, "done": False},
                        {"message": {"role": "assistant", "content": ""}, "done": True})
        else:
            self.proposals.append(raw)
            said = json.loads(body["messages"][-1]["content"])
            said = next(v for v in said.values() if isinstance(v, dict))["user"]
            self.may_propose.wait(60)
            found = [{"subject": "user", "predicate": "statement", "value": said, "kind": "note",
                      "sensitivity": "private", "source_type": "user_explicit", "confidence": 1.0,
                      "evidence": said}] if said.startswith("Husk") else []
            self.answer({"done": True, "message": {"role": "assistant", "content": json.dumps(
                {"schema": "kaliv-memory-candidates/v1", "candidates": found})}})


class Rig(Trial):
    """The two processes on the same files, started as at the rig; a new one is a restart."""

    def __init__(self, folder, ollama, memory=True):
        super().__init__(folder, BIN, source=SOURCE, model=MODEL, admin_key=ADMIN_KEY, ollama=ollama,
                         port=free_port(), memory=memory)

    def came_of(self, turn):
        """What the rig says came of one turn after its answer; waits until it is over."""
        found = lambda: re.findall(rf'audit=personal_memory_turn req="{turn}" .* result="(\w+)"', self.written())  # noqa: E731
        wait_for(found)
        return found()

    def results(self):
        return self.written().count("audit=personal_memory_turn")

    def pair(self, name):
        got = json.loads(self.ask("POST", "/api/v1/pair/claim", {"device_name": name, "code": self.pairing_code()})[1])
        return got["token"], got["device_id"]

    def say(self, token, text, headers=None):
        """One turn of a new conversation, and all that the model was sent for it."""
        before, self.turn = len(Ollama.turns), f"turn-{secrets.token_hex(8)}"
        headers = {**(headers or {}), "X-Request-ID": self.turn}
        status, answer = self.ask("POST", "/api/v1/chat", {
            "model": MODEL, "stream": True, "messages": [{"role": "user", "content": text}]}, token, headers)
        assert status == 200 and "Okay." in answer and len(Ollama.turns) == before + 1, (status, answer[:300])
        return Ollama.turns[-1]

    def hang_up(self, token, text):
        """One turn from an app that closes the connection the moment the answer is complete."""
        body = json.dumps({"model": MODEL, "stream": True, "messages": [{"role": "user", "content": text}]}).encode()
        self.turn = f"turn-{secrets.token_hex(8)}"
        self.may_be_asked()  # as for all the others
        with socket.create_connection(("127.0.0.1", self.port), 20) as s:
            s.sendall((f"POST /api/v1/chat HTTP/1.1\r\nHost: rig\r\nAuthorization: Bearer {token}\r\nX-Request-ID: {self.turn}\r\n"
                       f"Content-Length: {len(body)}\r\n\r\n").encode() + body)
            got = b""
            while b'"done": true' not in got:
                part = s.recv(4096)
                assert part, got
                got += part

    def memories(self, token):
        status, body = self.ask("POST", LIST, {"cursor": ""}, token)
        assert status == 200, (status, body)
        return json.loads(body)["memories"]


def wait_for(what, seconds=20):
    until = time.monotonic() + seconds
    while not what() and time.monotonic() < until:
        time.sleep(0.05)
    return what()


OLD_BACKUP = """
import sys, time
from pathlib import Path
from app import backup
made = Path(backup.create(sys.argv[1]))
old = made.with_name(time.strftime("kaliv-backup-%Y%m%d-%H%M%S.tar.gz", time.localtime(time.time() - 40 * 86400)))
made.rename(old)
assert backup.holds_personal_memory(str(old))
print(old)
"""


def held(store, lock):
    """Whether a restore would be refused, as worker/app/backup.py asks."""
    sys.path.insert(0, str(REPO / "worker"))
    from app.memory.one_writer import StoreInUse, hold

    try:
        hold(Path(os.path.realpath(store)), wait=0, lock=lock).close()
    except (StoreInUse, PermissionError):
        return True
    return False


def everything_in(folder):
    return {str(f.relative_to(folder)): f.read_bytes() if f.is_file() else None for f in folder.rglob("*")}


def main():
    global BIN, SOURCE
    server = ThreadingHTTPServer(("127.0.0.1", 0), Ollama)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    ollama = f"http://127.0.0.1:{server.server_port}"
    plain = json.dumps({"messages": [{"role": "user", "content": QUESTION}]})[len('{"messages": '):-1]

    def untouched(sent):
        return json.loads(sent)["messages"] == json.loads(plain)

    # A window with settings for a real rig: none of it may reach the trial, or be reached by it.
    real = Path(tempfile.mkdtemp(prefix="a-real-rig-"))
    (real / "devices.json").write_text("not yours")
    before = everything_in(real)
    for name in ("KALIV_DATA_DIR", "KALIV_TOOLS_DIR", "LOCALAPPDATA", "XDG_DATA_HOME", "MODELRIG_CONVERSATIONS_DIR"):
        os.environ[name] = str(real)
    for name in ("MODELRIG_DATA", "MODELRIG_DB", "KALIV_AGENT3_MEMORY_DB", "KALIV_AUDIT_DB", "KALIV_TOOLS_STATE", "KALIV_SCHEDULES_DB"):
        os.environ[name] = str(real / "devices.json")
    os.environ.update(MODELRIG_WORKER_URL="http://127.0.0.1:9", MODELRIG_OLLAMA_URL="http://127.0.0.1:9", PYTHONPATH="/nowhere",
                      MODELRIG_HOST="0.0.0.0", KALIV_AGENT3_ENABLED="1", KALIV_MEMORY4_SEMANTIC_ENABLED="1")

    folder, made = new_folder(), new_folder()
    try:
        if sha := os.environ.get("KALIV_JOURNEY_SHA"):
            check_checkout(sha)
            SOURCE = take_out(sha, made)
            BIN = build(SOURCE, made)
            print(f"from {sha}: {SOURCE}", flush=True)
        print("remember on the phone, use it on the PC")
        with Rig(folder, ollama) as rig:
            (phone, phone_id), (pc, pc_id), (guest, _) = (rig.pair(n) for n in ("telefon", "pc", "gæst"))
            check(rig.ask("POST", LIST, {"cursor": ""}, phone)[0] == 403, "no device can see memories before it is given access")
            check(rig.grant(phone_id) == 200 and rig.grant(pc_id) == 200, "the owner gives the phone and the PC access")
            rig.say(guest, "Husk, at gæstens hund hedder Trofast")
            rig.say(phone, FACT)
            check(wait_for(lambda: rig.memories(pc)), "what is said on the phone is remembered")
            check([m["value"] for m in rig.memories(pc)] == [FACT], "the PC sees it, and nothing from the guest", rig.memories(pc))
            check(rig.memories(phone) == rig.memories(pc), "and the phone sees the same")
            check("Solsikke" in rig.say(pc, QUESTION), "a new conversation on the PC gets it to the model")
            check(untouched(rig.say(guest, QUESTION)), "the guest's question reaches the model as it was sent")
            check(rig.ask("POST", LIST, {"cursor": ""}, guest)[0] == 403, "and the guest cannot see the list")

        print("both processes are restarted")
        with Rig(folder, ollama) as rig:
            check("Solsikke" in rig.say(phone, QUESTION), "it is still remembered, on the phone too")
            first = old = rig.memories(phone)[0]

            print("correct on the PC")
            status, body = rig.ask("POST", CORRECT, {"id": old["id"], "version": old["version"], "value": CORRECTED}, pc)
            check(status == 200 and json.loads(body)["memory"]["value"] == CORRECTED, "the PC corrects it", (status, body))
            sent = rig.say(phone, QUESTION)
            check("Kornblomst" in sent and "Solsikke" not in sent, "only the new version reaches the model from the phone", sent)
            check([m["value"] for m in rig.memories(phone)] == [CORRECTED], "and only it is shown")
            status, body = rig.ask("POST", FORGET, {"id": old["id"], "version": old["version"]}, phone)
            check(status == 409 and "memory_changed" in body and len(rig.memories(pc)) == 1,
                  "the phone cannot forget the version it saw before", (status, body))

            print("forget on the phone")
            now = rig.memories(phone)[0]
            status, body = rig.ask("POST", FORGET, {"id": now["id"], "version": now["version"]}, phone)
            check(status == 200 and rig.memories(pc) == [], "the phone forgets it, and it is gone on the PC", (status, body))
            check(all(untouched(rig.say(t, QUESTION)) for t in (phone, pc)), "the model gets nothing of it from either")

        print("both processes are restarted")
        left = [f.name for f in Path(folder).glob("memory.db*") for word in ("Solsikke", "Kornblomst") if word.encode() in f.read_bytes()]
        check(left == [], "neither text is in the store's files", left)
        rig = Rig(folder, ollama)
        old = Path(subprocess.run([sys.executable, "-c", OLD_BACKUP, str(Path(folder) / "backups")], env=rig.env, check=True,
                                  capture_output=True, text=True).stdout.strip())
        check(old.is_file(), "there is a backup from 40 days ago, with personal memory")
        with rig:
            check(wait_for(lambda: not old.exists()), "the worker that starts deletes it by itself")
            check(rig.memories(pc) == [] and untouched(rig.say(pc, QUESTION)), "it does not come back")

            print("access is taken back")
            rig.say(pc, FACT)
            check(wait_for(lambda: rig.memories(phone)), "something new is remembered")
            check(rig.grant(pc_id, give=False) == 200, "the owner takes the PC's access back")
            check(rig.ask("POST", LIST, {"cursor": ""}, pc)[0] == 403, "the PC sees no memories")
            check(untouched(rig.say(pc, QUESTION)), "its question reaches the model as it was sent")
            rig.say(phone, QUESTION)
            assert rig.came_of(rig.turn) == ["nothing_to_remember"]
            asked, over = len(Ollama.proposals), rig.results()
            rig.say(pc, CORRECTED)
            rig.say(phone, QUESTION)  # a later turn has come to its end; the PC's was never begun
            got = rig.came_of(rig.turn), rig.results() - over, len(Ollama.proposals) - asked, len(rig.memories(phone))
            check(got == (["nothing_to_remember"], 1, 1, 1), "and nothing it says is remembered", got)
            check("Solsikke" in rig.say(phone, QUESTION), "the phone is not affected")
            check(rig.ask("DELETE", f"/api/v1/devices/{phone_id}", token=phone)[0] in (200, 204), "the phone is unpaired")
            check(rig.ask("POST", LIST, {"cursor": ""}, phone)[0] == 401, "and is a stranger to the rig")

            (tablet, tablet_id), (watch, watch_id) = rig.pair("tablet"), rig.pair("ur")
            check(rig.grant(tablet_id) == rig.grant(watch_id) == 200, "two new devices are given access")

            def known(word):
                return [m for m in rig.memories(watch) if word in m["value"]]

            print("remembering takes time, and nobody waits for it")
            Ollama.may_propose.clear()
            begun = time.monotonic()
            rig.say(tablet, "Husk, at min testkat hedder Pjuske")
            stayed = rig.turn
            check(time.monotonic() - begun < 10, "the answer is over while the rig still finds out what to remember")
            rig.hang_up(tablet, "Husk, at min testhund hedder Bølle")
            check(not known("Pjuske"), "nothing is stored yet")
            Ollama.may_propose.set()
            check(rig.came_of(stayed) == rig.came_of(rig.turn) == ["stored"] and known("Pjuske") and known("Bølle"),
                  "both are remembered, also when the app hung up as soon as it had the answer")

            print("access ends after the answer")
            for how in ("taken back", "taken back and given again"):
                rig.grant(tablet_id)
                Ollama.may_propose.clear()
                asked = len(Ollama.proposals)
                rig.say(tablet, "Husk, at min testfisk hedder Boble")
                assert wait_for(lambda: len(Ollama.proposals) > asked)
                status = rig.grant(tablet_id, give=False)
                if "again" in how:
                    rig.grant(tablet_id)
                Ollama.may_propose.set()
                check(status == 200 and rig.came_of(rig.turn) == ["access_ended"] and not known("Boble"),
                      f"{how}: the turn from before it is not remembered", rig.came_of(rig.turn))

            print("what is forgotten or corrected does not come back by itself")
            for how in ("forget", "correct"):
                said = f"Husk, at mit testord er {how.title()}bar"
                rig.say(tablet, said)
                assert rig.came_of(rig.turn) == ["stored"]
                Ollama.may_propose.clear()
                asked = len(Ollama.proposals)
                rig.say(tablet, said)  # said once more; the answer is over, the remembering is not
                assert wait_for(lambda: len(Ollama.proposals) > asked)
                old = known(said)[0]
                change = {"id": old["id"], "version": old["version"], **({"value": "Husk, at mit testord er et andet"} if how == "correct" else {})}
                status, body = rig.ask("POST", CORRECT if how == "correct" else FORGET, change, watch)
                Ollama.may_propose.set()
                check(status == 200 and rig.came_of(rig.turn) == ["memories_changed_since"] and not known(said),
                      f"{how}: the turn from before it does not bring it back", (status, body, rig.came_of(rig.turn)))
                rig.say(tablet, said)
                check(rig.came_of(rig.turn) == ["stored"] and known(said), f"{how}: saying it again afterwards is a new statement")
                again = known(said)[0]
                rig.ask("POST", FORGET, {"id": again["id"], "version": again["version"]}, watch)

            print("quick questions do not pile up")
            Ollama.may_propose.clear()
            asked, had, quick = len(Ollama.proposals), len(rig.memories(tablet)), []
            begun = time.monotonic()
            for n in range(7):
                rig.say(tablet, f"Husk, at testtal {n} er Hurtig")
                quick.append(rig.turn)
            check(time.monotonic() - begun < 20, "seven answers come while nothing can be remembered")
            check([rig.came_of(t) for t in quick[4:]] == [["too_many_under_way"]] * 3 and wait_for(lambda: len(Ollama.proposals) == asked + 4),
                  "four are being remembered, and three are not", len(Ollama.proposals) - asked)
            check(rig.grant(watch_id, give=False) == 200 and rig.grant(watch_id) == 200, "and access can still be ended meanwhile")
            Ollama.may_propose.set()
            check([rig.came_of(t) for t in quick[:4]] == [["stored"]] * 4 and len(rig.memories(tablet)) == had + 4, "the four are stored")
            rig.say(tablet, "Husk, at testtal 7 er Bagefter")
            check(rig.came_of(rig.turn) == ["stored"], "and there is room again")

            print("a turn that the rig also records in a conversation, as the apps send it")
            check(rig.grant(tablet_id, what="conversations") == 200, "the tablet may use the conversations too")
            talk = "4b1d5f0e-6c0a-4d57-9a51-0d6c5c1f7a10"
            status, body = rig.ask("PUT", f"/api/v1/conversations/{talk}", {"title": "Test"}, tablet)
            check(status == 201, "a conversation is begun", (status, body))
            named = {"X-Kaliv-Conversation-ID": talk, "X-Kaliv-Client-Message-ID": "0a0f2f52-8f0a-4a7e-b3a5-55b1f6f1c001"}
            sent = rig.say(tablet, "Husk, at min testbil hedder Rosinante. Hvad hedder min testkat?", named)
            check("Pjuske" in sent, "memory reaches the model there too")
            check(wait_for(lambda: any("Rosinante" in m["value"] for m in rig.memories(tablet))), "and what is said is remembered")
            status, body = rig.ask("GET", f"/api/v1/conversations/{talk}/messages", token=tablet)
            check(status == 200 and "Okay." in body and "Pjuske" not in body,
                  "the conversation holds the turn as it was said, without the memory", (status, body))

            print("an answer that is built on a memory stays in the conversation (Anders, 29/12)")
            told = "7c0c2a52-3f3e-4b0b-9d62-1f6f5a1f7a11"
            assert rig.ask("PUT", f"/api/v1/conversations/{told}", {"title": "Kat"}, tablet)[0] == 201
            rig.say(tablet, "Fortæl det: hvad hedder min testkat?", {"X-Kaliv-Conversation-ID": told, "X-Kaliv-Client-Message-ID": "0a0f2f52-8f0a-4a7e-b3a5-55b1f6f1c002"})
            reader, reader_id = rig.pair("kun samtaler")
            read = lambda: rig.ask("GET", f"/api/v1/conversations/{told}/messages", token=reader)  # noqa: E731
            check(read()[0] == 403, "a device without access to conversations cannot read it")
            check(rig.grant(reader_id, what="conversations") == 200 and "Pjuske" in read()[1], "one with access to conversations can", read())
            check(rig.ask("POST", LIST, {"cursor": ""}, reader)[0] == 403, "although it has no access to memory")
            same = "Hvad hedder min testkat?"  # one living memory and one question; only the access differs
            check("Pjuske" in rig.say(tablet, same) and "Pjuske" not in rig.say(reader, same), "the same question reaches the model with the memory from one, and without it from the other")
            assert rig.grant(reader_id) == 200
            check("Pjuske" in rig.say(reader, same), "and with it from the other too, once it is given access")
            assert rig.grant(reader_id, give=False) == 200
            check("Pjuske" not in rig.say(reader, same) and "Pjuske" in rig.say(tablet, same), "but not when that is taken back")
            may = {device: words for device, _, words in rig.devices()}
            check(may[reader_id] == ["samtaler"] and may[tablet_id] == ["samtaler", "hukommelse"], "the prompt shows what each may use", may)
            paired = rig.devices()
            rig.begin_reading()
            there = {ident: (title, messages) for ident, _, title, messages in rig.on_the_rig()}
            check(there[told][0] == "Kat" and [role for role, _ in there[told][1]] == ["user", "assistant"] and "Pjuske" in there[told][1][1][1],
                  "the prompt can show what the rig has: which conversation, the question and the answer", there)
            check(rig.devices() == paired, "the script's own device is not one of those that are given access", rig.devices())
            gone, begun = "7c0c2a52-3f3e-4b0b-9d62-1f6f5a1f7a12", len(there)
            assert rig.ask("PUT", f"/api/v1/conversations/{gone}", {"title": "Kat"}, reader)[0] == 201
            check((gone, 1, "Kat", []) in rig.on_the_rig(), "also one that is new, and has the same title")
            assert rig.ask("DELETE", f"/api/v1/conversations/{gone}", token=reader)[0] == 200
            check(gone not in (left := [one[0] for one in rig.on_the_rig()]) and told in left and len(left) == begun, "and not one that is deleted", left)
            check(rig.grant(tablet_id, give=False) == 200 and rig.ask("GET", f"/api/v1/conversations/{told}/messages", token=tablet)[0] == 200
                  and rig.ask("POST", LIST, {"cursor": ""}, tablet)[0] == 403, "taking memory from the tablet leaves it the conversations")
            check(rig.grant(tablet_id) == 200 and rig.grant(tablet_id, give=False, what="conversations") == 200 and rig.ask("GET", f"/api/v1/conversations/{told}/messages", token=tablet)[0] == 403
                  and rig.ask("POST", LIST, {"cursor": ""}, tablet)[0] == 200, "and taking the conversations leaves it memory")
            for cat in known("Pjuske"):
                assert rig.ask("POST", FORGET, {"id": cat["id"], "version": cat["version"]}, watch)[0] == 200
            check(not known("Pjuske") and "Pjuske" in read()[1], "and it can also after the memory is forgotten, as the text says", read())
            check("Pjuske" in as_shown(rig.on_the_rig(), told), "the prompt shows the old answer from the rig itself then", as_shown(rig.on_the_rig(), told))
            log = rig.written()
            check(all(w not in log for w in ("Solsikke", "Kornblomst", "Pjuske", "Boble", "Forgetbar", "Hurtig", first["id"], now["id"])), "no memory and no id is in the rig's log")

        with Rig(folder, ollama) as rig:
            for store, lock in (("MODELRIG_DATA", ".lock"), ("KALIV_AGENT3_MEMORY_DB", ".writer.lock")):
                check(held(rig.env[store], lock), f"while it runs, a restore does not get the lock beside {store}")
            check(known_after := [m["value"] for m in rig.memories(watch)], "after one more restart the rig still remembers")
            check(not any("bar" in value for value in known_after), "but not what was forgotten or corrected", known_after)
            rig.begin_reading()
            check(sorted(one[0] for one in rig.on_the_rig()) == sorted([talk, told]), "and the deleted conversation is still gone", rig.on_the_rig())

        print("a backup and a restore, on the trial's own files")
        with Rig(folder, ollama) as rig:
            assert rig.grant(tablet_id, what="conversations") == 200 and rig.grant(tablet_id) == 200
            path, kept, dropped = "/api/v1/conversations", "5b1d5f0e-6c0a-4d57-9a51-0d6c5c1f7a21", "5b1d5f0e-6c0a-4d57-9a51-0d6c5c1f7a22"

            def write(ident, number, text):
                body = {"client_message_id": f"0a0f2f52-8f0a-4a7e-b3a5-55b1f6f1c{number}", "role": "user", "content": text}
                return rig.ask("POST", f"{path}/{ident}/messages", body, tablet)[0]

            for ident, number in ((kept, "101"), (dropped, "102")):
                assert rig.ask("PUT", f"{path}/{ident}", {"title": "Test"}, tablet)[0] == 201 and write(ident, number, "før backuppen") == 201
            rig.begin_reading()
            memories = rig.memories_on_the_rig()
            check(sorted(value for _, _, value in memories) == sorted(m["value"] for m in rig.memories(tablet)) and memories, "the prompt can show what the rig remembers", memories)
            result, told = rig.back_up()
            [name] = rig.backups
            check(result == "hel" and "verified" in told and name in told and rig.backups[name] in told, "a backup is made while it runs, and it is said which", (result, told))
            cat = next(m for m in rig.memories(tablet))
            assert rig.ask("POST", FORGET, {"id": cat["id"], "version": cat["version"]}, tablet)[0] == 200
            check(cat["id"] not in [ident for ident, *_ in rig.memories_on_the_rig()], "one that is forgotten is not on the rig")
            assert rig.ask("DELETE", f"{path}/{dropped}", token=tablet)[0] == 200 and write(kept, "103", "efter backuppen") == 201
            whole = [one for one in rig.on_the_rig() if one[0] == kept]
            came, both = [], list(rig.processes)
            rig.restore("kaliv-backup-another.tar.gz", lambda *what: came.append(what))
            check(came.pop()[0] == "afvist" and rig.processes == both, "one that the trial has not made is refused, and nothing is stopped")
            rig.restore(name, lambda *what: came.append(what))
            [(result, told)] = came
            check(result == "hel" and name in told and "stay so" in told and "kept as they are" in told, "it is put back, and says what is deleted since and what is newer here", (result, told))
            check(rig.ask("GET", f"{path}/{dropped}", token=tablet)[0] == 410, "the conversation that was deleted stays deleted")
            seen = rig.on_the_rig()
            check([one for one in seen if one[0] == kept] == whole and [text for _, text in whole[0][3]] == ["før backuppen", "efter backuppen"] and dropped not in [one[0] for one in seen],
                  "the other is just as it was before the restore, with what was said after the backup", seen)
            check(rig.memories_on_the_rig() == memories and "NOTE" in told, "the memory that was forgotten is back, the same one, and a note says that it can be", rig.memories_on_the_rig())
            both = list(rig.processes)
            archive = Path(folder) / "backups" / name
            archive.write_bytes(archive.read_bytes() + b"x")
            came.clear()
            rig.restore(name, lambda *what: came.append(what))
            check(came[0][0] == "afvist" and "ikke den fil" in came[0][1] and rig.processes == both, "a file that is changed since is refused, and nothing is stopped", came)
            rig.env["KALIV_TOOLS_DIR"] = str(real)
            result, told = rig.back_up()
            check(result == "afvist" and "uden for" in told and str(real) in told and len(rig.backups) == 1, "and with one folder that is not the trial's, nothing is done", (result, told))

        print("the trial's own person")
        with Rig(folder, ollama) as rig:
            rig.begin_reading()

            def told(sent):
                return [m["content"] for m in json.loads(sent)["messages"] if m["role"] == "system"]

            def documents():
                before = len(Ollama.turns)
                status, answer = rig.ask("POST", "/api/v1/rag/chat", {"query": "Hvad hedder båden?", "model": MODEL}, pc,
                                         {"Content-Type": "application/json"})
                assert status == 200 and len(Ollama.turns) == before + 1, (status, answer[:300])
                return told(Ollama.turns[-1])

            status, answer = rig.ask("POST", "/api/v1/rag/ingest", {"documents": [{"source": "prøve", "text": "Båden hedder Anemone."}]}, pc, {"Content-Type": "application/json"})
            assert status == 200, (status, answer)
            check(MARK not in "".join(told(rig.say(pc, QUESTION)) + documents()), "nobody is chosen from the start")
            rig.choose_person(True)
            first = told(rig.say(pc, QUESTION))[0]
            check(first.startswith(PERSON_TEXT), "the person answers a plain chat, before anything from memory", first)
            first = documents()
            check(len(first) == 1 and first[0].startswith(PERSON_TEXT) and "ONLY the provided context" in first[0][-200:],
                  "and a question to the documents, with the rule about them last", first)
        with Rig(folder, ollama) as rig:
            rig.begin_reading()
            watch, _ = rig.pair("ur")
            check(MARK in "".join(told(rig.say(watch, QUESTION))), "also after a restart, and on a device that is new")
            rig.choose_person(False)
            check(MARK not in "".join(told(rig.say(watch, QUESTION))), "until nobody is chosen again")

        print("the switches are off, as they are by default")
        with Rig(folder, ollama, memory=False) as rig:
            check(rig.grant(pc_id) == 200, "also for a device that has the access")
            asked = len(Ollama.proposals)
            check(untouched(rig.say(pc, QUESTION)) and untouched(rig.say(pc, QUESTION)), "a question reaches the model as it was sent")
            over = rig.results()
            rig.say(pc, FACT)
            check(rig.ask("POST", LIST, {"cursor": ""}, pc)[0] == 404, "there is no list to ask for")
        # Both processes have ended, so nothing can still be on its way.
        check(len(Ollama.proposals) == asked and rig.results() == over, "and nothing was proposed for memory")
    finally:
        Ollama.may_propose.set()
        check(clean_up(folder, made), "both processes have ended, and what they had is deleted")
        server.shutdown()
    check(everything_in(real) == before, "nothing of the real rig is changed", everything_in(real))
    print(f"\n===== personal memory journey: {passed} passed, {failed} failed =====")
    return failed


if __name__ == "__main__":
    sys.exit(1 if main() else 0)
