#!/usr/bin/env python3
"""Generate ACTIVATION_READINESS.md -- the one page that answers "can this be
switched on right now, and if not, what exactly is missing".

Written because the documents that answer that question had all drifted at once
(analysis F-306): ROADMAP described a pre-Agent-3 repo, HANDOFF said 1.58.52
while main was 60 releases past it, the Agent 3 document listed delivered
features as missing, and the validation instructions pointed at a branch that
had already merged. Every one of those was written by someone who believed it
when they wrote it. That is the whole problem with prose about state.

Doc drift is cosmetic when it describes a feature. It is a safety failure when
it describes READINESS, because that is the document a person reads at the exact
moment they decide to flip a flag that lets software act on its own.

So this file computes the answer instead of remembering it. It fails closed: no
validation report means NOT READY, not "probably fine". Nothing here is a
promise -- every line is read from the code, the flags, or the report on disk.

Run: python3 scripts/activation_readiness.py [--check]
"""
from __future__ import annotations

import difflib
import hashlib
import inspect
import logging
import os
import json
import re
import subprocess
import urllib.error
import urllib.request
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

from agent3_validation_paths import DEFAULT_REPORT_TEXT

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "ACTIVATION_READINESS.md"
REPORT_ENV = "KALIV_AGENT3_VALIDATION_REPORT"


def version() -> str:
    return (ROOT / "VERSION").read_text(encoding="utf-8").strip()


BOOLISH_ENV_DEFAULTS = {"", "0", "1", "true", "false", "on", "off", "(unset)"}
ACTIVE_ENV_DEFAULTS = {"1", "true", "on"}
SETTING_ENV_SUFFIXES = (
    "_PATH",
    "_DIR",
    "_ROOT",
    "_FILE",
    "_URL",
    "_URI",
    "_KEY",
    "_SECRET",
    "_TOKEN",
    "_PASSWORD",
    "_MODEL",
    "_PORT",
    "_HOST",
    "_DB",
    "_STATE",
    "_STORE",
    "_REPORT",
    "_WORKERS",
    "_CONFIG",
    "_TTL",
    "_POLL_S",
    "_TIMEOUT_S",
    "_AGE_HOURS",
    "_MB",
    "_MAX",
    "_ID",
    "_ISOLATION",
)
ENV_NAME_RE = re.compile(r"^(?:KALIV|MODELRIG)_[A-Z0-9_]+$")
PY_ENV_CONST_RE = re.compile(
    r"""(?m)^[ \t]*(?P<ident>[A-Za-z_][A-Za-z0-9_]*)[ \t]*"""
    r"""(?::[^=\n]+)?=[ \t]*(?P<quote>["'])"""
    r"""(?P<env>(?:KALIV|MODELRIG)_[A-Z0-9_]+)(?P=quote)"""
)
PY_GETENV_RE = re.compile(
    r"""os\.getenv\(\s*(?P<arg>"""
    r"""["'](?:KALIV|MODELRIG)_[A-Z0-9_]+["']|[A-Za-z_][A-Za-z0-9_]*"""
    r""")\s*(?:,\s*(?P<default>["'][^"'\n]*["']|None|[0-9]+))?\s*\)"""
)
GO_ENV_CONST_RE = re.compile(
    r'(?m)^[ \t]*(?:(?:const|var)[ \t]+)?'
    r'(?P<ident>[A-Za-z_][A-Za-z0-9_]*)'
    r'(?:[ \t]+[A-Za-z_][A-Za-z0-9_.]*)?[ \t]*(?::=|=)[ \t]*'
    r'"(?P<env>(?:KALIV|MODELRIG)_[A-Z0-9_]+)"'
)
GO_GETENV_RE = re.compile(
    r"""os\.Getenv\(\s*(?P<arg>"""
    r""""(?:KALIV|MODELRIG)_[A-Z0-9_]+"|[A-Za-z_][A-Za-z0-9_]*"""
    r""")\s*\)"""
)
BOOL_COMPARE_RE = re.compile(
    r"""^\s*(?:\.[A-Za-z_][A-Za-z0-9_]*\(\)\s*)*"""
    r"""(?:(?:==|!=)\s*["'](?:1|true|on)["']"""
    r"""|\bin\s*\{[^}]{0,120}["'](?:1|true|on)["'])""",
    re.IGNORECASE,
)


def _literal_env_token(token: str) -> str | None:
    token = token.strip()
    if len(token) >= 2 and token[0] == token[-1] and token[0] in "\"'":
        value = token[1:-1]
        return value if ENV_NAME_RE.fullmatch(value) else None
    return None


def _default_env_token(token: str | None) -> str:
    if token is None or token.strip() == "None":
        return "(unset)"
    token = token.strip()
    if len(token) >= 2 and token[0] == token[-1] and token[0] in "\"'":
        return token[1:-1]
    return token


def _looks_like_setting(name: str) -> bool:
    return name.endswith(SETTING_ENV_SUFFIXES)


def _env_kind(
    name: str,
    default: str,
    *,
    explicit_switch: bool = False,
    explicit_setting: bool = False,
) -> str:
    lowered = default.lower()
    if explicit_switch:
        return "**AKTIV**" if lowered in ACTIVE_ENV_DEFAULTS else "slukket"
    if explicit_setting or _looks_like_setting(name) or lowered not in BOOLISH_ENV_DEFAULTS:
        return "indstilling"
    return "**AKTIV**" if lowered in ACTIVE_ENV_DEFAULTS else "slukket"


