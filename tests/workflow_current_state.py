"""Contract test: CURRENT_STATE.md cannot go stale.

The doc it guards is generated from the code. This asserts the committed copy
still matches what the generator produces, so drift is a red build rather than
a wrong answer to whoever reads it next.

Why this exists at all (F-209): README promised "STATUS.md line 3 is always the
current one-liner". It required every session to remember. Line 3 spent 55
releases claiming version 1.58.2 while main was at 1.58.57, and nothing ever
said so. Conventions that depend on memory do not fail loudly -- they just
quietly stop being true.

Run: python3 tests/workflow_current_state.py
"""
from __future__ import annotations

import difflib
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

passed = failed = 0


def check(cond, msg):
    global passed, failed
    if cond:
        passed += 1
        print(f"  PASS: {msg}")
    else:
        failed += 1
        print(f"  FAIL: {msg}")


gen = ROOT / "scripts" / "current_state.py"
doc = ROOT / "CURRENT_STATE.md"

check(gen.exists(), "the generator exists")
check(doc.exists(), "CURRENT_STATE.md is committed")

r = subprocess.run([sys.executable, str(gen), "--check"], capture_output=True,
                   text=True, cwd=str(ROOT), timeout=120)
if r.returncode != 0:
    # Keep the generator as the single authority; expose its exact delta
    # instead of making CI's drift error an opaque regeneration instruction.
    sys.path.insert(0, str(ROOT / "scripts"))
    import current_state as _current_state
    expected = _current_state.render().splitlines(keepends=True)
    actual = doc.read_text(encoding="utf-8").splitlines(keepends=True)
    print("".join(difflib.unified_diff(
        actual, expected, fromfile="CURRENT_STATE.md",
        tofile="generated CURRENT_STATE.md", n=2,
    )), flush=True)

check(r.returncode == 0,
      "CURRENT_STATE.md matches the code"
      if r.returncode == 0
      else f"CURRENT_STATE.md HAS DRIFTED -- run: python3 scripts/current_state.py ({r.stdout.strip()})")

text = doc.read_text(encoding="utf-8")
version = (ROOT / "VERSION").read_text(encoding="utf-8").strip()
check(f"**Version:** {version}" in text, f"the doc names the real version ({version})")
check("GENERATED — do not edit" in text, "the doc says loudly that it is generated")

# The facts a reader most needs, straight from the canonical descriptor.
# list_documents is the private read: access read, impact read, data class private.
check(
    "| `tool:list_documents` | `kaliv-capability/v2` | read | read | private |" in text,
    "the capability table carries canonical id, schema, access, impact AND data class",
)
check("`KALIV_EGRESS_GATE`" in text and "`KALIV_TOOL_ISOLATION`" in text,
      "the dormant switches are listed with their real defaults")

# The detector must be able to fail, or it is decoration.
mutated = text.replace(f"**Version:** {version}", "**Version:** 9.9.9")
backup = text
try:
    doc.write_text(mutated, encoding="utf-8")
    r2 = subprocess.run([sys.executable, str(gen), "--check"], capture_output=True,
                        text=True, cwd=str(ROOT), timeout=120)
    check(r2.returncode != 0, "self-test: a doctored CURRENT_STATE.md IS detected as stale")
finally:
    doc.write_text(backup, encoding="utf-8")

# --- the page must measure the SYSTEM, not my search path (F-613) ----------
# The scan covered worker/**/*.py, so KALIV_SCHEDULER_API -- the Go switch that
# decides whether the schedule admin surface is reachable REMOTELY at all -- was
# absent from the page whose whole promise is that it cannot be wrong. Not a
# stale fact: a fact that was never in scope. Same shape as the entrypoint scan
# that walked only the folders I thought of, and as running the test suites I
# considered relevant instead of the glob.

check("KALIV_SCHEDULER_API" in text,
      "the Go backend's switches are on the page too -- the system is not one "
      "language, and a scan of one directory measures the scanner")

import sys as _sys  # noqa: E402
_sys.path.insert(0, str(ROOT / "scripts"))
import current_state as _CS  # noqa: E402

