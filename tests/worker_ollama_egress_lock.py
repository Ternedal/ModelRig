"""#2554: Kaliv's inference admission for the Ollama egress lock (decision F option A).

With KALIV_OLLAMA_EGRESS_LOCK=required, nothing -- not the conversation, not even the
model name for the local-model proof -- is sent to Ollama unless a fresh, protected
attestation from the SYSTEM watchdog says the firewall barrier is verified for the
endpoint Kaliv uses. The requests that would leave the worker are recorded (httpx
MockTransport); statuses alone are not the evidence.

Run: PYTHONPATH=worker python3 tests/worker_ollama_egress_lock.py
"""
from __future__ import annotations

import asyncio
import json
import sys
from datetime import datetime, timedelta, timezone

import httpx

from app import credential_acl as CA
from app import ollama_client as oc
from app import ollama_egress_lock as EL

FAILS = PASSES = 0


def check(cond: bool, label: str) -> None:
    global FAILS, PASSES
    PASSES += bool(cond)
    FAILS += not cond
    print(("  ok   " if cond else "  FAIL ") + label)


NOW = datetime(2026, 12, 10, 12, 0, 0, tzinfo=timezone.utc)
URL = "http://127.0.0.1:11434"
PID, BORN, FP = 4242, 133_700_000_000_000_000, ("ab" * 32, 3)
INSTALL = "/opt/ollama"  # POSIX paths here; the Windows contract runs the real probes
IMAGES = {PID: INSTALL + "/ollama.exe", 5: INSTALL + "/ollama app.exe"}


def doc(**over) -> bytes:
    base = {"schema": EL.SCHEMA, "locked": True, "state": "locked",
            "checked_at": (NOW - timedelta(seconds=30)).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "endpoint": URL, "port": 11434,
            "daemon": {"pid": PID, "created": BORN, "path": INSTALL + "/ollama.exe"},
            "installation": {"dir": INSTALL, "fingerprint": FP[0], "count": FP[1]},
            "covered": [INSTALL + "/ollama.exe", INSTALL + "/ollama app.exe", INSTALL + "/lib/runner.exe"]}
    base.update(over)
    return json.dumps({k: v for k, v in base.items() if v is not ...}).encode()


LIVE = {"listeners": lambda port: [(PID, "127.0.0.1")], "created": lambda pid: BORN, "fingerprint": lambda d: FP,
        "processes": lambda: [(PID, 5, "ollama.exe"), (5, 1, "ollama app.exe"), (1, 0, "explorer.exe")],
        "image": lambda pid: IMAGES.get(pid)}


def judge(raw, url=URL, **probes):
    return EL.assess(raw, url, NOW, **{**LIVE, **probes})


print("\n-- assess: what admits and what refuses")
check(judge(doc()) is None, "a fresh locked attestation for Kaliv's endpoint, the same live daemon and installation: admits")
check(judge(b"\xef\xbb\xbf" + doc()) is None, "a UTF-8 BOM (Windows PowerShell 5.1) is accepted")
REFUSE = {
    "no attestation": None,
    "idle: verified while no daemon ran (P1.10)": doc(state="locked-idle"),
    "not locked": doc(locked=False, state="not-locked"),
    "locked as a string": doc(locked="true"),
    "missing state": doc(state=...),
    "old schema v1": doc(schema="kaliv-ollama-egress-attestation/v1"),
    "stale (watchdog stopped)": doc(checked_at=(NOW - timedelta(seconds=EL.MAX_AGE_SECONDS + 1)).strftime("%Y-%m-%dT%H:%M:%SZ")),
    "dated in the future": doc(checked_at=(NOW + timedelta(seconds=EL.MAX_FUTURE_SECONDS + 1)).strftime("%Y-%m-%dT%H:%M:%SZ")),
    "time without Z": doc(checked_at="2026-12-10T11:59:30"),
    "time not ISO": doc(checked_at="yesterdayZ"),
    "other endpoint": doc(endpoint="http://127.0.0.1:11435"),
    "endpoint missing": doc(endpoint=...),
    "no daemon identity": doc(daemon=...),
    "daemon pid as bool": doc(daemon={"pid": True, "created": BORN}),
    "no installation identity": doc(installation=...),
    "duplicate key": doc()[:-1] + b',"locked":true}',
    "not JSON": b"locked",
    "a list": b"[]",
    "deeply nested JSON (P2.6)": b'{"a":' * 10_000 + b"1" + b"}" * 10_000,
    "too large": b" " * (EL.MAX_BYTES + 1),
}
for label, raw in REFUSE.items():
    try:
        verdict = judge(raw)
    except Exception as exc:  # must never raise
        verdict = None
        check(False, f"refuses without raising: {label} ({type(exc).__name__})")
        continue
    check(verdict is not None, f"refuses: {label}")
print("  (live binding, P1.10)")
check(judge(doc(), listeners=lambda port: []) is not None, "no process listens on the port now -> refused")
check(judge(doc(), listeners=lambda port: [(PID, "127.0.0.1"), (999, "::1")]) is not None, "a second process listens on the port -> refused")
check(judge(doc(), listeners=lambda port: [(999, "127.0.0.1")]) is not None, "a foreign process holds the port -> refused")
check(judge(doc(), listeners=lambda port: [(PID, "127.0.0.1"), (PID, "::1")]) is None, "the daemon on 127.0.0.1 and ::1: admitted")
check(judge(doc(), listeners=lambda port: [(PID, "::1")]) is not None,
      "the daemon on ::1 only: refused (Kaliv's canonical endpoint is IPv4 127.0.0.1)")
