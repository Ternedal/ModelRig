#!/usr/bin/env python3
"""Fail-closed regression for proof-scope Git failures (#674)."""
from __future__ import annotations

import re
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import proof_scope as P  # noqa: E402

passed = failed = 0


def check(condition: bool, message: str) -> None:
    global passed, failed
    if condition:
        passed += 1
        print(f"  PASS: {message}")
    else:
        failed += 1
        print(f"  FAIL: {message}")


print("proof_scope Git failure semantics:")

# The low-level adapter must preserve the distinction between successful empty
# output and a failed Git command. A non-repository directory is a deterministic
# local failure and needs no network or repository fixture.
with tempfile.TemporaryDirectory(prefix="modelrig-proof-scope-not-repo-") as td:
    check(
        P._git(Path(td), "rev-parse", "HEAD") is None,
        "_git returns None when Git exits non-zero",
    )

# Unknown proof names are unanswered questions, never reusable evidence.
check(
    P.scope_unchanged(ROOT, "not-a-proof", "a" * 40, "a" * 40) is None,
    "unknown proof name returns None even when the SHAs are equal",
)

# Equal strings are not enough. The commit must actually be readable before an
# exact-SHA receipt can be accepted.
with patch.object(P, "_git", return_value=None):
    check(
        P.scope_unchanged(ROOT, "workflows", "a" * 40, "a" * 40) is None,
        "unknown/unreadable exact SHA returns None rather than True",
    )

with patch.object(P, "_git", return_value="commit"):
    check(
        P.scope_unchanged(ROOT, "workflows", "a" * 40, "a" * 40) is True,
        "readable exact SHA remains reusable",
    )

# A failed name-only diff means the scope question is unanswered.
def fail_name_only(_root: Path, *args: str) -> str | None:
    if args[:2] == ("cat-file", "-t"):
        return "commit"
    if args[:2] == ("diff", "--name-only"):
        return None
    raise AssertionError(f"unexpected git call: {args!r}")


with patch.object(P, "_git", side_effect=fail_name_only):
    check(
        P.scope_unchanged(ROOT, "workflows", "a" * 40, "b" * 40) is None,
        "failed scope diff returns None rather than True",
    )
    check(
        P.changed_paths(ROOT, "workflows", "a" * 40, "b" * 40) == [],
        "changed_paths does not crash when Git cannot answer",
    )

# A content diff failure for a version-bearing file can never be used to claim
# that the change was only version bookkeeping.
with patch.object(P, "_indhold", return_value=None):
    check(
        P._kun_versionsbogholderi(
            ROOT,
            "worker/app/main.py",
            "a" * 40,
            "b" * 40,
        )
        is False,
        "failed content diff is not classified as version bookkeeping",
    )

# Reproduce the dangerous direction without constructing a damaged Git pack:
# name-only sees a version-site change, while the content diff is unreadable.
def changed_but_unreadable(_root: Path, *args: str) -> str | None:
    if args[:2] == ("cat-file", "-t"):
        return "commit"
    if args[:2] == ("diff", "--name-only"):
        return "worker/app/main.py"
    raise AssertionError(f"unexpected git call: {args!r}")


with patch.object(P, "_git", side_effect=changed_but_unreadable), patch.object(P, "_indhold", return_value=None):
    check(
        P.scope_unchanged(ROOT, "workflows", "a" * 40, "b" * 40) is False,
        "unreadable changed version-site fails closed instead of permitting reuse",
    )

# Real commits, with the repository's own files where their content matters.
def real(name: str) -> str:
    return (ROOT / name).read_text(encoding="utf-8")