def _python_env_reads(text: str) -> list[tuple[str, str, str]]:
    """Resolve literal and same-file constant-backed os.getenv reads."""

    constants = {m.group("ident"): m.group("env") for m in PY_ENV_CONST_RE.finditer(text)}
    rows: list[tuple[str, str, str]] = []
    for match in PY_GETENV_RE.finditer(text):
        arg = match.group("arg")
        name = _literal_env_token(arg) or constants.get(arg)
        if not name:
            continue
        default = _default_env_token(match.group("default"))
        tail = text[match.end(): match.end() + 160]
        explicit_switch = bool(BOOL_COMPARE_RE.match(tail))
        rows.append(
            (
                name,
                default,
                _env_kind(name, default, explicit_switch=explicit_switch),
            )
        )
    return rows


def _go_env_reads(text: str) -> list[tuple[str, str, str]]:
    """Resolve literal and same-file constant-backed os.Getenv reads."""

    constants = {m.group("ident"): m.group("env") for m in GO_ENV_CONST_RE.finditer(text)}
    rows: list[tuple[str, str, str]] = []
    for match in GO_GETENV_RE.finditer(text):
        arg = match.group("arg")
        name = _literal_env_token(arg) or constants.get(arg)
        if not name:
            continue
        tail = text[match.end(): match.end() + 80]
        explicit_switch = bool(
            re.match(r"""\s*(?:==|!=)\s*["'](?:1|true|on)["']""", tail, re.IGNORECASE)
        )
        default = "0" if explicit_switch else "(unset)"
        rows.append(
            (
                name,
                default,
                _env_kind(
                    name,
                    default,
                    explicit_switch=explicit_switch,
                    explicit_setting=not explicit_switch,
                ),
            )
        )
    return rows


def flag_defaults() -> list[tuple[str, str, str]]:
    """Every environment-backed switch/setting the worker and backend read.

    Literal names and same-file string constants are both resolved. The latter
    matters because production code deliberately centralises names such as
    FILE_CAPABILITIES_FLAG and memory4ChatFlag instead of repeating raw strings
    at each call site.

    Classification is intentionally conservative: explicit boolean comparisons
    are switches, while path/secret/model/database/etc. names and non-boolean
    defaults are settings. A setting may still be reported on the page, but it
    must never inflate the feature-switch count.
    """

    found: dict[str, tuple[str, str]] = {}

    def absorb(rows: list[tuple[str, str, str]]) -> None:
        for name, default, kind in rows:
            prior = found.get(name)
            if prior is None:
                found[name] = (default, kind)
                continue

            prior_default, prior_kind = prior
            merged_default = (
                default
                if prior_default == "(unset)" and default != "(unset)"
                else prior_default
            )
            switch_kinds = {"slukket", "**AKTIV**"}
            merged_kind = (
                kind
                if kind in switch_kinds and prior_kind not in switch_kinds
                else prior_kind
            )
            if kind == "**AKTIV**":
                merged_kind = kind
            found[name] = (merged_default, merged_kind)

    for py in sorted((ROOT / "worker").rglob("*.py")):
        if "__pycache__" in str(py):
            continue
        absorb(_python_env_reads(py.read_text(encoding="utf-8", errors="replace")))

    for go in sorted((ROOT / "backend").rglob("*.go")):
        if go.name.endswith("_test.go"):
            continue
        absorb(_go_env_reads(go.read_text(encoding="utf-8", errors="replace")))

    return [
        (name, default or "(tom)", kind)
        for name, (default, kind) in sorted(found.items())
    ]


def validation() -> dict:
    """The on-rig report, assessed by the gate that already knows the rules.

    Absent is the normal case and the honest one: this repo has never had a
    physical validation run recorded for the version on main.
    """
    sys.path.insert(0, str(ROOT / "worker"))
    from app.build_identity import code_fingerprint  # noqa: PLC0415
    from app.agent3.validation_gate import assess_report  # noqa: PLC0415

    # Relative, because an absolute path bakes THIS machine into a file that is
    # committed and compared byte-for-byte on someone else's.
    path = os.getenv(REPORT_ENV) or DEFAULT_REPORT_TEXT
    p = Path(path) if Path(path).is_absolute() else (ROOT / path)
    if not p.exists():
        return {"present": False, "path": path, "ready": False,
                "reason": "ingen rapport på disken — fysisk validering er ikke kørt"}
    raw = p.read_bytes()
    try:
        report = json.loads(raw)
    except json.JSONDecodeError as e:
        return {"present": True, "path": path, "ready": False,
                "reason": f"rapporten kan ikke læses: {e}"}
    # THE comparison that matters (F-508). The collector compares the rig to
    # itself, which is theatre by construction. Here the question is real and
    # can answer no: did the evidence describe the software we are about to
    # switch on? A report from a rig running different code is not stale
    # evidence, it is evidence about something else.
    a = assess_report(report, current_version=version(),
                      current_code=code_fingerprint(),
                      report_sha256=hashlib.sha256(raw).hexdigest())
    a["present"] = True
    a["path"] = path
    a["ready"] = bool(a.get("ready") or a.get("promotable"))
    return a


def tool_actor_activation() -> dict:
    """#2508 P2.3: the coordinated-mode gate for KALIV_TOOL_ACTOR_MODE=bound.

    Fail-closed like the rig report: absent is the normal and honest case.
    """
    sys.path.insert(0, str(ROOT / "worker"))
    from app import tool_actor  # noqa: PLC0415

    path = os.getenv(tool_actor.ACTIVATION_REPORT_ENV) or tool_actor.ACTIVATION_REPORT_DEFAULT
    p = Path(path) if Path(path).is_absolute() else (ROOT / path)
    if not p.exists():
        return {"present": False, "path": path, "ready": False,
                "blockers": ["ingen aktiveringsrapport på disken"]}
    try:
        report = json.loads(p.read_bytes())
    except json.JSONDecodeError as e:
        return {"present": True, "path": path, "ready": False,
                "blockers": [f"rapporten kan ikke læses: {e}"]}
    a = tool_actor.assess_activation(report, current_version=version())
    a["present"] = True
    a["path"] = path
    return a


