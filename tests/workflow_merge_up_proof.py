#!/usr/bin/env python3
"""ADR-SYS-008 (draft): a review verdict is carried over a merge of main only when it is proved clean.

scripts/merge_up_proof.py says whether a head is an accepted head with main merged in and
nothing else. Held here, on small repositories made with git itself:

  * a clean merge of main, one or several in a row, is CARRIED, and only that,
  * everything else a head can be is MANUAL or REFUSED: a commit added after the accepted
    one, a merge that changes a file on the way, a merge that is undone by the next, a
    file both sides changed (also when the merge kept the pull request's version and so
    dropped main's), a merge of something that is not main, a rebase, a head that lacks
    main,
  * a generated file both sides changed is left to its guard only while the pull request
    changed neither the generator nor the guard,
  * the signals and the three levels,
  * the tool reads the objects of the repository it is given and nothing else: no replace
    refs, no grafts, no shallow clone, no GIT_DIR from the caller; and it changes nothing,
  * and it gates nothing: no workflow runs it, and the decision record says it is a draft.

Run: python3 tests/workflow_merge_up_proof.py
"""
from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(HERE))
from support.source_code import code_of  # noqa: E402

TOOL = ROOT / "scripts" / "merge_up_proof.py"
SPEC = importlib.util.spec_from_file_location("merge_up_proof", TOOL)
M = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(M)

passed = failed = 0


def check(cond: bool, label: str) -> None:
    global passed, failed
    if cond:
        passed += 1
        print(f"  PASS: {label}")
    else:
        failed += 1
        print(f"  FAIL: {label}")


ENV = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
ENV.update(
    GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_SYSTEM=os.devnull,
    GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.invalid",
    GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@example.invalid",
    GIT_AUTHOR_DATE="2027-01-01T00:00:00+00:00", GIT_COMMITTER_DATE="2027-01-01T00:00:00+00:00",
)
LONG = "".join(f"line {n}\n" for n in range(1, 41))
BASE_FILES = {
    "app/a.txt": LONG,
    "app/b.txt": "b\n",
    "app/gone.txt": "the pull request deletes this\n",
    "app/tool.sh": "#!/bin/sh\n",
    "lib/c.txt": "c\n",
    "docs/notes.md": "notes\n",
    ".github/workflows/ci.yml": "name: ci\n",
    "CURRENT_STATE.md": "generated: base\n",
    "scripts/current_state.py": "# the generator\n",
    "tests/workflow_current_state.py": "# the guard\n",
    "ACTIVATION_READINESS.md": "generated: base\n",
    "scripts/activation_readiness.py": "# the generator\n",
    "tests/workflow_activation_readiness.py": "# the guard\n",
}


def git(repo: Path, *args: str, ok: bool = True) -> str:
    proc = subprocess.run(["git", *args], cwd=str(repo), env=ENV, capture_output=True, text=True)
    if ok and proc.returncode != 0:
        raise AssertionError(f"git {' '.join(args)}: {proc.stderr.strip()}")
    return proc.stdout.strip()


class Fixture:
    """A repository with main at a base commit, and a pull request branch to build on."""

    def __init__(self, base: Path, name: str) -> None:
        self.repo = base / name
        self.repo.mkdir()
        git(self.repo, "init", "-q", "-b", "main")
        for rel, text in BASE_FILES.items():
            self.write(rel, text)
        self.b0 = self.commit("base")

    def write(self, rel: str, text: str) -> None:
        path = self.repo / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def commit(self, message: str) -> str:
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-q", "--allow-empty", "-m", message)
        return git(self.repo, "rev-parse", "HEAD")

    def amend(self) -> str:
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-q", "--amend", "--no-edit")
        return git(self.repo, "rev-parse", "HEAD")

    def on(self, branch: str, new: bool = False) -> None:
        git(self.repo, "checkout", "-q", *(["-b", branch] if new else [branch]))

    def merge(self, *others: str, ours: tuple[str, ...] = ()) -> str:
        proc = subprocess.run(
            ["git", "merge", "--no-ff", "--no-edit", "-q", *others], cwd=str(self.repo), env=ENV, capture_output=True, text=True,
        )
        if proc.returncode != 0:
            if not ours:
                raise AssertionError(f"merge: {proc.stdout} {proc.stderr}")
            for rel in ours:
                git(self.repo, "checkout", "--ours", "--", rel)
            git(self.repo, "add", "-A")
            git(self.repo, "commit", "-q", "--no-edit")
        return git(self.repo, "rev-parse", "HEAD")

    def pull_request(self, files: dict[str, str] | None = None) -> str:
        """The accepted commit: the pull request's own change on a branch from the base."""
        self.on("pr", new=True)
        for rel, text in (files or {"app/a.txt": LONG.replace("line 1\n", "line 1, changed by the pull request\n"), "app/new.txt": "new\n"}).items():
            self.write(rel, text)
        return self.commit("the pull request")

    def main_moves(self, files: dict[str, str] | None = None, message: str = "main moves") -> str:
        self.on("main")
        for rel, text in (files or {"lib/c.txt": "c, changed on main\n"}).items():
            self.write(rel, text)
        return self.commit(message)

    def take_in(self, main: str, **kwargs) -> str:
        self.on("pr")
        return self.merge(main, **kwargs)


