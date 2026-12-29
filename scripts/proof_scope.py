#!/usr/bin/env python3
"""Hvilke dele af træet hvert fysisk bevis faktisk afhænger af.

Indtil nu bandt hvert bevis til kandidatens VERSIONSSTRENG. Det betød at et
rent versionsbump — hvor ikke én linje produktkode ændrer sig — ugyldiggjorde
alle beviser, også de manuelle. 2.0.9 → 2.0.10 ændrede præcis tre linjer, alle
versionsstrenge, og ville have kostet en fuld ny fysisk runde inklusive den
håndindtastede Pixel-matrix.

Evidens skal binde til **det der blev testet**, ikke til navnet på det.

Derfor: hvert bevis erklærer sine stier her, og et bevis taget på en anden
commit bæres videre HVIS OG KUN HVIS de stier er byte-identiske mellem de to
commits. Ændres én linje i et bevis' scope, falder netop det bevis — og kun
det.

DET ER STRAMMERE END FØR, IKKE LØSERE. Den gamle regel accepterede et bevis
alene fordi etiketten passede; den sagde intet om hvorvidt koden bag beviset
var den samme. Den nye regel spørger om koden.

Stierne er bevidst brede. Er man i tvivl om noget hører med, skal det med:
et bevis der bæres videre for langt er en fejl af den alvorlige slags, mens et
bevis der køres om for tit kun koster tid.
"""
from __future__ import annotations

import re
import subprocess
from fnmatch import fnmatchcase
from functools import lru_cache
from pathlib import Path

# Stage A's beviser og de receipts, der hoerer til, spoerger omvendt: ALT i repoet taeller, undtagen
# det der staar i _UDEN_BETYDNING. Fem reviews i traek fandt noget, en liste over det der taeller
# havde glemt: rag.py, Media3, den pakkede workers port, startfilerne og kampagnens adaptere
# (#2751, #2755 og #2757). En glemt undtagelse koster en omkoersel; et glemt modul gav et falsk ja.
# Ejeren valgte den brede udgave 28/12.
#
# workflows, t023 og t033 har stadig lister. De bygger paa hele kaeden herunder. go.sum findes
# ikke i dag; den taeller fra den dag, der kommer et modul.
_HELE_KAEDEN = (
    "backend/go.mod",
    "backend/go.sum",
    "backend/internal",
    "backend/cmd",
    "worker",
    "bodyrig",
)

# Appen, som et menneske proevede den: kilden OG det der bygger den. Afhaengighederne staar i
# build.gradle.kts, bl.a. Media3 der afspiller og stopper lyden (#2751, review 6528728471).
# Rene versionslinjer i den fil taeller ikke; se _BUMPLINJER.
_ANDROID_APP = (
    "android/app/src",
    "android/app/build.gradle.kts",
    "android/build.gradle.kts",
    "android/settings.gradle.kts",
    "android/gradle.properties",
    "android/gradle",
)
_ALT = (".",)

#: Bevisnavn -> hvor i repoet der spoerges. Undtagelserne staar i _UNDTAGET.
PROOF_SCOPES: dict[str, tuple[str, ...]] = {
    "preflight": _ALT,
    "agent3": _ALT,
    "model_eval": _ALT,
    "voice": _ALT,
    "rag": _ALT,
    "scheduler_pilot": _ALT,

    # run-proof-campaign.ps1 gate-reuse.  Disse fem navne er de navne receipt-
    # adapteren bruger; ukendt navn giver None og maa aldrig tolkes som reuse.
    "stage_a": _ALT,
    "forced_recovery": _ALT,
    "workflows": _HELE_KAEDEN + (
        "eval",
        "scripts/workflow_baseline_one_click.py",
        "scripts/run-proof-campaign.ps1",
    ),
    "t023": _HELE_KAEDEN + (
        *_ANDROID_APP,
        "scripts/proof_t023_current.py",
        "scripts/agent3_termination_ui_physical_one_click.py",
        "scripts/agent3_termination_ui_physical_report.py",
        "scripts/agent3_termination_ui_physical_gate.py",
    ),
    "t033": _HELE_KAEDEN + (
        "scripts/proof_t033_current.py",
        "scripts/agent3_memory_protected_backup_physical.py",
        "scripts/agent3_memory_protected_backup_physical_gate.py",
    ),
}

