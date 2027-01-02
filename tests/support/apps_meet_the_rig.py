#!/usr/bin/env python3
"""The apps' own code against the real backend and worker, led through the journeys of U1 and U2.

Elsewhere the apps are tested against stand-in servers, and the rig with a script for a client, so what
the two sides believe about each other is never tried. Here each app's code runs in its own JVM, without
a screen, as a test that does what it is told (TheAppMeetsTheRigTest in each app) and says what it would
show. Only Ollama is a stand-in. Nothing here is a person, a phone, a home net or a real model: that is
the rig day's.

Run, with the backend at $MODELRIG_BIN:
    python3 tests/support/apps_meet_the_rig.py NAME=COMMAND NAME=COMMAND
where NAME is pc or phone, and COMMAND runs that app's test and nothing else. Two are needed; the same
app may be given twice.
"""
import json
import os
import shlex
import socket
import subprocess
import sys
import threading
import time
from http.server import ThreadingHTTPServer
from pathlib import Path

TESTS = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(TESTS), str(TESTS.parent / "scripts")]
import backend_personal_memory_journey as rigs  # noqa: E402  its Rig, its Ollama and its check
from personal_memory_trial import clean_up, new_folder  # noqa: E402

check, wait_for = rigs.check, rigs.wait_for
FACT, CORRECTED = "Husk, at mit testprojekt hedder Solsikke", "Husk, at mit testprojekt hedder Kornblomst"
QUESTION = "Hvad hedder mit testprojekt?"


class App:
    """One app's code, in the JVM that its own build started for it."""

    def __init__(self, kind, command):
        self.kind = kind
        with socket.create_server(("127.0.0.1", 0)) as door:
            door.settimeout(900)  # it is built first
            self.process = subprocess.Popen(shlex.split(command), env={
                **os.environ, "KALIV_MEETS_THE_RIG": f"127.0.0.1:{door.getsockname()[1]}"})
            threading.Thread(target=self._give_up, args=(door,), daemon=True).start()
            self.line = door.accept()[0]
        self.line.settimeout(120)
        self.talk = self.line.makefile("rw", encoding="utf-8", newline="\n")
        came = json.loads(self.talk.readline())
        assert came == kind, f"{came} came, and not {kind}"

    def _give_up(self, door):
        """A build that fails never knocks."""
        if self.process.wait() != 0:
            door.close()

    def do(self, what, **more):
        self.talk.write(json.dumps({"do": what, **more}, ensure_ascii=False) + "\n")
        self.talk.flush()
        return json.loads(self.talk.readline())

    def texts(self, shown, ref):
        return [text for _, text in shown.get(ref, [])]

    def end(self):
        self.talk.close()
        self.line.close()
        return self.process.wait(300)