for wildcard in ("0.0.0.0", "::", "192.168.1.10"):
    check(judge(doc(), listeners=lambda port, w=wildcard: [(PID, w)]) is not None,
          f"the daemon listening on {wildcard} (not loopback only, P1.11) -> refused")
check(judge(doc(), listeners=lambda port: [(PID, "127.0.0.1"), (999, "::")]) is not None,
      "a foreign IPv6/dual-stack wildcard listener on the port -> refused")
print("  (processes outside the installation, P1.11)")
outside = {**IMAGES, 77: "/home/u/other/ollama.exe", 88: "/tmp/evil.exe", 6: "/usr/bin/chrome"}
check(judge(doc(), processes=lambda: LIVE["processes"]() + [(77, 1, "ollama.exe")], image=outside.get) is not None,
      "another ollama.exe running from outside the installation -> refused")
check(judge(doc(), processes=lambda: LIVE["processes"]() + [(88, PID, "evil.exe")], image=outside.get) is not None,
      "a child of the daemon running from outside the installation -> refused")
check(judge(doc(), processes=lambda: LIVE["processes"]() + [(89, 88, "x.exe"), (88, PID, "runner.exe")],
            image=lambda p: {**outside, 88: INSTALL + "/lib/runner.exe", 89: "/tmp/x.exe"}.get(p)) is not None,
      "a grandchild of the daemon outside the installation -> refused")
check(judge(doc(), processes=lambda: LIVE["processes"]() + [(88, PID, "runner.exe")],
            image=lambda p: {**outside, 88: INSTALL + "/lib/runner.exe"}.get(p)) is None,
      "a runner inside the installation that the rules cover -> admitted")
check(judge(doc(), processes=lambda: LIVE["processes"]() + [(90, PID, "runner.bin")],
            image=lambda p: {**outside, 90: INSTALL + "/lib/runner.bin"}.get(p)) is not None,
      "a child INSIDE the installation whose image no rule covers (not .exe) -> refused (P1.14)")
check(judge(doc(), processes=lambda: LIVE["processes"]() + [(91, PID, "new.exe")],
            image=lambda p: {**outside, 91: INSTALL + "/new.exe"}.get(p)) is not None,
      "a new image inside the installation, not in the attested coverage -> refused")
check(judge(doc(), image=lambda p: {PID: INSTALL.upper() + "/OLLAMA.EXE", 5: IMAGES[5]}.get(p)) is None,
      "path case does not matter (NTFS is case-insensitive)")
check(judge(doc(covered=[])) is not None and judge(doc(covered=...)) is not None,
      "an attestation without a covered list -> refused")
check(judge(doc(), processes=lambda: LIVE["processes"]() + [(6, 5, "chrome.exe")], image=outside.get) is None,
      "a browser opened by the tray app (not the daemon) does not refuse")
print("  (measured on the rig 10/12: conhost.exe under the daemon, msedgewebview2.exe under the tray app)")
CONHOST = "/windows/system32/conhost.exe"
rig = {**IMAGES, 30: CONHOST, 31: "/edge/msedgewebview2.exe", 32: "/edge/msedgewebview2.exe"}
print("  (a dead parent's number given to the daemon, CI 24/12)")
STRANGERS = {700: "/windows/services.exe", 701: "/windows/svchost.exe", 702: INSTALL + "/runner.bin", 703: "/elsewhere/new.exe"}
image_of = lambda p: STRANGERS.get(p) or IMAGES.get(p)
made = lambda n: (n, n * 1000)
OLD = {p: made(n) for p, n in {PID: 100, 5: 90, 1: 20, 700: 7, 701: 8, 702: 150, 703: 160}.items()}


def inherited(*more, generations=OLD, then=None, **probes):
    """Two older processes under the daemon's number; the generations before and after the second list."""
    asked = []

    def generation(p):
        asked.append(p)
        return (generations if asked.count(p) == 1 else (then or generations)).get(p)

    return judge(doc(), processes=lambda: LIVE["processes"]() + [(700, PID, "services.exe"), (701, 700, "svchost.exe"), *more],
                 image=probes.pop("image", image_of), generation=generation, **probes)


check(inherited() is None, "processes shown to be older than the daemon -> admitted")
check(judge(doc(), processes=lambda: LIVE["processes"]() + [(700, PID, "services.exe")], image=image_of) is not None,
      "without generations -> refused, as before")
for label, change in {"one that is newer than the daemon": {700: made(101)}, "one without a generation": {700: None},
                      "a daemon without a generation": {PID: None}}.items():
    check(inherited(generations={**OLD, **change}) is not None, f"{label} -> refused")
