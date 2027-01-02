"""U4: Kaliv is the same Kaliv when she is spoken to.

A typed turn carries the instructions that make the model Kaliv; a spoken one carried none, so the
bare model answered aloud. Here the phone's own endpoints run unmodified, and the body that reaches
the local model is read off the wire. Only ASR and TTS are stubbed.

    PYTHONPATH=worker python tests/worker_voice_persona.py
"""
import json
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "support"))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "worker"))
STORE = os.path.join(tempfile.mkdtemp(prefix="voice_persona_"), "persons.json")
os.environ["KALIV_PERSONS_STORE"] = STORE

import worker_voice_cloud_history_wire as wire  # noqa: E402  (its stubs and its recorder)
from person_store import ThenChoose, choose_person, take_the_text_away  # noqa: E402

TYPED = "Du er Kaliv. Svar kort. PERSONA 4410"
WORDS = {"role": "user", "content": wire.TRANSCRIPT}
passed = failed = 0


def check(cond, msg):
    global passed, failed
    passed, failed = passed + bool(cond), failed + (not cond)
    print(f"  {'PASS' if cond else 'FAIL'}: {msg}")


said: list = []  # who the last answer said it was


def messages(client, route, **extra):
    wire.sent.clear()
    resp = wire._post(client, route, **extra)
    check(resp.status_code == 200 and len(wire.sent) == 1, f"one answered turn ({resp.status_code}, {len(wire.sent)})")
    lines = [json.loads(line) for line in resp.text.splitlines() if line.strip()]
    said[:] = [(line.get("type"), line["person"]["display_name"], line["person"]["person_revision"]) for line in lines if "person" in line]
    return wire.sent[0]["body"]["messages"] if wire.sent else []


def spoken_words(client):
    """U5-V8b: each piece says what its sound says, beside the sentence the chat shows."""
    print("== the words that are heard")
    voiced = []
    real, synth = wire.oc.chat_stream, wire.vp.voice_tts.synthesize_to_wav

    async def marked_up(*_args, **_kwargs):
        for said in ("Se **[vejret](https://dmi.dk)** nu. ", "Og *så* sol."):
            yield json.dumps({"message": {"content": said}, "done": False}).encode()

    def voice(text, wav):
        voiced.append(text)
        return synth(text, wav)

    wire.oc.chat_stream, wire.vp.voice_tts.synthesize_to_wav = marked_up, voice
    try:
        lines = [json.loads(line) for line in wire._post(client, "/voice/converse/stream").content.splitlines() if line.strip()]
    finally:
        wire.oc.chat_stream, wire.vp.voice_tts.synthesize_to_wav = real, synth
    pieces = [line for line in lines if line.get("type") == "chunk"]
    check([p["text"] for p in pieces] == ["Se **[vejret](https://dmi.dk)** nu.", "Og *så* sol."], "the sentence as it was written")
    check([p.get("spoken") for p in pieces] == voiced == ["Se vejret nu.", "Og så sol."], f"and as it was said ({voiced})")


def run():
    restore = wire._install()
    try:
        client = wire.TestClient(wire.MAIN.app)
        routes = ("/voice/converse/upload", "/voice/converse/stream")
        for route in routes:
            print(f"== {route}")
            got = messages(client, route, system=TYPED)
            check(got[:1] == [{"role": "system", "content": TYPED}], "the client's instructions come first")
            check([m["role"] for m in got] == ["system", "user", "assistant", "user"] and got[-1] == WORDS,
                  "then the earlier turns, then the spoken words")
            check(sum(m["role"] == "system" for m in got) == 1, "a system line in the history gives no second one")
            for older in ({}, {"system": None}, {"system": "  "}):
                got = messages(client, route, **older)
                check(all(m["role"] != "system" for m in got), f"an older app is answered as before ({older})")
                check(said == [], "nobody is chosen, and nobody is named")
        choose_person(STORE, "Alva", "Du er Alva. PERSON 9127")
        for route in routes:
            print(f"== {route}, with a person chosen on the rig")
            for sent_by in ({"system": TYPED}, {}):
                got = messages(client, route, **sent_by)
                system = [m["content"] for m in got if m["role"] == "system"]
                check(len(system) == 1 and "PERSON 9127" in system[0] and "PERSONA 4410" not in system[0],
                      f"she answers, as in the typed chat ({sorted(sent_by)})")
                check(said == [("done" if route.endswith("stream") else None, "Alva", "person-r0001")], f"and the answer says so ({said})")
            got = messages(client, route, system=TYPED, llm_base_url=wire.CLOUD, llm_api_key="test-only-key")
            check(got == [WORDS], "and a cloud answer still gets the spoken words alone")
            check(said == [], "nor is it said to be hers")
        for route in routes:
            print(f"== {route}, another is chosen while the model is asked")
            choose_person(STORE, "Alva", "Du er Alva. PERSON 9127")
            recorder, wire.sent = wire.sent, ThenChoose(lambda: choose_person(STORE, "Freja", "Du er Freja."))
            try:
                got = messages(client, route, system=TYPED)
            finally:
                wire.sent = recorder
            check("PERSON 9127" in got[0]["content"] and [name for _, name, _ in said] == ["Alva"],
                  f"the one whose text the model got is the one who is named ({said})")
        take_the_text_away(STORE)
        for route in routes:
            print(f"== {route}, a person without a text")
            for sent_by, system in (({"system": TYPED}, [TYPED]), ({}, [])):
                got = messages(client, route, **sent_by)
                check([m["content"] for m in got if m["role"] == "system"] == system and said == [],
                      f"as if nobody were chosen, and not signed with her name ({sorted(sent_by)}, {said})")
        spoken_words(client)
    finally:
        restore()


if __name__ == "__main__":
    run()
    print(f"voice persona: {passed} passed, {failed} failed")
    sys.exit(1 if failed or not passed else 0)
