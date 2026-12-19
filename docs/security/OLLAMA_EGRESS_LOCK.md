# Ollama egress lock and inference admission (#2545, decision F option A, #2554)

## Purpose

#2546 proves that a model is local before Kaliv sends a conversation to it. That proof is the first barrier, and it remains necessary. Its residual risk is TOCTOU: a model name can be rebound between the proof and the request.

This adds two more parts:

- **A network barrier.** Windows Firewall blocks every executable in the Ollama installation from every address except loopback.
- **Kaliv's own admission.** When `KALIV_OLLAMA_EGRESS_LOCK=required`, Kaliv sends no **inference request** to the local Ollama daemon unless the barrier is verified, both by an attestation and live, when the call is admitted. The admission covers nothing else. Management calls are not gated; the backend's management routes send the daemon only requests the backend built itself, in which the one client-chosen value is a model name on pull and delete. Kaliv's explicit cloud route does not pass this admission (D1); see "Residual risks".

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
| D7 | Worker authenticity rests on loopback alone. Approved on 2026-12-10 as "loopback and the existing token"; the worker has no token, so that wording was wrong (see "Worker authenticity" below) | Re-approved in the corrected wording by Anders on 2026-12-12, **subject to verification on the rig**. The three conditions were observed on the rig on 2026-12-13, on the dev channel |
| D8 | Local proxies, alternative daemons, WSL, containers and DNS are not covered | Approved, as an explicit delimitation |
| D9 | `RemoveWatch` is the administrator's explicit off switch | Approved |
| D10 | Transient fail-closed refusals are accepted | Approved |
| D11 | Freeze exception for the inference path, for #2554 only | Approved, bound to `0f619ea4be1998e6b4bf89e6ef2413baf5d12b42` |
| D12b | `Pull` is an accepted way to open the lock for a model download, with the residuals below (open daemon in the window, D3; drain is evidence, not proof, D6) | Approved 2026-12-11 (PR #2562, comment 7619393699), bound to `221696e8b2022e1af5bf8c0ec9ddcf455935cec6`; no merge before the 2.0.21 manifest |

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
| `InstallWatch -EnvFile` | Creates or verifies the **dedicated** chain `<ProgramData>\Kaliv\ollama-egress-lock`. New directories are created **with** their protected descriptor in one call, so there is no window with the inherited ProgramData ACL; anything that got there first is refused on verification. The parent may contain only the watchdog directory. New directories get a protected ACL: owner Administrators, SYSTEM and Administrators full control, Users read-only. An existing parent or directory must already be protected, and existing content must be the watchdog's own protected files. Otherwise InstallWatch refuses, with exit 2, and **deletes nothing**. It then copies the script and helper and verifies their ACL and SHA-256 against the source, and registers a SYSTEM task that runs at startup and every minute. It sets the task's owner to Administrators and its DACL so that only SYSTEM and Administrators hold a right that changes it (requested as `O:BAD:P(A;;FA;;;SY)(A;;FA;;;BA)`). Watch requires a trusted owner, because the owner can rewrite the DACL. It records the task's argument string in the HKLM marker (`TaskArguments`) and verifies the registered task against it (#2584). |
| `Watch` (the task) | First verifies its own trust chain: directory, script copy and helper. Since #2584 it also verifies, on every pass, the dedicated parent (protected, and holding only the watchdog directory) and its own task. The task must run as SYSTEM at the highest level, have exactly one action with the argument string recorded in the marker, have no working directory, and be owned by and changeable only by SYSTEM and Administrators. A failure gives `watchdog-chain-unprotected`. The pass then writes and removes nothing, because a privileged write or delete through a path whose protection just failed could land elsewhere. Kaliv refuses the attestation once it is stale (150 s). A task changed so that it no longer runs this script cannot check itself; Kaliv then refuses on staleness. It refuses to run from anywhere else. It then checks against the env file, re-Applies the installation if the lock is broken, and writes `attestation.json` (see below). **It never stops or kills a process.** |
| `RemoveWatch` | Removes the task and the watchdog's own files. Anything else in the directory is reported (`left_in_place`) and left alone. |
| `Pull -EnvFile -Model <name[:tag]> [-WindowMinutes 60]` | A watchdog-coordinated maintenance window for one model download (#2555). Requires the installed, protected watchdog. See **Model downloads** below. |

**The attestation (v2)** contains:
- `locked` and `state`. Only `locked` admits: `locked-idle` (no daemon was running at the pass) does **not** admit.
- `checked_at` (UTC).
- `endpoint`, which must be exactly `http://127.0.0.1:<port>`.
- `daemon`: PID, creation FILETIME and path.
- `installation`: directory, plus a SHA-256 over `relpath|size|last-write ticks` of every `*.exe`.

### Kaliv's admission

The admission lives in `worker/app/ollama_egress_lock.py` and `ollama_egress_probe_windows.py`. On every inference call to Ollama, inside `require_local_model` and before the #2546 proof, all of the following must hold:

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

The worker refuses if the backend's endpoint differs from its own. If the worker is not on loopback, is unreachable or returns a malformed answer, the backend refuses with 403, and the chat request does not reach Ollama.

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

## Model downloads (#2555)

### With the installed watchdog: `Pull` (D12b)

```powershell
.\scripts\ollama-egress-lock.ps1 -Mode Pull -EnvFile C:\Rig\ModelRig\modelrig.env -Model qwen3:8b
```

**Before anything changes,** Pull refuses (exit 2, nothing opened) unless all of these hold:
- `-Model` is a plain model reference (`name[:tag]`), never an option or a path.
- No other Pull holds the machine-wide mutex `Global\KalivOllamaEgressPull`, and no active lease exists. One window at a time.
- The watchdog is **this** watchdog: the task exists, is enabled and runs as SYSTEM. It has exactly one action: Windows PowerShell (`%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe`) with **exactly** the argument string InstallWatch registers for this script copy, env file, Ollama directory, firewall group and watchdog directory (compared whole, not by substring), and no working directory. The installed script copy is protected and byte-identical to the running script. The HKLM marker names this watchdog's `attestation.json` and is protected.
- The watchdog is alive: its last attestation is at most 150 s old.

**Then, in this order:**
1. **Lease.** `maintenance.json` is written in the protected watchdog directory, with an `owner` nonce and `expires_at` = start + `WindowMinutes` + 2 min (renewed in step 5).
2. **Wait out a running pass.** A watchdog pass that started before the lease could still attest `locked`. Pull waits until the task is not running (at most 150 s, otherwise it aborts and opens nothing). The task never runs twice at once, so every later pass sees the lease.
3. **Attest `maintenance`.** `attestation.json` says `locked: false, state: maintenance`. From here Kaliv refuses every new inference.
4. **Drain.** Pull waits until no process outside the Ollama installation has an established connection to the Ollama port for 5 s in a row (`-DrainTimeoutSeconds`, default 60). If the port does not drain, Pull aborts and opens nothing. **The drain fails closed:** any failure to inspect the connections aborts Pull (an unknown state is never treated as quiet), and a connection whose process image cannot be resolved counts as foreign.
5. **Open, pull, re-lock.** Pull checks that the lease is still its own and waits out a pass that is still running. Then it sets **one deadline**: it renews the lease to `WindowMinutes` + 2 min from this moment (after every wait), attests `maintenance` again, and fixes an **absolute client deadline**: lease expiry minus a 120 s re-lock budget (and no later than `WindowMinutes` after opening). If less than 30 s would be left, it does not open. Everything after that is measured against the deadline itself: if it has passed by the time the client would start, the client is not started; the client's wait is re-derived from the deadline after it starts. Then it removes the block rules, and runs `<OllamaDir>\ollama.exe pull <model>` with `OLLAMA_HOST=127.0.0.1:<port>` (the endpoint it verified). The client is killed at the deadline: only that client process, never the daemon. `Apply` re-locks in a `finally`.
6. **Hand back.** Pull removes the lease only if it is still its own, and starts the task. Kaliv admits again only when a pass attests `locked`.

**The watchdog during a window:** with an active lease it attests `maintenance` and does not re-lock. It honours a lease only if it is protected (same ACL rule as the other files), has the right schema and has not expired, and only if `expires_at` is at most 250 minutes ahead. Any other lease is reported in `errors`, removed, and the pass re-locks as usual.

**A crash in the window** (power loss, killed shell) leaves the rules removed and the lease in place. Kaliv keeps refusing, because the attestation says `maintenance`. At the latest one pass after `expires_at`, the watchdog removes the lease and re-locks. The Windows contract kills a real Pull inside the window to prove this.

**What Pull does not guarantee (owner decision):**
- **Open daemon:** while the window is open, the Ollama daemon can reach the network for **any** caller on loopback, not only for the pull. Kaliv is refused throughout. Other local programs are out of scope under D3.
- **Drain is evidence, not proof:** a call that Kaliv admitted just before the attestation changed, and that has not yet connected to Ollama when the drain check runs, can still reach Ollama inside the window. This is the D6 residual (calls already admitted are not stopped), applied to the window.
- **Decision D12b (approved 2026-12-11):** Pull, not only the operator procedure, is an accepted way to open the lock, with these residuals.

### Without the watchdog: operator procedure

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

Ollama updates itself. What follows was seen **once**, on the rig, on the dev channel (#2545, comment 7670448672; times are CET). It describes observed behaviour. It is not a guarantee: no run has shown that Kaliv refuses continuously while Ollama is updated or repaired, and nothing promises that the lock comes back by itself.

**Observed:**

- **A staged update is applied at start.** An installer that Ollama had downloaded before the lock was applied (`%LOCALAPPDATA%\Ollama\OllamaSetup.exe`) was run by `ollama app.exe` about three minutes after boot (`app.log` 10:54:19, `starting upgrade`). The executables change without the operator doing anything.
- **That upgrade aborted and rolled back.** `upgrade.log` shows `ollama app.exe` in use (`DeleteFile failed; code 5`) and then a rollback. Afterwards the installation had no `lib\ollama` (`llama-server binary not found`), so no model could start.
  - **Suspected cause, inferred and not verified:** two instances of `ollama app.exe`. The test block started one by hand at 10:52, and Windows started another at about 10:54. Nothing was run to confirm this.
- **With the lock on, Ollama cannot download an update or repair itself.** The app's own requests are blocked like every other request from the installation (`failed to check upstream digest … connectex`).
- **During the manual repair** (the installer run by hand, 0.40.21 to 0.40.22) the watchdog attested `not-locked` in two passes (11:00:33 and 11:01:34), with the installer's processes listed as `uncovered`. At 11:09:28 it attested `locked` for the new daemon and the new fingerprint; no manual `Apply` had been run. `Check` then gave exit 0, and `ollama pull` failed on the socket again.

**Not observed:**

- **Kaliv's answers while the installer ran.** Kaliv 2.0.21 was not running at that time. Two `not-locked` attestations and a later `locked` one do not show what the passes in between attested, and they do not show that Kaliv would have refused throughout.
- **Whether the watchdog recovers after every update.** One recovery after an installation was seen. An executable at a new path is not covered by a rule until a pass has re-applied the rules, so there is no continuous network barrier during an update (D4, D5).
- **A planned update with Kaliv stopped,** which is the procedure below. It is derived from the mechanism and from this one run; it has not been run as written.

### Procedure: a planned Ollama update or repair

Operator-enforced, like model downloads. The lock stays installed. **Kaliv is stopped for the whole procedure,** so that nothing depends on what Kaliv or the watchdog does while the executables change.

1. Stop Kaliv (backend and worker).
2. Stop every `ollama*` process (the app, the daemon and its runners) and check that none is left. Do not start `ollama app.exe` by hand right after login: Windows starts it itself a minute or two later, and a second instance is the suspected cause of the aborted upgrade above.
3. Download the installer with a browser and run it. The installer lies outside the installation, so it is not one of the blocked executables.
4. Make sure the Ollama daemon is running again, wait for a watchdog pass, then run `Check -EnvFile …`. It must give exit 0.
5. Confirm a **fresh** attestation in `<ProgramData>\Kaliv\ollama-egress-lock\attestation.json`: `locked: true`, `state: "locked"`, a `checked_at` later than the end of the installation, and the PID of the daemon that is running now.
6. Run a negative egress test **with a positive control:** `ollama pull <a small model>` must fail on the socket, while a control process (for example `curl`) reaches the internet in the same moment. A `pull` that fails without the control proves nothing.
7. Only then start Kaliv.

**If step 4, 5 or 6 fails, Kaliv stays stopped.**

- Read `watch.jsonl` in the same directory for the reason, then run `Apply -EnvFile …` by hand.
- Then repeat steps 4, 5 **and** 6 in full. Exit 0 from `Check` alone is not enough to start Kaliv: the fresh attestation and the egress test with its control are required as well.
- If any of the three still fails, the lock is not on. Leave Kaliv stopped until all three pass.
- Switching the lock off instead is the administrator's explicit decision (see "Off semantics" and D9). It is not a recovery step.
- Do not start Kaliv on the assumption that the watchdog will catch up.

### An update that nobody planned

Ollama can apply a staged update at start, as it did on the rig, and Kaliv may be running when it does.

- **What the design does:** per call, Kaliv's live checks refuse a changed installation fingerprint, a daemon with a new PID and an `ollama*` process that is not covered; the watchdog attests `not-locked` while uncovered processes run. Each of these was observed on its own: the new PID on the rig (item 9c) and in CI, the changed fingerprint and the uncovered process in CI, and `not-locked` with uncovered processes during the installation on the rig. Their combination during a real update, with Kaliv running, was not observed.
- **What the operator does on noticing it** (a new Ollama version, refusals in Kaliv, or `not-locked` in `watch.jsonl`): stop Kaliv, let the installation finish, and follow the procedure above from step 4. If the installation is broken, follow it from step 2. Do not assume that Kaliv refused throughout, and do not wait for the lock to come back by itself.
- **Residual risk:** the live checks are snapshots, and calls already admitted are not stopped (D5, D6).

Not investigated: whether Ollama's automatic update can and should be turned off while the lock is on.

## Verified on the Windows CI runner

Evidence: the Windows contract in the `test-windows-tool-isolation` job, bound to the PR head's CI run.

- **Egress blocked, with controls:** the daemon executable, the app and the runner cannot reach the internet, while an unmodified control process can in the same moment. Loopback works.
- **IPv4-mapped IPv6, as a real socket:** the fake daemon executable opens an `AF_INET6` socket with `IPV6_V6ONLY` off and connects to `::ffff:<IPv4>`. Before the lock it connects to loopback and to a public address. With the lock on, the public address is refused in every round (observed as Windows error 10013) while the unblocked interpreter connects to the same address before and after, and the same executable still connects to `::ffff:127.0.0.1`. So the refusal follows the remote address, not the socket type. This is the fake daemon executable under the script's own rules on a CI runner; it is not the real `ollama.exe`, which cannot be made to open such a socket on demand.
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

**Passed as written:**

- Items 3, 4, 5, 8 and 10.
- Item 9a–9c (Public profile off, watchdog disabled, daemon restarted): refusal and re-admission were observed on **both** chat paths, over HTTP.

**Not passed as written, and covered before the tag by Anders' decision of 2026-12-13** (#2545, comment 7670538487, which names these four deviations). The decision covers them before the tag. It does not turn them into passes: they are substituted, partial or not observed.

- Items 2 and 6: there is no cloud model on the rig, so Ollama's cloud forwarding was not exercised. Observed instead: `ollama pull` succeeded before the lock and failed on the socket with the lock on, while a control process (`curl`) reached the internet; and a local model answered through Kaliv with HTTP 200 on both paths. That is a network control for the installation's executables. It is not a test of cloud forwarding.
- Item 7: an external IPv4 LAN address was blocked for Ollama while PowerShell reached it. The rig has no IPv6. The IPv4-mapped attempt never reached a socket (Ollama rejected the address as `invalid model name`), so it says nothing about the firewall.
- Item 9, "through the app": the worker path was exercised through its HTTP route, not through the app's screen.
- Item 11, reboot: the watchdog attested `locked-idle` (no daemon) 45 s after boot. Kaliv's refusal after boot was not observed, because the installed 2.0.20 appliance started by itself and answered. The attestation does not show that Kaliv refused before it.

**Not passed as written, and not covered by any owner decision. Outstanding before the tag:**

- Item 9d (a disabled rule): the gate asks for each step to be confirmed by a Kaliv chat on both paths, and **no chat call was made for 9d.** Observed: the watchdog re-applied the rule about 40 s later (`watch.jsonl`: `locked`, `reapplied`), and `Check` gave exit 0 with all five rules. That shows the watchdog's repair. It does not show Kaliv's answers on either path.
- Item 11, Ollama update: seen once, during the manual repair, with Kaliv 2.0.21 not running. The watchdog attested `not-locked` twice and `locked` afterwards, and Kaliv was admitted when it was started after that. "Kaliv is refused until a pass gives `locked`" was not observed (see "Ollama's own updater").

Both were listed as passed when Anders decided on 2026-12-13, and the review moved them here afterwards, so his decision does not cover them. The question is put to him in #2545, comment 7673406383. A question is not a decision. Each of the two needs either a pass as written or a decision from Anders that names it, recorded on #2545; while neither exists, it keeps the release on HOLD.

**What the decision of 2026-12-13 is, and is not.** It accepts the dev-channel run as the rig gate before the tag, with the four deviations named in it. It concerns the tag of a release that ships the mechanism off by default. It is not a pass for those four items, it does not cover the two outstanding ones, and it is not an activation decision; see "Before activation".

**Also open:** item 12, the human security approval and the release go.

Two observations that are not part of the gate:

- On that run a refusal was HTTP 403 on the backend path and HTTP 502 on the worker path, with `egress_lock_unverified` in the body of both (#2573). In code the worker path answers 403 since #2573; that has not been run on the rig.
- Removing the lock does not switch a running Kaliv off: a worker started with `KALIV_OLLAMA_EGRESS_LOCK=required` keeps refusing (`no attestation`) until it is restarted.

## Not verified

- IPv6, if the runner has no route (logged as SKIP), and on the rig, which has none.
- IPv4-mapped IPv6 on the rig. CI tests it as a real socket against a fake daemon executable (see "Verified on the Windows CI runner"). On the rig, what can be checked is that the installed rules have the ranges `Check` verifies; the socket test itself has not been run there.
- Ollama's cloud forwarding with a real cloud model (the rig has none; see the deviations above).
- Kaliv in the first minute after a reboot.
- Kaliv's answers while Ollama is updated or repaired, and the update procedure above as written.
- How the clients react to a refusal at runtime. Both paths answer 403 with `reason: egress_lock_unverified`; the worker path answered 502 until #2573, and its stream endpoints carry the reason in the error line. One case is not a 403: a tools turn that has already queued a job or a client action when a later model call of the same turn is refused. The queued work stands, so the turn ends answered, and the refusal is on it as `answer_fallback: egress_lock_unverified` and a `refusal` object with the reason and the detail. In code and unit tests since #2576: the Android and desktop clients recognise the backend path's refusal (403 with `reason: egress_lock_unverified`), show it as a refusal, and do not run the opt-in automatic cloud fallback after it. Every other rig failure before output is still answered from Ollama Cloud when the fallback is on and a cloud key is stored. That includes the model proof's refusals, because `model_unverified` is also what a stopped daemon looks like on that path. On the tools path the clients show the refusal as a refusal, in a sentence of their own, in each of the three forms it can take: a 403 with the reason, the refusal line of the stream, and the refusal carried on an answered turn that had already queued work (#2585). On such a turn the sentence is part of the answer's text, so it is saved with the conversation and is still there when the conversation is opened again. All three come from the worker from #2573 on; against the worker in 2.0.21, which answers 502, nothing changes. Without this the 403 would be explained as the tool layer being switched off, because the apps read every 403 on that path that way. Document chat and voice show it the same way: the refusal line of the document-chat stream, the voice stream's error event, and a 403 on either (the desktop app has no voice client). A save in Viden (a text, a PDF, a photo, a Word document, a presentation or a web page to be indexed) shows it too, on Android, on each of the six ingest routes; the desktop app does not index documents. That sentence is its own: it says that nothing was saved, which holds because the worker writes a source in one transaction when all of it is embedded. It does not say that nothing was sent, because the worker proves the lock again before every batch it embeds, and a photo is read by a model before its text is embedded, so a save can be refused part-way. None of this has been run on the rig or on a device. The fallback is off by default.
- The frozen worker inside an installed appliance (supervisor, installed env file, the user's session). CI runs the packaged exe on its own, started by the test.
- Group Policy.
- The `OverrideBlockRules` check: Windows refuses to create an outbound override rule on the runner, so CI logs SKIP.
- `Package`, `Owner`, `DynamicTarget`, `Authentication`/`Encryption` and the mapping flags are checked but not tampered with in CI.
- Whether the release appliance passes the same `KALIV_OLLAMA_EGRESS_LOCK` to the backend and the worker. The rig run used the dev appliance; this belongs to Stage B on the published bytes.

## Residual risks (owner decision)

- **Three different times:**
  - **Maximum age at admission:** 150 s (+5 s future tolerance). The age is measured at the start of the admission, *before* the live probes, so not necessarily immediately before the network call.
  - **Time to detect a changed firewall policy:** normally the next watchdog pass, about 60 s plus the pass duration. **This assumes the watchdog actually runs and finishes.** If it does not, the attestation goes stale and Kaliv refuses once it is older than 150 s. Until then the previous attestation admits.
  - **Calls already admitted:** they continue for their own duration even if the barrier changes meanwhile. No running call is stopped.

  **150 s is not an upper bound on exposure.** It is the largest age an attestation may have when an admission starts. After a change that only the watchdog can see (the firewall policy), content can still be sent for up to that age, plus the time the live probes and the #2546 proof take, plus the duration of the admitted call. On the backend path the exchange with Ollama is bounded by `RequestTimeout` (120 s by default); the admission call that precedes it has its own bound (5 s) and is not inside that figure. On the worker path `MODELRIG_OLLAMA_TIMEOUT` (600 s by default) is an httpx timeout: it bounds each connect, read, write and pool wait, not the call as a whole, so a stream that keeps producing has no fixed upper bound. `checked_at` is also written when a pass has finished its checks, not when it began, so the state it describes is older than the timestamp by the duration of the pass. D4–D6 accept this.

  The live checks bind the daemon, its listeners, the processes and the installation **per call**, but not the firewall policy itself. Changing that policy requires an administrator.
- **Sequential snapshots:** the live checks are a series of snapshots taken before the connection, not one atomic operation with it. A benign update or restart *can* land between the last snapshot and the connection. The width of that window has not been measured. It applies to every call that is being admitted at that moment, which can be several concurrent ones. Each later admission sees the change and refuses.
- **Every path to Ollama:** chat, tools, stream and embeddings go through `ollama_client.require_local_model`. Media prompt translation (`media_prompt_translation.PromptTranslator.rewrite`), which runs in the worker and in the media executor, asks the same admission for its own endpoint. When refused, it sends nothing and renders the original prompt (P1.16). The backend's direct chat path asks the worker's admission. Memory extraction and embeddings, and RAG, go through the same client.
  - **Not gated: management calls.** The statement "nothing is sent to Ollama unless admitted" covers **inference only** (chat, tools, stream, embeddings, media prompt translation). These routes are outside it:
    - Model list and health (`/api/tags`: worker health, control center, tools, capability probe; backend `/api/v1/models`) and `/api/ps`.
    - `/api/delete` and the backend's `/api/pull`.
    - Unload (`/api/generate` with an empty prompt and `keep_alive: 0`). The backend builds this body itself from Ollama's own model list.

    For the model list, `/api/ps`, pull and delete, the backend does not forward the client's request. Each route sends a request the backend built (`backend/internal/httpapi/models_admin.go`): the upstream path is fixed, the method is the route's (a `GET` route also matches `HEAD`), and there is no query string and no client header. The two list routes send no body. Pull and delete accept a body that is exactly one JSON object with the single key `model`, holding a string that matches `^[A-Za-z0-9._:/-]{1,100}$` (the grammar the worker's own pull and delete tools use), and send `{"model":"<name>"}` as encoded by the backend. A query string on any of the four routes, another key, a repeated key, a value that is not a string, trailing data, or a body over 4096 bytes is refused before anything is sent (400; 413 for the size). Unload reads nothing from the client.

    What remains: these routes are still **not gated** by the admission, and on pull and delete one model name of up to 100 characters from that alphabet is chosen by the client. A pull is a model download, and the daemon sends the name to the registry the name points at, which can be any host (`host/namespace/model`). The firewall blocks that while the lock is on; see #2555. No conversation path was found that uses these routes (read on `cc44ebeb`, 2026-12-13). The request shapes are covered by unit tests and an end-to-end test against a fake daemon; they have not been run on the rig. Accepting this boundary is still a condition before activation.
  - **Private cloud override (P1.17):** `KALIV_CLOUD_ALLOW_PRIVATE=1` has **no effect** while the lock is required. A "private cloud" upstream could be the local daemon itself, reached past the admission. Private and loopback cloud URLs are then refused as for everyone else; public cloud hosts keep working (D1).
- **Unreadable marker:** when the HKLM marker cannot be read, Kaliv refuses unconditionally. Mode and path come from **one** marker snapshot per admission, with no fallback path (P1.15).
- **Worker authenticity (D7):** the backend trusts whatever answers on the worker's loopback address. There is **no worker token**: the worker's only access control is `_loopback_only` (`worker/app/main_impl.py`), the backend builds its worker client without a token (`backend/cmd/modelrig-server/main.go`), and `admitEgress` refuses a worker URL that is not loopback (`loopbackHTTP`). Loopback limits who can reach the worker; it does not authenticate the process that answers. A process impersonating the worker on that port would be a local program with the user's rights, which is out of scope (D3). Such a process could give the backend a false positive admission. That does not change the firewall rules, but the backend's gate is no barrier against that process, and this document claims no protection against local impersonation.
  - What the rig gate verifies for D7: `MODELRIG_WORKER_URL` points at `127.0.0.1`; `KALIV_WORKER_ALLOW_LAN` is not `1`; port 8099 listens on `127.0.0.1` only. All three were observed on the rig on 2026-12-13, on the dev channel and with the installed env file (#2545: the port in comment 7670448672, row 8; the two settings in comment 7670576524, row 8).
  - With `KALIV_WORKER_ALLOW_LAN=1` the worker also answers non-loopback callers. The backend's own check is unchanged, but the worker is then no longer loopback-only.
- **Administrator:** any administrator can change the firewall, forge an attestation or remove the watchdog. What removing the watchdog leads to depends on how (#2556):
  - **A stopped or hung watchdog, marker kept:** the attestation expires, and Kaliv refuses once it is older than 150 s.
  - **`RemoveWatch` with `KALIV_OLLAMA_EGRESS_LOCK=required` in the env:** Kaliv keeps refusing, because there is no attestation.
  - **`RemoveWatch` (complete) with the env unset or `off`:** the lock is deliberately off. That is the administrator's explicit off switch (D9).
- **Local proxy:** a proxy on loopback or on the machine's own NIC address forwards traffic. Alternative daemons on other ports. WSL or containers. DNS (`svchost`).
- **A process outside the installation:** for example a copied `ollama.exe` that does not listen on Kaliv's port.
- **Transient refusal:** a chat is refused if Kaliv reads the attestation in the same instant it is being replaced (fail closed). The next chat is admitted.

## Before activation (conditions from the joint review, 2026-12-13)

2.0.21 ships the mechanism **off**: no bootstrap or appliance script calls `InstallWatch`, `deploy/modelrig.env.example` does not set `KALIV_OLLAMA_EGRESS_LOCK`, and `ACTIVATION_READINESS.md` lists it as unset (read on `cc44ebeb`). On 2026-12-13 Anders accepted the rig run for the tag with four named deviations. Two further deviations (item 9d and the Ollama update) were classified after that decision and are not covered by it; they are outstanding before the tag (see "Run on the rig"). Switching the lock on in an installed appliance is a separate decision with its own go from Anders, and the joint review asks for the following first (#2545, comments 7670576524 and 7670725065). This list is review input; it binds once Anders has signed the review.

1. **Stage B on the published bytes:** the installed appliance (supervisor, installed env file, the user's session) passes the same `KALIV_OLLAMA_EGRESS_LOCK` to the backend and the worker, and both chat paths refuse and recover. This includes rig gate item 9 as written: all four breaks (9a–9d), each confirmed by a Kaliv chat on both paths, with the worker path exercised through the app's screen.
2. **A real cloud model** with a synthetic prompt: it answers before the lock and fails with the lock on, with a positive control (rig gate items 2 and 6 as written).
3. **IPv4-mapped IPv6** as a real socket test, and routed IPv6 if the machine has it. The socket test runs in CI on real Windows Firewall, against a fake daemon executable under the script's own rules (see "Verified on the Windows CI runner"). It has not been run on the rig. Routed IPv6 is tested in CI only when the runner has a route (otherwise it is logged as SKIP), and the rig has none. Whether the CI test meets this condition is the owner's decision.
4. **Reboot:** from before the services start until a fresh `locked` attestation, with refusal and recovery observed on both chat paths.
5. **Client behaviour on a refusal** (403 with the reason on both paths, #2573): no cloud fallback and no retry without a new admission (#2576).
6. **The update procedure** in "Ollama's own updater", run and verified on the rig, including an update that nobody planned (#2574).
7. **The management boundary:** either accepted explicitly by the owner, or the routes get a validated narrow request schema or a gate, including pull, delete and unload. A narrow request schema for the backend's routes is in code (see "Not gated: management calls" under "Residual risks"). The routes are still not gated, and a pull still sends the model name to a registry. Whether that meets this condition is the owner's decision.
8. **Group Policy and `OverrideBlockRules`:** tested in the relevant environment, or explicitly accepted as unverified.

A tool for items 1, 4 and 6: `scripts/ollama_egress_refusal_probe.py`, run on the rig, samples the worker's admission, one backend chat turn and one worker request at a fixed interval, and writes every sample to a file. The operator types a label at each change, and the summary gives the time from that label to the first refusal and to the first admission after it. A request counts as admitted only when the reply has the shape of that route's completed work, not on HTTP 200 alone. It is a record, not a verdict. It does not replace the app's screen in item 1, and its chat turn is a real chat turn. It has been run against the real backend and worker on Linux, where the lock can only be off or refuse; it has not been run on the rig.

Until then the lock stays off in installed appliances, and nothing may claim verified cloud isolation.

## Rig gate (mandatory; release 2.0.21 stays on HOLD until items 1 and 12 are satisfied and every physical requirement in items 2–11 is either passed or covered by an explicit, recorded owner decision for the tag)

Every item is a requirement as written.

- **Items 1 and 12 are mandatory and have no substitute.** The independent SHA-bound review, green CI, the freeze exception, the human security approval and the release go cannot be replaced by an owner decision about deviations.
- **Items 2–11 are the physical requirements.** One that is not met as written is **not passed**, and it is never recorded as a pass. Before the tag it keeps the release on HOLD unless an explicit decision from Anders names it, applies to the tag, and is recorded on #2545.
- **What has been decided:** one such decision exists. On 2026-12-13 Anders accepted the dev-channel run with four named deviations (comment 7670538487). It covers those four deviations for the tag and nothing else. It is not a general rule, and it says nothing about other items or later runs.
- **What that decision does not cover:** item 9d and the Ollama update. Covering either takes a new decision from Anders, recorded on #2545. Without one it keeps the release on HOLD.

The status of each item after the run of 2026-12-13 is in "Run on the rig". Activation has its own conditions; see "Before activation".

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
