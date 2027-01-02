"""Collect Kaliv's data files from old working directories into the data root.

Before v1.34.15 the RAG index, audit log, kill-switch state and device tokens
defaulted to RELATIVE paths, so they were written wherever the worker/server
happened to be launched from. After the anchoring fix they live under one data
root -- but files created before the upgrade are still sitting in those old
folders. This finds them and moves them in, so ingested knowledge and pairing
survive the upgrade.

Safe by design:
  - Never overwrites a file already in the data root that is NEWER than the
    candidate (your current state wins).
  - Copies then verifies size before removing the original (move is atomic-ish);
    with --keep it copies and leaves the original in place.
  - Dry-run by default: prints what it WOULD do. Pass --apply to act.

Usage (from the repo, on the rig):
    python -m app.migrate_data                 # dry run: show what would move
    python -m app.migrate_data --apply         # do it (move)
    python -m app.migrate_data --apply --keep   # copy, leave originals
"""
from __future__ import annotations

import argparse
import os
import shutil

from . import paths as _paths

# The data files we anchor, by their canonical basename in the data root.
DATA_FILES = [
    "modelrig-rag.db",       # RAG index
    "kaliv-audit.db",        # tool audit log
    "kaliv-tools-state.json",  # kill-switch state
    "modelrig-data.json",    # server device tokens / pairing
]


def _known_dirs() -> list[str]:
    """Directories a previous launch may have written relative data into, this checkout among them, whether they are there or not."""
    home = os.path.expanduser("~")
    dirs = [
        os.getcwd(),
        os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
        os.path.join(home, "Desktop"),
        os.path.join(home, "Desktop", "ModelRig"),
        os.path.join(home, "Desktop", "modelrig"),
        os.path.join(home, "Desktop", "modelrig-new"),
        os.path.join(home, "Desktop", "modelrig-mono"),
        os.path.join(home, "Desktop", "modelrig-monorepo"),
        home,
    ]
    # de-dup while preserving order
    seen, out = set(), []
    for d in dirs:
        rd = os.path.realpath(d)
        if rd not in seen:
            seen.add(rd)
            out.append(d)
    return out


def _candidate_dirs() -> list[str]:
    """Those that are there."""
    return [d for d in _known_dirs() if os.path.isdir(d)]


def find() -> list[tuple[str, str]]:
    """Return (source_path, dest_path) for every data file found outside the root."""
    root = _paths.data_root()
    found = []
    for d in _candidate_dirs():
        for name in DATA_FILES:
            src = os.path.join(d, name)
            dst = os.path.join(root, name)
            if os.path.realpath(src) == os.path.realpath(dst):
                continue  # already the canonical file
            if os.path.isfile(src):
                found.append((src, dst))
    return found


