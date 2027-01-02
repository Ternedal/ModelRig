"""Production ASGI entrypoint.

Import the FastAPI application, attach process-owned optional services and the
local operator-only schedule/control-center APIs, then put the body-limit and
temp-cleanup guard outside it. Run with ``uvicorn app.entrypoint:app``. Tests that
need direct route access may still import ``app.main:app``; process launchers must
use this module so parsing, streaming and scheduler lifecycle are guarded at the
ASGI boundary.
"""
import os

from .agent3.cancellation_status import install_termination_contract
from .agent3.production_mount import mount_agent3
from .control_center_api import build_control_center_router
from .file_capabilities_mount import mount_file_capabilities
from .e2e_latency_voice import mount as mount_e2e_latency_voice
from .hardening import harden
from .health_warmup import compose_health_warmup_lifespan
from .main import app as fastapi_app
from .memory.backup_expiry import compose_backup_expiry_lifespan
from .memory.context_mount import (
    compose_memory4_context_lifespan,
    mount_memory4_context,
)
from .memory.write_mount import (
    compose_memory4_write_lifespan,
    mount_memory4_write,
)
from .consciousness_core.autonomous_scheduler import (
    compose_autonomous_scheduler_lifespan,
)
from .consciousness_core.production_lifecycle import production_sleep_runtime_factory
from .consciousness_core.policy_checkpoint_lifecycle import (
    compose_policy_checkpoint_service_lifespan,
)
from .consciousness_core.self_state_checkpoint_lifecycle import (
    compose_shutdown_self_state_checkpoint_lifespan,
)
from .consciousness_core.session_lifecycle import (
    compose_cognitive_session_lifespan,
    production_cognitive_session_factory,
)
from .consciousness_core.sleep_lifecycle import compose_sleep_lifecycle_lifespan
from .consciousness_core.supervisor_lifecycle import (
    compose_supervisor_lifecycle_lifespan,
    production_supervisor_bridge_factory,
)
from .consciousness_core.exact_event_step_api import mount_consciousness_exact_event_step
from .consciousness_core.profile_step_api import mount_consciousness_profile_step
from .consciousness_core.response_guidance_api import mount_consciousness_guidance
from .consciousness_core.episode_review_api import mount_consciousness_episode_review
from .consciousness_core.episode_review_lifecycle import (
    compose_episode_review_lifespan,
)
from .consciousness_core.user_turn_admission import mount_consciousness_user_turn
from .consciousness_core.visionrig_admission import mount_consciousness_visionrig
from .consciousness_core.status_api import build_consciousness_status_router
from .schedule_api import build_schedule_router
from .web_research_mount import mount_web_research
from .schedule_runtime import scheduler_lifespan
from .voice_asr import compose_asr_prewarm_lifespan

# Route construction is side-effect free: no schedule/job/audit DB is opened and
# ToolGate is not imported until an operator explicitly calls an admin route.
# There is no model-visible tool for creating schedules.
fastapi_app.include_router(build_schedule_router())

# The Control Center status route is read-only and independently loopback-only,
# even when the wider worker has deliberately been made LAN-reachable. It does no
# collection until called and exposes no permission or activation write surface.
fastapi_app.include_router(build_control_center_router())

# Privacy-safe, loopback-only Consciousness runtime/readiness status. It grants
# no activation surface and exposes no identity, prompt, event or memory refs.
fastapi_app.include_router(build_consciousness_status_router())

# Person Profile registry (#752). Route construction opens nothing; the
# store is read on the first call. The route set is the contract: the only
# activation route takes an approved Person Revision -- body, voice and
# personality cannot be switched one at a time through any path here.
from .person_api import build_person_router, compose_person_store_lifespan  # noqa: E402
fastapi_app.include_router(build_person_router())

# Body assets (Unity renderer roadmap, slice A): the active body's validated
# avatar/thumbnail/motions over HTTP for phone and headset clients. Reads
# only through BodyRig's store and current-selection paths; the store is
# opened per request, so mounting touches nothing.
from .body_assets import build_body_router  # noqa: E402
fastapi_app.include_router(build_body_router())

# Live render frames (slice B): /body/state, /body/frames (SSE 20 fps),
# /body/interrupt, /body/state/{name}. The session is created on first
# use for the active body; without one every route answers 404.
from .body_session import build_body_session_router  # noqa: E402
fastapi_app.include_router(build_body_session_router())

# Middleware must be registered before the first ASGI request. It is inert when
# no Agent 3 response exists: it only decorates JSON payloads under the dormant
# /experimental/agent3 prefix and cannot mount or activate a route.
install_termination_contract(fastapi_app)

# Memory 4 W04-A is a separate default-off, loopback-only completed-turn write
# surface over the dormant W03 composition. Its own flag-off path returns before
# opening a writer/provider and it does not inspect KALIV_AGENT3_ENABLED. This is
# intentionally not a normal-chat hook; backend streaming integration remains a
# later separately reviewed slice.
#
# Mounted before the reader: a rig that has never remembered anything has no store,
# and only the writer makes one. The reader refuses to open what is not there.
mount_memory4_write(fastapi_app)

