#!/usr/bin/env python3
"""ADR-SYS-006: a go given before green lands only when all six conditions hold.

scripts/landing_go.py tells a lead whether a landing go that Anders gave
before the run was green may be used now. A wrong LAND merges something
nobody looked at, so every condition is driven here against a fake GitHub:

1. LAND needs all six: the head is the commit of the go, the go is on record,
   unstopped and at most 24 hours old, the newest verdict on that commit is
   ACCEPT, every check is green and Stage B ran, the pull request merges
   cleanly and contains main, and no freeze or stand-still is in force.
2. What can never come back for this commit is VOID; what is only missing so
   far is WAIT. VOID wins over WAIT.
3. Lines written by another account than the repository owner's count for
   nothing, in either direction.
4. Only the newest run of each workflow on the commit is judged.
5. When GitHub gives no usable answer there is no verdict at all.
6. The tool only reads.
7. A go is given on one review and names it and the fingerprint of its text
   (D4): a go on another review than the one that holds the verdict, on a
   text that has been edited since, in a comment that was edited, or not
   later than the review it names, is VOID. A later comment that was edited
   counts as a stop.
8. A verdict is the review's only verdict line and its last line; a newer
   review without one, also one with no text of its own, stops everything
   until it is read.
9. The second question (D13): a draft may be made ready only on READY, which
   needs the go, the accepting review, the run of the push with no check and
   no commit status red, a clean merge with main's tip in it, no stand-still,
   and a draft.
10. The go line is put together by the tool and only printed.

Run: python3 tests/workflow_landing_go.py
"""
from __future__ import annotations

import contextlib
import io
import json
import os
import re
import socket
import subprocess
import sys
import threading
import urllib.parse
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.dont_write_bytecode = True
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "tests"))
import landing_go as landing  # noqa: E402
from support.source_code import code_of  # noqa: E402

passed = failed = 0


def check(ok: bool, label: str) -> None:
    global passed, failed
    if ok:
        passed += 1
    else:
        failed += 1
        print(f"FAIL: {label}")


SHA = "a" * 40
OTHER = "b" * 40
TIP = "c" * 40
PR = 2700
NOW = datetime(2026, 12, 28, 2, 0, 0, tzinfo=timezone.utc)
REQUIRED = ["test / test", "exact-head-core", "android-compile", "legacy-merge-tree-equivalence"]
SHARDS = [f"stage-b-slices / stage-b-{name}" for name in ("midchain-1", "midchain-2", "midchain-2b", "midchain-3", "downstream-1", "downstream-2", "downstream-3", "downstream-4")]
SLICES = ["stage-b-slices / stage-b-admission", *SHARDS]
ACTIONS = 15368      # the GitHub Actions app, as branch protection names it
SCANNING = 57789     # another app that reports check-runs
QUALIFICATION = ".github/workflows/exact-head-qualification.yml"
ACCEPTED = f"## ACCEPT (content)\n\nLANDING-VERDICT ACCEPT {SHA}\n"   # what review 21 says in the world below
H21 = landing.body_hash(ACCEPTED)                                       # and its fingerprint, which the go carries


def at(hours: float) -> str:
    return (NOW - timedelta(hours=hours)).isoformat().replace("+00:00", "Z")


def run(name: str, suite: int, conclusion: str | None = "success", status: str = "completed", app: int = ACTIONS) -> dict:
    return {"name": name, "status": status, "conclusion": conclusion, "check_suite": {"id": suite}, "app": {"id": app}}


def workflow(run_id: int, workflow_id: int, suite: int, hours: float, *, path: str, conclusion: str | None = "success", status: str = "completed") -> dict:
    return {"id": run_id, "workflow_id": workflow_id, "check_suite_id": suite, "status": status, "conclusion": conclusion,
            "run_started_at": at(hours), "path": path, "name": path.rsplit("/", 1)[-1][: -len(".yml")]}


def world() -> dict:
    """A pull request for which every condition holds."""
    return {
        "pull": {"state": "open", "merged": False, "draft": False, "mergeable": True,
                 "base": {"ref": "main"}, "head": {"sha": SHA}},
        "comments": [
            {"id": 10, "author_association": "OWNER", "created_at": at(3), "updated_at": at(3), "body": "Ready for review."},
            {"id": 11, "author_association": "OWNER", "created_at": at(2), "updated_at": at(2),
             "body": f"Anders, 27/12 kl. 23:58.\n\nLANDING-GO {SHA} review 21 {H21}\n"},
        ],
        "reviews": [
            {"id": 21, "author_association": "OWNER", "commit_id": SHA, "state": "COMMENTED", "submitted_at": at(30),
             "body": ACCEPTED},
        ],
        "branch": {"commit": {"sha": TIP}, "protection": {"required_status_checks": {
            "contexts": list(REQUIRED), "checks": [{"context": name, "app_id": ACTIONS} for name in REQUIRED]}}},
        "check_runs": (
            [run(name, 100) for name in ("exact-head-core", "legacy-merge-tree-equivalence", "stage-b-verdict", *SLICES)]
            + [run("test / test", 101), run("android-compile", 101), run("test / stage-b-slices", 101, "skipped")]
            + [run("freeze-guard", 102), run("CodeQL", 900, app=SCANNING)]
        ),
        "workflow_runs": [
            workflow(1, 1, 100, 4, path=QUALIFICATION),
            workflow(2, 2, 101, 4, path=".github/workflows/ci.yml"),
            workflow(3, 3, 102, 4, path=".github/workflows/freeze-guard.yml"),
        ],
        "status": {"state": "pending", "total_count": 0},
        "compare": {"behind_by": 0},
        "issue": {"labels": []},
    }


class FakeGitHub:
    """Answers the tool's reads from one world; remembers every path asked for."""

    def __init__(self, state: dict, endless: bool = False) -> None:
        self.state, self.endless, self.seen = state, endless, []

    def _page(self, items, query: dict):
        if not isinstance(items, list):
            return items
        if self.endless:
            return (items * 100)[:100]
        page = int(query.get("page", ["1"])[0])
        return items[(page - 1) * 100: page * 100]

    def __call__(self, url: str):
        split = urllib.parse.urlsplit(url)
        query = urllib.parse.parse_qs(split.query)
        path = split.path.replace("/repos/Ternedal/ModelRig", "")
        self.seen.append(path)
        s = self.state
        if path == f"/pulls/{PR}":
            return s["pull"]
        if path == f"/issues/{PR}/comments":
            return self._page(s["comments"], query)
        if path == f"/pulls/{PR}/reviews":
            return self._page(s["reviews"], query)
        if path == "/branches/main":
            return s["branch"]
        if path == f"/commits/{SHA}/check-runs":
            if s["check_runs"] == "bare":
                return [run("exact-head-core", 100)]
            return {"check_runs": self._page(s["check_runs"], query)} if query.get("filter") == ["latest"] else {}
        if path == "/actions/runs":
            return {"workflow_runs": self._page(s["workflow_runs"], query)} if query.get("head_sha") == [SHA] else {}
        if path == f"/commits/{SHA}/status":
            return s["status"]
        if path == f"/compare/{TIP}...{SHA}":
            return s["compare"]
        if path == f"/issues/{landing.COORDINATION_ISSUE}":
            return s["issue"]
        if path.startswith("/check-runs/") and path.endswith("/annotations"):
            return self._page(s.get("annotations", {}).get(path.split("/")[2], []), query)
        raise landing.GitHubError(f"unexpected read: {path}")


def judge(change=None, *, no_standstill: bool = True, now: datetime = NOW, endless: bool = False):
    state = world()
    if change:
        change(state)
    try:
        return landing.check(PR, SHA, no_standstill=no_standstill, fetch=FakeGitHub(state, endless), now=now)
    except landing.GitHubError as exc:
        return {"verdict": "ERROR", "error": str(exc), "conditions": []}


def state_of(report: dict, number: int) -> str:
    for condition in report["conditions"]:
        if condition["condition"].startswith(f"{number} "):
            return condition["state"]
    return "-"


def expect(label: str, change, verdict: str, number: int | None = None, state: str | None = None, **kwargs) -> dict:
    report = judge(change, **kwargs)
    ok = report["verdict"] == verdict
    if number is not None:
        ok = ok and state_of(report, number) == (state or verdict)
        # the change must touch that one condition and leave the others as they were
        ok = ok and all(c["state"] == landing.OK for c in report["conditions"] if not c["condition"].startswith(f"{number} "))
    check(ok, f"{label}: {report['verdict']} {[c['state'] for c in report['conditions']]} {report.get('error', '')}")
    return report


def edit(key: str, **changes):
    return lambda s: s[key].update(changes)


def comment(hours: float, body: str, owner: bool = True, comment_id: int = 99, edited: float | None = None) -> dict:
    """A comment written that many hours ago; ``edited`` is how many hours ago its text was changed, if it was."""
    return {"id": comment_id, "author_association": "OWNER" if owner else "CONTRIBUTOR", "created_at": at(hours),
            "updated_at": at(hours if edited is None else edited), "body": body}


def says(body: str, hours: float = 30):
    """Review 21 says this, and the go was given on exactly this text."""
    def change(s: dict) -> None:
        s["reviews"][0] = review(hours, body, review_id=21)
        s["comments"][1] = comment(2, f"LANDING-GO {SHA} review 21 {landing.body_hash(body)}", comment_id=11)
    return change


def review(hours: float, body: str, *, commit: str = SHA, owner: bool = True, state: str = "COMMENTED", review_id: int = 98) -> dict:
    return {"id": review_id, "author_association": "OWNER" if owner else "NONE", "commit_id": commit, "state": state,
            "submitted_at": at(hours), "body": body}


# --- 1. everything holds ------------------------------------------------------------------
report = judge()
check(report["verdict"] == landing.LAND and [c["state"] for c in report["conditions"]] == [landing.OK] * 6,
      f"every condition holds: LAND with six ok ({report})")
check([c["condition"] for c in report["conditions"]] == ["1 head", "2 go", "3 verdict", "4 checks", "5 mergeable", "6 standstill"],
      "the report lists the six conditions of D3 in order")
check(report["go_comment_id"] == 11 and report["review_id"] == 21 and report["review_verdict"] == "ACCEPT"
      and report["verdict_at"].startswith("2026-12-26T20:00") and report["question"] == "land",
      "the report names the go comment and the accepting review")
check(report["checks"] == {"success": 16, "skipped": 1, "failed": 0, "pending": 0} and report["stage_b_jobs"] == 9
      and report["required_contexts"] == 4, f"the report counts the checks it judged ({report.get('checks')})")
check(report["sha"] == SHA and report["base_tip"] == TIP and report["pull_request"] == PR and report["tool_merged"] is False
      and report["schema"] == "kaliv-landing-go/v1", "the report is bound to the commit, main's tip and the pull request")
text = landing.render(report)
check(text.startswith(f"LAND  pull request #{PR}  {SHA}") and "This tool does not merge." in text, "LAND is rendered with the commit and the reminder")
check(landing.EXIT == {"LAND": 0, "READY": 0, "WAIT": 10, "VOID": 20}, "exit codes: 0 LAND or READY, 10 WAIT, 20 VOID")
check(report["go_review_id"] == 21 and report["tool_made_ready"] is False, "the report names the review the go was given on, and says the tool made nothing ready")
check(report["go_review_sha256"] == H21 and report["review_sha256"] == H21, "the report gives the fingerprint the go carries and the fingerprint of the review as it reads now")

