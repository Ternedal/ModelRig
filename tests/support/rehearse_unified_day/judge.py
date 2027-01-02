"""What a good rehearsal looks like: the whole answer of each step, and not a word found somewhere in it.

    <output of ready> | python -X utf8 judge.py ready [--documents] [--speech] [--lacks NAME=FAULT ...]
    <output of the trial> | python -X utf8 judge.py trial
    <output of speaking> | python -X utf8 judge.py speech

Prints each fault and ends with 1, or ends with 0. It is a file of its own so that it can be tried with wrong
answers on any machine: tests/workflow_trial_kit.py does."""
import argparse
import re
import sys

LINES = ["Kittet", "Checkout", "Workerens pakker", "Java til Windows-appen", "Modellen", "Testenheden"]
PORTS = ["Port 8180, prøvens backend", "Port 8080, appliancens backend", "Port 8099, appliancens worker"]
START = "Prøven kan starte"
# The only faults that a rehearsal waits for, in the program's own words.
FAULTS = {
    "no-voice": r"STOPPET: talen virker ikke: RuntimeError: Piper voice 'da_DK-talesyntese-medium' not found in .+",
    # large-v3 is fetched and read; then there is no card. A download or a model that fails says something else.
    "no-card": r"STOPPET: talen virker ikke: .*RuntimeError: failed to load ASR model 'large-v3' on cuda/int8: "
               r"CUDA failed with error (?:CUDA driver version is insufficient for CUDA runtime version|no CUDA-capable device is detected)\. .+",
    "no-embedder": r".*nomic-embed-text:latest.*",
}


def ready(text: str, documents: bool, speech: bool, lacks: dict[str, str]) -> list[str]:
    want = [*LINES, *(["Modellen til dokumenter"] if documents else []), *(["Pakkerne til tale"] if speech else []), *PORTS, START]
    got = re.findall(r"^(OK|MANGLER) +([^:\n]+): (.*?)\r?$", text, re.M)
    wrong = []
    if [name for _, name, _ in got] != want:
        wrong.append(f"the lines are {[name for _, name, _ in got]} and not {want}")
    for state, name, why in got:
        if name not in lacks:
            if state != "OK":
                wrong.append(f"{name} is missing: {why}")
        elif state != "MANGLER" or not re.fullmatch(FAULTS[lacks[name]], why):
            wrong.append(f"{name} is not missing for the reason {lacks[name]}: {state} {why}")
    told = [line.rstrip() for line in text.splitlines() if line.strip()]
    odd = [line for line in told[:-1] if not re.match(r"(?:OK|MANGLER) +[^:]+: ", line) and not line.startswith("Bygger og starter prøven ")]
    if odd:
        wrong.append(f"it also says {odd}")
    last = text.strip().splitlines()[-1:] or [""]
    if last[0] != ("Klar til prøven." if not lacks else f"{len(lacks)} ting mangler. Ret dem, og kør igen."):
        wrong.append(f"the last line is {last[0]!r}")
    return wrong


TRIAL = [  # one answer to each word typed: enheder, par, samtaler, genstart, backup, stop
    r"Ingen endnu\.",
    r"Kode: [A-Z0-9]{4}-[A-Z0-9]{4}",
    r"Riggen har ingen samtaler\.",
    r"Startet igen\.",
    r"created \S.*\.tar\.gz \(\d+ files, verified\)\s+Backup: kaliv-backup-[\w-]+\.tar\.gz\s+sha256: [0-9a-f]{64}\s+Gjort, og det er hele backuppen\.",
    r"Prøvens egne processer er stoppet, og dens mappe er slettet\.",
]


def trial(text: str) -> list[str]:
    _, *answers = [part.strip() for part in text.replace("\r\n", "\n").split("prøve> ")]
    wrong = [f"{len(answers)} answers and not {len(TRIAL)}"] if len(answers) != len(TRIAL) else []
    wrong += [f"{answer!r} is not {want}" for want, answer in zip(TRIAL, answers) if not re.fullmatch(want, answer)]
    return wrong + [f"it says {word}" for word in ("STOPPET", "ADVARSEL", "Traceback") if word in text]


def speech(text: str) -> list[str]:
    heard = re.findall(r"^HEARD (.*?)\r?$", text, re.M)
    good = len(heard) == 1 and re.fullmatch(
        r"hej jeg hedder \w+ hvad kan jeg hjælpe(?: dig)? med(?: dig)?", " ".join(re.findall(r"\w+", heard[0].casefold())))
    return [] if good else [f"heard {heard}"]


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("what", choices=["ready", "trial", "speech"])
    parser.add_argument("--documents", action="store_true")
    parser.add_argument("--speech", action="store_true")
    parser.add_argument("--lacks", action="append", default=[])
    args = parser.parse_args()
    text = sys.stdin.read().lstrip("\ufeff")
    if args.what == "ready":
        wrong = ready(text, args.documents, args.speech, dict(one.split("=") for one in args.lacks))
    else:
        wrong = trial(text) if args.what == "trial" else speech(text)
    for line in wrong:
        print(f"  {line}")
    return 1 if wrong else 0


if __name__ == "__main__":
    raise SystemExit(main())
