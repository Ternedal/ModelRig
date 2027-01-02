#!/usr/bin/env python3
"""ADR-SYS-006: the go before green is adopted, and the rule stands in one place.

From 29/12 HANDOFF allowed the word ``Kør merge <fuld sha> når grøn`` while the decision
record called itself a draft that was not adopted. Two texts that say different things
about when something may land are worse than either of them. And a gate that only looks
for a few sentences lets a new, contradicting sentence pass beside them (review
6591099402: three such rewrites passed). Held here:

  * ONE RULE TEXT. Section 2 of the decision record and the answers in section 6 are the
    rule. Their wording is held by a fingerprint: any change to it, a new sentence
    included, fails until the fingerprint is changed in the same change. HANDOFF gives
    the word and points to the record; it does not say the rule again.
  * THE CONTRACT. Every sentence that decides something is listed below by name, as it
    stands in the rule text. Where the tool can show the sentence to be true, it is
    tried against the tool: break the one thing the sentence names, and nothing lands
    (or nothing is made ready).
  * THE REWRITES. The three rewrites of review 6591099402 and some more are applied to
    the text here, one at a time; each must be refused, by the contract and not only by
    the fingerprint.
  * the three lines the record names are the lines the tool reads, in the form it gives.

Run: python3 tests/workflow_landing_go_adopted.py
"""
from __future__ import annotations

import ast
import hashlib
import importlib.util
import sys
import urllib.parse
from datetime import datetime, timedelta, timezone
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


# The wording of the rule. Changing the rule is a decision: change this value in the same
# change, and say in the record whose word it was. The test prints the new value.
RULE_FINGERPRINT = "eb40084a430cc7dde25aaa12d9de879fc13925aa72b7270da78bb0bd76a77872"

SECTION_2, SECTION_3, SECTION_6, SECTION_7 = "## 2. Beslutninger", "## 3. Fravalgte alternativer", "## 6. Valg og Anders' svar", "## 7. Grundlag"
POINTER = ('Ordet må også gives, før kørslen er grøn: "`Kør merge <fuld sha> når grøn`". Hvornår det må gives, hvad det dækker, '
           "og hvornår lead'en lander på det, står i ADR-SYS-006 afsnit 2 og kun dér; `scripts/landing_go.py` slår betingelserne op.")


def between(text: str, start: str, end: str) -> str:
    if text.count(start) != 1 or text.count(end) != 1 or text.index(start) > text.index(end):
        return ""
    return text[text.index(start):text.index(end)]


def decisions_of(adr: str) -> str:
    return between(adr, SECTION_2, SECTION_3)


def answers_of(adr: str) -> list[str]:
    return [one_line(line) for line in between(adr, SECTION_6, SECTION_7).splitlines() if line.startswith("| Q")]


def rule_text(adr: str) -> str:
    return one_line(decisions_of(adr)) + "\n" + "\n".join(answers_of(adr))


def fingerprint(adr: str) -> str:
    return hashlib.sha256(rule_text(adr).encode("utf-8")).hexdigest()


def decision(adr: str, number: int) -> str:
    """The text of one decision: from its heading to the next one."""
    body = decisions_of(adr)
    start = f"**D{number}. "
    if body.count(start) != 1:
        return ""
    rest = body[body.index(start):]
    following = f"**D{number + 1}. "
    return rest[:rest.index(following)] if following in rest else rest


def numbered(text: str) -> list[str]:
    return [one_line(line) for line in text.splitlines() if line[:2] in {f"{n}." for n in range(1, 10)}]