OLD = real("VERSION").strip()
NEW = "9.8.7"
WIZARD, EASY, OPERATOR = "scripts/scheduler_pilot_wizard.py", "scripts/stage_a_scheduler_pilot_easy.py", "scripts/stage_a_one_click.py"
LOADERS = {WIZARD: {"scheduler_pilot"}, EASY: {"scheduler_pilot"}, OPERATOR: {"preflight", "agent3", "model_eval", "voice", "rag"}}
SITES = ("worker/app/main.py", "backend/internal/config/config.go", "android/app/build.gradle.kts", *LOADERS)
FILES = {
    "worker/app/tools.py": "a", "worker/app/rag.py": "a", "worker/app/memory/retrieval.py": "a", "worker/app/voice_tts.py": "a",
    "backend/internal/x.go": "a", "backend/go.mod": "a", "docs/x.md": "a", "VERSION": f"{OLD}\n",
    **{name: real(name) for name in SITES},
}
# Each proof in the campaign, and every file a person or the Stage A operator starts to get it.
STACK = "start-stage-a-validation-stack.ps1"
STAGE_A_START = ["START_STAGE_A_TEST.cmd", "stage_a_one_click.retained", "powershell51_environment.py", STACK]
STARTS = {
    "preflight": [*STAGE_A_START, "rig_preflight.py"],
    "agent3": [*STAGE_A_START, "run-agent3-rig-validation.ps1"],
    "model_eval": [*STAGE_A_START, "stage_a_agent3_model_eval.py"],
    "voice": [*STAGE_A_START, "START_STAGE_A_VOICE_TEST.cmd", "voice_manual_observations.example.json"],
    "rag": [*STAGE_A_START, "rag_benchmark.py"],
    "scheduler_pilot": ["START_SCHEDULER_PILOT.cmd", "RUN_STAGE_A_SCHEDULER_PILOT.cmd", "START_STAGE_A_SCHEDULER_TEST.cmd",
                        "PREPARE_STAGE_A_SCHEDULER_READ.cmd", "RUN_STAGE_A_SCHEDULER_REVOCATION.cmd",
                        "RUN_STAGE_A_SCHEDULER_CRASH_RECOVERY.cmd", "FINALIZE_STAGE_A_SCHEDULER_PILOT.cmd"],
    "forced_recovery": ["START_FORCED_RECOVERY.cmd"],
}
CHAIN = set(STARTS)


def felled(after: dict[str, str | None], before: dict[str, str] | None = None) -> set[str] | None:
    """The proofs that fall after a commit with these changes. None: no answer for one of them."""
    with tempfile.TemporaryDirectory(prefix="modelrig-proof-scope-") as td:
        root = Path(td)
        git = ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "core.autocrlf=false"]

        def commit(files: dict[str, str | None]) -> str:
            for name, text in files.items():
                (root / name).parent.mkdir(parents=True, exist_ok=True)
                if text is None:
                    (root / name).unlink()
                else:
                    (root / name).write_bytes(text.encode("utf-8"))
            subprocess.run([*git, "add", "-A"], cwd=root, check=True)
            subprocess.run([*git, "commit", "-qm", "x"], cwd=root, check=True)
            return subprocess.run([*git, "rev-parse", "HEAD"], cwd=root, check=True, capture_output=True, text=True).stdout.strip()

        subprocess.run(["git", "init", "-q"], cwd=root, check=True)
        first, second = commit({**FILES, **(before or {})}), commit(after)
        answers = {name: P.scope_unchanged(root, name, first, second) for name in STARTS}
        return None if None in answers.values() else {name for name, same in answers.items() if not same}


def changed_line(name: str, old: str, new: str) -> dict[str, str]:
    text = real(name)
    assert old in text, (name, old)
    return {name: text.replace(old, new)}


print("\nevery proof depends on the whole chain:")
for changed in ("worker/app/tools.py", "worker/app/rag.py", "worker/app/memory/retrieval.py", "worker/app/voice_tts.py",
                "worker/app/new_module.py", "worker/requirements.txt", "bodyrig/runtime.py", "backend/internal/x.go", "backend/go.mod"):
    check(felled({changed: "b"}) == CHAIN, f"{changed}: all {len(CHAIN)} fall")
entry = "worker/run_worker.py"
check(felled(changed_line(entry, "8099", "8199"), {entry: real(entry)}) == CHAIN,
      f"the packaged worker's own port in {entry}: all fall (review 6536731852, P2.3)")
check(felled({"docs/x.md": "b"}) == set(), "only documents: all are carried")
check(felled({".github/workflows/build-and-release.yml": "b"}) == {"preflight"}, "how the packaged worker is built: preflight, which may measure it")