# --- 2. condition 1: the head --------------------------------------------------------------
expect("head moved", lambda s: s["pull"]["head"].update(sha=OTHER), landing.VOID, 1)
expect("pull request closed", edit("pull", state="closed"), landing.VOID, 1)
expect("pull request merged", edit("pull", merged=True), landing.VOID, 1)

# --- 3. condition 2: the go ----------------------------------------------------------------
report = expect("no go at all", lambda s: s["comments"].pop(), landing.VOID, 2)
check(report["conditions"][1]["detail"] == "no LANDING-GO for this commit from the owner's account on the pull request"
      and report["go_comment_id"] is None and report["go_at"] is None and report["go_review_id"] is None, "no go is reported as no go")
expect("a go for another commit", lambda s: s["comments"].__setitem__(1, comment(2, f"LANDING-GO {OTHER} review 21 {H21}")), landing.VOID, 2)
expect("a go from another account", lambda s: s["comments"].__setitem__(1, comment(2, f"LANDING-GO {SHA} review 21 {H21}", owner=False)), landing.VOID, 2)
expect("a go inside a sentence", lambda s: s["comments"].__setitem__(1, comment(2, f"I think LANDING-GO {SHA} review 21 {H21} is near")), landing.VOID, 2)
expect("a go with a short commit id", lambda s: s["comments"].__setitem__(1, comment(2, f"LANDING-GO {SHA[:12]} review 21 {H21}")), landing.VOID, 2)
expect("a go with an upper-case commit id", lambda s: s["comments"].__setitem__(1, comment(2, f"LANDING-GO {SHA.upper()} review 21 {H21}")), landing.VOID, 2)
expect("a go without a review (the form before D4 was changed)", lambda s: s["comments"].__setitem__(1, comment(2, f"LANDING-GO {SHA}")), landing.VOID, 2)
expect("a go that names no number", lambda s: s["comments"].__setitem__(1, comment(2, f"LANDING-GO {SHA} review abc {H21}")), landing.VOID, 2)
expect("a go that names review 0", lambda s: s["comments"].__setitem__(1, comment(2, f"LANDING-GO {SHA} review 0 {H21}")), landing.VOID, 2)
expect("a go with more on its line", lambda s: s["comments"].__setitem__(1, comment(2, f"LANDING-GO {SHA} review 21 {H21} and 22")), landing.VOID, 2)
report = expect("a go that names another review than the one that accepts", lambda s: s["comments"].__setitem__(1, comment(2, f"LANDING-GO {SHA} review 22 {H21}")), landing.VOID, 2)
check("the go was given on review 22; the verdict on this commit is now in review 21" in str(report["conditions"]), "the report says which review the go names and which one holds the verdict")
report = expect("one comment that names two reviews for the commit", lambda s: s["comments"].__setitem__(1, comment(2, f"LANDING-GO {SHA} review 22 {H21}\nLANDING-GO {SHA} review 21 {H21}")), landing.VOID, 2)
check("names more than one review" in str(report["conditions"]) and report["go_review_id"] is None, "a go that names two reviews says so and names none")
expect("two reviews in one comment, the accepting one first", lambda s: s["comments"].__setitem__(1, comment(2, f"LANDING-GO {SHA} review 21 {H21}\nLANDING-GO {SHA} review 22 {H21}")), landing.VOID, 2)
expect("a newer comment that names two reviews ends the go before it", lambda s: s["comments"].append(comment(1, f"LANDING-GO {SHA} review 21 {H21}\nLANDING-GO {SHA} review 22 {H21}")), landing.VOID, 2)
expect("the same review named twice in one comment", lambda s: s["comments"].__setitem__(1, comment(2, f"LANDING-GO {SHA} review 21 {H21}\nLANDING-GO {SHA} review 21 {H21}")), landing.LAND)
expect("a go for another commit beside the go for this one", lambda s: s["comments"].__setitem__(1, comment(2, f"LANDING-GO {OTHER} review 22 {H21}\nLANDING-GO {SHA} review 21 {H21}")), landing.LAND)
report = expect("a go older than the review it names", lambda s: s["reviews"][0].update(submitted_at=at(1)), landing.VOID, 2)
check("is not later than review 21" in str(report["conditions"]), "the report says that the go did not come after the review it names")
expect("a go one second older than the review it names", lambda s: s["reviews"][0].update(submitted_at=at(2 - 1 / 3600)), landing.VOID, 2)
report = expect("a go given in the same second as the review it names", lambda s: s["reviews"][0].update(submitted_at=at(2)), landing.VOID, 2)
check("is not later than review 21" in str(report["conditions"]), "the same second is not proof that the go came after the review")
expect("a go one second later than the review it names", lambda s: s["reviews"][0].update(submitted_at=at(2 + 1 / 3600)), landing.LAND)
# the fingerprint: the go names the text it was given on
check(len(H21) == 64 and landing.body_hash(ACCEPTED) == H21 and landing.body_hash(ACCEPTED + " ") != H21 and landing.body_hash(None) == landing.body_hash(""),
      "the fingerprint of a review is sha256 of its text, and a review without a text has the fingerprint of an empty one")
expect("a go without the fingerprint (the form of the round before)", lambda s: s["comments"].__setitem__(1, comment(2, f"LANDING-GO {SHA} review 21")), landing.VOID, 2)
expect("a go with a short fingerprint", lambda s: s["comments"].__setitem__(1, comment(2, f"LANDING-GO {SHA} review 21 {H21[:40]}")), landing.VOID, 2)
expect("a go with an upper-case fingerprint", lambda s: s["comments"].__setitem__(1, comment(2, f"LANDING-GO {SHA} review 21 {H21.upper()}")), landing.VOID, 2)
report = expect("a go with the fingerprint of another text", lambda s: s["comments"].__setitem__(1, comment(2, f"LANDING-GO {SHA} review 21 {landing.body_hash('x')}")), landing.VOID, 2)
check("review 21 does not read as it did when the go was given on it" in str(report["conditions"]) and report["go_review_sha256"] == landing.body_hash("x")
      and report["review_sha256"] == H21, "the report says that the review does not read as the go has it, and gives both fingerprints")
expect("one comment that names one review with two fingerprints", lambda s: s["comments"].__setitem__(1, comment(2, f"LANDING-GO {SHA} review 21 {H21}\nLANDING-GO {SHA} review 21 {landing.body_hash('x')}")), landing.VOID, 2)
# a review can be edited, and the REST answer does not say so: the fingerprint does
report = expect("the review was edited after the go: another ACCEPT text", lambda s: s["reviews"][0].update(body="Rettet.\n\n" + ACCEPTED), landing.VOID, 2)
check(report["review_verdict"] == "ACCEPT" and "it was edited" in str(report["conditions"]), "an edited review that still accepts does not carry the go: it is not the text the go was given on")
expect("the review was edited after the go: one blank more at the end", lambda s: s["reviews"][0].update(body=ACCEPTED + " "), landing.VOID, 2)
report = judge(lambda s: s["reviews"][0].update(body=f"Dommen er ændret.\n\nLANDING-VERDICT NO-ACCEPT {SHA}"))
check(report["verdict"] == landing.VOID and state_of(report, 2) == landing.VOID and state_of(report, 3) == landing.WAIT,
      "the review was edited into a refusal after the go: the verdict waits, and the go is void")
expect("a note became an ACCEPT after the go was written on it", lambda s: (
    s["comments"].__setitem__(1, comment(2, f"LANDING-GO {SHA} review 21 {landing.body_hash('Foreløbig note.')}")),), landing.VOID, 2)
# a comment can be edited, and GitHub says so: updated_at moves
report = expect("the go comment was edited", lambda s: s["comments"].__setitem__(1, comment(2, f"LANDING-GO {SHA} review 21 {H21}", edited=1)), landing.VOID, 2)
check("was edited after it was written" in str(report["conditions"]), "the report says that the go was edited")
expect("the go comment was edited one second after it was written", lambda s: s["comments"].__setitem__(1, comment(2, f"LANDING-GO {SHA} review 21 {H21}", edited=2 - 1 / 3600)), landing.VOID, 2)
expect("an older comment was edited to carry the go", lambda s: s["comments"].__setitem__(slice(0, 2), [comment(3, f"LANDING-GO {SHA} review 21 {H21}", edited=0.5)]), landing.VOID, 2)
expect("an older comment was edited to carry a go, and the real go is newer", lambda s: s["comments"].__setitem__(0, comment(3, f"LANDING-GO {SHA} review 22 {H21}", edited=0.5)), landing.LAND)
expect("an unedited go, and an edited go after it", lambda s: s["comments"].append(comment(1, f"LANDING-GO {SHA} review 21 {H21}", edited=0.5)), landing.VOID, 2)
expect("an edited go, and an unedited go after it", lambda s: (s["comments"].__setitem__(1, comment(2, f"LANDING-GO {SHA} review 21 {H21}", edited=1.5)),
                                                               s["comments"].append(comment(1, f"LANDING-GO {SHA} review 21 {H21}", comment_id=12))), landing.LAND)