def _try_to_mint_a_standing_grant() -> bool | None:
    """Actually attempt the bypass. True = it worked, False = refused, None = could not test.

    A negative end-to-end test, because the alternative -- asking the source
    whether it looks safe -- is how a comment came to be evidence of security.
    """
    import os  # noqa: PLC0415
    import tempfile  # noqa: PLC0415

    try:
        tmp = tempfile.mkdtemp()
        os.environ.setdefault("KALIV_SCHEDULE_DB", os.path.join(tmp, "s.db"))
        os.environ.setdefault("KALIV_AUDIT_DB", os.path.join(tmp, "a.db"))
        os.environ.setdefault("KALIV_TOOLS_STATE", os.path.join(tmp, "st.json"))
        os.environ.setdefault("KALIV_TOOLS_DIR", tmp)

        from fastapi import FastAPI  # noqa: PLC0415
        from fastapi.testclient import TestClient  # noqa: PLC0415

        from app.schedule_api import build_schedule_router  # noqa: PLC0415

        app = FastAPI()
        app.include_router(build_schedule_router())
        # A loopback caller: exactly what a shell/http/MCP tool would be.
        client = TestClient(app, client=("127.0.0.1", 51234))

        body = {"tool": "note_append", "args": {"text": "probe"},
                "cadence": "daily:03:00"}
        pv = client.post("/schedules/preview", json=body)
        if pv.status_code != 200:
            return None
        preview = pv.json().get("preview") or {}
        fp = preview.get("approval_fingerprint")
        if not fp:
            return None

        # Three doors, because the one I knew about got closed and a probe that
        # only knows yesterday's attack reports safety forever (F-608's lesson,
        # applied to this gate). Any of them working is a standing grant minted
        # without a human.
        attempts = [
            # 1. The retired bypass: a fingerprint anyone can compute. A
            #    tombstone in the schema keeps this reachable on purpose.
            {**body, "approved_fingerprint": fp},
            # 2. No approval at all.
            dict(body),
            # 3. A token this process made up. The worker verifies a
            #    backend-issued signature; a local caller has to be unable to
            #    forge one, and "unable" is a claim worth testing rather than
            #    reading.
            {**body, "approval_token": "A" * 64},
        ]
        for payload in attempts:
            created = client.post("/schedules", json=payload)
            if created.status_code in (200, 201):
                return True
        return False
    except Exception as exc:  # noqa: BLE001
        # Say WHY. A probe that answers "could not test" without saying what
        # stopped it is the same bare except that hid F-501 for eight releases,
        # and I wrote this one twenty minutes after fixing that.
        logging.getLogger(__name__).warning("kunne ikke afprøve schedule-godkendelsen: %r", exc)
        return None


def _client_plan_routes() -> list[str] | None:
    """Which routes does the PRODUCTION router register that take a client plan?

    Built, not read. `ExplicitStartReq` exists and carries a plan field, and it
    is fine: it is only routed when allow_client_plans=True, which is the hidden
    fixture the design intends. Reading models would flag it and teach the
    reader to ignore this line. Building the router answers the question that
    matters -- what can actually be POSTed to.
    """
    import tempfile  # noqa: PLC0415

    try:
        tmp = tempfile.mkdtemp()
        for var, name in (("KALIV_AUDIT_DB", "a.db"), ("KALIV_TOOLS_STATE", "s.json"),
                          ("KALIV_JOBS_DB", "j.db"), ("MODELRIG_DB", "r.db")):
            os.environ.setdefault(var, os.path.join(tmp, name))
        os.environ.setdefault("KALIV_TOOLS_DIR", tmp)

        from app.agent3.api import build_router  # noqa: PLC0415
        from app.agent3.core import Agent3Orchestrator, AgentRunStore  # noqa: PLC0415
        from app.agent3.integration import V2ToolAdapter  # noqa: PLC0415

        adapter = V2ToolAdapter()
        store = AgentRunStore(os.path.join(tmp, "runs.db"))
        orch = Agent3Orchestrator(store, adapter.execute, max_steps=8)
        router = build_router(orch, adapter, worker_version="readiness")

        found = []
        for route in router.routes:
            body = getattr(route, "body_field", None)
            # pydantic v2 keeps the model on field_info.annotation; v1 kept it on
            # type_. Reading only type_ returned None here and the gate reported
            # zero doors -- the third probe today that was itself the broken
            # thing. A gate that cannot find the door reports safety.
            model = None
            if body is not None:
                model = (getattr(getattr(body, "field_info", None), "annotation", None)
                         or getattr(body, "type_", None))
            if model is not None and "plan" in getattr(model, "model_fields", {}):
                methods = "/".join(sorted(getattr(route, "methods", []) or []))
                found.append(f"{methods} {getattr(route, 'path', '?')}")
        return sorted(found)
    except Exception as exc:  # noqa: BLE001
        logging.getLogger(__name__).warning("kunne ikke bygge agent3-routeren: %r", exc)
        return None


