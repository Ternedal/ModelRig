# CURRENT_STATE.md

> **GENERATED — do not edit.** `python3 scripts/current_state.py`
> regenerates this; CI fails if the committed copy has drifted
> (`tests/workflow_current_state.py`). Everything here is read out of the
> code, so it cannot quietly become untrue. If a fact belongs here, teach
> the generator to read it -- do not type it in.

**Version:** 2.0.23

## Tools the model can see

Every row is generated from the strict `kaliv-capability/v2` descriptor,
not from a parallel documentation projection. `access` gates what a tool
may do; `impact` describes the consequence; `data class` governs where
results may travel; scheduling, network, termination and replay semantics
are the same versioned values validated by worker, backend and clients.

| Capability | schema | access | impact | data class | isolated | sched | network | stop | replay |
|---|---|---|---|---|---|---|---|---|---|
| `tool:cancel_job` | `kaliv-capability/v2` | write | write | operational | no | no | none | none | yes |
| `tool:current_datetime` | `kaliv-capability/v2` | read | read | public | no | yes | none | none | yes |
| `tool:delete_model` | `kaliv-capability/v2` | write | destructive | operational | no | no | configured_service | none | no |
| `tool:job_status` | `kaliv-capability/v2` | read | read | operational | no | yes | none | none | yes |
| `tool:list_documents` | `kaliv-capability/v2` | read | read | private | no | yes | none | none | yes |
| `tool:list_models` | `kaliv-capability/v2` | read | read | operational | no | yes | configured_service | none | yes |
| `tool:note_append` | `kaliv-capability/v2` | write | write | private | no | yes | none | none | no |
| `tool:pull_model` | `kaliv-capability/v2` | write | admin | operational | no | no | configured_service | cooperative | no |
| `tool:rig_status` | `kaliv-capability/v2` | read | read | operational | no | yes | none | none | yes |

## Switches (default = what the code does when nothing is set)

This is read from the code. It does not know what any rig is set to.

| Env | Default |
|---|---|
| `KALIV_AGENT3_APPROVAL_REQUIRED` | `(unset)` |
| `KALIV_AGENT3_ENABLED` | `0` |
| `KALIV_AGENT3_PILOT_MAX_AGE_HOURS` | `(unset)` |
| `KALIV_AGENT3_PILOT_REPORT` | `(unset)` |
| `KALIV_AGENT3_TASK_UI` | `(unset)` |
| `KALIV_AGENT3_TASK_WORKERS` | `2` |
| `KALIV_AGENT3_VALIDATION_MAX_AGE_HOURS` | `(unset)` |
| `KALIV_AGENT3_VALIDATION_REPORT` | `(unset)` |
| `KALIV_AGENT4_GRANT_ADMIN` | `0` |
| `KALIV_AGENT4_OPERATOR_API` | `0` |
| `KALIV_ALLOW_RAG_CLOUD` | `` |
| `KALIV_BODY_CUES` | `0` |
| `KALIV_CLOUD_ALLOW_PRIVATE` | `0` |
| `KALIV_COMPUTER_USE` | `0` |
| `KALIV_COMPUTER_USE_SCREEN` | `0` |
| `KALIV_CONSCIOUSNESS_AUTONOMOUS_CHECKPOINT_ENABLED` | `0` |
| `KALIV_CONSCIOUSNESS_AUTONOMOUS_ENABLED` | `0` |
| `KALIV_CONSCIOUSNESS_AUTONOMOUS_SCHEDULER_ENABLED` | `0` |
| `KALIV_CONSCIOUSNESS_CHAT_ENABLED` | `0` |
| `KALIV_CONSCIOUSNESS_CHECKPOINT_LIVENESS_ENABLED` | `0` |
| `KALIV_CONSCIOUSNESS_CONTINUOUS_LOOP_ENABLED` | `0` |
| `KALIV_CONSCIOUSNESS_CORE_ENABLED` | `0` |
| `KALIV_CONSCIOUSNESS_EPISODE_REVIEW_ENABLED` | `0` |
| `KALIV_CONSCIOUSNESS_EPISODE_REVIEW_RUNTIME_ENABLED` | `0` |
| `KALIV_CONSCIOUSNESS_EVENT_CHECKPOINT_ENABLED` | `0` |
| `KALIV_CONSCIOUSNESS_EVENT_STEP_ENABLED` | `0` |
| `KALIV_CONSCIOUSNESS_GUIDANCE_ENABLED` | `0` |
| `KALIV_CONSCIOUSNESS_POLICY_CHECKPOINT_ENABLED` | `0` |
| `KALIV_CONSCIOUSNESS_PROFILE_FILE` | `./kaliv-consciousness-profile.json` |
| `KALIV_CONSCIOUSNESS_QUALIFICATION_EVIDENCE_ENABLED` | `0` |
| `KALIV_CONSCIOUSNESS_REPLY_GUIDANCE_ENABLED` | `0` |
| `KALIV_CONSCIOUSNESS_SELF_STATE_CHECKPOINT_ENABLED` | `0` |
| `KALIV_CONSCIOUSNESS_SLEEP_LIFECYCLE_ENABLED` | `0` |
| `KALIV_CONSCIOUSNESS_STEP_ENABLED` | `0` |
| `KALIV_CONSCIOUSNESS_SUPERVISOR_ENABLED` | `0` |
| `KALIV_CONSCIOUSNESS_TURN_CHECKPOINT_ENABLED` | `0` |
| `KALIV_CONSCIOUSNESS_TURN_COGNITION_ENABLED` | `0` |
| `KALIV_CONSCIOUSNESS_UNPLANNED_LIVENESS_ENABLED` | `0` |
| `KALIV_CONSCIOUSNESS_VISIONRIG_ENABLED` | `0` |
| `KALIV_CONVERSATIONS_API` | `0` |
| `KALIV_CONVERSATIONS_GRANT_ADMIN` | `0` |
| `KALIV_DATA_DIR` | `(unset)` |
| `KALIV_DEVCONTROL_PILOT` | `0` |
| `KALIV_E2E_LATENCY_QUALIFICATION_ENABLED` | `0` |
| `KALIV_EGRESS_GATE` | `` |
| `KALIV_FILE_CAPABILITIES_ENABLED` | `0` |
| `KALIV_GITHUB_CONNECTOR_PILOT` | `0` |
| `KALIV_HOME_ASSISTANT_ALLOW_INSECURE_HTTP` | `0` |
| `KALIV_HOME_RIG_PILOT` | `0` |
| `KALIV_IMAGE_TOOL_ENABLED` | `` |
| `KALIV_MAX_UPLOAD_MB` | `25` |
| `KALIV_MEDIA_ALLOW_CANDIDATE_PROFILES` | `0` |
| `KALIV_MEDIA_EXECUTOR` | `(unset)` |
| `KALIV_MEDIA_JOBS_API` | `0` |
| `KALIV_MEDIA_VIDEO` | `0` |
| `KALIV_MEMORY4_CHAT_ENABLED` | `0` |
| `KALIV_MEMORY4_CHAT_WRITE_ENABLED` | `0` |
| `KALIV_MEMORY4_CONTEXT_ENABLED` | `0` |
| `KALIV_MEMORY4_SEMANTIC_ENABLED` | `0` |
| `KALIV_MEMORY4_WRITE_ENABLED` | `0` |
| `KALIV_MEMORY4_WRITE_INDEXED_PROTECTED` | `0` |
| `KALIV_NEXUS_CATALOG_API` | `0` |
| `KALIV_PERSONAL_MEMORY_API` | `0` |
| `KALIV_PERSONAL_MEMORY_GRANT_ADMIN` | `0` |
| `KALIV_PULL_READ_TIMEOUT_S` | `600` |
| `KALIV_READ_CONNECTOR_PILOT` | `0` |
| `KALIV_RIGGATE_ALLOW_INSECURE_HTTP` | `0` |
| `KALIV_SCHEDULER` | `` |
| `KALIV_SCHEDULER_API` | `0` |
| `KALIV_SCHEDULER_POLL_S` | `` |
| `KALIV_TASKS_GRANT_ADMIN` | `0` |
| `KALIV_TIMER_TOOL_ENABLED` | `0` |
| `KALIV_TOOLS_DIR` | `(unset)` |
| `KALIV_TOOLS_ENABLED` | `0` |
| `KALIV_VIDEO_TOOL_ENABLED` | `0` |
| `KALIV_VISIONRIG_SENSOR_CONTROL` | `0` |
| `KALIV_VISIONRIG_URL` | `http://127.0.0.1:8110` |
| `KALIV_VISION_MODEL` | `(unset)` |
| `KALIV_WEB_RESEARCH_ENABLED` | `` |
| `KALIV_WORKER_ALLOW_LAN` | `0` |