report = expect("a comment after the go was edited: it may have been a stop", lambda s: s["comments"].append(comment(1, "Status: Stage B kører.", edited=0.5)), landing.VOID, 2)
check("a stop, or a later comment that was edited" in str(report["conditions"]), "the report says why a later edited comment ends the go")
expect("a comment before the go was edited", lambda s: s["comments"][0].update(updated_at=at(0.5)), landing.LAND)
expect("a comment after the go that was not edited", lambda s: s["comments"].append(comment(1, "Status: Stage B kører.")), landing.LAND)
expect("a comment from another account after the go was edited", lambda s: s["comments"].append(comment(1, "hej", owner=False, edited=0.5)), landing.LAND)
expect("an edited stop is still a stop", lambda s: s["comments"].append(comment(1, "LANDING-STOP", edited=0.5)), landing.VOID, 2)
expect("a new go after an edited comment", lambda s: s["comments"].extend([comment(1.5, "x", edited=1.2), comment(1, f"LANDING-GO {SHA} review 21 {H21}", comment_id=12)]), landing.LAND)
expect("the go comment does not say when it was last changed", lambda s: s["comments"][1].pop("updated_at"), "ERROR")
expect("a go exactly 24 h old", lambda s: s["comments"].__setitem__(1, comment(24, f"LANDING-GO {SHA} review 21 {H21}")), landing.LAND)
expect("a go one second over 24 h", lambda s: s["comments"].__setitem__(1, comment(24 + 1 / 3600, f"LANDING-GO {SHA} review 21 {H21}")), landing.VOID, 2)
expect("a stop after the go", lambda s: s["comments"].append(comment(1, "LANDING-STOP")), landing.VOID, 2)
expect("a stop before the go", lambda s: s["comments"].insert(0, comment(5, "LANDING-STOP")), landing.LAND)
expect("a stop from another account", lambda s: s["comments"].append(comment(1, "LANDING-STOP", owner=False)), landing.LAND)
expect("a stop inside a sentence", lambda s: s["comments"].append(comment(1, "no LANDING-STOP here")), landing.LAND)
expect("a new go after a stop", lambda s: s["comments"].extend([comment(1.5, "LANDING-STOP"), comment(1, f"LANDING-GO {SHA} review 21 {H21}", comment_id=12)]), landing.LAND)
expect("go and stop in one comment", lambda s: s["comments"].__setitem__(1, comment(2, f"LANDING-GO {SHA} review 21 {H21}\nLANDING-STOP")), landing.VOID, 2)
expect("comments out of order in the listing", lambda s: s["comments"].reverse(), landing.LAND)
report = judge(lambda s: s["comments"].extend([comment(1.5, "LANDING-STOP"), comment(1, f"LANDING-GO {SHA} review 21 {H21}", comment_id=12)]))
check(report["go_comment_id"] == 12, "the newest go is the one reported")
expect("a go one minute ahead of the clock", lambda s: s["comments"].__setitem__(1, comment(-1 / 60, f"LANDING-GO {SHA} review 21 {H21}")), landing.LAND)
report = judge(lambda s: s["comments"].__setitem__(1, comment(-1 / 60, f"LANDING-GO {SHA} review 21 {H21}")))
check("0.0 h old" in report["conditions"][1]["detail"], "a go slightly ahead of the clock counts as given now")
check("2.0 h old" in judge()["conditions"][1]["detail"], "the age of the go is reported in hours")
report = judge(lambda s: s["comments"].__setitem__(1, comment(30, f"LANDING-GO {SHA} review 21 {H21}")))
check("is 30.0 h old; the limit is 24 h" in report["conditions"][1]["detail"], "an expired go says how old it is")
expect("a go exactly five minutes ahead of the clock", lambda s: s["comments"].__setitem__(1, comment(-5 / 60, f"LANDING-GO {SHA} review 21 {H21}")), landing.LAND)
expect("a go five minutes and a second ahead", lambda s: s["comments"].__setitem__(1, comment(-301 / 3600, f"LANDING-GO {SHA} review 21 {H21}")), "ERROR")
expect("a comment without a timestamp", lambda s: s["comments"][0].pop("created_at"), "ERROR")
expect("a go ten minutes ahead of the clock", lambda s: s["comments"].__setitem__(1, comment(-1 / 6, f"LANDING-GO {SHA} review 21 {H21}")), "ERROR")
expect("the go on the second page of comments", lambda s: s["comments"].__setitem__(slice(0, 1), [comment(9, "x")] * 150), landing.LAND)
expect("twenty pages of comments, the last one short", lambda s: s["comments"].__setitem__(slice(0, 1), [comment(9, "x")] * 1998), landing.LAND)
expect("twenty full pages of comments", lambda s: s["comments"].__setitem__(slice(0, 1), [comment(9, "x")] * 1999), "ERROR")
expect("the stop on the third page of comments", lambda s: s["comments"].extend([comment(1.5, "x")] * 230 + [comment(1, "LANDING-STOP")]), landing.VOID, 2)

# --- 4. condition 3: the verdict -----------------------------------------------------------
ACCEPT, NO = f"LANDING-VERDICT ACCEPT {SHA}", f"LANDING-VERDICT NO-ACCEPT {SHA}"
GO_VOID_VERDICT_WAITS = [landing.OK, landing.VOID, landing.WAIT, landing.OK, landing.OK, landing.OK]


def both_fall(label: str, change) -> None:
    """A refusal in another review than the one the go names: the verdict waits, and the go is void."""
    report = judge(change)
    check(report["verdict"] == landing.VOID and [c["state"] for c in report["conditions"]] == GO_VOID_VERDICT_WAITS,
          f"{label}: {report['verdict']} {[c['state'] for c in report['conditions']]}")


expect("no verdict", lambda s: s["reviews"].clear(), landing.WAIT, 3)
expect("NO-ACCEPT in the review the go names", says(NO), landing.WAIT, 3)
both_fall("ACCEPT, then NO-ACCEPT in a newer review", lambda s: s["reviews"].append(review(0.5, NO)))
both_fall("ACCEPT, then NO-ACCEPT in a review between the ACCEPT and the go", lambda s: s["reviews"].append(review(10, NO)))
expect("NO-ACCEPT, then the ACCEPT the go names", lambda s: s["reviews"].insert(0, review(40, NO)), landing.LAND)
both_fall("the newer verdict listed first", lambda s: s["reviews"].insert(0, review(0.5, NO)))
both_fall("ACCEPT and NO-ACCEPT at the same instant", lambda s: s["reviews"].append(review(30, NO)))
both_fall("NO-ACCEPT and ACCEPT at the same instant", lambda s: s["reviews"].insert(0, review(30, NO)))
report = judge(lambda s: s["reviews"].extend(review(0.5, NO, review_id=40 + n) for n in range(8)))
check("is NO-ACCEPT (review 40, 41, 42, 43, 44, 45)" in report["conditions"][2]["detail"] and report["review_id"] == 40 and report["verdict"] == landing.VOID,
      f"eight refusals at the same instant: the first six are named, and the first is the one reported ({report['conditions'][2]['detail']})")
report = judge(lambda s: s["reviews"].extend(review(0.5, f"note {n}", review_id=50 + n) for n in range(8)))
check("(review 50, 51, 52, 53, 54, 55) does not end with one LANDING-VERDICT line" in report["conditions"][2]["detail"] and report["verdict"] == landing.WAIT,
      f"eight reviews without a line at the same instant: the first six are named ({report['conditions'][2]['detail']})")
expect("two reviews that accept at the same instant", lambda s: s["reviews"].append(review(30, ACCEPT, review_id=23)), landing.WAIT, 3)
expect("both words in the review the go names", lambda s: s["reviews"].__setitem__(0, review(30, ACCEPT + "\n" + NO, review_id=21)), landing.WAIT, 3)
expect("a second ACCEPT in a newer review: the go was given on the first", lambda s: s["reviews"].append(review(0.5, ACCEPT, review_id=23)), landing.VOID, 2)
report = expect("a newer review that says something without a verdict line", lambda s: s["reviews"].append(review(0.5, "Jeg har set på det igen. Der er et problem i D3.")), landing.WAIT, 3)
check("review 98) does not end with one LANDING-VERDICT line for it; read it" in str(report["conditions"]), "the report says which review has to be read")
expect("a newer review in the form used before the fixed line", lambda s: s["reviews"].append(review(0.5, f"### NO ACCEPT\n\n**NO ACCEPT — `{SHA}`**")), landing.WAIT, 3)
# a review without a text of its own may carry its words as comments on lines, which the tool does not read
expect("a newer review with no text of its own (comments on lines, or a reply in a thread)", lambda s: s["reviews"].append(review(0.5, "")), landing.WAIT, 3)
expect("a newer review with only blanks in it", lambda s: s["reviews"].append(review(0.5, " \n\n")), landing.WAIT, 3)
expect("a newer review with no body at all", lambda s: s["reviews"].append(dict(review(0.5, ""), body=None)), landing.WAIT, 3)
expect("an older review with no text of its own", lambda s: s["reviews"].insert(0, review(40, "")), landing.LAND)
expect("a newer review with no text of its own from another account", lambda s: s["reviews"].append(review(0.5, "", owner=False)), landing.LAND)
expect("a newer review with no text of its own on another commit", lambda s: s["reviews"].append(review(0.5, "", commit=OTHER)), landing.LAND)
expect("the only review has no text of its own", lambda s: s["reviews"].__setitem__(0, review(30, "", review_id=21)), landing.WAIT, 3)
expect("a newer review without a line from another account", lambda s: s["reviews"].append(review(0.5, "Looks fine to me.", owner=False)), landing.LAND)
expect("a newer review without a line on another commit", lambda s: s["reviews"].append(review(0.5, "Looks fine to me.", commit=OTHER)), landing.LAND)
expect("a newer review without a line that was dismissed", lambda s: s["reviews"].append(review(0.5, "Looks fine to me.", state="DISMISSED")), landing.LAND)
expect("a newer review without a line that is still pending", lambda s: s["reviews"].append(review(0.5, "Looks fine to me.", state="PENDING")), landing.LAND)
expect("an older review without a line", lambda s: s["reviews"].insert(0, review(40, "A first look, no verdict yet.")), landing.LAND)
# the fixed form: the review's only verdict line, and the last line of it that says anything


def in_review(body: str):
    return says(body)


expect("ACCEPT followed by more text", in_review(ACCEPT + "\n\nMen se også P2.1, før nogen lander."), landing.WAIT, 3)
expect("ACCEPT quoted above a refusal in prose", in_review(f"Tidligere skrev jeg:\n\n{ACCEPT}\n\nEfter ny læsning: NO ACCEPT."), landing.WAIT, 3)
expect("NO-ACCEPT followed by more text", in_review(NO + "\n\nRet P2.1."), landing.WAIT, 3)
expect("the ACCEPT line twice", in_review(ACCEPT + "\n\n" + ACCEPT), landing.WAIT, 3)
expect("a verdict for another commit above the ACCEPT for this one", in_review(f"LANDING-VERDICT ACCEPT {OTHER}\n{ACCEPT}"), landing.WAIT, 3)
expect("a verdict for another commit as the last line", in_review(f"{ACCEPT}\nLANDING-VERDICT ACCEPT {OTHER}"), landing.WAIT, 3)
expect("an indented ACCEPT", in_review(f"Dom:\n  {ACCEPT}"), landing.WAIT, 3)
expect("ACCEPT in bold", in_review(f"Dom:\n**{ACCEPT}**"), landing.WAIT, 3)
expect("ACCEPT in a code span", in_review(f"Dom:\n`{ACCEPT}`"), landing.WAIT, 3)
expect("NO-ACCEPT and ACCEPT split by a bare carriage return", in_review(f"{NO}\r{ACCEPT}"), landing.WAIT, 3)
expect("NO-ACCEPT, then ACCEPT after a bare carriage return", in_review(f"{NO}\nsee above\r{ACCEPT}"), landing.WAIT, 3)
expect("NO-ACCEPT and ACCEPT split by a line separator", in_review(f"{NO}\u2028{ACCEPT}"), landing.WAIT, 3)
expect("an older verdict quoted in a block quote above the last line", in_review(f"> LANDING-VERDICT NO-ACCEPT {SHA}\n\nDet fund er lukket.\n\n{ACCEPT}"), landing.LAND)
expect("ACCEPT with blanks and Windows line ends after it", in_review(f"## ACCEPT\r\n\r\n{ACCEPT}  \r\n\r\n"), landing.LAND)
check(landing.verdict_line(f"x\n{ACCEPT}\n", SHA) == "ACCEPT" and landing.verdict_line(f"x\n{NO}", SHA) == "NO-ACCEPT"
      and landing.verdict_line(f"x\n{ACCEPT}", OTHER) is None and landing.verdict_line("", SHA) is None and landing.verdict_line("x", SHA) is None,
      "a review's verdict is its last line: ACCEPT, NO-ACCEPT, or nothing in the fixed form")
