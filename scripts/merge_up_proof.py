#!/usr/bin/env python3
"""ADR-SYS-008 (draft): is this head an accepted head with main merged in, and nothing else?

A review verdict is bound to one commit. When another pull request lands, an accepted
head has to take main in before it can land itself, and that makes a new commit. Today
the new commit gets a second review, which for a clean merge finds the same thing every
time: the pull request's files are what was accepted, and the rest is main.

This tool leads that proof from git objects alone. Given the accepted commit, the head
and the main commit the head took in, it says CARRIED only when all of this holds:

  * the head contains the accepted commit and main,
  * from the accepted commit to the head there are only merges of main: each commit on
    the way has exactly two parents, the pull request's side first and a commit of main
    second, and the newest of them took in the main given,
  * at each merge, every path the pull request had changed is byte for byte and mode for
    mode what it was before the merge, and every other path is what it is on the commit
    of main that was merged in,
  * and main changed none of the pull request's paths. The one exception is a file the
    repository generates from the rest of the tree (GENERATED): there the tool asks that
    the pull request changed neither the generator nor the test that guards the file,
    and leaves the file to that test, which the required checks run on the head.

Then it looks for reasons a reader should still see the merge, by level:

  level 1  none: the facts are enough
  level 2  S1 main changed the gates themselves
           S2 the pull request changes the gates, and main changed what they run
  level 3  level 2, and
           S3 one side names a file the other side changed
           S4 main changed a file beside one the pull request changed

Level 2 asks for a reader where "green" may no longer mean what it meant when the pull
request was accepted. The signals of level 3 are printed at every level.

  CARRIED  the facts hold and no signal of the level was found                 exit 0
  SAME     the accepted commit is the head: there is nothing to carry           exit 0
  MANUAL   a fact does not hold, or a signal was found: a reader is needed      exit 1
  REFUSED  the commits do not stand in that relation, or cannot be read         exit 2

It reads only: it runs nothing from the commits it compares, fetches nothing and changes
nothing, so it needs a complete clone (not shallow, not partial). It does not know which
commit was accepted or where main stands: the caller looks both up and gives full commit
ids. A rebase, a squash and a resolved conflict are not covered; they
end as REFUSED or MANUAL. The signals go by paths and names, not by an understanding of
the code: they can miss a connection, and the required checks on the head are what
holds then.

Run: python3 scripts/merge_up_proof.py --repo . --accepted <sha> --head <sha> --main <sha>
         [--level 1|2|3] [--json FILE]
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path, PurePosixPath

FULL_SHA = re.compile(r"[0-9a-f]{40}")
IDENTIFIER = re.compile(r"[A-Za-z0-9_]+")

# A generated file, its generator, and the test in the required suite that refuses a copy
# the generator would not write.
GENERATED = {
    "CURRENT_STATE.md": ("scripts/current_state.py", "tests/workflow_current_state.py"),
    "ACTIVATION_READINESS.md": ("scripts/activation_readiness.py", "tests/workflow_activation_readiness.py"),
}
GATES = (".github/",)
LEVELS = (1, 2, 3)
DEFAULT_LEVEL = 2
SIGNAL_LEVEL = {"S1": 2, "S2": 2, "S3": 3, "S4": 3}
SIGNAL_TEXT = {
    "S1": "main changed the gates themselves",
    "S2": "the pull request changes the gates, and main changed what they run",
    "S3": "one side names a file the other side changed",
    "S4": "main changed a file beside one the pull request changed",
}
# A name shorter than this, or one of these, is in too many files to say anything.
MIN_NAME = 5
COMMON_NAMES = frozenset({
    "__init__", "README", "readme", "index", "config", "common", "utils", "helpers",
    "settings", "constants", "types", "model", "models", "client", "server", "state",
    "build", "tests", "test_", "android", "desktop", "worker", "backend", "scripts",
})
MAX_TEXT = 2_000_000
# Variables that would point git at other objects than the repository given.
FOREIGN_GIT = (
    "GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_OBJECT_DIRECTORY",
    "GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_COMMON_DIR", "GIT_NAMESPACE",
    "GIT_REPLACE_REF_BASE", "GIT_SHALLOW_FILE", "GIT_GRAFT_FILE",
)


class Refused(Exception):
    """The commits do not stand in the relation the proof is about, or cannot be read."""


class Repo:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.env = {k: v for k, v in os.environ.items() if k not in FOREIGN_GIT}
        self.env.update(GIT_OPTIONAL_LOCKS="0", GIT_NO_REPLACE_OBJECTS="1", GIT_NO_LAZY_FETCH="1", LC_ALL="C")
        self._trees: dict[str, dict[str, tuple[str, str, str]]] = {}

    def run(self, *args: str) -> subprocess.CompletedProcess:
        try:
            return subprocess.run(
                ["git", "--no-replace-objects", *args], cwd=str(self.path), env=self.env, capture_output=True,
            )
        except OSError as exc:
            raise Refused(f"git cannot be run in {self.path} ({exc})") from exc

    def out(self, *args: str) -> str:
        proc = self.run(*args)
        if proc.returncode != 0:
            raise Refused(f"git {' '.join(args)} failed: {proc.stderr.decode('utf-8', 'replace').strip()}")
        return proc.stdout.decode("utf-8", "surrogateescape")

    def check_readable(self) -> None:
        if self.out("rev-parse", "--is-shallow-repository").strip() != "false":
            raise Refused("the repository is a shallow clone: what contains what cannot be known from it")
        partial = self.run("config", "--get-regexp", r"^(remote\..*\.promisor|extensions\.partialclone)$")
        if partial.returncode == 0 and partial.stdout.strip():
            raise Refused("the repository is a partial clone: it leaves objects out, and the proof fetches nothing")
        common = Path(self.out("rev-parse", "--git-common-dir").strip())
        if not common.is_absolute():
            common = self.path / common
        if (common / "info" / "grafts").exists():
            raise Refused("the repository has a grafts file: its parents are not the commits' own")

    def kind(self, sha: str) -> str:
        proc = self.run("cat-file", "-t", sha)
        return proc.stdout.decode("ascii", "replace").strip() if proc.returncode == 0 else ""

    def parents(self, sha: str) -> list[str]:
        return self.out("rev-list", "--parents", "-n", "1", sha).split()[1:]

    def is_ancestor(self, older: str, newer: str) -> bool:
        proc = self.run("merge-base", "--is-ancestor", older, newer)
        if proc.returncode not in (0, 1):
            raise Refused(f"git cannot say whether {older} is in {newer}: {proc.stderr.decode('utf-8', 'replace').strip()}")
        return proc.returncode == 0

    def merge_bases(self, a: str, b: str) -> list[str]:
        proc = self.run("merge-base", "--all", a, b)
        if proc.returncode not in (0, 1):
            raise Refused(f"git cannot find where {a} and {b} part: {proc.stderr.decode('utf-8', 'replace').strip()}")
        return proc.stdout.decode("ascii", "replace").split()

    def tree(self, sha: str) -> dict[str, tuple[str, str, str]]:
        """path -> (mode, type, object id) of every entry in the commit's tree."""
        if sha not in self._trees:
            entries: dict[str, tuple[str, str, str]] = {}
            for entry in self.out("ls-tree", "-r", "-z", sha).split("\0"):
                if not entry:
                    continue
                meta, path = entry.split("\t", 1)
                mode, kind, oid = meta.split(" ")
                entries[path] = (mode, kind, oid)
            self._trees[sha] = entries
        return self._trees[sha]

    def text(self, oid: str) -> str | None:
        """The blob as text, or None when it is binary or too long to search."""
        proc = self.run("cat-file", "blob", oid)
        if proc.returncode != 0:
            raise Refused(f"blob {oid} cannot be read")
        data = proc.stdout
        if len(data) > MAX_TEXT or b"\0" in data[:8000]:
            return None
        return data.decode("utf-8", "replace")


