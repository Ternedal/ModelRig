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

HANDOFF = ROOT / "docs/devcontrol/dc-l16/visionrig-sensor-control-handoff.json"
SCHEMA = ROOT / "devcontrol/schemas/rsi-pilot-visionrig-sensor-control-handoff-v1.schema.json"
SERVER = ROOT / "backend/internal/httpapi/server.go"
CONTROL_CENTER = ROOT / "backend/internal/httpapi/control_center.go"
MEDIA_ROUTE_HANDOFF = ROOT / "docs/devcontrol/dc-l16/media-job-route-source-transition.json"

PREDECESSOR_SHA = "582b163d7a71a934b43671ddad62a5644df3087e"
SUCCESSOR_SHA = "f9b646350c70900ec256387b7a7e544d2de3eb0b"


def _load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _git_blob_sha(path: Path) -> str:
    data = path.read_bytes()
    header = f"blob {len(data)}\0".encode("ascii")
    return hashlib.sha1(header + data).hexdigest()


def run_contract() -> None:
    handoff = _load(HANDOFF)
    schema = _load(SCHEMA)

    assert handoff["schema"] == "kaliv-rsi-dc-l16-visionrig-sensor-control-handoff/v1"
    assert handoff["repository"] == "Ternedal/ModelRig"
    assert handoff["predecessor_server_blob_sha"] == PREDECESSOR_SHA

    choice = handoff["implementation_choice"]
    assert choice == {
        "capability": "visionrig.sensor-enabled",
        "feature_flag": "KALIV_VISIONRIG_SENSOR_CONTROL",
        "route": "PATCH /api/v1/control-center/vision/sensors/{sourceID}/enabled",
        "default_off": True,
        "bearer_authenticated": True,
        "loopback_upstream_required": True,
        "boolean_only_request": True,
        "receipt_verified": True,
        "raw_perception_access": False,
        "production_activation": False,
    }

    transition = handoff["tracked_source_transition"]
    assert transition == {
        "path": "backend/internal/httpapi/server.go",
        "from_git_blob_sha": PREDECESSOR_SHA,
        "to_git_blob_sha": SUCCESSOR_SHA,
    }
    server_sha = _git_blob_sha(SERVER)
    if server_sha != SUCCESSOR_SHA:
        media = _load(ROOT / "docs/devcontrol/dc-l16/media-gallery-server-transition.json")
        assert media["schema"] == "kaliv-media-server-source-transition/v1"
        assert media["repository"] == "Ternedal/ModelRig"
        media_transition = media["tracked_source_transition"]
        assert media_transition["path"] == "backend/internal/httpapi/server.go"
        route = _load(MEDIA_ROUTE_HANDOFF)["tracked_source_transition"]
        assert route["from_git_blob_sha"] == SUCCESSOR_SHA
        assert media_transition["from_git_blob_sha"] == route["to_git_blob_sha"]
        conv_path = ROOT / "docs/devcontrol/dc-l16/conversation-route-source-transition.json"
        if media_transition["to_git_blob_sha"] != server_sha and conv_path.is_file():
            # #2600 extends the chain once more (conversation route registration).
            conv = _load(conv_path)["tracked_source_transition"]
            assert conv["path"] == "backend/internal/httpapi/server.go"
            assert conv["from_git_blob_sha"] == media_transition["to_git_blob_sha"]
            # Exact link, independent of the inventory contract (review
            # 6350877807, P2): a rewritten record cannot move the seal.
            assert conv == {
                "path": "backend/internal/httpapi/server.go",
                "from_git_blob_sha": "0cd1fa1117aefdc8a63b1a0d84a5c4db987673fa",
                "to_git_blob_sha": "b2164d06f6254e41ed758dd3975a0f32131ffd6e",
            }
            nexus_path = ROOT / "docs/devcontrol/dc-l16/nexus-catalog-route-transition.json"
            if conv["to_git_blob_sha"] != server_sha:
                # X-A05b2 (Anders 2026-12-20, #2541 comment 7887516030) extends the
                # chain once more: the default-off Nexus catalog route. Exact link,
                # independent of the inventory contract, like the #2600 link above.
                assert nexus_path.is_file(), "unregistered change to the sealed server.go"
                nexus = _load(nexus_path)
                assert nexus["schema"] == "kaliv-nexus-catalog-route-source-transition/v1"
                assert nexus["tracked_source_transition"] == {
                    "path": "backend/internal/httpapi/server.go",
                    "from_git_blob_sha": "b2164d06f6254e41ed758dd3975a0f32131ffd6e",
                    "to_git_blob_sha": "b7e67392bd9c1da43f6bf078a7d02d2bf9093b7e",
                }
                if nexus["tracked_source_transition"]["to_git_blob_sha"] != server_sha:
                    # U2-M1 (Anders 2026-12-24, #2541 comment 8027589411): one call that
                    # registers the personal memory routes. Exact link, as above.
                    memory_path = ROOT / "docs/devcontrol/dc-l16/personal-memory-grant-admin-route-transition.json"
                    assert memory_path.is_file(), "unregistered change to the sealed server.go"
                    memory = _load(memory_path)
                    assert memory["schema"] == "kaliv-personal-memory-grant-admin-route-transition/v1"
                    assert memory["tracked_source_transition"] == {
                        "path": "backend/internal/httpapi/server.go",
                        "from_git_blob_sha": "b7e67392bd9c1da43f6bf078a7d02d2bf9093b7e",
                        "to_git_blob_sha": "6fe8fd2474db35104dec4942bdc95ccd9bd4a8c6",
                    }
                    if memory["tracked_source_transition"]["to_git_blob_sha"] != server_sha:
                        # U3-M1b/M1c (Anders 2027-01-02, #2541 comment 8313348262): one call that
                        # registers the tasks grant and the list of tasks. Exact link, as above.
                        tasks_path = ROOT / "docs/devcontrol/dc-l16/task-routes-transition.json"
                        assert tasks_path.is_file(), "unregistered change to the sealed server.go"
                        tasks = _load(tasks_path)
                        assert tasks["schema"] == "kaliv-task-routes-transition/v1"
                        assert tasks["tracked_source_transition"] == {
                            "path": "backend/internal/httpapi/server.go",
                            "from_git_blob_sha": "6fe8fd2474db35104dec4942bdc95ccd9bd4a8c6",
                            "to_git_blob_sha": "2f9c328162b66bfd0e57f0cce9274bef1f520699",
                        }
                        assert tasks["tracked_source_transition"]["to_git_blob_sha"] == server_sha
            else:
                assert conv["to_git_blob_sha"] == server_sha
        else:
            assert media_transition["to_git_blob_sha"] == server_sha

    server = code_of(SERVER)
    control = code_of(CONTROL_CENTER)
    assert 'os.Getenv("KALIV_VISIONRIG_SENSOR_CONTROL") == "1"' in server
    assert 'PATCH /api/v1/control-center/vision/sensors/{sourceID}/enabled' in server
    assert "s.authMW(http.HandlerFunc(s.handleControlCenterVisionSensorEnabled))" in server

    assert "decoder.DisallowUnknownFields()" in control
    assert 'map[string]bool{"enabled": *input.Enabled}' in control
    assert "ip.IsLoopback()" in control
    # The answer's schema is checked against exactly VisionRig's v1 and v2 metadata schemas.
    assert '!knownVisionRigSensorMetadataSchema(result["schema"])' in control
    assert '"visionrig/sensor-metadata/v1": true,' in control
    assert '"visionrig/sensor-metadata/v2": true,' in control
    assert control.count('"visionrig/sensor-metadata/') == 2
    assert 'metadata["source_id"] != sourceID' in control
    assert 'metadata["enabled"] != *input.Enabled' in control

    authority = handoff["authority_state"]
    assert authority == {
        "sensor_enabled_mutation_when_flagged": True,
        "other_sensor_metadata_mutation_authority": False,
        "raw_perception_read_authority": False,
        "scheduler_authority": False,
        "tool_execution_authority": False,
        "production_activation_authority": False,
        "authority": "visionrig-sensor-enabled-only",
    }

    assert schema["properties"]["predecessor_server_blob_sha"]["const"] == PREDECESSOR_SHA
    assert (
        schema["properties"]["tracked_source_transition"]["properties"]["to_git_blob_sha"]["const"]
        == SUCCESSOR_SHA
    )
