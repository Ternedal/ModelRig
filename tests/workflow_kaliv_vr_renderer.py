#!/usr/bin/env python3
"""Static contract for Kaliv VR's renderer and build authority."""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests" / "support"))
from source_code import code_of  # noqa: E402

WORKER = code_of(ROOT / "worker/app/body_assets.py")
SERVER = code_of(ROOT / "backend/internal/httpapi/server.go")
BACKEND = code_of(ROOT / "backend/internal/httpapi/body.go")
LOADER = code_of(ROOT / "vr/Assets/Rendering/KalivVrmAvatarLoader.cs")
ENGINE = code_of(ROOT / "vr/Assets/Rendering/KalivVrRenderEngine.cs")
WATCHER = code_of(ROOT / "vr/Assets/Rendering/KalivBodyRevisionWatcher.cs")
STREAM = code_of(ROOT / "vr/Assets/Rendering/KalivBodyFrameStream.cs")
MOTION = code_of(ROOT / "vr/Assets/Rendering/KalivVrmaMotionController.cs")
COMPOSITION = code_of(ROOT / "vr/Assets/Rendering/KalivVrComposition.cs")
SPATIAL = code_of(ROOT / "vr/Assets/Rendering/KalivSpatialTargetRegistry.cs")
PERF = code_of(ROOT / "vr/Assets/Rendering/KalivQuestRenderBudget.cs")
MEDIA = code_of(ROOT / "vr/Assets/Rendering/KalivVrMediaRenderer.cs")
TRACKING = code_of(ROOT / "vr/Assets/Rendering/KalivTrackingOriginCompensator.cs")
RENDERER = code_of(ROOT / "vr/Assets/Rendering/KalivVrmRenderer.cs")
PANEL = code_of(ROOT / "vr/Assets/Scripts/KalivVrPanel.cs")
POINTER = code_of(ROOT / "vr/Assets/Scripts/KalivVrPointer.cs")
BOOTSTRAP = code_of(ROOT / "vr/Assets/Scripts/KalivVrBootstrap.cs")
APP = code_of(ROOT / "vr/Assets/Scripts/KalivVrApp.cs")
BUILD = code_of(ROOT / "vr/Assets/Editor/KalivVrBuild.cs")
ANDROID_MANIFEST = code_of(ROOT / "vr/Assets/Editor/KalivVrAndroidManifest.cs")
TAGS = code_of(ROOT / "vr/ProjectSettings/TagManager.asset")
OPENXR = code_of(ROOT / "vr/Assets/XR/Settings/OpenXR Package Settings.asset")
XR_GENERAL = code_of(ROOT / "vr/Assets/XR/XRGeneralSettingsPerBuildTarget.asset")
FRAME = code_of(ROOT / "vr/Assets/Rendering/KalivBodyRenderFrame.cs")
MANIFEST = code_of(ROOT / "vr/Packages/manifest.json")
PACKAGE_LOCK = code_of(ROOT / "vr/Packages/packages-lock.json")
GRAPHICS = code_of(ROOT / "vr/ProjectSettings/GraphicsSettings.asset")
PLAYER_SETTINGS = code_of(ROOT / "vr/ProjectSettings/ProjectSettings.asset")
QUALITY_SETTINGS = code_of(ROOT / "vr/ProjectSettings/QualitySettings.asset")
EDITOR_BUILD = code_of(ROOT / "vr/ProjectSettings/EditorBuildSettings.asset")
QUEST_OPERATOR = code_of(ROOT / "scripts/run-kaliv-vr-quest-validation.ps1")
GITIGNORE = code_of(ROOT / ".gitignore")

passed = 0
failed = 0


def check(condition: bool, message: str) -> None:
    global passed, failed
    if condition:
        passed += 1
        print(f"  PASS: {message}")
    else:
        failed += 1
        print(f"  FAIL: {message}")


# Renderer-neutral asset boundary.
check(
    '"/active/bodyprint.json"' in WORKER,
    "worker exposes validated bodyprint through the closed body asset router",
)
check(
    '"GET /api/v1/body/active/bodyprint.json"' in SERVER
    and "s.authMW(http.HandlerFunc(s.handleBodyBodyprint))" in SERVER,
    "backend mounts bodyprint behind paired-device bearer auth",
)
check(
    '"/body/active/bodyprint.json"' in BACKEND,
    "backend forwards only the fixed worker bodyprint path",
)

# One exact body/package revision must survive manifest/bodyprint/avatar download.
for needle in (
    "X-BodyRig-Body-ID",
    "X-BodyRig-Package-SHA256",
    "X-BodyRig-Member-SHA256",
    "Sha256(bodyprintBytes)",
    "Sha256(avatarBytes)",
):
    check(needle in LOADER, f"loader carries identity/integrity guard: {needle}")

check(
    'bodyprint.format != "modelrig-bodyprint"' in LOADER
    and "bodyprint.version != 1" in LOADER,
    "loader rejects unknown bodyprint format/version",
)
check(
    "bodyprint.shape.height_scale > 4f" in LOADER
    and "float.IsNaN(bodyprint.shape.height_scale)" in LOADER,
    "height scale is fail-closed against BodyPrint v1 bounds",
)
check(
    'const string prefix = "bodyid-";' in LOADER
    and "prefix.Length + 24" in LOADER
    and "IsLowerHex(manifest.package_sha256, 64)" in LOADER,
    "avatar loader validates canonical BodyRig identity before filesystem caching",
)
check(
    "instance.transform.localScale = Vector3.one * heightScale" in LOADER,
    "accepted BodyPrint height scale is presentation-only",
)
check(
    "AlignFeetToParentFloor(instance)" in LOADER
    and "HumanBodyBones.LeftFoot" in LOADER
    and "HumanBodyBones.RightFoot" in LOADER,
    "accepted humanoid is floor-aligned from foot bones after height scale",
)
check(
    "generation != _loadGeneration" in LOADER and "++_loadGeneration" in LOADER,
    "stale asynchronous avatar revisions cannot win",
)

