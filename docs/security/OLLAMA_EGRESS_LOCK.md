# Ollama egress lock (#2545, decision F option A)

## Purpose

#2546 proves that a model is local before Kaliv sends a conversation to it. That proof is the first barrier. Its residual risk is TOCTOU: a model name can be rebound between the proof and the request.

`scripts/ollama-egress-lock.ps1` is a second barrier that does not depend on Ollama's metadata. Windows Firewall blocks every Ollama executable from every address except loopback.

**Firewall rules existing is not the same as documented isolation.** Only the rig gate below documents isolation.

## Lifecycle: Kaliv's admission is the enforcement, the watchdog only attests

1. **`Apply`** gives a block rule to every executable inside the installation (installed and running). It never gives rules to a process outside the installation, such as another install or a foreign program on the port: that process stays uncovered, and the result is "not locked". Apply is fail-closed: a new rule generation is verified before the old one is removed.
2. **`InstallWatch -EnvFile <modelrig.env>`** sets up the watchdog directory and task:
   - The ACL on the watchdog directory is **replaced entirely**: protected, owner Administrators, SYSTEM and Administrators full control, Users read-only. Stale explicit ACEs and planted files are removed. Before anything is written, ancestors are checked for reparse points.
   - A copy of the script is placed there, and its ACL is verified.
   - A SYSTEM task is registered that runs at startup and every minute (`IgnoreNew`, timeout 2 minutes).
3. **`Watch`**, the task pass:
   - verifies its own directory;
   - checks the barrier against the port in Kaliv's own `MODELRIG_OLLAMA_URL`;
   - re-Applies the installation if the lock is broken;
   - writes `attestation.json` with `locked`, `state`, `checked_at` (UTC), `port`, and the problems found.

   **The watchdog never stops or kills a process.**
4. **Kaliv's admission** (`worker/app/ollama_egress_lock.py`) applies when `KALIV_OLLAMA_EGRESS_LOCK=required`. Kaliv sends **nothing** to Ollama (not even the model name for the #2546 proof) unless the attestation:
   - is owned by SYSTEM or Administrators, and no other principal can change it, so Kaliv cannot write its own admission;
   - is read through one handle that does not follow reparse points;
   - is at most 150 s old;
   - has `locked: true` and state `locked` or `locked-idle`;
   - is for exactly the port in Kaliv's own loopback endpoint.

   The backend's direct chat path (`/api/v1/chat`, Memory 4) asks the worker's admission (`/internal/ollama-egress/admission`) before forwarding. If the worker is unreachable, its answer is malformed, or the modes disagree, the request is refused. Every mode other than `off` or `required` refuses.

   Consequences:
   - A watchdog that stops, hangs or is removed leaves a stale attestation, and Kaliv refuses within at most 150 s.
   - A running backend whose endpoint differs from the attested port is refused.
5. **`Check -EnvFile …`** gives the release-gate result. It fails if the env file does not set `KALIV_OLLAMA_EGRESS_LOCK=required`.

