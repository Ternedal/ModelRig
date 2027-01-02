#!/usr/bin/env python3
"""ADR-SYS-006: the go before green is adopted, and the documents say the same thing.

From 29/12 HANDOFF allowed the word ``Kør merge <fuld sha> når grøn`` while the decision
record called itself a draft that was not adopted. Two texts that say different things
about when something may land are worse than either of them. Held here:

  * HANDOFF gives the word, says what makes a verdict count, and says what happens to a
    draft; the place that describes a landing points to it,
  * the decision record says it is adopted, carries the owner's answers and D1 to D13,
    and no longer calls itself a draft; the index of documents says the same,
  * the three lines the documents name are the lines the tool reads, and only in the
    form the documents give: a line of its own, from the owner's account, on the commit,
  * what D13 leans on: the tool says WAIT for a draft, and making it ready does not
    touch the go,
  * the label of D12 is the one the tool looks for.

Run: python3 tests/workflow_landing_go_adopted.py
"""
from __future__ import annotations

import importlib.util
import sys
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
SPEC = importlib.util.spec_from_file_location("landing_go", ROOT / "scripts" / "landing_go.py")
G = importlib.util.module_from_spec(SPEC)
sys.modules["landing_go"] = G
SPEC.loader.exec_module(G)

passed = failed = 0


def check(cond: bool, label: str) -> None:
    global passed, failed
    if cond:
        passed += 1
        print(f"  PASS: {label}")
    else:
        failed += 1
        print(f"  FAIL: {label}")