## Modes that decide safety

They are not on or off. What a rig is really in can only be asked on the rig. This table is written in the
generator, and the test asks the code whether it is still so.

| Env | Values | When nothing is set | Also |
|---|---|---|---|
| `KALIV_AGENT3_MEMORY_STORE` | `legacy`, `protected` | `legacy` | anything else is refused, also a space: what needs the store does not start |
| `KALIV_CONVERSATIONS_SCOPE` | `installation` | device grant | `installation` lets every paired device in; anything else is the grant |
| `KALIV_OLLAMA_EGRESS_LOCK` | `off`, `required` | `off` or `required` | `required` when the lock's mark is on the machine or cannot be read, also if this says `off`; anything else is invalid. Capitals and spaces around it do not count, and an empty value is as nothing set |
| `KALIV_TOOL_ACTOR_MODE` | `legacy`, `bound` | `legacy` | anything else is refused, or taken for `bound` |
| `KALIV_TOOL_ISOLATION` | `process`, `1`, `true` | in the worker's own process | only for tools that say they can be isolated; file capabilities need `process`. Capitals and spaces around it do not count, and anything else is as nothing set |

## Every other name in the worker and the backend

Settings: paths, addresses, limits, models, and where secrets are found. Only the names. A switch that the
generator does not know as one stands here too. Not here are names that are put together while running: a
read connector's `KALIV_<CONNECTOR>_ACCOUNT_REF`, `_TOKEN_FILE`, `_WORKSPACE_REF` and `_EXPIRES_AT`,
and the old `ALVA_` names, which the voice still reads when the `KALIV_` one is not set.

