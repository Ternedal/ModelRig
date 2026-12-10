# Ollama egress lock and inference admission (#2545, decision F option A, #2554)

## Purpose

#2546 proves that a model is local before Kaliv sends a conversation to it. That proof is the first barrier, and it remains necessary. Its residual risk is TOCTOU: a model name can be rebound between the proof and the request.

This adds two more parts:

- **A network barrier.** Windows Firewall blocks every executable in the Ollama installation from every address except loopback.
- **Kaliv's own admission.** When `KALIV_OLLAMA_EGRESS_LOCK=required`, Kaliv sends nothing to Ollama unless the barrier is verified, both by an attestation and live, at the moment of the call.

Firewall rules existing is not the same as documented isolation. Only the rig gate below documents isolation.

## Parts

### `scripts/ollama-egress-lock.ps1`

| Mode | What it does |
|---|---|
| `Apply [-EnvFile]` | Gives a block rule to every executable **inside the installation**, both installed and running. It never gives rules to a process outside the installation (another install, or a foreign program on the port): that process stays uncovered, the result is "not locked", and Kaliv refuses. Fail-closed: a new rule generation is verified before the old one is removed. |
| `Check -EnvFile` | The release-gate result. Exit 0 requires all of the following: the installation is locked in the effective policy; exactly `<OllamaDir>\ollama.exe` listens, on loopback only, on the port in `MODELRIG_OLLAMA_URL`; the env file sets `KALIV_OLLAMA_EGRESS_LOCK=required`. The output lists the full `inventory`, the `daemon` (PID, creation time) and the `installation` fingerprint. `-Offline` checks the installation only and says so. |
| `InstallWatch -EnvFile` | Creates or verifies the **dedicated** chain `<ProgramData>\Kaliv\ollama-egress-lock`. New directories get a protected ACL: owner Administrators, SYSTEM and Administrators full control, Users read-only. An existing parent or directory must already be protected, and existing content must be the watchdog's own protected files. Otherwise InstallWatch refuses, with exit 2, and **deletes nothing**. It then copies the script and helper and verifies their ACL and SHA-256 against the source, and registers a SYSTEM task that runs at startup and every minute. |
| `Watch` (the task) | First verifies its own trust chain: directory, script copy, helper. It refuses to run from anywhere else. It then checks against the env file, re-Applies the installation if the lock is broken, and writes `attestation.json` (see below). **It never stops or kills a process.** |
| `RemoveWatch` | Removes the task and the watchdog's own files. Anything else in the directory is reported (`left_in_place`) and left alone. |

**The attestation (v2)** contains:
- `locked` and `state`. Only `locked` admits: `locked-idle` (no daemon was running at the pass) does **not** admit.
- `checked_at` (UTC).
- `endpoint`, which must be exactly `http://127.0.0.1:<port>`.
- `daemon`: PID, creation FILETIME and path.
- `installation`: directory, plus a SHA-256 over `relpath|size|last-write ticks` of every `*.exe`.

### Kaliv's admission

The admission lives in `worker/app/ollama_egress_lock.py` and `ollama_egress_probe_windows.py`. On every call to Ollama, inside `require_local_model` and before the #2546 proof, all of the following must hold:

1. The attestation is owned by SYSTEM or Administrators, and no other principal can change it. It is read through one handle that does not follow reparse points. Kaliv cannot write its own admission.
2. It is at most 150 s old and at most 30 s in the future, with `locked: true` and `state: "locked"`.
3. `endpoint` equals Kaliv's own canonical endpoint, `http://127.0.0.1:<port>`. `localhost` and `::1` are refused.
4. **Live:** the only process listening on `127.0.0.1`/`0.0.0.0:<port>` is the attested PID, and its creation time is the attested one.
5. **Live:** the installation fingerprint is unchanged, so no new or updated executable has appeared since the pass.

Any error, and any mode other than `off` or `required`, refuses.

The backend's direct chat path (`/api/v1/chat`, Memory 4) asks the worker's `/internal/ollama-egress/admission?backend_endpoint=<the backend's own Ollama URL>`. The answer must:
- use the v2 schema;
- be in mode `required`;
- name **the same canonical endpoint as the backend's own**;
- be admitted.

The worker refuses if the backend's endpoint differs from its own. If the worker is not on loopback, is unreachable or returns a malformed answer, the backend refuses with 403, and nothing reaches Ollama.

**Mode `off`:** the backend path is byte-for-byte what it was before (no worker call, because of the 2.0.21 freeze). Both processes get the mode from the same `modelrig.env`. The dev appliance (`start-dev-appliance.ps1`) sets every key in the file for both processes; that is verified in the code. For the release appliance it is assumed and checked in the rig gate. Backend `required` with worker `off` refuses.

## Model downloads (out of 2.0.21 scope, #2555)

Operator-enforced. Kaliv refuses throughout, because the attestation disappears or goes stale.

1. Stop Kaliv.
2. Run `RemoveWatch`.
3. `Get-NetFirewallRule -Group 'Kaliv Ollama egress lock' | Remove-NetFirewallRule`
4. Run `ollama pull …`.
5. Run `Apply -EnvFile …`.
6. Run `InstallWatch -EnvFile …`.
7. `Check -EnvFile …` gives exit 0.
8. Start Kaliv.

## Verified on the Windows CI runner

Evidence: the Windows contract in the `test-windows-tool-isolation` job, bound to the PR head's CI run.

