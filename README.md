# ModelRig

[Download Kaliv](https://kaliv.dk/download.html) · [Release history](https://github.com/Ternedal/ModelRig/releases) · [Unified plan](https://github.com/Ternedal/ModelRig/issues/2264#issuecomment-8235593237)

A local-first AI platform: run models on your own hardware via Ollama, reach them
from a desktop app (**Kaliv** on Windows), an Android phone (**Kaliv**), and the **Kaliv VR** OpenXR client, with
Danish voice (ASR→LLM→TTS, streamed sentence-by-sentence), RAG document ingest
(pdf/docx/pptx/html/photos), a confirmation-gated tool layer, and an optional
Ollama Cloud brain for when local isn't enough. The backend keeps the ModelRig
name; everything user-facing is Kaliv.

## Product definition

**Kaliv is a local-first embodied AI platform that combines persistent cognitive
state, replaceable model reasoning, memory, voice, tools and a source-derived
digital body across desktop, mobile and VR.** ModelRig is the backend/control
plane; Kaliv is the user-facing system.

The LLM is deliberately replaceable rather than being the persistence or identity
authority. Persistent cognitive state, VoiceRig, BodyRig and the clients keep
separate ownership boundaries. Consciousness Core is the landed, default-off
architecture for persistent SelfState/WorldState, temporal continuity, sleep/wake
and bounded cognitive cycles. Its production activation remains false and its
runtime paths stay behind explicit opt-in gates.

```mermaid
flowchart LR
    VIS["VisionRig\nPerceptionEvent/v4 · scene/depth/IR\nPhysical perception passed for v2.0.23"] -.-> ADM["Vision admission\nloopback-only · default-off"]
    ADM -.-> WE["WorldEvidence\nepistemic_status=inferred"]
    WE -.-> CC["Consciousness Core\nSelfState · WorldState · time · sleep/wake\nC31 lived continuity\nLANDED · DEV ACTIVE / release default-off"]

    CC <--> TE["External ThoughtEngine\nreplaceable cognitive capability"]
    TE <--> LLM["Replaceable LLM\nlocal / explicit cloud"]
    CC -. "bounded guidance / state" .-> MR["ModelRig\nmemory integration · tools · semantic intent"]
    CC -. "intentions" .-> A3["Agent 3\ngated execution"]
    CC -. "experience / recall refs" .-> M4["Memory 4\ndurable autobiographical memory"]

    MR -->|BodyCue| BR["BodyRig\nPhotoreal V2 · body identity · Motor State\ndigital-twin authority · physical gates pending"]
    MR <--> VR["VoiceRig\nvoice/audio + timing authority\nPhysical voice test passed for v2.0.23"]

    subgraph K["Kaliv product surfaces"]
        KA["Kaliv Android"]
        KD["Kaliv Desktop"]
        KVR["Kaliv VR"]
    end

    MR --> KA
    MR --> KD
    MR --> KVR
    BR --> KVR
    VR --> KVR
    SP["SkyPlayer-Engine\nXR/media primitives"] --> KVR

    classDef dormant stroke-dasharray:6 4;
    class CC,ADM,A3 dormant;
```

## Kaliv V1 and Unified

[Kaliv 2.0.23](https://github.com/Ternedal/ModelRig/releases/tag/v2.0.23) shipped on 25 December 2026.
On 27 December the [operator recorded all seven V1 checks as passed](https://github.com/Ternedal/ModelRig/issues/2275#issuecomment-8117607579).
They cover the pinned software, lifecycle continuity, physical perception, voice,
latency, recovery and repository authority. The [rig log](docs/RIGDAG_V1.md)
records the procedure and retries. The result belongs to those four revisions.
Production activation remained off. The experimental reasoning route produced
one reply in four turns. Passing the timing check says nothing about answer quality.

[ADR-SYS-001](docs/system/ADR-SYS-001_V1_AND_EMBODIED_RELEASES.md) reserves
physical likeness, digital twin M6 and the live Android body for Kaliv Embodied.

### What changed after the release

At [the 31 December checkpoint](https://github.com/Ternedal/ModelRig/tree/d28ac93b66c051c6021c324c745e19fb139a95f4),
the next user test was to start a conversation on Windows and continue it on
Android. The [Unified plan](https://github.com/Ternedal/ModelRig/issues/2264#issuecomment-8235593237) distinguishes that first usable version
from completion across all clients.

| Area | In the development code | Evidence still needed |
|---|---|---|
| [Conversations](docs/system/UNIFIED_U1_CONVERSATION_AUTHORITY.md) | The rig can hold conversations for authorised devices. Clients handle retries and deletions. | Resume after disconnect and restart, revoke access and verify deletion on the other device. |
| [Personal memory](docs/system/UNIFIED_U2_PERSONAL_MEMORY.md) | [Per-device grants](https://github.com/Ternedal/ModelRig/pull/2744), store isolation and [backup retention](https://github.com/Ternedal/ModelRig/pull/2769). Off by default. | [Synthetic two-device trial](docs/RIGDAG_HUKOMMELSE.md) and [conversation backup and restore](https://github.com/Ternedal/ModelRig/pull/2789). |
| [Android](android/README.md) | Search messages, identify cloud replies and [resume the last chat](https://github.com/Ternedal/ModelRig/pull/2791). | Check phone and tablet layouts, rotation and attachment controls on hardware. |
| Tasks and voice | The plan calls for task handover and [consistent spoken and typed replies](https://github.com/Ternedal/ModelRig/pull/2792). | Demonstrate permissions, resumption and consistent behaviour on the target devices. |

See **[docs/KALIV_SYSTEM_DEFINITION.md](docs/KALIV_SYSTEM_DEFINITION.md)** for
the canonical whole-system definition, authority map, cognitive-continuity model,
embodiment model and evidence-state vocabulary.

The other Kaliv repositories (VoiceRig, BodyRig, VisionRig, LanguageRig,
KalivNexus, KalivHub, SkyPlayer-Engine and the kaliv.dk site) and the contract
each of them has with ModelRig are listed in
**[docs/KALIV_ECOSYSTEM.md](docs/KALIV_ECOSYSTEM.md)**. The index of everything
under `docs/` is **[docs/README.md](docs/README.md)**.

Current version: see `VERSION`. For what actually exists right now — tools with their
risk/sensitivity, the dormant switches and their defaults, design-doc status — see
**CURRENT_STATE.md**, which is GENERATED from the code and CI-checked for drift.

For body-domain ownership, standalone **`Ternedal/BodyRig` is the authority** for
`.mrbody`, BodyPrint, Movement Identity, Motor State and body realization semantics.
ModelRig owns reasoning and semantic BodyRig-facing intent; its internal `bodyrig`
package and mirrored contracts are compatibility/integration consumers. See
`docs/BODYRIG_AUTHORITY.md`.

**The 2.0 line (August 2026)** rebuilt the Android client against a design
authority (`docs/design/DDR-001`, tokens generated from a single JSON source)
and added the things a phone-first client actually needs:

- **QR pairing** — the rig draws the code, the phone scans it. The link never
  carries a token and never pairs by itself: it shows you the host, and only
  then do you connect.
- **In-app updates** — the app reads the `releases/latest` redirect and offers
  `kaliv-latest.apk`. No API, no token, strict semver.
- **Share to Kaliv** — a share lands in a choice, not an action. Nothing is
  indexed because you tapped Share.
- **Answer citations** — "show what was read" lists the retrieved chunks with
  their match scores. It deliberately does NOT claim which sentence used which
  chunk; that link does not exist in the model, so asserting it would be a guess
  dressed as evidence.
- **Offline queue** — write while the rig is away. A queued message is never
  sent by itself when the rig returns.
- **Per-source on/off** in Knowledge, plus first-run onboarding that says out
  loud that the models run on your own machine.

Earlier lines: streaming voice, a self-supervising appliance mode (autostart +
crash-restart + update-with-rollback), and a multi-step agent with human-gated
writes.

## Current implementation architecture

```mermaid
flowchart TB
    subgraph Clients["Kaliv clients"]
        direction LR
        Desktop["Desktop"]
        Android["Android"]
        KalivVR["VR / OpenXR"]
    end

    subgraph ModelRig["ModelRig — control plane"]
        direction TB
        Go["Go backend :8080<br/>pairing · auth · routing"]

        subgraph Worker["Python worker :8099"]
            direction TB

            subgraph Cognition["Cognition + continuity"]
                direction LR
                CC["Consciousness Core<br/>SelfState · WorldState · time · sleep/wake<br/>LANDED · DEV ACTIVE"]
                M4["Memory 4<br/>autobiographical memory authority"]
                A3["Agent 3<br/>planning + gated execution<br/>DORMANT"]
                A4["Agent 4<br/>campaign / read architecture<br/>DORMANT"]
            end

            subgraph Services["Runtime services"]
                direction LR
                RAG["RAG + voice pipeline"]
                Tools["Tools<br/>approval gate"]
                Sched["Scheduler"]
                BC["BodyCue<br/>integration boundary"]
            end
        end
    end

    subgraph State["Local model + state"]
        direction LR
        Ollama["Ollama<br/>replaceable LLM + embeddings"]
        CoreState["Continuity store<br/>atomic SelfState / lifecycle files"]
        DB[("SQLite<br/>RAG · memory · audit · schedules")]
    end

    subgraph Authorities["Independent authorities / engines"]
        direction LR
        Voice["VoiceRig<br/>voice + timing<br/>physical test passed for v2.0.23"]
        Vision["VisionRig<br/>PerceptionEvent/v4 · scene/depth/IR<br/>physical test passed for v2.0.23"]
        BodyRig["BodyRig<br/>Photoreal V2 · body identity + Motor State<br/>physical likeness/acceptance pending"]
        Sky["SkyPlayer-Engine<br/>XR / media"]
    end

    subgraph Operations["Appliance + development"]
        direction LR
        Sup["Supervisor"]
        Upd["Updater"]
        Dev["DevControl<br/>DORMANT"]
    end

    Desktop --> Go
    Android --> Go
    KalivVR --> Go

    Go --> RAG
    Go -. "gated" .-> CC
    Go -. "gated" .-> M4
    Go -.-> A3
    Go -.-> A4

    CC <--> Ollama
    CC <--> CoreState
    CC -. "recall / experience candidates" .-> M4
    CC -. "intentions" .-> A3
    CC -. "body intent / feedback" .-> BC

    M4 <--> DB
    A3 --> M4
    A3 --> Tools
    Sched --> Tools
    Tools --> DB
    Sched --> DB
    RAG <--> Ollama
    RAG <--> DB

    RAG <--> Voice
    Vision -. "default-off inferred WorldEvidence" .-> CC
    BC <--> BodyRig
    BodyRig --> KalivVR
    Voice --> KalivVR
    Sky --> KalivVR

    Sup --> Go
    Sup --> Worker
    Upd -. "release / rollback" .-> Sup

    classDef focus stroke-width:3px;
    classDef dormant stroke-dasharray:6 4;
    classDef external stroke-dasharray:2 4;

    class CC focus;
    class CC,A3,A4,Dev dormant;
    class Voice,Vision,BodyRig,Sky external;
```

### Perception-to-continuity path

VisionRig does not write identity, durable memory or actions. Its current
Consciousness Core integration is an explicit bounded evidence path:

```mermaid
flowchart LR
    Sensor["VisionRig sensor / source"]
    PE["PerceptionEvent/v4"]
    Gate["Loopback admission gate\nKALIV_CONSCIOUSNESS_VISIONRIG_ENABLED=1"]
    WE["WorldEvidenceEvent\ninferred · provenance-bound"]
    WS["Transient WorldState"]
    Attn["world_change attention candidate"]
    Loop["C31 lived-continuity supervisor\ndefault-off"]
    Cycle["Bounded cognitive cycle"]
    TE["External ThoughtEngine"]
    Out["Guidance / semantic intent"]

    Sensor --> PE
    PE -.-> Gate
    Gate --> WE
    WE --> WS
    WS --> Attn
    Attn -. "existing supervisor policy" .-> Loop
    Loop -.-> Cycle
    Cycle <--> TE
    Cycle --> Out
```

The admission path performs **zero model calls** by itself. It only adds bounded,
inferred evidence and an attention candidate; existing Consciousness Core policy
decides whether a later cognitive cycle is allowed to run.

The diagram is intentionally architectural rather than exhaustive: **solid lines**
show normal runtime/data relationships, while **dashed lines** show gated,
dormant or advisory paths. Consciousness Core is deliberately central to
continuity and cognition, but it does not absorb the authorities around it:
Memory 4 owns durable autobiographical memory, Agent 3/tools own execution,
BodyRig owns body identity and realization, VoiceRig owns voice/timing, and
VisionRig owns visual sensing/perception while ModelRig admits only bounded,
non-authoritative inferred evidence into Consciousness Core.

Consciousness Core is landed on `main`. The **development appliance explicitly
opts in** to Core, supervisor, normal-chat admission, exact-event cognition,
bounded response guidance and VisionRig admission. The dev channel also enables the
bounded lived-continuity path: sleep/wake, liveness evidence, policy checkpoints
and scheduler-driven autonomous cognition for admitted non-user events. Completed
cycles establish reference-only lived-continuity evidence, and the following
cycle receives trusted local day-phase and session-elapsed present context. The
default policy is capped at four automatic cognitive steps per five-minute
window with a 30-second cooldown; user turns, operator signals and tool results
cannot autonomously trigger it. Before runtime startup it also
ensures a durable SelfState exists for the already-selected approved Person
Revision; it never creates or activates a Person and refuses identity/revision
drift. Source/release defaults remain fail-closed (`0`) and
`production_activation` remains false. This is deliberate: the development rig
can exercise the full cognitive path without silently promoting the same authority
into a signed release. A loopback-only
`/experimental/consciousness/status` surface reports only activation/readiness
booleans and aggregate cycle count, and the dev launcher requires it to confirm
a mounted live session before declaring startup successful. The same dev launcher
also starts the sibling `VisionRig` checkout by default and forces its ModelRig
publisher to the loopback worker. VisionRig `main` reports
`PerceptionEvent/v4`; ModelRig's admission adapter remains backward-compatible
with v3, while the dev-appliance readiness gate now requires the current v4
health contract before startup is declared green.

**Two cloud roads, and they are not the same thing.**

```mermaid
flowchart LR
    subgraph R1["Road 1 — no tools exist on this road. Nothing to bypass: there is no door."]
        K1["Kaliv"] --> C1["Ollama Cloud"]
    end
    subgraph R2["Road 2 — /tools/chat with cloud_key: cloud proposes, the gate decides, you approve writes"]
        K2["Kaliv"] --> G2["Go"] --> W2["Worker<br/>(the gate lives here)"] --> C2["Ollama Cloud"]
    end
```

Embeddings NEVER go to the cloud. `oc.embed()` has no `base_url` and no
`api_key` parameter, so the RAG index cannot be built over the network —
enforced by the signature, not by a runtime check. Only the LLM step can leave
the rig, and only with the toggle on. When a cloud model proposes a write, the
card says who asked: *"Cloud-modellen foreslår: …"*

**Voice** — audio never leaves the house. ASR (faster-whisper, CUDA) and TTS
(Piper, Danish) always run on the rig. Only the transcribed question may go to
the cloud, and only with the toggle on. Earlier voice turns stay on the rig: the
worker drops them for any cloud request, whatever the client sends
(`tests/worker_voice_cloud_history_wire.py` checks the body that leaves).

**Agent 4** — the campaign/read stack now extends beyond the original A4-14
summary. The foundation, product-read and immutable snapshot-authority software
is on `main`, while the runtime remains deliberately dormant and default-off.
The production-shaped surface is read-only, backend-proxied, requires a paired
device plus explicit `agent4:read`, and composes the narrow A4-21 read context
rather than exposing lifecycle/scheduler/resource/handoff/recovery mutation.
A4-19 snapshot-bound paging and A4-20 stale-response invalidation protect the
read product; A4-25a–e establish server-side immutable snapshot authority and
Android snapshot/race handling. **A4-25f remains a separate physical
Windows+Pixel qualification campaign followed by a human GO/NO-GO; CI does not
stand in for that evidence.** See `docs/AGENT_4_IDENTITY.md`,
`docs/AGENT_4_A4_25_SERVER_SNAPSHOT_AUTHORITY.md` and the physical runbooks.

Its architecture is fixed by ADR before behaviour ships; storage must not know
subscribers, and application-driven polling is forbidden. Those boundaries are
not prose alone: CI gates scan the package on every run
(`AGENT_4_ARCHITECTURE_DECISIONS.md` remains the decision authority).

**DevControl / KalivDev** — DC-L01 through **DC-L14 are landed on `main`** as a
separate dormant authority chain for controlled local self-development. The
core includes task/scope authority, Windows containment, signed physical-evidence
contracts, verified local execution, trusted local-only Git, semantic review,
one-time authorization/recovery, local-only candidate materialization and final
package/authority closure. It still has **no normal Kaliv product entrypoint,
no non-empty default registry/catalog and no remote Git/GitHub mutation,
merge/release/deploy authority**. DC-L15 is the fresh physical I0b campaign and
human decision packet; DC-L16 is the later, tightly allowlisted product pilot.
`docs/devcontrol/dc-l14/independent-review-verdict.md` also records that an
independent human DC-L14 verdict has not been recorded; do not synthesize one
from merge status. See `devcontrol/README.md`.

**BodyRig boundary** — `Ternedal/BodyRig` is the source of truth for `.mrbody`,
BodyPrint, Movement Identity, Motor State and body realization. ModelRig owns
semantic assistant intent and BodyRig-facing cue production. The internal
`bodyrig` package and mirrored schemas are compatibility/integration layers, not
a second product authority. See `docs/BODYRIG_AUTHORITY.md`.

**Tools** — the model proposes; the gate decides. Reads run. Writes stop at a
confirmation card and execute the arguments that were shown: the worker parks
them, so no client can alter them after approval. *Risk* decides whether a
human is asked, not origin. Reads may chain within a turn (bounded) so the model
can gather before answering; a write always stops for a human confirmation and is
never chained unapproved — even after an approved write, a subsequent write gets
its own card. Off by default (`KALIV_TOOLS_ENABLED=1`).
See `KRAVSPEC_V5_TOOLS.md`.

**The Go server holds no tool gate.** It owns pairing, tokens, rate limiting, a few
fail-soft system endpoints and closed route allowlists, and proxies the rest;
gate, whitelist and audit live in the worker, so an old or tampered client cannot find a friendlier backend.

Desktop cloud fallback requires an explicit opt-in and a cloud key. A key alone
does not enable it. See [data flow and cloud settings](SECURITY.md).

- **backend/** — Go, stdlib only. Device pairing (short `XXXX-XXXX` codes) →
  hashed bearer tokens, device list + **revoke**, brute-force **rate limiting** on
  claim, then reverse-proxies chat/models to Ollama (streaming) and RAG to the
  worker. Auth is loopback-free.
- **worker/** — Python FastAPI. RAG: **chunk** (overlapping) → embed via Ollama →
  SQLite → cosine retrieval → optional synthesis, plus **streaming RAG chat**
  (retrieve + stream the answer). Source management: list, stats, delete, filter.
  Ingest is **atomic**: every embedding is computed before anything is deleted,
  and the replace plus all inserts run in one `BEGIN IMMEDIATE` transaction, so a
  failed embed can no longer leave a source half-replaced. The corpus is **bound
  to the model that built it** (`corpus_meta`), and a query under a different
  model or dimension **fails closed with a named error** instead of returning
  nothing — silence that looks like "no relevant sources" is the one answer a
  disconnected index must never give.
- **vr/** — Kaliv VR (Unity/OpenXR, Quest). First-party ModelRig client using the same pairing/bearer/chat contracts as Android/Desktop, with reusable XR/media mechanics supplied by `Ternedal/SkyPlayer-Engine`.
- **desktop/** — Compose Desktop (JVM). **Streaming** chat with local-first +
  Ollama Cloud fallback, model picker, branded UI.
- **android/** — Compose Android V1. Talk to your **rig** (backend → local models
  + RAG) **or directly to Ollama Cloud** (no rig needed). Material 3 dark UI,
  dependency-free **Markdown** rendering (code blocks + copy), Keystore-encrypted
  cloud key. Source — build locally (an APK ships on the GitHub release).
- **tools/** — `modelrig-cli.py`, a dependency-free reference client (pair, chat,
  RAG, device mgmt, `doctor` health check, token `rotate`). Runnable today; used
  to drive the e2e test.
- **tests/** — worker unit + RAG tests, backend smoke + V1 tests, and an
  end-to-end integration test. `sh tests/run_tests.sh` runs a 7-file smoke subset; `bash scripts/ci_local.sh` runs what CI runs (and says what it skips).
- **deploy/** — env reference, a Windows launcher (`run-windows.ps1`), and systemd
  units for running the worker + backend as services.
- **scripts/** — the tooling CI depends on. Generators that own a document
  (`activation_readiness.py`, `current_state.py`, `route_inventory.py`,
  `design_tokens.py`) each have a `--check` that fails on drift, so the
  generated files cannot silently diverge from their source. Also the one-click
  operators for rig days, including `workflow_baseline_one_click.py --check`,
  which answers "is the rig ready" without running or writing anything.
- **eval/** — the specs the harnesses measure against: workflow completion
  (`workflows_v1.json`, 14 workflows), Agent 3 model tasks, the voice baseline
  manifest. `tests/workflow_spec_contract.py` keeps them internally consistent
  — a typo in an expected tool name means a workflow can never pass, and that
  should not be discovered on a rig day.
- **assets/design/kaliv-ui-guide/** — the design authority. `kaliv-ui-tokens.json`
  is the **single** source for colours, spacing, radii and motion; it is
  generated into `KalivTokens.kt` for both clients, and desktop's `Brand.kt`
  reads those rather than keeping its own copies. Two gates hold the chain:
  drift between JSON and the generated files, and any colour literal that
  duplicates a token.
- **brand/** — logo system, app icons and brand guidelines.
  `brand/KALIV_BRAND_HANDOFF.md` is current. **`brand/05_handoff-docs/` is
  superseded**: it describes ModelRig with sapphire blue as the primary action
  colour, and the shipping Kaliv system is brass with no blue in it at all.
  Each of those four files carries a banner saying so.
- **contracts/** — the versioned capability schema and its fixtures, shared by
  the worker and both clients.

## Repository scale

The deterministic `loc-metrics` workflow is now the canonical way to measure
repository source size. At the exact 2026-09-11 landing candidate for #1139,
ModelRig contained **305,666 nonblank tracked source/config lines** and **338,619
physical source/config lines** across 1,472 files: 141,677 product, 105,688 tests,
48,122 scripts and 10,179 config (nonblank counts). Documentation, vendor, build,
generated and common lock/minified files are excluded from that metric.

Run the same definition locally with:

```bash
python scripts/loc_metrics.py
```

CI publishes JSON + Markdown artifacts for PR/main runs, so future documentation
should reference a measured run rather than hand-maintaining a guessed LOC total.

## Scheduler (delivery model)

Scheduled tool runs are **at-most-once by construction**: every claim writes a
durable occurrence row and reserves its budget slot in the same transaction
that advances the due time. Crash recovery consults the audit trail before
refunding anything — a run that provably happened keeps its slot spent. A
pause, renewal or deletion after a claim cancels the in-flight occurrence
(revision guard re-checked right before execution). Every consumed write
approval persists a receipt (device, issue time, consumption time, grant
revision) in the same transaction as the grant — `GET /schedules/{id}` shows
the full history. `ACTIVATION_READINESS.md` runs the live durability probes
against the real components on every regeneration.

## ⚠️ The one gotcha that wastes an afternoon
The backend defaults to binding **`127.0.0.1`**. That is unreachable from your
phone or any other machine. Before pairing Android, set:
```bash
MODELRIG_HOST=0.0.0.0 ./modelrig-server      # LAN
# or bind a Tailscale IP for remote access
```
The backend logs this warning at startup; the Android pairing screen repeats it.

## Udviklingskanalen: appliancen fra checkouten

Så længe intet er i produktion, kører riggen den kode checkouten holder.
`START_DEV_APPLIANCE.cmd` bygger backend fra HEAD og starter backend + worker
med appliancens egne data og env; `STOP_DEV_APPLIANCE.cmd` bringer den
signerede release tilbage. Ny kode = `git pull` + dobbeltklik. Det er ikke
bevis, og det rører ikke `production_activation` — se `DEV_APPLIANCE.md`.

## Run order (local dev)

**The easy way:** `scripts\start-kaliv.bat` starts all three processes correctly
(including `MODELRIG_HOST=0.0.0.0` for phone reachability) and runs `/health/full`
at the end. See `scripts/START_HERE.md`. The manual steps below are the long way.
```bash
# 0. Ollama running with your models
ollama pull qwen3:14b        # confirmed primary (MODELS.md); qwen3:8b if VRAM is tight
ollama pull nomic-embed-text

# 1. Worker (RAG) — optional, only if you use /rag/*
# Bind to loopback: the worker has NO auth of its own and is meant to be reached
# only by the backend on the same machine. Do not expose it on the LAN.
cd worker && pip install -r requirements.txt
uvicorn app.entrypoint:app --host 127.0.0.1 --port 8099

# 2. Backend
cd ../backend && go build -o modelrig-server ./cmd/modelrig-server
MODELRIG_HOST=0.0.0.0 ./modelrig-server

# 3. Pair a device
./modelrig-server -pair            # on the rig, while the server is running — OR:
curl -X POST http://localhost:8080/api/v1/pair/start   # loopback caller, or X-Admin-Key

# 4a. Desktop
cd ../desktop && ./gradlew run   # use the wrapper; a system gradle may be a different version

# 4b. Android
cd ../android && ./gradlew assembleDebug

# 4c. Or the reference CLI (works today, no build)
python tools/modelrig-cli.py --url http://localhost:8080 pair --code XXXX-XXXX
python tools/modelrig-cli.py doctor    # backend / worker / ollama health
python tools/modelrig-cli.py chat "hello"
```

Run the tests (Unix/WSL, needs Go + Python worker deps):
```bash
sh tests/run_tests.sh       # smoke subset (7 files)
bash scripts/ci_local.sh    # what CI runs, with its skips stated
```

## Build status at a glance

| Module   | State                                        | Verified by                          |
|----------|-----------------------------------------------|--------------------------------------|
| backend  | Go server: pairing, tokens, reverse proxy — plus its own `/api/v1/system/status` and `/api/v1/models/unload` (stdlib only, fail-soft) | ✅ `go build` + `go test` (config, httpapi) in CI |
| worker   | FastAPI: RAG, voice, tools, jobs, isolation   | ✅ full suite in CI — `tests/worker_*.py` + `tests/workflow_*.py`, auto-globbed (live counts in the CI log; this file does not keep score) |
| android  | Kaliv APK (minSdk 26)                         | ✅ built in CI, `kaliv-latest.apk` on every release |
| vr       | Kaliv VR Unity/OpenXR client                   | 🚧 landed on `main`; Quest build/device qualification pending |
| desktop  | Kaliv Windows JAR (Compose JVM)               | ✅ built in CI, `Kaliv-windows-x64-X.Y.Z.jar` |
| exes     | server, supervisor, updater + worker Windows executables | ✅ built in CI, attached to every release |

Every release ships its full asset set (both APKs, the desktop JAR, the four
Windows exes, the zip and `SHA256SUMS.txt`) from a green CI run: the release is
created as a DRAFT, assets are verified against the expected list, and only
then is it published — so a half-uploaded release is never visible. Regression
tests guard the bug classes that bit on real hardware (env trimming, path
anchoring, keep_alive-to-cloud, retry losing a turn's route, streams ending
without a terminal event). The **honest rule** stands: compiled ≠ shipped, and
CI-green ≠ works-on-device — the last mile is always on-device testing.

Per-release history is GitHub Releases (tags and assets; notes on some
releases) and the merged PRs. **STATUS.md** is the early log up to 1.58.0 (a
log, not a status page — for current state read CURRENT_STATE.md; the old
"line 3 is always current" convention required a human to remember and spent 55
releases wrong one-liner). **ROADMAP.md** holds direction and decisions (the
original V1–V15 roadmap is archived in HISTORY.md).

**Building and testing the clients locally?** Use the Run order above, `desktop/README.md`, `android/README.md` and `DEV_APPLIANCE.md` (`INSTALL_DEV_APK.cmd`); `CLIENT_BUILD_AND_TEST.md` is a historical document.

## License
MIT — see LICENSE.