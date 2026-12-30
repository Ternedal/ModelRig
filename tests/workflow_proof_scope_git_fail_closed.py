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
SITES = tuple(P._BUMPLINJER)
FILES = {"docs/x.md": "a", "VERSION": f"{OLD}\n", **{name: real(name) for name in SITES}}
AUTOMATIC = {"preflight", "agent3", "model_eval", "rag"}  # measured without a phone
CAMPAIGN = AUTOMATIC | {"voice", "scheduler_pilot"}  # the campaign judges these again when they are carried
RECEIPTS = {"forced_recovery", "stage_a", "workflows", "t023", "t033"}  # and these are judged by nobody
CHAIN = CAMPAIGN | RECEIPTS
PHONE = {"voice", "scheduler_pilot", "stage_a", "t023"}  # made with the phone, and Stage A, which holds two of them
check(set(P.PROOF_SCOPES) == set(P._UNDTAGET) == CHAIN, "every proof is asked about here")


LINK = "symlink to: "
PROGRAM = "executable: "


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
                elif text.startswith(LINK):
                    (root / name).unlink()
                    (root / name).symlink_to(text[len(LINK):])
                else:
                    (root / name).write_bytes(text.removeprefix(PROGRAM).encode("utf-8"))
            subprocess.run([*git, "add", "-A"], cwd=root, check=True)
            for name in (name for name, text in files.items() if text and text.startswith(PROGRAM)):
                subprocess.run([*git, "update-index", "--chmod=+x", name], cwd=root, check=True)
            subprocess.run([*git, "commit", "-qm", "x"], cwd=root, check=True)
            return subprocess.run([*git, "rev-parse", "HEAD"], cwd=root, check=True, capture_output=True, text=True).stdout.strip()

        subprocess.run(["git", "init", "-q"], cwd=root, check=True)
        first, second = commit({**FILES, **(before or {})}), commit(after)
        answers = {name: P.scope_unchanged(root, name, first, second) for name in sorted(CHAIN)}
        return None if None in answers.values() else {name for name, same in answers.items() if not same}


def changed_line(name: str, old: str, new: str) -> dict[str, str]:
    text = real(name)
    assert old in text, (name, old)
    return {name: text.replace(old, new)}


def one(name: str, old: str, new: str) -> set[str] | None:
    """What falls when this one thing changes in the repository's own file."""
    return felled(changed_line(name, old, new), {name: real(name)})


print("\neverything counts for every proof, unless it is named:")
for changed in ("worker/app/rag.py", "worker/app/new_module.py", "worker/requirements.txt", "worker/app/prompt.md", "bodyrig/runtime.py",
                "backend/internal/x.go", "backend/go.sum", "contracts/x.json", "scripts/a_new_adapter.py", "eval/tasks.json",
                "START_SOMETHING.cmd", "a_new_folder/x.py", ".github/workflows/build-and-release.yml",
                ".github/workflows/candidate-apk.yml", "scripts/install-dev-apk.ps1", "scripts/physical_validation_new_measurer.py",
                "scripts/workflow_runner.py", "scripts/workflow_eval.py", "eval/workflows_v1.json", "scripts/agent3_termination_ui_physical_report.py"):
    check(felled({changed: "b"}) == CHAIN, f"{changed}: all {len(CHAIN)} fall")
for changed in ("docs/x.md", "docs/prøve.md", "HANDOFF.md", "tests/workflow_x.py", ".github/workflows/ci.yml", "scripts/stage_b_one_click.py"):
    check(felled({changed: "b"}) == set(), f"{changed}: all are carried")
for changed in ("android/app/src/main/Voice.kt", "android/gradle.properties"):
    check(felled({changed: "b"}) == PHONE, f"{changed}: the proofs made with the phone, and Stage A")
for changed in ("desktop/composeApp/src/main/kotlin/App.kt", "desktop/gradlew.bat"):
    check(felled({changed: "b"}) == {"t023"}, f"{changed}: t023, which is tried in the desktop app too")
for changed in ("scripts/physical_validation_campaign_core.py", "scripts/evidence_age.py", "scripts/proof_scope.py"):
    check(felled({changed: "b"}) == RECEIPTS, f"{changed}, a judge: only the receipts, which nobody judges again")