# Live performed state remains BodyRig authority.
check(
    '"/api/v1/body/frames"' in STREAM and '"Authorization", "Bearer "' in STREAM,
    "live renderer consumes authenticated BodyRig SSE",
)
check(
    "Encoding.UTF8.GetDecoder()" in STREAM
    and "_decoder.GetChars(" in STREAM
    and "Encoding.UTF8.GetString(data, 0, length)" not in STREAM,
    "BodyRig SSE preserves UTF-8 code points across UnityWebRequest chunk boundaries",
)
check(
    "KalivBodyRenderFrame.Parse(json)" in STREAM,
    "SSE payload is validated before renderer apply",
)
check(
    'type != "bodyrig.render_frame" || version != "0.1"' in FRAME,
    "frame parser pins bodyrig.render_frame v0.1",
)
check(
    '"/api/v1/body/active"' in WATCHER
    and "manifest.body_id != _bodyId" in WATCHER
    and "manifest.package_sha256" in WATCHER,
    "revision watcher keys changes on body/package authority",
)
check(
    "RevisionChanged += OnBodyRevisionChanged" in ENGINE
    and "Connect(_baseUrl, _token)" in ENGINE,
    "body/package change triggers a full identity-bound reload",
)

# Authored VRMA supplies body pose only.
check(
    "VrmAnimationImporter" in MOTION and "Vrm10AnimationInstance" in MOTION,
    "VRMA loader uses pinned UniVRM runtime API",
)
check(
    "task.IsCanceled" in MOTION
    and MOTION.index("task.IsCanceled") < MOTION.index("task.Result"),
    "cancelled VRMA task is handled before result dereference",
)
check(
    'new List<string> { "idle" }' in MOTION
    and 'Contains(motionNames, "talk")' in MOTION,
    "only unambiguous idle/talk state motions are auto-mapped",
)
check(
    "ExpressionMap => EmptyExpressions" in MOTION and "LookAt => null" in MOTION,
    "VRMA adapter exposes pose only; BodyRig keeps face/gaze authority",
)
check(
    "[DefaultExecutionOrder(11005)]" in RENDERER,
    "BodyRig overlays execute after UniVRM motion retargeting",
)
check(
    "activeGesture = frame.gesture;" in RENDERER
    and "frame.resolved_gesture" not in RENDERER,
    "renderer keeps ModelRig semantic gesture authoritative over profile replay identity",
)
check(
    '"X-BodyRig-Member-SHA256"' in MOTION
    and '"X-BodyRig-Package-SHA256"' in MOTION,
    "every downloaded VRMA stays digest/revision-bound",
)

# Product composition is explicit and persistent.
for layer in ("KalivBody", "KalivMedia", "KalivUI", "KalivDebug"):
    check(
        layer in TAGS and layer in COMPOSITION,
        f"Unity project pins composition layer {layer}",
    )
check(
    "BodyRoot = CreateRoot" in COMPOSITION
    and "MediaRoot = CreateRoot" in COMPOSITION
    and "UiRoot = CreateRoot" in COMPOSITION
    and "DebugRoot = CreateRoot" in COMPOSITION,
    "composition creates separate body/media/UI/debug roots",
)
check(
    "KalivVrPanel.Create(camera, this, _renderEngine.UiRoot)" in APP
    and "go.transform.SetParent(persistentParent, false)" in PANEL
    and "canvasGo.transform.SetParent(transform, false)" in PANEL,
    "UI controller and canvas share the persistent UI root",
)
check(
    "DontDestroyOnLoad(canvasGo)" not in PANEL,
    "UI canvas does not split lifetime from its controller",
)
check(
    "LayerMask.NameToLayer(KalivVrComposition.UiLayerName)" in POINTER
    and "_interactionMask = 1 << uiLayer" in POINTER
    and "_interactionMask" in POINTER
    and "QueryTriggerInteraction.Ignore" in POINTER,
    "VR pointer raycasts only the committed KalivUI interaction layer",
)
check(
    "InputSystemUIInputModule" in BOOTSTRAP
    and "AssignDefaultActions()" in BOOTSTRAP
    and 'UnityEngine.Object.DontDestroyOnLoad(go);' in BOOTSTRAP,
    "persistent EventSystem carries a runtime UI input module for selected-field keyboard updates",
)
check(
    "ValidateCompositionLayers();" in BUILD and "LayerMask.NameToLayer(layer)" in BUILD,
    "build fails closed if composition layer authority is missing",
)
check(
    "public Transform MediaRoot => _composition?.MediaRoot" in ENGINE,
    "render engine exposes a dedicated SkyPlayer media host",
)
check(
    "SetPresentationRoot(mediaRoot, mediaLayer)" in MEDIA
    and "new MediaSource(url, resumeSeconds)" in MEDIA
    and "Projection.FromHint(formatHint)" in MEDIA,
    "Kaliv media facade binds SkyPlayer playback to the product media root/layer",
)
check(
    "OpenMedia(" in ENGINE
    and "SetMediaFormat(" in ENGINE
    and "PanMedia(" in ENGINE,
    "Kaliv render engine owns the public media presentation facade",
)
check(
    "_mediaRenderer?.Stop();" in ENGINE
    and 'StatusChanged?.Invoke("Renderer afkoblet", false);' in ENGINE,
    "disconnect revokes the active Kaliv media presentation with rig authority",
)
check(
    "OriginShifted += OnOriginShifted" in ENGINE
    and "_mediaRenderer?.ApplyOriginShift(rotationDelta)" in ENGINE
    and "_player.Projection.Geometry != Geometry.Sphere" in MEDIA,
    "tracking-origin rotation is propagated only into immersive media orientation",
)


def openxr_feature_block(feature_id: str) -> str:
    marker = "featureIdInternal: " + feature_id
    index = OPENXR.find(marker)
    if index < 0:
        return ""
    start = OPENXR.rfind("--- !u!114", 0, index)
    end = OPENXR.find("--- !u!114", index)
    if start < 0:
        start = 0
    if end < 0:
        end = len(OPENXR)
    return OPENXR[start:end]