**Model downloads are out of 2.0.21 scope** (#2555). Until then:

1. Stop Kaliv.
2. Run `RemoveWatch`.
3. Pull.
4. Run `Apply`.
5. Run `InstallWatch`.
6. Run `Check -EnvFile …` before Kaliv starts again.

While the watchdog is removed there is no attestation, so Kaliv refuses anyway.

## Verified on the Windows CI runner

Evidence: the Windows contract in the `test-windows-tool-isolation` job, bound to the CI run of the PR head.

- **Egress blocked, with controls:** with the lock applied, the daemon executable, the app and the runner cannot reach the internet. In the same moment, an unmodified control process can. Loopback works.
- **Runtime binding:**
  - No daemon gives "not ok".
  - The expected daemon on loopback gives "ok".
  - A daemon on `0.0.0.0` gives "not ok".
  - A foreign process on the port gives "not ok".
  - The port comes from `MODELRIG_OLLAMA_URL`. A disagreeing `-Port` or a non-loopback endpoint is refused.
- **Tamper matrix:** `Check` refuses each of these 10 cases, and `Apply` repairs it. A tamper that Windows refuses to apply is logged as SKIP and not counted.
  - ports/protocol
  - profile
  - disabled
  - range
  - local address
  - interface type
  - service
  - local user
  - platform
  - ICMP

  A profile that is switched off also gives "not ok".
- **Apply fails closed:** a failure after the first new rule (`-FailAfterRules`) leaves exactly the old rules, and the block still holds.
- **Reparse points:** a junction in the installation is refused, and the existing rules are left untouched. A process started through a junction gives "not ok".
- **Running process outside the installation:** reported as uncovered, and `Apply` covers it.
- **Watchdog and admission, with a real SYSTEM task and real NTFS ACLs:**
  - A pre-existing user-writable ACE and a planted file are removed.
  - The first pass gives `locked-idle`, and Kaliv's admission accepts the SYSTEM-written attestation. Another port is refused.
  - A disabled rule is re-applied.
  - With a firewall profile off, the result is `not-locked` and Kaliv refuses, **with no process killed**. Turning the profile back on restores admission.
  - A non-loopback endpoint gives `endpoint-not-covered`, and Kaliv refuses.
  - Kaliv refuses a fresh "locked" attestation that the Users group can change, which stands in for a file Kaliv's own unelevated user could write. A file written by an *elevated administrator* is trusted by design (measured on the runner); that is the administrator residual below.
  - Kaliv refuses a protected but stale attestation (watchdog removed), and refuses when there is no attestation.
- **Admission logic** (Linux, `tests/worker_ollama_egress_lock.py`, 58 checks):
  - the full refusal matrix;
  - the ACL judgment;
  - the modes;
  - for chat, chat_tools, chat_stream, embed and embed_many: when not admitted, **no** request reaches Ollama, recorded with a mock transport.
- **Backend** (`egress_admission_test.go`): when not admitted, a mode mismatch, a malformed answer, the worker unreachable or no worker, the result is 403 and no request goes to Ollama. Off makes no call.
- An outside process is never given rules, and the result is "not locked". `-FailAfterRules` is refused outside Apply.
- **Measured:** connections to the machine's own NIC address are not blocked. That traffic is local to the host. It is a residual, see below.

## Not verified

- IPv6, if the CI runner has no route (logged as SKIP). IPv4-mapped IPv6.
- A real Ollama daemon and its runners, including the tray app (`ollama app.exe`) restarting a daemon the watchdog has stopped.
- Group Policy. `Check` reads the effective policy, but CI has no GPO.
- The `OverrideBlockRules` check. Windows refuses to create an outbound override rule on the runner ("The parameter is incorrect"), so CI logs SKIP.
- `Package`, `Owner`, `DynamicTarget`, `Authentication`/`Encryption` and the mapping flags are checked, but are not tampered with in CI.

## Residual risks (bypass classes the firewall does not cover)

- **Admission window:** a change to the barrier between two watchdog passes (for example an administrator disabling a rule, or an Ollama update with a new runner) is only seen at the next pass. Kaliv admits for up to 150 s on the latest attestation. No check during a running inference call can remove this: the barrier itself (firewall) must hold, and only an administrator can change it.
- **Local proxy:** a proxy on loopback or on the machine's own NIC address forwards traffic.
- **Alternative daemon:** an Ollama daemon on a port Kaliv is not configured to use.
- **WSL or containers:** inference running in WSL or a container.
- **DNS:** lookups are made by the system's DNS client (`svchost`).
- **Administrator:** any administrator can change the firewall policy or forge an attestation. Removing the watchdog leads to refusal within 150 s.
- **Transient refusal:** if Kaliv reads the attestation in the same instant the watchdog replaces it, the read can fail. That chat is refused (fail closed), and the next one is admitted.

## Rig gate (mandatory; release 2.0.21 stays on HOLD until all items pass)

1. An independent SHA-bound ACCEPT on this PR. CI and the Windows contract are green.
2. Before the lock, as a positive control: a cloud model (`*-cloud`) answers a synthetic test prompt through `127.0.0.1:11434`.
3. `KALIV_OLLAMA_EGRESS_LOCK=required` is set in `<appliance>\modelrig.env`, and the stack is restarted.
4. `Apply -EnvFile …`, then `InstallWatch -EnvFile …`, then `Check -EnvFile …` give exit 0. `inventory` matches the real daemon, all runners and `ollama app.exe`.
5. `Check` shows no `profile_problems`, `override_block_rules`, `unknown_processes` or `runtime_problems`, and `endpoint` is Kaliv's actual `MODELRIG_OLLAMA_URL`.
6. The same synthetic prompt to the cloud model, sent directly to Ollama, now fails. A local model answers through Kaliv.
7. An external LAN address is blocked for Ollama, while a control process reaches it. IPv6 and IPv4-mapped IPv6 are tested where the rig supports them.
8. Neither `Check` nor `netstat -ano` shows an unauthorised local proxy or an alternative Ollama daemon.
9. Lifecycle, checked by a Kaliv chat after each step:
   - Disable a rule: the watchdog re-applies within 2 minutes.
   - Switch the Public profile off: Kaliv refuses (`egress_lock_unverified`) within 150 s, and is admitted again once the profile is back on.
   - Stop the watchdog task (`Disable-ScheduledTask`): Kaliv refuses within 150 s.
   - Record whether `ollama app.exe` restarts the daemon, and confirm the daemon is still covered (its rules are bound to the path).
10. Apply failure: `Apply -FailAfterRules 1` gives exit 1, and `Check` still gives exit 0 with the old rules.
11. After a reboot (the watchdog's first pass) and after an Ollama update, `Check -EnvFile …` gives exit 0, after re-Apply if needed. Kaliv is admitted only once that holds.
12. A human security approval is given, and Anders gives an explicit merge and release go.
