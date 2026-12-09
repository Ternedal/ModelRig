#!/usr/bin/env python3
"""#2111: the system release gate is QUALIFIED only when every PASS ref replays from bytes.

Run: python3 tests/workflow_release_evidence_replay.py
"""
from __future__ import annotations

import copy
import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "tests" / "support"))

import kaliv_system_release_gate as gate  # noqa: E402
import release_evidence_fixtures as fx  # noqa: E402
import release_evidence_replay as replay  # noqa: E402

passed = failed = 0


def check(cond: bool, name: str) -> None:
    global passed, failed
    if cond:
        passed += 1
        print(f"  PASS: {name}")
    else:
        failed += 1
        print(f"  FAIL: {name}")


def rejects(fn, fragment: str = "") -> bool:
    try:
        fn()
    except (replay.EvidenceReplayError, gate.SystemReleaseManifestError) as exc:
        return fragment in str(exc)
    return False


def manifest(refs: dict[str, str], scope: str = "v1", artifacts: dict[str, str] | None = None) -> dict:
    scope_gates = gate.RELEASE_SCOPE_GATES[scope]
    value = {
        "schema": gate.SCHEMA,
        "release_id": "kaliv-rc-test",
        "release_scope": scope,
        "repositories": [{"repository": r, "git_sha": s} for r, s in fx.PINS.items()],
        "gates": {
            g: ({"status": "PASS", "evidence_refs": [refs[g]]} if g in scope_gates else {"status": "PENDING", "evidence_refs": []})
            for g in gate.REQUIRED_GATES
        },
        "production_activation": False,
    }
    if artifacts is not None:
        value["evidence_artifacts"] = artifacts
    return value


print("== 1. canonical forms are the producers' own ==")
samples = [{"b": 1, "a": [True, None, "æøå", 1.5]}, {"x": {"z": "ü", "y": 0}}]
for name in ("kaliv_software_exact_green_qualifier", "kaliv_repository_authority_qualifier",
             "consciousness_live_lifecycle_qualifier", "kaliv_end_to_end_latency_qualifier",
             "kaliv_recovery_soak_qualification"):
    producer = fx._load(name)
    check(all(producer._canonical(s) == replay.canonical_ascii(s) for s in samples), f"{name}: canonical_ascii matches")
voice = fx._load("kaliv_voicerig_physical_qualifier")
check(all(voice._canonical(s) == replay.canonical_utf8(s) for s in samples), "voicerig: canonical_utf8 matches")

print("== 2. every V1 gate replays; body android too ==")
tmp = Path(tempfile.mkdtemp(prefix="kaliv-replay-"))
refs, paths = fx.write_v1_artifacts(tmp)
for g, rel in paths.items():
    try:
        replay.replay(g, refs[g], tmp / rel)
        check(True, f"{g} replays")
    except replay.EvidenceReplayError as exc:
        check(False, f"{g} replays ({exc})")
body = fx.bodyrig_android_live_body()
(tmp / "body.json").write_text(json.dumps(body))
check(not rejects(lambda: replay.replay("bodyrig_android_live_body", body["evidence_ref"], tmp / "body.json")),
      "bodyrig_android_live_body replays")

print("== 3. tampering fails closed ==")
for g, rel in paths.items():
    original = json.loads((tmp / rel).read_text(encoding="utf-8"))
    bad = copy.deepcopy(original)
    bad["tampered"] = True
    p = tmp / f"tampered-{rel}"
    p.write_text(json.dumps(bad))
    check(rejects(lambda g=g, p=p: replay.replay(g, refs[g], p)), f"{g}: one added field fails")
# a flag flipped together with a re-signed ref (consistent but not qualified)
v = fx.software_exact_green()
v["state"] = "BLOCKED"
(tmp / "blocked.json").write_text(json.dumps(v))
check(rejects(lambda: replay.replay("software_exact_green", v["release_evidence_ref"], tmp / "blocked.json"), "state"),
      "a non-QUALIFIED verdict fails on its state")
check(rejects(lambda: replay.replay("software_exact_green", refs["repository_authority"], tmp / paths["repository_authority"])),
      "an artifact swapped between gates fails")