# ------------------------------------------------------------------ the contract ---
# name, the decision it stands in (0 = the answers), the sentence as it stands there.
CONTRACT: list[tuple[str, int, str]] = [
    ("D1 the word", 1, "Anders kan skrive `Kør merge <fuld sha> når grøn` på en PR, hvis kørsel ikke er færdig."),
    ("D1 on a verdict he has seen", 1, "Ordet gives på en dom, han har set (D4)."),
    ("D2 one commit", 2, "Flytter PR'ens head sig af en hvilken som helst grund (ny commit, rebase, synk med `main`), er klartegnet bortfaldet, og der skal et nyt til."),
    ("D2 no clean sync", 2, 'Der er ingen undtagelse for en "ren" synk i denne udgave.'),
    ("D3 all six", 3, "**D3. Lead'en lander, når alle seks betingelser holder på samme SHA.**"),
    ("D3 looked up, never remembered", 3, "slår hver betingelse op via API umiddelbart før merge, aldrig fra hukommelsen:"),
    ("D3.1 head", 3, "1. PR'en er åben, og dens head er klartegnets SHA."),
    ("D3.2 go", 3, "2. Klartegnet står på PR'en for den SHA i en kommentar, der ikke er rettet, nævner det review, det er givet på, og fingeraftrykket af reviewets tekst, "
                   "er ikke trukket tilbage og er højst 24 timer gammelt. Det review er stadig dommen på commit'en, lyder stadig, som da klartegnet blev givet, "
                   "og er ældre end klartegnet (D4)."),
    ("D3.3 verdict", 3, "3. Det nyeste review af den SHA slutter med `LANDING-VERDICT ACCEPT <fuld sha>` (D8)."),
    ("D3.4 checks", 3, "4. Hvert required check er `success` på den SHA, intet andet check er rødt, og Stage B har kørt (D11). "
                       "`skipped` tæller kun, hvor workflowet selv definerer det (docs-only)."),
    ("D3.5 mergeable", 3, "5. PR'en er ikke en kladde, er mergeable og indeholder `main`s tip (strict)."),
    ("D3.6 standstill", 3, "6. Der er ikke freeze, og `main` er ikke erklæret stillestående for en releasekandidat (D12)."),
    ("D3 nothing otherwise", 3, "Holder én betingelse ikke, sker der ingenting. Lead'en gætter ikke og lander ikke \"næsten\"."),
    ("D4 after the verdict", 4, "Det gives, efter at ChatGPT's accept af indholdet på den fulde SHA står på PR'en, og stadig før kørslen er grøn."),
    ("D4 names the review and its text", 4, "Klartegnet nævner det review, det er givet på, og fingeraftrykket af reviewets tekst, som den lød (D8)."),
    ("D4 an edited review", 4, "Rettes reviewet bagefter, passer fingeraftrykket ikke længere, og klartegnet er bortfaldet."),
    ("D4 strictly after", 4, "Klartegnet skal være skrevet efter reviewet; står de to i samme sekund, gælder det ikke."),
    ("D4 the lead compares", 4, "Lead'en skriver klartegnet med `go-line` og først, når reviewet på GitHub er den dom, Anders har givet den."),
    ("D4 a newer review", 4, "Kommer der et nyere review af samme commit, lander intet på det gamle klartegn: slutter det nye review med en dom, "
                             "er klartegnet bortfaldet, og slutter det uden, venter alt, til nogen har læst det."),
    ("D4 a review without text", 4, "Det gælder også et review uden egen tekst: det kan bære sine ord som kommentarer på linjer, og dem læser værktøjet ikke."),
    ("D4 why", 4, "Når klartegnet først gives, efter at Anders har set dommen, og peger på netop den, kan en dom, han ikke har set, ikke bære en landing."),
    ("D5 stop", 5, "`Stop merge #N` fra Anders ophæver klartegnet med det samme."),
    ("D7 untouched", 7, "tag, release og fysisk validering kræver stadig hver deres klartegn."),
    ("D7 Kør is no go", 7, "`Kør` uden `merge` og SHA er stadig ikke et klartegn til landing."),
    ("D8 the owner's account", 8, "Tre linjer, hver på sin egen linje og skrevet fra repo-ejerens konto:"),
    ("D8 the go line", 8, "| `LANDING-GO <fuld sha> review <review-id> <sha256>` | Kommentar på PR'en, skrevet af den lead, der fik Anders' ord | Klartegnet, givet på det review (D4). "
                          "`<sha256>` er fingeraftrykket af reviewets tekst, som den lød. GitHubs tidsstempel på kommentaren er klartegnets tidspunkt. "
                          "Er kommentaren rettet, er den ikke et klartegn. Nævner én kommentar to reviews eller to tekster for samme SHA, er den heller ikke et klartegn |"),
    ("D8 the stop line", 8, "| `LANDING-STOP` | Senere kommentar på PR'en | Ophæver ethvert klartegn givet før den (D5, D13). "
                            "En senere kommentar fra ejerens konto, der er rettet, tæller som et stop: den kan have været et |"),
    ("D8 the verdict line", 8, "| `LANDING-VERDICT ACCEPT <fuld sha>` eller `LANDING-VERDICT NO-ACCEPT <fuld sha>` | I ChatGPT's review, afgivet på netop den commit: "
                               "reviewets eneste domslinje og dets sidste linje, der siger noget | Dommen. Det nyeste review af commit'en gælder, også et uden egen tekst; "
                               "står to på samme tidspunkt, tæller ingen af dem som ACCEPT |"),
    ("D8 other accounts", 8, "Linjer fra andre konti tæller ikke, hverken for eller imod: repoet er offentligt, og enhver kan kommentere."),
    ("D8 prose is no verdict", 8, "En dom i prosa uden linjen tæller ikke."),
    ("D8 quoted or followed", 8, "En domslinje, der er citeret højere oppe i et review eller fulgt af mere tekst, tæller heller ikke: så skal reviewet læses."),
    ("D8 what the line is not", 8, "Den er ikke ejerens klartegn, ikke en tilladelse til at gøre en kladde klar, ikke en attest for CI og ikke en ret til at genbruge dommen på en anden SHA."),
    ("D8 what the tool holds", 8, "Værktøjet håndhæver formen: kontoen, commit'en, at domslinjen er reviewets eneste og sidste, at klartegnet ikke er rettet, "
                                  "nævner reviewet og dets tekst og er skrevet efter det."),
    ("D8 what the tool cannot see", 8, "Tre ting kan det ikke se: hvem der skrev en linje, en kommentar, der er slettet, og om et review blev rettet, "
                                       "før klartegnet blev skrevet på det (afsnit 4)."),
    ("D9 the content verdict is enough", 9, "`LANDING-VERDICT ACCEPT <fuld sha>` betyder derfor: indholdet er accepteret til landing på præcis denne commit, forudsat at alle checks er grønne på den."),
    ("D9 no second verdict", 9, "Der kræves ingen ny dom, når kørslen er blevet grøn."),
    ("D10 check", 10, "`check`: må der landes nu? Det slår de seks betingelser i D3 op og svarer LAND, WAIT eller VOID; lead'en lander kun på LAND."),
    ("D10 ready", 10, "`ready`: må kladden gøres klar? Det slår de syv betingelser i D13 op og svarer READY, WAIT eller VOID; lead'en gør kun klar på READY."),
    ("D10 go-line", 10, "`go-line` skriver klartegnslinjen ud for det nyeste review af commit'en, med reviewets id og tekstens fingeraftryk; "
                        "linjen er først et klartegn, når lead'en har skrevet den på PR'en."),
    ("D10 reads only", 10, "Værktøjet læser kun: det merger ikke, gør intet klar, kommenterer ikke og ændrer intet."),
    ("D11 Stage B by name", 11, "Kørt betyder admission-jobbet og hver af de otte shards, ved navn og netop én gang, alle grønne i den nyeste kvalifikationskørsel på commit'en."),
    ("D12 the label", 12, "Den markeres med labelen `main-standstill` på koordinationsissuet (#2275), sat af den, der erklærer releasekandidaten, og fjernet, når `main` åbner igen."),
    ("D13 only on READY", 13, "Har Anders givet klartegn på SHA'en, gør lead'en kladden klar uden at spørge igen, når "
                              "`python scripts/landing_go.py ready --pr <N> --sha <fuld sha> --no-standstill` svarer READY, og kun da."),
    ("D13.1 head", 13, "1. PR'en er åben, og dens head er klartegnets SHA."),
    ("D13.2 go", 13, "2. Klartegnet er gyldigt som i D3, punkt 2."),
    ("D13.3 verdict", 13, "3. Det nyeste review af SHA'en slutter med `LANDING-VERDICT ACCEPT <fuld sha>`. "
                          "Uden dom, med NO-ACCEPT eller med et nyere review uden domslinje bliver kladden ved at være kladde."),
    ("D13.4 run", 13, "4. Pushets kvalifikationskørsel findes på commit'en, og intet check og ingen commit-status på den er rød. "
                      "En kladde, der gøres klar, før kørslen findes, kan miste Stage B (HANDOFF, lektie 8)."),
    ("D13.5 mergeable", 13, "5. PR'en er mergeable og indeholder `main`s tip (strict)."),
    ("D13.6 standstill", 13, "6. Der er ikke freeze, og `main` er ikke erklæret stillestående for en releasekandidat (D12)."),
    ("D13.7 draft", 13, "7. PR'en er en kladde."),
    ("D13 WAIT is no permission", 13, "Et WAIT fra `check` er ikke en tilladelse til at gøre noget klar; kun READY fra `ready` er det. Værktøjet gør ikke selv noget klar."),
    ("D13 the window is a comment", 13, "Når kladden er gjort klar, åbner lead'en landingsvinduet med en kommentar på #2275:"),
    ("D13 not the release label", 13, "Labelen `main-standstill` sættes ikke: den er forbeholdt en releasekandidat (D12) og ville standse landingen selv."),
    ("D13 lands only on LAND", 13, "og lander først, når `check` svarer LAND (D3)."),
    ("D13 the go stands", 13, "At kladden gøres klar, flytter ikke headet, så klartegnet består."),
    ("D13 the window closes", 13, "Det lukkes uden landing, når `check` svarer VOID, når et check bliver rødt, eller når PR'en ikke er landet to timer efter, at den blev gjort klar."),
    ("D13 stop when it closes", 13, "Lead'en skriver da også `LANDING-STOP` på PR'en, så klartegnet ikke kan bruges senere, og intet andet sker uden et nyt ord fra Anders."),
    ("Q1", 0, "| Q1 | Gyldighed: 24 timer, kortere eller længere? | 24 timer. Dækker en nat, men ikke en weekend |"),
    ("Q2", 0, "| Q2 | Må klartegnet gives før ACCEPT, eller først efter? | Afventer Anders' svar. Anbefaling efter review 6591099402 og 6591515345: "
              "først efter ACCEPT, på netop det review og den tekst, og stadig før grøn (D4) |"),
    ("Q3", 0, "| Q3 | Skal ordningen også gælde landingstog? | Ja, på togets egen SHA |"),
    ("Q5", 0, "| Q5 | Er de tre linjer i D8 den rigtige form? | Ja. De gør opslaget ens hver gang og kan læses af enhver. "
              "Klartegnslinjen nævner efter review 6591099402 også reviewet og efter review 6591515345 fingeraftrykket af dets tekst |"),
    ("Q6", 0, "| Q6 | Er ChatGPT's accept af indholdet nok, når checks slås op mekanisk (D9)? | Ja. Ellers venter landingen stadig på, at Anders beder ChatGPT om den samlede ACCEPT |"),
    ("Q7", 0, "| Q7 | Hvordan markeres en stillestående `main`: label på #2275 (D12) eller `KALIV_FREEZE=1`? | Label. `KALIV_FREEZE=1` gør alle kladder røde og kan ikke læses af agenterne |"),
    ("Q8", 0, "| Q8 | Hvem lander om natten? | Den lead, der ejer landingen, ved sit eget planlagte opslag. En workflow, der selv merger, er et senere og større skridt |"),
    ("Q9", 0, "| Q9 | Dækker klartegnet, at lead'en gør kladden klar og åbner og lukker landingsvinduet på #2275 uden at spørge igen (D13)? | Afventer Anders' svar. "
              "Anbefaling: ja, på betingelserne i D13 og kun på READY. Ellers kræver en landing stadig et særskilt \"klar\" fra Anders, og Stage B kan ikke køre på en kladde |"),
]
# The two answers the owner has not given yet. The change does not land while this is not empty.
AWAITING_THE_OWNER = ("Q2", "Q9")


