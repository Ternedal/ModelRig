# Ollama egress lock (#2545, decision F option A)

## Purpose

#2546 proves that a model is local before Kaliv sends it a conversation. That proof is the first barrier. Its residual risk is TOCTOU: a model name can be rebound between the proof and the request.

`scripts/ollama-egress-lock.ps1` adds a second barrier that does not depend on Ollama's metadata. Windows Firewall blocks every Ollama executable from every address except loopback. A cloud-tagged model therefore cannot reach its upstream.

**Firewall rules existing is not the same as documented isolation.** Only the physical rig gate below documents isolation.

## Modes

| Mode | What it does | Fail-closed behaviour |
|---|---|---|
| `Apply` | Inventories the executables: everything installed under `-OllamaDir`, every running `ollama*` process, and the process listening on `-Port` together with its children. It then creates one outbound block rule per executable. | New rules are created and verified in the effective policy before the old rules are removed. If creation fails, only the partial new rules are removed. If verification fails, both the old and the new rules stay. |
| `Check` | Checks the effective policy (`ActiveStore`), see below. | A reparse point, an unreadable process path or a missing directory gives exit 2, never "locked". |
| `Pull` | Pulls a model through a temporary copy of `ollama.exe` that is not covered by any rule. The copy serves on a random loopback port and is stopped and deleted afterwards. | Refuses unless `Check` passes first, and runs `Check` again afterwards. The daemon Kaliv uses stays locked the whole time. There is no "open" mode. |

`Check` passes only when all of these hold:

- Every inventoried executable is covered by a rule.
- No rule in the group is restricted. A rule counts as restricted if it is disabled, not a block rule, not outbound, limited to some profiles, has a local address, has a protocol or port, has an interface or interface type, has a service, has local users, remote users or remote machines, or is missing one of the remote ranges.
- Every firewall profile is on, and none is set by policy to ignore local rules.
- The `mpssvc` service is running.
- No enabled outbound Allow rule has `OverrideBlockRules`.

## Verified on the Windows CI runner

Evidence comes from the `test-windows-tool-isolation` job of the PR. Each verified fact is bound to the SHA of the PR's CI run.

- With the lock applied, `ollama.exe` and the runner cannot reach the internet. At the same moment, the unmodified system `curl.exe` can. That control shows the block comes from the rule and not from the network.
- Loopback works while locked.
- Every restriction listed above makes `Check` fail, and `Apply` repairs it.
- A junction is refused, and the existing rules are left untouched.
- A running `ollama.exe` outside the directory, and the process on `-Port`, are reported as uncovered. `Apply` covers the running process.
- **Measured behaviour:** connections to the machine's own NIC address are not blocked. That traffic never leaves the host, so it is not egress. It belongs to the same residual class as a loopback proxy.

## Not verified (assumptions)

- **IPv6:** blocking is verified only when the runner has an IPv6 route. Otherwise the CI run logs it as SKIP.
- **IPv4-mapped IPv6:** not tested.
- **Real Ollama:** the daemon and its runners have not been tested, and neither has `Pull` end to end. It is an assumption that `ollama.exe serve` starts from a copy without `lib/`, and that the main daemon sees the pulled model without a restart.
- **Group Policy:** managed policy has not been tested. `Check` reads the effective policy, but CI has no GPO.
- **Mid-creation failure:** a failure in the middle of rule creation has not been provoked.

## Residual risks (bypass classes the firewall does not cover)

- **Local proxy:** a proxy on loopback or on the machine's own NIC address forwards traffic.
- **Process outside the inventory:** a process outside the directory that is neither named `ollama*` nor running on `-Port` when `Check` runs. An Ollama update or a new runner after `Check` is caught by the next `Check`, not continuously.
- **Alternative daemon:** an Ollama daemon on another port that Kaliv is not configured to use. This includes `Pull`'s temporary daemon while it is running. It is loopback-only, but any local process could use it during the pull.
- **WSL or containers:** inference running in WSL or a container.
- **DNS:** DNS lookups are made through the system's DNS client (`svchost`), not by Ollama.
- **Administrator:** any administrator can change the firewall policy.

## Rig gate (mandatory; release 2.0.21 stays on HOLD until it passes)

1. All P1 findings are fixed, and the PR has an independent SHA-bound ACCEPT.
2. CI and the Windows contract are green.
3. On the rig, `Apply` and then `Check` give exit 0. The `executables` list matches the real Ollama processes: daemon, runners and `ollama app.exe`.
4. The effective policy is confirmed by `Check` (exit 0) with no `profile_problems` and no `override_block_rules`.
5. A physical block test passes: with Ollama running, a cloud model (`*-cloud`) is requested directly against `127.0.0.1:11434` and fails. A local model still answers. IPv6 is tested if the rig has it.
6. A Kaliv conversation with a local model works while the lock is on.
7. `Pull -Model <local model>` gives exit 0, and `Check` gives exit 0 afterwards.
8. A human security approval is given, and Anders gives an explicit merge and release go.