print("\na version bump, and what only looks like one (review 6536731852, P2.1):")
bump = {name: real(name).replace(OLD, NEW) for name in SITES}
check(felled({**bump, "VERSION": f"{NEW}\n"}) == set(), "a real bump of every site: all are carried")
gradle = "android/app/build.gradle.kts"
code = re.search(r"versionCode = \d+", real(gradle))
assert code
check(felled(changed_line(gradle, code[0], "versionCode = 99999")) == set(), "the app's build number alone: carried")
check(felled(bump) == CHAIN, "the same bump without VERSION itself: all fall")
check(felled({**bump, "VERSION": "main\n"}) == CHAIN, "VERSION is no version: all fall")
check(felled({**bump, "VERSION": None}) == CHAIN, "VERSION is gone: all fall")
check(felled({"worker/app/main.py": real("worker/app/main.py").replace(f'VERSION = "{OLD}"\n', "")}) == CHAIN, "the worker's version line deleted: all fall")
check(felled(changed_line("worker/app/main.py", f'VERSION = "{OLD}"', 'VERSION = read()')) == CHAIN, "the worker's version worked out: all fall")
for name, proofs in LOADERS.items():
    text = real(name)
    branch, version = (re.search(rf'^\w+ = "{form}"\n', text, re.M) for form in (re.escape(f"physical-proof/{OLD}"), re.escape(OLD)))
    assert branch and version
    branch, version = branch[0], version[0]
    other = version.replace(OLD, NEW)
    twice = text.split(version)
    for label, after in (
        ("the first version line deleted", text.replace(version, "", 1)),
        ("the last branch line deleted", "".join(text.rsplit(branch, 1))),
        ("one version line more", text.replace(version, version * 2, 1)),
        ("the branch without its prefix", text.replace("physical-proof/", "")),
        ("another candidate's branch", text.replace(f"physical-proof/{OLD}", f"physical-proof/{NEW}")),
        ("the two bindings disagree", twice[0] + other + version.join(twice[1:])),
        ("branch and version change places", text.replace(branch + version, version + branch, 1)),
    ):
        check(after != text and felled({name: after}) == proofs, f"{name.rsplit('/', 1)[1]}, {label}: falls")
    half = {**bump, "VERSION": f"{NEW}\n", name: text.replace(branch, branch.replace(OLD, NEW), 1)}
    check(felled(half) == proofs, f"{name.rsplit('/', 1)[1]}, a bump that forgot some of its lines: falls")
    check(felled({**bump, "VERSION": f"{NEW}\n", name: bump[name] + "# more\n"}) == proofs, f"{name.rsplit('/', 1)[1]}, a bump with one line more: falls")

    # A wrong number of bindings on both sides: the loader is not what the rule was made for.
    for label, start in (("one too few", text.replace(version, "", 1)), ("one too many", text.replace(version, version * 2, 1))):
        check(felled({**bump, "VERSION": f"{NEW}\n", name: start.replace(OLD, NEW)}, {name: start}) == proofs,
              f"{name.rsplit('/', 1)[1]}, a bump of a loader that had {label}: falls")

print("\nwhat measures a proof fells it, from the file a person starts (P2.2):")
VOICE, PHONE = "scripts/stage-a-voice-test.ps1", "scripts/stage-a-phone-test.ps1"
RETAINED = "scripts/stage_a_one_click.retained"
STAGE_A = {"preflight", "agent3", "model_eval", "voice", "rag"}
for name, old, new, proofs in (
    (VOICE, "& ollama stop $model", "& ollama ps", {"voice"}),
    (VOICE, "--cancellation-probes 4", "--cancellation-probes 1", {"voice"}),
    (f"scripts/{STACK}", "--port 8099", "--port 8199", STAGE_A | {"scheduler_pilot"}),
    (RETAINED, '"--fail-under",\n                "1.0"', '"--fail-under",\n                "0.5"', STAGE_A),
    ("START_FORCED_RECOVERY.cmd", "forced_recovery_test.py", "other.py", {"forced_recovery"}),
):
    check(felled(changed_line(name, old, new), {name: real(name)}) == proofs, f"{name}, {old.split(chr(10))[0]}: {sorted(proofs)}")