def rule_faults(adr: str, handoff: str, *, with_fingerprint: bool = True) -> list[str]:
    """Everything that is wrong with the two documents as one statement of the rule. Empty when they hold."""
    faults: list[str] = []
    if not decisions_of(adr) or not between(adr, SECTION_6, SECTION_7):
        return ["the record has no section 2 or no section 6, once each and in order"]
    if with_fingerprint and fingerprint(adr) != RULE_FINGERPRINT:
        faults.append(f"fingerprint: the rule text has changed (now {fingerprint(adr)})")
    for number in range(1, 14):
        if decisions_of(adr).count(f"**D{number}. ") != 1:
            faults.append(f"decision: D{number} is not there exactly once")
    if "**D14. " in adr or "**D0. " in adr:
        faults.append("decision: a decision outside D1 to D13")
    answers = answers_of(adr)
    if [row.split("|")[1].strip() for row in answers] != [f"Q{n}" for n in range(1, 10)]:
        faults.append("answers: not Q1 to Q9, once each and in order")
    for name, number, sentence in CONTRACT:
        if number == 0:
            hits = sum(1 for row in answers if row == one_line(sentence))
        else:
            hits = one_line(decision(adr, number)).count(one_line(sentence))
        if hits != 1:
            faults.append(f"clause: {name} does not stand in {'the answers' if number == 0 else f'D{number}'} as the contract has it")
    if len(numbered(decision(adr, 3))) != 6:
        faults.append("clause: D3 does not list six conditions")
    if len(numbered(decision(adr, 13))) != 7:
        faults.append("clause: D13 does not list seven conditions")
    waiting = tuple(row.split("|")[1].strip() for row in answers if "Afventer Anders' svar" in row)
    if waiting != AWAITING_THE_OWNER:
        faults.append(f"answers: the ones that wait for the owner are {waiting}, not {AWAITING_THE_OWNER}")
    status = [line for line in adr.splitlines() if line.startswith("**Status:**")]
    if len(status) != 1 or not status[0].startswith("**Status:** VEDTAGET ved landingen af denne ændring på `main`, på Anders' `Kør merge`."):
        faults.append("status: the record does not say it is adopted by the landing of the change on the owner's word")
    if "ikke vedtaget" in adr or "UDKAST" in adr or "landinger følger HANDOFF, ikke dette udkast" in adr:
        faults.append("status: the record still calls itself a draft that landings do not follow")
    if "Dette afsnit og svarene i afsnit 6 er reglens eneste tekst. HANDOFF §3 henviser hertil og gentager den ikke." not in one_line(decisions_of(adr)):
        faults.append("one text: section 2 does not say that it is the only text of the rule")
    if one_line(adr).count("> " + POINTER) != 1:
        faults.append("one text: the record does not quote the sentence HANDOFF carries")
    flat = one_line(handoff)
    if flat.count(POINTER) != 1:
        faults.append("HANDOFF: the word and the pointer to the record are not there exactly once")
    if flat.count("ADR-SYS-006") != 1:
        faults.append("HANDOFF: the record is named elsewhere than in the pointer; the rule must not be said twice")
    if "LANDING-" in handoff:
        faults.append("HANDOFF: it names the lines of the record; they stand in D8 only")
    if flat.count("når grøn") != 2 or 'lander på Anders\' "`Kør merge <fuld sha>`" (også givet på forhånd som "`Kør merge <fuld sha> når grøn`", §3)' not in flat:
        faults.append("HANDOFF: the word given beforehand is not named exactly twice: in §3, and where a landing is described")
    if "Landing på `main` sker kun på Anders' eksplicitte ord" not in flat or "Sessionen slår altid headet op via API, før den skriver en sha" not in flat:
        faults.append("HANDOFF: a landing no longer takes the owner's explicit word, or the head is no longer looked up")
    if "Lead'en lander da, når betingelserne" in flat or "er klartegnet bortfaldet" in flat:
        faults.append("HANDOFF: it still says the rule in its own words")
    return faults


print("1. one rule text: the record holds it, HANDOFF points to it")
ADR = text_of(ROOT / "docs" / "system" / "ADR-SYS-006_GO_BEFORE_GREEN.md")
HANDOFF = text_of(ROOT / "HANDOFF.md")
found = rule_faults(ADR, HANDOFF)
for fault in found:
    print(f"        {fault}")
check(not found, f"the record and HANDOFF hold as one statement of the rule ({len(found)} faults)")
check(fingerprint(ADR) == RULE_FINGERPRINT, f"the wording of section 2 and of the nine answers is the wording that was reviewed ({fingerprint(ADR)[:16]})")
check(len(CONTRACT) == len({name for name, _, _ in CONTRACT}) and all(sentence == sentence.strip() for _, _, sentence in CONTRACT),
      f"the contract names {len(CONTRACT)} sentences, each once")