# Quest OpenXR project authority is committed.
for feature in (
    "com.unity.openxr.feature.metaquest",
    "com.unity.openxr.feature.input.oculustouch",
    "dk.ternedal.skyplayer.engine.passthrough",
):
    block = openxr_feature_block(feature)
    check(
        bool(block) and "m_enabled: 1" in block,
        f"OpenXR feature is present and enabled: {feature}",
    )

check(
    "03a3e608f7d397fccd54130a3012f318" in OPENXR
    and "Ternedal.SkyPlayer.Engine::SkyPlayer.Engine.PassthroughFeature" in OPENXR,
    "passthrough setting binds the exact SkyPlayer-Engine feature",
)
check(
    "PassthroughFeature.LogDiagOnce();" in ENGINE,
    "Kaliv runtime surfaces real xrEndFrame passthrough injection evidence",
)
check(
    "com.stashskyplayer.passthrough" not in OPENXR
    and "StashSkyPlayer.PassthroughFeature" not in OPENXR,
    "legacy Skyplayer-local passthrough is absent",
)
check(
    "4c092d04a4d74f443aa067b76eef5b9d" in XR_GENERAL
    and "m_Name: Android Providers" in XR_GENERAL,
    "Android XR management references the committed OpenXR loader",
)
android_settings = XR_GENERAL.find("m_Name: Android Settings")
check(
    android_settings >= 0
    and "m_InitManagerOnStart: 1" in XR_GENERAL[android_settings:],
    "Android XR manager initializes on startup",
)
check(
    "Android XR must initialize on startup." in BUILD,
    "build fails closed if XR startup initialization is disabled",
)
check(
    "ValidateOpenXrAuthority();" in BUILD
    and "RequireEnabledOpenXrFeature" in BUILD,
    "build validates committed Quest/OpenXR feature authority",
)

# Player/package state is committed and immutable during the build.
check(
    "productName: Kaliv VR" in PLAYER_SETTINGS
    and "Android: dk.ternedal.kalivvr" in PLAYER_SETTINGS
    and "bundleVersion: 0.1.0" in PLAYER_SETTINGS,
    "committed PlayerSettings carry Kaliv product identity",
)
check(
    "059f45f5c3ea119468ff3012c348f0c8" not in PLAYER_SETTINGS
    and "e3bc82089e985cd4da88f853225ecdf1" in PLAYER_SETTINGS
    and "88a5359c38cd35641994d333cbdf24c7" in PLAYER_SETTINGS,
    "PlayerSettings retain XR preloads without Skyplayer icon assets",
)
check(
    "scriptingBackend:" in PLAYER_SETTINGS
    and "Android: 1" in PLAYER_SETTINGS
    and "AndroidTargetArchitectures: 2" in PLAYER_SETTINGS
    and "AndroidMinSdkVersion: 29" in PLAYER_SETTINGS,
    "PlayerSettings pin IL2CPP, ARM64 and API 29",
)
check(
    "m_BuildTarget: AndroidPlayer" in PLAYER_SETTINGS
    and "m_APIs: 0b000000" in PLAYER_SETTINGS
    and "m_Automatic: 0" in PLAYER_SETTINGS,
    "Android graphics API is explicitly OpenGLES3",
)
check(
    "ForceInternetPermission: 1" in PLAYER_SETTINGS
    and "PlayerSettings.Android.forceInternetPermission" in BUILD,
    "Android networking permission is committed and build-gated as Require",
)
check(
    "android.permission.INTERNET" in ANDROID_MANIFEST
    and 'usesCleartextTraffic' in ANDROID_MANIFEST,
    "generated Android manifest guarantees INTERNET plus trusted cleartext bootstrap access",
)
check(
    "Android: 2" in QUALITY_SETTINGS and "antiAliasing: 4" in QUALITY_SETTINGS,
    "Android quality authority selects a 4x-MSAA profile",
)
check(
    "m_Scenes: []" in EDITOR_BUILD
    and "com.unity.xr.management.loader_settings" in EDITOR_BUILD
    and "com.unity.xr.openxr.settings4" in EDITOR_BUILD,
    "EditorBuildSettings pin XR config without an authored boot scene",
)

for package_hash in (
    "a4711bbf8c4d10659d3e5568c2e3d7d595005e51",
    "a6c0087624fff26472a8804e7efd4e8e7347c3d7",
):
    check(
        package_hash in PACKAGE_LOCK,
        f"package lock pins exact Git hash {package_hash}",
    )

check(
    "ValidatePackageLockAuthority();" in BUILD
    and "ValidatePlayerSettingsAuthority();" in BUILD,
    "Unity build validates package/player authority",
)
check(
    "PlayerSettings.companyName =" not in BUILD
    and "PlayerSettings.productName =" not in BUILD
    and "QualitySettings.SetQualityLevel" not in BUILD,
    "Unity build does not mutate player/quality settings",
)
check(
    "GeneratedScenePath" in BUILD
    and "CleanupTemporaryBootScene();" in BUILD
    and "AssetDatabase.DeleteAsset(GeneratedScenePath)" in BUILD,
    "code-driven boot scene is temporary and cleaned",
)