- `KALIV_AGENT3_APPROVAL_DB`
- `KALIV_AGENT3_APPROVAL_SECRET`
- `KALIV_AGENT3_DB`
- `KALIV_AGENT3_MAX_REPLANS`
- `KALIV_AGENT3_MEMORY_API_SECRET`
- `KALIV_AGENT3_MEMORY_DB`
- `KALIV_AGENT3_MEMORY_GRANT_DB`
- `KALIV_AGENT3_PLAN_DB`
- `KALIV_AGENT3_REPLAN_DB`
- `KALIV_AGENT3_REPLAN_OBSERVATION_CHARS`
- `KALIV_AGENT3_REPLAN_PREVIEW_DB`
- `KALIV_AGENT3_REPLAN_PREVIEW_TTL`
- `KALIV_AGENT3_REVIEW_DB`
- `KALIV_AGENT3_TASK_PLAN_DB`
- `KALIV_AGENT4_DATA_ROOT`
- `KALIV_ASR_COMPUTE`
- `KALIV_ASR_DEVICE`
- `KALIV_ASR_MODEL`
- `KALIV_ASR_PREWARM`
- `KALIV_ASR_PREWARM_WAIT_S`
- `KALIV_AUDIT_DB`
- `KALIV_BODY_STORE`
- `KALIV_CAPABILITY_TIMEOUT_S`
- `KALIV_CAPABILITY_TTL_S`
- `KALIV_COMFY_DIR`
- `KALIV_COMFY_HOST_MEMORY_GIB`
- `KALIV_COMFY_MAIN`
- `KALIV_COMFY_PYTHON`
- `KALIV_COMFY_TEMPLATE_DIR`
- `KALIV_COMFY_WEIGHTS_CACHE`
- `KALIV_CONSCIOUSNESS_LIVENESS_STATE`
- `KALIV_CONSCIOUSNESS_SELF_STATE`
- `KALIV_CONSCIOUSNESS_SLEEP_STATE`
- `KALIV_DATA_SHARING_DB`
- `KALIV_DESKTOP_ALLOWLIST_FILE`
- `KALIV_E2E_LATENCY_CANDIDATE_GIT_SHA`
- `KALIV_E2E_LATENCY_EVIDENCE_ROOT`
- `KALIV_FILE_WORKSPACE_ID`
- `KALIV_FILE_WORKSPACE_ROOT`
- `KALIV_GITHUB_ACCOUNT`
- `KALIV_GITHUB_CONNECTOR_AUDIT_DB`
- `KALIV_GITHUB_CONNECTOR_DB`
- `KALIV_GITHUB_TOKEN_FILE`
- `KALIV_GPU_DEVICE_UUIDS`
- `KALIV_GPU_LEASE_DIR`
- `KALIV_HOME_ASSISTANT_ORIGIN`
- `KALIV_HOME_ASSISTANT_TOKEN_FILE`
- `KALIV_HOME_RIG_AUDIT_DB`
- `KALIV_HOME_RIG_GRANTS_DB`
- `KALIV_IMAGE_TOOL_PROFILE`
- `KALIV_MEDIA_EXECUTOR_APP_DIR`
- `KALIV_MEDIA_EXECUTOR_DEVICES`
- `KALIV_MEDIA_EXECUTOR_PYTHON`
- `KALIV_MEDIA_IDLE_UNLOAD_S`
- `KALIV_MEDIA_INTERNAL_SECRET`
- `KALIV_MEDIA_JOB_DB`
- `KALIV_MEDIA_PROFILES_ENABLED`
- `KALIV_MEDIA_PROFILE_DIR`
- `KALIV_MEDIA_ROOT`
- `KALIV_MEDIA_TRANSLATE_MODEL`
- `KALIV_MEDIA_TRANSLATE_TIMEOUT_S`
- `KALIV_MEDIA_TRANSLATE_URL`
- `KALIV_MEDIA_VOLUME_ID`
- `KALIV_MEDIA_VOLUME_ROOT`
- `KALIV_MEDIA_WORK_ROOT`
- `KALIV_NEXUS_CATALOG_DB`
- `KALIV_OLLAMA_EGRESS_ATTESTATION`
- `KALIV_PERSONS_STORE`
- `KALIV_READ_CONNECTOR_AUDIT_DB`
- `KALIV_READ_CONNECTOR_GRANTS_DB`
- `KALIV_RESIDENT_TOKEN`
- `KALIV_RIGGATE_ORIGIN`
- `KALIV_RIGGATE_TOKEN_FILE`
- `KALIV_SCHEDULER_APPROVAL_SECRET`
- `KALIV_SCHEDULER_PILOT_BARRIER_DIR`
- `KALIV_SCHEDULES_DB`
- `KALIV_TOOLS_STATE`
- `KALIV_TOOL_ACTOR_ACTIVATION_REPORT`
- `KALIV_TOOL_ACTOR_GRANT_DB`
- `KALIV_TOOL_ACTOR_SECRET`
- `KALIV_TTS_VOICE`
- `KALIV_TTS_VOICES_DIR`
- `KALIV_VIDEO_TOOL_PROFILE`
- `MODELRIG_ADMIN_KEY`
- `MODELRIG_CLAIM_MAX`
- `MODELRIG_CONFIG`
- `MODELRIG_CONVERSATIONS_DIR`
- `MODELRIG_DATA`
- `MODELRIG_DB`
- `MODELRIG_DEVCONTROL`
- `MODELRIG_EMBED_BATCH`
- `MODELRIG_EMBED_MODEL`
- `MODELRIG_GEN_MODEL`
- `MODELRIG_HOST`
- `MODELRIG_JOBS_DB`
- `MODELRIG_OLLAMA_KEEP_ALIVE`
- `MODELRIG_OLLAMA_KEY`
- `MODELRIG_OLLAMA_TIMEOUT`
- `MODELRIG_OLLAMA_URL`
- `MODELRIG_PAIRING_TTL`
- `MODELRIG_PORT`
- `MODELRIG_VOICES_DIR`
- `MODELRIG_WORKER_HOST`
- `MODELRIG_WORKER_PORT`
- `MODELRIG_WORKER_URL`

## Desktop credential storage

| Property | Current implementation |
|---|---|
| Beskyttede settings | `cloudKey`, `deviceToken` |
| At-rest-beskyttelse | Windows DPAPI (current-user) |
| Legacy-klartekst migreres før udlevering | ja |
| Korrupt/ukendt envelope fejler lukket | ja |
| DPAPI-test defineret og koblet i CI (windows-latest) | ja |
| Bestået på denne commit | kan ikke verificeres offline — se CI-status for headen |

## Design docs and what they claim about themselves

| Doc | Status |
|---|---|
| `CLIENT_STATE_DESIGN.md` | DELVIST · trin 1-2 leveret (1.58.44/45) · trin 3-5 kræver device-test · **Ejer:** Anders |
| `ISOLATION_DESIGN.md` | LIVE · I0a+I0c leveret (dormant) · I0b afventer rig · **Ejer:** Anders (gates) — se CURRENT_STATE.md for switches |
| `RAG_DESIGN.md` | LIVE · replace-by-source leveret (1.58.40) · atomisk ingest + corpus-kontrakt leveret (1.58.148) · T-043 benchmark-harness leveret · måling/kalibrering kræver rig · **Ejer:** Anders |
| `UPDATER_DESIGN.md` | LIVE · implementation complete + CI-verificeret · fysisk signed-release→signed-release acceptance afventer #401 · **Ejer:** Anders (rig) |
| `VALIDATION-1.58.49.md` | AFVENTER KØRSEL · resultatfelter tomme · gælder 1.58.49+ · **Ejer:** Anders (rig + telefon) |

## Test suites in CI

Run by glob, so a file that matches is a file that runs
(`tests/workflow_test_coverage.py` proves none can hide).

