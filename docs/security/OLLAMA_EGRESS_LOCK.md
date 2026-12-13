# Ollama egress lock and inference admission (#2545, decision F option A, #2554)

## Purpose

#2546 proves that a model is local before Kaliv sends a conversation to it. That proof is the first barrier, and it remains necessary. Its residual risk is TOCTOU: a model name can be rebound between the proof and the request.

This adds two more parts:

- **A network barrier.** Windows Firewall blocks every executable in the Ollama installation from every address except loopback.
- **Kaliv's own admission.** When `KALIV_OLLAMA_EGRESS_LOCK=required`, Kaliv sends nothing to Ollama unless the barrier is verified, both by an attestation and live, at the moment of the call.

Firewall rules existing is not the same as documented isolation. Only the rig gate below documents isolation.

## Threat model (approved by Anders, 2026-12-10)

Approved as product owner decisions D1–D11 (PR #2554, comments 7599509355 and 7602247440). This is a **delimited** mechanism, not a guarantee that Kaliv as a whole is isolated from the internet.

| | Decision | Status |
|---|---|---|
| D1 | Protects specifically against Ollama's own cloud forwarding, not every possible cloud egress | Approved |
| D2 | The administrator is trusted | Approved |
| D3 | Malicious local programs with the user's rights are out of scope | Approved |
| D4 | Firewall changes between watchdog passes are a residual risk | Approved |
| D5 | Sequential snapshots and concurrent calls are a residual risk | Approved |
| D6 | Calls already admitted are not stopped when the security state changes | Approved |
| D7 | Worker authenticity rests on loopback alone. Approved on 2026-12-10 as "loopback and the existing token"; the worker has no token, so that wording was wrong (see "Worker authenticity" below) | Re-approved in the corrected wording by Anders on 2026-12-12, **subject to verification on the rig** |
| D8 | Local proxies, alternative daemons, WSL, containers and DNS are not covered | Approved, as an explicit delimitation |
| D9 | `RemoveWatch` is the administrator's explicit off switch | Approved |
| D10 | Transient fail-closed refusals are accepted | Approved |
| D11 | Freeze exception for the inference path, for #2554 only | Approved, bound to `0f619ea4` |

**What the barrier protects against:** a conversation leaving the machine through **Ollama's own cloud forwarding**. That happens when a cloud model is served by the local daemon, including after a name is rebound (TOCTOU). It also covers the benign changes that would weaken the barrier while Kaliv admits: an Ollama restart, an update, a new runner, another Ollama instance, or the daemon binding a wildcard address.

**What is out of scope:**
- **A local program running with the user's rights.** It can read Kaliv's conversations directly from the same user's data, so it needs no Ollama. This is why a user-level change made *on purpose* is not an attack on this barrier. Benign versions of those changes are still caught by the live checks.
- **An administrator,** who can change the firewall policy itself.

The fingerprint is therefore a **coverage** check, not a content integrity check. Firewall rules bind to program **paths**: whatever binary sits at a covered path is blocked. What could weaken the barrier is a **new path**, or a process running from **outside** the installation. The fingerprint (paths, plus size and time to notice updates) and the process check catch both. Hashing every executable's content per call would add nothing for this threat model.

## Parts

### `scripts/ollama-egress-lock.ps1`

| Mode | What it does |
|---|---|
| `Apply [-EnvFile]` | Gives a block rule to every executable **inside the installation**, both installed and running. It never gives rules to a process outside the installation (another install, or a foreign program on the port): that process stays uncovered, the result is "not locked", and Kaliv refuses. Fail-closed: a new rule generation is verified before the old one is removed. |
| `Check -EnvFile` | The release-gate result. Exit 0 requires all of the following: the installation is locked in the effective policy; exactly `<OllamaDir>\ollama.exe` listens, on loopback only, on the port in `MODELRIG_OLLAMA_URL`; the env file sets `KALIV_OLLAMA_EGRESS_LOCK=required`. The output lists the full `inventory`, the `daemon` (PID, creation time) and the `installation` fingerprint. `-Offline` checks the installation only and says so. |
| `InstallWatch -EnvFile` | Creates or verifies the **dedicated** chain `<ProgramData>\Kaliv\ollama-egress-lock`. New directories are created **with** their protected descriptor in one call, so there is no window with the inherited ProgramData ACL; anything that got there first is refused on verification. The parent may contain only the watchdog directory. New directories get a protected ACL: owner Administrators, SYSTEM and Administrators full control, Users read-only. An existing parent or directory must already be protected, and existing content must be the watchdog's own protected files. Otherwise InstallWatch refuses, with exit 2, and **deletes nothing**. It then copies the script and helper and verifies their ACL and SHA-256 against the source, and registers a SYSTEM task that runs at startup and every minute. |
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
2. It is at most 150 s old and at most 5 s in the future (same machine, same clock), with `locked: true` and `state: "locked"`.
3. `endpoint` equals Kaliv's own canonical endpoint, `http://127.0.0.1:<port>`. `localhost` and `::1` are refused.
4. **Live:** every listener on the port, in **both the IPv4 and the IPv6 table** and including wildcard and dual-stack sockets, is the attested PID on `127.0.0.1` or `::1` **only**. Its creation time is the attested one.
5. **Live:** the installation fingerprint is unchanged. `os.walk` errors and reparse points at or below the root refuse.
6. **Live:** every `ollama*` process, and every descendant of the daemon, runs an image that is **in the attestation's `covered` list**, whatever its extension. That list holds the executables the verified rules cover; merely sitting in the directory is not enough. An image path that cannot be read or resolved refuses, and so does an incomplete process enumeration (`Process32NextW` must end with `ERROR_NO_MORE_FILES`). The tray app's children (measured on the rig: its WebView2 UI, `msedgewebview2.exe`) are not counted, and neither is the system console host (`<system directory>\conhost.exe`, from `GetSystemDirectoryW`) under the daemon. The script's inventory uses the same rule.
7. **Live:** there is at least one listener on **`127.0.0.1`**: Kaliv's endpoint is IPv4, so a daemon on `::1` alone does not count.

Any error, and any mode other than `off` or `required`, refuses.

The backend's direct chat path (`/api/v1/chat`, Memory 4) asks the worker's `/internal/ollama-egress/admission?backend_endpoint=<the backend's own Ollama URL>`. The answer must:
- use the v2 schema;
- be in mode `required`;
- name **the same canonical endpoint as the backend's own**;
- be admitted.

The worker refuses if the backend's endpoint differs from its own. If the worker is not on loopback, is unreachable or returns a malformed answer, the backend refuses with 403, and nothing reaches Ollama.

**Mode:** in **both** the backend and the worker, the mode is `required` when the env says so **or** when the **machine marker** `HKLM\SOFTWARE\Kaliv\OllamaEgressLock` (64-bit view) exists.
- InstallWatch writes the marker last; it is writable only by administrators, and its ACL is verified.
- The marker also names the attestation path. While it exists, `KALIV_OLLAMA_EGRESS_ATTESTATION` is ignored, so no process's configuration can point an installed lock somewhere else.
- Only a genuine "not found" counts as absent. Any other read error counts as installed, so it fails closed.
- An installed lock therefore cannot be switched off by one process's environment, a partial restart or an edited env file. Only `RemoveWatch`, an administrator action, removes the marker. It does so **only when the task and every file are gone**; an incomplete uninstall keeps the marker, so Kaliv stays required and refuses. Existing marker keys are verified before InstallWatch changes anything. Both modes require 64-bit PowerShell, so they use the same registry view.
- With no watchdog and the env unset or `off`, the backend path is what it was before (no worker call; 2.0.21 freeze).
- Backend `required` with worker `off` refuses.
- An unknown value refuses.

**Off semantics:** `RemoveWatch` is the administrator's **explicit off switch**.
- With `KALIV_OLLAMA_EGRESS_LOCK=required` in the env, which the release gate requires, Kaliv still refuses after `RemoveWatch`: there is no attestation.
- With the env unset or `off` and no marker, the lock is off. That is a deliberate administrator decision, not a failure.
- A watchdog that is stopped or hangs (with the marker intact) leads to refusal once the attestation is older than 150 s.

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

## Ollama's own updater (rig finding 2026-12-13, #2574)

Ollama updates itself. With the lock on, that has three consequences.

- **A staged update is still applied.** An installer that Ollama downloaded before the lock was applied (`%LOCALAPPDATA%\Ollama\OllamaSetup.exe`) is run by `ollama app.exe` at start. The executables change without the operator doing anything.
- **A new update cannot be downloaded, and Ollama cannot repair itself.** The app's own requests are blocked like every other request from the installation.
- **The lock follows the update by itself.** While the installer runs, the watchdog attests `not-locked` (the installer's processes are `uncovered`), so Kaliv refuses. It then re-applies the rules for the new executables and attests `locked` again. No manual `Apply` is needed.

Rules for the operator:

1. Do not start `ollama app.exe` by hand right after login. Windows starts it a minute or two later, and two instances made the upgrade abort and roll back on the rig, leaving the installation without `lib\ollama` (`llama-server binary not found`).
2. To update Ollama on purpose, download the installer with a browser and run it. The installer is not one of the blocked executables, so the lock can stay on.
3. To repair a broken installation: stop every `ollama*` process, run the installer, wait for the next watchdog pass, and confirm `Check -EnvFile …` gives exit 0.
4. After any update, `ollama pull` must fail again with the socket error. If it succeeds, the lock is not on.

Not investigated: whether Ollama's automatic update can and should be turned off while the lock is on.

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
  - An `ollama.exe` running from **outside** the installation is refused at once, and admitted again once it is gone.
  - The **same attested PID** adding an IPv6 wildcard listener is refused at once, with no PID change, so this proves the address check on its own. A daemon restarted on `0.0.0.0` is refused at once, and the next pass does not attest it.
  - The HKLM marker names the attestation. Env `off` plus a divergent path override cannot hide the installed lock. `RemoveWatch` removes the marker.
  - A dedicated parent with foreign content is refused, and nothing is deleted.
  - A disabled rule is re-applied.
  - With a profile off: `not-locked` and refused, **and no process is killed**.
  - A non-loopback endpoint and `localhost` in the env file give `endpoint-not-covered`.
  - A forged attestation that the Users group can change is refused. A stale one (watchdog removed) is refused, and so is a missing one.
  - `RemoveWatch` leaves foreign files in place.
- **The frozen worker (the binary a release ships), in the `windows-worker-package` job:** the same contract starts the packaged `modelrig-worker-windows-x64.exe` against the attested stand-in daemon, with no lock configuration of its own, and asks it the backend's question over HTTP (`/internal/ollama-egress/admission`).
  - The port that answers is owned by the process tree the test started, running the frozen exe (asked of Windows, not of the worker's own probe).
  - It reports mode `required` from the HKLM marker alone, and admits the attested daemon.
  - It refuses a backend on another endpoint.
  - It refuses a restarted daemon (new PID) by its own live probe. The watchdog is paused across the restart and the attestation is compared before and after, so the refusal is observed against a fresh attestation that still names the old daemon; nothing else counts. It admits the daemon again after the next pass.
  - The run fails unless all six frozen checks executed, and unless the process tree and its working directory are gone afterwards.
- **Measured:**
  - Connections to the machine's own NIC address are not blocked; that traffic is local to the host.
  - A file written by an *elevated administrator* is trusted, by design: an administrator can change the firewall anyway.
- **Linux:**
  - `tests/worker_ollama_egress_lock.py`: the assessment matrix including live binding, endpoint canonicalisation, the fingerprint, the ACL judgment and the modes. It also shows that nothing reaches Ollama on any of the 5 call paths when not admitted.
  - `egress_admission_test.go`: endpoint binding and mode matrix, 403 with nothing sent.

## Run on the rig (2026-12-13, dev channel)

The rig gate's items 2–11 were run on the rig by Anders. Evidence and every observed value: #2545, comment 7670448672.

- **Binding:** checkout `03454e8920db2ea958e75d2417b4147917f4f9ac`, tree `cfc3e0c4686bf82d82cb8ca2e8a6f4ad55c131aa`, which is the tree of main `cc44ebeb0613ca16cb53f9a59b00b2d330e12464`.
- **Channel:** dev appliance (worker from source, backend built from HEAD), against a real Ollama 0.40.21 and, after the update, 0.40.22. The firewall and watchdog half does not depend on the channel. The packaged worker is covered by CI only.
- **Passed:** items 3, 4, 5, 8, 9 (all four breaks, on both chat paths) and 10; item 7 for IPv4; item 11 for an Ollama update.
- **Deviations:**
  - Items 2 and 6: there is no cloud model on the rig. `ollama pull` was the egress control instead: it succeeds before the lock and fails on the socket with the lock on, while a control process reaches the internet.
  - Item 7: the rig has no IPv6. IPv4-mapped IPv6 could not be tested (Ollama rejects the address as a model name).
  - Item 9: the worker path was exercised through its HTTP route, not through the app's screen.
  - Item 11, reboot: the watchdog attested 45 s after boot (`locked-idle`, no daemon). Kaliv's refusal in the first minute after boot was not observed, because the installed 2.0.20 appliance started by itself and answered.
- **Owner decision:** Anders accepted the run as the rig gate before the tag, with these deviations recorded (2026-12-13; #2545, comment 7670538487). Item 12 is still open.

Two observations that are not part of the gate:

- A refusal is HTTP 403 on the backend path and HTTP 502 on the worker path, with `egress_lock_unverified` in the body of both (#2573).
- Removing the lock does not switch a running Kaliv off: a worker started with `KALIV_OLLAMA_EGRESS_LOCK=required` keeps refusing (`no attestation`) until it is restarted.

## Not verified

- IPv6, if the runner has no route (logged as SKIP), and on the rig, which has none. IPv4-mapped IPv6.
- Ollama's cloud forwarding with a real cloud model (the rig has none; see the deviations above).
- Kaliv in the first minute after a reboot, and how the app presents a refusal.
- The frozen worker inside an installed appliance (supervisor, installed env file, the user's session). CI runs the packaged exe on its own, started by the test.
- Group Policy.
- The `OverrideBlockRules` check: Windows refuses to create an outbound override rule on the runner, so CI logs SKIP.
- `Package`, `Owner`, `DynamicTarget`, `Authentication`/`Encryption` and the mapping flags are checked but not tampered with in CI.
- Whether the release appliance passes the same `KALIV_OLLAMA_EGRESS_LOCK` to the backend and the worker. The rig run used the dev appliance; this belongs to Stage B on the published bytes.

## Residual risks (owner decision)

- **Three different times:**
  - **Maximum age at admission:** 150 s (+5 s future tolerance). The age is measured at the start of the admission, *before* the live probes, so not necessarily immediately before the network call.
  - **Time to detect a changed firewall policy:** normally the next watchdog pass, about 60 s plus the pass duration. **This assumes the watchdog actually runs and finishes.** If it does not, the attestation goes stale and Kaliv refuses once it is older than 150 s. Until then the previous attestation admits.
  - **Calls already admitted:** they continue for their own duration (bounded by the request timeout) even if the barrier changes meanwhile. No running call is stopped.

  The live checks bind the daemon, its listeners, the processes and the installation **per call**, but not the firewall policy itself. Changing that policy requires an administrator.
- **Sequential snapshots:** the live checks are a series of snapshots taken before the connection, not one atomic operation with it. A benign update or restart *can* land between the last snapshot and the connection. The width of that window has not been measured. It applies to every call that is being admitted at that moment, which can be several concurrent ones. Each later admission sees the change and refuses.
- **Every path to Ollama:** chat, tools, stream and embeddings go through `ollama_client.require_local_model`. Media prompt translation (`media_prompt_translation.PromptTranslator.rewrite`), which runs in the worker and in the media executor, asks the same admission for its own endpoint. When refused, it sends nothing and renders the original prompt (P1.16). The backend's direct chat path asks the worker's admission. Memory extraction and embeddings, and RAG, go through the same client.
  - **Not gated: management calls without conversation content.** These are model list and health (`/api/tags`: worker health, control center, tools, capability probe; backend `/api/v1/models`), `/api/ps`, unload (`/api/generate` with an empty prompt and `keep_alive: 0`), `/api/delete`, and the backend's `/api/pull`. They carry no conversation content. They can carry **management metadata**: user-chosen model names, and whatever the backend's generic proxy forwards in the body and query. `/api/pull` is a model download, and the firewall blocks it while the lock is on; see #2555.
  - **Private cloud override (P1.17):** `KALIV_CLOUD_ALLOW_PRIVATE=1` has **no effect** while the lock is required. A "private cloud" upstream could be the local daemon itself, reached past the admission. Private and loopback cloud URLs are then refused as for everyone else; public cloud hosts keep working (D1).
- **Unreadable marker:** when the HKLM marker cannot be read, Kaliv refuses unconditionally. Mode and path come from **one** marker snapshot per admission, with no fallback path (P1.15).
- **Worker authenticity (D7):** the backend trusts whatever answers on the worker's loopback address. There is **no worker token**: the worker's only access control is `_loopback_only` (`worker/app/main_impl.py`), the backend builds its worker client without a token (`backend/cmd/modelrig-server/main.go`), and `admitEgress` refuses a worker URL that is not loopback (`loopbackHTTP`). Loopback limits who can reach the worker; it does not authenticate the process that answers. A process impersonating the worker on that port would be a local program with the user's rights, which is out of scope (D3).
  - What the rig gate verifies for D7: `MODELRIG_WORKER_URL` points at `127.0.0.1`; `KALIV_WORKER_ALLOW_LAN` is not `1`; port 8099 listens on `127.0.0.1` only.
  - With `KALIV_WORKER_ALLOW_LAN=1` the worker also answers non-loopback callers. The backend's own check is unchanged, but the worker is then no longer loopback-only.
- **Administrator:** any administrator can change the firewall, forge an attestation or remove the watchdog. What removing the watchdog leads to depends on how (#2556):
  - **A stopped or hung watchdog, marker kept:** the attestation expires, and Kaliv refuses once it is older than 150 s.
  - **`RemoveWatch` with `KALIV_OLLAMA_EGRESS_LOCK=required` in the env:** Kaliv keeps refusing, because there is no attestation.
  - **`RemoveWatch` (complete) with the env unset or `off`:** the lock is deliberately off. That is the administrator's explicit off switch (D9).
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