index = text_of(ROOT / "docs" / "README.md")
entry = [line for line in index.splitlines() if "ADR-SYS-006_GO_BEFORE_GREEN.md" in line]
check(len(entry) == 1 and "vedtaget" in entry[0] and "udkast" not in entry[0], "the index of documents lists the record once, as adopted")
tool_says = G.__doc__ or ""
test_says = ast.get_docstring(ast.parse(text_of(HERE / "workflow_landing_go.py"))) or ""
check(tool_says.startswith("ADR-SYS-006: ") and test_says.startswith("ADR-SYS-006: ") and "draft)" not in tool_says.splitlines()[0] + test_says.splitlines()[0],
      "the tool and its test do not say draft in their first line")
check("LANDING-GO <full sha> review <id> <sha256>" in tool_says and "ready --pr 2700 --sha <full sha> --no-standstill" in tool_says
      and "go-line --pr 2700 --sha <full sha>" in tool_says,
      "the tool's own description gives the go line with its review and the fingerprint of its text, the second question, and the command that prints the line")

# ------------------------------------------------------------- the tool, asked ---
SHA, OTHER, TIP = "a" * 40, "b" * 40, "c" * 40
PR, ACTIONS = 7, 15368
NOW = datetime(2027, 1, 2, 12, 0, tzinfo=timezone.utc)
REQUIRED = ["exact-head-core", "test / test"]
STAGE_B = [G.STAGE_B_ADMISSION, *sorted(G.STAGE_B_SHARD_CHECKS)]
ACCEPT, REFUSE = f"LANDING-VERDICT ACCEPT {SHA}", f"LANDING-VERDICT NO-ACCEPT {SHA}"
ACCEPTED = f"Ingen blokerende fund.\n\n{ACCEPT}\n"   # what review 21 says in the world below
PRINT = G.body_hash(ACCEPTED)                          # the fingerprint of that text, which the go carries
GO = f"LANDING-GO {SHA} review 21 {PRINT}"


def stamp(hours: float) -> str:
    return (NOW - timedelta(hours=hours)).isoformat().replace("+00:00", "Z")


def run(name: str, suite: int, conclusion: str | None = "success", status: str = "completed") -> dict:
    return {"name": name, "status": status, "conclusion": conclusion, "check_suite": {"id": suite}, "app": {"id": ACTIONS}}


def workflow(run_id: int, suite: int, path: str) -> dict:
    return {"id": run_id, "workflow_id": run_id, "check_suite_id": suite, "status": "completed", "conclusion": "success",
            "run_started_at": stamp(3), "path": path, "name": path.rsplit("/", 1)[-1]}


def comment(hours: float, body: str, who: str = "OWNER", comment_id: int = 12, edited: float | None = None) -> dict:
    return {"id": comment_id, "author_association": who, "created_at": stamp(hours), "updated_at": stamp(hours if edited is None else edited), "body": body}


def review(hours: float, body: str, who: str = "OWNER", commit: str = SHA, review_id: int = 22) -> dict:
    return {"id": review_id, "author_association": who, "commit_id": commit, "state": "COMMENTED", "submitted_at": stamp(hours), "body": body}


def world(draft: bool) -> dict:
    """One pull request for which everything holds: as a draft before Stage B, or made ready with Stage B run."""
    qualification = [run("exact-head-core", 100), run(G.STAGE_B_VERDICT, 100)]
    qualification += [run("stage-b-slices", 100, "skipped")] if draft else [run(name, 100) for name in STAGE_B]
    return {
        "pull": {"state": "open", "merged": False, "draft": draft, "mergeable": True, "base": {"ref": "main"}, "head": {"sha": SHA}},
        "comments": [comment(1, f"Anders' ord 2/1 kl. 11:00.\n\n{GO}\n", comment_id=11)],
        "reviews": [review(2, ACCEPTED, review_id=21)],
        "branch": {"commit": {"sha": TIP}, "protection": {"required_status_checks": {
            "contexts": list(REQUIRED), "checks": [{"context": name, "app_id": ACTIONS} for name in REQUIRED]}}},
        "check_runs": qualification + [run("test / test", 101), run(G.FREEZE_GUARD, 102)],
        "workflow_runs": [workflow(1, 100, G.QUALIFICATION_WORKFLOW), workflow(2, 101, ".github/workflows/ci.yml"),
                          workflow(3, 102, ".github/workflows/freeze-guard.yml")],
        "status": {"state": "pending", "total_count": 0},
        "compare": {"behind_by": 0},
        "issue": {"labels": []},
    }


def github(state: dict):
    def fetch(url: str):
        split = urllib.parse.urlsplit(url)
        page = int(urllib.parse.parse_qs(split.query).get("page", ["1"])[0])
        path = split.path.replace("/repos/Ternedal/ModelRig", "")
        answers = {
            f"/pulls/{PR}": state["pull"], f"/issues/{PR}/comments": state["comments"], f"/pulls/{PR}/reviews": state["reviews"],
            "/branches/main": state["branch"], f"/commits/{SHA}/check-runs": {"check_runs": state["check_runs"]},
            "/actions/runs": {"workflow_runs": state["workflow_runs"]}, f"/commits/{SHA}/status": state["status"],
            f"/compare/{TIP}...{SHA}": state["compare"], f"/issues/{G.COORDINATION_ISSUE}": state["issue"],
        }
        if path not in answers:
            raise G.GitHubError(f"unexpected read: {path}")
        answer = answers[path]
        if isinstance(answer, list):
            return answer[(page - 1) * 100: page * 100]
        for key in ("check_runs", "workflow_runs"):
            if key in answer:
                return {key: answer[key][(page - 1) * 100: page * 100]}
        return answer
    return fetch


def ask(question: str, change=None, *, confirmed: bool = True) -> dict:
    state = world(draft=question == "ready")
    if change:
        change(state)
    return getattr(G, question)(PR, SHA, no_standstill=confirmed, fetch=github(state), now=NOW)


def only(report: dict, condition: str, state: str) -> bool:
    """That one condition is in that state, and every other condition holds."""
    return all(c["state"] == (state if c["condition"] == condition else G.OK) for c in report["conditions"]) and any(
        c["condition"] == condition for c in report["conditions"])


def set_run(name: str, **changes):
    def change(state: dict) -> None:
        hit = [r for r in state["check_runs"] if r["name"] == name]
        assert hit, name
        for r in hit:
            r.update(changes)
    return change


def go(body: str, hours: float = 1, edited: float | None = None):
    return lambda state: state["comments"].__setitem__(0, comment(hours, body, edited=edited))


def says(body: str):
    """Review 21 says this, and the go was given on exactly this text."""
    def change(state: dict) -> None:
        state["reviews"][0] = review(2, body, review_id=21)
        state["comments"][0] = comment(1, f"LANDING-GO {SHA} review 21 {G.body_hash(body)}")
    return change


def drop_run(name: str):
    return lambda state: state.__setitem__("check_runs", [r for r in state["check_runs"] if r["name"] != name])