def text_of(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def one_line(text: str) -> str:
    return " ".join(text.split())


SHA = "a" * 40
OTHER = "b" * 40

print("1. HANDOFF")
handoff = one_line(text_of(ROOT / "HANDOFF.md"))
word = 'Ordet må også gives, før kørslen er grøn: "`Kør merge <fuld sha> når grøn`".'
check(handoff.count(word) == 1, "HANDOFF gives the word for a go before green, once")
rule = handoff[handoff.index(word):handoff.index(word) + 700] if word in handoff else ""
check("når betingelserne i ADR-SYS-006 D3 holder på præcis den sha, og ellers ikke" in rule and "Flytter headet sig, er klartegnet bortfaldet." in rule,
      "the lead lands only when the conditions of D3 hold on that commit, and a moved head ends the go")
check("Dommen tæller i den ordning kun, når ChatGPT's review af netop den commit bærer linjen `LANDING-VERDICT ACCEPT <fuld sha>`; review-blokken beder om den." in rule,
      "a verdict counts only with the fixed line, and the review block asks for it")
check("Er PR'en en kladde, gør lead'en den klar, når dommen foreligger (ADR-SYS-006 D13)." in rule, "a draft is made ready by the lead when the verdict is there (D13)")
check("Sessionen slår altid headet op via API, før den skriver en sha" in rule, "and the rule that the head is looked up, never remembered, still follows")
check('lander på Anders\' "`Kør merge <fuld sha>`" (også givet på forhånd som "`Kør merge <fuld sha> når grøn`", §3)' in handoff, "the description of a landing points to the word given beforehand")
check("Landing på `main` sker kun på Anders' eksplicitte ord" in handoff, "a landing still takes the owner's explicit word")

print("2. the decision record and the index")
adr = text_of(ROOT / "docs" / "system" / "ADR-SYS-006_GO_BEFORE_GREEN.md")
flat = one_line(adr)
check(adr.count("**Status:**") == 1 and "**Status:** VEDTAGET ved landingen af denne ændring på `main`, på Anders' `Kør merge`." in adr, "the record says it is adopted, by the landing of the change on the owner's word")
check("ikke vedtaget" not in adr and "UDKAST" not in adr and "landinger følger HANDOFF, ikke dette udkast" not in adr, "and no longer calls itself a draft that landings do not follow")
check(all(adr.count(f"**D{n}. ") == 1 for n in range(1, 14)) and f"**D14. " not in adr, "it holds D1 to D13, each once")
check("**D13. Klartegnet dækker, at en kladde gøres klar.**" in adr and "flytter ikke headet, så klartegnet består" in flat, "D13: the go covers making a draft ready, and that does not end the go")
answers = [line for line in adr.splitlines() if line.startswith("| Q")]
check([line.split("|")[1].strip() for line in answers] == ["Q1", "Q2", "Q3", "Q4", "Q5", "Q6", "Q7", "Q8", "Q9 (nyt)"] and all(line.split("|")[3].strip() for line in answers),
      "the owner's nine choices are listed, each with an answer or a recommendation")
check("| # | Valg | Svar |" in adr and answers[-1].split("|")[3].strip().startswith("Anbefaling:"), "Q1 to Q8 are answers; Q9, which is new, is still a recommendation")
check("24 timer" in answers[0] and "Før er tilladt" in answers[1] and "Label" in answers[6], "the answers are the ones the tool is built on: 24 hours, before ACCEPT is allowed, a label")
check("har stået i HANDOFF §3 siden 29-12-2026" in flat and "De to tekster sagde altså hver sit" in flat, "the record says plainly that HANDOFF and the draft said different things from 29/12")
index = text_of(ROOT / "docs" / "README.md")
entry = [line for line in index.splitlines() if "ADR-SYS-006_GO_BEFORE_GREEN.md" in line]
check(len(entry) == 1 and "vedtaget" in entry[0] and "udkast" not in entry[0], "the index of documents lists it once, as adopted")
tool_head = text_of(ROOT / "scripts" / "landing_go.py").splitlines()[1]
test_head = text_of(HERE / "workflow_landing_go.py").splitlines()[1]
check(tool_head.startswith('"""ADR-SYS-006: ') and test_head.startswith('"""ADR-SYS-006: '), "the tool and its test no longer say draft in their first line")

print("3. the three lines are the ones the tool reads")
check(all(name in flat for name in ("`LANDING-GO <fuld sha>`", "`LANDING-STOP`", "`LANDING-VERDICT ACCEPT <fuld sha>`", "`LANDING-VERDICT NO-ACCEPT <fuld sha>`")), "the record names the three lines")
now = datetime(2027, 1, 2, 12, 0, tzinfo=timezone.utc)


def comment(body: str, who: str = "OWNER", at: str = "2027-01-02T11:00:00Z") -> dict:
    return {"id": 1, "body": body, "author_association": who, "created_at": at}


def review(body: str, who: str = "OWNER", commit: str = SHA) -> dict:
    return {"id": 7, "body": body, "author_association": who, "commit_id": commit, "state": "COMMENTED", "submitted_at": "2027-01-02T11:30:00Z"}


check(G.judge_go([comment(f"Anders' ord 2/1 kl. 12:00.\nLANDING-GO {SHA}")], SHA, now)[0] == G.OK, "LANDING-GO with the full commit id on a line of its own is a go")
check(G.judge_go([comment(f"`LANDING-GO {SHA}`")], SHA, now)[0] == G.VOID and G.judge_go([comment(f"**LANDING-GO {SHA}**")], SHA, now)[0] == G.VOID
      and G.judge_go([comment(f"Kør merge {SHA} når grøn")], SHA, now)[0] == G.VOID, "in backticks, in bold, or as the owner's sentence alone it is not")
check(G.judge_go([comment(f"LANDING-GO {SHA}", who="CONTRIBUTOR")], SHA, now)[0] == G.VOID and G.judge_go([comment(f"LANDING-GO {OTHER}")], SHA, now)[0] == G.VOID,
      "nor from another account, nor for another commit")
check(G.judge_go([comment(f"LANDING-GO {SHA}"), comment("LANDING-STOP", at="2027-01-02T11:10:00Z")], SHA, now)[0] == G.VOID, "LANDING-STOP after it takes the go away")
check(G.judge_go([comment(f"LANDING-GO {SHA}", at="2027-01-01T11:00:00Z")], SHA, now)[0] == G.VOID and G.MAX_GO_AGE.total_seconds() == 24 * 3600, "a go is good for 24 hours (Q1)")
check(G.judge_verdict([review(f"Ingen blokerende fund.\n\nLANDING-VERDICT ACCEPT {SHA}")], SHA)[0] == G.OK, "LANDING-VERDICT ACCEPT with the full commit id on a line of its own is the verdict")
today = f"### ACCEPT — PR #1\n\nIngen blokerende fund.\n\n**ACCEPT — `{SHA}`**"
check(G.judge_verdict([review(today)], SHA)[0] == G.WAIT, "a review in the form used until now, without the line, is not: the tool waits")
check(G.judge_verdict([review(f"**LANDING-VERDICT ACCEPT {SHA}**")], SHA)[0] == G.WAIT and G.judge_verdict([review(f"`LANDING-VERDICT ACCEPT {SHA}`")], SHA)[0] == G.WAIT
      and G.judge_verdict([review(f"LANDING-VERDICT ACCEPT `{SHA}`")], SHA)[0] == G.WAIT, "in bold or in backticks the line does not count")
check(G.judge_verdict([review(f"LANDING-VERDICT ACCEPT {SHA}", commit=OTHER)], SHA)[0] == G.WAIT and G.judge_verdict([review(f"LANDING-VERDICT ACCEPT {SHA}", who="NONE")], SHA)[0] == G.WAIT,
      "nor in a review of another commit, nor from another account")
check(G.judge_verdict([review(f"LANDING-VERDICT NO-ACCEPT {SHA}")], SHA)[0] == G.WAIT, "LANDING-VERDICT NO-ACCEPT is not an accept")

print("4. what D13 leans on, and the label of D12")
draft = {"base": {"ref": "main"}, "draft": True, "mergeable": True}
check(G.judge_mergeable(draft, 0) == (G.WAIT, "the pull request is a draft"), "for a draft the tool says WAIT, not VOID: the go stands while the draft is made ready")
check(G.judge_mergeable(dict(draft, draft=False), 0)[0] == G.OK, "and the same pull request made ready passes that condition")
open_pull = {"merged": False, "state": "open", "head": {"sha": SHA}}
check(G.judge_head(open_pull, SHA)[0] == G.OK and G.judge_head(dict(open_pull, head={"sha": OTHER}), SHA)[0] == G.VOID, "the go holds while the head is the commit of the go, and is void when the head has moved (D2)")
check(G.STANDSTILL_LABEL == "main-standstill" and "`main-standstill`" in adr and G.COORDINATION_ISSUE == 2275, "the label of D12 is the one the tool looks for, on #2275")
check(G.EXIT == {G.LAND: 0, G.WAIT: 10, G.VOID: 20}, "the tool's three answers end 0, 10 and 20")

print(f"\n===== LANDING GO ADOPTED: {passed} passed, {failed} failed =====")
sys.exit(1 if failed else 0)