check(inherited(then={**OLD, 700: made(170)}) is not None, "a number that changed hands during the look -> refused")
check(inherited(then={**OLD, PID: made(171)}) is not None, "a daemon number that changed hands during the look -> refused")
check(inherited((703, PID, "new.exe")) is not None, "a real foreign child beside them -> still refused")
check(inherited((702, PID, "runner.bin")) is not None, "an uncovered runner beside them -> still refused")
check(inherited((702, PID, "runner.bin"), generations={**OLD, 702: None}, image=lambda p: None if p == 702 else image_of(p)) is not None,
      "a child whose image and generation cannot be read -> still refused")
check(inherited((704, 1, "ollama-x.exe"), generations={**OLD, 704: made(2)}, image=lambda p: image_of(p) or "/elsewhere/ollama-x.exe") is not None,
      "an old ollama* process outside the installation -> still refused")
for turn, when in ((1, "before the second list"), (2, "after it")):
    births = iter([BORN] * turn + [BORN + 1] * 3)
    check("replaced" in (inherited(created=lambda p: next(births)) or ""), f"a daemon replaced {when} -> refused")
    prints = iter([FP] * turn + [("cd" * 32, 4)] * 3)
    check("installation changed" in (inherited(fingerprint=lambda d: next(prints)) or ""), f"an installation changed {when} -> refused")
    ports = iter([[(PID, "127.0.0.1")]] * turn + [[(PID, "127.0.0.1"), (PID, "0.0.0.0")]] * 3)
    check("not on loopback only" in (inherited(listeners=lambda port: next(ports)) or ""), f"a daemon that opens beyond loopback {when} -> refused")


def broken(p):
    raise OSError("probe")


check(judge(doc(), processes=lambda: LIVE["processes"]() + [(700, PID, "services.exe")], image=image_of, generation=broken) is not None,
      "a generation probe that raises -> refused")
check(judge(doc(), generation=broken) is None, "and it is not asked when nothing would be refused")
grown = iter([LIVE["processes"]() + [(700, PID, "services.exe")], LIVE["processes"]() + [(700, PID, "services.exe"), (703, PID, "new.exe")]])
check(judge(doc(), processes=lambda: next(grown), image=image_of, generation=OLD.get) is not None,
      "a foreign child that starts during the look -> refused")
rig_table = lambda: LIVE["processes"]() + [(30, PID, "conhost.exe"), (31, 5, "msedgewebview2.exe"), (32, 31, "msedgewebview2.exe")]
check(judge(doc(), processes=rig_table, image=rig.get, console_host_path=CONHOST) is None,
      "the rig's real tree (daemon + its console host, tray + WebView2) is admitted")
check(judge(doc(), processes=rig_table, image=rig.get) is not None,
      "without the system console-host path, conhost.exe is not exempt (fail closed)")
check(judge(doc(), processes=lambda: LIVE["processes"]() + [(33, PID, "conhost.exe")],
            image=lambda p: {**IMAGES, 33: "/tmp/conhost.exe"}.get(p), console_host_path=CONHOST) is not None,
      "a 'conhost.exe' that is not the system one is not exempt")
check(judge(doc(), processes=lambda: LIVE["processes"]() + [(34, 1, "ollama-conhost.exe")],
            image=lambda p: {**IMAGES, 34: CONHOST}.get(p), console_host_path=CONHOST) is not None,
      "the exemption covers only the daemon's own descendants, never an ollama*-named process")
check(judge(doc(), processes=lambda: LIVE["processes"]() + [(35, PID, "ollama-conhost.exe")],
            image=lambda p: {**IMAGES, 35: CONHOST}.get(p), console_host_path=CONHOST) is not None,
      "P2.11: an ollama*-named process DIRECTLY under the daemon is not exempt, even at the system path")
check(judge(doc(), processes=lambda: LIVE["processes"]() + [(30, PID, "conhost.exe"), (36, 30, "evil.exe")],
            image=lambda p: {**IMAGES, 30: CONHOST, 36: "/tmp/evil.exe"}.get(p), console_host_path=CONHOST) is not None,
      "P2.11: an uncovered descendant of the exempt console host is still refused")
check(judge(doc(), image=lambda p: None) is not None, "an unreadable process image -> refused")
check(judge(doc(), processes=lambda: (_ for _ in ()).throw(OSError("snapshot"))) is not None, "a failing process snapshot -> refused")
check(judge(doc(), created=lambda pid: BORN + 1) is not None, "same PID, different creation time (restart / PID reuse) -> refused")
check(judge(doc(), created=lambda pid: None) is not None, "the attested daemon is gone -> refused")
check(judge(doc(), fingerprint=lambda d: ("cd" * 32, 3)) is not None, "an executable changed since the attestation -> refused")
check(judge(doc(), fingerprint=lambda d: (FP[0], 4)) is not None, "a new executable since the attestation -> refused")
check(judge(doc(), fingerprint=lambda d: (_ for _ in ()).throw(ValueError("reparse"))) is not None, "a probe that raises -> refused")
check(EL.assess(doc(), URL, NOW) is not None, "no live probes (non-Windows) -> refused")
print("  (endpoint canonicalisation, P1.9 / P2.5)")
from pathlib import Path as _P  # noqa: E402
for case in json.loads((_P(__file__).resolve().parent / "fixtures" / "ollama_endpoint_cases.json").read_text()):
    check(EL.canonical_endpoint(case["url"]) == case["canonical"],
          f"canonical_endpoint({case['url']!r}) == {case['canonical']!r} (shared with Go)")
