# ADR-SYS-004 — Rig identity before a client sends its token to a new address

**Status:** PROPOSED. Drafted by Claude 29/11-2026; awaiting Anders' decision. Decision documents are Anders' alone to dispose of.
**Trigger:** Codex P1 on #2403 (Kaliv VR client), `vr/Assets/Scripts/KalivVrApp.cs` relocation.
**Scope:** every Kaliv client that may contact a rig at an address other than the one it paired with. Today that is only the VR client. Android has no relocation.

## 1. Problem

When the saved rig address stops answering, the VR client scanned the subnet. For every host whose unauthenticated `GET /healthz` returned `"service":"modelrig-server"`, it sent `GET /api/v1/models` with the headset's **bearer token**. The first host to accept the token was adopted as the rig.

`/healthz` proves nothing about identity: any service on the subnet can return that JSON. So:

- **Credential capture:** an impostor receives the reusable device token in clear text.
- **Adoption:** an impostor that answers `/models` with 200 becomes the headset's rig. All prompts, voice and media then go there.

**Interim state (landed with #2403's fix, commit `3a273565`):** fail-closed. Relocation still scans, but it only **reports** the address it found and asks the user to re-pair. It never sends the token. A source-contract guard in `tests/workflow_kaliv_vr_renderer.py` keeps it that way. This ADR decides whether, and how, automatic relocation may come back.

## 2. Facts the options rest on (verified against `main` `053d7c8e`)

- The backend stores only `hex(sha256(token))` per device (`store.Device.TokenHash`), and never the token itself.
- `POST /api/v1/pair/claim` already returns `device_id`, `device_name` and `token`. The client can keep `device_id` without any pairing change.
- Rig traffic is **plain HTTP on the LAN**. The token already crosses the network in clear text on every request to the *real* rig.
- The device token is 256 bits of randomness (64 hex), so offline guessing of an HMAC keyed by its hash is not a concern.

## 3. Options

### A. Stay fail-closed: re-pair on every move (interim, already in place)
- **+** No new protocol and no new secret. The client never shows its credential to anyone new.
- **−** Friction after DHCP or address changes. It requires a pairing code at the rig.

### B. Token-proof challenge before the token is sent (**recommended**)
A new **unauthenticated** endpoint:

```
POST /api/v1/identity/proof   {"device_id": "<id>", "nonce": "<32 random bytes, hex>"}
200 → {"proof": hex(HMAC-SHA256(key = bytes.fromhex(token_hash),
                                msg = "kaliv-rig-identity-v1\n" + device_id + "\n" + nonce))}
```

The client computes the same HMAC from `sha256(token)`, compares in constant time, and only then sends the bearer token to that address. If the proof fails, nothing is sent and nothing changes.

- **+** No new long-lived secret on the rig. It reuses what the store already holds. It is small: one Go handler and one client check. It applies to every client.
- **+** It reduces the attacker from "any process that can answer `/healthz`" to "an attacker that actively relays to the real rig".
- **−** **It is relayable.** An impostor can forward the nonce to the real rig and pass the proof back. Without channel binding, no challenge-response stops that. Over plain HTTP, such an on-path attacker can already read the token from normal traffic, so B does not widen today's exposure, but it also does not close it.
- **Requirements if chosen:**
  - An unknown `device_id` gets the same response shape as a known one (a random proof), so the endpoint is not a device-enumeration oracle.
  - Per-IP rate limit.
  - A fresh nonce per attempt.
  - Proof failure is fail-closed, with the same UX as A.
  - Contract tests on both sides, plus a negative test where an impostor returns a forged proof.

### C. Pinned rig key with TLS (channel binding)
At first start, the rig generates an Ed25519/ECDSA identity, and the client pins it at pairing. Traffic moves to TLS with that pinned key.

- **+** This is the only option that also stops relays and passive sniffing. It protects every request, not just relocation.
- **−** It is a transport change across backend, Android, VR, updater and validation scripts. It adds key storage, rotation and recovery. It is release-chain work far beyond #2403.

## 4. Recommendation

**B now, C only if the threat model is raised to an active attacker on the home LAN.** B removes the failure Codex found: a passive look-alike service harvesting the token. It does so with one small, testable addition. The residual risk, an active relay, is the same class of attacker that plain HTTP already exposes the token to, and only C addresses it.

**Until Anders decides, A stays in force.** No B or C code lands before this ADR is decided (stop rule: ADR first, then code).

## 5. What Anders decides
1. A, B or C.
2. If B: whether relocation may be automatic, or must show "Rig at X proved its identity. Use it?" and wait for a click.
3. Whether the threat model includes an active attacker on the home LAN. A yes points to C.