- **Egress blocked, with controls:** the daemon executable, the app and the runner cannot reach the internet, while an unmodified control process can in the same moment. Loopback works.
- **Rules:**
  - The tamper matrix (10 cases) is refused by `Check` and repaired by `Apply`.
  - A firewall profile that is off is refused.
  - A failure in the middle of rule creation (`-FailAfterRules`, refused outside Apply) keeps the old rules.
  - Junctions are refused.
  - An outside process is never given rules, and the result is "not locked".
- **Watchdog and admission, with a real SYSTEM task and real NTFS ACLs:**
  - An existing unprotected directory with a planted file is refused, nothing is deleted, and no task is registered. A directory outside `<ProgramData>\<name>\<name>` is refused.
  - The created chain is protected.
  - `locked-idle` does **not** admit.
  - Once the daemon runs: `locked`, the PID is attested, and Kaliv is admitted. This proves that the script's fingerprint and Kaliv's are identical.
  - Another endpoint, and `localhost`, are refused.
  - A **restarted daemon** (new PID) is refused at once, and admitted again after the next pass.
  - A **new runner executable** is refused at once; the next pass re-Applies and admits.
  - A disabled rule is re-applied.
  - With a profile off: `not-locked` and refused, **and no process is killed**.
  - A non-loopback endpoint and `localhost` in the env file give `endpoint-not-covered`.
  - A forged attestation that the Users group can change is refused. A stale one (watchdog removed) is refused, and so is a missing one.
  - `RemoveWatch` leaves foreign files in place.
- **Measured:**
  - Connections to the machine's own NIC address are not blocked; that traffic is local to the host.
  - A file written by an *elevated administrator* is trusted, by design: an administrator can change the firewall anyway.
- **Linux:**
  - `tests/worker_ollama_egress_lock.py`: the assessment matrix including live binding, endpoint canonicalisation, the fingerprint, the ACL judgment and the modes. It also shows that nothing reaches Ollama on any of the 5 call paths when not admitted.
  - `egress_admission_test.go`: endpoint binding and mode matrix, 403 with nothing sent.

## Not verified

- IPv6, if the runner has no route (logged as SKIP). IPv4-mapped IPv6.
- A real Ollama daemon, its runners and the tray app.
- Group Policy.
- The `OverrideBlockRules` check: Windows refuses to create an outbound override rule on the runner, so CI logs SKIP.
- `Package`, `Owner`, `DynamicTarget`, `Authentication`/`Encryption` and the mapping flags are checked but not tampered with in CI.
- Whether the release appliance passes the same `KALIV_OLLAMA_EGRESS_LOCK` to the backend and the worker (rig gate).

## Residual risks (owner decision)

- **Firewall policy between two passes:** an administrator can disable a rule, and Kaliv only sees it at the next pass, up to 150 s later. The live checks bind the daemon and the installation per call, but not the firewall policy itself.
- **Administrator:** any administrator can change the firewall, forge an attestation or remove the watchdog. Removing the watchdog leads to refusal within 150 s.
- **Local proxy:** a proxy on loopback or on the machine's own NIC address forwards traffic. Alternative daemons on other ports. WSL or containers. DNS (`svchost`).
- **A process outside the installation:** for example a copied `ollama.exe` that does not listen on Kaliv's port.
- **Transient refusal:** a chat is refused if Kaliv reads the attestation in the same instant it is being replaced (fail closed). The next chat is admitted.

## Rig gate (mandatory; release 2.0.21 stays on HOLD until all items pass)

1. An independent SHA-bound ACCEPT on this PR. CI and the Windows contract are green. Anders gives a freeze exception for the inference path.
2. Before the lock, as a positive control: a cloud model (`*-cloud`) answers a synthetic test prompt through `127.0.0.1:11434`.
3. `MODELRIG_OLLAMA_URL=http://127.0.0.1:11434` and `KALIV_OLLAMA_EGRESS_LOCK=required` are set in `<appliance>\modelrig.env`, and the stack is restarted.
4. `Apply -EnvFile …`, then `InstallWatch -EnvFile …`, then `Check -EnvFile …` give exit 0. `inventory`, `daemon` and `installation` match the real daemon, runners and `ollama app.exe`.
5. `Check` shows no `profile_problems`, `override_block_rules`, `unknown_processes` or `runtime_problems`.
6. The same synthetic prompt to the cloud model, sent directly to Ollama, fails. A local model answers through Kaliv.
7. An external LAN address is blocked for Ollama, while a control process reaches it. IPv6 and IPv4-mapped IPv6 are tested where supported.
8. Neither `Check` nor `netstat -ano` shows an unauthorised local proxy or an alternative Ollama daemon.
9. **Live required mode**, each step confirmed by a Kaliv chat through both the app (worker path) and `/api/v1/chat` (backend path):
   - Public profile off: refused (`egress_lock_unverified`) within 150 s, admitted again once the profile is back on.
   - `Disable-ScheduledTask` on the watchdog: refused within 150 s.
   - Restart the Ollama daemon: refused at once, admitted after the next pass.
   - Disable a rule: re-applied within 2 minutes.
10. Apply failure: `Apply -FailAfterRules 1` gives exit 1, and `Check` still gives exit 0.
11. After a reboot and after an Ollama update, Kaliv is refused until a pass gives `locked`, and is then admitted.
12. A human security approval is given, and Anders gives an explicit merge and release go.