# Memory 4 R04 is a separate default-off, loopback-only read surface. It reuses
# the durable Memory 3 substrate but never calls mount_agent3 and does not inspect
# KALIV_AGENT3_ENABLED. With its own flag off this call opens no DB/provider and
# registers no route. Normal /api/v1/chat remains unchanged until R05.
mount_memory4_context(fastapi_app)

# Consciousness Core C21-A is an independent default-off, loopback-only
# normal-chat admission surface. Mounting it grants no model call or scheduler;
# it only admits reported user-turn evidence into an already-live C19/C20
# session, and the route is absent unless its own exact opt-in is set.
mount_consciousness_user_turn(fastapi_app)

# Release qualification only: one separately gated real voice event may traverse
# ASR -> exact Consciousness cognition -> response-intent TTS -> phone playback
# truth. With the flag off no route is mounted.
mount_e2e_latency_voice(fastapi_app)

# VisionRig perception is a separately gated, loopback-only C20 event-source
# adapter. It projects PerceptionEvent/v3 into inferred world evidence and
# pending world-change attention without running cognition or gaining action
# authority.
mount_consciousness_visionrig(fastapi_app)

# Consciousness Core C22-B is a separately gated, loopback-only, bodyless
# one-shot control surface. It loads the local operator-calibrated CognitiveProfile
# and calls the existing live session at most once. With its exact flag off this
# mount adds no route and reads no profile file.
mount_consciousness_profile_step(fastapi_app)

# Consciousness Core C22-C is a separately gated exact-event one-shot surface.
# Its only caller-selected value is one pending CognitionEvent id; event presence
# and canonical selection are verified before ThoughtEngine invocation.
mount_consciousness_exact_event_step(fastapi_app)

# Consciousness Core C23-B is a separately gated loopback-only one-shot
# response-guidance consume surface. It exposes only the already-isolated
# response_intent projection and performs no model call.
mount_consciousness_guidance(fastapi_app)

# Consciousness Core C30-O is a separately gated loopback-only episode-review
# transport. With its flag off it adds no route and creates no mailbox/service.
# Even when mounted it only delegates to an already-injected C30-N service.
mount_consciousness_episode_review(fastapi_app)

# Agent 3 wires through the same documented entrypoint the campaign probes. The
# mount self-guards on KALIV_AGENT3_ENABLED (default off) and owns the complete
# production surface; launchers do not add parallel routers.
mount_agent3(fastapi_app)

# Agent 4 remains absent from a standard worker boot, including Python's imported
# module inventory. Exact opt-in imports the production read bootstrap, composes
# only canonical campaign/timeline/evidence read facades from
# KALIV_AGENT4_DATA_ROOT and injects them into the existing GET-only mount. The
# read context constructs no lifecycle scheduler, resource admission, handoff,
# recovery or background-work authority.
if os.getenv("KALIV_AGENT4_OPERATOR_API", "0") == "1":
    from .agent4.production_bootstrap import (
        compose_agent4_operator_context_from_environment,
    )
    from .agent4.production_mount import mount_agent4_operator

    mount_agent4_operator(
        fastapi_app,
        compose_agent4_operator_context_from_environment(),
    )

# Web research and scoped file access are separate opt-in capabilities. Each
# mount owns its own default-off guard. T-035 additionally refuses registration
# unless the trusted workspace is explicit and ToolHost process isolation is on;
# no file route is added here and no absolute path becomes model-controlled.
mount_web_research(fastapi_app)
mount_file_capabilities(fastapi_app)

# The raw route app stays inert for unit tests. Only the documented production
# entrypoint owns process lifecycle. Memory 4 query/write resources are composed
# around the existing scheduler lifespan so process shutdown deterministically
# closes both optional substrates without transferring lifecycle ownership.
# #2165: the opt-in ASR prewarm starts only after every inner startup succeeded.
# The health warm-up is outside it, so it too starts only after that. The cleaning of old backups (U2-M1i) is
# outside that: it deletes files, so it begins when all of the worker has started, and ends before any of it does.
# The persons are put in their place first of all, before anything in the worker reads them.
fastapi_app.router.lifespan_context = compose_person_store_lifespan(compose_backup_expiry_lifespan(compose_health_warmup_lifespan(compose_asr_prewarm_lifespan(compose_autonomous_scheduler_lifespan(
    compose_shutdown_self_state_checkpoint_lifespan(
        compose_policy_checkpoint_service_lifespan(
            compose_cognitive_session_lifespan(
                compose_episode_review_lifespan(
                    compose_supervisor_lifecycle_lifespan(
                        compose_sleep_lifecycle_lifespan(
                            compose_memory4_write_lifespan(
                                compose_memory4_context_lifespan(
                                    scheduler_lifespan
                                )
                            ),
                            production_sleep_runtime_factory,
                        ),
                        production_supervisor_bridge_factory,
                    )
                ),
                production_cognitive_session_factory,
            )
        )
    )
)))))
app = harden(fastapi_app)
