"""U4: a cloud model is told that it runs in the cloud, also when a person is chosen on the rig.

Reviews 6571155504 and 6571689978 on #2792. The phone corrected its own text, and the rig then
replaced it with the person's, which said that Kaliv runs at home. And a turn that the rig's own
model answered was taken up again in the cloud after an approval. The endpoints, the person registry
and the gate are the real ones, and the body that would leave the rig is read off the wire. What is
expected is written out here, not computed by what is tested.

    PYTHONPATH=worker python tests/worker_cloud_identity.py
"""
import json
import os
import re
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "tests"), str(ROOT / "tests" / "support"), str(ROOT / "worker")]
STORE = os.path.join(tempfile.mkdtemp(prefix="cloud_identity_"), "persons.json")
os.environ["KALIV_PERSONS_STORE"] = STORE

import httpx  # noqa: E402
import worker_tools_cloud_history_wire as wire  # noqa: E402  (its transport and its recorder)
from app.execution_identity import for_cloud  # noqa: E402
from app.person_registry import PersonRegistry  # noqa: E402
from person_store import take_the_text_away  # noqa: E402
from source_code import code_of  # noqa: E402

LINE = ("KØRSELSIDENTITET: Denne modelkørsel foregår via en cloud-model. "
        "Den foregår ikke på brugerens egen maskine; påstå ikke at den gør.")
HOME, NEUTRAL = ("Du er Kaliv, en personlig AI-assistent der kører på Anders' egen maskine.",
                 "Du er Kaliv, en personlig AI-assistent.")
DESKTOP_TOOLS = ("- Du er en lokal assistent med værktøjer (bl.a. læse riggens status og tilføje noter) "
                 "når de er slået til. Kald et værktøj når det giver mening.")
ANDROID_TOOLS = DESKTOP_TOOLS[:-1] + " — beskriv det ikke bare, og pral ikke med evner du ikke bruger."
ROUTE_TOOLS = "- Brug kun værktøjer, hvis den aktuelle kørselsvej eksplicit stiller dem til rådighed."

ROUTES = ("/tools/chat", "/tools/chat/stream")
CLOUD = {"cloud_base_url": wire.CLOUD, "model": "kimi-k2.6"}
APP, APP_IN_CLOUD = f"{HOME} CLIENT 4410\n{DESKTOP_TOOLS}", f"{LINE}\n\n{NEUTRAL} CLIENT 4410\n{ROUTE_TOOLS}"
LANGUAGE = "\n\nSvar som udgangspunkt på dansk, medmindre brugeren beder om andet."
passed = failed = 0


def check(cond, msg):
    global passed, failed
    passed, failed = passed + bool(cond), failed + (not cond)
    print(f"  {'PASS' if cond else 'FAIL'}: {msg}")


def choose_person(text):
    registry = PersonRegistry(STORE)
    pid = registry.create_person("Alva").person_id
    body, voice = registry.add_body_revision(pid, "unbound"), registry.add_voice_revision(pid, "unbound")
    mind = registry.add_personality_revision(pid, system_instructions=text, default_language="dansk")
    rev = registry.propose_person_revision(
        pid, body=body.id, voice=voice.id, personality=mind.id,
        review={k: True for k in ("body_voice", "voice_personality", "body_personality", "overall")}, reviewer="test")
    registry.activate(pid, rev.id)
    registry.select(pid)


named: list = []  # who the last answer said it was, and where it was answered


def told(client, route, **body):
    """What the model is told besides the rules about tools, which are the rig's and in English."""
    wire.sent.clear()
    resp = client.post(route, json={"message": wire.CURRENT, "model": "hermes3:8b", **body})
    _ = resp.content
    check(resp.status_code == 200 and len(wire.sent) == 1, f"one answered turn ({resp.status_code}, {len(wire.sent)})")
    answer = json.loads(resp.text.strip().splitlines()[-1])
    answer = answer.get("result", answer)
    named[:] = [(answer.get("origin"), answer["person"]["display_name"])] if "person" in answer else []
    messages = wire.sent[0]["body"]["messages"] if wire.sent else []
    check(messages[-1:] == [{"role": "user", "content": wire.CURRENT}], "the question itself is as it was written")
    return [m["content"] for m in messages if m["role"] == "system" and "Kaliv" in m["content"]]


def over_the_wire(client):
    for route in ROUTES:
        print(f"== {route}, nobody chosen")
        check(told(client, route, system=APP, **CLOUD) == [APP_IN_CLOUD], "an app that did not correct its text")
        check(told(client, route, system=APP_IN_CLOUD, **CLOUD) == [APP_IN_CLOUD], "an app that did")
        check(told(client, route, history=[{"role": "system", "content": APP}], **CLOUD) == [APP_IN_CLOUD],
              "an old app, with it first in the history")
        check(told(client, route, system=APP) == [APP], "the rig's own model is told what the app wrote")
        check(told(client, route, system=APP, cloud_key="k") == [APP], "a key without an address is the rig's own model")
    for what, hers, in_cloud in (
        ("a person who says she is at home", f"{HOME} PERSON 9127\n{ANDROID_TOOLS}", f"{LINE}\n\n{NEUTRAL} PERSON 9127\n{ROUTE_TOOLS}"),
        ("a person with the line further down", f"Du er Kaliv. PERSON 9127\n{LINE}\nVær kort.", f"{LINE}\n\nDu er Kaliv. PERSON 9127\n\nVær kort."),
    ):
        choose_person(hers)
        for route in ROUTES:
            print(f"== {route}, {what}")
            for sent_by in ({"system": APP_IN_CLOUD}, {}):
                check(told(client, route, **sent_by, **CLOUD) == [in_cloud + LANGUAGE], f"her text, and not the app's ({sorted(sent_by)})")
                check(named == [], f"but the cloud's answer is not signed with her name ({named})")
            for at_home in ({}, {"cloud_key": "k"}):
                check(told(client, route, system=APP, **at_home) == [hers + LANGUAGE], "the rig's own model is told her text as it is")
                check([n for _, n in named] == ["Alva"], f"and that answer is ({sorted(at_home)}, {named})")
    take_the_text_away(STORE)
    for route in ROUTES:
        print(f"== {route}, a person without a text")
        check(told(client, route, system=APP) == [APP] and named == [], f"the app's own, and nobody is named ({named})")
        check(told(client, route) == [] and named == [], "nor when the app sent none")