# Exact-head physical operator.
check(
    "ValidatePattern" in QUEST_OPERATOR
    and "{40}" in QUEST_OPERATOR
    and "$ExpectedSha" in QUEST_OPERATOR
    and '"rev-parse", "HEAD"' in QUEST_OPERATOR,
    "Quest operator binds execution to an explicit 40-hex Git head",
)
check(
    '"status", "--porcelain=v1", "--untracked-files=all"' in QUEST_OPERATOR
    and QUEST_OPERATOR.count("Assert-CleanTree") >= 3,
    "Quest operator requires clean checkout before and after Unity",
)
check(
    '"6000.4.10f1"' in QUEST_OPERATOR
    and '"Kaliv.VR.EditorTools.KalivVrBuild.BuildAndroid"' in QUEST_OPERATOR,
    "Quest operator invokes exact Unity version and build entrypoint",
)
check(
    "physical_acceptance = $false" in QUEST_OPERATOR
    and "apk_sha256 = $apkSha" in QUEST_OPERATOR,
    "build receipt hashes APK without inventing headset acceptance",
)
check(
    "logcat -c" in QUEST_OPERATOR
    and "logcat -d -v threadtime" in QUEST_OPERATOR
    and "shell pidof $appId" in QUEST_OPERATOR,
    "Quest launch evidence proves a live app process and captures device logs",
)
check(
    "renderer_log_observed = $rendererLogObserved" in QUEST_OPERATOR
    and "passthrough_injection_observed = $passthroughInjectionObserved" in QUEST_OPERATOR
    and "[Passthrough] xrEndFrame underlay injecting OK" in QUEST_OPERATOR,
    "Quest receipt records renderer/passthrough evidence without upgrading physical acceptance",
)
check(
    "adb_device_model = $deviceModel" in QUEST_OPERATOR
    and "android_version = $androidVersion" in QUEST_OPERATOR
    and "app_pid = $appPid" in QUEST_OPERATOR,
    "Quest receipt records bounded device/runtime evidence",
)
check(
    "/validation/kaliv-vr-quest-logcat.txt" in GITIGNORE
    and "/validation/kaliv-vr-quest-latest.json" in GITIGNORE
    and "/validation/kaliv-vr-unity-build.log" in GITIGNORE,
    "Quest validation evidence cannot dirty the exact-head checkout",
)

# Renderer-neutral spatial targets resolve only in the Quest scene.
check(
    '"object:"' in SPATIAL
    and '"world:"' in SPATIAL
    and "Dictionary<string, Transform>" in SPATIAL,
    "spatial registry maps semantic object/world tokens to local transforms",
)
check(
    "spatialTargets.TryResolve(target, out Transform spatialTarget)" in RENDERER,
    "VRM gaze resolves object/world targets through local registry",
)
check(
    "RegisterObjectTarget" in ENGINE and "RegisterWorldTarget" in ENGINE,
    "render engine exposes explicit local spatial registration",
)
check(
    "HumanBodyBones" not in SPATIAL and "api/v1" not in SPATIAL,
    "spatial registry carries neither bone nor network authority",
)

# Static Quest budget is only a warning, never a physical performance PASS.
check(
    "Quest2RecommendedSceneDrawCalls = 100" in PERF
    and "Quest2RecommendedSceneTriangles = 750_000" in PERF,
    "avatar soft guard pins current Quest 2 scene guidance",
)
check(
    "avatar alone exceeds current Quest 2 whole-scene guidance" in PERF
    and "device profiling still required" in PERF,
    "soft guard distinguishes static sanity from physical profiling",
)
check(
    "KalivQuestRenderBudget.Log(instance.gameObject)" in ENGINE,
    "accepted avatar is measured on entry to the render scene",
)
check(
    "DisplayChanged += OnMediaDisplayChanged" in ENGINE
    and 'KalivQuestRenderBudget.LogScene(gameObject, "avatar-loaded")' in ENGINE
    and "KalivQuestRenderBudget.LogScene(" in ENGINE,
    "renderer-scene budget is re-sampled when avatar/media composition changes",
)
check(
    "UI/compositor/passthrough cost is not included" in PERF
    and "device profiling remains mandatory" in PERF,
    "renderer-scene snapshot cannot masquerade as physical Quest performance acceptance",
)

# Tracking-origin shifts move presentation, never the HMD/XR Origin.
check(
    "trackingOriginUpdated += OnTrackingOriginUpdated" in TRACKING
    and "trackingOriginUpdated -= OnTrackingOriginUpdated" in TRACKING,
    "tracking-origin event lifecycle is balanced",
)
check(
    "currentRotation * Quaternion.Inverse(_previousRotation)" in TRACKING
    and "currentPosition + rotationDelta * oldRelative" in TRACKING,
    "origin compensation applies the camera rigid pose delta",
)
check(
    "Time.frameCount <= _dirtyFrame" in TRACKING
    and "_dirtyFrame = Time.frameCount" in TRACKING
    and "return;" in TRACKING,
    "origin compensation preserves the pre-event HMD pose through the event frame",
)
check(
    "Time.frameCount <= _dirtyFrame + 3" in TRACKING
    and "settledDelta" in TRACKING,
    "origin compensation tolerates runtimes whose camera pose settles after the origin event",
)
check(
    "XROrigin" not in TRACKING,
    "tracking compensator never reconfigures the XR Origin",
)
check(
    "_trackingOrigin.Initialize(_camera, transform)" in ENGINE,
    "origin shifts apply to the persistent Kaliv composition root",
)

# Renderer-specific vocabulary must not leak upstream.
for forbidden in ('"HumanBodyBones"', '"SetBone"', '"joint"', '"bone_path"'):
    check(
        forbidden not in STREAM and forbidden not in WATCHER,
        f"network/revision layers do not emit renderer command {forbidden}",
    )

check(
    "#v0.131.2" in MANIFEST and "com.vrmc.vrm" in MANIFEST,
    "UniVRM is exact-tag pinned",
)
check(
    "e0edbf68d81d1f340ae8b110086b7063" in GRAPHICS
    and "8c17b56f4bf084c47872edcb95237e4a" in GRAPHICS,
    "MToon10 and UniUnlit are committed runtime shader authority",
)