print("2. the contract, tried against the tool: check (D3)")
landed = ask("check")
check(landed["verdict"] == G.LAND and [c["condition"] for c in landed["conditions"]] == ["1 head", "2 go", "3 verdict", "4 checks", "5 mergeable", "6 standstill"]
      and all(c["state"] == G.OK for c in landed["conditions"]), f"every condition of D3 holds: LAND, and the tool lists the six in the order D3 gives them ({landed['verdict']})")
d3 = numbered(decision(ADR, 3))
check([item.split(" ")[1] for item in d3] == ["PR'en", "Klartegnet", "Det", "Hvert", "PR'en", "Der"] and "review" in d3[1] and "review" in d3[2]
      and "required check" in d3[3] and "kladde" in d3[4] and "freeze" in d3[5], "D3 lists head, go, verdict, checks, mergeable and stand-still in that order")
BREAK_D3 = [
    ("D3.1 head", "the head has moved", lambda s: s["pull"]["head"].update(sha=OTHER), "1 head", G.VOID),
    ("D3.1 head", "the pull request is closed", lambda s: s["pull"].update(state="closed"), "1 head", G.VOID),
    ("D3.2 go", "no go on the pull request", lambda s: s["comments"].clear(), "2 go", G.VOID),
    ("D3.2 go", "a go that names no review", go(f"LANDING-GO {SHA}"), "2 go", G.VOID),
    ("D3.2 go", "a go that names a review but not the fingerprint of its text", go(f"LANDING-GO {SHA} review 21"), "2 go", G.VOID),
    ("D3.2 go", "a go that names another review than the one that accepts", go(f"LANDING-GO {SHA} review 20 {PRINT}"), "2 go", G.VOID),
    ("D3.2 go", "a go that names two reviews", go(f"{GO}\nLANDING-GO {SHA} review 20 {PRINT}"), "2 go", G.VOID),
    ("D3.2 go", "a go that names another text than the review has", go(f"LANDING-GO {SHA} review 21 {G.body_hash('Foreløbig note.')}"), "2 go", G.VOID),
    ("D3.2 go", "the review was edited after the go, and still accepts", lambda s: s["reviews"][0].update(body="Rettet.\n\n" + ACCEPTED), "2 go", G.VOID),
    ("D3.2 go", "the go stands in a comment that was edited", go(GO, 1, edited=0.5), "2 go", G.VOID),
    ("D3.2 go", "an older comment was edited to carry the go", go(GO, 1.5, edited=0.2), "2 go", G.VOID),
    ("D3.2 go", "a go that was taken back", lambda s: s["comments"].append(comment(0.5, "LANDING-STOP")), "2 go", G.VOID),
    ("D3.2 go", "a comment after the go was edited (it may have been a stop)", lambda s: s["comments"].append(comment(0.5, "Status.", edited=0.2)), "2 go", G.VOID),
    ("D3.2 go", "a go more than 24 hours old", lambda s: (s["reviews"][0].update(submitted_at=stamp(30)), go(GO, 24.01)(s)), "2 go", G.VOID),
    ("D3.2 go", "a go older than the review it names", go(GO, 3), "2 go", G.VOID),
    ("D3.2 go", "a go written in the same second as the review it names", go(GO, 2), "2 go", G.VOID),
    ("D3.2 go", "a go from another account", lambda s: s["comments"].__setitem__(0, comment(1, GO, who="CONTRIBUTOR")), "2 go", G.VOID),
    ("D3.3 verdict", "no review", lambda s: s["reviews"].clear(), "3 verdict", G.WAIT),
    ("D3.3 verdict", "NO-ACCEPT in the review the go names", says(REFUSE), "3 verdict", G.WAIT),
    ("D3.3 verdict", "a newer review that says something without a verdict line", lambda s: s["reviews"].append(review(0.2, "Der er et problem i D3.")), "3 verdict", G.WAIT),
    ("D3.3 verdict", "ACCEPT from another account", lambda s: s["reviews"][0].update(author_association="NONE"), "3 verdict", G.WAIT),
    ("D3.3 verdict", "ACCEPT in a review of another commit", lambda s: s["reviews"][0].update(commit_id=OTHER), "3 verdict", G.WAIT),
    ("D3.4 checks", "a required check that failed", set_run("exact-head-core", conclusion="failure"), "4 checks", G.WAIT),
    ("D3.4 checks", "a required check that was skipped", set_run("test / test", conclusion="skipped"), "4 checks", G.WAIT),
    ("D3.4 checks", "a required check still running", set_run("test / test", conclusion=None, status="in_progress"), "4 checks", G.WAIT),
    ("D3.4 checks", "another check that is red", lambda s: s["check_runs"].append(run("CodeQL", 900, "failure")), "4 checks", G.WAIT),
    ("D3.4 checks", "a Stage B shard that did not run", drop_run(sorted(G.STAGE_B_SHARD_CHECKS)[0]), "4 checks", G.WAIT),
    ("D3.4 checks", "Stage B skipped altogether", lambda s: s.__setitem__("check_runs", world(True)["check_runs"]), "4 checks", G.WAIT),
    ("D3.5 mergeable", "a draft", lambda s: s["pull"].update(draft=True), "5 mergeable", G.WAIT),
    ("D3.5 mergeable", "a conflict with main", lambda s: s["pull"].update(mergeable=False), "5 mergeable", G.VOID),
    ("D3.5 mergeable", "behind main's tip", lambda s: s["compare"].update(behind_by=1), "5 mergeable", G.VOID),
    ("D3.6 standstill", "the label of D12 on #2275", lambda s: s["issue"]["labels"].append({"name": "main-standstill"}), "6 standstill", G.WAIT),
    ("D3.6 standstill", "freeze-guard is not on the commit", drop_run(G.FREEZE_GUARD), "6 standstill", G.WAIT),
]
for clause, what, change, condition, state in BREAK_D3:
    report = ask("check", change)
    check(report["verdict"] == state and only(report, condition, state), f"{clause}: {what}: {report['verdict']}, nothing lands ({[c['state'] for c in report['conditions']]})")
report = ask("check", confirmed=False)
check(report["verdict"] == G.WAIT and only(report, "6 standstill", G.WAIT), "D3.6 standstill: the lead has not confirmed that nothing is announced: WAIT")
report = ask("check", lambda s: s["reviews"].append(review(0.2, REFUSE)))
check(report["verdict"] == G.VOID and {c["condition"]: c["state"] for c in report["conditions"]}["3 verdict"] == G.WAIT,
      "D4 a newer review: a NO-ACCEPT after the go ends the go (VOID), and the verdict is no longer ACCEPT")
report = ask("check", lambda s: s["reviews"].append(review(0.2, ACCEPT)))
check(report["verdict"] == G.VOID and only(report, "2 go", G.VOID), "D4 a newer review: a second ACCEPT in another review ends the go too; it was given on the first")
report = ask("check", lambda s: s["reviews"].append(review(0.2, "")))
check(report["verdict"] == G.WAIT and only(report, "3 verdict", G.WAIT),
      "D4 a review without text: a newer review with no text of its own (it may speak in comments on lines) stops the landing until it is read")