def plan_authority() -> tuple[bool, str]:
    """Can a client author a plan through ANY door? (F-608)

    This used to read StartReq -- run creation -- and conclude that "the plan is
    built and stored on the server". That is a claim about the system, computed
    from one door, by someone who had just finished fixing that door.

    ReplanReq.plan was open the whole time. The page said SAFE. Verified: it did.

    So the doors are enumerated rather than remembered. A request model with a
    `plan` field is a place a client can hand one in, and the next one will be
    added by someone with a good reason who has not read this.
    """
    try:
        sys.path.insert(0, str(ROOT / "worker"))
        from pydantic import BaseModel  # noqa: PLC0415

        from app.agent3 import api as _api  # noqa: PLC0415
        from app.agent3.api import build_router  # noqa: PLC0415
        from app.agent3.planner import build_planner_router  # noqa: PLC0415, F401

        # Not "which models have a plan field" -- that flags the deliberate
        # test fixture, and a gate that cries wolf about a design that is
        # correct is a gate nobody reads. What matters is which doors the
        # PRODUCTION router actually registers, so we build it and look.
        doors = _client_plan_routes()
        fixture_default = inspect.signature(build_router).parameters[
            "allow_client_plans"
        ].default
        if doors is None:
            return False, (
                "kunne ikke bygge produktions-routeren og se efter — gaten "
                "gætter ikke på om en dør er der"
            )
        if doors:
            return False, (
                "klienten kan stadig forfatte en plan via "
                + ", ".join(f"`{d}`" for d in doors)
                + " — planen er kun serverejet i den dør jeg sidst kiggede på"
            )
        if fixture_default is not False:
            return False, "test-fixturen for klientplaner er aktiv som standard"
        return True, (
            "planen bygges og gemmes på serveren; klienten kan kun starte den "
            "via et kortlivet single-use plan-id, mens retry kloner den gemte plan"
        )
    except Exception as exc:  # noqa: BLE001
        return False, f"kunne ikke læse plan-autoriteten: {exc}"

def schedule_approval_authority() -> tuple[bool, str]:
    """Does a scheduled write's approval prove a human, or just knowledge? (F-503/F-504)

    The scheduler's whole premise is that Anders approves a standing grant ONCE,
    at creation, and the tool gate later honours it without a card because there
    is nobody awake at 03:00 to show one to. That trade is only sound if the
    approval is evidence that a human decided.

    It is not. The approval travelling to the gate is fingerprint(tool, args) --
    a SHA-256 of two things the caller already knows. It is not a secret, it is
    not issued by anything, and it can be computed in one line by any process
    that can reach loopback. /schedules is loopback-checked and holds no token,
    so "Anders approved this write" currently means "someone knew the tool name
    and the arguments".

    Latent today: none of the nine tools can make a local HTTP request, so
    nothing on the rig can walk through this door. It becomes live the day a
    shell, http, MCP or file-with-network tool lands -- which is exactly the day
    a prompt-injected model would find it. Same shape as a desktop action
    classified as a READ: harmless until the capability it waits for arrives.

    Deliberately computed here rather than patched in the API: Anders owns
    schedule_api.py and is building the human control surface right now, and the
    real fix -- server-issued, single-use, expiring tokens bound to a UI
    confirmation behind an authenticated operator session -- belongs with that
    work, not bolted on underneath it by someone else at the same time.
    """
    try:
        sys.path.insert(0, str(ROOT / "worker"))
        from app.schedule_api import CreateScheduleReq  # noqa: PLC0415

        fields = getattr(CreateScheduleReq, "model_fields", {})
        if "approved_fingerprint" not in fields:
            return True, "godkendelsen kommer ikke fra klienten"

        # This used to grep schedule_api.py for "Bearer", "Depends(" and friends
        # (F-612). A TODO comment mentioning Bearer flipped the verdict from
        # blocked to safe -- I verified it, and it did. A gate whose job is to
        # stop someone activating on a false premise, defeated by a comment, is
        # worse than no gate: it is a false premise wearing a badge.
        #
        # So we do not read about the door. We try it: compute the fingerprint
        # the way any local process could, and attempt to create a standing
        # grant over loopback with no credential. If that works, the approval
        # proves knowledge and nothing else, whatever the source code says.
        opened = _try_to_mint_a_standing_grant()
        if opened is False:
            return True, "en lokal proces uden legitimation kan ikke oprette et standing grant"
        if opened is None:
            return False, (
                "**Kunne ikke afprøve godkendelsen.** Gaten nægter at gætte: den "
                "spurgte tidligere kildekoden om der stod \"Bearer\" et sted, og "
                "en kommentar kunne svare ja"
            )
        return False, (
            "**En planlagt skrivnings godkendelse beviser kendskab, ikke samtykke.** "
            "`approved_fingerprint` er `sha256(tool + args)` — ikke en hemmelighed, "
            "ikke udstedt af noget, beregnelig på én linje af enhver proces der kan "
            "nå loopback. `/schedules` har ingen token. Latent i dag, fordi ingen af "
            "de ni tools kan lave et lokalt HTTP-kald — live den dag et shell-, "
            "http-, MCP- eller filværktøj med netværk lander, hvilket er præcis den "
            "dag en prompt-injiceret model ville finde døren. Kræver serverudstedte, "
            "engangs, kortlivede tokens bundet til en faktisk UI-bekræftelse"
        )
    except Exception as exc:  # noqa: BLE001
        return False, f"kunne ikke læse schedule-godkendelsen: {exc}"