for url in ("http://10.0.0.5:11434", "http://localhost:11434", "http://127.0.0.1:011434"):
    check(judge(doc(), url=url) is not None, f"Kaliv endpoint {url} is not coverable -> refused")

print("\n-- installation fingerprint (same algorithm as the script; equality is proven on Windows)")
import os as _os, tempfile as _tf  # noqa: E401
d = _tf.mkdtemp()
_os.makedirs(_os.path.join(d, "lib", "ollama"))
for rel in ("ollama.exe", _os.path.join("lib", "ollama", "Runner.EXE"), _os.path.join("lib", "ollama", "x.dll")):
    with open(_os.path.join(d, rel), "wb") as f:
        f.write(b"x" * 10)
fp1 = EL.installation_fingerprint(d)
check(fp1[1] == 2, "counts only executables, case-insensitively (.EXE included, .dll not)")
check(EL.installation_fingerprint(d) == fp1, "stable")
try:
    EL.installation_fingerprint(_os.path.join(d, "missing"))
    check(False, "a missing installation refuses (os.walk errors are not ignored)")
except OSError:
    check(True, "a missing installation refuses (os.walk errors are not ignored)")
_os.symlink(d, d + "-link")
try:
    EL.installation_fingerprint(d + "-link")
    check(False, "an installation path that is itself a link refuses")
except ValueError:
    check(True, "an installation path that is itself a link refuses")
with open(_os.path.join(d, "lib", "ollama", "new.exe"), "wb") as f:
    f.write(b"y")
check(EL.installation_fingerprint(d) != fp1, "a new executable changes it")
_os.symlink(d, _os.path.join(d, "loop"))
try:
    EL.installation_fingerprint(d)
    check(False, "a link inside the installation refuses")
except ValueError:
    check(True, "a link inside the installation refuses")

print("\n-- the attestation ACL: Kaliv itself must not be able to write its admission")
USER = "S-1-5-21-1-2-3-1001"
R = CA.FILE_READ_DATA | 0x8 | CA.FILE_EXECUTE | CA.FILE_READ_ATTRIBUTES | CA.READ_CONTROL | CA.SYNCHRONIZE
ALLOW, DENY = CA.ACCESS_ALLOWED_ACE_TYPE, CA.ACCESS_DENIED_ACE_TYPE
ok_dacl = [CA.Ace(ALLOW, 0, 0x1F01FF, CA.SYSTEM_SID), CA.Ace(ALLOW, 0, 0x1F01FF, CA.ADMINISTRATORS_SID),
           CA.Ace(ALLOW, 0, R, "S-1-5-32-545")]
check(EL.evaluate_attestation_acl(CA.SYSTEM_SID, ok_dacl, USER)[0], "SYSTEM-owned, Users read-only: accepted")
check(EL.evaluate_attestation_acl(CA.ADMINISTRATORS_SID, ok_dacl, USER)[0], "Administrators-owned: accepted")
check(not EL.evaluate_attestation_acl(USER, ok_dacl, USER)[0], "owned by the process user: refused (it could write its own admission)")
check(not EL.evaluate_attestation_acl(CA.SYSTEM_SID, ok_dacl + [CA.Ace(ALLOW, 0, CA.FILE_WRITE_DATA, USER)], USER)[0],
      "the process user may write: refused")
check(not EL.evaluate_attestation_acl(CA.SYSTEM_SID, ok_dacl + [CA.Ace(ALLOW, 0, CA.DELETE, "S-1-5-32-545")], USER)[0],
      "Users may delete (replace): refused")
check(not EL.evaluate_attestation_acl(CA.SYSTEM_SID, ok_dacl + [CA.Ace(ALLOW, 0, CA.WRITE_DAC, "S-1-1-0")], USER)[0],
      "Everyone may re-permission: refused")
check(not EL.evaluate_attestation_acl(CA.SYSTEM_SID, None, USER)[0], "NULL DACL: refused")
check(not EL.evaluate_attestation_acl("not-a-sid", ok_dacl, USER)[0], "unknown owner: refused")
check(not EL.evaluate_attestation_acl(CA.SYSTEM_SID, [CA.Ace(7, 0, R, USER)], USER)[0], "unknown ACE type: refused")
check(EL.evaluate_attestation_acl(CA.SYSTEM_SID, ok_dacl + [CA.Ace(DENY, 0, 0x1F01FF, USER)], USER)[0],
      "a deny ACE does not make it unacceptable")

print("\n-- mode")
for value, want in (("", "off"), ("off", "off"), ("OFF", "off"), ("required", "required"), (" Required ", "required"),
                    ("yes", "invalid"), ("1", "invalid"), ("true", "invalid")):
    EL.os.environ[EL.MODE_ENV] = value
    check(EL.mode() == want, f"{EL.MODE_ENV}={value!r} -> {want}")
real_marker = EL.read_marker
for state in (("installed", r"C:\ProgramData\Kaliv\ollama-egress-lock\attestation.json"), ("error", None)):
    EL.read_marker = lambda s=state: s
    for value in ("", "off", "OFF"):
        EL.os.environ[EL.MODE_ENV] = value
        check(EL.mode() == "required", f"marker {state[0]} + {EL.MODE_ENV}={value!r} -> required (P1.13: no per-process off)")
    EL.os.environ[EL.PATH_ENV] = "/somewhere/else/attestation.json"
    check(EL.attestation_path() != "/somewhere/else/attestation.json",
          f"marker {state[0]}: the path override cannot redirect an installed lock")