def changed(a: dict, b: dict) -> set[str]:
    return {p for p in set(a) | set(b) if a.get(p) != b.get(p)}


def short(paths: list[str], limit: int = 8) -> str:
    shown = ", ".join(paths[:limit])
    return shown if len(paths) <= limit else f"{shown} and {len(paths) - limit} more"


def walk(repo: Repo, accepted: str, head: str, main: str) -> tuple[list[tuple[str, str, str]], list[str]]:
    """The merges from the accepted commit to the head, newest first, and what is wrong with the way.

    The way is the head's first parents. When every commit on it is a merge of two whose
    second parent is a commit of main, these merges are all the head adds to the accepted
    commit and main: whatever a second parent brings along is main's already.
    """
    steps: list[tuple[str, str, str]] = []
    problems: list[str] = []
    cur = head
    while cur != accepted:
        parents = repo.parents(cur)
        if len(parents) != 2:
            problems.append(f"{cur} is not a merge of two commits (parents: {len(parents)}): something was added after the accepted commit")
            break
        first, second = parents
        if not repo.is_ancestor(second, main):
            problems.append(f"{cur} took in {second}, which is not a commit of the main given")
            break
        steps.append((cur, first, second))
        cur = first
    return steps, problems


def step(repo: Repo, commit: str, before: str, took: str) -> dict:
    """One merge: the pull request's side before it, the commit of main it took in, and the result."""
    result: dict = {"commit": commit, "before": before, "took": took, "problems": [], "generated": []}
    bases = repo.merge_bases(before, took)
    if len(bases) != 1:
        result["problems"].append(f"{before} and {took} part in {len(bases)} places: the histories cross")
        return result
    base = bases[0]
    t_base, t_before, t_took, t_commit = (repo.tree(s) for s in (base, before, took, commit))
    pr_paths = changed(t_base, t_before)
    main_paths = changed(t_base, t_took)
    result.update(base=base, pr_paths=sorted(pr_paths), main_paths=sorted(main_paths))
    overlap_bad: list[str] = []
    for path in sorted(pr_paths & main_paths):
        guard = GENERATED.get(path)
        if guard and not (set(guard) & pr_paths) and all(g in t_commit for g in guard):
            result["generated"].append(path)
        else:
            overlap_bad.append(path)
    if overlap_bad:
        result["problems"].append(f"both the pull request and main changed: {short(overlap_bad)}")
    expected = dict(t_took)
    for path in pr_paths:
        if path in t_before:
            expected[path] = t_before[path]
        else:
            expected.pop(path, None)
    differs = sorted(
        p for p in set(expected) | set(t_commit)
        if expected.get(p) != t_commit.get(p) and p not in result["generated"] and p not in overlap_bad
    )
    pr_differs = [p for p in differs if p in pr_paths]
    other_differs = [p for p in differs if p not in pr_paths]
    if pr_differs:
        result["problems"].append(f"not what the pull request had before the merge: {short(pr_differs)}")
    if other_differs:
        result["problems"].append(f"not what main has: {short(other_differs)}")
    result["identical_to_main"] = len(t_commit) - len([p for p in pr_paths if p in t_commit])
    return result