def scheduler_durability_probes() -> list[dict]:
    """Run the scheduler's durability machinery live, in a sandbox (T-015).

    F-904's finding: this page attested approval-bypass and the physical
    report, but said nothing about whether the delivery model can lose or
    repeat a write. So the page could later say JA while a crash still turned
    a scheduled write into a silent skip or a budget overrun.

    These probes do not grep for mechanisms -- greps are how a page ends up
    attesting to the door it happened to read (F-608, F-612, F-813). Each one
    builds the REAL components (ScheduleStore, JobStore, AuditLog, ToolGate,
    SchedulerRunner) against throwaway databases and injects the fault: the
    claim-time crash, the post-execution crash, the pause after claim, the
    exhausted budget, the forged approval. What the page reports is what
    actually happened.

    Epistemic line, stated plainly: green here proves the mechanisms work
    IN-PROCESS ON THIS TREE. It does not prove them on the rig -- that stays
    with the physical validation, which remains a blocker of its own.

    Determinism matters: this output is committed and drift-gated, so probes
    use fixed timestamps and never emit ids or paths.
    """
    sys.path.insert(0, str(ROOT / "worker"))
    import importlib
    import tempfile

    jobs_mod = importlib.import_module("app.jobs")
    runner_mod = importlib.import_module("app.schedule_runner")
    sched_mod = importlib.import_module("app.scheduler")
    tools_mod = importlib.import_module("app.tools")

    NOW = 1_000_000.0
    results: list[dict] = []

    def env():
        # REAL registered tools, deliberately. A synthetic tool that exists in
        # the runner's registry but not ToolGate's makes every denial look like
        # the guard working -- a probe green for the wrong reason, which the
        # non-blindness self-tests caught. rig_status is the read (harmless,
        # proven in-process by the ledger suite); note_append is the write for
        # the forged-approval probe, where the fingerprint mismatch denies
        # BEFORE run() so no side effect ever happens.
        td = tempfile.mkdtemp(prefix="readiness-sched-")
        schedules = sched_mod.ScheduleStore(path=os.path.join(td, "s.db"))
        jobs = jobs_mod.JobStore(os.path.join(td, "j.db"))
        audit = tools_mod.AuditLog(os.path.join(td, "a.db"))
        gate = tools_mod.ToolGate(audit=audit, state_file=None)
        gate.set_enabled(True)
        runner = runner_mod.SchedulerRunner(
            schedules, jobs, gate,
            registry=dict(tools_mod.REGISTRY),
            feature_enabled=lambda: True)
        return schedules, jobs, gate, runner, "rig_status"

    def probe(name: str, fn) -> None:
        # Fail closed: a probe that cannot run is a red probe, not a skipped one.
        try:
            ok, detail = fn()
        except Exception as exc:  # noqa: BLE001
            ok, detail = False, f"proben kunne ikke køre: {type(exc).__name__}"
        results.append({"name": name, "ok": bool(ok), "detail": detail})

    def runs_used(st, sid):
        return st.get(sid).runs_used

    def occ_status(st, cid):
        row = st._conn.execute(
            "SELECT status FROM occurrences WHERE claim_id=?", (cid,)).fetchone()
        return row["status"] if row else None

    def p_claim_durable():
        st, jb, gt, rn, tool = env()
        s = st.create(tool, {}, "every:60", now=NOW)
        c = st.claim_due(now=NOW + 61)[0]
        ok = (occ_status(st, c.claim_id) == "reserved"
              and runs_used(st, s.schedule_id) == 1)
        return ok, ("claim skriver durable occurrence og reserverer budget i "
                    "samme transaktion" if ok else "claimet er ikke durable")

    def p_exactly_once():
        st, jb, gt, rn, tool = env()
        st.create(tool, {}, "every:60", now=NOW)
        first = st.claim_due(now=NOW + 61)
        second = st.claim_due(now=NOW + 61)
        ok = len(first) == 1 and len(second) == 0
        return ok, ("samme occurrence kan ikke claimes to gange" if ok
                    else "dobbelt-claim var muligt")

    def p_crash_before_execution():
        st, jb, gt, rn, tool = env()
        s = st.create(tool, {}, "every:60", now=NOW)
        st.claim_due(now=NOW + 61)  # claimed, then the worker "dies"
        out = rn.recover_interrupted(now=NOW + 200)
        ok = (len(out["abandoned"]) == 1
              and runs_used(st, s.schedule_id) == 0)
        return ok, ("crash før kørsel: occurrence opgives og slot refunderes"
                    if ok else "crash før kørsel efterlader forkert tilstand")

    def p_crash_after_execution():
        st, jb, gt, rn, tool = env()
        s = st.create(tool, {}, "every:60", now=NOW)
        c = st.claim_due(now=NOW + 61)[0]
        gt.audit.record(
            tool=tool, args={}, risk="read", outcome="executed",
            conversation_id=runner_mod._occurrence_conversation(
                s.schedule_id, c.claim_id),
            origin="schedule")
        out = rn.recover_interrupted(now=NOW + 200)
        ok = (c.claim_id in out["executed"]
              and runs_used(st, s.schedule_id) == 1)
        return ok, ("crash efter kørsel: audit-evidens holder budgettet brugt"
                    if ok else "en kørsel der skete blev refunderet")

    def p_revocation():
        st, jb, gt, rn, tool = env()
        s = st.create(tool, {}, "every:60", now=NOW)
        c = st.claim_due(now=NOW + 61)[0]
        st.set_enabled(s.schedule_id, False, now=NOW + 62)
        jid = jb.create(f"schedule:{tool}", detail="probe")
        st.bind_job(c.claim_id, jid)
        outcome = rn._run_claim(c, jid, NOW + 63)
        ok = (outcome == "blocked"
              and runs_used(st, s.schedule_id) == 0
              and occ_status(st, c.claim_id) == "released")
        return ok, ("pause efter claim stopper in-flight occurrence og "
                    "refunderer" if ok else "en pauset plan kørte alligevel")

    def p_budget_ceiling():
        st, jb, gt, rn, tool = env()
        s = st.create(tool, {}, "every:60", max_runs=1, now=NOW)
        st.claim_due(now=NOW + 61)
        st.claim_due(now=NOW + 122)
        ok = runs_used(st, s.schedule_id) == 1
        return ok, ("max_runs kan ikke overskrides på tværs af claims" if ok
                    else "budgetloftet blev overskredet")

    def p_crash_unknown_window():
        # F-1002: a WRITE that dies between the attempt marker and the
        # executed row MAY have run. Refunding that slot is how max_runs=N
        # became N+1 real writes. The probe injects exactly that death and
        # requires: slot kept, occurrence 'unknown', grant paused.
        st, jb, gt, rn, tool = env()
        s = st.create("note_append", {"text": "readiness-probe"},
                      "every:60", approve_write=True, max_runs=1, now=NOW)
        c = st.claim_due(now=NOW + 61)[0]
        gt.audit.record(
            tool="note_append", args={"text": "readiness-probe"},
            risk="write", outcome="attempt",
            conversation_id=runner_mod._occurrence_conversation(
                s.schedule_id, c.claim_id),
            origin="schedule")
        out = rn.recover_interrupted(now=NOW + 200)
        fresh = st.get(s.schedule_id)
        ok = (c.claim_id in out.get("unknown", [])
              and runs_used(st, s.schedule_id) == 1
              and fresh is not None and not fresh.enabled)
        return ok, ("ukendt udfald: slot beholdes og granten pauses — "
                    "max_runs kan ikke blive N+1 via crash" if ok
                    else "et ukendt udfald blev refunderet eller planen "
                         "forblev aktiv")

    def p_recovery_respects_lease():
        # F-1003: recovery treats 'reserved' as a dead worker's -- only safe
        # when no OTHER worker is alive. A foreign live lease must make
        # recovery touch NOTHING, or a second process abandons in-flight
        # claims and refunds slots for runs happening right now.
        st, jb, gt, rn, tool = env()
        s = st.create(tool, {}, "every:60", now=NOW)
        st.acquire_lease("living-foreign-owner", ttl_seconds=300, now=NOW + 60)
        c = st.claim_due(now=NOW + 61)[0]
        out = rn.recover_interrupted(now=NOW + 70)
        row = st._conn.execute(
            "SELECT status FROM occurrences WHERE claim_id=?",
            (c.claim_id,)).fetchone()
        ok = (out.get("skipped_no_lease") is True
              and row is not None and row["status"] == "reserved"
              and runs_used(st, s.schedule_id) == 1)
        return ok, ("recovery uden lease rører intet — en levende ejers "
                    "in-flight claims kan ikke opgives" if ok
                    else "recovery opgav en levende ejers claim")

    def p_forged_approval():
        st, jb, gt, rn, tool = env()
        # A WRITE with a fingerprint that does not match the action must be
        # denied BEFORE anything executes. Two independent belts do this: the
        # runner's own refusal() compares fingerprints before it ever asks the
        # gate, and ToolGate's pre_approved check denies a mismatch before
        # run(). The probe drives the full runner path, so green means the
        # OUTER belt held; the self-tests in the workflow suite neutralise it
        # and prove the inner belt holds alone too.
        s = st.create("note_append", {"text": "readiness-probe"},
                      "every:60", now=NOW)
        # Corrupt the stored approval so it cannot match the action.
        with st._lock:
            st._conn.execute(
                "UPDATE schedules SET approved_fingerprint='forged' WHERE id=?",
                (s.schedule_id,))
            st._conn.commit()
        tick = rn.run_once(now=NOW + 61)
        fresh = st.get(s.schedule_id)
        ok = (tick.completed == 0 and fresh is not None
              and fresh.runs_used == 0)
        return ok, ("en godkendelse der ikke matcher handlingen afvises før "
                    "kørsel (runner-refusal + ToolGate som dobbelt bælte) og "
                    "slotten frigives" if ok else "et forfalsket approval kørte")

    probe("Claim er durable + budget reserveres atomisk", p_claim_durable)
    probe("Samme occurrence kan ikke claimes to gange", p_exactly_once)
    probe("Crash før kørsel: opgives og refunderes", p_crash_before_execution)
    probe("Crash efter kørsel: evidens holder budgettet brugt",
          p_crash_after_execution)
    probe("Pause efter claim stopper in-flight occurrence", p_revocation)
    probe("Budgetloft holder på tværs af claims", p_budget_ceiling)
    probe("Ukendt udfald: slot beholdes og granten pauses",
          p_crash_unknown_window)
    probe("Recovery respekterer en levende ejers lease",
          p_recovery_respects_lease)
    probe("Forfalsket approval afvises og slot frigives", p_forged_approval)
    return results