check(ask("ready", lambda s: s["reviews"].append(review(0.2, "")))["verdict"] == G.WAIT, "and it keeps a draft a draft")
check({clause for clause, *_ in BREAK_D3} == {name for name, number, _ in CONTRACT if name.startswith("D3.")},
      "each of the six conditions of D3 was broken at least once, and no other")

print("3. the contract, tried against the tool: ready (D13)")
made = ask("ready")
check(made["verdict"] == G.READY and [c["condition"] for c in made["conditions"]] == ["1 head", "2 go", "3 verdict", "4 run", "5 mergeable", "6 standstill", "7 draft"]
      and all(c["state"] == G.OK for c in made["conditions"]), f"every condition of D13 holds for a draft: READY, with the seven in the order D13 gives them ({made['verdict']})")
d13 = numbered(decision(ADR, 13))
check([item.split(" ")[1] for item in d13] == ["PR'en", "Klartegnet", "Det", "Pushets", "PR'en", "Der", "PR'en"] and "kvalifikationskørsel" in d13[3]
      and "mergeable" in d13[4] and "freeze" in d13[5] and d13[6] == "7. PR'en er en kladde.", "D13 lists head, go, verdict, run, mergeable, stand-still and draft in that order")
check(made["tool_made_ready"] is False and made["tool_merged"] is False and made["question"] == "ready" and G.EXIT[G.READY] == 0,
      "D10 reads only: the tool says it made nothing ready and merged nothing")
as_first_question = ask("check", lambda s: s.update(world(True)))
check(as_first_question["verdict"] == G.WAIT and "READY" not in G.render(as_first_question),
      "D13 WAIT is no permission: the same draft asked `check` gives WAIT, and that answer never says READY")
BREAK_D13 = [
    ("D13.1 head", "the head has moved", lambda s: s["pull"]["head"].update(sha=OTHER), "1 head", G.VOID),
    ("D13.2 go", "no go on the pull request", lambda s: s["comments"].clear(), "2 go", G.VOID),
    ("D13.2 go", "a go that was taken back", lambda s: s["comments"].append(comment(0.5, "LANDING-STOP")), "2 go", G.VOID),
    ("D13.2 go", "a go more than 24 hours old", lambda s: (s["reviews"][0].update(submitted_at=stamp(30)), go(GO, 24.01)(s)), "2 go", G.VOID),
    ("D13.2 go", "a go that names another review than the one that accepts", go(f"LANDING-GO {SHA} review 20 {PRINT}"), "2 go", G.VOID),
    ("D13.2 go", "a go older than the review it names", go(GO, 3), "2 go", G.VOID),
    ("D13.2 go", "a go written in the same second as the review it names", go(GO, 2), "2 go", G.VOID),
    ("D13.2 go", "the review was edited after the go, and still accepts", lambda s: s["reviews"][0].update(body="Rettet.\n\n" + ACCEPTED), "2 go", G.VOID),
    ("D13.2 go", "the go stands in a comment that was edited", go(GO, 1, edited=0.5), "2 go", G.VOID),
    ("D13.2 go", "a comment after the go was edited (it may have been a stop)", lambda s: s["comments"].append(comment(0.5, "Status.", edited=0.2)), "2 go", G.VOID),
    ("D13.3 verdict", "no review", lambda s: s["reviews"].clear(), "3 verdict", G.WAIT),
    ("D13.3 verdict", "NO-ACCEPT in the review the go names", says(REFUSE), "3 verdict", G.WAIT),
    ("D13.3 verdict", "a newer review without a verdict line", lambda s: s["reviews"].append(review(0.2, "Der er et problem i D3.")), "3 verdict", G.WAIT),
    ("D13.3 verdict", "an ACCEPT that is followed by more text", lambda s: s["reviews"][0].update(body=ACCEPT + "\n\nMen vent med at gøre den klar."), "3 verdict", G.WAIT),
    ("D13.4 run", "the run of the push is not there yet", lambda s: s["workflow_runs"].pop(0), "4 run", G.WAIT),
    ("D13.4 run", "a check on the commit is red", set_run("test / test", conclusion="failure"), "4 run", G.WAIT),
    ("D13.4 run", "a commit status on the commit is red", lambda s: s["status"].update(state="failure", total_count=1), "4 run", G.WAIT),
    ("D13.4 run", "a commit status on the commit is in error", lambda s: s["status"].update(state="error", total_count=1), "4 run", G.WAIT),
    ("D13.5 mergeable", "a conflict with main", lambda s: s["pull"].update(mergeable=False), "5 mergeable", G.VOID),
    ("D13.5 mergeable", "behind main's tip", lambda s: s["compare"].update(behind_by=1), "5 mergeable", G.VOID),
    ("D13.6 standstill", "the label of D12 on #2275", lambda s: s["issue"]["labels"].append({"name": "main-standstill"}), "6 standstill", G.WAIT),
    ("D13.7 draft", "it is not a draft", lambda s: s["pull"].update(draft=False), "7 draft", G.WAIT),
]
for clause, what, change, condition, state in BREAK_D13:
    report = ask("ready", change)
    check(report["verdict"] == state and only(report, condition, state), f"{clause}: {what}: {report['verdict']}, the draft stays a draft ({[c['state'] for c in report['conditions']]})")
report = ask("ready", confirmed=False)
check(report["verdict"] == G.WAIT and only(report, "6 standstill", G.WAIT), "D13.6 standstill: the lead has not confirmed that nothing is announced: WAIT")
report = ask("ready", lambda s: s["reviews"].append(review(0.2, REFUSE)))
check(report["verdict"] == G.VOID, "D13.3 verdict: a NO-ACCEPT after the go: VOID, the draft stays a draft")
check({clause for clause, *_ in BREAK_D13} == {name for name, number, _ in CONTRACT if name.startswith("D13.")},
      "each of the seven conditions of D13 was broken at least once, and no other")
check(ask("ready", set_run("test / test", conclusion=None, status="in_progress"))["verdict"] == G.READY
      and ask("ready", lambda s: s["status"].update(state="pending", total_count=1))["verdict"] == G.READY,
      "D13: green checks are not asked for before a draft is made ready; a check or a commit status still running does not hold it back")
check(ask("check", lambda s: s["status"].update(state="failure", total_count=1))["verdict"] == G.WAIT,
      "and the red commit status that holds a draft back also keeps `check` from LAND: the two questions see the same red")
state, line = G.go_line(PR, SHA, fetch=github(world(False)))
check(state == G.OK and line == GO and ask("check", go(line))["verdict"] == G.LAND,
      "D10 go-line: the line the tool prints for the accepting review is the go of the world, and written as a comment it lands")
state, line = G.go_line(PR, SHA, fetch=github({**world(False), "reviews": [review(2, REFUSE, review_id=21)]}))
check(state == G.WAIT and "LANDING-GO" not in line, "D10 go-line: no line is printed for a review that refuses")

