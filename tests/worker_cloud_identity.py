"""U4: a cloud model is told that it runs in the cloud, also when a person is chosen on the rig.

Review 6571155504 on #2792: the phone corrected its own text, and the rig then replaced it with the
person's, which said that Kaliv runs at home. Both tool endpoints run unmodified with a real person
registry, and the body that would leave the rig is read off the wire.

    PYTHONPATH=worker python tests/worker_cloud_identity.py
"""
import os
import re
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "tests"), str(ROOT / "tests" / "support"), str(ROOT / "worker")]
STORE = os.path.join(tempfile.mkdtemp(prefix="cloud_identity_"), "persons.json")
os.environ["KALIV_PERSONS_STORE"] = STORE

import worker_tools_cloud_history_wire as wire  # noqa: E402  (its transport and its recorder)
from app.execution_identity import CLAIMS, CLOUD_IDENTITY, CLOUD_TOOLS, for_cloud  # noqa: E402
from app.person_registry import PersonRegistry  # noqa: E402
from source_code import code_of  # noqa: E402

HOME = CLAIMS[0][0]
ANDROID_TOOLS, DESKTOP_TOOLS = CLAIMS[1][0], CLAIMS[2][0]
CLOUD = {"cloud_base_url": wire.CLOUD, "model": "kimi-k2.6"}
passed = failed = 0


def check(cond, msg):
    global passed, failed
    passed, failed = passed + bool(cond), failed + (not cond)
    print(f"  {'PASS' if cond else 'FAIL'}: {msg}")


def choose_person():
    registry = PersonRegistry(STORE)
    pid = registry.create_person("Alva").person_id
    body, voice = registry.add_body_revision(pid, "unbound"), registry.add_voice_revision(pid, "unbound")
    mind = registry.add_personality_revision(
        pid, system_instructions=f"{HOME} PERSON 9127\n{ANDROID_TOOLS}", default_language="dansk")
    rev = registry.propose_person_revision(
        pid, body=body.id, voice=voice.id, personality=mind.id,
        review={k: True for k in ("body_voice", "voice_personality", "body_personality", "overall")}, reviewer="test")
    registry.activate(pid, rev.id)
    registry.select(pid)


def system_lines(client, route, **body):
    wire.sent.clear()
    resp = client.post(route, json={"message": wire.CURRENT, "model": "hermes3:8b", **body})
    _ = resp.content
    check(resp.status_code == 200 and len(wire.sent) == 1, f"one answered turn ({resp.status_code}, {len(wire.sent)})")
    messages = wire.sent[0]["body"]["messages"] if wire.sent else []
    check(messages[-1:] == [{"role": "user", "content": wire.CURRENT}], "the question itself is as it was written")
    return [m["content"] for m in messages if m["role"] == "system"]


def says_cloud(lines, mark, what):
    text = "\n".join(lines)
    check(text.count(CLOUD_IDENTITY) == 1 and mark in text and "egen maskine." not in text and "lokal assistent" not in text,
          f"{what}: the cloud, once, and not at home")


def over_the_wire():
    wire.oc.httpx.AsyncClient = wire.client_factory
    routes = ("/tools/chat", "/tools/chat/stream")
    mine = f"{HOME} CLIENT 4410\n{DESKTOP_TOOLS}"
    try:
        client = wire.TestClient(wire.MAIN.app)
        for route in routes:
            print(f"== {route}, nobody chosen")
            says_cloud(system_lines(client, route, system=mine, **CLOUD), "CLIENT 4410", "an app that did not correct it")
            says_cloud(system_lines(client, route, system=for_cloud(mine), **CLOUD), "CLIENT 4410", "an app that did")
            says_cloud(system_lines(client, route, history=[{"role": "system", "content": mine}], **CLOUD),
                       "CLIENT 4410", "an old app, with it first in the history")
            check(mine in system_lines(client, route, system=mine), "the rig's own model is told what the app wrote")
            check(mine in system_lines(client, route, system=mine, cloud_key="k"),
                  "a key without an address is answered on the rig, and is not told otherwise")
        choose_person()
        for route in routes:
            print(f"== {route}, a person chosen on the rig")
            for sent_by in ({"system": for_cloud(mine)}, {}):
                lines = system_lines(client, route, **sent_by, **CLOUD)
                says_cloud(lines, "PERSON 9127", f"her text ({sorted(sent_by)})")
                check(not any("CLIENT 4410" in line for line in lines), "and she still comes before the app's")
            local = "\n".join(system_lines(client, route, system=mine))
            check(HOME in local and "PERSON 9127" in local and CLOUD_IDENTITY not in local, "the rig's own model is told her text as it is")
    finally:
        wire.oc.httpx.AsyncClient = wire.real_client


def by_itself():
    print("== the rule")
    check(for_cloud(HOME) == f"{CLOUD_IDENTITY}\n\nDu er Kaliv, en personlig AI-assistent.", "the first sentence alone")
    for before in (CLOUD_IDENTITY, CLOUD_IDENTITY + "\n\n", f"{CLOUD_IDENTITY} {CLOUD_IDENTITY}\n"):
        check(for_cloud(before + HOME) == for_cloud(HOME), "behind the line that is put in front")
    for claim in (ANDROID_TOOLS, DESKTOP_TOOLS):
        check(for_cloud(claim) == f"{CLOUD_IDENTITY}\n\n{CLOUD_TOOLS}", "both apps' line about tools")
    own = "Svar som en pirat.  Min  egen maskine er en skude."
    check(for_cloud(own) == f"{CLOUD_IDENTITY}\n\n{own}", "the user's own words are left alone")
    check(for_cloud(for_cloud(HOME + own)) == for_cloud(HOME + own), "twice is as once")


def the_same_words():
    """The three copies: constants of adjoining literals, so the literals joined are the text."""
    print("== the same words in the apps")
    def joined(path):
        return re.sub(r'"\s*\+\s*"', "", code_of(ROOT / path))
    android = joined("android/app/src/main/java/dk/ternedal/modelrig/logic/KalivPersona.kt")
    desktop = joined("desktop/composeApp/src/main/kotlin/dk/ternedal/modelrig/desktop/net/ChatRouter.kt")
    for name, text, tools in (("Android", android, ANDROID_TOOLS), ("desktop", desktop, DESKTOP_TOOLS)):
        for words in (CLOUD_IDENTITY, CLOUD_TOOLS, HOME, tools, CLAIMS[0][1]):
            check(f'"{words}"' in text, f"{name}: {words[:48]}")


if __name__ == "__main__":
    by_itself()
    the_same_words()
    over_the_wire()
    print(f"cloud identity: {passed} passed, {failed} failed")
    sys.exit(1 if failed or not passed else 0)