- `tests/backend_personal_memory_journey.py`
- `tests/backend_smoke.py`
- `tests/backend_tasks_journey.py`
- `tests/backend_v1.py`
- `tests/e2e.py`
- `tests/test_kaliv_vr_fixture_pack.py`
- `tests/test_kaliv_vr_fixture_preflight.py`
- `tests/worker_agent3_approval.py`
- `tests/worker_agent3_approval_api.py`
- `tests/worker_agent3_approval_concurrency.py`
- `tests/worker_agent3_atomic_journal.py`
- `tests/worker_agent3_campaign_adapter.py`
- `tests/worker_agent3_campaign_adapter_races.py`
- `tests/worker_agent3_cancellation_contract.py`
- `tests/worker_agent3_capability_graph.py`
- `tests/worker_agent3_capability_graph_api.py`
- `tests/worker_agent3_capability_probe.py`
- `tests/worker_agent3_capability_receipt.py`
- `tests/worker_agent3_capability_receipt_api.py`
- `tests/worker_agent3_cloud_read_policy.py`
- `tests/worker_agent3_entrypoint.py`
- `tests/worker_agent3_entrypoint_wiring.py`
- `tests/worker_agent3_integration.py`
- `tests/worker_agent3_late_cancel.py`
- `tests/worker_agent3_memory.py`
- `tests/worker_agent3_memory_api.py`
- `tests/worker_agent3_memory_context.py`
- `tests/worker_agent3_memory_protected_api.py`
- `tests/worker_agent3_memory_protected_api_query_order.py`
- `tests/worker_agent3_memory_protected_api_strict_models.py`
- `tests/worker_agent3_memory_protected_backup.py`
- `tests/worker_agent3_memory_protected_body_stream.py`
- `tests/worker_agent3_memory_protected_context.py`
- `tests/worker_agent3_memory_protected_context_dpapi.py`
- `tests/worker_agent3_memory_protected_context_mount_gate.py`
- `tests/worker_agent3_memory_protected_gateway.py`
- `tests/worker_agent3_memory_protected_leak_surfaces.py`
- `tests/worker_agent3_memory_protected_leak_surfaces_dpapi.py`
- `tests/worker_agent3_memory_protected_mount_gate.py`
- `tests/worker_agent3_memory_protected_planner.py`
- `tests/worker_agent3_memory_protected_planner_dpapi.py`
- `tests/worker_agent3_memory_protected_reader.py`
- `tests/worker_agent3_memory_protected_status_refresh.py`
- `tests/worker_agent3_memory_protected_writer.py`
- `tests/worker_agent3_memory_protection.py`
- `tests/worker_agent3_memory_protection_migration.py`
- `tests/worker_agent3_memory_store_path_separation.py`
- `tests/worker_agent3_memory_store_selection.py`
- `tests/worker_agent3_model_eval.py`
- `tests/worker_agent3_mount_contract.py`
- `tests/worker_agent3_outcome_answer.py`
- `tests/worker_agent3_outcome_answer_api.py`
- `tests/worker_agent3_outcome_context.py`
- `tests/worker_agent3_outcome_context_adversarial.py`
- `tests/worker_agent3_plan_authority_api.py`
- `tests/worker_agent3_plan_single_use.py`
- `tests/worker_agent3_plan_store.py`
- `tests/worker_agent3_planner.py`
- `tests/worker_agent3_planner_capability_binding.py`
- `tests/worker_agent3_planner_memory.py`
- `tests/worker_agent3_planner_review.py`
- `tests/worker_agent3_planner_review_guard.py`
- `tests/worker_agent3_readonly_pilot.py`
- `tests/worker_agent3_replan_api.py`
- `tests/worker_agent3_replan_planner.py`
- `tests/worker_agent3_replan_preview.py`
- `tests/worker_agent3_replan_preview_api.py`
- `tests/worker_agent3_replan_runtime.py`
- `tests/worker_agent3_replanner.py`
- `tests/worker_agent3_retry.py`
- `tests/worker_agent3_review_api_apply.py`
- `tests/worker_agent3_review_api_approve.py`
- `tests/worker_agent3_review_api_deny.py`
- `tests/worker_agent3_review_api_resume.py`
- `tests/worker_agent3_review_api_start.py`
- `tests/worker_agent3_review_binding.py`
- `tests/worker_agent3_review_reads.py`
- `tests/worker_agent3_review_replan_api.py`
- `tests/worker_agent3_rig_evidence.py`
- `tests/worker_agent3_rig_validation_cli.py`
- `tests/worker_agent3_risk_parity.py`
- `tests/worker_agent3_routing_preview.py`
- `tests/worker_agent3_smoke_cli.py`
- `tests/worker_agent3_task_access.py`
- `tests/worker_agent3_task_continuity.py`
- `tests/worker_agent3_task_readiness.py`
- `tests/worker_agent3_task_readiness_entrypoint.py`
- `tests/worker_agent3_task_surface.py`
- `tests/worker_agent3_task_ui_validation.py`
- `tests/worker_agent3_termination_ui_physical_report.py`
- `tests/worker_agent3_unattended_execution.py`
- `tests/worker_agent3_validation_gate.py`
- `tests/worker_agent3_validation_path_contract.py`
- `tests/worker_agent3_validation_status.py`
- `tests/worker_agent3_workflow_completion.py`
- `tests/worker_agent3_workflow_receipt_integrity.py`
- `tests/worker_agent4_a4_23_filter_before_summary.py`
- `tests/worker_agent4_a4_25_snapshot_authority_guard.py`
- `tests/worker_agent4_a4_25b_snapshot_store.py`
- `tests/worker_agent4_a4_25c_snapshot_publisher.py`
- `tests/worker_agent4_a4_25c_snapshot_recovery.py`
- `tests/worker_agent4_a4_25d_snapshot_operator.py`
- `tests/worker_agent4_campaign_list_api.py`
- `tests/worker_agent4_campaign_list_query.py`
- `tests/worker_agent4_checkpoints.py`
- `tests/worker_agent4_foundation.py`
- `tests/worker_agent4_handoff_barrier_placement.py`
- `tests/worker_agent4_handoff_contract.py`
- `tests/worker_agent4_handoff_e2e.py`
- `tests/worker_agent4_handoff_mutation_contract.py`
- `tests/worker_agent4_handoff_persistence.py`
- `tests/worker_agent4_handoff_persistence_regressions.py`
- `tests/worker_agent4_handoff_runtime.py`
- `tests/worker_agent4_operator_api.py`
- `tests/worker_agent4_operator_api_review.py`
- `tests/worker_agent4_operator_error_media_type.py`
- `tests/worker_agent4_production_bootstrap.py`
- `tests/worker_agent4_production_read_mutation_boundary.py`
- `tests/worker_agent4_recovery.py`
- `tests/worker_agent4_resources.py`
- `tests/worker_agent4_scheduler_service.py`
- `tests/worker_agent4_snapshot_operator_error_media_type.py`
- `tests/worker_agent_continue.py`
- `tests/worker_agent_multistep.py`
- `tests/worker_approval_receipts.py`
- `tests/worker_asr_cold_warm_probe.py`
- `tests/worker_audit.py`
- `tests/worker_backup.py`
- `tests/worker_backup_conversations.py`
- `tests/worker_backup_in_use.py`
- `tests/worker_body_assets.py`
- `tests/worker_body_session.py`
- `tests/worker_browser_host.py`
- `tests/worker_browser_peer_adapter.py`
- `tests/worker_browser_peer_fulfillment.py`
- `tests/worker_browser_peer_runtime.py`
- `tests/worker_browser_peer_ssrf_adversarial.py`
- `tests/worker_browser_use_adapter.py`
- `tests/worker_browser_use_network_guard.py`
- `tests/worker_browser_use_runtime_guard.py`
- `tests/worker_build_identity.py`
- `tests/worker_capability_schema_v2.py`
- `tests/worker_cloud_identity.py`
- `tests/worker_comfy_image_to_video.py`
- `tests/worker_comfy_resident_launcher.py`
- `tests/worker_comfy_supervisor.py`
- `tests/worker_comfy_video_adapter.py`
- `tests/worker_comfy_weights.py`
- `tests/worker_confirm_executed_without_answer.py`
- `tests/worker_confirm_outbound_reads.py`
- `tests/worker_confirmation_impact.py`
- `tests/worker_consciousness_core_autonomous_checkpoint.py`
- `tests/worker_consciousness_core_autonomous_scheduler.py`
- `tests/worker_consciousness_core_autonomous_tick.py`
- `tests/worker_consciousness_core_autonomous_trigger_policy.py`
- `tests/worker_consciousness_core_c13b_wiring.py`
- `tests/worker_consciousness_core_checkpoint_lifecycle.py`
- `tests/worker_consciousness_core_checkpoint_liveness.py`
- `tests/worker_consciousness_core_checkpoint_pressure.py`
- `tests/worker_consciousness_core_checkpoint_runtime.py`
- `tests/worker_consciousness_core_consolidation.py`
- `tests/worker_consciousness_core_context_retirement.py`
- `tests/worker_consciousness_core_continuity_context.py`
- `tests/worker_consciousness_core_continuity_horizon.py`
- `tests/worker_consciousness_core_continuity_orientation.py`
- `tests/worker_consciousness_core_continuity_reorientation.py`
- `tests/worker_consciousness_core_continuity_state.py`
- `tests/worker_consciousness_core_continuity_status.py`
- `tests/worker_consciousness_core_continuity_wake_attention.py`
- `tests/worker_consciousness_core_continuous_loop_supervisor.py`
- `tests/worker_consciousness_core_cycle.py`
- `tests/worker_consciousness_core_dev_bootstrap.py`
- `tests/worker_consciousness_core_dormancy_bridge.py`
- `tests/worker_consciousness_core_embodiment.py`
- `tests/worker_consciousness_core_embodiment_attention.py`
- `tests/worker_consciousness_core_episode_boundary.py`
- `tests/worker_consciousness_core_episode_boundary_application.py`
- `tests/worker_consciousness_core_episode_carry_forward.py`
- `tests/worker_consciousness_core_episode_closure_evidence.py`
- `tests/worker_consciousness_core_episode_context.py`
- `tests/worker_consciousness_core_episode_event_admission.py`
- `tests/worker_consciousness_core_episode_experience_review.py`
- `tests/worker_consciousness_core_episode_review_adapter.py`
- `tests/worker_consciousness_core_episode_review_api.py`
- `tests/worker_consciousness_core_episode_review_attention.py`
- `tests/worker_consciousness_core_episode_review_claim.py`
- `tests/worker_consciousness_core_episode_review_decision.py`
- `tests/worker_consciousness_core_episode_review_lifecycle.py`
- `tests/worker_consciousness_core_episode_review_mailbox.py`
- `tests/worker_consciousness_core_episode_review_manifest.py`
- `tests/worker_consciousness_core_episode_review_observability.py`
- `tests/worker_consciousness_core_episode_review_operator_summary.py`
- `tests/worker_consciousness_core_episode_review_publication.py`
- `tests/worker_consciousness_core_episode_review_status.py`
- `tests/worker_consciousness_core_episode_semantic_admission.py`
- `tests/worker_consciousness_core_exact_event_checkpoint.py`
- `tests/worker_consciousness_core_exact_event_step.py`
- `tests/worker_consciousness_core_experiential_episode.py`
- `tests/worker_consciousness_core_goals.py`
- `tests/worker_consciousness_core_live_episode.py`
- `tests/worker_consciousness_core_live_lifecycle_evidence_assembler.py`
- `tests/worker_consciousness_core_live_lifecycle_qualification.py`
- `tests/worker_consciousness_core_live_lifecycle_snapshots.py`
- `tests/worker_consciousness_core_lived_continuity.py`
- `tests/worker_consciousness_core_lived_continuity_operator.py`
- `tests/worker_consciousness_core_lived_continuity_status.py`
- `tests/worker_consciousness_core_lived_continuity_transition.py`
- `tests/worker_consciousness_core_liveness.py`
- `tests/worker_consciousness_core_memory4.py`
- `tests/worker_consciousness_core_memory_recall_attention.py`
- `tests/worker_consciousness_core_metacognition.py`
- `tests/worker_consciousness_core_model_swap_continuity.py`
- `tests/worker_consciousness_core_personality.py`
- `tests/worker_consciousness_core_policy_checkpoint.py`
- `tests/worker_consciousness_core_policy_checkpoint_lifecycle.py`
- `tests/worker_consciousness_core_policy_checkpoint_liveness.py`
- `tests/worker_consciousness_core_prediction_attention.py`
- `tests/worker_consciousness_core_present_context.py`
- `tests/worker_consciousness_core_profile_source.py`
- `tests/worker_consciousness_core_profile_step.py`
- `tests/worker_consciousness_core_quiet_import.py`
- `tests/worker_consciousness_core_recovery_completion.py`
- `tests/worker_consciousness_core_reducer.py`
- `tests/worker_consciousness_core_response_guidance.py`
- `tests/worker_consciousness_core_response_guidance_api.py`
- `tests/worker_consciousness_core_runtime.py`
- `tests/worker_consciousness_core_self_state.py`
- `tests/worker_consciousness_core_self_state_checkpoint.py`
- `tests/worker_consciousness_core_self_state_ledger.py`
- `tests/worker_consciousness_core_session_bootstrap.py`
- `tests/worker_consciousness_core_session_lifecycle.py`
- `tests/worker_consciousness_core_sleep.py`
- `tests/worker_consciousness_core_sleep_lifecycle.py`
- `tests/worker_consciousness_core_sleep_self_state_binding.py`
- `tests/worker_consciousness_core_status_api.py`
- `tests/worker_consciousness_core_strict_literals.py`
- `tests/worker_consciousness_core_supervisor.py`
- `tests/worker_consciousness_core_supervisor_lifecycle.py`
- `tests/worker_consciousness_core_temporal.py`
- `tests/worker_consciousness_core_turn_checkpoint.py`
- `tests/worker_consciousness_core_unplanned_dormancy.py`
- `tests/worker_consciousness_core_unplanned_liveness.py`
- `tests/worker_consciousness_core_user_turn_admission.py`
- `tests/worker_consciousness_core_visionrig_admission.py`
- `tests/worker_consciousness_core_wake_ack.py`
- `tests/worker_consciousness_core_wake_cycle.py`
- `tests/worker_consciousness_core_world_reducer.py`
- `tests/worker_consciousness_core_world_session.py`
- `tests/worker_control_center_api.py`
- `tests/worker_control_center_status.py`
- `tests/worker_control_center_vision.py`
- `tests/worker_credential_acl.py`
- `tests/worker_credential_acl_windows.py`
- `tests/worker_credential_file.py`
- `tests/worker_d4_auto_routing.py`
- `tests/worker_data_sharing_policy.py`
- `tests/worker_desktop_action_plan.py`
- `tests/worker_desktop_action_preview_tool.py`
- `tests/worker_desktop_capture.py`
- `tests/worker_desktop_contract.py`
- `tests/worker_desktop_input_execution.py`
- `tests/worker_desktop_physical_gate.py`
- `tests/worker_desktop_policy.py`
- `tests/worker_desktop_screenshot_entrypoint.py`
- `tests/worker_desktop_screenshot_tool.py`
- `tests/worker_desktop_vision_bridge.py`
- `tests/worker_desktop_win32.py`
- `tests/worker_desktop_win32_abi.py`
- `tests/worker_diffusers_image_adapter.py`
- `tests/worker_e2e_latency_runtime.py`
- `tests/worker_e2e_latency_voice_mount.py`
- `tests/worker_e2e_latency_voice_route.py`
- `tests/worker_eval.py`
- `tests/worker_file_capabilities.py`
- `tests/worker_file_capabilities_audit.py`
- `tests/worker_file_capabilities_scope_authority.py`
- `tests/worker_gallery_temporary_candidates.py`
- `tests/worker_gpu_lease.py`
- `tests/worker_guard_refusal_status.py`
- `tests/worker_hardening.py`
- `tests/worker_hardening_stream_disconnect.py`
- `tests/worker_health_warmup.py`
- `tests/worker_home_rig_e2e_fixture.py`
- `tests/worker_home_rig_runtime.py`
- `tests/worker_image_generate_tool.py`
- `tests/worker_image_generate_turn.py`
- `tests/worker_image_gpu_admission.py`
- `tests/worker_image_job_store.py`
- `tests/worker_jobs.py`
- `tests/worker_kaliv_bodyrig_digital_twin_m6_qualifier.py`
- `tests/worker_kaliv_bodyrig_photoreal_qualifier.py`
- `tests/worker_kaliv_e2e_latency_voice_driver.py`
- `tests/worker_kaliv_end_to_end_latency_qualifier.py`
- `tests/worker_kaliv_recovery_soak_collector.py`
- `tests/worker_kaliv_recovery_soak_qualification.py`
- `tests/worker_kaliv_release_manifest_assembler.py`
- `tests/worker_kaliv_repository_authority_assembler.py`
- `tests/worker_kaliv_repository_authority_qualifier.py`
- `tests/worker_kaliv_software_exact_green_qualifier.py`
- `tests/worker_kaliv_voicerig_physical_qualifier.py`
- `tests/worker_lease_dir_acl.py`
- `tests/worker_local_model_guard.py`
- `tests/worker_media_chat_chain.py`
- `tests/worker_media_conversation_ref_http.py`
- `tests/worker_media_executor.py`
- `tests/worker_media_executor_image_to_video.py`
- `tests/worker_media_executor_main.py`
- `tests/worker_media_executor_main_video.py`
- `tests/worker_media_gallery_api.py`
- `tests/worker_media_generation_profiles.py`
- `tests/worker_media_generation_reconciliation.py`
- `tests/worker_media_generation_runner.py`
- `tests/worker_media_image_env.py`
- `tests/worker_media_job_api.py`
- `tests/worker_media_job_conversation_ref.py`
- `tests/worker_media_job_to_gallery.py`
- `tests/worker_media_preflight.py`
- `tests/worker_media_prompt_translation.py`
- `tests/worker_media_recovery_inventory.py`
- `tests/worker_media_repair.py`
- `tests/worker_media_security_properties.py`
- `tests/worker_media_source_image.py`
- `tests/worker_media_staged_video_sink.py`
- `tests/worker_media_volume.py`
- `tests/worker_media_work_area.py`
- `tests/worker_memory4_clean_store.py`
- `tests/worker_memory4_manage.py`
- `tests/worker_memory4_one_way_in.py`
- `tests/worker_memory4_one_writer.py`
- `tests/worker_memory4_personal_journey.py`
- `tests/worker_memory4_tests_keep_out.py`
- `tests/worker_memory_forget_chain.py`
- `tests/worker_migrate.py`
- `tests/worker_netguard.py`
- `tests/worker_nexus_capability_catalog.py`
- `tests/worker_occurrence_ledger.py`
- `tests/worker_ollama_egress_lock.py`
- `tests/worker_paths.py`
- `tests/worker_person_registry.py`
- `tests/worker_person_runtime.py`
- `tests/worker_person_store_home.py`
- `tests/worker_person_voice_binding.py`
- `tests/worker_pinned_http_transport.py`
- `tests/worker_public_address_parity.py`
- `tests/worker_rag.py`
- `tests/worker_rag_benchmark.py`
- `tests/worker_rag_cloud.py`
- `tests/worker_rag_corpus_contract.py`
- `tests/worker_rag_embed_batch.py`
- `tests/worker_rag_pdf_lifecycle.py`
- `tests/worker_rag_persona.py`
- `tests/worker_rag_source_toggle.py`
- `tests/worker_read_connector_data_sharing_identity.py`
- `tests/worker_read_connector_eval.py`
- `tests/worker_read_connector_package_contract.py`
- `tests/worker_read_connector_provider_request.py`
- `tests/worker_read_connector_provider_transport.py`
- `tests/worker_read_connector_registration_hardening.py`
- `tests/worker_read_connector_runtime.py`
- `tests/worker_read_scope.py`
- `tests/worker_read_scope_windows_aliases.py`
- `tests/worker_research_claim_evidence.py`
- `tests/worker_research_contract.py`
- `tests/worker_research_data_sharing_adapter.py`
- `tests/worker_research_egress_ledger.py`
- `tests/worker_research_peer_authorization.py`
- `tests/worker_research_peer_binding.py`
- `tests/worker_research_peer_transfer.py`
- `tests/worker_research_sharing_boundary.py`
- `tests/worker_research_sharing_boundary_consistency.py`
- `tests/worker_research_sharing_execution.py`
- `tests/worker_research_sharing_execution_async_contract.py`
- `tests/worker_riggate_v1_contract.py`
- `tests/worker_rsi_improvement.py`
- `tests/worker_schedule_admin_persistence_time.py`
- `tests/worker_schedule_admin_preview_time.py`
- `tests/worker_schedule_api.py`
- `tests/worker_schedule_api_guard.py`
- `tests/worker_schedule_api_time.py`
- `tests/worker_schedule_approval.py`
- `tests/worker_schedule_approval_time.py`
- `tests/worker_schedule_label.py`
- `tests/worker_schedule_lease.py`
- `tests/worker_schedule_post_execution.py`
- `tests/worker_schedule_revoke.py`
- `tests/worker_schedule_runner.py`
- `tests/worker_schedule_runtime.py`
- `tests/worker_schedule_service.py`
- `tests/worker_scheduler.py`
- `tests/worker_scheduler_pilot_barrier.py`
- `tests/worker_scheduler_pilot_manifest.py`
- `tests/worker_scheduler_single_flight.py`
- `tests/worker_scheduler_single_flight_lease.py`
- `tests/worker_scheduler_time.py`
- `tests/worker_scheduler_time_store.py`
- `tests/worker_staged_sink_conformance.py`
- `tests/worker_strict_confirmation_routes.py`
- `tests/worker_strict_literal_security_fields.py`
- `tests/worker_t038_operator_read.py`
- `tests/worker_timer_tool.py`
- `tests/worker_tool_actor_binding.py`
- `tests/worker_toolhost.py`
- `tests/worker_tools.py`
- `tests/worker_tools_cloud_history_wire.py`
- `tests/worker_tools_guardrail.py`
- `tests/worker_tools_readtools.py`
- `tests/worker_unit.py`
- `tests/worker_video_generate_tool.py`
- `tests/worker_vision.py`
- `tests/worker_voice_asr_prewarm.py`
- `tests/worker_voice_asr_startup_race.py`
- `tests/worker_voice_baseline.py`
- `tests/worker_voice_cloud_history_wire.py`
- `tests/worker_voice_history.py`
- `tests/worker_voice_persona.py`
- `tests/worker_voice_stream.py`
- `tests/worker_voice_stream_cleanup.py`
- `tests/worker_voice_strip.py`
- `tests/worker_voice_tts_empty_synthesis.py`
- `tests/worker_voice_tts_voicerig_provider.py`
- `tests/worker_web_fetch_adapter.py`
- `tests/worker_web_research_capability.py`
- `tests/worker_web_research_fetch.py`
- `tests/worker_web_research_intent.py`
- `tests/worker_web_research_mount.py`
- `tests/worker_web_research_tool.py`
- `tests/workflow_access_derivation_parity.py`
- `tests/workflow_action_pins.py`
- `tests/workflow_activation_flip_guard.py`
- `tests/workflow_activation_readiness.py`
- `tests/workflow_agent3_android_termination_ui.py`
- `tests/workflow_agent3_dormant.py`
- `tests/workflow_agent3_memory_protected_backup_physical.py`
- `tests/workflow_agent3_pkt8_integration_chrome.py`
- `tests/workflow_agent3_readonly_pilot_one_click.py`
- `tests/workflow_agent3_t023_task_ui_enable.py`
- `tests/workflow_agent3_termination_physical_campaign.py`
- `tests/workflow_agent3_termination_ui_physical_operator.py`
- `tests/workflow_agent3_write_pilot_collect_operator.py`
- `tests/workflow_agent3_write_pilot_current_main_binding.py`
- `tests/workflow_agent3_write_pilot_final_gate.py`
- `tests/workflow_agent3_write_pilot_negative_operator.py`
- `tests/workflow_agent3_write_pilot_positive_operator.py`
- `tests/workflow_agent3_write_pilot_preflight.py`
- `tests/workflow_agent3_write_pilot_recorder.py`
- `tests/workflow_agent3_write_pilot_report.py`
- `tests/workflow_agent4_a4_18r_audit.py`
- `tests/workflow_agent4_a4_18r_fixture.py`
- `tests/workflow_agent4_a4_18r_operator_contract.py`
- `tests/workflow_agent4_a4_22_single_writer_pairing.py`
- `tests/workflow_agent4_a4_25f_audit.py`
- `tests/workflow_agent4_a4_25f_evidence_completion.py`
- `tests/workflow_agent4_a4_25f_operator_contract.py`
- `tests/workflow_agent4_a4_25f_physical_snapshot_harness.py`
- `tests/workflow_agent4_campaign_list_paging.py`
- `tests/workflow_agent4_dormant_runtime.py`
- `tests/workflow_agent4_evidence_records.py`
- `tests/workflow_agent4_foundation.py`
- `tests/workflow_agent4_pr_description.py`
- `tests/workflow_agent4_read_product_integration.py`
- `tests/workflow_agent4_storage_boundary.py`
- `tests/workflow_android_answer_status.py`
- `tests/workflow_android_apk_certificate.py`
- `tests/workflow_android_cloud_answer.py`
- `tests/workflow_android_credential_commit.py`
- `tests/workflow_android_delete_asks_first.py`
- `tests/workflow_android_media_entry.py`
- `tests/workflow_android_palette_divergence.py`
- `tests/workflow_android_reading_column.py`
- `tests/workflow_android_scheduler_picker.py`
- `tests/workflow_android_signing_audit.py`
- `tests/workflow_android_system_back.py`
- `tests/workflow_android_turn_route_fixed.py`
- `tests/workflow_app_backend_route_contract.py`
- `tests/workflow_appliance_lifecycle_updater_chain.py`
- `tests/workflow_baseline_one_click.py`
- `tests/workflow_bodyrig_contracts.py`
- `tests/workflow_bodyrig_demo_body.py`
- `tests/workflow_brand_no_token_duplicates.py`
- `tests/workflow_browser_peer_public_validation.py`
- `tests/workflow_browser_peer_public_validation_operator.py`
- `tests/workflow_candidate_campaign.py`
- `tests/workflow_candidate_freeze.py`
- `tests/workflow_candidate_gate.py`
- `tests/workflow_chain_argument_check.py`
- `tests/workflow_ci_pr_scope.py`
- `tests/workflow_client_capability_gates.py`
- `tests/workflow_client_microcopy_parity.py`
- `tests/workflow_client_path_segments.py`
- `tests/workflow_consciousness_core_contract.py`
- `tests/workflow_consciousness_live_lifecycle_operator.py`
- `tests/workflow_contract_adapter.py`
- `tests/workflow_current_state.py`
- `tests/workflow_data_sharing_decision.py`
- `tests/workflow_dep_pins.py`
- `tests/workflow_design_token_contrast.py`
- `tests/workflow_design_tokens.py`
- `tests/workflow_desktop_agent3_termination_ui_contract.py`
- `tests/workflow_desktop_shell_theme_tokens.py`
- `tests/workflow_dev_appliance_runtime_dir.py`
- `tests/workflow_dev_follow_main.py`
- `tests/workflow_doc_authority.py`
- `tests/workflow_doc_candidate_freshness.py`
- `tests/workflow_ed25519_runtime.py`
- `tests/workflow_egress_lease_quiesce.py`
- `tests/workflow_egress_probe_semantics.py`
- `tests/workflow_era_pins.py`
- `tests/workflow_exact_head_concurrency.py`
- `tests/workflow_freeze_check.py`
- `tests/workflow_freeze_guard.py`
- `tests/workflow_frozen_voice_package.py`
- `tests/workflow_frozen_worker_cold_start.py`
- `tests/workflow_gates_read_code.py`
- `tests/workflow_kaliv_delivery_report.py`
- `tests/workflow_kaliv_env_parser.py`
- `tests/workflow_kaliv_system_release_bind_consciousness.py`
- `tests/workflow_kaliv_v1_gate_board.py`
- `tests/workflow_kaliv_v1_rig_smoke.py`
- `tests/workflow_kaliv_vr_renderer.py`
- `tests/workflow_landing_go.py`
- `tests/workflow_launcher_bytecode.py`
- `tests/workflow_media_chat_probe.py`
- `tests/workflow_media_env_set.py`
- `tests/workflow_media_gallery_asset.py`
- `tests/workflow_media_gallery_catalog.py`
- `tests/workflow_media_gallery_contract_fixture.py`
- `tests/workflow_media_gallery_index_writer.py`
- `tests/workflow_media_gallery_range.py`
- `tests/workflow_media_gallery_store.py`
- `tests/workflow_media_generation_boundary.py`
- `tests/workflow_media_release_preflight.py`
- `tests/workflow_milestone3_current_main.py`
- `tests/workflow_milestone3_current_main_handoff.py`
- `tests/workflow_mrbody_cross_repo_contract.py`
- `tests/workflow_ollama_egress_family.py`
- `tests/workflow_ollama_egress_lock_static.py`
- `tests/workflow_ollama_egress_refusal_probe.py`
- `tests/workflow_ollama_egress_second_look.py`
- `tests/workflow_ollama_inference_benchmark.py`
- `tests/workflow_ollama_local_perf_probe.py`
- `tests/workflow_ollama_local_perf_probe_edges.py`
- `tests/workflow_pairing_link_parity.py`
- `tests/workflow_person_create.py`
- `tests/workflow_personal_memory_trial.py`
- `tests/workflow_physical_reservation_authority_races.py`
- `tests/workflow_physical_reservation_directory_history.py`
- `tests/workflow_physical_validation_campaign.py`
- `tests/workflow_physical_validation_campaign_task_ui.py`
- `tests/workflow_physical_validation_final_gate.py`
- `tests/workflow_prepare_first_body.py`
- `tests/workflow_process_tree.py`
- `tests/workflow_proof_campaign_gate_receipt_rule_matrix.py`
- `tests/workflow_proof_campaign_gate_receipt_unknown_gate.py`
- `tests/workflow_proof_campaign_outputs_ignored.py`
- `tests/workflow_proof_campaign_owned_pairing.py`
- `tests/workflow_proof_campaign_skip_fail_closed.py`
- `tests/workflow_proof_scope_git_fail_closed.py`
- `tests/workflow_ps1_encoding.py`
- `tests/workflow_python_suite_shards.py`
- `tests/workflow_release.py`
- `tests/workflow_release_build_rehearsal.py`
- `tests/workflow_release_evidence_replay.py`
- `tests/workflow_release_fingerprint.py`
- `tests/workflow_release_tag_guard.py`
- `tests/workflow_remaining_physical_pilots.py`
- `tests/workflow_repository_authority.py`
- `tests/workflow_repository_authority_wrapper.py`
- `tests/workflow_rig_preflight.py`
- `tests/workflow_rig_simulator.py`
- `tests/workflow_route_inventory.py`
- `tests/workflow_runner_offline.py`
- `tests/workflow_scheduler_m2_composition.py`
- `tests/workflow_scheduler_pilot_evidence.py`
- `tests/workflow_scheduler_pilot_operator.py`
- `tests/workflow_scheduler_pilot_wizard.py`
- `tests/workflow_screen_insets.py`
- `tests/workflow_software_exact_green_assembler.py`
- `tests/workflow_spec_contract.py`
- `tests/workflow_stack_starter_scheduler_env.py`
- `tests/workflow_stage_a_checkpoint.py`
- `tests/workflow_stage_a_dead_pin.py`
- `tests/workflow_stage_a_one_click.py`
- `tests/workflow_stage_a_operator_surface.py`
- `tests/workflow_stage_a_phone_test.py`
- `tests/workflow_stage_a_physical_operator.py`
- `tests/workflow_stage_a_resume_cleanup.py`
- `tests/workflow_stage_a_scheduler_easy.py`
- `tests/workflow_stage_a_scheduler_finalize.py`
- `tests/workflow_stage_a_scheduler_publish.py`
- `tests/workflow_stage_a_scheduler_stop.py`
- `tests/workflow_stage_a_voice_test.py`
- `tests/workflow_stage_b_admission_parallel.py`
- `tests/workflow_stage_b_cache_manifest.py`
- `tests/workflow_stage_b_chain_fingerprint.py`
- `tests/workflow_stage_b_chain_verdict.py`
- `tests/workflow_stage_b_first_checkpoint.py`
- `tests/workflow_stage_b_one_click.py`
- `tests/workflow_stage_b_physical_gate.py`
- `tests/workflow_stage_b_reboot_proof.py`
- `tests/workflow_stage_b_shadow_report.py`
- `tests/workflow_stage_b_verdict.py`
- `tests/workflow_stage_b_waits_for_ollama.py`
- `tests/workflow_stage_b_weighted_sharding.py`
- `tests/workflow_stage_wizards_from_powershell7.py`
- `tests/workflow_staged_promotion_runbook.py`
- `tests/workflow_stale_check.py`
- `tests/workflow_success_harness.py`
- `tests/workflow_t037_provider_request_boundary.py`
- `tests/workflow_t037_read_connector_boundary.py`
- `tests/workflow_test_coverage.py`
- `tests/workflow_tool_actor_activation_probe.py`
- `tests/workflow_trial_kit.py`
- `tests/workflow_updater_status_consistency.py`
- `tests/workflow_validation_stack_v1_gates.py`
- `tests/workflow_voice_change_observations.py`
- `tests/workflow_voice_manual_evidence.py`
- `tests/workflow_voice_runtime_preflight.py`
- `tests/workflow_voicerig_cross_repo_contract.py`
- `tests/workflow_wav_check.py`
- `tests/workflow_web_research_parity.py`
- `tests/workflow_windows_lease_dir_acl_junction.py`
- `tests/workflow_worker_entrypoints.py`
- `tests/workflow_worker_package_parity.py`