def names_of(path: str, shared: set[str]) -> set[str]:
    """What another file would call this one: its path, and its file name and stem when no other file has them."""
    pure = PurePosixPath(path)
    names = {path}
    names.update(n for n in (pure.name, pure.stem) if n not in shared)
    return {n for n in names if len(n) >= MIN_NAME and n not in COMMON_NAMES}


def shared_names(tree: dict) -> set[str]:
    """File names and stems that more than one path of the tree has: they do not say which file is meant."""
    seen: set[str] = set()
    shared: set[str] = set()
    for path in tree:
        pure = PurePosixPath(path)
        for name in {pure.name, pure.stem}:
            (shared if name in seen else seen).add(name)
    return shared


def named(text: str, words: set[str], name: str) -> bool:
    if IDENTIFIER.fullmatch(name):
        return name in words
    at = text.find(name)
    while at != -1:
        before = text[at - 1] if at else ""
        after = text[at + len(name)] if at + len(name) < len(text) else ""
        if not (before.isalnum() or before == "_") and not (after.isalnum() or after == "_"):
            return True
        at = text.find(name, at + 1)
    return False


def references(
    repo: Repo, readers: list[str], reader_tree: dict, others: list[str], other_tree: dict, whose: str, other: str,
) -> tuple[list[str], list[str]]:
    """Which of the readers' files name one of the others' paths; and which readers could not be searched."""
    found: list[str] = []
    unread: list[str] = []
    shared = shared_names(other_tree)
    wanted = [(path, names_of(path, shared)) for path in others]
    for reader in readers:
        entry = reader_tree.get(reader)
        if entry is None or entry[1] != "blob":
            continue
        text = repo.text(entry[2])
        if text is None:
            unread.append(reader)
            continue
        words = set(IDENTIFIER.findall(text))
        for path, names in wanted:
            hit = sorted(n for n in names if named(text, words, n))
            if hit:
                found.append(f"{whose} {reader} names {other} {path} (as {hit[0]})")
    return found, unread


