"""GitHub, when the kit was ordered more than once. Only run 1 is right; the newer ones each have one fault.

It is a program and not a function in PowerShell, so that it gets its arguments one by one as the real gh does:
a command in one pair of quotes is one argument, and no question it knows. The rehearsal says which SHA and which
folders in the environment."""
import json
import os
import pathlib
import re
import shutil
import sys

from book import HERE, played

REPO = ["-R", "Ternedal/ModelRig"]
API = "repos/Ternedal/ModelRig/actions"
RIGHT = {"path": ".github/workflows/trial-kit.yml", "conclusion": "success", "event": "workflow_dispatch", "head_branch": "main"}
RUNS = {  # the run: what is wrong with it
    9: {"expired": True},
    8: {"conclusion": "failure", "rehearsed": "failure"},
    7: {"event": "pull_request"},
    6: {"head_branch": "feat/x"},
    5: {"path": ".github/workflows/other.yml"},
    4: {"rehearsed": "skipped"},
    3: {"rehearsed": None},  # green, from before there was a rehearsal
    1: {},
}


def answer(asked: list[str]) -> str | None:
    sha, kit = os.environ["PLAY_SHA"], f"kaliv-trial-kit-{os.environ['PLAY_SHA']}"
    if asked == ["workflow", "run", "trial-kit.yml", *REPO, "--ref", "main", "-f", f"sha={sha}"]:
        with (HERE / "ordered.txt").open("a", encoding="utf-8") as orders:
            orders.write(sha + "\n")
        return ""
    if asked == ["run", "download", "1", *REPO, "-n", kit, "-D", os.environ["PLAY_TO"]]:
        shutil.copytree(os.environ["PLAY_KIT"], pathlib.Path(os.environ["PLAY_TO"]))
        return ""
    if len(asked) != 2 or asked[0] != "api":
        return None
    if asked[1] == f"{API}/artifacts?name={kit}&per_page=100":  # not in order, as GitHub promises none
        return json.dumps({"artifacts": [{"expired": RUNS[run].get("expired", False), "created_at": f"2027-01-0{run}T00:00:00Z",
                                          "workflow_run": {"id": run}} for run in (1, 9, 3, 8, 4, 7, 5, 6)]})
    found = re.fullmatch(re.escape(API) + r"/runs/([1-9])(/jobs\?per_page=100)?", asked[1])
    if not found:
        return None
    run = int(found[1])  # one that is not there is a KeyError below, and so a refusal
    if not found[2]:
        return json.dumps({"id": run, **{key: RUNS[run].get(key, good) for key, good in RIGHT.items()}})
    rehearsed = RUNS[run].get("rehearsed", "success")
    return json.dumps({"jobs": [{"name": "kit", "conclusion": "success"}]
                       + ([{"name": "rehearse-the-day", "conclusion": rehearsed}] if rehearsed else [])})


if __name__ == "__main__":
    sys.exit(played("gh", sys.argv[1:], answer))