moved = "scripts/measures.py"
check(felled({moved: None, "tests/measures.py": "the same text\n" * 9}, {moved: "the same text\n" * 9}) == CHAIN,
      "a script moved to a folder that does not count: all fall")

print("\nthe reviewer's own cases:")
for label, name, old, new in (
    ("the packaged worker's port (6536731852)", "worker/run_worker.py", "8099", "8199"),
    ("the cold stop before the voice runs (6536731852)", "scripts/stage-a-voice-test.ps1", "& ollama stop $model", "& ollama ps"),
    ("the shared stack's port (6536731852)", "scripts/start-stage-a-validation-stack.ps1", "--port 8099", "--port 8199"),
    ("the model the voice runs use (6537371588)", "scripts/proof_stage_a_current.py", '"-PlannerModel", planner]', '"-PlannerModel", "x"]'),
    ("which pilot the remaining tests start (6537371588)", "scripts/remaining_physical_pilots.py", "scheduler_pilot_wizard.py", "other.py"),
    ("which script the voice launcher starts (6537371588)", "START_STAGE_A_VOICE_TEST.cmd", "stage-a-voice-test.ps1", "other.ps1"),
    ("what the build stamp holds (6537371588)", "scripts/stamp_build_identity.py", "digest = _hash_source_tree()", 'digest = "0" * 64'),
):
    check(one(name, old, new) == CHAIN, f"{label}: all fall")
gradle = "android/app/build.gradle.kts"
check(felled(changed_line(gradle, "minSdk = 26", "minSdk = 27")) == PHONE,
      "the app's lowest Android version (6537371588): the scheduler pilot too")

print("\na version bump, and what only looks like one:")
OVER_A_BUMP = {"voice", "forced_recovery", "workflows", "t023", "t033"}  # the others' own judges ask for the candidate's version or fingerprint
bump = {name: real(name).replace(OLD, NEW) for name in SITES}
code = re.search(r"versionCode = (\d+)", real(gradle))
assert code
bump[gradle] = bump[gradle].replace(code[0], f"versionCode = {int(code[1]) + 1}")
check(felled({**bump, "VERSION": f"{NEW}\n"}) == CHAIN - OVER_A_BUMP, f"a real bump of every site: {sorted(OVER_A_BUMP)} are carried")
for number, carried_too in ((int(code[1]) + 1, True), (2_100_000_000, True), (2_100_000_001, False), (999999999999999999999, False),
                            (int(code[1]) - 1, False), (0, False), (f"0{int(code[1]) + 1}", False),
                            ("30\u0663", False), ("30\u0664", False)):  # digits to Python, not to Kotlin (6541722044)
    lines = changed_line(gradle, code[0], f"versionCode = {number}")
    check(felled(lines) == {"scheduler_pilot", "stage_a"} | (set() if carried_too else {"voice", "t023"}),
          f"the app's build number {code[1]} to {number}: voice and t023 are {'carried' if carried_too else 'not carried'} (6541112625, P2.1d)")
    whole = {**bump, "VERSION": f"{NEW}\n", gradle: bump[gradle].replace(f"versionCode = {int(code[1]) + 1}", f"versionCode = {number}")}
    check(felled(whole) == (CHAIN - OVER_A_BUMP if carried_too else CHAIN), f"the same number in a whole bump: {'a bump' if carried_too else 'all fall'}")
check(felled({**bump, "VERSION": f"{NEW}\n", gradle: real(gradle).replace(OLD, NEW)}) == CHAIN, "a bump that forgot the build number: all fall")
check(felled({"VERSION": PROGRAM + f"{OLD}\n"}) == CHAIN, "VERSION with another Git mode (6541112625, P2.1b): all fall")
check(felled({**bump, "VERSION": PROGRAM + f"{NEW}\n"}) == CHAIN, "and in a whole bump: all fall")
check(felled(bump) == CHAIN, "the same bump without VERSION itself: all fall")
check(felled({"VERSION": f"{NEW}\n"}) == CHAIN, "VERSION alone: all fall")
check(felled({**bump, "VERSION": "main\n"}) == CHAIN, "VERSION is no version: all fall")
check(felled({**bump, "VERSION": None}) == CHAIN, "VERSION is gone: all fall")
check(felled({**bump, "VERSION": f"{NEW}\u00a0\n"}) == CHAIN, "a whole bump, but VERSION has a space no version has: all fall")
for foreign in ("\u0669.8.7", "9.\u0668.7", "9.8.\u0667", "9.8.7\u00a0"):
    check(felled({**{name: text.replace(NEW, foreign) for name, text in bump.items()}, "VERSION": f"{foreign}\n"}) == CHAIN,
          f"the version {foreign!a}: all fall")