def prove(f: Fixture, accepted: str, head: str, main: str, level: int = 2) -> dict:
    try:
        return M.prove(M.Repo(f.repo), accepted, head, main, level)
    except M.Refused as exc:
        return {"verdict": "REFUSED", "reason": str(exc), "problems": [], "signals": {}}


def cli(f: Fixture, accepted: str, head: str, main: str, *extra: str, env: dict | None = None, repo: Path | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(TOOL), "--repo", str(repo or f.repo), "--accepted", accepted, "--head", head, "--main", main, *extra],
        env=env or ENV, capture_output=True, text=True,
    )


def why(report: dict) -> str:
    return " | ".join(report.get("problems", [])) + report.get("reason", "")


with tempfile.TemporaryDirectory(prefix="merge-up-proof-") as tmp:
    base = Path(tmp)

    # --- 1. a clean merge of main is carried ---------------------------------------------------
    print("1. a clean merge of main")
    f = Fixture(base, "clean")
    accepted = f.pull_request()
    m1 = f.main_moves()
    head = f.take_in(m1)
    for level in (1, 2, 3):
        r = prove(f, accepted, head, m1, level)
        check(r["verdict"] == "CARRIED" and not r["problems"] and not r["signals"], f"one merge of main is CARRIED at level {level}, with no signal")
    r = prove(f, accepted, head, m1)
    check(len(r["steps"]) == 1 and r["steps"][0]["pr_paths"] == ["app/a.txt", "app/new.txt"] and r["steps"][0]["main_paths"] == ["lib/c.txt"],
          "the report names the pull request's paths and main's")
    check(r["steps"][0]["base"] == f.b0 and r["steps"][0]["took"] == m1 and r["steps"][0]["before"] == accepted, "and the commits of the merge")
    proc = cli(f, accepted, head, m1)
    check(proc.returncode == 0 and "===== MERGE-UP PROOF: CARRIED at level 2; 1 merge(s) of main, facts hold, no signal asks for a reader =====" in proc.stdout,
          "the command ends 0 with the verdict on its last line")
    check(proc.stdout.strip().splitlines()[-1].startswith("===== MERGE-UP PROOF: CARRIED"), "and nothing comes after that line")
    m2 = f.main_moves({"lib/d.txt": "d, new on main\n"})
    head2 = f.take_in(m2)
    r = prove(f, accepted, head2, m2, 3)
    check(r["verdict"] == "CARRIED" and len(r["steps"]) == 2 and [s["took"] for s in r["steps"]] == [m1, m2], "two merges of main in a row are CARRIED, oldest first")
    r = prove(f, head, head2, m2, 3)
    check(r["verdict"] == "CARRIED" and len(r["steps"]) == 1, "and so is the second alone, from the head the first one made")
    r = prove(f, accepted, accepted, m1)
    check(r["verdict"] == "SAME", "the accepted commit given as the head is SAME")
    proc = cli(f, accepted, accepted, m1)
    check(proc.returncode == 0 and "SAME; the accepted commit is the head" in proc.stdout, "and ends 0")

    f = Fixture(base, "deletes")
    f.on("pr", new=True)
    (f.repo / "app/gone.txt").unlink()
    os.chmod(f.repo / "app/tool.sh", 0o755)
    accepted = f.commit("the pull request deletes a file and makes one executable")
    m1 = f.main_moves()
    head = f.take_in(m1)
    r = prove(f, accepted, head, m1, 3)
    check(r["verdict"] == "CARRIED" and r["steps"][0]["pr_paths"] == ["app/gone.txt", "app/tool.sh"], "a deleted file that stays deleted and a changed mode that stays are CARRIED")
    f.write("app/gone.txt", "back again\n")
    evil = f.amend()
    r = prove(f, accepted, evil, m1)
    check(r["verdict"] == "MANUAL" and "not what the pull request had before the merge: app/gone.txt" in why(r), "a file the pull request deleted, back in the merge, is MANUAL")
    f = Fixture(base, "mode")
    accepted = f.pull_request()
    m1 = f.main_moves()
    f.take_in(m1)
    os.chmod(f.repo / "app/new.txt", 0o755)
    evil = f.amend()
    r = prove(f, accepted, evil, m1)
    check(r["verdict"] == "MANUAL" and "not what the pull request had before the merge: app/new.txt" in why(r), "a merge that only changes the mode of one of the pull request's files is MANUAL")

    # --- 2. what was added on the way ----------------------------------------------------------
    print("2. commits and merges that are not a merge of main")
    f = Fixture(base, "added")
    accepted = f.pull_request()
    f.write("app/b.txt", "b, changed after the review\n")
    later = f.commit("a fix after the review")
    m1 = f.main_moves()
    head = f.take_in(m1)
    r = prove(f, accepted, head, m1, 1)
    check(r["verdict"] == "MANUAL" and f"{later} is not a merge of two commits (parents: 1)" in why(r), "a commit added after the accepted one, then a merge of main, is MANUAL at level 1, by the commit's id")
    proc = cli(f, accepted, head, m1, "--level", "1")
    check(proc.returncode == 1 and "MANUAL at level 1; 1 fact(s) do not hold" in proc.stdout and "  FAIL  " in proc.stdout, "and the command ends 1 and says a fact does not hold")

    f = Fixture(base, "after-merge")
    accepted = f.pull_request()
    m1 = f.main_moves()
    f.take_in(m1)
    f.write("app/b.txt", "b, changed after the merge\n")
    head = f.commit("a fix after the merge")
    r = prove(f, accepted, head, m1, 1)
    check(r["verdict"] == "MANUAL" and "is not a merge of two commits" in why(r), "a commit on top of the merge is MANUAL")

    f = Fixture(base, "swapped")
    accepted = f.pull_request()
    m1 = f.main_moves()
    git(f.repo, "checkout", "-q", "-b", "wrong-way", m1)
    head = f.merge(accepted)
    r = prove(f, accepted, head, m1, 1)
    check(r["verdict"] == "MANUAL" and f"took in {accepted}, which is not a commit of the main given" in why(r), "the pull request merged into main's side (parents the other way round) is MANUAL")

    f = Fixture(base, "octopus")
    accepted = f.pull_request()
    m1 = f.main_moves()
    git(f.repo, "checkout", "-q", "-b", "other", f.b0)
    f.write("lib/e.txt", "e\n")
    other = f.commit("another branch")
    f.on("pr")
    head = f.merge(m1, other)
    r = prove(f, accepted, head, m1, 1)
    check(r["verdict"] == "MANUAL" and "is not a merge of two commits (parents: 3)" in why(r), "a merge of three commits is MANUAL")
    f.on("pr")
    git(f.repo, "reset", "-q", "--hard", accepted)
    took_other = f.merge(other)
    head = f.merge(m1)
    r = prove(f, accepted, head, m1, 1)
    check(r["verdict"] == "MANUAL" and f"{took_other} took in {other}, which is not a commit of the main given" in why(r), "a merge of a branch that is not main, before the merge of main, is MANUAL")

    f = Fixture(base, "crossed")
    f.on("pr", new=True)
    f.write("app/new.txt", "new\n")
    x1 = f.commit("the pull request, first part")
    y1 = f.main_moves()
    f.on("pr")
    accepted = f.merge(y1)
    f.on("main")
    f.merge(x1)
    y3 = f.main_moves({"lib/d.txt": "d\n"})
    head = f.take_in(y3)
    r = prove(f, accepted, head, y3, 1)
    check(r["verdict"] == "MANUAL" and "part in 2 places: the histories cross" in why(r), "histories that cross (two places where they part) are MANUAL")

    # --- 3. a merge that is not what git alone would make ---------------------------------------
    print("3. a merge that changes something on the way")
    f = Fixture(base, "evil-own")
    accepted = f.pull_request()
    m1 = f.main_moves()
    f.take_in(m1)
    f.write("app/new.txt", "new, changed in the merge\n")
    evil = f.amend()
    r = prove(f, accepted, evil, m1, 1)
    check(r["verdict"] == "MANUAL" and "not what the pull request had before the merge: app/new.txt" in why(r), "a merge that changes one of the pull request's files is MANUAL")
    m2 = f.main_moves({"lib/d.txt": "d\n"})
    f.on("pr")
    f.merge(m2)
    f.write("app/new.txt", "new\n")
    repaired = f.amend()
    r = prove(f, accepted, repaired, m2, 1)
    check(git(f.repo, "rev-parse", f"{repaired}:app/new.txt") == git(f.repo, "rev-parse", f"{accepted}:app/new.txt"), "(the next merge puts the file back: the head's own tree is clean)")
    check(r["verdict"] == "MANUAL" and f"at {evil}: not what the pull request had before the merge: app/new.txt" in why(r), "and it is still MANUAL: every merge on the way is judged, not only the last tree")

    f = Fixture(base, "evil-other")
    accepted = f.pull_request()
    m1 = f.main_moves({"lib/c.txt": "c, changed on main\n", "lib/d.txt": "d, new on main\n"})
    f.take_in(m1)
    f.write("lib/c.txt", "c, changed in the merge\n")
    evil = f.amend()
    r = prove(f, accepted, evil, m1, 1)
    check(r["verdict"] == "MANUAL" and "not what main has: lib/c.txt" in why(r), "a merge that changes a file of main is MANUAL")
    f.write("lib/c.txt", "c, changed on main\n")
    f.write("lib/extra.txt", "slipped in\n")
    evil = f.amend()
    r = prove(f, accepted, evil, m1, 1)
    check(r["verdict"] == "MANUAL" and "not what main has: lib/extra.txt" in why(r), "a merge that adds a file neither side has is MANUAL")
    (f.repo / "lib/extra.txt").unlink()
    (f.repo / "lib/d.txt").unlink()
    evil = f.amend()
    r = prove(f, accepted, evil, m1, 1)
    check(r["verdict"] == "MANUAL" and "not what main has: lib/d.txt" in why(r), "a merge that leaves out a file main added is MANUAL")

    # --- 4. both sides changed a file ------------------------------------------------------------
    print("4. both sides changed a file")
    f = Fixture(base, "overlap-ours")
    accepted = f.pull_request()
    m1 = f.main_moves({"app/a.txt": LONG.replace("line 1\n", "line 1, hardened on main\n")})
    head = f.take_in(m1, ours=("app/a.txt",))
    check(git(f.repo, "rev-parse", f"{head}:app/a.txt") == git(f.repo, "rev-parse", f"{accepted}:app/a.txt"), "(the merge kept the pull request's version: main's change is gone, and the file is byte for byte what was accepted)")
    r = prove(f, accepted, head, m1, 1)
    check(r["verdict"] == "MANUAL" and "both the pull request and main changed: app/a.txt" in why(r), "and it is MANUAL: a file both sides changed is never carried, whatever the merge made of it")

    f = Fixture(base, "overlap-auto")
    accepted = f.pull_request()
    m1 = f.main_moves({"app/a.txt": LONG.replace("line 40\n", "line 40, changed on main\n")})
    head = f.take_in(m1)
    r = prove(f, accepted, head, m1, 1)
    check("changed by the pull request" in (f.repo / "app/a.txt").read_text() and "changed on main" in (f.repo / "app/a.txt").read_text(), "(git merged two changes to one file without a conflict)")
    check(r["verdict"] == "MANUAL" and "both the pull request and main changed: app/a.txt" in why(r) and "not what" not in why(r), "a file git merged from both sides is MANUAL, named once")

    f = Fixture(base, "overlap-same")
    accepted = f.pull_request({"app/b.txt": "b, the same change\n", "app/new.txt": "new\n"})
    m1 = f.main_moves({"app/b.txt": "b, the same change\n"})
    head = f.take_in(m1)
    r = prove(f, accepted, head, m1, 1)
    check(r["verdict"] == "MANUAL" and "both the pull request and main changed: app/b.txt" in why(r), "the same change made on both sides is MANUAL too")

    f = Fixture(base, "overlap-added")
    accepted = f.pull_request()
    m1 = f.main_moves({"app/new.txt": "main's own new file\n"})
    head = f.take_in(m1, ours=("app/new.txt",))
    r = prove(f, accepted, head, m1, 1)
    check(r["verdict"] == "MANUAL" and "both the pull request and main changed: app/new.txt" in why(r), "a path both sides added is MANUAL")

    f = Fixture(base, "overlap-deleted")
    accepted = f.pull_request()
    f.on("main")
    (f.repo / "app/a.txt").unlink()
    m1 = f.commit("main deletes the file")
    head = f.take_in(m1, ours=("app/a.txt",))
    r = prove(f, accepted, head, m1, 1)
    check(r["verdict"] == "MANUAL" and "both the pull request and main changed: app/a.txt" in why(r), "a file main deleted and the pull request changed is MANUAL")

    # --- 5. generated files ----------------------------------------------------------------------
    print("5. a generated file both sides changed")

    def generated_case(name: str, own: dict[str, str], page: str = "CURRENT_STATE.md", theirs: dict[str, str] | None = None) -> tuple[Fixture, str, str, str]:
        f = Fixture(base, name)
        accepted = f.pull_request({"app/new.txt": "new\n", page: "generated: base + the pull request\n", **own})
        m1 = f.main_moves({"lib/c.txt": "c, changed on main\n", page: "generated: base + main\n", **(theirs or {})})
        f.on("pr")
        subprocess.run(["git", "merge", "--no-ff", "--no-edit", "-q", m1], cwd=str(f.repo), env=ENV, capture_output=True)
        f.write(page, "generated: base + main + the pull request\n")
        git(f.repo, "add", "-A")
        git(f.repo, "commit", "-q", "--no-edit")
        return f, accepted, git(f.repo, "rev-parse", "HEAD"), m1

    f, accepted, head, m1 = generated_case("generated", {})
    r = prove(f, accepted, head, m1, 3)
    check(r["verdict"] == "CARRIED" and r["steps"][0]["generated"] == ["CURRENT_STATE.md"], "CURRENT_STATE.md changed on both sides and written anew is CARRIED, and named as left to its guard")
    proc = cli(f, accepted, head, m1)
    check("generated: CURRENT_STATE.md was changed on both sides and is left to tests/workflow_current_state.py" in proc.stdout, "the output says which test it is left to")
    f, accepted, head, m1 = generated_case("generated-other", {}, page="ACTIVATION_READINESS.md")
    r = prove(f, accepted, head, m1, 3)
    check(r["verdict"] == "CARRIED" and r["steps"][0]["generated"] == ["ACTIVATION_READINESS.md"], "and so is ACTIVATION_READINESS.md")
    for label, own in (("the generator", {"scripts/current_state.py": "# the generator, changed\n"}), ("the guard", {"tests/workflow_current_state.py": "# the guard, changed\n"})):
        f, accepted, head, m1 = generated_case("generated-" + label.split()[1], own)
        r = prove(f, accepted, head, m1, 1)
        check(r["verdict"] == "MANUAL" and "both the pull request and main changed: CURRENT_STATE.md" in why(r), f"not when the pull request changed {label}")
    f = Fixture(base, "generated-no-guard")
    (f.repo / "tests/workflow_current_state.py").unlink()
    f.b0 = f.commit("a repository without the guard")
    accepted = f.pull_request({"app/new.txt": "new\n", "CURRENT_STATE.md": "generated: base + the pull request\n"})
    m1 = f.main_moves({"CURRENT_STATE.md": "generated: base + main\n"})
    f.on("pr")
    subprocess.run(["git", "merge", "--no-ff", "--no-edit", "-q", m1], cwd=str(f.repo), env=ENV, capture_output=True)
    f.write("CURRENT_STATE.md", "generated: both\n")
    head = f.commit("merge")
    r = prove(f, accepted, head, m1, 1)
    check(r["verdict"] == "MANUAL" and "both the pull request and main changed: CURRENT_STATE.md" in why(r), "and not when the head has no guard for the file")
    f = Fixture(base, "generated-own")
    accepted = f.pull_request({"app/new.txt": "new\n", "CURRENT_STATE.md": "generated: base + the pull request\n"})
    m1 = f.main_moves()
    f.take_in(m1)
    f.write("CURRENT_STATE.md", "generated: edited in the merge\n")
    evil = f.amend()
    r = prove(f, accepted, evil, m1, 1)
    check(r["verdict"] == "MANUAL" and "not what the pull request had before the merge: CURRENT_STATE.md" in why(r), "a generated file only the pull request changed must be what was accepted")

    # --- 6. commits that do not stand in the relation -------------------------------------------
    print("6. refused")
    f = Fixture(base, "refused")
    accepted = f.pull_request()
    m1 = f.main_moves()
    head = f.take_in(m1)
    m2 = f.main_moves({"lib/d.txt": "d\n"})
    cases = [
        ("an abbreviated id", (accepted[:12], head, m1), "accepted is not a full commit id"),
        ("a branch name", (accepted, "pr", m1), "head is not a full commit id"),
        ("an id in capitals", (accepted, head, m1.upper()), "main is not a full commit id"),
        ("an id the repository does not have", (accepted, "0" * 40, m1), "head " + "0" * 40 + " is not a commit in this repository"),
        ("a tree's id", (git(f.repo, "rev-parse", f"{accepted}^{{tree}}"), head, m1), "is not a commit in this repository"),
        ("a head that lacks the main given", (accepted, head, m2), "the head does not contain the main given"),
        ("an accepted commit that is not in the head", (m2, head, m1), "the head does not contain the accepted commit"),
        ("an accepted commit that main already has", (f.b0, head, m1), "the accepted commit is already in the main given"),
    ]
    for label, (a, h, m), reason in cases:
        r = prove(f, a, h, m, 1)
        check(r["verdict"] == "REFUSED" and reason in r["reason"], f"{label} is REFUSED: {reason}")
    proc = cli(f, accepted, head, m2)
    check(proc.returncode == 2 and proc.stdout.strip() == "===== MERGE-UP PROOF: REFUSED; the head does not contain the main given =====", "the command ends 2 with the reason on one line")
    r = prove(f, accepted, head, f.b0, 1)
    check(r["verdict"] == "MANUAL" and f"took in {m1}, which is not a commit of the main given" in why(r), "a main older than the one the head took in is MANUAL")
    tree = git(f.repo, "rev-parse", f"{head}^{{tree}}")
    f.take_in(m2)
    newest = git(f.repo, "rev-parse", "HEAD")
    odd = git(f.repo, "commit-tree", git(f.repo, "rev-parse", f"{newest}^{{tree}}"), "-p", newest, "-p", m1, "-m", "a merge of an older main")
    r = prove(f, accepted, odd, m2, 1)
    check(r["verdict"] == "REFUSED" and f"the newest merge took in {m1}, not the main given" in r["reason"], "a head whose newest merge took in an older main than the one given is REFUSED")
    check(tree != git(f.repo, "rev-parse", f"{newest}^{{tree}}"), "(the two merges have different trees)")

    f = Fixture(base, "rebased")
    accepted = f.pull_request()
    m1 = f.main_moves()
    f.on("pr")
    git(f.repo, "rebase", "-q", m1)
    rebased = git(f.repo, "rev-parse", "HEAD")
    r = prove(f, accepted, rebased, m1, 1)
    check(r["verdict"] == "REFUSED" and "a rebase or a squash is not covered" in r["reason"], "a rebased head is REFUSED, and the reason says a rebase is not covered")

    # --- 7. the objects of the repository given, and nothing else --------------------------------
    print("7. what the tool reads")
    f = Fixture(base, "objects")
    accepted = f.pull_request()
    m1 = f.main_moves()
    clean = f.take_in(m1)
    f.write("app/new.txt", "new, changed in the merge\n")
    evil = f.amend()
    check(prove(f, accepted, clean, m1, 1)["verdict"] == "CARRIED" and prove(f, accepted, evil, m1, 1)["verdict"] == "MANUAL", "(one clean merge and one that changes a file, side by side)")
    git(f.repo, "replace", evil, clean)
    check(git(f.repo, "rev-parse", f"{evil}^{{tree}}") == git(f.repo, "rev-parse", f"{clean}^{{tree}}"), "(a replace ref makes git show the clean merge in place of the other)")
    r = prove(f, accepted, evil, m1, 1)
    check(r["verdict"] == "MANUAL" and "app/new.txt" in why(r), "the tool reads the commit itself, not what a replace ref puts in its place")
    git(f.repo, "replace", "-d", evil)
    before = (git(f.repo, "status", "--porcelain"), git(f.repo, "for-each-ref"), git(f.repo, "rev-parse", "HEAD"), sorted(p.name for p in f.repo.iterdir()))
    elsewhere = dict(ENV, GIT_DIR=str(base / "no-such-dir"), GIT_WORK_TREE=str(base), GIT_OBJECT_DIRECTORY=str(base / "no-objects"))
    proc = cli(f, accepted, clean, m1, "--level", "3", env=elsewhere)
    check(proc.returncode == 0 and "CARRIED at level 3" in proc.stdout, "GIT_DIR, GIT_WORK_TREE and GIT_OBJECT_DIRECTORY from the caller do not point it elsewhere")
    after = (git(f.repo, "status", "--porcelain"), git(f.repo, "for-each-ref"), git(f.repo, "rev-parse", "HEAD"), sorted(p.name for p in f.repo.iterdir()))
    check(before == after, "a run changes nothing: same status, refs, HEAD and files")
    out = base / "report.json"
    proc = cli(f, accepted, evil, m1, "--level", "1", "--json", str(out))
    report = json.loads(out.read_text())
    check(proc.returncode == 1 and report["verdict"] == "MANUAL" and report["accepted"] == accepted and report["head"] == evil and report["main"] == m1 and report["level"] == 1 and report["problems"],
          "--json writes the same report: verdict, the three commits, the level and what does not hold")
    proc = cli(f, accepted, clean, "1" * 40, "--json", str(out))
    report = json.loads(out.read_text())
    check(proc.returncode == 2 and report["verdict"] == "REFUSED" and "is not a commit in this repository" in report["reason"], "and a refusal with its reason")
    (f.repo / ".git" / "info").mkdir(exist_ok=True)
    (f.repo / ".git" / "info" / "grafts").write_text(f"{clean} {accepted}\n")
    r = prove(f, accepted, clean, m1, 1)
    check(r["verdict"] == "REFUSED" and "grafts file" in r["reason"], "a repository with a grafts file is REFUSED")
    (f.repo / ".git" / "info" / "grafts").unlink()
    shallow = base / "shallow"
    subprocess.run(["git", "clone", "-q", "--depth", "1", "--branch", "pr", f"file://{f.repo}", str(shallow)], env=ENV, capture_output=True, check=True)
    proc = cli(f, accepted, git(shallow, "rev-parse", "HEAD"), m1, repo=shallow)
    check(proc.returncode == 2 and "shallow clone" in proc.stdout, "a shallow clone is REFUSED")
    git(f.repo, "config", "uploadpack.allowFilter", "true")
    partial = base / "partial"
    subprocess.run(["git", "clone", "-q", "--filter=blob:none", "--no-checkout", "--branch", "pr", f"file://{f.repo}", str(partial)], env=ENV, capture_output=True, check=True)
    proc = cli(f, accepted, clean, m1, repo=partial)
    check(proc.returncode == 2 and "partial clone" in proc.stdout, "a clone that leaves file contents out is REFUSED: the tool fetches nothing")
    check(M.Repo(f.repo).env.get("GIT_NO_LAZY_FETCH") == "1" and M.Repo(f.repo).env.get("GIT_NO_REPLACE_OBJECTS") == "1", "and it tells git so itself: no fetching on demand, no replace refs")
    proc = cli(f, accepted, clean, m1, repo=base / "no-such-repository")
    check(proc.returncode == 2 and "REFUSED" in proc.stdout, "a directory that is not there is REFUSED")
    plain = base / "plain"
    plain.mkdir()
    proc = cli(f, accepted, clean, m1, repo=plain)
    check(proc.returncode == 2 and "REFUSED" in proc.stdout, "and so is a directory that is not a repository")
    proc = subprocess.run([sys.executable, str(TOOL), "--repo", str(f.repo), "--accepted", accepted, "--head", clean, "--main", m1, "--level", "4"], env=ENV, capture_output=True, text=True)
    check(proc.returncode == 2 and "invalid choice" in proc.stderr, "a level that is not 1, 2 or 3 is a usage error")
    proc = subprocess.run([sys.executable, str(TOOL), "--repo", str(f.repo), "--head", clean, "--main", m1], env=ENV, capture_output=True, text=True)
    check(proc.returncode == 2 and "--accepted" in proc.stderr, "and so is a missing commit")
    proc = subprocess.run([sys.executable, str(TOOL), "--help"], env=ENV, capture_output=True, text=True)
    check(proc.returncode == 0 and "(ADR-SYS-008,draft)" in "".join(proc.stdout.split()) and "--level" in proc.stdout, "--help names the decision record and says it is a draft")

    # --- 8. the signals and the levels -----------------------------------------------------------
    print("8. signals")

    def signal_case(name: str, own: dict[str, str], theirs: dict[str, str]) -> tuple[Fixture, str, str, str]:
        f = Fixture(base, name)
        accepted = f.pull_request(own)
        m1 = f.main_moves(theirs)
        return f, accepted, f.take_in(m1), m1

    def verdicts(f: Fixture, accepted: str, head: str, m1: str) -> tuple[list[str], dict]:
        reports = [prove(f, accepted, head, m1, level) for level in (1, 2, 3)]
        return [r["verdict"] for r in reports], reports[1]

    f, accepted, head, m1 = signal_case("s1", {"app/new.txt": "new\n"}, {".github/workflows/ci.yml": "name: ci, changed on main\n"})
    got, r = verdicts(f, accepted, head, m1)
    check(got == ["CARRIED", "MANUAL", "MANUAL"] and r["signals"] == {"S1": [".github/workflows/ci.yml"]} and r["asked"] == ["S1"] and not r["problems"],
          "S1: main changed a workflow. The facts hold; level 1 carries, levels 2 and 3 ask for a reader")
    proc = cli(f, accepted, head, m1)
    check(proc.returncode == 1 and "  ASKS  S1 main changed the gates themselves: .github/workflows/ci.yml" in proc.stdout and "MANUAL at level 2; signals S1 =====" in proc.stdout,
          "the command ends 1 and names the signal and the file")
    proc = cli(f, accepted, head, m1, "--level", "1")
    check(proc.returncode == 0 and "  note  S1 main changed the gates themselves" in proc.stdout and "CARRIED at level 1" in proc.stdout, "at level 1 the signal is printed as a note, and the command ends 0")

    f, accepted, head, m1 = signal_case("s2", {".github/workflows/ci.yml": "name: ci, changed by the pull request\n"}, {"lib/c.txt": "c, changed on main\n", "docs/notes.md": "notes, changed\n"})
    got, r = verdicts(f, accepted, head, m1)
    check(got == ["CARRIED", "MANUAL", "MANUAL"] and r["signals"] == {"S2": ["lib/c.txt"]} and r["asked"] == ["S2"],
          "S2: the pull request changes a workflow and main changed a file that is not prose")
    f, accepted, head, m1 = signal_case("s2-prose", {".github/workflows/ci.yml": "name: ci, changed by the pull request\n"}, {"docs/notes.md": "notes, changed\n"})
    got, r = verdicts(f, accepted, head, m1)
    check(got == ["CARRIED", "CARRIED", "CARRIED"] and not r["signals"], "not when main changed prose only")

    f, accepted, head, m1 = signal_case("s3-own", {"app/new.txt": "this reads lib/parser_rules.txt on start\n"}, {"lib/parser_rules.txt": "rules, new on main\n"})
    got, r = verdicts(f, accepted, head, m1)
    check(got == ["CARRIED", "CARRIED", "MANUAL"] and list(r["signals"]) == ["S3"] and "the pull request's app/new.txt names main's lib/parser_rules.txt" in r["signals"]["S3"][0],
          "S3: one of the pull request's files names a file main changed. Level 2 carries and prints it; level 3 asks")
    f, accepted, head, m1 = signal_case("s3-theirs", {"app/widget_helper.txt": "new\n"}, {"lib/c.txt": "import widget_helper\n"})
    got, r = verdicts(f, accepted, head, m1)
    check(got == ["CARRIED", "CARRIED", "MANUAL"] and "main's lib/c.txt names the pull request's app/widget_helper.txt (as widget_helper)" in r["signals"]["S3"], "S3 the other way: a file main changed names one of the pull request's, by its stem")
    f, accepted, head, m1 = signal_case(
        "s3-part", {"app/new.txt": "my_widget_helper_2 and widget_helpers and xwidget_helper.txt\n"}, {"lib/widget_helper.txt": "new on main\n"},
    )
    got, r = verdicts(f, accepted, head, m1)
    check(got == ["CARRIED", "CARRIED", "CARRIED"] and not r["signals"], "a name that is only part of a longer word is not a mention, with or without its ending")
    check(not M.named("xrules.txt", set(), "rules.txt") and not M.named("rules.txt_old", set(), "rules.txt") and not M.named("rules.txt2", set(), "rules.txt"),
          "a file name with a letter, a digit or an underscore right before or after it is another name")
    check(M.named("lib/rules.txt", set(), "rules.txt") and M.named("(rules.txt)", set(), "rules.txt") and M.named("xrules.txt, then rules.txt.", set(), "rules.txt"),
          "after a slash, in brackets or before a full stop it is the name; a later whole mention counts after an earlier partial one")
    f, accepted, head, m1 = signal_case("s3-dash", {"app/new.txt": "the trial-kit job builds it\n"}, {"lib/trial-kit.yml": "new on main\n"})
    got, r = verdicts(f, accepted, head, m1)
    check(got == ["CARRIED", "CARRIED", "MANUAL"] and "names main's lib/trial-kit.yml (as trial-kit)" in r["signals"]["S3"][0], "a stem with a dash in it is a name like any other")
    f, accepted, head, m1 = signal_case("s3-short", {"app/new.txt": "see main and utils and x.c\n"}, {"lib/main.txt": "x\n", "lib/utils.txt": "y\n", "lib/x.c": "z\n"})
    got, r = verdicts(f, accepted, head, m1)
    check(got == ["CARRIED", "CARRIED", "CARRIED"] and not r["signals"], "names too short or too common to mean one file are not searched for")
    f = Fixture(base, "s3-shared")
    f.write("other/parser_rules.txt", "a second file of the same name\n")
    f.b0 = f.commit("two files share a name")
    accepted = f.pull_request({"app/new.txt": "this reads parser_rules.txt\n"})
    m1 = f.main_moves({"lib/parser_rules.txt": "rules\n"})
    head = f.take_in(m1)
    got, r = verdicts(f, accepted, head, m1)
    check(got == ["CARRIED", "CARRIED", "CARRIED"] and not r["signals"], "a file name two files share does not say which is meant, and is not searched for")
    f.on("pr")
    git(f.repo, "reset", "-q", "--hard", f.b0)
    f.write("app/new.txt", "this reads lib/parser_rules.txt\n")
    accepted = f.commit("the pull request names the whole path")
    head = f.merge(m1)
    got, r = verdicts(f, accepted, head, m1)
    check(got == ["CARRIED", "CARRIED", "MANUAL"] and "S3" in r["signals"], "the whole path still is")
    f = Fixture(base, "s3-binary")
    f.on("pr", new=True)
    (f.repo / "app/picture.bin").write_bytes(b"\x00\x01 lib/parser_rules.txt \x00")
    accepted = f.commit("the pull request adds a binary file")
    m1 = f.main_moves({"lib/parser_rules.txt": "rules\n"})
    head = f.take_in(m1)
    r = prove(f, accepted, head, m1, 3)
    check(r["verdict"] == "CARRIED" and r["unread"] == ["app/picture.bin"], "a binary file is not searched, and the report says which")
    f = Fixture(base, "s3-long")
    accepted = f.pull_request({"app/long.txt": "this reads lib/parser_rules.txt\n" + "x" * M.MAX_TEXT})
    m1 = f.main_moves({"lib/parser_rules.txt": "rules\n"})
    head = f.take_in(m1)
    r = prove(f, accepted, head, m1, 3)
    check(r["verdict"] == "CARRIED" and r["unread"] == ["app/long.txt"], "nor is a file longer than the limit")
    proc = cli(f, accepted, head, m1, "--level", "3")
    check("not searched for names (binary or too long): app/long.txt" in proc.stdout, "and the output says so")

    f, accepted, head, m1 = signal_case("s4", {"app/new.txt": "new\n"}, {"app/b.txt": "b, changed on main\n"})
    got, r = verdicts(f, accepted, head, m1)
    check(got == ["CARRIED", "CARRIED", "MANUAL"] and r["signals"] == {"S4": ["app/b.txt"]}, "S4: main changed a file in a directory where the pull request changed one")
    f, accepted, head, m1 = signal_case("s4-root", {"TOP.txt": "a new file at the top\n"}, {"OTHER.txt": "another at the top\n"})
    got, r = verdicts(f, accepted, head, m1)
    check(got == ["CARRIED", "CARRIED", "CARRIED"] and not r["signals"], "two files at the top of the repository are not beside each other")
    f, accepted, head, m1 = generated_case("signals-generated", {"app/new.txt": "listed in CURRENT_STATE.md\n"}, theirs={"lib/c.txt": "c, changed on main, and listed in CURRENT_STATE.md\n"})
    r = prove(f, accepted, head, m1, 3)
    check(r["verdict"] == "CARRIED" and not r["signals"], "a generated file raises no signal, on either side, also when both sides' files name it")
    check(M.SIGNAL_LEVEL == {"S1": 2, "S2": 2, "S3": 3, "S4": 3} and M.DEFAULT_LEVEL == 2 and M.LEVELS == (1, 2, 3), "the levels are the ones the decision record describes, and 2 is the default")