expect("ACCEPT in a review of another commit", lambda s: s["reviews"].__setitem__(0, review(1, ACCEPT, commit=OTHER)), landing.WAIT, 3)
expect("ACCEPT naming another commit", lambda s: s["reviews"].__setitem__(0, review(1, f"LANDING-VERDICT ACCEPT {OTHER}")), landing.WAIT, 3)
expect("ACCEPT from another account", lambda s: s["reviews"].__setitem__(0, review(1, ACCEPT, owner=False)), landing.WAIT, 3)
expect("ACCEPT in a dismissed review", lambda s: s["reviews"].__setitem__(0, review(1, ACCEPT, state="DISMISSED")), landing.WAIT, 3)
expect("ACCEPT as prose only", lambda s: s["reviews"].__setitem__(0, review(1, "## ACCEPT - samlet kvalifikation")), landing.WAIT, 3)
expect("NO-ACCEPT from another account does not block", lambda s: s["reviews"].append(review(0.5, NO, owner=False)), landing.LAND)
expect("NO-ACCEPT on another commit does not block", lambda s: s["reviews"].append(review(0.5, NO, commit=OTHER)), landing.LAND)


# --- 5. condition 4: the checks ------------------------------------------------------------
def set_run(name: str, **changes):
    def change(s):
        hit = [r for r in s["check_runs"] if r["name"] == name]
        assert hit, name
        for r in hit:
            r.update(changes)
    return change


def drop_run(prefix: str):
    return lambda s: s.__setitem__("check_runs", [r for r in s["check_runs"] if not r["name"].startswith(prefix)])


report = expect("a required check still running", set_run("android-compile", status="in_progress", conclusion=None), landing.WAIT, 4)
check(report["conditions"][3]["detail"] == "1 check-runs have not finished" and report["checks"]["pending"] == 1
      and report["checks"]["failed"] == 0, f"a running check is counted as pending, not as red ({report['conditions'][3]['detail']})")
report = expect("a required check red", set_run("exact-head-core", conclusion="failure"), landing.WAIT, 4)
check(report["conditions"][3]["detail"] == "red checks: exact-head-core" and report["checks"]["failed"] == 1
      and report["checks"]["success"] == 15, f"a red check is named and counted once ({report['conditions'][3]['detail']})")


def many_red(s):
    s["check_runs"] += [run(f"extra-{n}", 101, "failure") for n in range(7)]


def many_missing(s):
    s["branch"]["protection"]["required_status_checks"]["contexts"] += [f"needed-{n}" for n in range(7)]


report = expect("seven red checks", many_red, landing.WAIT, 4)
check(report["conditions"][3]["detail"] == "red checks: " + ", ".join(f"extra-{n}" for n in range(6)), "at most six red checks are named")
report = expect("seven required checks missing", many_missing, landing.WAIT, 4)
check(report["conditions"][3]["detail"].endswith(": " + ", ".join(f"needed-{n}" for n in range(6))), "at most six missing checks are named")
expect("a required check skipped", set_run("android-compile", conclusion="skipped"), landing.WAIT, 4)
expect("a required check missing", drop_run("legacy-merge-tree-equivalence"), landing.WAIT, 4)
expect("a check outside the required list red", set_run("CodeQL", conclusion="failure"), landing.WAIT, 4)
expect("a check cancelled", set_run("CodeQL", conclusion="cancelled"), landing.WAIT, 4)
expect("a check timed out", set_run("CodeQL", conclusion="timed_out"), landing.WAIT, 4)
expect("a check neutral", set_run("CodeQL", conclusion="neutral"), landing.LAND)
expect("stage-b-verdict missing", drop_run("stage-b-verdict"), landing.WAIT, 4)
report = expect("Stage B skipped", drop_run("stage-b-slices / "), landing.WAIT, 4)
check("did not run" in report["conditions"][3]["detail"] and "ordinary rule" in report["conditions"][3]["detail"],
      "a skipped Stage B is said to be outside the ADR")
expect("one Stage B job red", set_run(SLICES[1], conclusion="failure"), landing.WAIT, 4)
expect("one Stage B job skipped", set_run(SLICES[2], conclusion="skipped"), landing.WAIT, 4)


# Review 6542977857, P2.1: a Stage B that ran is the admission job and each of
# the eight shards, by name, once, in the newest qualification run.
def without(*names: str):
    return lambda s: s.__setitem__("check_runs", [r for r in s["check_runs"] if r["name"] not in names])


def moved(name: str, suite: int):
    """The check-run called ``name`` is reported by another run than the qualification run."""
    def change(s):
        for r in s["check_runs"]:
            if r["name"] == name:
                r["check_suite"] = {"id": suite}
    return change


for shard in SHARDS:
    report = expect(f"Stage B without {shard.rsplit(' ', 1)[-1]}", without(shard), landing.WAIT, 4)
    check("not complete and green" in report["conditions"][3]["detail"] and report["stage_b_jobs"] == 8, f"a missing shard is an incomplete Stage B ({shard})")
    expect(f"{shard.rsplit(' ', 1)[-1]} reported by another run", moved(shard, 101), landing.WAIT, 4)
expect("admission and seven shards missing", without(*SHARDS[1:]), landing.WAIT, 4)
expect("only the admission job", without(*SHARDS), landing.WAIT, 4)
expect("Stage B without the admission job", drop_run("stage-b-slices / stage-b-admission"), landing.WAIT, 4)
expect("the admission job reported by another run", moved("stage-b-slices / stage-b-admission", 101), landing.WAIT, 4)
expect("a ninth shard nobody knows", lambda s: s["check_runs"].append(run("stage-b-slices / stage-b-midchain-9", 100)), landing.WAIT, 4)
expect("a shard listed twice", lambda s: s["check_runs"].append(run(SHARDS[0], 100)), landing.WAIT, 4)
expect("the admission job listed twice", lambda s: s["check_runs"].append(run("stage-b-slices / stage-b-admission", 100)), landing.WAIT, 4)
report = expect("all of Stage B reported by another run than the qualification run",
                lambda s: [moved(name, 101)(s) for name in SLICES], landing.WAIT, 4)
check("did not run" in report["conditions"][3]["detail"], "Stage B jobs of another run are not Stage B on this commit")
expect("stage-b-verdict reported by another run", moved("stage-b-verdict", 101), landing.WAIT, 4)
report = expect("no qualification run among the workflow runs", lambda s: s["workflow_runs"][0].update(path=".github/workflows/other.yml"), landing.WAIT, 4)
check("newest qualification run" in report["conditions"][3]["detail"], "without a qualification run nothing is taken as Stage B")
expect("two workflows claim to be the qualification workflow", lambda s: s["workflow_runs"][1].update(path=QUALIFICATION), landing.WAIT, 4)

# Review 6542977857, P2.2: the newest run of every workflow is asked how it
# ended. Green check-runs do not make up for a run that ended red.
for conclusion in ("failure", "cancelled", "timed_out", "startup_failure", "action_required", "stale", "neutral", None):
    report = expect(f"a workflow run that ended {conclusion}, its check-runs green", lambda s, c=conclusion: s["workflow_runs"][1].update(conclusion=c), landing.WAIT, 4)
    check(report["conditions"][3]["detail"] == f"workflow runs that did not end green: ci ({conclusion})", f"the run is named with how it ended ({report['conditions'][3]['detail']})")
expect("the qualification run itself ended red, its check-runs green", lambda s: s["workflow_runs"][0].update(conclusion="failure"), landing.WAIT, 4)


# Re-review of 29/12 (#2759): a run's own word "skipped" is not taken for it. Its jobs are asked.
def skipped_run(*jobs: dict):
    """A fourth workflow whose run ended skipped, with these check-runs listed in its check suite (103)."""
    def change(s):
        s["workflow_runs"].append(workflow(4, 4, 103, 4, path=".github/workflows/rig.yml", conclusion="skipped"))
        s["check_runs"] += list(jobs)
    return change


expect("a workflow run that ended skipped, and every job of it was skipped", skipped_run(run("rig-a", 103, "skipped"), run("rig-b", 103, "skipped")), landing.LAND)
expect("a workflow run that ended skipped, with one job of it", skipped_run(run("rig-a", 103, "skipped")), landing.LAND)
report = expect("a workflow run that calls itself skipped, with none of its jobs listed", skipped_run(), landing.WAIT, 4)
check(report["conditions"][3]["detail"] == "workflow runs that did not end green: rig (skipped, with none of its jobs listed)", f"and the reason says so ({report['conditions'][3]['detail']})")
report = expect("a workflow run that calls itself skipped while a job of it succeeded", skipped_run(run("rig-a", 103, "skipped"), run("rig-b", 103, "success")), landing.WAIT, 4)
check(report["conditions"][3]["detail"] == "workflow runs that did not end green: rig (skipped, but 1 of its 2 jobs were not)", f"and the reason counts the jobs ({report['conditions'][3]['detail']})")
report = expect("a workflow run that calls itself skipped while a job of it was neutral", skipped_run(run("rig-a", 103, "skipped"), run("rig-b", 103, "neutral")), landing.WAIT, 4)
check("did not end green: rig (skipped, but 1 of its 2 jobs were not)" in report["conditions"][3]["detail"], "a neutral job is a job that was not skipped")
for label, job, named in (("was cancelled", run("rig-b", 103, "cancelled"), "red checks: rig-b"), ("has no conclusion", run("rig-b", 103, None), "red checks: rig-b"),
                          ("is still running", run("rig-b", 103, None, status="in_progress"), "1 check-runs have not finished")):
    report = expect(f"a workflow run that calls itself skipped while a job of it {label}", skipped_run(run("rig-a", 103, "skipped"), job), landing.WAIT, 4)
    check(report["conditions"][3]["detail"] == named, f"a job that {label} is named by the rule before this one ({report['conditions'][3]['detail']})")
expect("a workflow run that calls itself skipped, its jobs listed under another run's check suite", skipped_run(run("rig-a", 104, "skipped")), landing.WAIT, 4)
expect("a workflow run that calls itself skipped and names no check suite",
       lambda s: (s["workflow_runs"].append({**workflow(4, 4, 103, 4, path=".github/workflows/rig.yml", conclusion="skipped"), "check_suite_id": None}),
                  s["check_runs"].append({**run("rig-a", 103, "skipped"), "check_suite": None})), landing.WAIT, 4)
for verdict_of, job_runs, want in (
        ("success", [], (True, "")),
        ("failure", [run("x", 5, "skipped")], (False, "failure")),
        (None, [], (False, "None")),
        ("skipped", [run("x", 5, "skipped"), run("y", 5, "skipped")], (True, "")),
        ("skipped", [run("x", 5, "skipped"), run("y", 6, "success")], (True, "")),
        ("skipped", [run("x", 5, "skipped", status="in_progress")], (False, "skipped, but 1 of its 1 jobs were not")),
        ("skipped", [run("x", 6, "skipped")], (False, "skipped, with none of its jobs listed"))):
    got = landing.run_ended_green({"check_suite_id": 5, "conclusion": verdict_of}, job_runs)
    check(got == want, f"a run that ended {verdict_of} with {[(j['name'], j['check_suite']['id'], j['conclusion']) for j in job_runs]}: {got}")