# Det der ikke kan aendre en maaling. "mappe/" er alt i mappen, "./" kun repoets rod; ellers et
# moenster for hele stien. En .md i worker eller scripts taeller; den kan vaere en prompt.
# tests/workflow_proof_scope_git_fail_closed.py foelger startfilerne og finder et script, der
# bruges til at maale og alligevel staar her.
_UDEN_BETYDNING = (
    "./*.md", "docs/", "tests/", ".github/", "brand/", "experiments/",
    "desktop/", "devcontrol/", "renderers/", "vr/",
    # Andre beviser med deres egne regler.
    "scripts/stage_b_*", "START_STAGE_B_TEST.cmd", "VERIFY_STAGE_B_EVIDENCE.cmd",
    "scripts/agent4_*", "scripts/rig_simulator_*",
)
#: Taeller trods .github/: opskrifterne paa det, en rig og en telefon kan vaere maalt med. Den
#: foerste bygger den udgivne worker og app, den anden kandidatens app (install-dev-apk.ps1).
_OPSKRIFTER = (".github/workflows/build-and-release.yml", ".github/workflows/candidate-apk.yml")
# Maales uden telefon.
_APPEN = ("android/",)
# Kampagnen spoerger dommerne igen, hver gang en rapport baeres videre, og en strammere regel
# rammer ogsaa den gamle. Et receipt spoerger dem IKKE igen, og for det taeller de derfor med.
_DOMMERNE = (
    "scripts/physical_validation_campaign.py", "scripts/physical_validation_campaign_core.py",
    "scripts/physical_validation_candidate_campaign.py", "scripts/physical_validation_candidate_gate.py",
    "scripts/physical_validation_final_gate.py", "scripts/physical_validation_termination_campaign.py",
    "scripts/physical_validation_task_ui.py", "scripts/voice_manual_evidence.py", "scripts/evidence_age.py",
    "scripts/proof_scope.py", "scripts/proof_campaign_gate_receipt.py",
)
_UNDTAGET: dict[str, tuple[str, ...]] = {
    "preflight": _UDEN_BETYDNING + _APPEN + _DOMMERNE,
    "agent3": _UDEN_BETYDNING + _APPEN + _DOMMERNE,
    "model_eval": _UDEN_BETYDNING + _APPEN + _DOMMERNE,
    "rag": _UDEN_BETYDNING + _APPEN + _DOMMERNE,
    "voice": _UDEN_BETYDNING + _DOMMERNE,
    "scheduler_pilot": _UDEN_BETYDNING + _DOMMERNE,
    "forced_recovery": _UDEN_BETYDNING + _APPEN,
    "stage_a": _UDEN_BETYDNING,
}
#: Baeres aldrig over et versionsbump. Et Stage A-receipt gaelder een kandidat. Rapporterne fra de
#: fem andre har kandidatens version eller et fingeraftryk, som versionen er en del af, og deres
#: dommere afviser dem alligevel. Tilbage er stemmen, som et menneske har proevet, og de gates
#: der har deres egne receipts.
_BUNDET_TIL_VERSION = {"preflight", "agent3", "model_eval", "rag", "scheduler_pilot", "stage_a"}


def _git(root: Path, *args: str) -> str | None:
    result = subprocess.run(
        ["git", "-c", "core.quotePath=false", *args],
        cwd=root, capture_output=True, encoding="utf-8", errors="replace",
    )
    if result.returncode != 0:
        return None
    return result.stdout.strip()


#: De linjer et versionsbump skriver om, og hvor mange der skal vaere af hver. {v} er indholdet af
#: VERSION paa samme commit. De fire foerste filer vedligeholdes af version_tool.py; resten er
#: loadere, som binder sig til kandidatens gren.
_BUMPLINJER: dict[str, tuple[tuple[str, int], ...]] = {
    "worker/app/main.py": (('VERSION = "{v}"', 1),),
    "backend/internal/config/config.go": (('const Version = "{v}"', 1),),
    "android/app/build.gradle.kts": (('versionName = "{v}"', 1), ("versionCode = {n}", 1)),
    "desktop/composeApp/build.gradle.kts": (('packageVersion = "{v}"', 1),),
    "scripts/stage_a_one_click.py": (('BRANCH = "physical-proof/{v}"', 2), ('VERSION = "{v}"', 2)),
    "scripts/scheduler_pilot_wizard.py": (('BRANCH = "physical-proof/{v}"', 2), ('VERSION = "{v}"', 2)),
    "scripts/agent3_readonly_pilot_one_click.py": (('BRANCH = "physical-proof/{v}"', 2), ('VERSION = "{v}"', 2)),
    "scripts/agent3_write_pilot_current_main.py": (('VERSION = "{v}"', 1),),
    "scripts/stage_a_physical_operator.py": (
        ('EXPECTED_BRANCH = "physical-proof/{v}"', 2), ('EXPECTED_VERSION = "{v}"', 2)),
    "scripts/stage_a_scheduler_pilot_easy.py": (
        ('CANDIDATE_BRANCH_PREFIX = "physical-proof/{v}"', 2), ('EXPECTED_VERSION = "{v}"', 2)),
}


def _indhold(root: Path, sha: str, fil: str) -> tuple[str, str] | None:
    """Filens Git-mode og tekst paa den commit. None hvis den ikke er en almindelig tekstfil."""
    tree = _git(root, "ls-tree", sha, "--", fil)
    if not tree or not tree.startswith(("100644 blob ", "100755 blob ")):
        return None  # findes ikke, eller er et symlink: dets indhold er en sti, ikke et program
    result = subprocess.run(["git", "show", f"{sha}:{fil}"], cwd=root, capture_output=True)
    try:
        return (tree[:6], result.stdout.decode("utf-8")) if result.returncode == 0 else None
    except UnicodeDecodeError:
        return None


