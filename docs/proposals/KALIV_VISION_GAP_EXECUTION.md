# Kaliv vision — gap closure execution proposal (2026-12-09)

Tracking: #2264; coordination #2275; existing prototype #2261 (do not merge). This is an execution annex, not a replacement roadmap or release authority. Owner of initial audit: Claude; independent review: ChatGPT; physical and activation decisions: Anders. No percentage claims.

## Baseline and evidence limits
CURRENT_STATE.md on main reports 2.0.21 and extensive test inventory, not actual passing tests or deployment. Agent3, Agent4 operator, home pilot, media jobs, computer use and consciousness switches default off. #2264 still lists nine unchecked journeys. #2266/#2273 closed reporting work does not establish live cross-repo coverage. #2248 closed privacy work; retain current-message-only cloud voice policy. #2403 static ACCEPT at 27667b788036c34a433d6a317683b2e8d6b1493e, physical Unity/Quest pending; #2281 delta-only ACCEPT at 5fce34e53b4b3e3caede26e154aecc72a5fe5ef1, overall HOLD for trusted signing identity/device/variable. Recheck all heads and evidence before acting.

## Gap register (initial hypotheses, not audited completion)
| ID | Priority / journey | Evidence required to close | Next action / owner |
|---|---|---|---|
| G01 | P0 identity and approval | actor binding, revocation/replay/audit, policy change, actual backend+worker activation evidence | Claude map #2508 and current activation gate; Anders approval |
| G02 | P0 NAS/Home Assistant read-only | consented live read-only journey, no writes, scoped identity, fixture and denial tests | Claude inspect ModelRig/Nexus and existing issues; Anders live consent |
| G03 | P0 Android/Windows continuity | same task/revision across disconnect, restart and device handoff; stale state rejected | Claude trace #2515 followups and current clients; Anders physical |
| G04 | P1 bounded swarm | budgets, sandbox, verifier, receipts, cancel/recovery, no unauthorized effects | Claude audit Agent3/4/Nexus and #2261; reuse existing issues |
| G05 | P1 voice | Danish long utterance, latency, interruption, memory regression, privacy wire tests and Pixel evidence | Claude audit VoiceRig and client paths; Anders physical |
| G06 | P1 media | released appliance supervisor starts executor; image/video to external root/gallery, quota and recovery | Claude verify release preflight and existing gates; Anders rig |
| G07 | P2 hub | receiver deployment, room/device mapping, read-only sensor journey | Claude audit Hub/Receiver including PR #7; Anders deployment |
| G08 | P2 embodiment | Unity pinned editor IL2CPP, Quest checks 1–8, BodyRig/VRM provenance, VisionRig real/sim separation | Claude software audit; Anders physical |
| G09 | P2 Danish | versioned evaluation set, baseline and regression thresholds | Claude audit LanguageRig and integration |
| G10 | continuity/cognition | identity across model swap/restart, episodic memory, bounded event/scheduler, recovery and opt-in | Claude map existing Consciousness Core gates; no claims of subjective consciousness |
| G11 | controlled improvement | proposed patch, independent verifier, provenance, explicit human authorization, rollback | Claude audit existing RSI/development control; no autonomous merge |
| G12 | release/recovery | exact-head CI, release authority, staged physical campaign, updater and soak evidence | Claude reconcile current runbooks; Anders release and rig |

## First execution session (Claude)
1. Inventory ModelRig, Kaliv, KalivNexus, VoiceRig, VisionRig, BodyRig, LanguageRig, KalivHub, KalivHub-Receiver, SkyPlayer-Engine. Record actual main SHA, release, existing issues/PRs, required checks and evidence links. Inaccessible = unknown. Check existing ownership before claiming work.
2. For every G01–G12 record status planned/in_progress/blocked/code_complete/ci_verified/integrated/physical_verified/released, precise missing acceptance evidence, owner, dependencies and next action. Link existing issues; create only missing tracking issues. Report in this PR and #2264. Separate test definitions from results, mocks from physical.
3. Pick highest-priority unblocked software gap after checking WIP (max five active PRs per repo; if full, finish existing work first). Implement one vertical slice with regression and negative tests; publish exact head, diff, actual test commands/results and limitations for ChatGPT review. Continue with next unblocked slice in subsequent sessions; no duplicate PRs.
4. Produce a consolidated rig checklist from authoritative current runbooks, with prerequisites, expected output and owner. Preserve signed 2.0.20→2.0.21 transition and start soak before Stage B where required. Distinguish software Stage B CI from physical updater campaign. Do not assume release order: current staged promotion runbook controls. Do not require unrelated VR/signing PRs for media release unless current authority says so.

## Guardrails
No merge, release, signing, production deployment, protected-main changes, destructive actions or sensitive cloud-egress changes without explicit Anders approval. Do not enable dormant switches merely to mark progress. Keep existing freeze and gate rules authoritative. One owner per task; ChatGPT independently reviews SHA-bound changes, not own implementation. If blocked, record exact blocker, next owner and decision. No invented green metrics.

## Acceptance of this proposal
Claude returns an evidence-backed register and first executable slice (or exact blocker) on GitHub. ChatGPT reviews audit and subsequent implementation. This docs-only proposal itself does not change runtime or qualify any gate.