expect("a workflow run that failed before any job came up", lambda s: s["workflow_runs"].append(workflow(4, 4, 103, 4, path=".github/workflows/rig.yml", conclusion="failure")), landing.WAIT, 4)
report = expect("seven workflow runs ended red", lambda s: s["workflow_runs"].extend(workflow(10 + n, 10 + n, 200 + n, 4, path=f".github/workflows/w{n}.yml", conclusion="failure") for n in range(7)), landing.WAIT, 4)
check(report["conditions"][3]["detail"].count("(failure)") == 6, "at most six such runs are named")
expect("an older run of the same workflow ended red, the newest green",
       lambda s: s["workflow_runs"].append(workflow(0, 2, 91, 8, path=".github/workflows/ci.yml", conclusion="failure")), landing.LAND)

# A required check is green only from the app branch protection names for it.
expect("a required check green, but from another app", set_run("android-compile", app={"id": SCANNING}), landing.WAIT, 4)
expect("a required check from the named app red and from another app green",
       lambda s: (set_run("android-compile", conclusion="failure")(s), s["check_runs"].append(run("android-compile", 900, app=SCANNING))), landing.WAIT, 4)
expect("protection names no app for a check: any app's green counts",
       lambda s: (s["branch"]["protection"]["required_status_checks"]["checks"][2].update(app_id=None), set_run("android-compile", app={"id": SCANNING})(s)), landing.LAND)
expect("protection lists contexts only", lambda s: s["branch"]["protection"]["required_status_checks"].pop("checks"), landing.LAND)
expect("a context that the checks list leaves out is still required",
       lambda s: s["branch"]["protection"]["required_status_checks"]["contexts"].append("needed-elsewhere"), landing.WAIT, 4)
expect("a required check that cannot be read", lambda s: s["branch"]["protection"]["required_status_checks"]["checks"].append("test / test"), "ERROR")
check(landing.required_contexts({"contexts": ["a", "b"], "checks": [{"context": "a", "app_id": 7}, {"context": "c", "app_id": -1}]}) == [("a", 7), ("c", None), ("b", None)]
      and landing.required_contexts(None) == [] and landing.required_contexts({"contexts": []}) == [], "required checks are read with their app; -1 and nothing mean any app")
expect("a workflow run not finished", lambda s: s["workflow_runs"][1].update(status="in_progress"), landing.WAIT, 4)
expect("a commit status red", edit("status", state="failure", total_count=1), landing.WAIT, 4)
expect("a commit status green", edit("status", state="success", total_count=1), landing.LAND)
expect("no required checks listed", lambda s: s["branch"]["protection"]["required_status_checks"].update(contexts=[], checks=[]), "ERROR")
expect("no protection in the answer", lambda s: s["branch"].pop("protection"), "ERROR")
expect("the base branch answer is not an object", lambda s: s.__setitem__("branch", ["main"]), "ERROR")
expect("the base branch has no usable tip", lambda s: s["branch"]["commit"].update(sha="main"), "ERROR")
expect("check-runs answered as a bare list", lambda s: s.__setitem__("check_runs", "bare"), "ERROR")


def older_red_generation(s):  # the draft run failed; the run after "ready for review" is green
    s["workflow_runs"].append(workflow(0, 1, 90, 8, path=QUALIFICATION, conclusion="failure"))
    s["check_runs"] += [run("exact-head-core", 90, "failure"), run("stage-b-verdict", 90, "failure")]


def newer_skipped_generation(s):  # every job skipped in a later run of the same workflows
    s["workflow_runs"] += [workflow(9, 1, 190, 0.2, path=QUALIFICATION, conclusion="skipped"), workflow(10, 2, 191, 0.2, path=".github/workflows/ci.yml", conclusion="skipped")]
    s["check_runs"] += [run(name, 190, "skipped") for name in ("exact-head-core", "legacy-merge-tree-equivalence", "stage-b-verdict")]
    s["check_runs"] += [run(name, 191, "skipped") for name in ("test / test", "android-compile")]


def newer_run_without_jobs_yet(s):  # just triggered: no check-runs exist for it yet
    s["workflow_runs"].append(workflow(9, 1, 190, 0.01, path=QUALIFICATION, conclusion=None, status="queued"))


expect("an older red run of the same workflow", older_red_generation, landing.LAND)
expect("a newer run where everything was skipped", newer_skipped_generation, landing.WAIT, 4)
expect("a newer run that has no jobs yet", newer_run_without_jobs_yet, landing.WAIT, 4)
expect("same start time: the higher run id is the newer",
       lambda s: (s["workflow_runs"].append(workflow(7, 1, 190, 4, path=QUALIFICATION)),
                  s["check_runs"].append(run("exact-head-core", 190, "failure"))), landing.WAIT, 4)
current = landing.current_runs(
    [run("a", 1), run("a", 2), run("scan", 77)],
    [workflow(1, 5, 1, 3, path=".github/workflows/w.yml", conclusion="failure"), workflow(2, 5, 2, 1, path=".github/workflows/w.yml", conclusion=None, status="in_progress"),
     workflow(3, 6, 3, 2, path=QUALIFICATION), workflow(4, 7, 4, 2, path=".github/workflows/red.yml", conclusion="cancelled")])
check([r["check_suite"]["id"] for r in current.runs] == [2, 77] and current.unfinished == 1,
      "only the newest run of a workflow counts; a check from outside the workflows is kept")
check(current.not_green == ["red (cancelled)"] and current.qualification_suite == 3,
      "an older red run and a run still going are not runs that ended red; the qualification run is found by its file")

# --- 5b. condition 4: a chain verdict stood in for the Stage B chain (ADR-SYS-005 step 3) --
VERDICT_ID = 555
SHARD = "stage-b-slices / stage-b-shard"
NOTICE = {"annotation_level": "notice", "title": landing.REUSE_NOTICE_TITLE, "message": "main run 51553428336", "path": ".github", "start_line": 1}


def reused(annotations=None, shard: str = SHARD):
    """The admission job ran, the shards were skipped, and stage-b-verdict carries what `annotations` says."""
    def change(s):
        s["check_runs"] = [r for r in s["check_runs"] if r["name"] not in SHARDS] + [run(name, 100, "skipped") for name in ([shard] if isinstance(shard, str) else shard)]
        for r in s["check_runs"]:
            if r["name"] == "stage-b-verdict":
                r["id"] = VERDICT_ID
        s["annotations"] = {str(VERDICT_ID): [NOTICE] if annotations is None else annotations}
    return change


def both(first, second):
    return lambda s: (first(s), second(s))


def read(change):
    state = world()
    change(state)
    fake = FakeGitHub(state)
    return landing.check(PR, SHA, no_standstill=True, fetch=fake, now=NOW), [p for p in fake.seen if p.endswith("/annotations")]


report = expect("the chain verdict of a main run stood in", reused(), landing.LAND)
check(report.get("stage_b_chain_verdict_run") == 51553428336 and "chain verdict of main run 51553428336 stood in" in report["conditions"][3]["detail"]
      and "Stage B prefix ran on this commit" in report["conditions"][3]["detail"], f"the report names the run whose verdict stood in ({report['conditions'][3]['detail']})")
report, asked = read(reused())
check(asked == [f"/check-runs/{VERDICT_ID}/annotations"], f"the notice is read once, from the stage-b-verdict check of this commit ({asked})")
expect("the shard job under the name of its matrix expression", reused(shard="stage-b-slices / stage-b-${{ matrix.name }}"), landing.LAND)
expect("the eight shards listed by name, all skipped", reused(shard=SHARDS), landing.LAND)
for label, listed in (("seven of the eight shards skipped", SHARDS[1:]), ("one of the eight shards skipped", SHARDS[:1]),
                      ("the eight shards and the unexpanded job, all skipped", [*SHARDS, SHARD]), ("two unexpanded jobs skipped", [SHARD, "stage-b-slices / stage-b-other"])):
    report, asked = read(reused(shard=listed))
    check(report["verdict"] == landing.WAIT and "not complete and green" in report["conditions"][3]["detail"] and asked == [],
          f"{label}: not the shape of a reused verdict, and no notice is read ({report['conditions'][3]['detail']})")
report, asked = read(both(reused(), moved(SHARD, 101)))
check(report["verdict"] == landing.WAIT and asked == [], "a skipped shard job of another run is not the shape of a reused verdict")
report, asked = read(both(reused(), moved("stage-b-verdict", 101)))
check(report["verdict"] == landing.WAIT and asked == [], "the notice is read from the stage-b-verdict of the qualification run only")
report = expect("shards skipped and no notice", reused([]), landing.WAIT, 4)
check("does not state that a chain verdict stood in" in report["conditions"][3]["detail"] and "stage_b_chain_verdict_run" not in report,
      "skipped shards without the notice are not taken as a reused verdict")
for label, annotations in (
    ("a warning instead of a notice", [{**NOTICE, "annotation_level": "warning"}]),
    ("a failure annotation", [{**NOTICE, "annotation_level": "failure"}]),
    ("another title", [{**NOTICE, "title": "Stage B chain shadow"}]),
    ("no title", [{k: v for k, v in NOTICE.items() if k != "title"}]),
    ("run zero", [{**NOTICE, "message": "main run 0"}]),
    ("a run that is not a number", [{**NOTICE, "message": "main run x"}]),
    ("more text after the run", [{**NOTICE, "message": "main run 7 and more"}]),
    ("text before the run", [{**NOTICE, "message": "not main run 7"}]),
    ("a second line", [{**NOTICE, "message": "main run 7\nmain run 8"}]),
    ("a line break after the run", [{**NOTICE, "message": "main run 7\n"}]),
    ("a space after the run", [{**NOTICE, "message": "main run 7 "}]),
    ("no message", [{k: v for k, v in NOTICE.items() if k != "message"}]),
    ("two reuse notices", [NOTICE, {**NOTICE, "message": "main run 7"}]),
    ("the same notice twice", [NOTICE, dict(NOTICE)]),
    ("entries that are not objects", ["main run 7", 7, None]),
):
    expect(f"shards skipped, {label}", reused(annotations), landing.WAIT, 4)
expect("the reuse notice next to other annotations", reused([{"annotation_level": "warning", "title": "", "message": "Restore cache failed"}, NOTICE,
                                                              {"annotation_level": "notice", "title": "other", "message": "main run 7"}]), landing.LAND)
expect("the reuse notice on the second page", reused([{"annotation_level": "warning", "title": "", "message": f"w{n}"} for n in range(130)] + [NOTICE]), landing.LAND)
expect("check-run id 1 is an id", both(reused(), lambda s: (set_run("stage-b-verdict", id=1)(s), s.__setitem__("annotations", {"1": [NOTICE]}))), landing.LAND)
report = expect("run 1 is a run", reused([{**NOTICE, "message": "main run 1"}]), landing.LAND)
check(report.get("stage_b_chain_verdict_run") == 1, "the smallest run id is read as it stands")


def without_verdict_id(s):
    for r in s["check_runs"]:
        r.pop("id", None)