def proposes_a_note(request):
    """A model that asks for a note once, and answers when it has the result."""
    meta = wire._local_model_metadata(request)
    if meta is not None:
        return meta
    body = json.loads(request.content.decode("utf-8"))
    wire.sent.append({"url": str(request.url), "body": body})
    if any(m["role"] == "tool" for m in body["messages"]):
        return httpx.Response(200, json={"message": {"content": "Noteret."}, "done": True})
    call = {"function": {"name": "note_append", "arguments": {"text": "NOTE 5521"}}}
    return httpx.Response(200, json={"message": {"content": "", "tool_calls": [call]}, "done": True})


def an_approval_stays_where_the_turn_was(client):
    """The note's result says where it lies on the rig. Whoever was asked first gets it, nobody else."""
    for route in ROUTES:
        for what, start, at_home in (
            ("a key without an address", {"cloud_key": "k", "model": "hermes3:8b"}, True),
            ("neither", {"model": "hermes3:8b"}, True),
            ("the cloud", {**CLOUD, "cloud_key": "k"}, False),
        ):
            print(f"== {route}, approved with the cloud's address and key; the turn began with {what}")
            wire.sent.clear()
            resp = client.post(route, json={"message": "skriv en note", "system": APP, **start})
            card = resp.json() if route == "/tools/chat" else json.loads(resp.text.strip().splitlines()[-1])["result"]
            check(card.get("status") == "confirmation_required", f"it waits for an approval ({card.get('status')})")
            check(card.get("origin") == ("local" if at_home else "cloud"), f"and says who asked ({card.get('origin')})")
            done = client.post("/tools/confirm/chat", json={
                "confirmation_id": card.get("confirmation_id"), "decision": "approve",
                "cloud_base_url": wire.CLOUD, "cloud_key": "k"})
            check(done.status_code == 200 and done.json().get("status") == "executed", f"the note is written ({done.status_code})")
            away = [r["url"].startswith(wire.CLOUD) for r in wire.sent]
            check(away == [not at_home] * 2, f"both calls go to the same place ({away})")


def by_itself():
    print("== the rule")
    check(for_cloud(HOME) == f"{LINE}\n\n{NEUTRAL}", "the first sentence alone")
    for before in (LINE, LINE + "\n\n", f"{LINE} {LINE}\n"):
        check(for_cloud(before + HOME) == f"{LINE}\n\n{NEUTRAL}", "behind the line that is put in front")
    check(for_cloud(f"Vær sjov.\n{LINE}\nOg kort.") == f"{LINE}\n\nVær sjov.\n\nOg kort.", "the line further down is moved to the top")
    for claim in (ANDROID_TOOLS, DESKTOP_TOOLS):
        check(for_cloud(claim) == f"{LINE}\n\n{ROUTE_TOOLS}", "both apps' line about tools")
    own = "SVAR SOM EN PIRAT.  Min  egen maskine er en skude."
    check(for_cloud(own) == f"{LINE}\n\n{own}", "the user's own words are left alone")
    check(for_cloud("") == LINE, "nothing written")


def the_same_words():
    """The three copies: constants of adjoining literals, so the literals joined are the text."""
    print("== the same words in the apps")
    for name, path in (("Android", "android/app/src/main/java/dk/ternedal/modelrig/logic/KalivPersona.kt"),
                       ("desktop", "desktop/composeApp/src/main/kotlin/dk/ternedal/modelrig/desktop/net/ChatRouter.kt")):
        text = re.sub(r'"\s*\+\s*"', "", code_of(ROOT / path))
        for words in (LINE, HOME, NEUTRAL, ANDROID_TOOLS, DESKTOP_TOOLS, ROUTE_TOOLS):
            check(f'"{words}"' in text, f"{name}: {words[:48]}")


if __name__ == "__main__":
    by_itself()
    the_same_words()
    client = wire.TestClient(wire.MAIN.app)
    wire.oc.httpx.AsyncClient = lambda *a, **k: wire.real_client(*a, **{**k, "transport": httpx.MockTransport(proposes_a_note)})
    try:
        an_approval_stays_where_the_turn_was(client)
        wire.oc.httpx.AsyncClient = wire.client_factory
        over_the_wire(client)
    finally:
        wire.oc.httpx.AsyncClient = wire.real_client
    print(f"cloud identity: {passed} passed, {failed} failed")
    sys.exit(1 if failed or not passed else 0)