print("  (P1.15: an unreadable marker refuses unconditionally, never a fallback path)")
EL.read_marker = lambda: ("error", None)
check(EL.attestation_path() is None, "marker error -> no attestation path at all (no default fallback)")
reads = {"n": 0}
real_read_attestation, real_assess = EL.read_attestation, EL.assess
EL.read_attestation = lambda path: (_ for _ in ()).throw(AssertionError("must not read any attestation"))
EL.assess = lambda *a, **k: None  # even an attestation that WOULD pass must not be consulted
for value in ("", "off", "required"):
    EL.os.environ[EL.MODE_ENV] = value
    v = EL.admission(URL)
    check(v["admitted"] is False and v["mode"] == "required" and "cannot be read" in v["reason"],
          f"marker error + env {value!r}: refused before any attestation is read ({v['reason']})")


def counting_marker():
    reads["n"] += 1
    return ("installed", "/x/attestation.json") if reads["n"] == 1 else ("error", None)


EL.read_marker = counting_marker
EL.read_attestation = lambda path: None
EL.os.environ[EL.MODE_ENV] = "required"
v = EL.admission(URL)
check(reads["n"] == 1, f"admission reads the marker exactly once (one snapshot for mode and path): {reads['n']}")
EL.read_attestation, EL.assess = real_read_attestation, real_assess
EL.read_marker = lambda: ("installed", r"C:\ProgramData\Kaliv\ollama-egress-lock\attestation.json")
check(EL.attestation_path() == r"C:\ProgramData\Kaliv\ollama-egress-lock\attestation.json", "an installed marker decides the path")
EL.read_marker = lambda: ("absent", None)
EL.os.environ[EL.MODE_ENV] = "off"
check(EL.mode() == "off" and EL.attestation_path() == "/somewhere/else/attestation.json",
      "no marker: env off is off, and the override applies (tests, dev)")
EL.os.environ[EL.MODE_ENV] = "yes"
EL.read_marker = lambda: ("installed", "x")
check(EL.mode() == "invalid", "marker installed + an unknown value -> still invalid (refuses)")
EL.read_marker = real_marker
EL.os.environ.pop(EL.PATH_ENV, None)
if sys.platform != "win32":
    check(EL.read_marker() == ("absent", None), "off Windows there is no marker")
EL.os.environ[EL.MODE_ENV] = "yes"
check(EL.admission(URL)["admitted"] is False, "an unknown mode refuses (fail closed), it is not 'off'")
if sys.platform != "win32":
    EL.os.environ[EL.MODE_ENV] = "required"
    check(EL.admission(URL)["admitted"] is False, "required off Windows: nothing to verify -> refused")
EL.os.environ[EL.MODE_ENV] = "required"
v = EL.admission(URL, backend_endpoint="http://127.0.0.1:9999")
check(v["admitted"] is False and "different" in v["reason"] and v["endpoint"] == URL,
      "the backend on another endpoint than the worker -> refused, and the answer names the worker's endpoint")
EL.os.environ[EL.MODE_ENV] = "off"
check(EL.admission(URL, backend_endpoint="http://127.0.0.1:9999")["admitted"] is True, "off: nothing is enforced, as before")

print("\n-- the worker sends NOTHING to Ollama when not admitted (recorded requests)")
sent: list[httpx.Request] = []


def handler(request: httpx.Request) -> httpx.Response:
    sent.append(request)
    if request.url.path == "/api/tags":
        return httpx.Response(200, json={"models": [{"name": "qwen3:8b", "size": 1, "details": {"format": "gguf"}}]})
    if request.url.path == "/api/show":
        return httpx.Response(200, json={"details": {"format": "gguf"}, "modelfile": "FROM x"})
    if request.url.path in ("/api/embed", "/api/embeddings"):
        body = json.loads(request.content)
        n = len(body["input"]) if isinstance(body.get("input"), list) else 1
        return httpx.Response(200, json={"embeddings": [[0.1]] * n, "embedding": [0.1]})
    if json.loads(request.content).get("stream"):
        return httpx.Response(200, content=b'{"message":{"content":"hej"},"done":true}\n')
    return httpx.Response(200, json={"message": {"content": "hej"}, "done": True})


real_client = oc.httpx.AsyncClient
oc.httpx.AsyncClient = lambda *a, **k: real_client(*a, **{**k, "transport": httpx.MockTransport(handler)})
HISTORY = [{"role": "user", "content": "SECRET-HISTORY"}]


async def stream(model):
    return [x async for x in oc.chat_stream(HISTORY, model=model)]


CALLS = {
    "chat": lambda m: oc.chat(HISTORY, model=m),
    "chat_tools": lambda m: oc.chat_tools(HISTORY, [], model=m),
    "chat_stream": stream,
    "embed": lambda m: oc.embed("SECRET-HISTORY doc", model=m),
    "embed_many": lambda m: oc.embed_many(["SECRET-HISTORY a"], model=m),
}


