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
# worker og bodyrig er det, baade kildestacken paa riggen og den pakkede worker laves af:
# run_worker.py, app, requirements og kroppen. go.sum findes ikke i dag; den taeller fra den dag,
# der kommer et modul.
_HELE_KAEDEN = (
    "backend/go.mod",
    "backend/go.sum",
    "backend/internal",
    "backend/cmd",
    "worker",
    "bodyrig",
)

# Stacken, som Stage A maaler paa: den bygger backenden og saetter workerens miljoe.
_STACK = ("scripts/start-stage-a-validation-stack.ps1",)
# START_STAGE_A_TEST: vaelger antal gentagelser, skalaer og graenser for fem af beviserne.
_STAGE_A_START = _STACK + (
    "START_STAGE_A_TEST.cmd",
    "scripts/stage_a_resume_cleanup.py",
    "scripts/stage_a_one_click.py",
    "scripts/stage_a_one_click.retained",
    "scripts/powershell51_environment.py",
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
# MAALERNE staar i hvert bevis' scope, hele vejen fra den fil et menneske starter, over den der
# saetter stacken og parametrene op, til den der skriver rapporten, og med de opgaver den er
# maalt paa. En aendret maaler har ikke maalt den gamle rapport. DOMMERNE staar der ikke, med
# vilje: kampagnen, voice_manual_evidence.py og evidence_age.py spoerges igen, hver gang en
# rapport baeres videre, og en strammere regel rammer ogsaa den gamle. Et Stage A-receipt
# spoerger dem IKKE igen, og derfor har stage_a hele scripts-mappen.
# tests/workflow_proof_scope_git_fail_closed.py foelger scriptene og finder en maaler, der mangler.
PROOF_SCOPES: dict[str, tuple[str, ...]] = {
    # Preflight er det eneste, der ogsaa kan maale den UDGIVNE rig. Derfor har den opskriften paa
    # den pakkede worker; de andre maaler en stack startet fra kilden.
    "preflight": _HELE_KAEDEN + _STAGE_A_START + (
        ".github/workflows/build-and-release.yml",
        "scripts/rig_preflight.py",
        "scripts/rig_preflight_substrate.py",
        "scripts/frozen_attestation.py",
    ),
    "agent3": _HELE_KAEDEN + _STAGE_A_START + (
        "scripts/run-agent3-rig-validation.ps1",
        "scripts/agent3_rig_evidence.py",
        "scripts/agent3_rig_validation.py",
        "scripts/agent3_validation_paths.py",
    ),
    "model_eval": _HELE_KAEDEN + _STAGE_A_START + (
        "scripts/agent3_model_eval.py",
        "scripts/stage_a_agent3_model_eval.py",
        "eval/agent3_model_tasks.json",
        "eval/agent3_model_tasks_stage_a_overrides.json",
    ),
    # Baade maskinens baseline og de fem manuelle Pixel-forsoeg, som ligger i samme rapport:
    # stoppede lyden, og kom gammel lyd ikke igen? Derfor ogsaa appen. Uden den blev et
    # stop/barge-in-bevis baaret over en Android-aendring (#2751, review 6528080270).
    "voice": _HELE_KAEDEN + _ANDROID_APP + _STAGE_A_START + (
        "START_STAGE_A_VOICE_TEST.cmd",
        "scripts/stage-a-voice-test.ps1",
        "scripts/stage-a-phone-test.ps1",
        "scripts/stage_a_voice_observations.py",
        "scripts/voice_baseline.py",
        "eval/voice_baseline_manifest.v1.json",
        "eval/voice_manual_observations.example.json",
    ),
    "rag": _HELE_KAEDEN + _STAGE_A_START + ("scripts/rag_benchmark.py",),
    "scheduler_pilot": _HELE_KAEDEN + _STACK + (
        # Piloten i ét klik, og de samme trin ét ad gangen.
        "START_SCHEDULER_PILOT.cmd",
        "RUN_STAGE_A_SCHEDULER_PILOT.cmd",
        "START_STAGE_A_SCHEDULER_TEST.cmd",
        "PREPARE_STAGE_A_SCHEDULER_READ.cmd",
        "RUN_STAGE_A_SCHEDULER_REVOCATION.cmd",
        "RUN_STAGE_A_SCHEDULER_CRASH_RECOVERY.cmd",
        "FINALIZE_STAGE_A_SCHEDULER_PILOT.cmd",
        "scripts/run-stage-a-scheduler-pilot.ps1",
        "scripts/scheduler_pilot_report.py",
        "scripts/scheduler_pilot_wizard.py",
        "scripts/scheduler_pilot_wizard.retained",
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
        "bodyrig",
        "backend",
        # Hele mapperne. Et Stage A-receipt genbruges uden at dommeren spoerges igen, saa
        # det maa falde, naar en af dem der maaler eller doemmer aendres. En liste over
        # dem manglede selve dommeren (#2751, review 6528080270). Prisen er lille: hvert
        # versionsbump roerer i forvejen stage_a_one_click.py.
        "scripts",
        "eval",
    ),
    "forced_recovery": _HELE_KAEDEN + (
        "START_FORCED_RECOVERY.cmd",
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


#: De linjer et versionsbump skriver om, og hvor mange der skal vaere af hver. {v} er indholdet af
#: VERSION paa samme commit. De fire foerste filer vedligeholdes af version_tool.py; de tre sidste
#: er Stage A's loadere, som binder sig til kandidatens gren.
_BUMPLINJER: dict[str, tuple[tuple[str, int], ...]] = {
    "worker/app/main.py": (('VERSION = "{v}"', 1),),
    "backend/internal/config/config.go": (('const Version = "{v}"', 1),),
    "android/app/build.gradle.kts": (('versionName = "{v}"', 1), ("versionCode = {n}", 1)),
    "desktop/composeApp/build.gradle.kts": (('packageVersion = "{v}"', 1),),
    "scripts/stage_a_one_click.py": (('BRANCH = "physical-proof/{v}"', 2), ('VERSION = "{v}"', 2)),
    "scripts/scheduler_pilot_wizard.py": (('BRANCH = "physical-proof/{v}"', 2), ('VERSION = "{v}"', 2)),
    "scripts/stage_a_scheduler_pilot_easy.py": (
        ('CANDIDATE_BRANCH_PREFIX = "physical-proof/{v}"', 2), ('EXPECTED_VERSION = "{v}"', 2)),
}


def _indhold(root: Path, sha: str, fil: str) -> str | None:
    """Filen paa den commit, uroert. None hvis den ikke findes eller ikke er tekst."""
    result = subprocess.run(["git", "show", f"{sha}:{fil}"], cwd=root, capture_output=True)
    try:
        return result.stdout.decode("utf-8") if result.returncode == 0 else None
    except UnicodeDecodeError:
        return None


def _uden_version(root: Path, sha: str, fil: str) -> str | None:
    """Filen med bump-linjerne gjort ens. None hvis de ikke staar der, som de skal.

    Kun en linje med praecis commit'ens egen version taeller som bump-linje. Mangler en, er der
    en for meget, eller peger grenen et andet sted hen, er det ikke et bump.
    """
    version, tekst = _indhold(root, sha, "VERSION"), _indhold(root, sha, fil)
    if version is None or tekst is None or not re.fullmatch(r"\d+\.\d+\.\d+\s*", version):
        return None
    for linje, antal in _BUMPLINJER[fil]:
        form = re.escape(linje).replace(r"\{v\}", re.escape(version.strip())).replace(r"\{n\}", r"\d+")
        tekst, fundet = re.subn(rf"(?m)^([ \t]*){form}(?=[ \t]*(//.*)?\r?$)", lambda m: m[1] + linje, tekst)
        if fundet != antal:
            return None
    return tekst


def _kun_versionsbogholderi(root: Path, fil: str, a: str, b: str) -> bool:
    """Er ``fil`` den samme paa de to commits, naar hver commits egen version er taget ud?"""
    if fil not in _BUMPLINJER:
        return False
    foer = _uden_version(root, a, fil)
    return foer is not None and foer == _uden_version(root, b, fil)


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