# Review on #2403 (Codex P1/P2), taken over 29/11.
_relocate = APP.split("IEnumerator TryCandidates(", 1)[-1].split("public void SelectModel", 1)[0]
check(
    "IEnumerator TryCandidates(" in APP and "Token" not in _relocate and "ListModels" not in _relocate,
    "relocation never sends the bearer token to an unauthenticated discovery candidate",
)
_run_turn = APP.split("private void RunTurn(", 1)[-1].split("private void BeginTurn(", 1)[0]
check(
    "var toolsHistory = " in _run_turn
    and _run_turn.find("var toolsHistory = ") < _run_turn.find("BeginTurn(")
    and "toolsHistory, plan.ToolsWithRag" in _run_turn
    and "History(excludeLast: true), plan.ToolsWithRag" not in _run_turn,
    "tools history is captured before the assistant placeholder, so the prompt is not sent twice",
)
_scroll = PANEL.split("public bool ScrollListPage(int direction)", 1)[-1].split("public void MediaListLoadFailed", 1)[0]
check(
    "if (!_listScroll)" in _scroll and "_listTop + visible < _listRows.Count" in _scroll
    and "if (!_listScroll) return false;" not in _scroll,
    "a rig gallery page is walked six rows at a time before asking the rig for the next page",
)
_toggle = APP.split("public void ToggleVoice()", 1)[-1].split("private void SendVoice(", 1)[0]
check(
    "if (_voice.NextTap == KalivVoiceTap.SendCapture)" in _toggle,
    "a capture stopped at the 60 s cap is sent, not overwritten, by the next tap",
)

# ChatGPT review 6119566298 on #2403: rig is authoritative; no redirect carries credentials.
_CLIENT = code_of(ROOT / "vr/Assets/Scripts/ModelRigVrClient.cs")
_STASH = code_of(ROOT / "vr/Assets/Scripts/KalivStashClient.cs")
_RIG = code_of(ROOT / "vr/Assets/Scripts/KalivVrAppRig.cs")
_set_src = _CLIENT.split("public IEnumerator SetRagSourceEnabled(", 1)[-1].split("public static bool TryParseEnabledAck(", 1)[0]
_ack = _CLIENT.split("public static bool TryParseEnabledAck(", 1)[-1].split("public IEnumerator ToolsList(", 1)[0]
check(
    "if (TryParseEnabledAck(text, source, out bool state)) ok?.Invoke(state);" in _set_src
    and "else fail?.Invoke(" in _set_src
    and 'KalivJson.Bool(KalivJson.TryParseObject(text), "enabled", enabled)' not in _set_src
    and "!(v is bool b)) return false;" in _ack
    and '|| !o.TryGetValue("source", out var named) || !(named is string n) || n != source) return false;' in _ack
    and "string.IsNullOrEmpty(source)" in _ack,
    "RAG source toggle: only the rig's boolean for an exactly named source confirms; no fallback, no unnamed ack",
)
_toggle_src = _RIG.split("private void ToggleSource(", 1)[-1].split("private void DeleteSource(", 1)[0]
check(
    "_client.RagSources(" in _toggle_src,
    "an unconfirmed toggle reloads the rig's authoritative source list",
)
import re as _re
_sites = [m.end() for m in _re.finditer(r"using var req = new UnityWebRequest\(", _CLIENT)]
check(
    len(_sites) >= 5 and all("req.redirectLimit = 0;" in _CLIENT[i:i + 400].split("\n", 2)[1] for i in _sites),
    f"every ModelRig request ({len(_sites)}) disables redirects, so token and body never reach another origin",
)
_progress = _STASH.split("public IEnumerator Progress(", 1)[-1].split("private IEnumerator Get(", 1)[0]
check("req.redirectLimit = 0;" in _progress, "Stash progress POST never forwards its body through a redirect")

# ChatGPT review 6134728745 on #2403: Stash async callbacks and thumbnail memory.
_STASH_APP = code_of(ROOT / "vr/Assets/Scripts/KalivVrAppStash.cs")
_APP_MAIN = code_of(ROOT / "vr/Assets/Scripts/KalivVrApp.cs")
_show_rig = _APP_MAIN.split("public void MediaShowRig()", 1)[-1].split("public void MediaNextPage()", 1)[0]
check(
    "private bool StashCurrent(int epoch) => _gen.StashCurrent(epoch);" in _STASH_APP
    and "private bool _stashSource => _gen.StashActive;" in _STASH_APP
    and "LeaveStash();" in _show_rig and "_stashSource = " not in _APP_MAIN,
    "switching to the rig invalidates every in-flight Stash request (source + generation guard)",
)
_leave = _STASH_APP.split("private void LeaveStash()", 1)[-1].split("private void StashLoad(", 1)[0]
check("_gen.ShowRig();" in _leave and "ReleaseStashThumbs();" in _leave, "leaving Stash invalidates its requests (KalivMediaGenerations) and frees its thumbnails")
_cb_guards = [
    ("StashLoad", _STASH_APP.split("private void StashLoad(", 1)[-1].split("private void StashLoadMore(", 1)[0], 2),
    ("StashLoadMore", _STASH_APP.split("private void StashLoadMore(", 1)[-1].split("private List<KalivVrPanel.MediaRowData> StashRows(", 1)[0], 2),
    ("StashRoulette", _STASH_APP.split("public void StashRoulette()", 1)[-1].split("private void StashPlay(", 1)[0], 2),
    ("StashPickFacet", _STASH_APP.split("public void StashPickFacet(", 1)[-1].split("private List<KalivStashFacet> _facetList;", 1)[0], 2),
    ("StashFind", _STASH_APP.split("public void StashFind()", 1)[-1].split("public void StashCycleOrder()", 1)[0], 1),
]
check(
    all(body.count("StashCurrent(epoch)") + body.count("RouletteCurrent(epoch, ticket)") >= n for _, body, n in _cb_guards)
    and "_stashLoadEpoch" not in _STASH_APP and "_rigMediaEpoch" not in _APP_MAIN,
    "every Stash callback (load, load-more, roulette, facets, discovery) checks source AND generation",
)
_roulette = _cb_guards[2][1]
check(
    "var (epoch, ticket) = _gen.BeginRoulette();" in _roulette
    and "scene => { if (_gen.RouletteCurrent(epoch, ticket)) StashPlay(scene); }" in _roulette,
    "only the newest roulette may play, and never after leaving Stash",
)
_facet = _STASH_APP.split("public void StashPickFacet(", 1)[-1].split("private List<KalivStashFacet> _facetList;", 1)[0]
check("int epoch = _gen.BeginStashList();" in _facet, "a facet request advances the list generation, superseding older list/facet replies")
_media_page = _APP_MAIN.split("private void LoadMediaPage(string cursor)", 1)[-1].split("public void PlayMedia(", 1)[0]
_show_stash = _STASH_APP.split("public void MediaShowStash()", 1)[-1].split("public void StashFind()", 1)[0]
check(
    "private bool RigMediaCurrent(int epoch) => _gen.RigCurrent(epoch);" in _APP_MAIN
    and "int epoch = _gen.BeginRigPage();" in _media_page
    and _media_page.count("RigMediaCurrent(epoch)") >= 2
    and "RigThumbs(page.Items, epoch);" in _media_page
    and "else Destroy(tex);" in _STASH_APP.split("private void PumpRigThumbs(int epoch)", 1)[-1]
    and "_gen.ShowStash();" in _show_stash and "_stashSource = " not in _STASH_APP,
    "rig gallery replies are guarded symmetrically: switching to Stash invalidates them, stale thumbnails are destroyed",
)
_STASH_CLIENT = code_of(ROOT / "vr/Assets/Scripts/KalivStashClient.cs")
_thumb = _STASH_CLIENT.split("public IEnumerator Thumbnail(", 1)[-1].split("public IEnumerator Progress(", 1)[0]
check(
    "KalivStash.TryImageSize(bytes, out int w, out int h)" in _thumb and "KalivStash.ThumbnailSizeAllowed(w, h)" in _thumb
    and _thumb.find("ThumbnailSizeAllowed") < _thumb.find("LoadImage"),
    "thumbnail dimensions are checked from the header before decoding",
)
_pump = _STASH_APP.split("private void PumpStashThumbs(int epoch)", 1)[-1].split("private void KeepThumb(", 1)[0]
check(
    "new KalivFetchQueue<(string, string)>(KalivStash.ThumbMaxConcurrent)" in _STASH_APP
    and "_stashThumbQueue.Next(StashCurrent)" in _pump and "_stashThumbQueue.Done();" in _pump
    and "if (!StashCurrent(epoch)) Destroy(received);" in _pump,
    "thumbnail downloads are capped and a stale one is destroyed",
)
_keep = _STASH_APP.split("private void KeepThumb(", 1)[-1].split("private void ReleaseStashThumbs()", 1)[0]
_release = _STASH_APP.split("private void ReleaseStashThumbs()", 1)[-1].split("private KalivOwnedThumbs<Texture2D> _rigThumbs;", 1)[0]
check(
    "owner.Keep(key, tex, KalivStash.DecodedBytes(tex.width, tex.height), gone)" in _keep
    and "_panel.ClearMediaThumbnail(k);" in _keep and "if (kept) _panel.SetMediaThumbnail(key, tex);" in _keep
    and "new KalivOwnedThumbs<Texture2D>(KalivStash.ThumbBudgetBytes, t => { if (t != null) Destroy(t); })" in _STASH_APP
    and "_stashThumbs.Release();" in _release and "_stashThumbQueue.Clear();" in _release,
    "retained thumbnails stay within the decoded budget; evicted ones are destroyed and dropped from the panel",
)