_names = {n for n, _ in _CS._switches()}
check("KALIV_SCHEDULER_API" in _names, "the generator finds it, not just the committed copy")
check("KALIV_AGENT3_ENABLED" in _names, "and it did not lose the Python ones on the way")
check("KALIV_AGENT3_TASK_UI" in _names,
      "mapping-injected operator switches are visible, not hidden behind env.get")
check("KALIV_AGENT3_PILOT_REPORT" in _names
      and "KALIV_AGENT3_PILOT_MAX_AGE_HOURS" in _names,
      "the configured pilot evidence inputs are visible in generated state")

# A switch that is read by a name for it (FLAG = "KALIV_X", getenv(FLAG) == "1") is no less a switch.
for _switch in ("KALIV_MEMORY4_WRITE_ENABLED", "KALIV_MEMORY4_CONTEXT_ENABLED", "KALIV_PERSONAL_MEMORY_API",
                "KALIV_CONVERSATIONS_API", "KALIV_COMPUTER_USE_SCREEN", "KALIV_CONSCIOUSNESS_CONTINUOUS_LOOP_ENABLED",
                # named in one file of a Go package and read in another; handed to a helper; written over two lines
                "KALIV_AGENT4_GRANT_ADMIN", "KALIV_HOME_ASSISTANT_ALLOW_INSECURE_HTTP", "KALIV_RIGGATE_ALLOW_INSECURE_HTTP",
                "KALIV_CONSCIOUSNESS_QUALIFICATION_EVIDENCE_ENABLED", "KALIV_CONSCIOUSNESS_EPISODE_REVIEW_RUNTIME_ENABLED"):
    check(dict(_CS._switches()).get(_switch) == "0", f"{_switch}, read by a name for it, is on the page, and off")
check(not _names & {"KALIV_MEDIA_JOB_DB", "KALIV_TOOL_ACTOR_SECRET", "KALIV_AGENT3_MEMORY_DB"},
      "and a path or a secret read that way is still not taken for a switch")

# What decides safety without being on or off is written by hand, so the code is asked whether it is so.
_sys.path.insert(0, str(ROOT / "worker"))
import os as _os  # noqa: E402
from unittest import mock as _mock  # noqa: E402
from app import ollama_egress_lock as _lock, tool_actor as _actor, tools as _tools  # noqa: E402
from app.agent3 import memory_protected_gateway as _gateway  # noqa: E402

_modes = {mode[0]: mode[1:] for mode in _CS._MODES}
check(all(f"| `{name}` |" in text for name in _modes) and not _names & set(_modes), "every mode is on the page, once")


def _closed(ask) -> bool:
    try:
        return ask() == "invalid"
    except Exception:
        return True


with _mock.patch.dict(_os.environ):
    for _name in _modes:
        _os.environ.pop(_name, None)
    check((_lock._mode_for(("absent", None)), _lock._mode_for(("installed", "x")), _lock._mode_for(("error", None))) == ("off", "required", "required")
          and "`off` or `required`" == _modes["KALIV_OLLAMA_EGRESS_LOCK"][1], "the egress lock with nothing set is what the machine's mark says")
    check(_actor.mode() == _gateway.memory_store_mode() == "legacy"
          and _modes["KALIV_TOOL_ACTOR_MODE"][1] == _modes["KALIV_AGENT3_MEMORY_STORE"][1] == "`legacy`", "the actor's and the memory's modes with nothing set are legacy")
    check(type(_tools._select_executor()).__name__ == "InProcessExecutor", "tools with nothing set run in the worker's own process")
    for _name in _modes:
        _os.environ[_name] = "nonsense"
    check(_closed(lambda: _lock._mode_for(("absent", None))) and _closed(_actor.mode) and _actor.bound() and _closed(_gateway.memory_store_mode),
          "and a value that nobody knows opens nothing")
    _os.environ.update({"KALIV_OLLAMA_EGRESS_LOCK": "off", "KALIV_TOOL_ISOLATION": "process"})
    check(_lock._mode_for(("installed", "x")) == "required", "off does not take away a lock that is on the machine")
    check(type(_tools._select_executor()).__name__ == "ProcessExecutor", "process is what takes tools out of it")