check(rejects(lambda: replay.replay("software_exact_green", refs["software_exact_green"][:-1] + "0", tmp / paths["software_exact_green"]),
              "manifest ref"), "a manifest ref that differs from the artifact's fails")
check(rejects(lambda: replay.replay("bodyrig_photoreal_likeness", "x", tmp / paths["software_exact_green"]), "no replay rule"),
      "a gate without a rule cannot be replayed")
check(rejects(lambda: replay.replay("software_exact_green", refs["software_exact_green"], tmp / "missing.json"), "cannot be read"),
      "a missing artifact fails")
acc = fx.voicerig_acceptance()
acc["ok"] = False
(tmp / "voice-bad.json").write_text(json.dumps(acc))
check(rejects(lambda: replay.replay("voicerig_physical_acceptance", refs["voicerig_physical_acceptance"], tmp / "voice-bad.json"), "producer rejects"),
      "voicerig: the producer's own validation is rerun")

latency = (tmp / paths["end_to_end_latency"]).read_text(encoding="utf-8")
for label, bad_text in (("NaN", latency.replace('"end_to_end_ms": 30', '"end_to_end_ms": NaN')),
                        ("Infinity", latency.replace('"end_to_end_ms": 30', '"end_to_end_ms": Infinity')),
                        ("1e999", latency.replace('"end_to_end_ms": 30', '"end_to_end_ms": 1e999'))):
    p = tmp / f"latency-{label}.json"
    p.write_text(bad_text, encoding="utf-8")
    check(bad_text != latency and rejects(lambda p=p: replay.replay("end_to_end_latency", refs["end_to_end_latency"], p), "finite"),
          f"a non-finite value ({label}) is a replay failure, not a traceback")
p = tmp / "latency-NaN.json"
nan_manifest = manifest(refs, artifacts={**paths, "end_to_end_latency": p.name})
verdict = gate.evaluate_manifest(nan_manifest, tmp)
check(verdict.state == "BLOCKED" and any("finite" in f for f in verdict.replay_failures),
      "the gate turns a non-finite artifact into BLOCKED with replay_failures")
vis = fx.visionrig_physical_perception()
vis["visionrig"] = "not-a-mapping"
(tmp / "vis-bad.json").write_text(json.dumps(vis))
check(rejects(lambda: replay.replay("visionrig_physical_perception", refs["visionrig_physical_perception"], tmp / "vis-bad.json")),
      "a malformed nested block is a replay failure, not a traceback")

# P2.2: every rule checks the producer's exact schema, even with a re-signed (consistent) ref.
def resigned(build, gate_name, prefix, sha, schema_value):
    value = build()
    value.pop("release_evidence_ref", None)
    if schema_value is None:
        value.pop("schema", None)
    else:
        value["schema"] = schema_value
    value["release_evidence_ref"] = f"{prefix}:{sha}:" + __import__("hashlib").sha256(replay.canonical_ascii(value)).hexdigest()
    return value

producers = {
    "end_to_end_latency": (fx.end_to_end_latency, "kaliv-end-to-end-latency", fx.M),
    "consciousness_live_lifecycle": (fx.consciousness_live_lifecycle, "consciousness-live-lifecycle", fx.M),
    "recovery_soak": (fx.recovery_soak, "kaliv-recovery-soak", fx.M),
    "visionrig_physical_perception": (fx.visionrig_physical_perception, "visionrig-physical-perception", fx.V),
}
for g, (build, prefix, sha) in producers.items():
    for label, schema_value in (("missing", None), ("wrong", "kaliv-system/other/v1")):
        bad = resigned(build, g, prefix, sha, schema_value)
        p = tmp / f"schema-{label}-{g}.json"
        p.write_text(json.dumps(bad))
        check(rejects(lambda g=g, p=p, ref=bad["release_evidence_ref"]: replay.replay(g, ref, p), "schema"),
              f"{g}: {label} schema with a re-signed ref fails on the schema")
