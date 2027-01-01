#!/usr/bin/env python3
"""Judge the shards of the repository's Python suite together.

exact-head-qualification runs the suite in shards on separate machines: the same loop
over the same files, each shard taking every Nth file. Each shard writes a record of
what it ran: a first line with the commit and which shard it is, then one line for every
test with its path, exit status and seconds.

`verdict` reads the records and the list of files the suite is (the loop's own globs,
expanded by the shell on the commit under test) and refuses unless:

  * there is exactly one record from each shard 1..N, and each says N shards,
  * every record is of the commit under test,
  * every file of the suite was run exactly once, and ended 0,
  * it was run by the shard the loop gives it to: the files are numbered in the order
    the shell gives them, and file number i belongs to shard (i - 1) mod N + 1,
  * and nothing was run that is not a file of the suite.

It goes by the tests' names, not by how many there were: a shard that ran the right
number of other tests does not pass.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

HEADER = "#"


def read_record(path: Path) -> tuple[dict | None, list[tuple[str, str, str]], list[str]]:
    """(header, rows, problems) of one record file."""
    problems: list[str] = []
    try:
        lines = path.read_text(encoding="utf-8").split("\n")
    except (OSError, UnicodeDecodeError) as exc:
        return None, [], [f"{path.name}: cannot be read ({exc})"]
    if lines and lines[-1] == "":
        lines.pop()
    if not lines:
        return None, [], [f"{path.name}: is empty"]
    first = lines[0].split("\t")
    if len(first) != 4 or first[0] != HEADER or not first[2].isdigit() or not first[3].isdigit():
        return None, [], [f"{path.name}: the first line is not '#<TAB>commit<TAB>shard<TAB>shards'"]
    header = {"sha": first[1], "shard": int(first[2]), "shards": int(first[3])}
    rows: list[tuple[str, str, str]] = []
    for number, line in enumerate(lines[1:], start=2):
        fields = line.split("\t")
        if len(fields) != 3 or not fields[0] or not fields[2].isdigit():
            problems.append(f"{path.name}, line {number}: not 'path<TAB>exit<TAB>seconds'")
            continue
        rows.append((fields[0], fields[1], fields[2]))
    return header, rows, problems


def verdict(records: list[Path], expected: list[str], shards: int, sha: str) -> tuple[list[str], dict]:
    """(problems, what was seen). An empty list of problems is a pass."""
    problems: list[str] = []
    seen: dict[int, dict] = {}
    ran: dict[str, list[tuple[int, str]]] = {}
    if shards < 1:
        return [f"{shards} shards is not a number of shards"], {}
    if len(set(expected)) != len(expected):
        problems.append("the suite's list names a file twice")
    if not expected:
        problems.append("the suite's list is empty")
    for path in records:
        header, rows, bad = read_record(path)
        problems += bad
        if header is None:
            continue
        shard = header["shard"]
        if header["shards"] != shards:
            problems.append(f"{path.name}: says {header['shards']} shards, {shards} expected")
        if not 1 <= shard <= shards:
            problems.append(f"{path.name}: shard {shard} is not one of 1 to {shards}")
            continue
        if header["sha"] != sha:
            problems.append(f"{path.name}: is of commit {header['sha']!r}, not of {sha!r}")
        if shard in seen:
            problems.append(f"two records from shard {shard}")
            continue
        seen[shard] = {"tests": len(rows), "seconds": sum(int(row[2]) for row in rows)}
        for name, status, _ in rows:
            ran.setdefault(name, []).append((shard, status))
    for shard in range(1, shards + 1):
        if shard not in seen:
            problems.append(f"no record from shard {shard}")
    wanted = set(expected)
    for index, name in enumerate(expected):
        runs = ran.get(name, [])
        owner = index % shards + 1  # as the loop: $(( (index - 1) % SHARDS + 1 )), counted from 1
        if not runs:
            problems.append(f"{name}: was not run by any shard")
        elif len(runs) > 1:
            problems.append(f"{name}: was run {len(runs)} times (shards {sorted(shard for shard, _ in runs)})")
        for shard, status in runs:
            if status != "0":
                problems.append(f"{name}: ended {status} in shard {shard}")
            if shard != owner:
                problems.append(f"{name}: was run by shard {shard}; the loop gives it to shard {owner}")
    for name in sorted(ran):
        if name not in wanted:
            problems.append(f"{name}: was run but is not a file of the suite")
    return problems, {"shards": seen, "ran": len(ran), "expected": len(expected)}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    sub = parser.add_subparsers(dest="command", required=True)
    judge = sub.add_parser("verdict", help="judge the shards' records against the suite's files")
    judge.add_argument("--records", type=Path, required=True, help="the directory the records were fetched into")
    judge.add_argument("--shards", type=int, required=True)
    judge.add_argument("--sha", required=True, help="the commit under test")
    judge.add_argument("--delegated", action="append", default=[], help="a file the loop hands to another job")
    judge.add_argument("files", nargs="*", help="the loop's globs, expanded by the shell")
    args = parser.parse_args(argv)
    expected: list[str] = []
    for name in args.files:
        if name in args.delegated or not Path(name).is_file():
            continue  # as the loop: `[ -e "$f" ] || continue`, and the delegated file
        expected.append(name)
    records = sorted(args.records.rglob("*.tsv")) if args.records.is_dir() else []
    problems, seen = verdict(records, expected, args.shards, args.sha)
    for shard in sorted(seen.get("shards", {})):
        item = seen["shards"][shard]
        print(f"  shard {shard} of {args.shards}: {item['tests']} tests, {item['seconds']} s")
    for problem in problems[:40]:
        print(f"SUITE: {problem}")
    if len(problems) > 40:
        print(f"SUITE: and {len(problems) - 40} more")
    print(f"===== PYTHON SUITE IN SHARDS: {'OK' if not problems else 'NOT OK'}; {len(records)} records, "
          f"{seen.get('ran', 0)} tests run, {len(expected)} in the suite =====")
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