# ChatGPT reviews 6140716450 / 6140724629 / 6140731783 on #2403: playback identity, history
# persistence, rig media cache namespace and download validation.
_PANEL_SRC = code_of(ROOT / "vr/Assets/Scripts/KalivVrPanel.cs")
_play = _APP_MAIN.split("public void PlayMedia(KalivMediaItem item)", 1)[-1].split("private static readonly string[] SkyPlayerFormats", 1)[0]
_image = _APP_MAIN.split("private void ShowImage(KalivMediaItem item)", 1)[-1].split("private void OnMediaEnded()", 1)[0]
check(
    all("int ticket = _gen.BeginPlayback();" in body
        and body.count("_gen.PlaybackCurrent(ticket)") >= 3
        and "if (!_gen.PlaybackCurrent(ticket)) return;" in body for body in (_play, _image)),
    "video and image downloads carry a playback ticket; progress, success and error are guarded",
)
_back = _APP_MAIN.split("public void MediaBrowserBack()", 1)[-1].split("public void CloseMedia()", 1)[0]
_close = _APP_MAIN.split("public void CloseMedia()", 1)[-1].split("private const string ZoomKey", 1)[0]
check(
    "_gen.CancelPlayback();" in _back and "_cancelDownload?.Invoke();" in _back
    and "_gen.CancelPlayback();" in _close
    and '() => _app.MediaBrowserBack()), "back");' in _PANEL_SRC
    and '() => ShowMediaBrowser(false)), "back");' not in _PANEL_SRC,
    "TILBAGE and LUK cancel a playback download; a late completion cannot open media",
)
_dl = _CLIENT.split("public IEnumerator MediaDownload(", 1)[-1].split("public static void PurgeMediaCache()", 1)[0]
check(
    "KalivMediaCache.Scope(baseUrl, token)" in _dl and "KalivMediaCache.FileName(item.Id, item.MimeType)" in _dl
    and "KalivMediaCache.IsValid(path, item.SizeBytes)" in _dl
    and "item.Id + ext" not in _dl,
    "the rig media cache is namespaced per rig and authorization context, with safe file names",
)
check(
    "string partial = KalivMediaCache.PartialPathFor(path);" in _dl
    and 'path + ".part"' not in _dl
    and "KalivMediaCache.SweepStalePartials(dir);" in _dl
    and "finally\n            {\n                KalivMediaCache.Release(partial);" in _dl
    and _dl.index("KalivMediaCache.PartialPathFor(path)") < _dl.index("try\n            {\n                using var req")
    and "string error = KalivMediaCache.Promote(partial, path, item.SizeBytes);" in _dl
    and _dl.count("KalivMediaCache.DeleteQuietly(partial);") >= 2,
    "each download has its own partial; promotion keeps a valid concurrent copy; failures clean up only their own partial",
)
_setup = _dl.split("KalivMediaCache.GuardSetup(", 1)[-1].split("if (setupError != null)", 1)[0]
check(
    "new DownloadHandlerFile(partial)" in _setup
    and _dl.count("new DownloadHandlerFile(") == 1
    and "if (setupError != null) { fail?.Invoke(setupError); yield break; }" in _dl,
    "creating the download file handler is guarded: a disk failure reports through fail",
)
_confirm = _CLIENT.split("public IEnumerator ToolsConfirm(", 1)[-1].split("// ---- rig settings", 1)[0]
_answer = _APP_MAIN.split("public void AnswerConfirmation(bool approve)", 1)[-1].split("// Voice", 1)[0]
check(
    "Action<KalivConfirmOutcome, string> fail" in _confirm
    and "KalivConfirmResult.Classify(status)" in _confirm
    and "KalivConfirmResult.Message(status, approve, msg)" in _confirm
    and "KalivConfirmResult.UnreadableReply" in _confirm
    and "if (!KalivConfirmResult.IsValidReply(turn, approve))" in _confirm
    and "ok?.Invoke(turn);" in _confirm and "ok?.Invoke(KalivToolTurn.Parse(o));" not in _confirm
    and "intet blev udført" not in _confirm
    and "(outcome, error) =>" in _answer
    and _answer.count("_client.ToolsConfirm(") == 1,
    "a lost tool-confirm answer is reported as an unknown outcome and never retried automatically",
)
_forget = _APP_MAIN.split("public void ForgetRig()", 1)[-1].split('BaseUrl = "";', 1)[0]
check("ModelRigVrClient.PurgeMediaCache();" in _forget, "forgetting the rig purges every cached rig medium")