check(replay.RULES["end_to_end_latency"] is not None and
      fx._load("kaliv_end_to_end_latency_qualifier").VERDICT_SCHEMA == fx.end_to_end_latency()["schema"],
      "latency rule pins the producer's VERDICT_SCHEMA")

# P2.3: bounded read and parser failures are replay failures.
big = tmp / "big.json"
with big.open("wb") as h:
    h.write(b'{"a":"')
    h.write(b"x" * (replay.MAX_ARTIFACT_BYTES + 10))
    h.write(b'"}')
check(rejects(lambda: replay.replay("end_to_end_latency", refs["end_to_end_latency"], big), "too large"), "an oversized artifact fails as too large")
huge_int = tmp / "hugeint.json"
huge_int.write_text('{"n": ' + "9" * 5000 + "}")
check(rejects(lambda: replay.replay("end_to_end_latency", refs["end_to_end_latency"], huge_int), "finite UTF-8 JSON"),
      "an integer past the digit limit is a replay failure")
deep = tmp / "deep.json"
deep.write_text("[" * 100000 + "]" * 100000)
check(rejects(lambda: replay.replay("end_to_end_latency", refs["end_to_end_latency"], deep), "finite UTF-8 JSON"),
      "absurdly deep nesting is a replay failure")
bad_utf8 = tmp / "badutf8.json"
bad_utf8.write_bytes(b'{"a": "' + bytes([0xff, 0xfe]) + b'"}')
check(rejects(lambda: replay.replay("end_to_end_latency", refs["end_to_end_latency"], bad_utf8), "finite UTF-8 JSON"),
      "invalid UTF-8 is a replay failure")
import unittest.mock as _mock
calls = []
real_open = Path.open
def spy_open(self, *a, **k):
    handle = real_open(self, *a, **k)
    if self == big:
        real_read = handle.read
        def read(n=-1):
            calls.append(n)
            return real_read(n)
        handle.read = read
    return handle
with _mock.patch.object(Path, "open", spy_open):
    try:
        replay.replay("end_to_end_latency", refs["end_to_end_latency"], big)
    except replay.EvidenceReplayError:
        pass
check(calls == [replay.MAX_ARTIFACT_BYTES + 1], f"the read itself is bounded to the limit plus one byte (got {calls})")

print("== 4. the system gate ==")
fake = {g: r[:-64] + "a" * 64 for g, r in refs.items()}
verdict = gate.evaluate_manifest(manifest(fake))
check(verdict.state == "STRUCTURAL_ONLY" and verdict.release_ready is False and verdict.evidence_replayed is False,
      f"invented refs without artifacts: STRUCTURAL_ONLY, not release-ready (got {verdict.state})")
verdict = gate.evaluate_manifest(manifest(refs, artifacts=paths))
check(verdict.state == "STRUCTURAL_ONLY", "artifacts named but no directory given: STRUCTURAL_ONLY")
verdict = gate.evaluate_manifest(manifest(refs, artifacts=paths), tmp)
check(verdict.state == "QUALIFIED" and verdict.release_ready is True and verdict.evidence_replayed is True,
      f"real artifacts: QUALIFIED (got {verdict.state} {verdict.replay_failures})")
check(verdict.schema == "kaliv-system-release-verdict/v3", "verdict schema v3")
verdict = gate.evaluate_manifest(manifest(fake, artifacts=paths), tmp)
check(verdict.state == "BLOCKED" and not verdict.release_ready and len(verdict.replay_failures) == 7,
      f"invented refs with real artifacts: BLOCKED, all seven fail (got {verdict.state}, {len(verdict.replay_failures)})")
partial = dict(paths)
partial.pop("recovery_soak")
verdict = gate.evaluate_manifest(manifest(refs, artifacts=partial), tmp)
check(verdict.state == "BLOCKED" and any("recovery_soak: no evidence artifact" in f for f in verdict.replay_failures),
      "a PASS gate without an artifact: BLOCKED")
for bad in ("../x.json", "/etc/passwd", "C:/x.json", "a/../../x.json"):
    check(rejects(lambda bad=bad: gate.evaluate_manifest(manifest(refs, artifacts={**paths, "recovery_soak": bad}), tmp),
                  "inside the artifacts directory"), f"artifact path {bad!r} refused")