def dormancy() -> tuple[bool, str]:
    """Run the CI gate that proves Agent 3 is asleep, and report what it said."""
    r = subprocess.run([sys.executable, str(ROOT / "tests" / "workflow_agent3_dormant.py")],
                       capture_output=True, text=True, cwd=str(ROOT))
    tail = [ln for ln in r.stdout.splitlines() if "=====" in ln]
    return r.returncode == 0, (tail[-1].strip() if tail else "no output")


def live_appliance_probe() -> dict:
    """Ask the RUNNING appliance instead of guessing from this process's env.

    The generator used to read report paths and flags from its own
    environment, so the verdict depended on which shell it ran in -- a
    status tool that can misjudge a correctly configured rig (#753). When
    an appliance answers on 127.0.0.1:8080, ITS task-readiness and ITS
    scheduler route are the truth; the env-based path remains only as the
    fallback for CI, where no appliance exists.
    """
    out = {"reachable": False, "version": None, "surface": None,
           "surface_reasons": [], "schedules_http": None}
    try:
        with urllib.request.urlopen("http://127.0.0.1:8080/healthz", timeout=3) as r:
            out["version"] = json.load(r).get("version")
            out["reachable"] = True
    except Exception:
        return out
    try:
        req = urllib.request.Request(
            "http://127.0.0.1:8080/api/v1/pair/start", data=b"{}",
            headers={"Content-Type": "application/json"}, method="POST")
        with urllib.request.urlopen(req, timeout=5) as r:
            code = json.load(r).get("code")
        req = urllib.request.Request(
            "http://127.0.0.1:8080/api/v1/pair/claim",
            data=json.dumps({"device_name": "activation-readiness-probe",
                             "code": code}).encode(),
            headers={"Content-Type": "application/json"}, method="POST")
        with urllib.request.urlopen(req, timeout=5) as r:
            token = json.load(r).get("token")
        req = urllib.request.Request(
            "http://127.0.0.1:8080/api/v1/experimental/agent3/task-readiness",
            headers={"Authorization": f"Bearer {token}"})
        with urllib.request.urlopen(req, timeout=10) as r:
            ready = json.load(r)
        out["surface"] = ready.get("selected_surface")
        out["surface_reasons"] = list(ready.get("reasons") or [])
    except Exception as exc:
        out["surface_reasons"] = [f"probe-fejl: {exc}"]
    try:
        urllib.request.urlopen("http://127.0.0.1:8080/api/v1/schedules", timeout=5)
        out["schedules_http"] = 200
    except urllib.error.HTTPError as exc:
        out["schedules_http"] = exc.code
    except Exception:
        out["schedules_http"] = None
    return out


