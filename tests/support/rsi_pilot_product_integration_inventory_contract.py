"""Adversarial contracts for ADR-DC-018 inventory and ADR-DC-019 selection requirements."""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SUPPORT = ROOT / "tests" / "support"
if str(SUPPORT) not in sys.path:
    sys.path.insert(0, str(SUPPORT))

from source_code import code_of  # noqa: E402

DEVCONTROL_SRC = ROOT / "devcontrol" / "src"
if str(DEVCONTROL_SRC) not in sys.path:
    sys.path.insert(0, str(DEVCONTROL_SRC))

from kaliv_dev_control import catalog  # noqa: E402
from rsi_pilot_integration_selection_candidate_contract import (  # noqa: E402
    run_contract as run_selection_candidate_contract,
)
from rsi_pilot_product_integration_selection_proposal_contract import (  # noqa: E402
    run_contract as run_selection_proposal_contract,
)

INVENTORY_PATH = ROOT / "docs" / "devcontrol" / "dc-l16" / "product-integration-inventory.json"
SCHEMA_PATH = ROOT / "devcontrol" / "schemas" / "rsi-pilot-product-integration-inventory-v1.schema.json"
HANDOFF_PATH = (
    ROOT / "docs" / "devcontrol" / "dc-l16" / "product-integration-implementation-handoff.json"
)
UI_HANDOFF_PATH = (
    ROOT / "docs" / "devcontrol" / "dc-l16" / "product-ui-observer-handoff.json"
)
SENSOR_CONTROL_HANDOFF_PATH = (
    ROOT / "docs" / "devcontrol" / "dc-l16" / "visionrig-sensor-control-handoff.json"
)
MEDIA_JOB_ROUTE_TRANSITION_PATH = (
    ROOT / "docs" / "devcontrol" / "dc-l16" / "media-job-route-source-transition.json"
)
NEXUS_ROUTE_TRANSITION_PATH = ROOT / "docs" / "devcontrol" / "dc-l16" / "nexus-catalog-route-transition.json"
TASK_ROUTES_TRANSITION_PATH = ROOT / "docs" / "devcontrol" / "dc-l16" / "task-routes-transition.json"
MEMORY_GRANT_TRANSITION_PATH = ROOT / "docs" / "devcontrol" / "dc-l16" / "personal-memory-grant-admin-route-transition.json"
MEMORY_DEVICE_TRANSITION_PATH = ROOT / "docs" / "devcontrol" / "dc-l16" / "personal-memory-device-routes-transition.json"
NEXUS_DIALOG_TRANSITION_PATH = (
    ROOT / "docs" / "devcontrol" / "dc-l16" / "nexus-catalog-control-center-transition.json"
)
SELECTION_REQUIREMENTS_PATH = (
    ROOT / "docs" / "devcontrol" / "dc-l16" / "product-integration-selection-requirements.json"
)
SELECTION_REQUIREMENTS_SCHEMA_PATH = (
    ROOT
    / "devcontrol"
    / "schemas"
    / "rsi-pilot-product-integration-selection-requirements-v1.schema.json"
)

EXPECTED = (
    (
        "desktop.control-center",
        "desktop/composeApp/src/main/kotlin/dk/ternedal/modelrig/desktop/ControlCenterDialog.kt",
        "0a9498ac0fe61ea742a47c1d6be1cf7886992321",
    ),
    (
        "android.control-center",
        "android/app/src/main/java/dk/ternedal/modelrig/ui/ControlCenterScreen.kt",
        "82643d7cefe9a9c249e8e7cc8b480d9989b38606",
    ),
    (
        "backend.local-api-host-pattern",
        "backend/internal/httpapi/server.go",
        "6085d525ff86a3d2b5c7cdece20bcaeace896e85",
    ),
)


def _git_blob_sha(path: Path) -> str:
    data = path.read_bytes()
    header = f"blob {len(data)}\0".encode("ascii")
    return hashlib.sha1(header + data).hexdigest()


def _load(path: Path) -> dict:
    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def _assert_selection_requirements() -> None:
    requirements = _load(SELECTION_REQUIREMENTS_PATH)
    schema = _load(SELECTION_REQUIREMENTS_SCHEMA_PATH)

    assert requirements["schema"] == "kaliv-rsi-dc-l16-product-integration-selection-requirements/v1"
    assert requirements["repository"] == "Ternedal/ModelRig"
    assert schema["properties"]["schema"]["const"] == requirements["schema"]
    assert schema["properties"]["repository"]["const"] == requirements["repository"]

    source = requirements["source_inventory"]
    assert source == {
        "source_head_sha": "30be16b320acd6655c07ab1476cceaead547e3e3",
        "inventory_path": "docs/devcontrol/dc-l16/product-integration-inventory.json",
        "inventory_git_blob_sha": "babad0dfc82ad359ee053817bae2674a8f8b38a0",
        "candidate_ids": [candidate_id for candidate_id, _, _ in EXPECTED],
    }
    assert _git_blob_sha(INVENTORY_PATH) == source["inventory_git_blob_sha"]

    source_schema = schema["properties"]["source_inventory"]["properties"]
    assert source_schema["source_head_sha"]["const"] == source["source_head_sha"]
    assert source_schema["inventory_path"]["const"] == source["inventory_path"]
    assert source_schema["inventory_git_blob_sha"]["const"] == source["inventory_git_blob_sha"]
    schema_candidate_ids = [item["const"] for item in source_schema["candidate_ids"]["prefixItems"]]
    assert schema_candidate_ids == source["candidate_ids"]

    binding = requirements["binding_requirements"]
    assert binding == {
        "verified_human_pilot_decision_required": True,
        "positive_human_pilot_decision_required": True,
        "exact_single_trial_scope_required": True,
        "operator_surface_must_equal_signed_scope": True,
        "known_surface_must_bind_inventory_candidate": True,
        "unknown_surface_requires_fresh_exact_source_inventory": True,
        "selected_task_must_equal_single_trial_task": True,
        "workspace_digest_must_equal_single_trial_scope": True,
        "local_commit_policy_must_not_broaden_signed_scope": True,
    }
    for key, value in binding.items():
        assert value is True, key
        assert schema["properties"]["binding_requirements"]["properties"][key]["const"] is True

    decisions = requirements["product_design_decisions_required"]
    assert set(decisions) == {
        "operator_surface",
        "feature_flag_name",
        "product_route",
        "runtime_observer",
        "task_registry",
        "workspace_policy",
        "review_authorization_roles",
        "kill_revoke_cleanup",
        "local_commit_policy",
    }
    for key, value in decisions.items():
        assert value is True, key
        assert schema["properties"]["product_design_decisions_required"]["properties"][key]["const"] is True

    selection = requirements["selection_state"]
    assert set(selection) == {
        "human_selection_recorded",
        "operator_surface_selected",
        "feature_flag_selected",
        "product_route_selected",
        "runtime_observer_selected",
        "task_registry_selected",
        "workspace_policy_selected",
        "review_authorization_roles_selected",
        "kill_revoke_cleanup_selected",
        "local_commit_policy_selected",
    }
    for key, value in selection.items():
        assert value is False, key
        assert schema["properties"]["selection_state"]["properties"][key]["const"] is False

    authority = requirements["authority_state"]
    assert authority["normal_command_catalog_empty"] is True
    assert authority["authority"] == "dc-l16-product-integration-selection-requirements-only"
    for key in (
        "integration_ready",
        "preflight_observed",
        "preflight_satisfied",
        "pilot_start_authorized",
        "product_pilot_started",
        "remote_write_authorized",
        "push_authorized",
        "pr_mutation_authorized",
        "merge_authorized",
        "release_authorized",
        "deploy_authorized",
        "production_activation_authorized",
    ):
        assert authority[key] is False, key

    authority_schema = schema["properties"]["authority_state"]["properties"]
    assert authority_schema["normal_command_catalog_empty"]["const"] is True
    assert authority_schema["authority"]["const"] == authority["authority"]
    for key in authority:
        if key not in {"normal_command_catalog_empty", "authority"}:
            assert authority_schema[key]["const"] is False


