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
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
BIN = os.environ.get("MODELRIG_BIN", "/tmp/modelrig-server")
MODEL = "qwen2.5-coder:7b"
ADMIN = {"X-Admin-Key": "journey-admin-key-0123456789"}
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


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Ollama(BaseHTTPRequestHandler):
    """Local and scripted. The devices' turns are streamed; the worker's proposal of memories is not."""

    turns, proposals = [], []
    thinking = 0.0  # how long it takes to propose what to remember: on a rig, a whole model call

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
        elif body.get("stream"):
            self.turns.append(raw)
            self.answer({"message": {"role": "assistant", "content": "Okay."}, "done": False},
                        {"message": {"role": "assistant", "content": ""}, "done": True})
        else:
            self.proposals.append(raw)
            said = json.loads(body["messages"][-1]["content"])
            said = next(v for v in said.values() if isinstance(v, dict))["user"]
            time.sleep(self.thinking)
            found = [{"subject": "user", "predicate": "statement", "value": said, "kind": "note",
                      "sensitivity": "private", "source_type": "user_explicit", "confidence": 1.0,
                      "evidence": said}] if said.startswith("Husk") else []
            self.answer({"done": True, "message": {"role": "assistant", "content": json.dumps(
                {"schema": "kaliv-memory-candidates/v1", "candidates": found})}})