_RIG_SRC = (ROOT / "vr" / "Assets" / "Scripts" / "KalivVrAppRig.cs").read_text(encoding="utf-8")
_VOICE_SRC = (ROOT / "vr" / "Assets" / "Scripts" / "KalivVoice.cs").read_text(encoding="utf-8")
_forget2 = _APP_MAIN.split("public void ForgetRig()", 1)[-1].split("private static string Friendly(", 1)[0]
_pair = _APP_MAIN.split("public void Pair(string baseUrl, string code)", 1)[-1].split("RefreshCapabilities()", 1)[0]
_revoke = _RIG_SRC.split("private void RevokeDevice(", 1)[-1].split("// PLANER", 1)[0]
_delsrc = _RIG_SRC.split("private void DeleteSource(", 1)[-1].split("private void AddNote()", 1)[0]
_models = _APP_MAIN.split("public void RefreshModels()", 1)[-1].split("private bool _relocating;", 1)[0]
check(
    "_pairing.Advance();" in _forget2 and "++_rigEpoch;" in _forget2
    and _pair.index("_pairing.Advance();") < _pair.index("Token = response.token.Trim();")
    and "if (self) { if (_pairing.IsCurrent(pairing))" in _revoke
    and _delsrc.index("if (!_pairing.IsCurrent(pairing)) return;") < _delsrc.index("SetRagSource(null)")
    and _models.count("if (!_pairing.IsCurrent(pairing)) return;") == 2
    and "() => !_pairing.IsCurrent(pairing)));" in _APP_MAIN.split("private void Relocate()", 1)[-1].split("private IEnumerator TryCandidates(", 1)[0],
    "a late answer from an earlier pairing never forgets, re-models or re-sources the current one",
)
_nd = _CLIENT.split("private sealed class NdjsonDownloadHandler", 1)[-1].split("private static IEnumerator JsonRequest(", 1)[0]
_post = _CLIENT.split("private IEnumerator NdjsonPost(", 1)[-1].split("private sealed class NdjsonDownloadHandler", 1)[0]
check(
    "return _lines.Append(_chars, produced);" in _nd and "_pending" not in _nd
    and _post.index("if (handler.LineTooLong)") < _post.index("handler.FlushTail();"),
    "NDJSON lines are bounded; an overlong line ends the turn as an error, never truncated",
)
check(
    "catch (Exception e) when (e is FormatException || e is ArgumentException)" in _VOICE_SRC,
    "a broken TTS chunk is dropped without stalling the sentences after it",
)

_img = _APP_MAIN.split("private void ShowImage(KalivMediaItem item)", 1)[-1].split("private void OnMediaEnded()", 1)[0]
check(
    "KalivStash.TryReadViewerImage(path, item.MimeType, out byte[] bytes," in _img
    and "if (refused != null) { _panel.SetMediaStatus(refused, true); return; }" in _img
    and _img.index("if (refused != null)") < _img.index("tex.LoadImage(bytes, true)")
    and "File.ReadAllBytes" not in _img and _img.count("LoadImage(") == 1
    and _img.index("if (item.SizeBytes > KalivStash.ViewerMaxFileBytes)") < _img.index("_client.MediaDownload("),
    "the image viewer refuses oversized files and dimensions (from the header, not rig metadata) before decoding",
)

_pause = _APP_MAIN.split("private void OnApplicationPause(bool paused)", 1)[-1].split("private void Update()", 1)[0]
_vsrc = _VOICE_SRC
check(
    "if (!paused) return;" in _pause and "_voice.DiscardForPause()" in _pause
    and "StashReportProgress(finished: false);" in _pause
    and "public bool HasCapture => _capture.Held;" in _vsrc
    and "bool discarded = _capture.Pause();" in _vsrc.split("public bool DiscardForPause()", 1)[-1].split("private void ReleaseMicrophone()", 1)[0]
    and "_capture.Started();" in _vsrc.split("public string StartRecording()", 1)[-1].split("public byte[] StopRecording(", 1)[0]
    and "_capture.Finished();" in _vsrc.split("public byte[] StopRecording(", 1)[-1].split("if (_recording == null)", 1)[0]
    and "if (_voice.NextTap == KalivVoiceTap.SendCapture)" in _APP_MAIN,
    "pausing the app (headset off) discards an open mic capture and saves the Stash resume point",
)

check('string who = KalivRichText.Speaker(user, m.Person);' in _PANEL_SRC
      and "private static string Escape(string s) => KalivRichText.Escape(s);" in _PANEL_SRC,
      "the rig's person name is escaped like every other rig string in the transcript")