def run_contract() -> None:
    inventory = _load(INVENTORY_PATH)
    schema = _load(SCHEMA_PATH)
    handoff = _load(HANDOFF_PATH) if HANDOFF_PATH.is_file() else None
    ui_handoff = _load(UI_HANDOFF_PATH) if UI_HANDOFF_PATH.is_file() else None
    sensor_control_handoff = (
        _load(SENSOR_CONTROL_HANDOFF_PATH)
        if SENSOR_CONTROL_HANDOFF_PATH.is_file()
        else None
    )

    assert inventory["schema"] == "kaliv-rsi-dc-l16-product-integration-inventory/v1"
    assert inventory["repository"] == "Ternedal/ModelRig"
    assert inventory["source_parent_sha"] == "7cc350fc50baad9f48fae88f76b6ad17b3a3817f"
    assert schema["properties"]["source_parent_sha"]["const"] == inventory["source_parent_sha"]

    transitions: dict[str, list[dict]] = {}
    if handoff is not None:
        transition = handoff["tracked_source_transition"]
        assert handoff["source_inventory_head_sha"] == "30be16b320acd6655c07ab1476cceaead547e3e3"
        assert transition["path"] == "backend/internal/httpapi/server.go"
        assert transition["from_git_blob_sha"] == "6085d525ff86a3d2b5c7cdece20bcaeace896e85"
        transitions.setdefault(transition["path"], []).append(transition)

    if ui_handoff is not None:
        ui_transition = ui_handoff["tracked_source_transition"]
        assert ui_handoff["source_product_status_head_sha"] == "b7acd3db6e88a4316375923d4cf1f5be2cde51a8"
        assert ui_handoff["implementation_choice"]["human_pilot_go_verified"] is False
        assert ui_handoff["implementation_choice"]["executor_wired"] is False
        assert ui_handoff["implementation_choice"]["start_control_present"] is False
        assert ui_transition["path"] == (
            "desktop/composeApp/src/main/kotlin/dk/ternedal/modelrig/desktop/ControlCenterDialog.kt"
        )
        assert ui_transition["from_git_blob_sha"] == "0a9498ac0fe61ea742a47c1d6be1cf7886992321"
        transitions.setdefault(ui_transition["path"], []).append(ui_transition)

    if sensor_control_handoff is not None:
        sensor_transition = sensor_control_handoff["tracked_source_transition"]
        assert sensor_control_handoff["predecessor_server_blob_sha"] == (
            "582b163d7a71a934b43671ddad62a5644df3087e"
        )
        assert sensor_transition["path"] == "backend/internal/httpapi/server.go"
        assert sensor_transition["from_git_blob_sha"] == (
            "582b163d7a71a934b43671ddad62a5644df3087e"
        )
        transitions.setdefault(sensor_transition["path"], []).append(sensor_transition)

    if MEDIA_JOB_ROUTE_TRANSITION_PATH.is_file():
        media_transition_record = _load(MEDIA_JOB_ROUTE_TRANSITION_PATH)
        assert media_transition_record["schema"] == "kaliv-media-job-route-source-transition/v1"
        assert media_transition_record["repository"] == "Ternedal/ModelRig"
        assert media_transition_record["scope"] == "media-job-route-registration-only"
        assert media_transition_record["implementation_choice"] == {
            "feature_flag": "KALIV_MEDIA_JOBS_API",
            "default_off": True,
            "bearer_authenticated": True,
            "loopback_worker_required": True,
            "production_activation": False,
        }
        media_transition = media_transition_record["tracked_source_transition"]
        assert media_transition == {
            "path": "backend/internal/httpapi/server.go",
            "from_git_blob_sha": "f9b646350c70900ec256387b7a7e544d2de3eb0b",
            "to_git_blob_sha": "150ae8bec0a45fc8f40a353e889a109e1482eb36",
        }
        transitions.setdefault(media_transition["path"], []).append(media_transition)
    # Explicitly recorded media route integration extends the sealed server
    # transition chain. Never relax the final blob equality assertion.
    media_transition_path = ROOT / "docs" / "devcontrol" / "dc-l16" / "media-gallery-server-transition.json"
    if media_transition_path.is_file():
        media_transition = _load(media_transition_path)
        assert media_transition["schema"] == "kaliv-media-server-source-transition/v1"
        assert media_transition["repository"] == "Ternedal/ModelRig"
        transition = media_transition["tracked_source_transition"]
        assert transition["path"] == "backend/internal/httpapi/server.go"
        assert transition["from_git_blob_sha"] == "150ae8bec0a45fc8f40a353e889a109e1482eb36"
        transitions.setdefault(transition["path"], []).append(transition)

    # #2600: Unified U1-S1 conversation authority. Route registration only,
    # default off, behind authMW, no worker. Extends the sealed server chain
    # after the media gallery transition. Exact, never relaxed.
    conv_transition_path = ROOT / "docs" / "devcontrol" / "dc-l16" / "conversation-route-source-transition.json"
    if conv_transition_path.is_file():
        conv = _load(conv_transition_path)
        assert conv["schema"] == "kaliv-conversation-route-source-transition/v1"
        assert conv["repository"] == "Ternedal/ModelRig"
        assert conv["scope"] == "conversation-route-registration-only"
        assert conv["implementation_choice"] == {
            "feature_flag": "KALIV_CONVERSATIONS_API",
            "default_off": True,
            "bearer_authenticated": True,
            "worker_reached": False,
            "production_activation": False,
        }
        assert conv["authority_state"] == {
            "production_activation_authorized": False,
            "merge_authorized": False,
            "release_authorized": False,
        }
        assert conv["tracked_source_transition"] == {
            "path": "backend/internal/httpapi/server.go",
            "from_git_blob_sha": "0cd1fa1117aefdc8a63b1a0d84a5c4db987673fa",
            "to_git_blob_sha": "b2164d06f6254e41ed758dd3975a0f32131ffd6e",
        }
        transitions.setdefault(conv["tracked_source_transition"]["path"], []).append(conv["tracked_source_transition"])

    # #2623: Unified U1 O1 grant administration (Anders 17/12, #2541 comment
    # 7800363179). Two NON-Bearer operator routes registered from
    # registerConversationRoutes; the sealed server.go is unchanged (its blob stays
    # the #2600 chain tail, checked below by the chain). Exact, never relaxed.
    grant_path = ROOT / "docs" / "devcontrol" / "dc-l16" / "conversation-grant-admin-route-transition.json"
    conv_go = ROOT / "backend" / "internal" / "httpapi" / "conversations.go"
    grant_handler_go = ROOT / "backend" / "internal" / "httpapi" / "conversations_grants_admin.go"
    # The record is mandatory as soon as the grant administration exists in code.
    if grant_handler_go.is_file() or "grants/conversations" in conv_go.read_text(encoding="utf-8"):
        assert grant_path.is_file(), "O1 grant administration without its DC-L16 record"
    if grant_path.is_file():
        grant = _load(grant_path)
        assert grant["schema"] == "kaliv-conversation-grant-admin-route-transition/v1"
        assert grant["repository"] == "Ternedal/ModelRig"
        assert grant["scope"] == "conversation-grant-admin-route-only"
        assert grant["authorization"] == {
            "issue": 2541,
            "comment_id": 7800363179,
            "authorized_by": "Ternedal",
            "decision": "O1 grant administered like agent4:read; grant required by default once KALIV_CONVERSATIONS_API is on",
        }
        assert grant["registered_from"] == {
            "path": "backend/internal/httpapi/conversations.go",
            "function": "registerConversationRoutes",
            "handler_path": "backend/internal/httpapi/conversations_grants_admin.go",
        }
        assert grant["routes"] == [
            "PUT /api/v1/admin/devices/{id}/grants/conversations",
            "DELETE /api/v1/admin/devices/{id}/grants/conversations",
        ]
        assert grant["implementation_choice"] == {
            "feature_flag": "KALIV_CONVERSATIONS_GRANT_ADMIN",
            "exact_opt_in_value": "1",
            "default_off": True,
            "bearer_authenticated": False,
            "loopback_only": True,
            "admin_key_env": "MODELRIG_ADMIN_KEY",
            "admin_key_header": "X-Admin-Key",
            "constant_time_key_compare": True,
            "audited": True,
            "fixed_grant": "conversations",
            "independent_of_conversations_api": True,
            "worker_reached": False,
            "production_activation": False,
        }
        assert grant["sealed_server_go"] == {
            "path": "backend/internal/httpapi/server.go",
            "changed": False,
            "git_blob_sha": "b2164d06f6254e41ed758dd3975a0f32131ffd6e",
        }
        # The O1 record states that #2623 left server.go at b2164d06. The file may move
        # on from exactly that blob only through the registered X-A05b2 successor
        # (#2541 comment 7887516030); the chain check below binds the current blob.
        if _git_blob_sha(ROOT / "backend/internal/httpapi/server.go") != grant["sealed_server_go"]["git_blob_sha"]:
            assert NEXUS_ROUTE_TRANSITION_PATH.is_file(), "server.go moved past the O1 record without a transition"
            assert _load(NEXUS_ROUTE_TRANSITION_PATH)["tracked_source_transition"]["from_git_blob_sha"] == (
                grant["sealed_server_go"]["git_blob_sha"]
            )
        assert grant["authority_state"] == {
            "production_activation_authorized": False,
            "merge_authorized": False,
            "release_authorized": False,
        }

        # Bound to the exact source of the boundary, not to markers: the whole route
        # registration, the handler, and the loopback / client-IP / key helpers it relies
        # on. Any added route (Handle or HandleFunc, direct or delegated), a widened
        # opt-in, or a weakened guard changes a hash and fails here.
        pinned = grant["pinned_sources"]
        assert pinned["normalization"].startswith("tests/support/source_code.py code_of")
        # The hashes are those of the O1 authorization itself, fixed HERE and not read from
        # the record: changing a guard and the record's hash together is still a failure;
        # a new boundary needs a new, reviewed transition (review 6394605397).
        expected_functions = [
            ("backend/internal/httpapi/conversations.go", "func (s *server) registerConversationRoutes()",
             "c7eddd22f2de37d037f8750f9f214d203d57b553b810350f5fd369d0d6b7aeab"),
            ("backend/internal/httpapi/conversations_grants_admin.go", "func (s *server) handleConversationsGrantAdmin(",
             "1ed13bee826a25a9b94c3ca9af1b6207a4dda66234f63e05b0312477b74b6a74"),
            ("backend/internal/httpapi/handlers.go", "func isLoopbackRemote(",
             "c9a335dde8011a5a2c889325bb21bbb945e69816a2abcc658185dfbeae728eb0"),
            ("backend/internal/httpapi/handlers.go", "func clientIP(",
             "266b7706362bb5d834096fefb85204747282b8171106d2b9cf523f5b656f9567"),
            ("backend/internal/httpapi/agent4_grants_admin.go", "func constantTimeSecretEqual(",
             "54db483fcebb9648efc8761057329ad5ee90f7a8c6c0474e49efa3635dac5d81"),
        ]
        assert [(f["path"], f["signature"], f["sha256"]) for f in pinned["functions"]] == expected_functions
        for f in pinned["functions"]:
            source = code_of(ROOT / f["path"])
            assert source.count(f["signature"]) == 1, f["signature"]
            start = source.index(f["signature"])
            body = source[start: source.index("\n}\n", start) + 2]
            digest = hashlib.sha256(" ".join(body.split()).encode("utf-8")).hexdigest()
            assert digest == f["sha256"], f"unregistered change to {f['signature']} in {f['path']}"
        source = code_of(conv_go)
        start = source.index("func (s *server) registerConversationRoutes()")
        register_body = source[start: source.index("\n}\n", start) + 2]
        conv_src = code_of(conv_go)
        assert pinned["flag_constant"] == 'conversationsGrantAdmin = "KALIV_CONVERSATIONS_GRANT_ADMIN"'
        assert " ".join(conv_src.split()).count(pinned["flag_constant"]) == 1
        # The admin handler and its route paths exist only where the authorization says:
        # every non-test httpapi file is read, the two that hold the O1 code included.
        # Exactly one definition and exactly the two pinned registrations, both inside
        # registerConversationRoutes; the path appears nowhere else (no delegated or
        # second registration, no handler reached through another name).
        httpapi = ROOT / "backend" / "internal" / "httpapi"
        handler_refs = 0
        path_refs = 0
        for go_file in sorted(httpapi.glob("*.go")):
            if go_file.name.endswith("_test.go"):
                continue
            text = code_of(go_file)
            handler_refs += text.count("handleConversationsGrantAdmin")
            path_refs += text.count("grants/conversations")
        assert handler_refs == 3, f"handleConversationsGrantAdmin referenced {handler_refs} times (want 1 definition + 2 registrations)"
        assert register_body.count("s.handleConversationsGrantAdmin") == 2
        assert path_refs == 2 and register_body.count("grants/conversations") == 2, "grant admin path outside the pinned registration"
        handler_src = code_of(grant_handler_go)
        assert handler_src.count("func (s *server) handleConversationsGrantAdmin(") == 1

    # #1344: Anders' registered transition for the sealed Android Control Center
    # (presentation of the scheduler's raw last_error only). Exact, never relaxed.
    cc_transition_path = ROOT / "docs" / "devcontrol" / "dc-l16" / "control-center-runtime-error-transition.json"
    if cc_transition_path.is_file():
        cc = _load(cc_transition_path)
        assert cc["schema"] == "kaliv-control-center-source-transition/v1"
        assert cc["repository"] == "Ternedal/ModelRig"
        assert cc["scope"] == "control-center-runtime-error-presentation-only"
        assert cc["authorization"]["issue"] == 1344
        assert cc["authorization"]["authorized_by"] == "Ternedal"
        assert cc["implementation_choice"] == {
            "presentation_only": True,
            "raw_last_error_rendered": False,
            "http_client_changed": False,
            "scheduler_semantics_changed": False,
            "production_activation": False,
        }
        assert cc["tracked_source_transition"] == {
            "path": "android/app/src/main/java/dk/ternedal/modelrig/ui/ControlCenterScreen.kt",
            "from_git_blob_sha": "82643d7cefe9a9c249e8e7cc8b480d9989b38606",
            "to_git_blob_sha": "6f5243af7354ec10b6ebf1607c325fa4aca56914",
        }
        transitions.setdefault(cc["tracked_source_transition"]["path"], []).append(cc["tracked_source_transition"])

    # X-A05b2 (Anders 2026-12-20, #2541 comment 7887516030): the default-off Nexus
    # catalog route in server.go and its read-only section in the desktop dialog.
    # Two registered transitions, exact and never relaxed. The records are mandatory
    # as soon as the route or the section exists in the sealed sources.
    server_src = code_of(ROOT / "backend/internal/httpapi/server.go")
    dialog_src = code_of(ROOT / EXPECTED[0][1])
    if "/api/v1/control-center/nexus-catalog" in server_src:
        assert NEXUS_ROUTE_TRANSITION_PATH.is_file(), "Nexus catalog route without its DC-L16 record"
    if "DesktopControlCenterNexusCatalogSection" in dialog_src:
        assert NEXUS_DIALOG_TRANSITION_PATH.is_file(), "Nexus catalog section without its DC-L16 record"
    nexus_authorization = {
        "issue": 2541,
        "comment_id": 7887516030,
        "authorized_by": "Ternedal",
        "decision": "X-A05b2 re-landed through registered DC-L16 transitions for server.go and ControlCenterDialog.kt; route exact default-off behind authMW",
    }
    nexus_authority_state = {
        "production_activation_authorized": False,
        "merge_authorized": False,
        "release_authorized": False,
    }
    if NEXUS_ROUTE_TRANSITION_PATH.is_file():
        route = _load(NEXUS_ROUTE_TRANSITION_PATH)
        assert route["schema"] == "kaliv-nexus-catalog-route-source-transition/v1"
        assert route["repository"] == "Ternedal/ModelRig"
        assert route["scope"] == "nexus-catalog-route-registration-only"
        assert route["authorization"] == nexus_authorization
        assert route["routes"] == ["GET /api/v1/control-center/nexus-catalog"]
        assert route["implementation_choice"] == {
            "feature_flag": "KALIV_NEXUS_CATALOG_API",
            "exact_opt_in_value": "1",
            "default_off": True,
            "bearer_authenticated": True,
            "read_only": True,
            "worker_reached": True,
            "model_input": False,
            "tool_execution": False,
            "production_activation": False,
        }
        assert route["authority_state"] == nexus_authority_state
        assert route["tracked_source_transition"] == {
            "path": "backend/internal/httpapi/server.go",
            "from_git_blob_sha": "b2164d06f6254e41ed758dd3975a0f32131ffd6e",
            "to_git_blob_sha": "b7e67392bd9c1da43f6bf078a7d02d2bf9093b7e",
        }
        transitions.setdefault("backend/internal/httpapi/server.go", []).append(route["tracked_source_transition"])
        # Bound to the source, not only to the blob: exactly one registration, GET only,
        # behind authMW, inside the exact opt-in, and the route path nowhere else in the
        # non-test httpapi sources (no second or delegated registration).
        guarded = (
            'if os.Getenv("KALIV_NEXUS_CATALOG_API") == "1" { '
            's.mux.Handle("GET /api/v1/control-center/nexus-catalog", '
            "s.authMW(http.HandlerFunc(s.handleControlCenterNexusCatalog))) }"
        )
        assert " ".join(server_src.split()).count(guarded) == 1, "Nexus route outside its exact default-off guard"
        route_refs = 0
        handler_refs = 0
        for go_file in sorted((ROOT / "backend" / "internal" / "httpapi").glob("*.go")):
            if go_file.name.endswith("_test.go"):
                continue
            text = code_of(go_file)
            route_refs += text.count("/api/v1/control-center/nexus-catalog")
            handler_refs += text.count("handleControlCenterNexusCatalog")
        assert route_refs == 1, f"Nexus route path referenced {route_refs} times (want the one guarded registration)"
        assert handler_refs == 2, f"handleControlCenterNexusCatalog referenced {handler_refs} times (want 1 definition + 1 registration)"
    # U2-M1 (#2655): administration of the personal_memory grant (Anders 24/12, #2541
    # comment 8027589411). One call in server.go, two NON-Bearer operator routes. The whole
    # record is fixed HERE, hashes included: changing a guard together with the record is
    # still a failure; a new boundary needs a new, reviewed transition.
    httpapi_dir = ROOT / "backend" / "internal" / "httpapi"
    memory_admin_go = httpapi_dir / "personal_memory_admin.go"
    if memory_admin_go.is_file() or "registerPersonalMemoryRoutes" in server_src:
        assert MEMORY_GRANT_TRANSITION_PATH.is_file(), "personal memory grant administration without its DC-L16 record"
    if MEMORY_GRANT_TRANSITION_PATH.is_file():
        memory = _load(MEMORY_GRANT_TRANSITION_PATH)
        assert memory.pop("purpose")
        assert memory == {'schema': 'kaliv-personal-memory-grant-admin-route-transition/v1',
         'repository': 'Ternedal/ModelRig',
         'scope': 'personal-memory-grant-admin-route-only',
         'authorization': {'issue': 2541,
                           'comment_id': 8027589411,
                           'authorized_by': 'Ternedal',
                           'decision': 'personal_memory grant administered like conversations and agent4:read'},
         'registered_from': {'path': 'backend/internal/httpapi/personal_memory_admin.go',
                             'function': 'registerPersonalMemoryRoutes',
                             'handler_path': 'backend/internal/httpapi/personal_memory_admin.go'},
         'routes': ['PUT /api/v1/admin/devices/{id}/grants/personal-memory',
                    'DELETE /api/v1/admin/devices/{id}/grants/personal-memory'],
         'implementation_choice': {'feature_flag': 'KALIV_PERSONAL_MEMORY_GRANT_ADMIN',
                                   'exact_opt_in_value': '1',
                                   'default_off': True,
                                   'bearer_authenticated': False,
                                   'loopback_only': True,
                                   'admin_key_env': 'MODELRIG_ADMIN_KEY',
                                   'admin_key_header': 'X-Admin-Key',
                                   'constant_time_key_compare': True,
                                   'audited': True,
                                   'fixed_grant': 'personal_memory',
                                   'independent_of_memory_flags': True,
                                   'worker_reached': True,
                                   'worker_reached_for': 'on revoke only: asks the loopback worker whether a memory write '
                                                         'begun before a backend restart has ended',
                                   'production_activation': False},
         'authority_state': {'production_activation_authorized': False,
                             'merge_authorized': False,
                             'release_authorized': False},
         'tracked_source_transition': {'path': 'backend/internal/httpapi/server.go',
                                       'from_git_blob_sha': 'b7e67392bd9c1da43f6bf078a7d02d2bf9093b7e',
                                       'to_git_blob_sha': '6fe8fd2474db35104dec4942bdc95ccd9bd4a8c6'},
         'pinned_sources': {'normalization': 'tests/support/source_code.py code_of (comments stripped), the function '
                                             'from its signature to its closing brace at column 0, whitespace runs '
                                             'collapsed to one space, sha256 of the UTF-8 text',
                            'functions': [{'path': 'backend/internal/httpapi/personal_memory_admin.go',
                                           'signature': 'func (s *server) registerPersonalMemoryRoutes()',
                                           'sha256': 'd172b31c09792451985dff1334ca48c23f1d364dfac0a8a199610cddb1b364d9'},
                                          {'path': 'backend/internal/httpapi/personal_memory_admin.go',
                                           'signature': 'func (s *server) handlePersonalMemoryGrantAdmin(',
                                           'sha256': 'c963182d81f0ce80de0b6e45530a5934c412fc0a4519cc8e812c84554b66873b'},
                                          {'path': 'backend/internal/httpapi/handlers.go',
                                           'signature': 'func isLoopbackRemote(',
                                           'sha256': 'c9a335dde8011a5a2c889325bb21bbb945e69816a2abcc658185dfbeae728eb0'},
                                          {'path': 'backend/internal/httpapi/handlers.go',
                                           'signature': 'func clientIP(',
                                           'sha256': '266b7706362bb5d834096fefb85204747282b8171106d2b9cf523f5b656f9567'},
                                          {'path': 'backend/internal/httpapi/agent4_grants_admin.go',
                                           'signature': 'func constantTimeSecretEqual(',
                                           'sha256': '54db483fcebb9648efc8761057329ad5ee90f7a8c6c0474e49efa3635dac5d81'}],
                            'flag_constant': 'personalMemoryGrantAdmin = "KALIV_PERSONAL_MEMORY_GRANT_ADMIN"'}}
        transitions.setdefault("backend/internal/httpapi/server.go", []).append(memory["tracked_source_transition"])
        for f in memory["pinned_sources"]["functions"]:
            source = code_of(ROOT / f["path"])
            assert source.count(f["signature"]) == 1, f["signature"]
            start = source.index(f["signature"])
            body = source[start: source.index("\n}\n", start) + 2]
            digest = hashlib.sha256(" ".join(body.split()).encode("utf-8")).hexdigest()
            assert digest == f["sha256"], f"unregistered change to {f['signature']} in {f['path']}"
        admin_src = " ".join(code_of(memory_admin_go).split())
        assert admin_src.count(memory["pinned_sources"]["flag_constant"]) == 1
        # The names and the path exist nowhere else in the non-test sources: no second,
        # delegated or renamed registration.
        found = {"handlePersonalMemoryGrantAdmin": 0, "registerPersonalMemoryRoutes": 0, "grants/personal-memory": 0,
                 "personalMemoryGrantAdmin": 0, "SetPersonalMemoryGrant": 0}
        for go_file in sorted((ROOT / "backend").rglob("*.go")):
            if go_file.name.endswith("_test.go"):
                continue
            text = code_of(go_file)
            for name in found:
                found[name] += text.count(name)
        # definition + 2 registrations; definition + the call; 2 paths; constant + its use; store method + its use
        assert found == {"handlePersonalMemoryGrantAdmin": 3, "registerPersonalMemoryRoutes": 2, "grants/personal-memory": 2,
                         "personalMemoryGrantAdmin": 2, "SetPersonalMemoryGrant": 2}, found
    # U3-M1b/M1c (#2264): administration of the tasks grant, and the list of tasks (Anders 2/1-2027, #2541
    # comment 8313348262). One call in server.go. Fixed HERE like the records above.
    tasks_go = httpapi_dir / "tasks_grant_admin.go"
    if tasks_go.is_file() or "registerTaskRoutes" in server_src or TASK_ROUTES_TRANSITION_PATH.is_file():
        tasks = _load(TASK_ROUTES_TRANSITION_PATH)
        assert tasks.pop("purpose")
        assert tasks == {'schema': 'kaliv-task-routes-transition/v1',
         'repository': 'Ternedal/ModelRig',
         'scope': 'tasks-grant-admin-and-task-list-routes-only',
         'authorization': {'issue': 2541,
                           'comment_id': 8313348262,
                           'authorized_by': 'Ternedal',
                           'decision': 'tasks grant administered on the rig like conversations and memory; a device may list '
                                       'the tasks it may see, without what was asked'},
         'registered_from': {'path': 'backend/internal/httpapi/tasks_grant_admin.go',
                             'function': 'registerTaskRoutes',
                             'handler_path': 'backend/internal/httpapi/tasks_grant_admin.go'},
         'routes': ['PUT /api/v1/admin/devices/{id}/grants/tasks',
                    'DELETE /api/v1/admin/devices/{id}/grants/tasks',
                    'GET /api/v1/experimental/agent3/task/runs'],
         'implementation_choice': {'grant_administration': {'feature_flag': 'KALIV_TASKS_GRANT_ADMIN',
                                                            'exact_opt_in_value': '1',
                                                            'default_off': True,
                                                            'bearer_authenticated': False,
                                                            'loopback_only': True,
                                                            'admin_key_env': 'MODELRIG_ADMIN_KEY',
                                                            'admin_key_header': 'X-Admin-Key',
                                                            'constant_time_key_compare': True,
                                                            'audited': True,
                                                            'fixed_grant': 'tasks',
                                                            'independent_of_agent3': True,
                                                            'worker_reached': False},
                                   'task_list': {'feature_flag': 'KALIV_AGENT3_ENABLED',
                                                 'exact_opt_in_value': '1',
                                                 'default_off': True,
                                                 'bearer_authenticated': True,
                                                 'read_only': True,
                                                 'loopback_worker_only': True,
                                                 'says_what_was_asked': False,
                                                 'says_whose': False},
                                   'production_activation': False},
         'authority_state': {'production_activation_authorized': False, 'merge_authorized': False, 'release_authorized': False},
         'tracked_source_transition': {'path': 'backend/internal/httpapi/server.go',
                                       'from_git_blob_sha': '6fe8fd2474db35104dec4942bdc95ccd9bd4a8c6',
                                       'to_git_blob_sha': '2f9c328162b66bfd0e57f0cce9274bef1f520699'},
         'pinned_sources': {'normalization': 'as in personal-memory-grant-admin-route-transition.json',
                            'functions': [{'path': 'backend/internal/httpapi/tasks_grant_admin.go',
                                           'signature': 'func (s *server) registerTaskRoutes()',
                                           'sha256': 'c208c5e305b1f15c8d65246b69a1d72ed132223f89d7e9789b01a90b583c0840'},
                                          {'path': 'backend/internal/httpapi/tasks_grant_admin.go',
                                           'signature': 'func (s *server) handleTasksGrantAdmin(',
                                           'sha256': '12563618edad99a41e3d8b0be9f5b3c97c156849035da3b15df9d04f9d71007a'},
                                          {'path': 'backend/internal/httpapi/tasks_grant_admin.go',
                                           'signature': 'func (s *server) handleAgent3TaskRunsList(',
                                           'sha256': '941a7b04a6ffa3a25f8d10a6ae36cdc6410913e698fd90ae98b8a602f87f14e0'},
                                          {'path': 'backend/internal/httpapi/agent3_task_access.go',
                                           'signature': 'func agent3CallerHeaders(',
                                           'sha256': 'aef2fa11119a1385a3ef23064ec73922af6d809a262b03da758a2335f2ceef18'},
                                          {'path': 'backend/internal/httpapi/agent3_task_access.go',
                                           'signature': 'func (s *server) forwardAgent3Task(',
                                           'sha256': '7cd89dfa2c71e00b8d599aeff35ea1f7f87197d98eb4a4c55e3c2ddd12ff683d'},
                                          {'path': 'backend/internal/httpapi/agent3_task_access.go',
                                           'signature': 'func (s *server) forwardAgent3Run(',
                                           'sha256': '8198778c9ff1684527e89990298ee685ce893121178e59b36ea26b1f02bb1d04'},
                                          {'path': 'backend/internal/httpapi/handlers.go',
                                           'signature': 'func isLoopbackRemote(',
                                           'sha256': 'c9a335dde8011a5a2c889325bb21bbb945e69816a2abcc658185dfbeae728eb0'},
                                          {'path': 'backend/internal/httpapi/handlers.go',
                                           'signature': 'func clientIP(',
                                           'sha256': '266b7706362bb5d834096fefb85204747282b8171106d2b9cf523f5b656f9567'},
                                          {'path': 'backend/internal/httpapi/agent4_grants_admin.go',
                                           'signature': 'func constantTimeSecretEqual(',
                                           'sha256': '54db483fcebb9648efc8761057329ad5ee90f7a8c6c0474e49efa3635dac5d81'}],
                            'flag_constant': 'tasksGrantAdmin = "KALIV_TASKS_GRANT_ADMIN"'}}
        transitions.setdefault("backend/internal/httpapi/server.go", []).append(tasks["tracked_source_transition"])
        for f in tasks["pinned_sources"]["functions"]:
            source = code_of(ROOT / f["path"])
            assert source.count(f["signature"]) == 1, f["signature"]
            start = source.index(f["signature"])
            body = source[start: source.index("\n}\n", start) + 2]
            digest = hashlib.sha256(" ".join(body.split()).encode("utf-8")).hexdigest()
            assert digest == f["sha256"], f"unregistered change to {f['signature']} in {f['path']}"
        assert " ".join(code_of(tasks_go).split()).count(tasks["pinned_sources"]["flag_constant"]) == 1
        found = {"handleTasksGrantAdmin": 0, "registerTaskRoutes": 0, "grants/tasks": 0, "tasksGrantAdmin": 0, "SetTasksGrant": 0,
                 "handleAgent3TaskRunsList": 0, 'agent3/task/runs"': 0}
        for go_file in sorted((ROOT / "backend").rglob("*.go")):
            if not go_file.name.endswith("_test.go"):
                text = code_of(go_file)
                for name in found:
                    found[name] += text.count(name)
        # definition + 2 registrations; definition + the call; 2 paths; constant + its use; store method + its use;
        # definition + registration; the route and the worker's
        assert found == {"handleTasksGrantAdmin": 3, "registerTaskRoutes": 2, "grants/tasks": 2, "tasksGrantAdmin": 2, "SetTasksGrant": 2,
                         "handleAgent3TaskRunsList": 2, 'agent3/task/runs"': 2}, found
    # U2-M1c-2 (#2655): three Bearer routes for devices that hold the grant (same decision).
    # Fixed HERE like the record above.
    memory_api_go = httpapi_dir / "personal_memory_api.go"
    if memory_api_go.is_file() or MEMORY_DEVICE_TRANSITION_PATH.is_file():
        device = _load(MEMORY_DEVICE_TRANSITION_PATH)
        assert device.pop("purpose")
        assert device == {'schema': 'kaliv-personal-memory-device-routes-transition/v1',
         'repository': 'Ternedal/ModelRig',
         'scope': 'personal-memory-device-routes-only',
         'authorization': {'issue': 2541,
                           'comment_id': 8027589411,
                           'authorized_by': 'Ternedal',
                           'decision': 'see, correct and forget memories from devices that hold the personal_memory grant; '
                                       'accepted: a lost phone with the grant can see them until it is unpaired'},
         'registered_from': {'path': 'backend/internal/httpapi/personal_memory_api.go',
                             'function': 'registerPersonalMemoryDeviceRoutes',
                             'called_by': 'registerPersonalMemoryRoutes'},
         'routes': ['POST /api/v1/memories/list', 'POST /api/v1/memories/correct', 'POST /api/v1/memories/forget'],
         'implementation_choice': {'feature_flag': 'KALIV_PERSONAL_MEMORY_API',
                                   'exact_opt_in_value': '1',
                                   'default_off': True,
                                   'bearer_authenticated': True,
                                   'required_grant': 'personal_memory',
                                   'grant_checked_before_the_worker_is_asked': True,
                                   'grant_checked_again_before_memory_is_returned': True,
                                   'changes_committed_under_the_grant': True,
                                   'loopback_worker_only': True,
                                   'audited': 'changes only, without the memory or its id',
                                   'cloud_reached': False,
                                   'production_activation': False,
                                   'no_memory_id_in_an_address': True},
         'authority_state': {'production_activation_authorized': False,
                             'merge_authorized': False,
                             'release_authorized': False},
         'pinned_sources': {'normalization': 'as in personal-memory-grant-admin-route-transition.json',
                            'functions': [{'path': 'backend/internal/httpapi/personal_memory_api.go',
                                           'signature': 'func (s *server) registerPersonalMemoryDeviceRoutes()',
                                           'sha256': '51f2a5fa68487abc13c3287e9bdd0f6d556c5b0b8db0a966a7a5620b17c05504'},
                                          {'path': 'backend/internal/httpapi/personal_memory_api.go',
                                           'signature': 'func (m *personalMemory) UnmarshalJSON(',
                                           'sha256': 'e0bdc9776df659aef2236cb4ae2a0d90029588b4cedfcf9fd0ed2e405c2a1f1c'},
                                          {'path': 'backend/internal/httpapi/personal_memory_api.go',
                                           'signature': 'func readPersonalMemoryRequest(',
                                           'sha256': '168dd106d2f295f0290ab3242de347139f99fc240af2d19576f43b045cade39c'},
                                          {'path': 'backend/internal/httpapi/personal_memory_api.go',
                                           'signature': 'func (s *server) personalMemoryRefused(',
                                           'sha256': '5c79b339f950ca4cd0f7e5e1deebb9267e06de4e80d2c0b520a55c1889028689'},
                                          {'path': 'backend/internal/httpapi/personal_memory_api.go',
                                           'signature': 'func (s *server) handlePersonalMemoryList(',
                                           'sha256': '957b96bc7cbb759c93e00f12e5d2ad50fd154fa29b5bf871670cc3a0721e318c'},
                                          {'path': 'backend/internal/httpapi/personal_memory_api.go',
                                           'signature': 'func (s *server) handlePersonalMemoryCorrect(',
                                           'sha256': '50f94c6df93a9a30629faa19d61248c0aa9e360151156819dd4ec4f1554a58ba'},
                                          {'path': 'backend/internal/httpapi/personal_memory_api.go',
                                           'signature': 'func (s *server) handlePersonalMemoryForget(',
                                           'sha256': '4f0da06fa71a53087befeb82302075672bc1dcbab07ba8cf65909c4215029d70'},
                                          {'path': 'backend/internal/httpapi/personal_memory_api.go',
                                           'signature': 'func (s *server) changePersonalMemory(',
                                           'sha256': '807bc74179bf60dcfb8ca9b5f9c1f0c77c829026a9dab79f6d8372163fd12dd5'},
                                          {'path': 'backend/internal/httpapi/memory4_chat_write.go',
                                           'signature': 'func (s *server) commitMemory4Ticket(',
                                           'sha256': 'dc36262f4c442d578c3c1616ad699fbc367263831579c9f8385cca560da68078'},
                                          {'path': 'backend/internal/httpapi/memory4_access.go',
                                           'signature': 'func (s *server) memory4Allowed(',
                                           'sha256': 'a2670ecec1fb0feccd5a3c32ad52c0b139d556af82e801cbf7259d482b49d678'},
                                          {'path': 'backend/internal/httpapi/memory4_access.go',
                                           'signature': 'func (s *server) whileMemory4Allowed(',
                                           'sha256': '3d9021c262a2a634d6ad7b86ef4c94536c13c24a492f4a52ca527b64d9c36157'}],
                            'flag_constant': 'personalMemoryAPIFlag = "KALIV_PERSONAL_MEMORY_API"'}}
        for f in device["pinned_sources"]["functions"]:
            source = code_of(ROOT / f["path"])
            assert source.count(f["signature"]) == 1, f["signature"]
            start = source.index(f["signature"])
            body = source[start: source.index("\n}\n", start) + 2]
            digest = hashlib.sha256(" ".join(body.split()).encode("utf-8")).hexdigest()
            assert digest == f["sha256"], f"unregistered change to {f['signature']} in {f['path']}"
        assert code_of(memory_api_go).count(device["pinned_sources"]["flag_constant"]) == 1
        found = {"registerPersonalMemoryDeviceRoutes": 0, "/api/v1/memories": 0, "personalMemoryAPIFlag": 0,
                 "handlePersonalMemoryList": 0, "handlePersonalMemoryCorrect": 0, "handlePersonalMemoryForget": 0}
        for go_file in sorted((ROOT / "backend").rglob("*.go")):
            if not go_file.name.endswith("_test.go"):
                text = code_of(go_file)
                for name in found:
                    found[name] += text.count(name)
        # definition + call; 3 paths; constant + its use; each handler: definition + registration
        assert found == {"registerPersonalMemoryDeviceRoutes": 2, "/api/v1/memories": 3, "personalMemoryAPIFlag": 2,
                         "handlePersonalMemoryList": 2, "handlePersonalMemoryCorrect": 2, "handlePersonalMemoryForget": 2}, found
    if NEXUS_DIALOG_TRANSITION_PATH.is_file():
        dialog = _load(NEXUS_DIALOG_TRANSITION_PATH)
        assert dialog["schema"] == "kaliv-nexus-catalog-control-center-source-transition/v1"
        assert dialog["repository"] == "Ternedal/ModelRig"
        assert dialog["scope"] == "nexus-catalog-section-insertion-only"
        assert dialog["authorization"] == nexus_authorization
        assert dialog["implementation_choice"] == {
            "operator_surface": "desktop.control-center",
            "route": "GET /api/v1/control-center/nexus-catalog",
            "section_function": "DesktopControlCenterNexusCatalogSection",
            "presentation_only": True,
            "hidden_on_404": True,
            "manual_refresh_only": True,
            "entry_controls_present": False,
            "production_activation": False,
        }
        assert dialog["authority_state"] == nexus_authority_state
        assert dialog["tracked_source_transition"] == {
            "path": "desktop/composeApp/src/main/kotlin/dk/ternedal/modelrig/desktop/ControlCenterDialog.kt",
            "from_git_blob_sha": "ccf605762dfcdf95c9f2f1a60de0986a3c84564c",
            "to_git_blob_sha": "c312d87323fcf2738c45b803b604134bd8e32e02",
        }
        transitions.setdefault(EXPECTED[0][1], []).append(dialog["tracked_source_transition"])
        normalized_dialog = " ".join(dialog_src.split())
        assert normalized_dialog.count("DesktopControlCenterNexusCatalogSection(") == 1
        assert normalized_dialog.count(
            "DesktopControlCenterNexusCatalogSection( baseUrl = baseUrl, token = token, "
            "refreshGeneration = refreshGeneration, )"
        ) == 1, "Nexus section call is not the registered one"
        client_src = " ".join(code_of(
            ROOT / "desktop/composeApp/src/main/kotlin/dk/ternedal/modelrig/desktop/net/ControlCenterNexusCatalogClient.kt"
        ).split())
        assert client_src.count("if (response.statusCode() == 404) return null") == 1, "404 must stay absence"

    candidates = inventory["candidate_surfaces"]
    assert len(candidates) == len(EXPECTED) == 3
    for item, (candidate_id, relative_path, expected_sha) in zip(candidates, EXPECTED, strict=True):
        assert item["candidate_id"] == candidate_id
        assert item["path"] == relative_path
        assert item["git_blob_sha"] == expected_sha
        assert item["selected"] is False
        path = ROOT / relative_path
        assert path.is_file(), relative_path
        chain = transitions.get(relative_path, [])
        bound_sha = expected_sha
        for transition in chain:
            assert transition["from_git_blob_sha"] == bound_sha, (
                f"broken selected-source transition chain: {relative_path}"
            )
            bound_sha = transition["to_git_blob_sha"]
        assert _git_blob_sha(path) == bound_sha, (
            f"unbound selected-source drift: {relative_path}"
        )

    desktop = code_of(ROOT / EXPECTED[0][1])
    android = code_of(ROOT / EXPECTED[1][1])
    backend = code_of(ROOT / EXPECTED[2][1])

    assert "fun DesktopControlCenterDialog(" in desktop
    assert "Ingen automatisk polling" in desktop
    assert "fun ControlCenterScreen(" in android
    assert "Ingen automatisk polling" in android

    for marker in (
        '/api/v1/control-center/status',
        'KALIV_AGENT3_ENABLED',
        'KALIV_AGENT4_OPERATOR_API',
        'githubConnectorPilotEnabled()',
    ):
        assert marker in backend, marker

    for source in (desktop, android, backend):
        assert "kaliv_dev_control" not in source

    if handoff is None:
        backend_lower = backend.lower()
        assert "kaliv_devcontrol" not in backend_lower
        assert "kalivdev" not in backend_lower
        assert "/devcontrol" not in backend_lower
    else:
        assert handoff["implementation_choice"]["human_pilot_go_verified"] is False
        assert 'GET /api/v1/experimental/devcontrol-pilot/status' in backend
        assert 'POST /api/v1/experimental/devcontrol-pilot' not in backend

    if ui_handoff is not None:
        assert "DevControlPilotStatusSection(" in desktop

    patterns = inventory["verified_existing_patterns"]
    assert all(value is True for value in patterns.values())

    absence = inventory["verified_absence"]
    assert all(value is False for value in absence.values())

    selection = inventory["selection_state"]
    assert selection == {
        "operator_surface_selected": False,
        "feature_flag_selected": False,
        "product_route_selected": False,
        "runtime_observer_selected": False,
        "task_registry_selected": False,
    }

    authority = inventory["authority_state"]
    assert authority["normal_command_catalog_empty"] is True
    for key in (
        "integration_ready",
        "preflight_observed",
        "preflight_satisfied",
        "pilot_start_authorized",
        "product_pilot_started",
        "remote_write_authorized",
        "push_authorized",
        "pr_mutation_authorized",
        "merge_authorized",
        "release_authorized",
        "deploy_authorized",
        "production_activation_authorized",
    ):
        assert authority[key] is False, key
    assert authority["authority"] == "dc-l16-product-integration-inventory-only"

    assert catalog.modelrig_command_catalog().command_ids == ()

    # Schema must encode the same non-selection/non-authority constants, so a
    # reconstructed inventory cannot silently broaden the evidence claim.
    schema_candidates = schema["properties"]["candidate_surfaces"]["prefixItems"]
    for item_schema, item in zip(schema_candidates, candidates, strict=True):
        assert item_schema["properties"]["selected"]["const"] is False
        assert item_schema["properties"]["git_blob_sha"]["const"] == item["git_blob_sha"]
    for key in selection:
        assert schema["properties"]["selection_state"]["properties"][key]["const"] is False
    for key, value in authority.items():
        if key == "normal_command_catalog_empty":
            assert schema["properties"]["authority_state"]["properties"][key]["const"] is True
        elif key == "authority":
            assert schema["properties"]["authority_state"]["properties"][key]["const"] == value
        else:
            assert schema["properties"]["authority_state"]["properties"][key]["const"] is False

    _assert_selection_requirements()
    run_selection_candidate_contract()
    run_selection_proposal_contract()


if __name__ == "__main__":
    run_contract()