class Rig:
    """The two processes on the same files; a new one is a restart."""

    def __init__(self, folder, ollama, memory=True):
        self.folder, self.worker_port, self.port = Path(folder), free_port(), free_port()
        env = {k: v for k, v in os.environ.items() if not k.startswith(("KALIV_", "MODELRIG_"))}
        env.update(MODELRIG_OLLAMA_URL=ollama, MODELRIG_DB=f"{folder}/rag.db", PYTHONPATH=str(REPO / "worker"),
                   KALIV_AGENT3_MEMORY_DB=f"{folder}/memory.db", KALIV_AGENT3_MEMORY_STORE="legacy",
                   MODELRIG_HOST="127.0.0.1", MODELRIG_PORT=str(self.port), MODELRIG_DATA=f"{folder}/devices.json",
                   MODELRIG_WORKER_URL=f"http://127.0.0.1:{self.worker_port}", MODELRIG_ADMIN_KEY=ADMIN["X-Admin-Key"],
                   KALIV_PERSONAL_MEMORY_GRANT_ADMIN="1", MODELRIG_GEN_MODEL=MODEL)
        if memory:
            env.update(dict.fromkeys(("KALIV_MEMORY4_CHAT_ENABLED", "KALIV_MEMORY4_CHAT_WRITE_ENABLED",
                                      "KALIV_MEMORY4_CONTEXT_ENABLED", "KALIV_MEMORY4_WRITE_ENABLED",
                                      "KALIV_PERSONAL_MEMORY_API", "KALIV_CONVERSATIONS_API",
                                      "KALIV_CONVERSATIONS_GRANT_ADMIN"), "1"))
        self.log = open(self.folder / "rig.log", "a")
        run = dict(env=env, stdout=self.log, stderr=subprocess.STDOUT, start_new_session=True)
        self.processes = [
            subprocess.Popen([sys.executable, "-m", "uvicorn", "app.entrypoint:app", "--host", "127.0.0.1",
                              "--port", str(self.worker_port)], cwd=REPO / "worker", **run),
            subprocess.Popen([BIN], cwd=folder, **run)]

    def __enter__(self):
        try:
            for port in (self.worker_port, self.port):
                until = time.monotonic() + 60
                while True:
                    try:
                        urllib.request.urlopen(f"http://127.0.0.1:{port}/healthz", timeout=2).read()
                        break
                    except OSError:
                        if time.monotonic() > until or any(p.poll() is not None for p in self.processes):
                            raise RuntimeError("the rig does not start:\n" + self.written()[-4000:]) from None
                        time.sleep(0.1)
        except BaseException:
            self.__exit__()
            raise
        return self

    def __exit__(self, *_exc):
        for process in reversed(self.processes):
            if process.poll() is None:
                os.killpg(process.pid, signal.SIGTERM)
            try:
                process.wait(15)
            except subprocess.TimeoutExpired:
                os.killpg(process.pid, signal.SIGKILL)
                process.wait(15)
        self.log.close()

    def written(self):
        return (self.folder / "rig.log").read_text(errors="replace")

    def ask(self, method, path, body=None, token=None, headers=None):
        request = urllib.request.Request(
            f"http://127.0.0.1:{self.port}{path}", method=method,
            data=None if body is None else json.dumps(body).encode(),
            headers={**(headers or {}), **({"Authorization": f"Bearer {token}"} if token else {})})
        try:
            with urllib.request.urlopen(request, timeout=60) as answer:
                return answer.status, answer.read().decode()
        except urllib.error.HTTPError as refused:
            return refused.code, refused.read().decode()

    def pair(self, name):
        code = json.loads(self.ask("POST", "/api/v1/pair/start", {}, headers=ADMIN)[1])["code"]
        got = json.loads(self.ask("POST", "/api/v1/pair/claim", {"device_name": name, "code": code})[1])
        return got["token"], got["device_id"]

    def grant(self, device, give=True, what="personal-memory"):
        path = f"/api/v1/admin/devices/{device}/grants/{what}"
        return self.ask("PUT" if give else "DELETE", path, headers=ADMIN)[0]

    def say(self, token, text, headers=None):
        """One turn of a new conversation, and all that the model was sent for it."""
        before = len(Ollama.turns)
        status, answer = self.ask("POST", "/api/v1/chat", {
            "model": MODEL, "stream": True, "messages": [{"role": "user", "content": text}]}, token, headers)
        assert status == 200 and "Okay." in answer and len(Ollama.turns) == before + 1, (status, answer[:300])
        return Ollama.turns[-1]

    def hang_up(self, token, text):
        """One turn from an app that closes the connection the moment the answer is complete."""
        body = json.dumps({"model": MODEL, "stream": True, "messages": [{"role": "user", "content": text}]}).encode()
        with socket.create_connection(("127.0.0.1", self.port), 20) as s:
            s.sendall((f"POST /api/v1/chat HTTP/1.1\r\nHost: rig\r\nAuthorization: Bearer {token}\r\n"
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


def main():
    server = ThreadingHTTPServer(("127.0.0.1", 0), Ollama)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    ollama = f"http://127.0.0.1:{server.server_port}"
    plain = json.dumps({"messages": [{"role": "user", "content": QUESTION}]})[len('{"messages": '):-1]

    def untouched(sent):
        return json.loads(sent)["messages"] == json.loads(plain)

    with tempfile.TemporaryDirectory() as folder:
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
            old = rig.memories(phone)[0]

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
        with Rig(folder, ollama) as rig:
            check(rig.memories(pc) == [] and untouched(rig.say(pc, QUESTION)), "it does not come back")

            print("access is taken back")
            rig.say(pc, FACT)
            check(wait_for(lambda: rig.memories(phone)), "something new is remembered")
            check(rig.grant(pc_id, give=False) == 200, "the owner takes the PC's access back")
            check(rig.ask("POST", LIST, {"cursor": ""}, pc)[0] == 403, "the PC sees no memories")
            check(untouched(rig.say(pc, QUESTION)), "its question reaches the model as it was sent")
            asked = len(Ollama.proposals)
            rig.say(pc, CORRECTED)
            time.sleep(2)
            check(len(Ollama.proposals) == asked and len(rig.memories(phone)) == 1, "and nothing it says is remembered")
            check("Solsikke" in rig.say(phone, QUESTION), "the phone is not affected")
            check(rig.ask("DELETE", f"/api/v1/devices/{phone_id}", token=phone)[0] in (200, 204), "the phone is unpaired")
            check(rig.ask("POST", LIST, {"cursor": ""}, phone)[0] == 401, "and is a stranger to the rig")

            print("remembering takes time, and nobody waits for it")
            Ollama.thinking = 3.0
            (tablet, tablet_id) = rig.pair("tablet")
            rig.grant(tablet_id)
            begun = time.monotonic()
            rig.say(tablet, "Husk, at min testkat hedder Pjuske")
            took = time.monotonic() - begun
            check(took < 2, "the answer is over when the model has answered", round(took, 1))
            check(wait_for(lambda: any("Pjuske" in m["value"] for m in rig.memories(tablet))), "and it is remembered all the same")
            rig.hang_up(tablet, "Husk, at min testhund hedder Bølle")
            check(wait_for(lambda: any("Bølle" in m["value"] for m in rig.memories(tablet))),
                  "also when the app hangs up as soon as it has the answer")
            asked = len(Ollama.proposals)
            rig.say(tablet, "Husk, at min testfisk hedder Boble")
            check(wait_for(lambda: len(Ollama.proposals) == asked + 1), "something more is on its way into memory")
            check(rig.grant(tablet_id, give=False) == 200, "and then the access is taken back")
            time.sleep(4)
            rig.grant(tablet_id)
            check(len(Ollama.proposals) == asked + 1 and not any("Boble" in m["value"] for m in rig.memories(tablet)),
                  "so it is not remembered, not even when the access is given again", rig.memories(tablet))
            Ollama.thinking = 0.0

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
            log = rig.written()
            check(all(w not in log for w in ("Solsikke", "Kornblomst", "Pjuske", "Boble", old["id"], now["id"])), "no memory and no id is in the rig's log")

        print("the switches are off, as they are by default")
        with Rig(folder, ollama, memory=False) as rig:
            check(rig.grant(pc_id) == 200, "also for a device that has the access")
            asked = len(Ollama.proposals)
            check(untouched(rig.say(pc, QUESTION)) and untouched(rig.say(pc, QUESTION)), "a question reaches the model as it was sent")
            rig.say(pc, FACT)
            time.sleep(2)
            check(len(Ollama.proposals) == asked, "nothing is proposed for memory")
            check(rig.ask("POST", LIST, {"cursor": ""}, pc)[0] == 404, "and there is no list to ask for")
    server.shutdown()
    print(f"\n===== personal memory journey: {passed} passed, {failed} failed =====")
    return failed


if __name__ == "__main__":
    sys.exit(1 if main() else 0)