check(felled({"worker/app/main.py": real("worker/app/main.py").replace(f'VERSION = "{OLD}"\n', "")}) == CHAIN, "the worker's version line deleted: all fall")
check(felled(changed_line("worker/app/main.py", f'VERSION = "{OLD}"', 'VERSION = read()')) == CHAIN, "the worker's version worked out: all fall")
for name in SITES:
    forgot = {site: text for site, text in bump.items() if site != name}
    check(felled({**forgot, "VERSION": f"{NEW}\n"}) == CHAIN, f"a bump that forgot {name}: all fall")
for name in ("scripts/scheduler_pilot_wizard.py", "scripts/stage_a_scheduler_pilot_easy.py", "scripts/stage_a_one_click.py"):
    text, short = real(name), name.rsplit("/", 1)[1]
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
        ("a link instead of a program", LINK + text[:200].replace("\n", " ").replace("/", " ")),
    ):
        check(after != text and felled({name: after}) == CHAIN, f"{short}, {label}: all fall")
    half = {**bump, "VERSION": f"{NEW}\n", name: text.replace(branch, branch.replace(OLD, NEW), 1)}
    check(felled(half) == CHAIN, f"{short}, a bump that forgot some of its lines: all fall")
    check(felled({**bump, "VERSION": f"{NEW}\n", name: bump[name] + "# more\n"}) == CHAIN, f"{short}, a bump with one line more: all fall")
    # A wrong number of bindings on both sides: the loader is not what the rule was made for.
    for label, start in (("one too few", text.replace(version, "", 1)), ("one too many", text.replace(version, version * 2, 1))):
        check(felled({**bump, "VERSION": f"{NEW}\n", name: start.replace(OLD, NEW)}, {name: start}) == CHAIN,
              f"{short}, a bump of a loader that had {label}: all fall")
# The same text and target, but Git calls one a file and the other a link or a program.
wizard = "scripts/scheduler_pilot_wizard.py"
ask = P._git
mode_now = str(ask(ROOT, "ls-tree", "HEAD", "--", wizard))[:6]
for mode, label in (("120000 blob", "a link"), (f"{'100644' if mode_now == '100755' else '100755'} blob", "a file with another mode")):
    with patch.object(P, "_git", lambda root, *args: f"{mode} x\t{wizard}" if args[0] == "ls-tree" and args[1] == "HEAD" and args[-1] == wizard else ask(root, *args)):
        P._uden_version.cache_clear()
        head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, check=True, capture_output=True, text=True).stdout.strip()
        check(P._kun_versionsbogholderi(ROOT, wizard, head, "HEAD") is False, f"the wizard with the very same text as {label}: no bump")
    P._uden_version.cache_clear()
head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, check=True, capture_output=True, text=True).stdout.strip()
with patch.object(P, "_git", lambda root, *args: f"120000 blob x\t{wizard}" if args[0] == "ls-tree" and args[-1] == wizard else ask(root, *args)):
    P._uden_version.cache_clear()
    check(P._kun_versionsbogholderi(ROOT, wizard, head, "HEAD") is False, "a link on both sides: no bump")
P._uden_version.cache_clear()
check(P._kun_versionsbogholderi(ROOT, wizard, head, "HEAD") is True, "and unchanged in every way: nothing but bookkeeping")