_go = (ROOT / "backend/internal/httpapi/conversations.go").read_text(encoding="utf-8")
check("if os.Getenv(conversationsScopeEnv) == conversationsScopeInstall {\n\t\treturn conversationsScopeInstall\n\t}\n\treturn conversationsScopeGrant" in _go,
      "conversations are for devices with the grant, but for the one exact value")

# Nothing that the code names may be missing without a trace, whatever way it is read.
import re as _re  # noqa: E402
_said = {n for folder, ending in (("worker/app", "*.py"), ("backend", "*.go")) for f in (ROOT / folder).rglob(ending) if not f.name.endswith("_test.go")
         for n in _re.findall(r'"((?:KALIV|MODELRIG)_[A-Z0-9_]+)"', f.read_text(encoding="utf-8"))}
check(len(_said) > 150 and not [n for n in _said if f"`{n}`" not in text], "every name in the code is on the page")
check("It does not know what any rig is set to" in text and "what a rig does today" not in text, "the page does not say what a rig is set to")

# Drive it: a Go switch that does not exist must not appear.
check("KALIV_NOT_A_REAL_SWITCH" not in _names,
      "self-test: the scanner reports what is in the code, not what it hopes")

# Settings are not switches. A key read from the environment is not a decision,
# and padding the table with them is how a table stops being read.
check("MODELRIG_ADMIN_KEY" not in _names,
      "a credential read from the Go environment is not listed as a switch")

# --- the authoritative page shows every v2 descriptor axis -----------------
# Static metadata now has one representation. The generated table must expose
# the same versioned axes consumed by the API and clients rather than rebuilding
# a second documentation-only Tool projection.

for _needle in (
    "| schema |",
    "| access |",
    "| impact |",
    "| data class |",
    "| isolated |",
    "| sched |",
    "| network |",
    "| stop |",
    "| replay |",
):
    check(_needle in text,
          f"the capability table has a {_needle.strip(' |')} column")

# The dangerous tools must be legible as dangerous FROM THIS PAGE, not just in
# code: delete_model destructive and unschedulable, pull_model cooperative.
import re as _re2  # noqa: E402
_row = {}
for _line in text.splitlines():
    _m = _re2.match(r"\| `(tool:[a-z_]+)` \|(.+)\|", _line)
    if _m:
        _row[_m.group(1)] = [c.strip() for c in _m.group(2).split("|")]

check("destructive" in _row.get("tool:delete_model", []),
      "delete_model reads as destructive on the page, not only in the registry")
check("cooperative" in _row.get("tool:pull_model", []),
      "pull_model's cancellation is visible")
# Columns after the capability id are: schema, access, impact, data class,
# isolated, sched, network, stop, replay.
check(_row.get("tool:delete_model", ["", "", "", "", "", "yes"])[5] == "no",
      "delete_model shows it cannot be scheduled")
check(_row.get("tool:note_append", ["yes"])[-1] == "no",
      "note_append shows re-running it is not free")

# --- the page must not claim physical proof it cannot see (F-813) -----------
# CURRENT_STATE used to say "Ægte DPAPI bevist på Windows-runner: ja" because a
# job name was in the workflow and a test file was on disk. That proves the test
# is DEFINED, not that it PASSED on this commit -- the same overclaim as a
# readiness page attesting to the door it read. The generator runs offline and
# cannot see CI status, so it must not assert the stronger claim.

check("bevist på Windows-runner** | ja" not in text
      and "DPAPI bevist på Windows-runner | ja" not in text,
      "the page no longer claims DPAPI is PROVEN from a job name and a filename")
check("kan ikke verificeres offline" in text,
      "and it says plainly that passed-on-this-commit needs CI status the "
      "offline generator cannot have")
# The weaker, true claim is still made, so we did not just delete the signal.
check("defineret og koblet i CI" in text,
      "the true, filesystem-checkable claim -- the test is defined and wired -- "
      "is still reported")

print(f"\n===== CURRENT STATE: {passed} passed, {failed} failed =====")
raise SystemExit(1 if failed else 0)
