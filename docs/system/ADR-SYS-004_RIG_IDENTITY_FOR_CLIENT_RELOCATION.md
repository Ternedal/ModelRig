# ADR-SYS-004 — Rig identity before a client sends its token to a new address

**Status:** DECIDED by Anders 29/11-2026 at 23:38 CET ("Kør" to the two decisions in §5 of rev. 2): **A is the binding interim, B is rejected, C is the long-term goal.** C itself is not decided; it needs its own follow-up decision (§3 C, points 1–5). Drafted by Claude 29/11-2026; rev. 2 after ChatGPT's review of `046900fe`. Decision documents are Anders' alone to dispose of.
**Trigger:** Codex P1 on #2403 (Kaliv VR client), `vr/Assets/Scripts/KalivVrApp.cs` relocation.
**Scope:** every Kaliv client that may contact a rig at an address other than the one it paired with. Today that is only the VR client. Android has no relocation.

## 1. Problem

When the saved rig address stops answering, the VR client scanned the subnet. For every host whose unauthenticated `GET /healthz` returned `"service":"modelrig-server"`, it sent `GET /api/v1/models` with the headset's **bearer token**. The first host to accept the token was adopted as the rig.

`/healthz` proves nothing about identity: any service on the subnet can return that JSON. So:

- **Credential capture:** an impostor receives the reusable device token in clear text.
- **Adoption:** an impostor that answers `/models` with 200 becomes the headset's rig. All prompts, voice and media then go there.

**Interim state (implemented on the #2403 PR branch, commit `3a273565`; NOT on `main` while #2403 is unmerged):** fail-closed. Relocation still scans, but it only **reports** the address it found and asks the user to re-pair. It never sends the token. A source-contract guard in `tests/workflow_kaliv_vr_renderer.py` keeps it that way. This ADR decides whether, and how, automatic relocation may come back.

## 2. Facts the options rest on (verified against `main` `053d7c8e`)

- The backend stores only `hex(sha256(token))` per device (`store.Device.TokenHash`), and never the token itself.
- `POST /api/v1/pair/claim` already returns `device_id`, `device_name` and `token`. The client can keep `device_id` without any pairing change.
- Rig traffic is **plain HTTP on the LAN**. The token already crosses the network in clear text on every request to the *real* rig.
- The device token is 256 bits of randomness (64 hex), so offline guessing of an HMAC keyed by its hash is not a concern.

## 3. Options

### A. Stay fail-closed: re-pair on every move (interim; implemented on the #2403 branch, not yet landed)
- **+** No new protocol and no new secret. The client never shows its credential to anyone new.
- **−** Friction after DHCP or address changes. It requires a pairing code at the rig.

### B. Token-proof challenge before the token is sent (**rejected in rev. 2**)
A new **unauthenticated** endpoint:

```
POST /api/v1/identity/proof   {"device_id": "<id>", "nonce": "<32 random bytes, hex>"}
200 → {"proof": hex(HMAC-SHA256(key = bytes.fromhex(token_hash),
                                msg = "kaliv-rig-identity-v1\n" + device_id + "\n" + nonce))}
```

The client computes the same HMAC from `sha256(token)`, compares in constant time, and only then sends the bearer token to that address. If the proof fails, nothing is sent and nothing changes.

- **+** No new long-lived secret on the rig. It reuses what the store already holds. It is small: one Go handler and one client check. It applies to every client.
- **−** **It does not stop the attacker Codex described.** Rev. 1 claimed B narrowed the threat to "an on-path relay". That is wrong. The fake rig does not need to sit between the headset and the real rig: it is simply another host on the LAN.
  - It receives the nonce, sends its own `POST /identity/proof` to the real rig (which the endpoint answers unauthenticated), and returns the valid proof.
  - The headset then sends its bearer token to the fake rig.
  - So B only stops a passive look-alike, and an attacker that already answers `/healthz` deliberately is not passive. Any challenge-response without channel binding has this property (ChatGPT review, 29/11).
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

### What C must specify before it can be decided
Otherwise C only moves the identity problem to pairing:
1. **Trust bootstrap at first pairing.** The client must get the rig's key fingerprint over a channel the attacker cannot rewrite. Candidates: in the QR/pairing code shown on the rig's own screen (the code already requires physical access to the rig), or shown on the rig and confirmed by the user on the client. A fingerprint learned over plain HTTP from the same LAN is no bootstrap.
2. **Key protection on the rig.** Where the private key lives (DPAPI or a file ACL under the appliance's data dir), and what a rig compromise means: every paired client must re-pair.
3. **Rotation.** How a new key is announced (signed by the old key), and how long clients accept both keys.
4. **Recovery.** A lost or reinstalled rig key means a new fingerprint, so clients must re-pair, with the same UX as A. There is no silent re-trust.
5. **Backward compatibility.** Android, the VR client, the updater and the validation scripts during migration; whether plain HTTP is switched off or runs in parallel, and for how long.

## 4. Recommendation (rev. 2)

**A now. C as the long-term goal. B is not implemented.**
- A is implemented on the #2403 PR branch (`3a273565`), with a contract guard. It is **not on `main`** until #2403 is merged; `main` has no VR client yet. The VR client never sends its token to an address it did not pair with. The cost is re-pairing after a move.
- B costs a new unauthenticated endpoint and adds no protection against the attacker in question (§3 B), so it is not worth building.
- C is the real fix. Before it can be decided, it must specify the five points above, so it is a separate, later decision. Neither C nor this ADR should delay the physical VR test, because A already holds the line.

**Stop rules (binding after the decision in §5):**
- **B is prohibited.** No token-proof or other challenge-response relocation is implemented in any client or in the backend.
- **C is gated.** No C code (rig identity key, pinning, TLS transport, relocation built on them) lands before a **separate, approved follow-up decision by Anders** that specifies points 1–5 in §3 C. That C is the long-term goal is **not** that approval.

## 5. Decision (Anders, 29/11-2026 at 23:38 CET)
1. **A is the binding interim.** No Kaliv client sends its device token to an address it did not pair with. A move means re-pairing. B is rejected and is not implemented.
2. **C is the long-term goal, not an approval to build it.** C gets its own follow-up decision (separate ADR or a later revision of this one) once points 1–5 in §3 C are specified. No C code until Anders has approved that decision (§4 stop rules).