_addtext = _PANEL_SRC.split("private static Text AddText(", 1)[-1].split("return text;", 1)[0]
check("text.supportRichText = false;" in _addtext and _PANEL_SRC.count("supportRichText = true;") == 2,
      "labels are plain text; only the escaped transcript and confirmation card use rich text")

_STASHC = (ROOT / "vr" / "Assets" / "Scripts" / "KalivStashClient.cs").read_text(encoding="utf-8")
check(
    "private static void Probe(KalivDiscoveryRun run, float timeoutSeconds)" in _STASHC
    and "var run = _runs.Begin();" in _STASHC and "_runs.End(run);" in _STASHC
    and "_probing" not in _STASHC and "private volatile string _found" not in _STASHC
    and "req.downloadHandler = capped;" in _STASHC and "req.downloadHandler.data" not in _STASHC
    and "=> _cap.Append(data, dataLength);" in _STASHC,
    "each FIND STASH has its own discovery state; Stash thumbnails are capped while received",
)

_rthumb = _CLIENT.split("item?.ThumbnailPath == null", 1)[-1].split("public IEnumerator MediaDownload(", 1)[0]
check(
    "req.downloadHandler = capped;" in _rthumb and "if (capped.Exceeded)" in _rthumb
    and "KalivStash.RigThumbnailSizeAllowed(tw, th)" in _rthumb
    and _rthumb.index("KalivStash.TryImageSize(bytes, out int tw, out int th)") < _rthumb.index("tex.LoadImage(bytes, true)")
    and "DownloadHandlerBuffer" not in _rthumb,
    "rig gallery thumbnails are capped while received and size-checked from the header before decoding",
)

_STASHAPP = (ROOT / "vr" / "Assets" / "Scripts" / "KalivVrAppStash.cs").read_text(encoding="utf-8")
_rpage = _APP_MAIN.split("private void LoadMediaPage(string cursor)", 1)[-1].split("public void PlayMedia(", 1)[0]
check(
    _rpage.index("ReleaseRigThumbs();") < _rpage.index("_panel.SetMediaItems(")
    and "RigThumbs(page.Items, epoch);" in _rpage and "_panel.SetMediaThumbnail(" not in _rpage
    and "KeepThumb(_rigThumbs, it.Id, tex)" in _STASHAPP and "_rigThumbQueue.Next(RigMediaCurrent)" in _STASHAPP
    and _STASHAPP.count("_rigThumbQueue.Done();") == 2
    and "ReleaseRigThumbs();" in _APP_MAIN.split("public void MediaShowRig()", 1)[-1].split("LoadMediaPage(null);", 1)[0]
    and "ReleaseRigThumbs();" in _APP_MAIN.split("public void ForgetRig()", 1)[-1].split("BaseUrl = \"\";", 1)[0]
    and "ReleaseRigThumbs();" in _STASHAPP.split("public void MediaShowStash()", 1)[-1].split("UpdateStashControls();", 1)[0],
    "rig gallery thumbnails are owned, budgeted and destroyed on a new page, a source switch or forget",
)

_DISC = (ROOT / "vr" / "Assets" / "Scripts" / "KalivRigDiscovery.cs").read_text(encoding="utf-8")
_jr = _CLIENT.split("private static IEnumerator JsonRequest(", 1)[-1].split("The reason inside an error body", 1)[0]
_forget3 = _APP_MAIN.split("public void ForgetRig()", 1)[-1].split("private static string Friendly(", 1)[0]
_pair2 = _APP_MAIN.split("public void Pair(string baseUrl, string code)", 1)[-1].split("RefreshCapabilities()", 1)[0]
check(
    "_gen.PairingChanged();" in _forget3 and "_gen.PairingChanged();" in _pair2 and "ReleaseRigThumbs();" in _pair2,
    "forget and a new pairing invalidate the rig gallery, its thumbnails and playback downloads",
)
check(
    "req.downloadHandler = capped;" in _jr
    and "KalivJsonReply.Decide(success, capped.Exceeded, capped.Bytes, req.error, out string text, out string error)" in _jr
    and "DownloadHandlerBuffer" not in _CLIENT and "DownloadHandlerBuffer" not in _STASHC
    and "req.downloadHandler = new KalivCappedDownloadHandler(HealthMaxBytes);" in _DISC
    and "req.downloadHandler = capped;" in _STASHC.split("private IEnumerator Get(", 1)[-1].split("private static string Normalize(", 1)[0]
    and "downloadHandler?.text" not in _DISC and "downloadHandler.text" not in _STASHC,
    "every rig, Stash and discovery reply is capped while received; an oversized one never reaches success",
)

_show_conf = _PANEL_SRC.split("public void ShowConfirmation(KalivToolTurn turn)", 1)[-1].split("public void HideConfirmation()", 1)[0]
_answer2 = _APP_MAIN.split("public void AnswerConfirmation(bool approve)", 1)[-1].split("_client.ToolsConfirm(", 1)[0]
check(
    "new KalivConfirmPages(" in _show_conf
    and "_confirmPages.RecordRender(fits);" in _show_conf
    and "_approveButton.interactable = _confirmGate.CanApprove(Time.realtimeSinceStartup);" in _show_conf
    and "_denyButton.interactable = _confirmGate.CanDeny;" in _show_conf
    and "_confirmGate.Busy = busy;" in _show_conf
    and "public bool ConfirmationApprovable => _confirmGate.CanApprove(Time.realtimeSinceStartup);" in _PANEL_SRC
    and "if (left <= 0) UpdateConfirmButtons();" in _PANEL_SRC
    and "_approveButton.interactable = false" not in _PANEL_SRC
    and "_confirmFits" not in _PANEL_SRC and "_confirmBusy" not in _PANEL_SRC
    and "if (approve ? !_panel.ConfirmationApprovable : !_panel.ConfirmationDeniable) return;" in _answer2
    and "turn.Summary ??" in _show_conf and "_confirmBody.text = sb.ToString();" in _show_conf,
    "one approval gate (open, not busy, not expired, every page shown and fitted) drives the button and the app",
)

print(f"\nkaliv vr renderer contract: {passed} passed, {failed} failed")
if failed:
    raise SystemExit(1)
