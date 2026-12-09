# V1 release evidence trust boundary (operator note)

This note documents the existing release gate; it does **not** qualify or authorize a release.

## Structural versus authoritative validation

`scripts/kaliv_system_release_gate.py` validates the release manifest envelope, gate statuses, pinned SHAs and reference syntax. A syntactically valid evidence reference does **not** establish that the underlying physical test was executed or that the referenced bytes were independently verified. In particular, `QUALIFIED` from structural validation alone must never be interpreted as production authorization.

## Required operator checks before any promotion

1. Record the exact clean checkout commit SHA of ModelRig, BodyRig, VisionRig and VoiceRig and compare each to the approved freeze.
2. For each required gate, retrieve the actual producer artifact from its authoritative source, preserve its bytes, compute SHA-256 independently and check the recorded digest against the actual artifact.
3. Re-run the relevant producer validator against those artifacts and exact source revisions. Do not replace unavailable evidence with synthetic test fixtures, manually invented PASS flags or plausible-looking hashes.
4. Independently verify required physical and human approvals, including operator identity and time, and retain the review trail.
5. Treat missing, stale, untrusted, unverifiable or revision-mismatched evidence as PENDING or FAIL. Never infer PASS from GitHub CI alone.
6. Confirm the release version, signed update/rollback plan and explicit human release approval before creating any tag or activating production.

## Merge and release qualification boundary

The temporary freeze on merging ModelRig changes was lifted on 2026-10-20 after the v2.0.18 test. This does **not** constitute approval for any new release, tag or production activation. Any new release candidate must be re-qualified at the exact source head and checked against independently verified cross-repository producer evidence. A structurally valid manifest with all supplied gates marked PASS **can** result in `QUALIFIED` and `release_ready=true` under the existing `evaluate_manifest()` contract. This records the validator's structural release-readiness verdict, **not** independent proof that referenced producer artifacts or physical approvals are authentic. The structural gate never authorizes `production_activation=true`; actual promotion still requires the separate operator and artifact checks above.

Tracking: #2025, #2111, #2109, #2107.

## Update 7/12 2026 (#2111)

The structural-only `QUALIFIED` described above is gone. `kaliv_system_release_gate.evaluate_manifest(manifest, artifacts_root)` now replays every in-scope PASS ref from the producer's artifact (`scripts/release_evidence_replay.py`): producer schema and qualified flags, the digest recomputed the producer's way, and the file's and the manifest's ref both equal to it. Without artifacts the verdict is `STRUCTURAL_ONLY` (`release_ready=false`); a failed replay is `BLOCKED`. Still not established by the gate: who produced an artifact (#2265) and the physical measurement itself.

