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
from pathlib import Path

#: Bevisnavn -> de stier beviset afhænger af.
#:
# Hvert bevis gaar gennem workeren og backenden, og afhaenger af hele workeren, hele backenden og
# det de bygges med. I august var scopene lister over moduler, saa en ny TTS-provider ikke kostede
# en ny RAG-benchmark. Listerne blev ved med at mangle noget: RAG-beviset havde ikke rag.py, og
# stemmen ikke local_model.py. Ejeren har 28/12 valgt den brede udgave (#2751 og #2755). En
# aendring i workeren koster altsaa alle beviser; et bevis baaret for langt koster mere.
#
# go.sum findes ikke i dag; den taeller fra den dag, der kommer et modul.
_HELE_KAEDEN = (
    "backend/go.mod",
    "backend/go.sum",
    "worker/requirements.txt",
    "worker/app",
    "backend/internal",
    "backend/cmd",
)

# Appen, som et menneske proevede den: kilden OG det der bygger den. Afhaengighederne staar i
# build.gradle.kts, bl.a. Media3 der afspiller og stopper lyden (#2751, review 6528728471).
# Rene versionslinjer i den fil taeller ikke; se _VERSIONSSITES.
_ANDROID_APP = (
    "android/app/src",
    "android/app/build.gradle.kts",
    "android/build.gradle.kts",
    "android/settings.gradle.kts",
    "android/gradle.properties",
    "android/gradle",
)
# Stemmepakkerne i den udgivne worker: ASR og TTS.
_STEMMEPAKKER = ("worker/requirements-release-voice.txt",)