@lru_cache(maxsize=256)
def _uden_version(root: Path, sha: str, fil: str) -> tuple[str, str] | None:
    """Filen med bump-linjerne gjort ens. None hvis de ikke staar der, som de skal.

    Kun en linje med praecis commit'ens egen version taeller som bump-linje. Mangler en, er der
    en for meget, eller peger grenen et andet sted hen, er det ikke et bump.
    """
    version, indhold = _indhold(root, sha, "VERSION"), _indhold(root, sha, fil)
    if version is None or indhold is None or not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+\r?\n?", version[1]):
        return None
    mode, tekst = indhold
    for linje, antal in _BUMPLINJER[fil]:
        form = re.escape(linje).replace(r"\{v\}", re.escape(version[1].strip())).replace(r"\{n\}", r"[0-9]+")
        tekst, fundet = re.subn(rf"(?m)^([ \t]*){form}(?=[ \t]*(//.*)?\r?$)", lambda m: m[1] + linje, tekst)
        if fundet != antal:
            return None
    return mode, tekst


def _versionskode(root: Path, sha: str) -> int | None:
    """Appens build-nummer. None hvis Android ikke ville tage imod det."""
    gradle = _indhold(root, sha, "android/app/build.gradle.kts")
    fundet = re.findall(r"(?m)^[ \t]*versionCode = ([1-9][0-9]{0,9})(?=\s)", gradle[1]) if gradle else []
    return int(fundet[0]) if len(fundet) == 1 and int(fundet[0]) <= 2_100_000_000 else None


def _helt_bump(root: Path, a: str, b: str) -> bool:
    """Passer alle filer med versionen til VERSION paa begge commits, ogsaa dem der ikke er
    aendret? En loader, bumpet glemte, henter stadig den gamle kandidat."""
    foer, efter = _indhold(root, a, "VERSION"), _indhold(root, b, "VERSION")
    if foer is None or efter is None or foer[0] != efter[0]:
        return False
    if any(_uden_version(root, sha, fil) is None for fil in _BUMPLINJER for sha in (a, b)):
        return False
    # Build-nummeret stiger ved hver udgivelse, og aldrig den anden vej.
    kode_foer, kode_efter = _versionskode(root, a), _versionskode(root, b)
    if kode_foer is None or kode_efter is None:
        return False
    return kode_foer < kode_efter or (kode_foer == kode_efter and foer == efter)


def _kun_versionsbogholderi(root: Path, fil: str, a: str, b: str) -> bool:
    """Er ``fil`` kun aendret, som et helt versionsbump aendrer den?"""
    if (fil != "VERSION" and fil not in _BUMPLINJER) or not _helt_bump(root, a, b):
        return False
    return fil == "VERSION" or _uden_version(root, a, fil) == _uden_version(root, b, fil)


def _uden_betydning(name: str, fil: str) -> bool:
    if fil in _OPSKRIFTER:
        return False
    return any(
        fil.startswith(m) if m.endswith("/")
        else "/" not in fil and fnmatchcase(fil, m[2:]) if m.startswith("./")
        else fnmatchcase(fil, m)
        for m in _UNDTAGET.get(name, ()))


def _reelle_aendringer(root: Path, name: str, a: str, b: str) -> list[str] | None:
    """Filer aendret mellem de to commits, som beviset afhaenger af. None: Git svarede ikke."""
    # Uden --no-renames ses en fil, der flyttes ud af scopet, kun paa sin nye plads.
    changed = _git(root, "diff", "--name-only", "--no-renames", f"{a}..{b}", "--", *PROOF_SCOPES[name])
    if changed is None:
        return None
    return [fil for fil in changed.splitlines() if fil and not _uden_betydning(name, fil)
            and (name in _BUNDET_TIL_VERSION or not _kun_versionsbogholderi(root, fil, a, b))]


def scope_unchanged(root: Path, name: str, taken_on_sha: str, head_sha: str) -> bool | None:
    """Er beviset ``name``'s stier identiske mellem de to commits?

    Returnerer None når spørgsmålet ikke kan besvares — ukendt bevisnavn, en
    sha der ikke findes lokalt, eller git der ikke svarer. **None betyder
    ALDRIG "ja".** Kalderen skal behandle den som "kør beviset om"; et bevis
    må aldrig bæres videre på et ubesvaret spørgsmål.
    """
    stier = PROOF_SCOPES.get(name)
    if not stier or not taken_on_sha or not head_sha:
        return None
    for sha in (taken_on_sha, head_sha):
        kind = _git(root, "cat-file", "-t", sha)
        if kind != "commit":
            return None
    if taken_on_sha == head_sha:
        return True
    reelle = _reelle_aendringer(root, name, taken_on_sha, head_sha)
    return None if reelle is None else not reelle


def changed_paths(root: Path, name: str, taken_on_sha: str, head_sha: str) -> list[str]:
    """De filer i beviset scope der ER ændret. Til en brugbar fejlbesked."""
    if not PROOF_SCOPES.get(name):
        return []
    return _reelle_aendringer(root, name, taken_on_sha, head_sha) or []