check(rejects(lambda: gate.evaluate_manifest(manifest(refs, artifacts={**paths, "nope": "x.json"}), tmp), "unknown gate"),
      "an artifact for an unknown gate is refused")
emb = manifest({**refs, "bodyrig_photoreal_likeness": "bodyrig-photoreal-likeness:" + fx.B + ":" + "a" * 64,
                "bodyrig_digital_twin_m6": "bodyrig-digital-twin-m6:" + fx.B + ":" + "a" * 64,
                "bodyrig_android_live_body": body["evidence_ref"]}, scope="embodied",
               artifacts={**paths, "bodyrig_android_live_body": "body.json",
                          "bodyrig_photoreal_likeness": "body.json", "bodyrig_digital_twin_m6": "body.json"})
verdict = gate.evaluate_manifest(emb, tmp)
check(verdict.state == "BLOCKED" and any("no replay rule" in f for f in verdict.replay_failures),
      "embodied: photoreal/M6 have no replay rule yet, so never QUALIFIED")

for label in ("NaN", "Infinity", "1e999"):
    m = manifest(refs, artifacts={**paths, "end_to_end_latency": f"latency-{label}.json"})
    v = gate.evaluate_manifest(m, tmp)
    check(v.state == "BLOCKED" and any("finite" in f for f in v.replay_failures), f"gate: {label} artifact -> BLOCKED")
    try:
        import kaliv_release_manifest_assembler as asm
        asm.assemble(release_id="kaliv-rc-test", release_scope="v1", modelrig_sha=fx.M, bodyrig_sha=fx.B,
                     visionrig_sha=fx.V, voicerig_sha=fx.VOICE, evidence_refs=refs,
                     evidence_artifacts={**paths, "end_to_end_latency": f"latency-{label}.json"}, artifacts_root=tmp)
        ok = False
    except asm.ReleaseManifestAssemblyError as exc:
        ok = "finite" in str(exc)
    check(ok, f"assembler: {label} artifact -> INVALID with the replay failure, no traceback")

print("== 5. CLI ==")
(tmp / "manifest.json").write_text(json.dumps(manifest(refs, artifacts=paths)))
check(gate.main([str(tmp / "manifest.json")]) == 0, "CLI replays from the manifest's directory by default -> exit 0")
other = Path(tempfile.mkdtemp())
check(gate.main([str(tmp / "manifest.json"), "--artifacts-dir", str(other)]) == 1, "CLI with an empty artifacts dir -> exit 1")

print("== 6. VoiceRig: Unicode canonicalisation, directly (#2532 follow-up) ==")
import subprocess  # noqa: E402
import io as _io  # noqa: E402
import contextlib as _ctx  # noqa: E402
import unicodedata as _ud  # noqa: E402

uni = fx.voicerig_acceptance()
uni["quality"]["note"] = "Dansk stemme: æøå ÆØÅ, \u201ccitat\u201d, emoji 🎙️ og ü."
uni_ref = fx.voicerig_ref(uni)
(tmp / "voice-uni.json").write_text(json.dumps(uni, ensure_ascii=False), encoding="utf-8")
try:
    replay.replay("voicerig_physical_acceptance", uni_ref, tmp / "voice-uni.json")
    ok = True
except replay.EvidenceReplayError:
    ok = False
check(ok, "voicerig: non-ASCII acceptance (æøå, quotes, emoji) replays to its exact ref")
check(replay.canonical_utf8(uni) != replay.canonical_ascii(uni),
      "voicerig: UTF-8 and ASCII canonical forms differ for non-ASCII input (the digest choice matters)")
check(b"\\u00e6" not in replay.canonical_utf8(uni) and "æ".encode() in replay.canonical_utf8(uni),
      "voicerig: canonical_utf8 writes the raw UTF-8 bytes, not \\u escapes")
(tmp / "voice-uni-escaped.json").write_text(json.dumps(uni, ensure_ascii=True), encoding="utf-8")
try:
    replay.replay("voicerig_physical_acceptance", uni_ref, tmp / "voice-uni-escaped.json")
    ok = True