for label, change in (
    ("stage-b-verdict has no id", without_verdict_id),
    ("stage-b-verdict has a text id", set_run("stage-b-verdict", id=str(VERDICT_ID))),
    ("stage-b-verdict has a boolean id", set_run("stage-b-verdict", id=True)),
    ("stage-b-verdict has id zero", set_run("stage-b-verdict", id=0)),
    ("stage-b-verdict is there twice", lambda s: s["check_runs"].append({**run("stage-b-verdict", 100), "id": VERDICT_ID})),
):
    report, asked = read(both(reused(), change))
    check(report["verdict"] == landing.WAIT and state_of(report, 4) == landing.WAIT and asked == [],
          f"shards skipped, {label}: WAIT, and no notice is read ({report['verdict']}, {asked})")
for label, change in (
    ("the admission job skipped too", set_run("stage-b-slices / stage-b-admission", conclusion="skipped")),
    ("the admission job neutral", set_run("stage-b-slices / stage-b-admission", conclusion="neutral")),
    ("one shard skipped and one green", lambda s: s["check_runs"].append(run("stage-b-slices / stage-b-midchain-1", 100))),
    ("one shard skipped and one neutral", lambda s: s["check_runs"].append(run("stage-b-slices / stage-b-midchain-1", 100, "neutral"))),
    ("the admission job listed twice", lambda s: s["check_runs"].append(run("stage-b-slices / stage-b-admission", 100))),
    ("the skipped shard listed green as well", lambda s: s["check_runs"].append(run(SHARD, 100))),
):
    report, asked = read(both(reused(), change))
    check(report["verdict"] == landing.WAIT and "not complete and green" in report["conditions"][3]["detail"] and asked == [],
          f"{label}: Stage B is incomplete, whatever the notice says ({report['conditions'][3]['detail']})")
report, asked = read(both(reused(), set_run("stage-b-verdict", conclusion="skipped")))
check(report["verdict"] == landing.WAIT and "stage-b-verdict is not green" in report["conditions"][3]["detail"], "a reused verdict does not replace a green stage-b-verdict")
report, asked = read(both(reused(), set_run("stage-b-slices / stage-b-admission", conclusion="failure")))
check(report["verdict"] == landing.WAIT and "red checks" in report["conditions"][3]["detail"] and asked == [], "a red admission job is a red check, notice or not")
report, asked = read(lambda s: (set_run("stage-b-verdict", id=VERDICT_ID)(s), s.__setitem__("annotations", {str(VERDICT_ID): [NOTICE]})))
check(report["verdict"] == landing.LAND and "Stage B ran (9 jobs)" in report["conditions"][3]["detail"] and asked == [] and "stage_b_chain_verdict_run" not in report,
      "a Stage B that ran in full is judged as before, and no notice is read")
report, asked = read(both(drop_run("stage-b-slices / "), lambda s: (set_run("stage-b-verdict", id=VERDICT_ID)(s), s.__setitem__("annotations", {str(VERDICT_ID): [NOTICE]}))))
check(report["verdict"] == landing.WAIT and "did not run" in report["conditions"][3]["detail"] and asked == [], "a Stage B that was skipped altogether is not a reused verdict")
expect("the annotations answer is not a list", both(reused(), lambda s: s.__setitem__("annotations", {str(VERDICT_ID): {"message": "main run 7"}})), "ERROR")
check(landing.stage_b_shape([], 1) == "none" and landing.stage_b_shape([run("stage-b-slices / stage-b-admission", 1)], 1) == "incomplete"
      and landing.stage_b_shape([run("stage-b-slices / stage-b-admission", 1), run(SHARD, 1, "skipped")], 1) == "reused"
      and landing.stage_b_shape([run("stage-b-slices / stage-b-admission", 1), run(SHARD, 1, None, "in_progress")], 1) == "incomplete"
      and landing.stage_b_shape([run(SHARD, 1, "skipped")], 1) == "incomplete"
      and landing.stage_b_shape([run(n, 1) for n in SLICES], 1) == "full"
      and landing.stage_b_shape([run(n, 1) for n in SLICES], 2) == "none" and landing.stage_b_shape([run(n, 1) for n in SLICES], None) == "none"
      and landing.stage_b_shape([run(n, 1) for n in SLICES[:-1]], 1) == "incomplete", "the four shapes of Stage B in a qualification run")
check(landing.reused_verdict_run([NOTICE]) == 51553428336 and landing.reused_verdict_run([]) is None and landing.REUSE_NOTICE_TITLE == "stage-b-chain-verdict-reused",
      "the notice's title is pinned")
# The notice is written by scripts/stage_b_verdict.sh once ADR-SYS-005 step 3 is on main.
# Until then that script knows no reused verdict, and the shape cannot occur.
verdict_script = code_of(ROOT / "scripts" / "stage_b_verdict.sh")
check("CHAIN_REUSED" not in verdict_script
      or f'echo "::notice title={landing.REUSE_NOTICE_TITLE}::main run ${{CHAIN_VERDICT_RUN}}"' in verdict_script,
      "where the verdict script knows a reused verdict, it writes exactly the notice this tool reads")
slices_workflow = code_of(ROOT / ".github" / "workflows" / "_stage_b_slices.yml")
check("allow_chain_reuse" in slices_workflow or "\n  stage-b-shard:\n    needs: stage-b-admission\n    name:" in slices_workflow,
      "without step 3 the shards have no condition of their own: skipped shards next to a green admission cannot occur")

# --- 6. condition 5: mergeable ------------------------------------------------------------
expect("a draft", edit("pull", draft=True), landing.WAIT, 5)
expect("draft flag missing", lambda s: s["pull"].pop("draft"), landing.WAIT, 5)
expect("mergeable not worked out yet", edit("pull", mergeable=None), landing.WAIT, 5)
expect("conflicts with main", edit("pull", mergeable=False), landing.VOID, 5)
expect("behind main", edit("compare", behind_by=2), landing.VOID, 5)
report = expect("another base branch", lambda s: s["pull"]["base"].update(ref="release"), landing.VOID, 5)
check(report["conditions"][4]["detail"] == "the pull request targets 'release', not main", "the wrong base is named")
expect("no usable comparison", edit("compare", behind_by=None), "ERROR")
expect("a comparison that says true", edit("compare", behind_by=True), "ERROR")

# --- 7. condition 6: freeze and stand-still ------------------------------------------------
expect("freeze-guard red", set_run("freeze-guard", conclusion="failure"), landing.WAIT)
check(state_of(judge(set_run("freeze-guard", conclusion="failure")), 6) == landing.WAIT, "a red freeze-guard is a stand-still condition too")
report = judge(drop_run("freeze-guard"))
check(report["verdict"] == landing.WAIT and state_of(report, 6) == landing.WAIT and state_of(report, 4) == landing.OK,
      "freeze-guard missing on the commit: WAIT on condition 6")
expect("freeze-guard skipped", set_run("freeze-guard", conclusion="skipped"), landing.WAIT, 6)
expect("the stand-still label", lambda s: s["issue"]["labels"].append({"name": landing.STANDSTILL_LABEL}), landing.WAIT, 6)
expect("the stand-still label as a bare name", lambda s: s["issue"]["labels"].append(landing.STANDSTILL_LABEL), landing.WAIT, 6)
expect("another label", lambda s: s["issue"]["labels"].append({"name": "coordination"}), landing.LAND)
expect("the lead has not confirmed", None, landing.WAIT, 6, no_standstill=False)
expect("no labels in the answer", lambda s: s["issue"].pop("labels"), "ERROR")

# --- 8. VOID wins over WAIT; nothing is concluded without GitHub ---------------------------
report = judge(lambda s: (s["pull"]["head"].update(sha=OTHER), s["reviews"].clear()))
check(report["verdict"] == landing.VOID and state_of(report, 1) == landing.VOID and state_of(report, 3) == landing.WAIT, "VOID wins over WAIT")
check("a new one is needed" in landing.render(report) and "look again later" in landing.render(judge(lambda s: s["reviews"].clear())),
      "VOID and WAIT say what to do next")
expect("a listing that never ends", None, "ERROR", endless=True)
expect("an unexpected pull request answer", lambda s: s.__setitem__("pull", []), "ERROR")
expect("a timestamp without a zone", lambda s: s["comments"][1].update(created_at="2026-12-27T23:58:00"), "ERROR")
expect("an unreadable timestamp", lambda s: s["reviews"][0].update(submitted_at="yesterday"), "ERROR")
expect("check-runs in an unexpected shape", lambda s: s.__setitem__("check_runs", {"x": 1}), "ERROR")

# --- 8b. the second question: may the draft be made ready on the go? (D13) ----------------
READY_CONDITIONS = ["1 head", "2 go", "3 verdict", "4 run", "5 mergeable", "6 standstill", "7 draft"]


def as_draft(s: dict) -> None:
    """The same pull request as a draft: everything but Stage B has run, and the Windows contract is still running."""
    s["pull"]["draft"] = True
    s["check_runs"] = (
        [run(name, 100) for name in ("exact-head-core", "legacy-merge-tree-equivalence", "stage-b-verdict")]
        + [run("stage-b-slices", 100, "skipped")]
        + [run("test / test", 101), run("android-compile", 101), run("test / stage-b-slices", 101, "skipped"),
           run("test / test-windows-tool-isolation", 101, None, status="in_progress")]
        + [run("freeze-guard", 102), run("CodeQL", 900, app=SCANNING)]
    )
    s["workflow_runs"][1].update(status="in_progress", conclusion=None)


def judge_ready(change=None, *, draft: bool = True, no_standstill: bool = True, now: datetime = NOW):
    state = world()
    if draft:
        as_draft(state)
    if change:
        change(state)
    try:
        return landing.ready(PR, SHA, no_standstill=no_standstill, fetch=FakeGitHub(state), now=now)
    except landing.GitHubError as exc:
        return {"verdict": "ERROR", "error": str(exc), "conditions": []}


def expect_ready(label: str, change, verdict: str, number: int | None = None, state: str | None = None, **kwargs) -> dict:
    report = judge_ready(change, **kwargs)
    ok = report["verdict"] == verdict
    if number is not None:
        ok = ok and state_of(report, number) == (state or verdict)
        ok = ok and all(c["state"] == landing.OK for c in report["conditions"] if not c["condition"].startswith(f"{number} "))
    check(ok, f"ready, {label}: {report['verdict']} {[c['state'] for c in report['conditions']]} {report.get('error', '')}")
    return report


report = judge_ready()
check(report["verdict"] == landing.READY and [c["state"] for c in report["conditions"]] == [landing.OK] * 7
      and [c["condition"] for c in report["conditions"]] == READY_CONDITIONS,
      f"a draft with a valid go on an accepting review: READY with the seven conditions of D13 in order ({report})")
check(report["question"] == "ready" and report["tool_made_ready"] is False and report["tool_merged"] is False
      and report["go_review_id"] == 21 and report["review_id"] == 21 and report["review_verdict"] == "ACCEPT" and "checks" not in report,
      "the READY report names the go, the review it was given on and the accepting review, and claims nothing about the checks")
check(report["conditions"][4]["detail"] == "merges cleanly, contains main's tip" and report["conditions"][6]["detail"] == "the pull request is a draft",
      "READY does not call the draft ready: it merges cleanly, and it is a draft")
text = landing.render(report)
check(text.startswith(f"READY  pull request #{PR}  {SHA}") and "This tool does not make it ready, and nothing may land yet." in text,
      "READY is rendered with the commit and the reminder that nothing may land yet")