def _persons(apply: bool, keep: bool, settled: bool = False) -> int:
    """The persons, by another rule than the rest: which file is newer says nothing of which has the right ones. So one that
    is in the data root is never replaced, and of several that differ none is chosen. Returns how many there are that a
    person has to see to."""
    from .person_registry import PERSONS_STORE_ENV, NotMoved, TwoRegistries, move, no_move_meanwhile, not_done, old_ones, publish, settle, take_home, registry_path, unmoved, unseen

    home, old = registry_path(), {}
    if begun := not_done():
        print(f"  NOT DONE  a move of the persons that was begun is not done to the end: {begun}\n        (stop any older version first)")
        if apply and not keep:
            try:
                if settled:
                    for place in settle():
                        print(f"        {place}: see to it first")
                if not_done():
                    take_home()  # it goes on with the one that was begun
            except (NotMoved, TwoRegistries, OSError) as why:
                print(f"        {why}")
    if os.getenv(PERSONS_STORE_ENV):
        return 1 if not_done() else 0
    not_seen = unseen() + [place for place in unmoved() if place.startswith(f"{home} (")]
    for src in old_ones():
        try:
            with open(src, "rb") as file:
                old[src] = file.read()
        except OSError as why:
            not_seen.append(f"{src} (cannot be read: {type(why).__name__})")
    for place in not_seen:
        print(f"  NOT SEEN  {place}\n        (there can be persons here. Give access to it, and run this again)")
    right = None  # what is in the root, or is to be
    if os.path.exists(home):
        with open(home, "rb") as file:
            right = file.read()
    elif len(set(old.values())) == 1 and not not_seen:
        right = next(iter(old.values()))
    left = len(not_seen)
    if apply and old and not keep:
        print("  An older version that still runs can save while this is done: stop it first. Nothing is deleted; what is moved gets another name where it is.")
    for src, content in old.items():
        if not os.path.lexists(src):
            continue  # it went with the other name of it in that folder
        if content != right:
            left += 1
            print(f"  CONFLICT  {src}\n        " + ("(other persons, or another choice, are in the root. Neither is changed: decide which is right, and move the other away)" if right is not None
                  else "(there are several that differ, or places that cannot be looked at, and none is in the root. None is taken: see to the others first, and decide which is right)"))
            continue
        print(f"  {'COPY' if keep else 'MOVE'}  {src}\n     -> {home}{' (the same is there already)' if os.path.exists(home) else ''}")
        if keep:
            print("        (it keeps its name here, so an older version that is started here goes on with it: what is then changed\n"
                  "        in one is not in the other. Run again without --keep to end that)")
        if not apply:
            print("     (dry run: --apply does it)")
            continue
        try:
            if keep:
                with no_move_meanwhile():  # as a move: a backup that looks for the persons must not miss them because they came
                    publish(src, content)
            else:
                move(src)
        except NotMoved as why:
            print(f"  NOT DONE  {why}")
            left += 1
        except TwoRegistries as why:  # it came meanwhile
            print(f"  CONFLICT  {why}")
            left += 1
        except OSError as why:
            print(f"  NOT DONE  {src} ({type(why).__name__}): " + ("it is in the root, but is still here too" if os.path.exists(home) else "it is not in the root"))
            left += 1
    if not left and (begun := not_done()):
        print(f"  NOT DONE  {begun}")
        left = 1
    return left


def run(apply: bool, keep: bool, settled: bool = False) -> int:
    root = _paths.data_root()
    print(f"data root: {root}")
    left = _persons(apply, keep, settled)
    hits = find()
    if not hits:
        print("Nothing more to migrate -- no data files found in old locations.")
        return 1 if left else 0

    for src, dst in hits:
        action = "COPY" if keep else "MOVE"
        note = ""
        if os.path.exists(dst):
            if os.path.getmtime(dst) >= os.path.getmtime(src):
                print(f"  SKIP  {src}\n        (a same-or-newer {os.path.basename(dst)} is already in the root)")
                continue
            note = " (overwrites an OLDER file in the root)"
        print(f"  {action}  {src}\n     -> {dst}{note}")
        if not apply:
            continue
        os.makedirs(root, exist_ok=True)
        shutil.copy2(src, dst)
        if os.path.getsize(dst) != os.path.getsize(src):
            print(f"     ! size mismatch after copy -- left original in place")
            continue
        if not keep:
            os.remove(src)

    if not apply:
        print("\nDry run. Re-run with --apply to move the files (add --keep to copy instead).")
    else:
        print("\nDone.")
    return 1 if left else 0


def main() -> int:
    ap = argparse.ArgumentParser(description="Collect Kaliv data files into the data root.")
    ap.add_argument("--apply", action="store_true", help="actually move/copy (default: dry run)")
    ap.add_argument("--keep", action="store_true", help="copy and leave originals in place")
    ap.add_argument("--settled", action="store_true", help="with --apply: you have looked, and the persons in the data root are all there are to get from a move that was not done to the end")
    a = ap.parse_args()
    if a.settled and (a.keep or not a.apply):
        ap.error("--settled goes with --apply, and not with --keep")
    return run(a.apply, a.keep, a.settled)


if __name__ == "__main__":
    raise SystemExit(main())