def run(fn) -> str | None:
    sent.clear()
    try:
        asyncio.run(fn("qwen3:8b"))
        return None
    except oc.EgressLockUnverifiedError as e:
        return e.code


verdict = {"admitted": {"admitted": True, "mode": "required", "reason": "ok", "endpoint": URL}}
EL_admission = EL.admission
EL.admission = lambda url, now=None, backend_endpoint=None: verdict["admitted"]
for name, fn in CALLS.items():
    verdict["admitted"] = {"admitted": True, "mode": "required", "reason": "ok", "endpoint": URL}
    check(run(fn) is None and any(r.url.path.startswith("/api/") for r in sent), f"{name}: admitted -> reaches Ollama (control)")
    verdict["admitted"] = {"admitted": False, "mode": "required", "reason": "attestation is stale", "endpoint": URL}
    code = run(fn)
    check(code == EL.UNVERIFIED and sent == [], f"{name}: not admitted -> {code}, and NO request at all (not even the proof)")
EL.admission = EL_admission

print("\n-- media prompt translation (P1.16): the translator asks the same admission, and sends nothing when refused")
from app import media_prompt_translation as MPT  # noqa: E402

calls: list[str] = []


class _Reply:
    def __init__(self, body: bytes):
        self.body = body

    def read(self, n=-1):
        return self.body

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def recording_opener(request, timeout=None):
    calls.append(request.full_url)
    if request.full_url.endswith("/api/tags"):
        return _Reply(json.dumps({"models": [{"name": "qwen3:8b", "size": 5, "details": {"format": "gguf"}}]}).encode())
    if request.full_url.endswith("/api/show"):
        return _Reply(json.dumps({"details": {"format": "gguf"}, "modelfile": "FROM x"}).encode())
    return _Reply(json.dumps({"response": "a red cat"}).encode())


translator = MPT.PromptTranslator(model="qwen3:8b", opener=recording_opener)
real_admission = EL.admission
for verdict, label in ((False, "not admitted"), (True, "admitted")):
    EL.admission = lambda url, now=None, backend_endpoint=None, v=verdict: {
        "admitted": v, "mode": "required", "reason": "r", "endpoint": URL}
    calls.clear()
    out, outcome = translator.rewrite("en rød kat", max_chars=500)
    if verdict:
        check(outcome == "translated" and out == "a red cat" and len(calls) == 3,
              f"translator {label}: tags, show, generate are sent (control) ({outcome}, {len(calls)} calls)")
    else:
        check(out == "en rød kat" and outcome == "fallback:egress_lock_unverified" and calls == [],
              f"translator {label}: the ORIGINAL prompt is rendered and NO request at all is sent ({outcome}, {calls})")
seen = {}
EL.admission = lambda url, now=None, backend_endpoint=None: seen.setdefault("url", url) and {
    "admitted": False, "mode": "required", "reason": "r", "endpoint": None}
MPT.PromptTranslator(url="http://127.0.0.1:12345", model="qwen3:8b", opener=recording_opener).rewrite("x", max_chars=9)
check(seen.get("url") == "http://127.0.0.1:12345", "the admission is asked for the translator's OWN endpoint")
EL.admission = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom"))
calls.clear()
out, outcome = translator.rewrite("en rød kat", max_chars=500)
check(out == "en rød kat" and outcome == "fallback:egress_lock_unverified" and calls == [],
      "an admission that raises refuses (fail closed for egress, fail open for the prompt)")
EL.admission = real_admission
EL.os.environ[EL.MODE_ENV] = "required"
calls.clear()
out, outcome = translator.rewrite("en rød kat", max_chars=500)
check(outcome == "fallback:egress_lock_unverified" and calls == [],
      "end to end with the real admission, required and no attestation: no request")
EL.os.environ.pop(EL.MODE_ENV, None)

print("\n-- P1.17: the private-cloud override cannot reach the local daemon past the lock")
real_getaddrinfo = oc.socket.getaddrinfo
oc.socket.getaddrinfo = lambda host, *a, **k: (
    [(2, 1, 6, "", ("34.120.1.1", 443))] if host == "ollama.com" else real_getaddrinfo(host, *a, **k))
CLOUD_CALLS = {
    "chat_tools": lambda base: oc.chat_tools(HISTORY, [], model="gpt-oss:120b", base_url=base, api_key="k"),
    "chat_stream": lambda base: _collect(oc.chat_stream(HISTORY, model="gpt-oss:120b", base_url=base, api_key="k")),
}


async def _collect(gen):
    return [x async for x in gen]


def cloud(fn, base) -> str:
    sent.clear()
    try:
        asyncio.run(fn(base))
        return "sent"
    except oc.OllamaError as exc:
        return f"refused:{type(exc).__name__}"


for mode_value, override in (("required", "1"), ("off", "1"), ("required", "0")):
    EL.os.environ[EL.MODE_ENV] = mode_value
    EL.os.environ["KALIV_CLOUD_ALLOW_PRIVATE"] = override
    for name, fn in CLOUD_CALLS.items():
        local = cloud(fn, "http://127.0.0.1:11434")
        if mode_value == "required":
            check(local.startswith("refused") and sent == [],
                  f"{name}: lock required, override={override}, cloud url = the local daemon -> refused, NO request ({local})")
        else:
            check(local == "sent" and sent and sent[0].url.host == "127.0.0.1",
                  f"{name}: lock off + override -> the old behaviour is unchanged (control) ({local})")
        public = cloud(fn, "https://ollama.com")
        check(public == "sent" and sent and sent[0].url.host == "ollama.com",
              f"{name}: lock {mode_value}, override={override}: legitimate public cloud still works ({public})")
