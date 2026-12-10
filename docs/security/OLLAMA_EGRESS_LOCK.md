# Ollama egress lock (#2545, decision F option A)

## Purpose

#2546 proves that a model is local before Kaliv sends a conversation to it. That proof is the first barrier. Its residual risk is TOCTOU: a model name can be rebound between the proof and the request.

`scripts/ollama-egress-lock.ps1` is a second barrier that does not depend on Ollama's metadata. Windows Firewall blocks every Ollama executable from every address except loopback.

**Firewall rules existing is not the same as documented isolation.** Only the rig gate below documents isolation.

## Lifecycle (enforced, not only documented)

1. **`Apply`** builds an inventory of executables and creates one outbound block rule per executable. The inventory covers:
   - the installation directory;
   - every running `ollama*` process;
   - the process on Kaliv's Ollama port, with all its descendants.

   Apply is fail-closed. A new generation of rules is created and verified in the effective policy before the old generation is removed. If creation fails, only the partial new generation is removed. If verification fails, both generations are kept. Apply verifies the installation only, because the daemon may legitimately be stopped while rules are written.

2. **`Check -EnvFile <modelrig.env>`** gives the release-gate result.
   - It takes the port from Kaliv's own `MODELRIG_OLLAMA_URL`, using the same parser as the appliance. A non-loopback endpoint, or a `-Port` that disagrees with it, gives exit 2.
   - It passes only when the installation is locked AND exactly `<OllamaDir>\ollama.exe` listens on that port, on `127.0.0.1` or `::1` only. If no daemon is running, the result is "not ok".
   - The output lists the full `inventory`.
   - `-Offline` checks the installation only and says so in `scope`.

3. **The watchdog (`InstallWatch`)** is a SYSTEM scheduled task that runs at startup and every minute.
   - It runs a copy of the script from a directory that only SYSTEM and Administrators can change.
   - Each pass (`Watch`) runs the check against the env file:
     - If the lock is broken, it re-runs Apply.
     - If the lock still cannot be verified, it **stops every Ollama process**. That covers a firewall profile that is off, a policy that ignores local rules, a reparse point, an unresolvable process, a foreign process on Kaliv's port, and a non-loopback endpoint in the env file.
   - Kaliv then gets no answer, so no sensitive inference runs, until the barrier is verified again.
   - Every action is logged to `watch.jsonl`, and the latest state to `last.json`.

**Model downloads (`ollama pull`) are out of 2.0.21 scope** (follow-up issue). The procedure until then:

1. Stop Kaliv.
2. Run `RemoveWatch`.
3. Remove the rules or pull on another machine.
4. Run `Apply`.
5. Run `InstallWatch`.
6. Run `Check -EnvFile …` (exit 0) before Kaliv is started again.

This procedure is operator-enforced, not technically enforced.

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
- **Watchdog, as a real SYSTEM task:**
  - Only SYSTEM and Administrators can change its directory.
  - First pass: `locked-idle`.
  - A locked daemon is left running.
  - A disabled rule is repaired (`reapplied`).
  - A profile that is off stops Ollama.
  - A non-loopback endpoint stops Ollama.
  - The log is written.
  - `RemoveWatch` cleans up.
- **Measured:** connections to the machine's own NIC address are not blocked. That traffic is local to the host. It is a residual, see below.

## Not verified

- IPv6, if the CI runner has no route (logged as SKIP). IPv4-mapped IPv6.
- A real Ollama daemon and its runners, including the tray app (`ollama app.exe`) restarting a daemon the watchdog has stopped.
- Group Policy. `Check` reads the effective policy, but CI has no GPO.
- The `OverrideBlockRules` check. Windows refuses to create an outbound override rule on the runner ("The parameter is incorrect"), so CI logs SKIP.
- `Package`, `Owner`, `DynamicTarget`, `Authentication`/`Encryption` and the mapping flags are checked, but are not tampered with in CI.

## Residual risks (bypass classes the firewall does not cover)

- **Watchdog window:** up to one minute between a change and the next watchdog pass, for example an Ollama update with a new runner. The barrier is not checked per request.
- **Local proxy:** a proxy on loopback or on the machine's own NIC address forwards traffic.
- **Alternative daemon:** an Ollama daemon on a port Kaliv is not configured to use.
- **WSL or containers:** inference running in WSL or a container.
- **DNS:** lookups are made by the system's DNS client (`svchost`).
- **Administrator:** any administrator can change the firewall policy, remove the watchdog, or change the env file. The watchdog reacts within a minute to everything except its own removal.
- **Stale env file:** the env file is read at every watchdog pass, but a running backend uses the value it started with until it restarts.

## Rig gate (mandatory; release 2.0.21 stays on HOLD until all items pass)

1. An independent SHA-bound ACCEPT on this PR. CI and the Windows contract are green.
2. Before the lock, as a positive control: a cloud model (`*-cloud`) answers a synthetic test prompt through `127.0.0.1:11434`.
3. `Apply`, then `InstallWatch -EnvFile <appliance>\modelrig.env`, then `Check -EnvFile …` give exit 0. `inventory` matches the real daemon, all runners and `ollama app.exe`.
4. `Check` shows no `profile_problems`, `override_block_rules`, `unknown_processes` or `runtime_problems`, and `endpoint` is Kaliv's actual `MODELRIG_OLLAMA_URL`.
5. The same synthetic prompt to the cloud model now fails. A local model still answers.
6. An external LAN address is blocked for Ollama, while a control process reaches it. IPv6 and IPv4-mapped IPv6 are tested where the rig supports them.
7. Neither `Check` nor `netstat -ano` shows an unauthorised local proxy or an alternative Ollama daemon.
8. Lifecycle:
   - Disable a rule: the watchdog repairs it within 2 minutes (`watch.jsonl`).
   - Switch the Public profile off: Ollama is stopped, and does not answer until the profile is on and the next pass is `locked`.
   - Record whether `ollama app.exe` restarts the daemon, and what the watchdog does about it.
9. Apply failure: `Apply -FailAfterRules 1` gives exit 1, and `Check` still gives exit 0 with the old rules.
10. After a reboot (the watchdog's first pass) and after an Ollama update, `Check -EnvFile …` gives exit 0, after re-Apply if needed.
11. A Kaliv conversation with a local model works while the lock and the watchdog are on.
12. A human security approval is given, and Anders gives an explicit merge and release go.
