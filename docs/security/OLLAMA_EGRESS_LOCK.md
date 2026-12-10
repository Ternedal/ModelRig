# Ollama egress lock (#2545, decision F option A)

## Purpose

#2546 proves that a model is local before Kaliv sends a conversation to it. That proof is the first barrier, and its residual risk is TOCTOU: a model name can be rebound between the proof and the request.

`scripts/ollama-egress-lock.ps1` is a second barrier that does not depend on Ollama's metadata. Windows Firewall blocks every Ollama executable from every address except loopback.

**Firewall rules existing is not the same as documented isolation.** Only the rig gate below documents isolation.

## Modes

| Mode | What it does |
|---|---|
| `Apply` | Builds an inventory of executables: the installation directory, every running `ollama*` process, and the process on `-Port` with all its descendants. It creates one outbound block rule per executable. A new generation of rules is created and verified in the effective policy before the old generation is removed. If creation fails, only the partial new generation is removed. If verification fails, both generations are kept. |
| `Check` | **Runtime, the release-gate result.** The installation is locked, and exactly `<OllamaDir>\ollama.exe` listens on `-Port`, on `127.0.0.1` or `::1` only. If no daemon is running, the result is "not ok". |
| `Check -Offline` | Checks the installation only. The output carries `scope: installation only (offline; not a release-gate result)`. |
| `Pull` | Downloads a model **without any Ollama process**. PowerShell fetches the manifest and blobs from `https://registry.ollama.ai`, checks the SHA-256 and size of every blob, and writes the blobs and then the manifest via temporary file plus rename. Cloud-tagged names are refused, using the same rule as `is_cloud_tagged` in `worker/app/local_model.py`. No inference server is started, and the lock is never lifted. |

**"Installation locked"** means all of the following hold in `ActiveStore`:

- every inventoried executable has a complete block rule;
- no rule in the group is restricted by any filter (see the test list);
- every firewall profile is on, and none ignores local rules by policy;
- `mpssvc` is running;
- no enabled outbound Allow rule has `OverrideBlockRules`;
- no inventoried path contains a reparse point;
- no running Ollama process or port listener has an unresolvable path.

Each of these failures gives "not ok" (exit 1). A reparse point in the installation directory gives exit 2.

## Verified on the Windows CI runner

Evidence: the Windows contract in the `test-windows-tool-isolation` job, bound to the CI run of the PR head.

- **Egress blocked, with controls:** with the lock applied, the daemon executable (a Python copy), the app (`ollama app.exe`) and the runner cannot reach the internet. In the same moment, an unmodified control process can.
- **Loopback works:** loopback traffic, and a daemon serving on loopback, work while locked.
- **Runtime binding:**
  - No daemon running gives "not ok".
  - The expected daemon on loopback gives "ok".
  - The daemon on `0.0.0.0` gives "not ok".
  - A different process on the port gives "not ok", for both wrong identity and uncovered.
- **Tamper matrix:** `Check` refuses each of these, and `Apply` repairs it. A tamper that Windows refuses to apply is logged as SKIP and is not counted.
  - remote port/protocol
  - profile
  - disabled
  - remote range
  - local address
  - interface type
  - service
  - local user
  - platform
  - ICMP type
- **Surrounding policy:** a profile switched off gives "not ok".
- **Reparse points:** a junction in the installation is refused, and the existing rules are left untouched. A process started through a junction gives "not ok".
- **Running process outside the installation:** reported as uncovered, and `Apply` covers it.
- **Pull:**
  - Correct blobs and manifest are written, and verified blobs are reused.
  - A blob with the wrong bytes gives exit 1, with no manifest and no partial files.
  - Cloud-tagged names, a foreign registry and an invalid name are refused.
- **Measured:** connections to the machine's own NIC address are not blocked. That traffic is local to the host. It belongs to the same residual class as a local proxy, see below.

## Not verified

Each of these is a rig-gate item or a known gap:

- IPv6, if the CI runner has no route (logged as SKIP). IPv4-mapped IPv6.
- A real Ollama daemon and its runners. `Pull` against the real registry: anonymous access, the manifest format, and whether the main daemon sees the model without a restart.
- Group Policy. `Check` reads the effective policy, but CI has no GPO.
- The `OverrideBlockRules` check: Windows refuses to create an outbound override rule on the runner ("The parameter is incorrect"), so CI logs SKIP. The check is implemented but not exercised.
- A failure in the middle of rule creation (fail-closed by construction, not provoked).
- `Package`, `Owner`, `DynamicTarget`, `Authentication`/`Encryption` and the mapping flags are checked by `Check`, but CI only tests them where Windows allows the tamper.

## Residual risks (bypass classes the firewall does not cover)

- **Local proxy:** a proxy on loopback or on the machine's own NIC address forwards traffic.
- **Unseen process:** a process outside the installation that is neither named `ollama*` nor on `-Port` when `Check` runs. An update or a new runner after `Check` is only caught by the next `Check`.
- **Alternative daemon:** an Ollama daemon on another port that Kaliv is not configured to use.
- **WSL or containers:** inference running in WSL or a container.
- **DNS:** lookups are made by the system's DNS client (`svchost`), not by Ollama.
- **Administrator:** any administrator can change the firewall policy.

## Rig gate (mandatory; release 2.0.21 stays on HOLD until all items pass)

1. An independent SHA-bound ACCEPT on this PR. CI and the Windows contract are green.
2. Before the lock, as a positive control: a cloud model (`*-cloud`) answers a synthetic test prompt through `127.0.0.1:11434`.
3. `Apply` and then `Check` (runtime, without `-Offline`) give exit 0. The inventory matches the real daemon, all runners and `ollama app.exe`.
4. `Check` shows no `profile_problems`, `override_block_rules`, `unknown_processes` or `runtime_problems`.
5. The same synthetic prompt to the cloud model now fails. A local model still answers.
6. An external LAN address is blocked for Ollama, while a control process reaches it. IPv6 and IPv4-mapped IPv6 are tested where the rig supports them.
7. Neither `Check` nor `netstat -ano` shows an unauthorised local proxy or an alternative Ollama daemon.
8. `Pull -Model <local model>` gives exit 0, the model works in Ollama, and `Check` gives exit 0 afterwards.
9. A Kaliv conversation with a local model works while the lock is on.
10. After a reboot and after an Ollama update, `Check` is run again. After the update, `Apply` must be run again first.
11. A human security approval is given, and Anders gives an explicit merge and release go.