# P2 from review 6289239103: the two remaining combinations, and the message.
EL.os.environ["KALIV_CLOUD_ALLOW_PRIVATE"] = "1"
EL.os.environ[EL.MODE_ENV] = "yes"  # invalid
for name, fn in CLOUD_CALLS.items():
    local = cloud(fn, "http://127.0.0.1:11434")
    check(local.startswith("refused") and sent == [], f"{name}: INVALID mode + override + local daemon -> refused, no request ({local})")
real_marker = EL.read_marker
EL.read_marker = lambda: ("installed", r"C:\\ProgramData\\Kaliv\\ollama-egress-lock\\attestation.json")
EL.os.environ[EL.MODE_ENV] = "off"
for name, fn in CLOUD_CALLS.items():
    local = cloud(fn, "http://127.0.0.1:11434")
    check(local.startswith("refused") and sent == [],
          f"{name}: HKLM marker installed + env off + override + local daemon -> refused, no request ({local})")
EL.read_marker = real_marker
EL.os.environ[EL.MODE_ENV] = "required"
try:
    oc._validate_cloud_url("http://127.0.0.1:11434")
    check(False, "the refusal message names the condition")
except oc.OllamaError as exc:
    check("only while the Ollama egress lock is off" in str(exc), f"the refusal message says the override needs the lock off ({exc})")
# Review 6292744548 (non-blocking): the override must not open a private LAN address either,
# not only loopback. Every refusing configuration is checked against a LAN literal too.
# Review 6294733739 (non-blocking): every private class, not one example -- RFC 1918
# 10/8, 172.16/12 and 192.168/16, link-local, CGNAT, and IPv6 ULA and link-local.
LANS = {
    "http://10.0.0.5:11434": "10.0.0.5",
    "http://172.16.4.2:11434": "172.16.4.2",
    "http://192.168.1.20:11434": "192.168.1.20",
    "http://169.254.10.10:11434": "169.254.10.10",
    "http://100.64.0.7:11434": "100.64.0.7",
    "http://[fd00::5]:11434": "fd00::5",
    "http://[fe80::5]:11434": "fe80::5",
    # IPv4-mapped IPv6 (#2567 review): classified as the IPv4 address inside.
    "http://[::ffff:100.64.0.7]:11434": "::ffff:100.64.0.7",
    "http://[::ffff:192.168.1.20]:11434": "::ffff:192.168.1.20",
    "http://[::ffff:127.0.0.1]:11434": "::ffff:127.0.0.1",
}
lan_cases = (("required", None, "required"), ("yes", None, "INVALID mode"),
             ("off", ("installed", r"C:\\ProgramData\\Kaliv\\ollama-egress-lock\\attestation.json"),
              "HKLM marker installed + env off"))
for mode_value, marker, label in lan_cases:
    EL.os.environ[EL.MODE_ENV] = mode_value
    if marker:
        EL.read_marker = lambda m=marker: m
    for url in LANS:
        for name, fn in CLOUD_CALLS.items():
            lan = cloud(fn, url)
            check(lan.startswith("refused") and sent == [],
                  f"{name}: {label} + override + {url} -> refused, no request ({lan})")
    EL.read_marker = real_marker
EL.os.environ[EL.MODE_ENV] = "off"
for url, host in LANS.items():
    for name, fn in CLOUD_CALLS.items():
        lan = cloud(fn, url)
        check(lan == "sent" and sent and sent[0].url.host == host,
              f"{name}: lock off + override + {url} -> the old behaviour is unchanged (control) ({lan})")
# Positive controls for the non-global rule (#2567 review): public addresses, including
# a public IPv4 mapped into IPv6, still go through with the lock REQUIRED.
EL.os.environ[EL.MODE_ENV] = "required"
for url, host in {"http://8.8.8.8:11434": "8.8.8.8", "http://[::ffff:8.8.8.8]:11434": "::ffff:8.8.8.8",
                  "http://[2606:4700::1111]:11434": "2606:4700::1111"}.items():
    for name, fn in CLOUD_CALLS.items():
        pub = cloud(fn, url)
        check(pub == "sent" and sent and sent[0].url.host == host,
              f"{name}: lock required, a PUBLIC address {url} is not refused by the non-global rule ({pub})")
for raw, refused in (("100.64.0.7", True), ("::ffff:100.64.0.7", True), ("::ffff:192.168.1.20", True),
                     ("::ffff:127.0.0.1", True), ("::ffff:8.8.8.8", False), ("2606:4700::1111", False)):
    real_gai = oc.socket.getaddrinfo
    fam = oc.socket.AF_INET6 if ":" in raw else oc.socket.AF_INET
    oc.socket.getaddrinfo = lambda *a, _r=raw, _f=fam, **k: [(_f, 1, 6, "", (_r, 443))]
    try:
        oc._validate_cloud_url("https://cloud.example")
        got = False
    except oc.OllamaError:
        got = True
    finally:
        oc.socket.getaddrinfo = real_gai
    check(got == refused, f"a resolver answering {raw} for a NAME is {'refused' if refused else 'allowed'} ({got})")