report = judge(as_draft)
check(report["verdict"] == landing.WAIT and report["question"] == "land" and state_of(report, 5) == landing.WAIT,
      "the same draft asked the first question: WAIT. That answer is not the permission; READY is another question")
# what the reviewer asked for: no verdict, a refusal, a go that was stopped or has run out, a moved head, a conflict, a stand-still
expect_ready("no verdict", lambda s: s["reviews"].clear(), landing.WAIT, 3)
expect_ready("NO-ACCEPT in the review the go names", says(NO), landing.WAIT, 3)
report = judge_ready(lambda s: s["reviews"].append(review(0.5, NO)))
check(report["verdict"] == landing.VOID and state_of(report, 2) == landing.VOID and state_of(report, 3) == landing.WAIT,
      "ready, a NO-ACCEPT after the go: the go is void and the verdict waits")
expect_ready("a newer review without a verdict line", lambda s: s["reviews"].append(review(0.5, "Der er et problem i D3.")), landing.WAIT, 3)
expect_ready("a newer review with no text of its own", lambda s: s["reviews"].append(review(0.5, "")), landing.WAIT, 3)
expect_ready("ACCEPT from another account", lambda s: s["reviews"].__setitem__(0, review(30, ACCEPT, owner=False)), landing.WAIT, 3)
expect_ready("ACCEPT in a review of another commit", lambda s: s["reviews"].__setitem__(0, review(30, ACCEPT, commit=OTHER)), landing.WAIT, 3)
expect_ready("no go", lambda s: s["comments"].pop(), landing.VOID, 2)
expect_ready("a go that was stopped", lambda s: s["comments"].append(comment(1, "LANDING-STOP")), landing.VOID, 2)
expect_ready("a go that has run out", lambda s: s["comments"].__setitem__(1, comment(24 + 1 / 3600, f"LANDING-GO {SHA} review 21 {H21}")), landing.VOID, 2)
expect_ready("a go on another review than the accepting one", lambda s: s["comments"].__setitem__(1, comment(2, f"LANDING-GO {SHA} review 22 {H21}")), landing.VOID, 2)
expect_ready("a go older than the review it names", lambda s: s["reviews"][0].update(submitted_at=at(1)), landing.VOID, 2)
expect_ready("a go without a review", lambda s: s["comments"].__setitem__(1, comment(2, f"LANDING-GO {SHA}")), landing.VOID, 2)
expect_ready("a go without the fingerprint", lambda s: s["comments"].__setitem__(1, comment(2, f"LANDING-GO {SHA} review 21")), landing.VOID, 2)
expect_ready("the review was edited after the go", lambda s: s["reviews"][0].update(body="Rettet.\n\n" + ACCEPTED), landing.VOID, 2)
expect_ready("the go comment was edited", lambda s: s["comments"].__setitem__(1, comment(2, f"LANDING-GO {SHA} review 21 {H21}", edited=1)), landing.VOID, 2)
expect_ready("a comment after the go was edited", lambda s: s["comments"].append(comment(1, "Status.", edited=0.5)), landing.VOID, 2)
expect_ready("a go given in the same second as the review it names", lambda s: s["reviews"][0].update(submitted_at=at(2)), landing.VOID, 2)
expect_ready("a go from another account", lambda s: s["comments"].__setitem__(1, comment(2, f"LANDING-GO {SHA} review 21 {H21}", owner=False)), landing.VOID, 2)
expect_ready("the head has moved", lambda s: s["pull"]["head"].update(sha=OTHER), landing.VOID, 1)
expect_ready("the pull request is closed", edit("pull", state="closed"), landing.VOID, 1)
expect_ready("a conflict with main", edit("pull", mergeable=False), landing.VOID, 5)
expect_ready("behind main", edit("compare", behind_by=1), landing.VOID, 5)
expect_ready("mergeable not worked out yet", edit("pull", mergeable=None), landing.WAIT, 5)
expect_ready("another base branch", lambda s: s["pull"]["base"].update(ref="release"), landing.VOID, 5)
expect_ready("the stand-still label", lambda s: s["issue"]["labels"].append({"name": landing.STANDSTILL_LABEL}), landing.WAIT, 6)
expect_ready("the lead has not confirmed", None, landing.WAIT, 6, no_standstill=False)
expect_ready("freeze-guard red", set_run("freeze-guard", conclusion="failure"), landing.WAIT)
check(state_of(judge_ready(set_run("freeze-guard", conclusion="failure")), 6) == landing.WAIT
      and state_of(judge_ready(set_run("freeze-guard", conclusion="failure")), 4) == landing.WAIT,
      "ready, a red freeze-guard: a stand-still, and a red check on the commit")
expect_ready("freeze-guard missing on the commit", drop_run("freeze-guard"), landing.WAIT, 6)
# the run of the push, and nothing red so far (HANDOFF, lesson 8)
expect_ready("no qualification run on the commit yet", lambda s: s["workflow_runs"].pop(0), landing.WAIT, 4)
report = expect_ready("no workflow run on the commit at all", lambda s: s["workflow_runs"].clear(), landing.WAIT, 4)
check("a draft made ready before that run exists can lose Stage B" in str(report["conditions"]), "the report says why the run has to be there first")
report = expect_ready("a required check is red", set_run("exact-head-core", conclusion="failure"), landing.WAIT, 4)
check("red checks on this commit: exact-head-core" in str(report["conditions"]), "the red check is named")
expect_ready("a check that is not required is red", set_run("CodeQL", conclusion="failure"), landing.WAIT, 4)
report = expect_ready("eight red checks", lambda s: s["check_runs"].extend(run(f"extra-{n}", 900, "failure", app=SCANNING) for n in range(8)), landing.WAIT, 4)
check(report["conditions"][3]["detail"] == "red checks on this commit: extra-0, extra-1, extra-2, extra-3, extra-4, extra-5", "ready: the first six red checks are named")
report = expect_ready("eight workflow runs that did not end green", lambda s: s["workflow_runs"].extend(
    workflow(20 + n, 20 + n, 300 + n, 4, path=f".github/workflows/w{n}.yml", conclusion="failure") for n in range(8)), landing.WAIT, 4)
check(report["conditions"][3]["detail"].startswith("workflow runs that did not end green: ") and report["conditions"][3]["detail"].count("(failure)") == 6,
      f"ready: the first six workflow runs that did not end green are named ({report['conditions'][3]['detail']})")
expect_ready("a cancelled check", set_run("android-compile", conclusion="cancelled"), landing.WAIT, 4)
expect_ready("a workflow run that failed before a job came up", lambda s: s["workflow_runs"][2].update(conclusion="startup_failure"), landing.WAIT, 4)
# a commit status is a check too: check() waits on one that is not green, and ready() must not pass one that is red
report = expect_ready("a red commit status", edit("status", state="failure", total_count=1), landing.WAIT, 4)
check(report["conditions"][3]["detail"] == "commit statuses on this commit are 'failure'", "ready: a red commit status is named as what holds the draft back")
expect_ready("a commit status in error", edit("status", state="error", total_count=2), landing.WAIT, 4)
expect_ready("a commit status of an unknown kind", edit("status", state="weird", total_count=1), landing.WAIT, 4)
expect_ready("a commit status still pending", edit("status", state="pending", total_count=1), landing.READY)
expect_ready("a green commit status", edit("status", state="success", total_count=1), landing.READY)
expect_ready("no commit status at all, whatever the state says", edit("status", state="failure", total_count=0), landing.READY)
check(judge(edit("status", state="failure", total_count=1))["verdict"] == landing.WAIT, "and check() waits on the same red commit status")
expect_ready("checks still running", None, landing.READY)
expect_ready("every check finished", lambda s: (s["check_runs"].__setitem__(7, run("test / test-windows-tool-isolation", 101)),
                                                s["workflow_runs"][1].update(status="completed", conclusion="success")), landing.READY)
# it is a draft that is made ready
expect_ready("not a draft", None, landing.WAIT, 7, draft=False)
report = expect_ready("the draft flag missing", lambda s: s["pull"].pop("draft"), landing.WAIT, 7)
check("GitHub did not say whether the pull request is a draft" in str(report["conditions"]), "a missing draft flag is not read as a draft")
expect_ready("the draft flag as a word", edit("pull", draft="true"), landing.WAIT, 7)
report = judge_ready(lambda s: (s["pull"]["head"].update(sha=OTHER), s["reviews"].clear()))
check(report["verdict"] == landing.VOID and "The draft stays a draft, and nothing lands. The go cannot be used" in landing.render(report),
      "ready: VOID wins over WAIT, and says that the draft stays a draft")
check("The draft stays a draft, and nothing lands. The go stays as it is" in landing.render(judge_ready(lambda s: s["reviews"].clear())),
      "ready: WAIT says that the draft stays a draft")
expect_ready("an unexpected pull request answer", lambda s: s.__setitem__("pull", []), "ERROR")
expect_ready("no labels in the answer", lambda s: s["issue"].pop("labels"), "ERROR")

# --- 8c. the go line is put together by the tool, and only printed -------------------------
def line_for(change=None, sha: str = SHA):
    state = world()
    if change:
        change(state)
    fake = FakeGitHub(state)
    try:
        return (*landing.go_line(PR, sha, fetch=fake), fake.seen)
    except landing.GitHubError as exc:
        return "ERROR", str(exc), fake.seen


state, text, seen = line_for()
check(state == landing.OK and text == f"LANDING-GO {SHA} review 21 {H21}", f"the go line names the commit, the accepting review and the fingerprint of its text ({text})")
check(sorted(set(seen)) == [f"/pulls/{PR}", f"/pulls/{PR}/reviews"], "putting the line together reads the pull request and its reviews, and nothing else")
check(judge(lambda s: s["comments"].__setitem__(1, comment(2, text)))["verdict"] == landing.LAND, "the line the tool prints, written as a comment, is the go the tool accepts")
state, text, _ = line_for(lambda s: s["reviews"].clear())
check(state == landing.WAIT and "LANDING-GO" not in text, f"no go line without a verdict ({state}: {text})")
state, text, _ = line_for(lambda s: s["reviews"].__setitem__(0, review(30, NO, review_id=21)))
check(state == landing.WAIT and "NO-ACCEPT" in text and "LANDING-GO" not in text, "no go line on a refusal")
state, text, _ = line_for(lambda s: s["reviews"].append(review(0.5, "Der er et problem i D3.")))
check(state == landing.WAIT and "LANDING-GO" not in text, "no go line while the newest review has not been read")
state, text, _ = line_for(lambda s: s["reviews"].append(review(0.5, ACCEPT, review_id=23)))
check(state == landing.OK and text == f"LANDING-GO {SHA} review 23 {landing.body_hash(ACCEPT)}", "the go line is for the newest accepting review")
state, text, _ = line_for(lambda s: s["pull"]["head"].update(sha=OTHER))
check(state == landing.VOID and "LANDING-GO" not in text, "no go line for a commit that is not the head")
state, text, _ = line_for(edit("pull", state="closed"))
check(state == landing.VOID and "LANDING-GO" not in text, "no go line for a pull request that is closed")
state, text, _ = line_for(lambda s: s.__setitem__("pull", []))
check(state == "ERROR", "no go line when GitHub gives no usable answer")