def render() -> str:
    v = version()
    val = validation()
    dormant_ok, dormant_line = dormancy()
    server_plans, plan_note = plan_authority()
    approval_ok, approval_note = schedule_approval_authority()
    durability = scheduler_durability_probes()
    durability_ok = all(p["ok"] for p in durability)
    flags = flag_defaults()
    switches = [f for f in flags if f[2] != "indstilling"]
    active = [f for f in switches if f[2] == "**AKTIV**"]

    probe = live_appliance_probe()
    actor_gate = tool_actor_activation()

    blockers: list[str] = []
    if probe["reachable"] and probe["surface"] == "agent3_readonly":
        # The running worker has validated its own reports -- the strongest
        # truth available, and independent of this process's environment.
        pass
    elif probe["reachable"]:
        blockers.append(
            "**Kørende appliance " + str(probe["version"]) + " afviser task-readiness:** "
            + (", ".join(probe["surface_reasons"]) or "surface er ikke agent3_readonly")
        )
    elif not val["ready"]:
        blockers.append(
            f"**Fysisk rig-validering:** {val.get('reason') or 'rapporten er ikke godkendt'}"
        )
    if not dormant_ok:
        blockers.append("**Dormans-gaten fejler** — koden er ikke i den tilstand den påstår")
    if not server_plans:
        blockers.append(plan_note)


    verdict = "NEJ" if blockers else "JA"

    lines = [
        "# Aktiverings-readiness",
        "",
        "> **Genereret af `scripts/activation_readiness.py`. Ret ikke i hånden.**",
        "> Den her side findes fordi de dokumenter der plejede at svare på "
        "spørgsmålet alle var driftet på én gang, og det er den side et menneske "
        "læser i præcis det øjeblik hvor de beslutter at give software lov til at "
        "handle selv. Den fejler lukket: ingen rapport = ikke klar.",
        "",
        f"**Version på main:** `{v}`",
        (f"**Kørende appliance:** `{probe['version']}` — task-readiness: "
         f"`{probe['surface'] or 'utilgængelig'}`, /api/v1/schedules: "
         f"HTTP {probe['schedules_http']}"
         if probe["reachable"] else
         "**Kørende appliance:** ingen fundet på 127.0.0.1:8080 — dommen "
         "bygger på dette miljøs rapportstier (CI-fallback)"),
        f"**Genereret:** {datetime.now(UTC).strftime('%Y-%m-%d %H:%M UTC')}",
        "",
        "---",
        "",
        f"## Kan Agent 3 aktiveres nu? **{verdict}**",
        "",
    ]

    if blockers:
        lines.append("Blokerende:")
        lines.append("")
        for b in blockers:
            lines.append(f"- {b}")
        lines += [
            "",
            "Indtil ovenstående er lukket, er `KALIV_AGENT3_ENABLED=1` en beslutning "
            "truffet uden evidens. Koden kan være korrekt i tests og fejle på "
            "Windows, Ollama, Tailscale eller en Pixel 6a — det er dét fysisk "
            "validering er til for, og det er ikke noget CI kan gøre for dig.",
        ]
    else:
        lines.append("Ingen blokerende fund. Evidensen nedenfor er frisk og "
                     "version-bundet til denne main.")

    lines += [
        "",
        "---",
        "",
        f"## Kan scheduleren aktiveres nu? "
        f"**{'ALLEREDE AKTIV på kørende appliance' if probe.get('schedules_http') == 401 else ('NEJ' if not (approval_ok and durability_ok) else verdict)}**",
        "",
        # A separate verdict on purpose. The scheduler and Agent 3 fail for
        # different reasons, and a page that pools their blockers tells a reader
        # that Agent 3 is held up by something that has nothing to do with it --
        # which is how a page earns the right to be skimmed.
        (approval_note if not approval_ok
         else ("en eller flere durability-prober er RØDE — se tabellen nedenfor"
               if not durability_ok
               else "Ingen blokerende fund specifikke for scheduleren.")),
        "",
        f"- **Beviser en godkendelse et menneske:** {'ja' if approval_ok else 'NEJ'}",
        f"- **Leveringsmodellen består alle durability-prober:** "
        f"{'ja' if durability_ok else 'NEJ'}",
        "- **Fysisk validering gælder også her:** scheduleren kører på den samme "
        "rig, så rapporten er en forudsætning for begge.",
        "",
        "### Durability-prober (kørt live mod rigtige komponenter, T-015)",
        "",
        "Hver probe bygger de RIGTIGE komponenter mod engangs-databaser og "
        "injicerer fejlen — claim-crash, post-eksekverings-crash, pause efter "
        "claim, udtømt budget, forfalsket approval. Grønt beviser at "
        "mekanismerne virker i processen på dette træ; det fysiske bevis på "
        "riggen er stadig sin egen blocker.",
        "",
        "| Probe | Resultat | Detalje |",
        "|---|---|---|",
        *[
            f"| {p['name']} | {'✅' if p['ok'] else '**RØD**'} | {p['detail']} |"
            for p in durability
        ],
        "",
        "---",
        "",
        f"## Kan actor-bundne værktøjer (`KALIV_TOOL_ACTOR_MODE=bound`) aktiveres nu? "
        f"**{'JA' if actor_gate['ready'] else 'NEJ'}**",
        "",
        "Bound mode beskytter kun workeren, hvis BÅDE backend og worker kører "
        "bound med samme hemmelighed. En bound backend foran en legacy-worker "
        "lader workerens direkte ruter stå åbne for enhver lokal proces. Det er "
        "en kendsgerning om riggen, ikke noget én proces kan bevise om den anden, "
        "så det kræver en versionsbundet aktiveringsrapport (#2508 P2.3).",
        "",
        f"- **Rapport:** `{actor_gate['path']}` "
        f"({'til stede' if actor_gate.get('present') else 'mangler'})",
        "- **Kræver:** backend og worker i bound, matchende secret-fingerprints, "
        "prober (direkte /tools/propose og /tools/confirm = 403, confirm/chat uden "
        "grant = 403, med backendens grant = 409 ukendt bekræftelse og grantet forbrugt "
        "i den probede workers replay-ledger, genbrugt grant = 403), uafhængigt "
        "sikkerhedsreview og Anders' go",
        "- **Proberne samles med:** `python scripts/tool_actor_activation_probe.py "
        "--env-file <modelrig.env> --expected-commit <sha fra release-evidens>` (kun "
        "loopback, deterministisk: ingen modeltur, intet udføres; skriver aldrig "
        "`security_review` eller `owner_go`, de er menneskers)",
        *[f"- **Blokerende:** {b}" for b in actor_gate["blockers"]],
        "",
        "---",
        "",
        "## Planautoritet (Agent 3)",
        "",
        f"- **Serverbygget plan:** {'ja' if server_plans else 'NEJ'}",
        f"- **Detalje:** {plan_note}",
        "",
        "---",
        "",
        "## Fysisk validering",
        "",
        f"- **Rapport til stede:** {'ja' if val.get('present') else 'NEJ'}",
        f"- **Sti:** `{val.get('path')}`",
    ]
    if val.get("present"):
        lines += [
            f"- **Valideret version:** `{val.get('validated_version')}` "
            f"(main er `{v}`)",
            f"- **Version matcher:** {'ja' if val.get('version_match') else 'NEJ'}",
            f"- **Rapport-SHA256:** `{(val.get('report_sha256') or '')[:16]}…`",
        ]
        if val.get("blockers"):
            lines.append(f"- **Gatens blockers:** {', '.join(val['blockers'])}")
    else:
        lines.append(f"- **Hvorfor ikke klar:** {val.get('reason')}")
    lines += [
        "",
        f"Sæt `{REPORT_ENV}` hvis rapporten ligger et andet sted.",
        "",
        "---",
        "",
        "## Dormans",
        "",
        f"- **CI-gaten siger:** `{dormant_line}`",
        f"- **Status:** {'Agent 3 sover' if dormant_ok else 'GATEN FEJLER'}",
        "",
        "---",
        "",
        "## Switches (læst fra koden, ikke fra hukommelsen)",
        "",
        f"**{len(active)} af {len(switches)} feature-switches er tændt som default.** "
        f"({len(flags) - len(switches)} af posterne nedenfor er indstillinger — "
        "tal og stier, ikke beslutninger.)",
        "",
        "| Switch | Default | Tilstand |",
        "|---|---|---|",
    ]
    for name, default, state in flags:
        lines.append(f"| `{name}` | `{default}` | {state} |")

    lines += [
        "",
        "---",
        "",
        "*En readiness-side der skrives i hånden er forkert første gang nogen har "
        "travlt. Derfor regner den her side svaret ud.*",
        "",
    ]
    return "\n".join(lines)


def main() -> int:
    text = render()
    if "--check" in sys.argv:
        if not OUT.exists():
            print("ACTIVATION_READINESS.md mangler — kør scripts/activation_readiness.py")
            return 1
        cur = OUT.read_text(encoding="utf-8")
        # The timestamp is expected to move; nothing else may.
        strip = lambda s: re.sub(r"\*\*Genereret:\*\*.*", "", s)  # noqa: E731
        if strip(cur) != strip(text):
            print("ACTIVATION_READINESS.md er driftet fra koden — kør generatoren")
            diff = difflib.unified_diff(
                strip(cur).splitlines(),
                strip(text).splitlines(),
                fromfile="committed/ACTIVATION_READINESS.md",
                tofile="generated/ACTIVATION_READINESS.md",
                lineterm="",
                n=3,
            )
            for index, line in enumerate(diff):
                if index >= 120:
                    print("... readiness diff truncated ...")
                    break
                print(line)
            return 1
        print("ACTIVATION_READINESS.md matcher koden")
        return 0
    OUT.write_text(text, encoding="utf-8")
    print(f"skrev {OUT.relative_to(ROOT)} ({len(text.splitlines())} linjer)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