# MAALERNE, dvs. de scripts der laver rapporten, og de opgaver den er maalt paa, staar i hvert
# bevis' scope: en aendret maaler har ikke maalt den gamle rapport. DOMMERNE staar der ikke, med
# vilje: kampagnen, voice_manual_evidence.py og evidence_age.py spoerges igen, hver gang en
# rapport baeres videre, og en strammere regel rammer ogsaa den gamle. Et Stage A-receipt
# spoerger dem IKKE igen, og derfor har stage_a hele scripts-mappen.
# tests/workflow_proof_scope_git_fail_closed.py foelger scriptene og finder en maaler, der mangler.
PROOF_SCOPES: dict[str, tuple[str, ...]] = {
    # Rig-parathed: hele kæden, fordi den måler den.
    "preflight": _HELE_KAEDEN + (
        "scripts/rig_preflight.py",
        "scripts/rig_preflight_substrate.py",
        "scripts/frozen_attestation.py",
    ),
    # Agent 3-evidens gennem Bearer-gatewayen.
    "agent3": _HELE_KAEDEN + (
        "scripts/run-agent3-rig-validation.ps1",
        "scripts/agent3_rig_evidence.py",
        "scripts/agent3_rig_validation.py",
        "scripts/agent3_validation_paths.py",
    ),
    # Planner-eval kører mod modellen gennem workerens agent3-vej.
    "model_eval": _HELE_KAEDEN + (
        "scripts/agent3_model_eval.py",
        "scripts/stage_a_agent3_model_eval.py",
        "eval/agent3_model_tasks.json",
        "eval/agent3_model_tasks_stage_a_overrides.json",
    ),
    # Voice-baseline: pipeline, ASR og TTS -- OG de fem manuelle Pixel-forsoeg, som ligger i
    # samme rapport. Derfor ogsaa appen (som i voice_manual nedenfor) og dem der laver
    # beviset: en aendret app eller en aendret maaler kraever nye forsoeg. Uden dem blev et
    # stop/barge-in-bevis baaret over en Android-aendring (#2751, review 6528080270).
    "voice": _HELE_KAEDEN + _STEMMEPAKKER + _ANDROID_APP + (
                         "scripts/voice_baseline.py", "scripts/stage_a_voice_observations.py",
                         "eval/voice_baseline_manifest.v1.json"),
    # Den MANUELLE Pixel-matrix bedømmer APPEN. Derfor android-kilden, og
    # build-filerne (se _ANDROID_APP).
    # Den MANUELLE Pixel-matrix bedoemmer om lyden STOPPEDE og om gammel lyd
    # ikke kom igen. Det er TTS-output, direkte -- det er den lyd mennesket
    # lytter efter. Foerste udgave havde kun android/app/src og faeldede derfor
    # ikke da Sol landede en ny TTS-provider 19/8. En ny stemme aendrer praecis
    # det, matricen bedoemmer.
    "voice_manual": _HELE_KAEDEN + _STEMMEPAKKER + _ANDROID_APP,
    "rag": _HELE_KAEDEN + ("scripts/rag_benchmark.py",),
    "scheduler_pilot": _HELE_KAEDEN + (
        "scripts/scheduler_pilot_report.py",
        "scripts/scheduler_pilot_wizard.py",
        "scripts/scheduler_pilot_wizard.retained",
        "scripts/run-stage-a-scheduler-pilot.ps1",
        "scripts/start-stage-a-validation-stack.ps1",
        "scripts/stage-a-phone-test.ps1",
        "scripts/stage_a_scheduler_pilot_easy.py",
        "scripts/stage_a_scheduler_pilot_easy.retained",
        "scripts/stage_a_scheduler_read.py",
        "scripts/stage_a_scheduler_revocation.py",
        "scripts/stage_a_scheduler_crash_recovery.py",
        "scripts/stage_a_scheduler_finalize.py",
        "scripts/stage_a_scheduler_publish.py",
    ),

    # run-proof-campaign.ps1 gate-reuse.  Disse fem navne er de navne receipt-
    # adapteren bruger; ukendt navn giver None og maa aldrig tolkes som reuse.
    "stage_a": _ANDROID_APP + (
        "worker",
        "backend",
        # Hele mapperne. Et Stage A-receipt genbruges uden at dommeren spoerges igen, saa
        # det maa falde, naar en af dem der maaler eller doemmer aendres. En liste over
        # dem manglede selve dommeren (#2751, review 6528080270). Prisen er lille: hvert
        # versionsbump roerer i forvejen stage_a_one_click.py.
        "scripts",
        "eval",
    ),
    "forced_recovery": _HELE_KAEDEN + (
        "scripts/forced_recovery_test.py",
    ),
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


def _git(root: Path, *args: str) -> str | None:
    result = subprocess.run(
        ["git", *args], cwd=root, capture_output=True, text=True
    )
    if result.returncode != 0:
        return None
    return result.stdout.strip()


#: De fire sites version_tool.py vedligeholder maskinelt. En aendring HER der
#: kun roerer versionskonstanten er per definition ikke adfaerd -- det er
#: bogholderi. Alt ANDET i de samme filer taeller fuldt ud.
_VERSIONSSITES = {
    "worker/app/main.py",
    "backend/internal/config/config.go",
    "android/app/build.gradle.kts",
    "desktop/composeApp/build.gradle.kts",
}

#: To maalere baerer kandidatens version og gren som konstanter, og de skrives om ved hvert
#: bump. Her taeller KUN linjer med praecis den form ikke.
_KANDIDATSITES = {"scripts/scheduler_pilot_wizard.py", "scripts/stage_a_scheduler_pilot_easy.py"}
_KANDIDATLINJE = re.compile(
    r'^[+-](BRANCH|CANDIDATE_BRANCH_PREFIX|VERSION|EXPECTED_VERSION) = "(physical-proof/)?\d+\.\d+\.\d+"$'
)

#: Linjer i de filer der kun baerer versionen.
_VERSIONSLINJE = re.compile(
    r'^[+-]\s*(const\s+|val\s+|var\s+)?'
    r'(APP_VERSION|VERSION|Version|version|versionName|versionCode|packageVersion)'
    r'\s*[:=]'
)


def _kun_versionsbogholderi(root: Path, fil: str, a: str, b: str) -> bool:
    """Er aendringen i ``fil`` udelukkende versionskonstanten?"""
    if fil in _VERSIONSSITES:
        linjeform = _VERSIONSLINJE
    elif fil in _KANDIDATSITES:
        linjeform = _KANDIDATLINJE
    else:
        return False
    diff = _git(root, "diff", "--unified=0", f"{a}..{b}", "--", fil)
    if diff is None:
        return False
    for linje in diff.splitlines():
        if not linje.startswith(("+", "-")):
            continue
        if linje.startswith(("+++", "---")):
            continue
        if not linjeform.match(linje):
            return False  # noget andet end versionen aendrede sig
    return True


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
    changed = _git(
        root, "diff", "--name-only", f"{taken_on_sha}..{head_sha}", "--", *stier
    )
    if changed is None:
        return None
    aendrede = [l for l in changed.splitlines() if l]
    reelle = [f for f in aendrede
              if not _kun_versionsbogholderi(root, f, taken_on_sha, head_sha)]
    return not reelle


def changed_paths(root: Path, name: str, taken_on_sha: str, head_sha: str) -> list[str]:
    """De filer i beviset scope der ER ændret. Til en brugbar fejlbesked."""
    stier = PROOF_SCOPES.get(name)
    if not stier:
        return []
    changed = _git(
        root, "diff", "--name-only", f"{taken_on_sha}..{head_sha}", "--", *stier
    )
    if changed is None:
        return []
    aendrede = [l for l in changed.splitlines() if l]
    return [f for f in aendrede
            if not _kun_versionsbogholderi(root, f, taken_on_sha, head_sha)]