def signals(repo: Repo, accepted: str, main: str) -> tuple[dict[str, list[str]], list[str]]:
    bases = repo.merge_bases(accepted, main)
    if len(bases) != 1:
        return {}, []
    t_base, t_accepted, t_main = repo.tree(bases[0]), repo.tree(accepted), repo.tree(main)
    pr = sorted(changed(t_base, t_accepted) - set(GENERATED))
    mn = sorted(changed(t_base, t_main) - set(GENERATED))
    found: dict[str, list[str]] = {}
    gates_main = [p for p in mn if p.startswith(GATES)]
    if gates_main:
        found["S1"] = gates_main
    if any(p.startswith(GATES) for p in pr):
        runs = [p for p in mn if not p.endswith(".md")]
        if runs:
            found["S2"] = runs
    pr_names, unread_pr = references(repo, pr, t_accepted, mn, t_main, "the pull request's", "main's")
    main_names, unread_main = references(repo, mn, t_main, pr, t_accepted, "main's", "the pull request's")
    if pr_names or main_names:
        found["S3"] = pr_names + main_names
    beside = {str(PurePosixPath(p).parent) for p in pr} - {"."}
    near = [p for p in mn if str(PurePosixPath(p).parent) in beside]
    if near:
        found["S4"] = near
    return found, sorted(unread_pr + unread_main)


def prove(repo: Repo, accepted: str, head: str, main: str, level: int) -> dict:
    report: dict = {
        "accepted": accepted, "head": head, "main": main, "level": level,
        "steps": [], "problems": [], "signals": {}, "unread": [],
    }
    for name, sha in (("accepted", accepted), ("head", head), ("main", main)):
        if not FULL_SHA.fullmatch(sha):
            raise Refused(f"{name} is not a full commit id: {sha}")
    repo.check_readable()
    for name, sha in (("accepted", accepted), ("head", head), ("main", main)):
        if repo.kind(sha) != "commit":
            raise Refused(f"{name} {sha} is not a commit in this repository (fetch it first)")
    if accepted == head:
        report["verdict"] = "SAME"
        return report
    if not repo.is_ancestor(accepted, head):
        raise Refused("the head does not contain the accepted commit (a rebase or a squash is not covered)")
    if not repo.is_ancestor(main, head):
        raise Refused("the head does not contain the main given")
    if repo.is_ancestor(accepted, main):
        raise Refused("the accepted commit is already in the main given")
    steps, problems = walk(repo, accepted, head, main)
    if not problems and steps[0][2] != main:
        raise Refused(f"the newest merge took in {steps[0][2]}, not the main given")
    report["problems"].extend(problems)
    if not problems:
        for commit, before, took in reversed(steps):
            one = step(repo, commit, before, took)
            report["steps"].append(one)
            report["problems"].extend(f"at {commit}: {p}" for p in one["problems"])
    report["signals"], report["unread"] = signals(repo, accepted, main)
    asked = sorted(s for s in report["signals"] if SIGNAL_LEVEL[s] <= level)
    report["asked"] = asked
    report["verdict"] = "CARRIED" if not report["problems"] and not asked else "MANUAL"
    return report