# --- 9. this repository --------------------------------------------------------------------------
print("9. this repository")


def text_of(path: Path) -> str:
    return path.read_text(encoding="utf-8")


for page, (generator, guard) in M.GENERATED.items():
    check((ROOT / page).is_file() and (ROOT / generator).is_file() and (ROOT / guard).is_file(), f"{page}, its generator and its guard are files of this repository")
    guard_code = code_of(ROOT / guard)
    check("--check" in guard_code and Path(generator).name in guard_code, f"{guard} runs {Path(generator).name} --check")
doc_gate = code_of(HERE / "workflow_doc_authority.py")
check(all(f'"{page}"' in doc_gate for page in M.GENERATED) and 'GENERATED = ["CURRENT_STATE.md", "ACTIVATION_READINESS.md"]' in doc_gate, "the generated pages are the ones the document gate calls generated")
workflows = sorted((ROOT / ".github" / "workflows").glob("*.yml"))
check(len(workflows) > 10 and not any("merge_up_proof" in code_of(w) for w in workflows), "no workflow runs the tool: it gates nothing")
adr = text_of(ROOT / "docs" / "system" / "ADR-SYS-008_VERDICT_CARRIED_OVER_CLEAN_MERGE.md")
check("**Status:** UDKAST" in adr and "scripts/merge_up_proof.py" in adr and "ikke vedtaget" in adr, "the decision record is a draft, not adopted, and names the tool")
check("HANDOFF" in adr and "D2" in adr and "ADR-SYS-006" in adr, "it says what it leaves as it is: the owner's go stays bound to one commit (ADR-SYS-006 D2)")
index = text_of(ROOT / "docs" / "README.md")
check("system/ADR-SYS-008_VERDICT_CARRIED_OVER_CLEAN_MERGE.md" in index and "udkast, ikke vedtaget" in index.split("ADR-SYS-008_VERDICT_CARRIED_OVER_CLEAN_MERGE.md")[-1].split("\n")[0], "the index of documents lists it as a draft")
handoff = text_of(ROOT / "HANDOFF.md")
check("ADR-SYS-008" not in handoff, "HANDOFF does not refer to it: the rule for landing is unchanged")

print(f"\n===== MERGE-UP PROOF: {passed} passed, {failed} failed =====")
sys.exit(1 if failed else 0)