except replay.EvidenceReplayError:
    ok = False
check(ok, "voicerig: the same acceptance stored with \\u escapes replays to the same ref (JSON value, not file bytes)")
nfd = copy.deepcopy(uni)
nfd["quality"]["note"] = _ud.normalize("NFD", "Dansk stemme med ü og å.")
nfc = copy.deepcopy(uni)
nfc["quality"]["note"] = _ud.normalize("NFC", "Dansk stemme med ü og å.")
check(fx.voicerig_ref(nfd) != fx.voicerig_ref(nfc),
      "voicerig: NFC and NFD spellings are different evidence -- no silent normalisation")
(tmp / "voice-nfd.json").write_text(json.dumps(nfd, ensure_ascii=False), encoding="utf-8")
check(rejects(lambda: replay.replay("voicerig_physical_acceptance", fx.voicerig_ref(nfc), tmp / "voice-nfd.json"),
              "not the replayed acceptance"),
      "voicerig: an NFD artifact never replays to an NFC ref")

print("== 7. CLI exit codes and output (#2532 follow-up) ==")


def run_cli(args):
    out = _io.StringIO()
    with _ctx.redirect_stdout(out):
        code = gate.main(args)
    return code, out.getvalue()


code, out = run_cli([str(tmp / "manifest.json")])
doc = json.loads(out)
check(code == 0 and doc.get("state") == "QUALIFIED" and doc.get("release_ready") is True,
      "CLI: all artifacts replay -> exit 0, QUALIFIED, release_ready true")
(tmp / "manifest-structural.json").write_text(json.dumps(manifest(refs)))
code, out = run_cli([str(tmp / "manifest-structural.json")])
doc = json.loads(out)
check(code == 1 and doc.get("state") == "STRUCTURAL_ONLY" and doc.get("release_ready") is False,
      "CLI: no evidence_artifacts -> exit 1, STRUCTURAL_ONLY, never release-ready")
bad_paths = dict(paths)
(tmp / "voice-bad2.json").write_text(json.dumps({**fx.voicerig_acceptance(), "ok": False}))
bad_paths["voicerig_physical_acceptance"] = "voice-bad2.json"
(tmp / "manifest-blocked.json").write_text(json.dumps(manifest(refs, artifacts=bad_paths)))
code, out = run_cli([str(tmp / "manifest-blocked.json")])
doc = json.loads(out)
fails = doc.get("replay_failures") or []
check(code == 1 and doc.get("state") == "BLOCKED" and doc.get("release_ready") is False,
      "CLI: a failed replay -> exit 1, BLOCKED, release_ready false")
check(len(fails) == 1 and fails[0].startswith("voicerig_physical_acceptance:")
      and "the producer rejects the acceptance input" in fails[0],
      "CLI: exactly the VoiceRig replay is named as the failure, with the producer's rejection")
(tmp / "manifest-broken.json").write_text("{not json")
code, out = run_cli([str(tmp / "manifest-broken.json")])
doc = json.loads(out)
check(code == 2 and doc.get("state") == "INVALID" and isinstance(doc.get("error"), str) and "Traceback" not in out,
      "CLI: an unreadable manifest -> exit 2, one INVALID JSON line, no traceback")
code, out = run_cli([str(tmp / "does-not-exist.json")])
check(code == 2 and json.loads(out).get("state") == "INVALID", "CLI: a missing manifest -> exit 2, INVALID")
proc = subprocess.run([sys.executable, str(ROOT / "scripts" / "kaliv_system_release_gate.py"),
                       str(tmp / "manifest-structural.json")], capture_output=True, text=True, timeout=120)
check(proc.returncode == 1 and json.loads(proc.stdout).get("state") == "STRUCTURAL_ONLY" and proc.stderr == "",
      "CLI as a process: exit 1 for STRUCTURAL_ONLY, JSON on stdout, nothing on stderr")

print(f"===== RELEASE EVIDENCE REPLAY: {passed} passed, {failed} failed =====")
sys.exit(1 if failed else 0)