def render(report: dict) -> str:
    lines = [
        "merge-up proof (ADR-SYS-008, draft)",
        f"  accepted  {report['accepted']}",
        f"  head      {report['head']}",
        f"  main      {report['main']}  (as the caller gives it)",
    ]
    verdict = report["verdict"]
    if verdict == "SAME":
        lines.append("===== MERGE-UP PROOF: SAME; the accepted commit is the head =====")
        return "\n".join(lines)
    lines.append("facts")
    lines.append("  OK    the head contains the accepted commit and the main given")
    for one in report["steps"]:
        if one["problems"]:
            continue
        pr, mn = one["pr_paths"], one["main_paths"]
        lines.append(
            f"  OK    {one['commit'][:12]} took in {one['took'][:12]}: the pull request's {len(pr)} paths are what they were, "
            f"and {one['identical_to_main']} other paths are what main has (main changed {len(mn)})"
        )
        for path in one["generated"]:
            lines.append(f"        generated: {path} was changed on both sides and is left to {GENERATED[path][1]}")
    for problem in report["problems"]:
        lines.append(f"  FAIL  {problem}")
    lines.append(f"signals (level {report['level']} asks for a reader at: {', '.join(s for s in SIGNAL_LEVEL if SIGNAL_LEVEL[s] <= report['level']) or 'none'})")
    if not report["signals"]:
        lines.append("  none found")
    for name in sorted(report["signals"]):
        mark = "ASKS" if name in report["asked"] else "note"
        lines.append(f"  {mark}  {name} {SIGNAL_TEXT[name]}: {short(report['signals'][name], 6)}")
    if report["unread"]:
        lines.append(f"  not searched for names (binary or too long): {short(report['unread'], 6)}")
    why = []
    if report["problems"]:
        why.append(f"{len(report['problems'])} fact(s) do not hold")
    if report["asked"]:
        why.append("signals " + ", ".join(report["asked"]))
    tail = f"; {'; '.join(why)}" if why else f"; {len(report['steps'])} merge(s) of main, facts hold, no signal asks for a reader"
    lines.append(f"===== MERGE-UP PROOF: {verdict} at level {report['level']}{tail} =====")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Is this head an accepted head with main merged in, and nothing else? (ADR-SYS-008, draft)",
    )
    parser.add_argument("--repo", default=".", help="a complete clone that holds the three commits (not shallow, not partial)")
    parser.add_argument("--accepted", required=True, help="the full id of the commit the review accepted")
    parser.add_argument("--head", required=True, help="the full id of the pull request's head now")
    parser.add_argument("--main", required=True, help="the full id of the main commit the head took in")
    parser.add_argument("--level", type=int, choices=LEVELS, default=DEFAULT_LEVEL, help="which signals ask for a reader")
    parser.add_argument("--json", dest="json_out", help="also write the report here as JSON")
    args = parser.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="backslashreplace")
    try:
        report = prove(Repo(Path(args.repo)), args.accepted, args.head, args.main, args.level)
    except Refused as exc:
        report = {
            "accepted": args.accepted, "head": args.head, "main": args.main, "level": args.level,
            "verdict": "REFUSED", "reason": str(exc),
        }
        print(f"===== MERGE-UP PROOF: REFUSED; {exc} =====")
    else:
        print(render(report))
    if args.json_out:
        Path(args.json_out).write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return {"CARRIED": 0, "SAME": 0, "MANUAL": 1}.get(report["verdict"], 2)


if __name__ == "__main__":
    sys.exit(main())