def journey(one, two, folder, ollama):
    with rigs.Rig(folder, ollama) as rig:
        for app, name in ((one, "den første"), (two, "den anden")):
            url = f"http://127.0.0.1:{rig.port}"
            if app.kind == "phone":  # with the code that the trial shows, as on the day
                paired = app.do("pair", url=url, code=rig.pairing_code(), name=name)
                app.ident = paired.get("device")
                check(app.ident, "the phone is paired with the code", paired)
            else:  # it has no field for a code, and a rig with an admin key refuses its button (#2275, 8308631895)
                token, app.ident = rig.pair(name)
                app.do("take token", token=token)
                app.do("meet", url=url)

        print("without access")
        refused = one.do("ask", text="Skriv ordet Ingen")
        check("failed" in refused or refused.get("said") == "Okay.", "a turn without access is answered or refused, and not lost in silence", refused)
        check(one.do("memories") == {"no": "NO_GRANT"}, "and the app says that it may not see the memories")
        for app in (one, two):
            assert rig.grant(app.ident, what="conversations") == 200 and rig.grant(app.ident) == 200

        print("a conversation begun on one and gone on with on the other")
        begun = one.do("ask", text="Skriv et digt om en rød cykel")
        ref = begun.get("ref")
        check(begun.get("said") == "Okay." and ref, "the first one asks and is answered", begun)
        there = two.do("sync")
        check(there.get(ref) == [["user", "Skriv et digt om en rød cykel"], ["assistant", "Okay."]], "the other one has it after a sync, once", there)
        on = two.do("ask", ref=ref, text="Gør det kortere")
        check(on.get("said") == "Okay." and "rød cykel" in rigs.Ollama.turns[-1], "it goes on there, and the model is sent what came before", on)
        both = [one.do("sync").get(ref), two.do("sync").get(ref)]
        check(both[0] == both[1] and [text for _, text in both[0] or []] == ["Skriv et digt om en rød cykel", "Okay.", "Gør det kortere", "Okay."],
              "both show the same four, in the same order", both)
        check(one.do("sync") == one.do("sync"), "one more sync changes nothing")

        print("remembered on one, used on the other")
        one.do("ask", text=FACT)
        check(wait_for(lambda: two.do("memories") == [FACT]), "the other one shows it", two.do("memories"))
        two.do("ask", text=QUESTION)
        check("Solsikke" in rigs.Ollama.turns[-1], "and its question reaches the model with it")

    print("the rig and both apps are restarted")
    with rigs.Rig(folder, ollama) as rig:
        for app in (one, two):
            app.do("meet", url=f"http://127.0.0.1:{rig.port}")
        kept = one.do("restart").get(ref)
        check(len(kept or []) == 4, "the app still has the conversation", kept)
        two.do("ask", ref=ref, text="Skriv ordet Havn")
        got = one.do("sync").get(ref) or []
        check([text for _, text in got][4:] == ["Skriv ordet Havn", "Okay."] and len(got) == 6, "what is said afterwards comes over, once", got)

        print("corrected on one, forgotten on the other")
        check(one.do("memories") == [FACT] and one.do("correct", value=FACT, to=CORRECTED) == {"said": CORRECTED}, "the first one corrects it")
        check(two.do("forget", value=FACT) == {"no": "CHANGED"}, "the other one cannot forget the version it saw before")
        check(two.do("memories") == [CORRECTED] and two.do("forget", value=CORRECTED) == {"said": "forgotten"}, "it can when it has read it again")
        check(one.do("memories") == [], "and it is gone on the first one")
        one.do("ask", text=QUESTION)
        check("Kornblomst" not in rigs.Ollama.turns[-1] and "Solsikke" not in rigs.Ollama.turns[-1], "and for the model")

        print("removed on one")
        check(one.do("remove", ref=ref) == {"on_the_rig_too": True}, "the first one removes it, and the rig too")
        check(ref not in two.do("sync"), "it goes from the other one")
        check(ref not in one.do("sync") and ref not in one.do("restart"), "and does not come back on the first")

        print("access taken back")
        last = two.do("ask", text="Skriv ordet Bøje")["ref"]
        assert rig.grant(one.ident, give=False, what="conversations") == 200 and rig.grant(one.ident, give=False) == 200
        check(last not in one.do("sync"), "what is written afterwards does not reach the one without access")
        check(one.do("memories") == {"no": "NO_GRANT"}, "nor do the memories")
        check(last in two.do("sync"), "the other one is as it was")

    print("the rig is off")
    off = two.do("ask", text="Skriv ordet Fyrtårn")
    check("failed" in off, "a turn says that it was not answered", off)
    check(two.do("memories") == {"no": "UNREACHABLE"}, "and so do the memories")


def main():
    asked = [one.split("=", 1) for one in sys.argv[1:]]
    if len(asked) != 2 or any(len(one) != 2 or one[0] not in ("pc", "phone") for one in asked):
        sys.exit(__doc__)
    server = ThreadingHTTPServer(("127.0.0.1", 0), rigs.Ollama)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    folder, apps = new_folder(), []
    began = time.monotonic()
    try:
        apps += [App(kind, command) for kind, command in asked]
        print(f"both are there after {time.monotonic() - began:.0f} s", flush=True)
        journey(*apps, folder, f"http://127.0.0.1:{server.server_port}")
    finally:
        ends = [app.end() for app in apps]
        clean_up(folder)
    check(ends == [0, 0], "both apps' tests ended well", ends)
    print(f"\n===== THE APPS MEET THE RIG ({' and '.join(kind for kind, _ in asked)}): {rigs.passed} passed, {rigs.failed} failed =====")
    return 1 if rigs.failed else 0


if __name__ == "__main__":
    sys.exit(main())