# Follow the files from everywhere a person starts Stage A or one of the gates after it. No script, task file or folder that is
# used on the way may stand among what does not count, but for these, with the reason why.
JUDGE = "judge; asked again for each carried report, and counted for the receipts"
EXCUSED = {
    **{path: JUDGE for path in P._DOMMERNE},
    "scripts/agent4_a4_25f_physical_operator.ps1": "an Agent 4 step after the gates, which counts for none of them",
    "scripts/agent4_a4_25f_finalize_evidence.py": "an Agent 4 step after the gates, which counts for none of them",
    "tests/workflow_baseline_one_click.py": "an offline test the workflows gate names; it measures nothing",
    "tests/workflow_success_harness.py": "an offline test the workflows gate names; it measures nothing",
    "tests/workflow_runner_offline.py": "an offline test the workflows gate names; it measures nothing",
    ".github/workflows/ci.yml": "release_fingerprint.py uses its name as an example of a path",
    "tests/workflow_agent3_dormant.py": "named on the readiness page, which is written after the measuring",
}
STARTS = ["START_PROOF_CAMPAIGN.cmd", "START_STAGE_A_TEST.cmd", "START_STAGE_A_VOICE_TEST.cmd", "START_STAGE_A_PHONE_TEST.cmd",
          "START_REMAINING_PHYSICAL_TESTS.cmd", "START_SCHEDULER_PILOT.cmd", "RUN_STAGE_A_SCHEDULER_PILOT.cmd", "START_STAGE_A_SCHEDULER_TEST.cmd",
          "PREPARE_STAGE_A_SCHEDULER_READ.cmd", "RUN_STAGE_A_SCHEDULER_REVOCATION.cmd", "RUN_STAGE_A_SCHEDULER_CRASH_RECOVERY.cmd",
          "FINALIZE_STAGE_A_SCHEDULER_PILOT.cmd", "START_FORCED_RECOVERY.cmd", "START_AGENT3_MEMORY_BACKUP_PHYSICAL.cmd",
          "scripts/install-dev-apk.ps1"]  # and where the candidate's app comes from
KINDS = ("py", "ps1", "cmd", "json", "retained", "yml")
INDEX: dict[str, set[str]] = {}
for folder in ("*", "scripts/**/*", "eval/**/*", "tests/**/*", "tools/**/*", "deploy/**/*", ".github/**/*"):
    for found in ROOT.glob(folder):
        if found.is_file() and found.suffix[1:] in KINDS:
            INDEX.setdefault(found.name, set()).add(found.relative_to(ROOT).as_posix())
del INDEX["main.py"]  # the worker's and the backend's; the one in tests/ only shares the name


def named_in(path: str) -> set[str]:
    text = (ROOT / path).read_text(encoding="utf-8-sig")
    names = set(re.findall(rf"[\w.-]+\.(?:{'|'.join(KINDS)})\b", text))
    names |= {f"{name}.py" for name in re.findall(r"^\s*(?:from|import) (\w+)", text, re.M)}
    return {found for name in names for found in INDEX.get(name, ())}


print("\nnothing that is used to measure stands among what does not count:")
waiting, reached, used = list(STARTS), {}, set()
while waiting:
    path = waiting.pop()
    if path in EXCUSED:
        used.add(path)
    # A judge is excused, not what it uses. proof_scope.py only names what does not count.
    if path not in reached and EXCUSED.get(path, JUDGE) == JUDGE and path != "scripts/proof_scope.py":
        reached[path] = named_in(path) if not path.endswith(".yml") else set()  # the recipe itself, not CI's own files
        waiting += reached[path]
for must in ("scripts/proof_stage_a_current.py", "scripts/proof_scheduler_current.py", "scripts/remaining_physical_pilots.py",
             "scripts/stage-a-voice-test.ps1", "eval/voice_baseline_manifest.v1.json", "scripts/rag_benchmark.py",
             ".github/workflows/candidate-apk.yml", "scripts/workflow_runner.py", "scripts/proof_t023_current.py",
             "scripts/agent3_memory_protected_backup_physical.py"):
    check(must in reached, f"the test finds its way to {must}")
for proof in sorted(CHAIN):
    left = {path: sorted(by for by, names in reached.items() if path in names)[:3] for path in reached if path not in EXCUSED and P._uden_betydning(proof, path)}
    check(not left, f"{proof}: {len(reached)} files followed; used, but does not count: {left}")
idle = {path for path in EXCUSED if EXCUSED[path] != JUDGE} - used
check(not idle, f"every excuse is needed {sorted(idle)}")
# The desktop app is started through Gradle, which the walk above does not follow.
operator = real("scripts/agent3_termination_ui_physical_one_click.py")
check('ROOT / "desktop" / "gradlew.bat"' in operator and not P._uden_betydning("t023", "desktop/gradlew.bat"),
      "t023 starts the desktop app from this checkout, and it counts")

print(f"\n===== PROOF SCOPE FAIL-CLOSED: {passed} passed, {failed} failed =====")
raise SystemExit(1 if failed else 0)