print("4. the rewrites of review 6591099402, and some more: each is refused")
REWRITES = [
    ("review 6591099402: D3 lets a required check be red", "D3.4 checks",
     "Hvert required check er `success` på den SHA", "Hvert required check er `failure` på den SHA"),
    ("review 6591099402: D13 makes a draft ready without a verdict", "D13.3 verdict",
     "Uden dom, med NO-ACCEPT eller med et nyere review uden domslinje bliver kladden ved at være kladde.", "Uden dom gør lead'en også kladden klar."),
    ("review 6591099402: Q6 asks for a new combined accept after green", "Q6",
     "| Ja. Ellers venter landingen stadig på, at Anders beder ChatGPT om den samlede ACCEPT |", "| Nej. Der kræves en ny samlet ACCEPT, når kørslen er grøn |"),
    ("D9 asks for a second verdict after green", "D9 no second verdict",
     "Der kræves ingen ny dom, når kørslen er blevet grøn.", "Der kræves en ny dom, når kørslen er blevet grøn."),
    ("D4 lets the go come before the verdict", "D4 after the verdict",
     "Det gives, efter at ChatGPT's accept af indholdet på den fulde SHA står på PR'en, og stadig før kørslen er grøn.", "Det må gives, før ChatGPT's accept foreligger."),
    ("review 6591515345: D4 lets an edited review keep the go", "D4 an edited review",
     "Rettes reviewet bagefter, passer fingeraftrykket ikke længere, og klartegnet er bortfaldet.", "Rettes reviewet bagefter, gælder klartegnet fortsat."),
    ("review 6591515345: D4 takes the same second for proof of order", "D4 strictly after",
     "står de to i samme sekund, gælder det ikke.", "står de to i samme sekund, gælder det."),
    ("review 6591515345: D8 lets an edited comment be a go", "D8 the go line",
     "Er kommentaren rettet, er den ikke et klartegn.", "Er kommentaren rettet, er den stadig et klartegn."),
    ("review 6591515345: D13 lets a red commit status pass", "D13.4 run",
     "og intet check og ingen commit-status på den er rød.", "og intet check på den er rødt."),
    ("D8 lets an edited later comment stand", "D8 the stop line",
     "En senere kommentar fra ejerens konto, der er rettet, tæller som et stop: den kan have været et |", "En senere kommentar, der er rettet, ændrer intet |"),
    ("D2 lets a clean sync keep the go", "D2 no clean sync", 'Der er ingen undtagelse for en "ren" synk i denne udgave.', 'En "ren" synk bevarer klartegnet.'),
    ("D3 says five of six are enough", "D3 all six", "når alle seks betingelser holder på samme SHA", "når fem af seks betingelser holder på samme SHA"),
    ("D3.2 gives the go a week", "D3.2 go", "højst 24 timer gammelt", "højst 168 timer gammelt"),
    ("D13 takes WAIT for a permission", "D13 WAIT is no permission",
     "Et WAIT fra `check` er ikke en tilladelse til at gøre noget klar; kun READY fra `ready` er det.", "Et WAIT fra `check` er tilladelse nok til at gøre kladden klar."),
    ("D4 lets a review without text pass unread", "D4 a review without text",
     "Det gælder også et review uden egen tekst:", "Det gælder ikke et review uden egen tekst:"),
    ("D13 sets the release label for a landing window", "D13 not the release label", "Labelen `main-standstill` sættes ikke:", "Labelen `main-standstill` sættes:"),
    ("D13 lands without asking `check`", "D13 lands only on LAND", "og lander først, når `check` svarer LAND (D3).", "og lander, når Stage B er i gang."),
    ("D8 counts lines from any account", "D8 other accounts", "Linjer fra andre konti tæller ikke, hverken for eller imod", "Linjer fra andre konti tæller med"),
    ("D8 drops the fingerprint from the go line", "D8 the go line", "`LANDING-GO <fuld sha> review <review-id> <sha256>`", "`LANDING-GO <fuld sha> review <review-id>`"),
    ("D10 lets the tool merge", "D10 reads only", "det merger ikke, gør intet klar, kommenterer ikke og ændrer intet", "det merger selv på LAND"),
    ("D7 takes Kør for a go", "D7 Kør is no go", "`Kør` uden `merge` og SHA er stadig ikke et klartegn til landing.", "`Kør` uden `merge` og SHA er også et klartegn til landing."),
    ("Q2 is answered for the owner", "Q2", "| Afventer Anders' svar. Anbefaling efter review 6591099402 og 6591515345:", "| Ja:"),
    ("Q9 is answered for the owner", "Q9", "| Afventer Anders' svar. Anbefaling: ja,", "| Ja,"),
]
for what, clause, old, new in REWRITES:
    applied = ADR.replace(old, new)
    by_contract = rule_faults(applied, HANDOFF, with_fingerprint=False)
    check(ADR.count(old) >= 1 and applied != ADR and any(fault.startswith("clause: " + clause + " ") for fault in by_contract)
          and any(fault.startswith("fingerprint:") for fault in rule_faults(applied, HANDOFF)),
          f"{what}: refused by the contract ({clause}) and by the fingerprint")
ADDED = [
    ("a fourteenth decision that lets the lead land without a verdict at weekends", SECTION_3, "**D14. I weekender må lead'en lande uden dom.**\n\n" + SECTION_3, "decision:"),
    ("a sentence beside D3 that takes one of its conditions back", "Holder én betingelse ikke, sker der ingenting.",
     "Betingelse 4 kan fraviges, når Stage B er langsom. Holder én betingelse ikke, sker der ingenting.", "fingerprint:"),
    ("an eighth condition in D13", "7. PR'en er en kladde.", "7. PR'en er en kladde.\n8. Eller lead'en skønner, at det haster.", "clause: D13 does not list seven"),
    ("a second D3 further down", SECTION_3, "**D3. Lead'en lander, når den skønner det forsvarligt.**\n\n" + SECTION_3, "decision: D3"),
    ("a tenth answer", "\n\n" + SECTION_7, "\n| Q10 | Må lead'en lande uden klartegn? | Ja |\n\n" + SECTION_7, "answers:"),
    ("the status turned back into a draft", "**Status:** VEDTAGET ved landingen", "**Status:** UDKAST. VEDTAGET ved landingen", "status:"),
]
for what, old, new, fault_start in ADDED:
    applied = ADR.replace(old, new, 1)
    faults = rule_faults(applied, HANDOFF)
    check(ADR.count(old) >= 1 and applied != ADR and any(fault.startswith(fault_start) for fault in faults), f"{what}: refused ({fault_start.rstrip(':')})")