# Older Python patch releases classify every ::ffff:0:0/96 address as private and
# non-global. Simulate that classification: with the normalisation the verdicts do not
# change, so the rig's Python and CI's cannot disagree (#2567 review).
import ipaddress as _ipa  # noqa: E402
_mapped = _ipa.ip_network("::ffff:0:0/96")
_saved = (_ipa.IPv6Address.is_private, _ipa.IPv6Address.is_global)
_ipa.IPv6Address.is_private = property(lambda self: self in _mapped or _saved[0].fget(self))
_ipa.IPv6Address.is_global = property(lambda self: False if self in _mapped else _saved[1].fget(self))
try:
    for raw, refused in (("::ffff:8.8.8.8", False), ("::ffff:100.64.0.7", True), ("::ffff:127.0.0.1", True)):
        real_gai = oc.socket.getaddrinfo
        oc.socket.getaddrinfo = lambda *a, _r=raw, **k: [(oc.socket.AF_INET6, 1, 6, "", (_r, 443))]
        try:
            oc._validate_cloud_url("https://cloud.example")
            got = False
        except oc.OllamaError:
            got = True
        finally:
            oc.socket.getaddrinfo = real_gai
        check(got == refused, f"with the OLD mapped-address classification, {raw} is still "
                              f"{'refused' if refused else 'allowed'} ({got})")
finally:
    _ipa.IPv6Address.is_private, _ipa.IPv6Address.is_global = _saved
oc.socket.getaddrinfo = real_getaddrinfo
EL.os.environ.pop("KALIV_CLOUD_ALLOW_PRIVATE", None)
EL.os.environ.pop(EL.MODE_ENV, None)

print("\n-- the admission endpoint the backend asks")
from app import main_impl  # noqa: E402

EL.os.environ[EL.MODE_ENV] = "off"
out = main_impl.ollama_egress_admission()
check(out["schema"] == "kaliv-ollama-egress-admission/v2" and out["admitted"] is True and out["mode"] == "off"
      and out["endpoint"] == EL.canonical_endpoint(main_impl.oc.OLLAMA_URL), f"off -> admitted, names its endpoint ({out})")
EL.os.environ[EL.MODE_ENV] = "required"
out = main_impl.ollama_egress_admission(backend_endpoint="http://127.0.0.1:1")
check(out["admitted"] is False, "required + a backend endpoint that is not the worker's -> not admitted")
EL.os.environ[EL.MODE_ENV] = "invalid-value"
out = main_impl.ollama_egress_admission()
check(out["admitted"] is False and out["mode"] == "invalid", "an invalid mode -> not admitted")
EL.os.environ.pop(EL.MODE_ENV, None)

print("\n-- the frozen worker (what a release ships) is held to the same real-Windows contract")
from pathlib import Path  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parent))
from support.source_code import code_of  # noqa: E402

# Read as CODE: a commented-out step or check must not satisfy these.
_root = Path(__file__).resolve().parents[1]
_ci = code_of(_root / ".github" / "workflows" / "ci.yml")
_job = _ci.split("\n  windows-worker-package:\n", 1)[-1].split("\n  browser-use-runtime-contract:\n", 1)[0]
_step = _job.split("- name: Frozen worker enforces the Ollama egress lock admission", 1)[-1].split("\n      - name:", 1)[0]
check(_step != _job
      and "KALIV_FROZEN_WORKER_EXE = (Resolve-Path dist/modelrig-worker-windows-x64.exe).Path" in _step
      and "python tests/support/windows_ollama_egress_lock_contract.py" in _step
      and "if ($LASTEXITCODE -ne 0) { throw" in _step and "continue-on-error" not in _step
      and "if: steps.scope.outputs.relevant == 'true'" in _step,
      "ci.yml: the worker-package job runs the Windows contract against the frozen exe, and a failure fails the job")
check("--scope tests/support/windows_ollama_egress_lock_contract.py" in _job,
      "ci.yml: a PR that changes only the contract still runs it against the frozen exe")
check("--scope tests/support/egress_lease_quiesce.py" in _job,
      "ci.yml: a PR that changes only the contract's lease-quiesce helper still runs the contract")
check("--scope tests/support/process_tree.py" in _job,
      "ci.yml: a PR that changes only the contract's process-tree helper still runs the contract")
_contract = code_of(_root / "tests" / "support" / "windows_ollama_egress_lock_contract.py")
check('frozen_state["checks"] == FROZEN_CHECKS' in _contract and "FROZEN_CHECKS = 6" in _contract
      and _contract.count("frozen_check(") == 7  # the definition and six call sites
      and 'if not k.upper().startswith(("KALIV_", "MODELRIG_"' in _contract,
      "the contract cannot pass vacuously with the exe set, and starts it with no lock configuration of its own")

print(f"\n===== OLLAMA EGRESS ADMISSION: {PASSES} passed, {FAILS} failed =====")
sys.exit(1 if FAILS else 0)