for name, proofs in ((PHONE, {"voice", "scheduler_pilot"}), ("scripts/rag_benchmark.py", {"rag"}), ("scripts/rig_preflight.py", {"preflight"}),
                     ("scripts/agent3_rig_validation.py", {"agent3"}), ("eval/agent3_model_tasks.json", {"model_eval"})):
    check(felled({name: "b"}, {name: "a"}) == proofs, f"{name}: {sorted(proofs)}")

# Follow the files from where a person starts them. Every script or task file that is named on the
# way must be in the proof's scope, or stand here, for that proof, with the reason why not.
JUDGE = "judge; asked again for each carried report"
OPERATOR_NAMES = "the operator starts each proof's scripts; that proof's own are followed from STARTS"
NOT_A_MEASURER = {
    "*": {
        "physical_validation_campaign.py": JUDGE, "voice_manual_evidence.py": JUDGE,
        "STOP_STAGE_A_PHONE_TEST.cmd": "only named in advice to the operator",
    },
    "preflight": {
        "freeze_check.py": "only named in error texts and comments",
        "run-agent3-rig-validation.ps1": "only named in advice to the operator",
        "kaliv-autostart.ps1": "only named in advice to the operator",
    },
    "agent3": {"activation_readiness.py": "writes a page about the report when it is done"},
    "voice": {"voice_change_observations.py": "makes a report of its own, which is not in the campaign"},
}
NOT_FOLLOWED = {"stage_a_one_click.py": OPERATOR_NAMES, "stage_a_one_click.retained": OPERATOR_NAMES}
KINDS = ("py", "ps1", "cmd", "json", "retained")
INDEX: dict[str, set[str]] = {}
for folder in ("*", "scripts/**/*", "eval/**/*"):
    for found in ROOT.glob(folder):
        if found.is_file() and found.suffix[1:] in KINDS:
            INDEX.setdefault(found.name, set()).add(found.relative_to(ROOT).as_posix())


def named_in(path: str) -> set[str]:
    text = (ROOT / path).read_text(encoding="utf-8-sig")
    names = set(re.findall(rf"[\w.-]+\.(?:{'|'.join(KINDS)})\b", text))
    names |= {f"{name}.py" for name in re.findall(r"^\s*(?:from|import) (\w+)", text, re.M)}
    return {found for name in names for found in INDEX.get(name, ())}


def left_out(proof: str, scope: tuple[str, ...]) -> tuple[set[str], set[str]]:
    """What the proof's scope lacks, and which of its excuses were used."""
    excused = {**NOT_A_MEASURER["*"], **NOT_A_MEASURER.get(proof, {})}
    waiting, seen, used = [path for name in STARTS[proof] for path in INDEX[name]], set(), set()
    while waiting:
        path = waiting.pop()
        name = path.rsplit("/", 1)[-1]
        if name in excused:
            used.add(name)
        elif path not in seen:
            seen.add(path)
            waiting += [] if name in NOT_FOLLOWED else named_in(path)
    return {path for path in seen if not any(path == own or path.startswith(own + "/") for own in scope)}, used


print("\nno measuring script is left out (P2.4):")
for proof in STARTS:
    scope = P.PROOF_SCOPES[proof]
    missing, used = left_out(proof, scope)
    check(not missing, f"{proof}: missing {sorted(missing)}")
    check(set(NOT_A_MEASURER.get(proof, {})) <= used, f"{proof}: every excuse is needed {sorted(used)}")
    own = [path for path in scope if path.startswith(("scripts/", "eval/", "START_", "RUN_"))]
    unseen = [path for path in own if left_out(proof, tuple(p for p in scope if p != path))[0] != {path}]
    check(not unseen, f"{proof}: the test misses each of its {len(own)} files when it is taken out {unseen}")
for name, paths in P.PROOF_SCOPES.items():
    gone = [path for path in paths if path != "backend/go.sum" and not (ROOT / path).exists()]
    check(not gone, f"{name}: every path exists {gone}")

print(f"\n===== PROOF SCOPE FAIL-CLOSED: {passed} passed, {failed} failed =====")
raise SystemExit(1 if failed else 0)