# --- 9. the command line -------------------------------------------------------------------
def cli(args, state=None):
    old, out, err = landing.http_fetch, io.StringIO(), io.StringIO()
    landing.http_fetch = FakeGitHub(state if state is not None else world())
    try:
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = landing.main(args)
    finally:
        landing.http_fetch = old
    return code, out.getvalue(), err.getvalue()


RealNow = landing.datetime


class FrozenNow(RealNow):
    @classmethod
    def now(cls, tz=None):
        return NOW


landing.datetime = FrozenNow
base = ["check", "--pr", str(PR), "--sha", SHA]
code, out, _ = cli(base + ["--no-standstill"])
check(code == 0 and out.startswith("LAND "), f"command line: LAND is exit 0 ({code})")
code, out, _ = cli(base)
check(code == 10 and out.startswith("WAIT ") and "--no-standstill" in out, f"command line: without the confirmation it is WAIT, exit 10 ({code})")
moved = world()
moved["pull"]["head"]["sha"] = OTHER
code, out, _ = cli(base + ["--no-standstill"], moved)
check(code == 20 and out.startswith("VOID "), f"command line: VOID is exit 20 ({code})")
code, out, _ = cli(base + ["--no-standstill", "--json"])
check(code == 0 and json.loads(out)["verdict"] == "LAND" and json.loads(out)["tool_merged"] is False, "command line: --json prints the report")
broken = world()
broken["pull"] = "nonsense"
code, out, err = cli(base + ["--no-standstill"], broken)
check(code == 1 and out == "" and err.startswith("no verdict:"), f"command line: no usable answer is exit 1 and no verdict ({code})")
for bad in (["check", "--pr", "0", "--sha", SHA], ["check", "--pr", str(PR), "--sha", SHA[:12]], ["check", "--pr", str(PR), "--sha", SHA.upper()]):
    code, out, err = cli(bad)
    check(code == 2 and out == "" and "unusable arguments" in err, f"command line: {bad[2:]} is refused before GitHub is asked ({code})")
code, out, err = cli(["check", "--pr", "1", "--sha", SHA])
check(code == 1 and "unusable arguments" not in err, f"command line: pull request 1 is a usable number ({code})")
drafted = world()
as_draft(drafted)
ready_args = ["ready", "--pr", str(PR), "--sha", SHA]
code, out, _ = cli(ready_args + ["--no-standstill"], drafted)
check(code == 0 and out.startswith("READY ") and "nothing may land yet" in out, f"command line: READY is exit 0 ({code})")
code, out, _ = cli(ready_args, drafted)
check(code == 10 and out.startswith("WAIT ") and "--no-standstill" in out, f"command line: ready without the confirmation is WAIT, exit 10 ({code})")
code, out, _ = cli(ready_args + ["--no-standstill"])
check(code == 10 and out.startswith("WAIT ") and "nothing to make ready" in out, f"command line: ready on a pull request that is not a draft is WAIT ({code})")
code, out, _ = cli(base + ["--no-standstill"], drafted)
check(code == 10 and out.startswith("WAIT ") and "READY" not in out, f"command line: check on a draft is WAIT and never says READY ({code})")
code, out, _ = cli(ready_args + ["--no-standstill", "--json"], drafted)
answer = json.loads(out)
check(code == 0 and answer["verdict"] == "READY" and answer["question"] == "ready" and answer["tool_made_ready"] is False and answer["tool_merged"] is False,
      "command line: ready --json prints the report")
code, out, err = cli(["ready", "--pr", str(PR), "--sha", SHA[:12]])
check(code == 2 and out == "" and "unusable arguments" in err, f"command line: ready refuses a short commit id before GitHub is asked ({code})")
code, out, err = cli(["go-line", "--pr", str(PR), "--sha", SHA])
check(code == 0 and out == f"LANDING-GO {SHA} review 21 {H21}\n" and err == "", f"command line: go-line prints the line and nothing else, exit 0 ({code})")
unread = world()
unread["reviews"].clear()
code, out, err = cli(["go-line", "--pr", str(PR), "--sha", SHA], unread)
check(code == 10 and out.startswith("WAIT  no go line: ") and "LANDING-GO" not in out, f"command line: go-line without a verdict prints no line, exit 10 ({code})")
code, out, err = cli(["go-line", "--pr", str(PR), "--sha", SHA], moved)
check(code == 20 and out.startswith("VOID  no go line: ") and "LANDING-GO" not in out, f"command line: go-line for a moved head prints no line, exit 20 ({code})")
code, out, err = cli(["go-line", "--pr", str(PR), "--sha", SHA], broken)
check(code == 1 and out == "" and err.startswith("no verdict:"), f"command line: go-line with no usable answer is exit 1 ({code})")
code, out, err = cli(["go-line", "--pr", str(PR), "--sha", SHA[:12]])
check(code == 2 and out == "" and "unusable arguments" in err, f"command line: go-line refuses a short commit id ({code})")
landing.datetime = RealNow
proc = subprocess.run([sys.executable, str(ROOT / "scripts" / "landing_go.py"), "check", "--pr", "0", "--sha", SHA],
                      capture_output=True, text=True, timeout=60)
check(proc.returncode == 2 and proc.stdout == "" and "unusable arguments" in proc.stderr, f"run as a program, it returns its exit code ({proc.returncode})")

# --- 9b. the one real request: a token only raises the limit, and no answer is no verdict --
TOKEN = "t0ken-that-must-never-be-printed"
seen_headers: list[dict] = []


class Loopback(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        seen_headers.append({k.lower(): v for k, v in self.headers.items()})
        if self.path == "/missing":
            self.send_response(404)
            self.end_headers()
            return
        body = b"not json" if self.path == "/garbage" else json.dumps({"path": self.path}).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


server = ThreadingHTTPServer(("127.0.0.1", 0), Loopback)
threading.Thread(target=server.serve_forever, daemon=True).start()
base_url = f"http://127.0.0.1:{server.server_address[1]}"
saved = {name: os.environ.pop(name, None) for name in ("GITHUB_TOKEN", "GH_TOKEN")}
try:
    check(landing.http_fetch(base_url + "/x") == {"path": "/x"} and "authorization" not in seen_headers[-1], "without a token the request carries none")
    check(seen_headers[-1].get("accept") == "application/vnd.github+json", "the request asks for GitHub's JSON")
    os.environ["GH_TOKEN"] = " " + TOKEN + "\n"
    landing.http_fetch(base_url + "/x")
    check(seen_headers[-1].get("authorization") == "Bearer " + TOKEN, "GH_TOKEN is used when it is there")
    os.environ["GITHUB_TOKEN"] = "the-other-one"
    landing.http_fetch(base_url + "/x")
    check(seen_headers[-1].get("authorization") == "Bearer the-other-one", "GITHUB_TOKEN comes first")
    for path, word in (("/missing", "404"), ("/garbage", "could not be read")):
        try:
            landing.http_fetch(base_url + path)
            check(False, f"{path} must not give an answer")
        except landing.GitHubError as exc:
            check(word in str(exc) and TOKEN not in str(exc) and "the-other-one" not in str(exc), f"{path}: no usable answer, and no token in the message ({exc})")
    closed = socket.socket()
    closed.bind(("127.0.0.1", 0))
    dead = f"http://127.0.0.1:{closed.getsockname()[1]}/x"
    closed.close()
    try:
        landing.http_fetch(dead)
        check(False, "a closed port must not give an answer")
    except landing.GitHubError as exc:
        check("could not be read" in str(exc), f"a closed port is no usable answer ({exc})")
finally:
    server.shutdown()
    for name, value in saved.items():
        os.environ.pop(name, None)
        if value is not None:
            os.environ[name] = value

# --- 10. it only reads, and it asks for the repository's own names -------------------------
fake = FakeGitHub(world())
landing.check(PR, SHA, no_standstill=True, fetch=fake, now=NOW)
check(sorted(set(fake.seen)) == sorted(["/actions/runs", "/branches/main", f"/commits/{SHA}/check-runs", f"/commits/{SHA}/status",
                                        f"/compare/{TIP}...{SHA}", f"/issues/{PR}/comments", f"/issues/{landing.COORDINATION_ISSUE}",
                                        f"/pulls/{PR}", f"/pulls/{PR}/reviews"]), f"the nine reads and nothing else ({sorted(set(fake.seen))})")
drafted = world()
as_draft(drafted)
fake_ready = FakeGitHub(drafted)
landing.ready(PR, SHA, no_standstill=True, fetch=fake_ready, now=NOW)
check(sorted(set(fake_ready.seen)) == sorted(set(fake.seen)), "ready makes the same nine reads and nothing else")
source = code_of(ROOT / "scripts" / "landing_go.py")
check(source.count("urllib.request.Request(") == 1 and "urllib.request.Request(url, headers=headers)" in source
      and "data=" not in source and "method=" not in source, "the one request the tool makes has no body and no method: it only reads")
check("subprocess" not in source and "os.system" not in source, "the tool starts no other program")
qualification = code_of(ROOT / ".github" / "workflows" / "exact-head-qualification.yml")
check(f"\n  {landing.STAGE_B_VERDICT}:\n" in qualification and "\n  stage-b-slices:\n" in qualification,
      "the Stage B names are jobs of the qualification workflow")
slices_workflow = code_of(ROOT / ".github" / "workflows" / "_stage_b_slices.yml")
check("\n  stage-b-admission:\n" in slices_workflow
      and landing.STAGE_B_ADMISSION == "stage-b-slices / stage-b-admission", "the admission job is a job of the Stage B slices")
matrix = slices_workflow.split("\n  stage-b-shard:\n", 1)[1].split("\n    steps:\n", 1)[0]
check(re.findall(r"^          - name: (\S+)$", matrix, flags=re.MULTILINE) == list(landing.STAGE_B_SHARDS) and len(set(landing.STAGE_B_SHARDS)) == 8
      and "    name: stage-b-${{ matrix.name }}\n" in matrix and sorted(landing.STAGE_B_SHARD_CHECKS) == sorted(SHARDS),
      "the eight shards the tool asks for are the matrix of the Stage B workflow, under the names GitHub gives their checks")
check((ROOT / landing.QUALIFICATION_WORKFLOW).is_file() and landing.QUALIFICATION_WORKFLOW == QUALIFICATION and landing.RUN_GREEN == {"success", "skipped"},
      "the qualification workflow is the file that holds the Stage B jobs; a run is green as success or as all skipped")
check(f"\n  {landing.FREEZE_GUARD}:\n" in code_of(ROOT / ".github" / "workflows" / "freeze-guard.yml"), "freeze-guard is the freeze workflow's job")
check(landing.MAX_GO_AGE == timedelta(hours=24) and landing.BASE_BRANCH == "main" and landing.REPOSITORY == "Ternedal/ModelRig"
      and landing.OWNER_ASSOCIATION == "OWNER" and landing.STANDSTILL_LABEL == "main-standstill" and landing.COORDINATION_ISSUE == 2275
      and landing.CLOCK_SKEW == timedelta(minutes=5) and landing.MAX_PAGES == 20 and landing.HTTP_TIMEOUT_SECONDS == 20,
      "the limits and names are the ADR's")

print(f"{passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