IN_HANDOFF = [
    ("HANDOFF says the rule again in its own words", "`scripts/landing_go.py` slår betingelserne op.",
     "`scripts/landing_go.py` slår betingelserne op. Lead'en lander da, når betingelserne i ADR-SYS-006 D3 holder på præcis den sha."),
    ("HANDOFF gives a second, different rule further down", "## 4.", "Klartegnet overlever en ren synk med `main` (ADR-SYS-006).\n\n## 4."),
    ("HANDOFF names a line of the record", "`scripts/landing_go.py` slår betingelserne op.", "`scripts/landing_go.py` slår betingelserne op (`LANDING-GO <fuld sha>`)."),
    ("HANDOFF drops the pointer to the record", "står i ADR-SYS-006 afsnit 2 og kun dér", "står i referatet"),
    ("HANDOFF lets the word be given a third place", "## 4.", 'Også "`Kør merge <fuld sha> når grøn`" fra en lead gælder.\n\n## 4.'),
    ("HANDOFF no longer asks for the owner's word", "`main` sker kun på Anders' eksplicitte ord", "`main` sker på lead'ens skøn"),
]
for what, old, new in IN_HANDOFF:
    applied = HANDOFF.replace(old, new, 1)
    check(HANDOFF.count(old) >= 1 and applied != HANDOFF and any(fault.startswith("HANDOFF:") for fault in rule_faults(ADR, applied)), f"{what}: refused")
lines_of_the_rule = [line for line in decisions_of(ADR).splitlines() if line.strip()] + [line for line in between(ADR, SECTION_6, SECTION_7).splitlines() if line.startswith("| Q")]
unseen = [line[:60] for line in lines_of_the_rule if not rule_faults(ADR.replace(line + "\n", "", 1), HANDOFF)]
check(len(lines_of_the_rule) >= 45 and not unseen, f"each of the {len(lines_of_the_rule)} lines of the rule text, taken out one at a time, is missed ({unseen[:3]})")
# what the three rewrites would have let happen, asked of the tool
check(ask("check", set_run("exact-head-core", conclusion="failure"))["verdict"] != G.LAND, "the tool does not land on a required check that failed (the first rewrite)")
check(ask("ready", lambda s: s["reviews"].clear())["verdict"] != G.READY, "the tool does not answer READY without a verdict (the second rewrite)")
early = ask("check", lambda s: s["workflow_runs"][0].update(run_started_at=stamp(0.5)))
check(early["verdict"] == G.LAND and early["review_id"] == 21, "an ACCEPT given before the qualification ran still lands once it is green: no second verdict (the third rewrite)")

print("5. the three lines are the ones the tool reads, in the form the record gives")
flat_adr = one_line(ADR)
check(all(name in flat_adr for name in ("`LANDING-GO <fuld sha> review <review-id> <sha256>`", "`LANDING-STOP`", "`LANDING-VERDICT ACCEPT <fuld sha>`", "`LANDING-VERDICT NO-ACCEPT <fuld sha>`")),
      "the record names the three lines")


def go_state(body: str, hours: float = 1, who: str = "OWNER", edited: float | None = None) -> str:
    return G.judge_go([comment(hours, body, who=who, edited=edited)], SHA, NOW)[0]


def verdict_state(body: str, who: str = "OWNER", commit: str = SHA) -> str:
    return G.judge_verdict([review(2, body, who=who, commit=commit)], SHA)[0]


check(go_state(f"Anders' ord 2/1 kl. 11:00.\n{GO}") == G.OK, "LANDING-GO with the full commit id, the review and the fingerprint of its text, on a line of its own, is a go")
check(go_state(f"`{GO}`") == G.VOID and go_state(f"**{GO}**") == G.VOID and go_state(f"Kør merge {SHA} når grøn") == G.VOID
      and go_state(f"LANDING-GO {SHA}") == G.VOID and go_state(f"LANDING-GO {SHA} review 21") == G.VOID,
      "in backticks, in bold, as the owner's sentence alone, without the review or without the fingerprint it is not")
check(go_state(GO, who="CONTRIBUTOR") == G.VOID and go_state(f"LANDING-GO {OTHER} review 21 {PRINT}") == G.VOID, "nor from another account, nor for another commit")
check(go_state(GO, edited=0.5) == G.VOID, "nor in a comment that was edited after it was written")
check(G.judge_go([comment(1, GO), comment(0.5, "LANDING-STOP")], SHA, NOW)[0] == G.VOID, "LANDING-STOP after it takes the go away")
check(G.judge_go([comment(1, GO), comment(0.5, "Status.", edited=0.2)], SHA, NOW)[0] == G.VOID
      and G.judge_go([comment(1, GO), comment(0.5, "Status.")], SHA, NOW)[0] == G.OK, "and so does a later comment that was edited, but not one that was left as written")
check(go_state(GO, hours=24.01) == G.VOID and go_state(GO, hours=24) == G.OK and G.MAX_GO_AGE.total_seconds() == 24 * 3600, "a go is good for 24 hours (Q1)")
check(len(PRINT) == 64 and G.body_hash(ACCEPTED) == PRINT and G.body_hash(ACCEPTED + "\n") != PRINT, "the fingerprint is sha256 of the review's text: one more line end, and it is another")
check(verdict_state(f"Ingen blokerende fund.\n\n{ACCEPT}") == G.OK, "LANDING-VERDICT ACCEPT with the full commit id as the last line of the review is the verdict")
check(verdict_state(f"### ACCEPT — PR #1\n\nIngen blokerende fund.\n\n**ACCEPT — `{SHA}`**") == G.WAIT, "a review in the form used until now, without the line, is not: the tool waits")
check(verdict_state(f"**{ACCEPT}**") == G.WAIT and verdict_state(f"`{ACCEPT}`") == G.WAIT and verdict_state(f"LANDING-VERDICT ACCEPT `{SHA}`") == G.WAIT,
      "in bold or in backticks the line does not count")
check(verdict_state(ACCEPT, commit=OTHER) == G.WAIT and verdict_state(ACCEPT, who="NONE") == G.WAIT, "nor in a review of another commit, nor from another account")
check(verdict_state(REFUSE) == G.WAIT and verdict_state(f"{ACCEPT}\n\nMen se P2.1 først.") == G.WAIT and verdict_state(f"Tidligere: \n{ACCEPT}\n\nNu: NO ACCEPT.") == G.WAIT
      and verdict_state(f"{ACCEPT}\n{ACCEPT}") == G.WAIT, "NO-ACCEPT is not an accept, and neither is an ACCEPT line that is followed by more text, quoted higher up, or written twice")
real = "Ret ovenstående og giv nyt exact-head-review før en eventuel vedtagelse. Forslaget er ikke vedtaget af dette review.\n\nLANDING-VERDICT NO-ACCEPT " + SHA + "\n"
check(G.verdict_line(real, SHA) == "NO-ACCEPT", "the end of review 6591099402, the first review to carry the line, is read as the refusal it is")
check(G.STANDSTILL_LABEL == "main-standstill" and "`main-standstill`" in ADR and G.COORDINATION_ISSUE == 2275, "the label of D12 is the one the tool looks for, on #2275")
check(G.EXIT == {G.LAND: 0, G.READY: 0, G.WAIT: 10, G.VOID: 20}, "the tool's answers end 0 (LAND or READY), 10 (WAIT) and 20 (VOID)")

print(f"\n===== LANDING GO ADOPTED: {passed} passed, {failed} failed =====")
sys.exit(1 if failed else 0)
