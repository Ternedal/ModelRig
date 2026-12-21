"""A process tree from a Windows process table, safe against reused PIDs.

Pure logic, so it runs on any OS (tests/workflow_process_tree.py); the Windows egress-lock
contract feeds it Win32_Process rows: {pid: parent pid} and {pid: creation time in ticks}.

Windows keeps a process's ParentProcessId after the parent has exited, and PIDs are reused.
A process started long ago can therefore name, as its parent, a PID that now belongs to a
process started much later. Following ParentProcessId alone pulled unrelated processes into
the tree: on #2662 (cc0652b9, job 157076394915) the frozen worker's "tree" was 123 system
processes, and the cleanup check named them all survivors.

Two rules:
- A process is identified by (PID, creation time), never by PID alone. A recorded tree member
  survives only while a process with the same PID AND the same creation time is there.
- A link from a child to a parent counts only when the child was created no earlier than that
  parent was. Where a time is missing and the answer depends on it, the result is
  undetermined (None): missing information is not evidence that a process is unrelated, and
  a cleanup check must not pass on it (ChatGPT review 6449307213, P2.1).
"""
from __future__ import annotations


def parse_snapshot(line: str) -> tuple[dict[int, int], set[int], dict[int, int]] | None:
    """Parse the contract's PowerShell line "pid:ppid:ticks,...|pid,..." into
    ({pid: parent pid}, {pids running the frozen exe}, {pid: creation ticks}). A row with an
    empty ticks field (Windows gave no CreationDate) has no creation time; it is kept as a
    process, so the tree logic can say "undetermined" instead of ignoring it. None if the line
    is malformed or the table is empty."""
    if line.count("|") != 1:
        return None
    rows, same = line.split("|")
    if not rows.strip():
        return None  # Windows always has processes: an empty table is no answer (N2)
    parents: dict[int, int] = {}
    created: dict[int, int] = {}
    try:
        for row in (r for r in rows.split(",") if r):
            pid, parent, ticks = row.split(":")
            parents[int(pid)] = int(parent)
            if ticks:
                created[int(pid)] = int(ticks)
        return parents, {int(x) for x in same.split(",") if x}, created
    except ValueError:
        return None


class Undetermined(Exception):
    """A process's relation to the tree depends on a creation time that is not known."""


def _started_by(pid: int, parent_at: int | None, created: dict[int, int]) -> bool:
    """`pid` could have been started by a parent created at `parent_at`. Raises Undetermined
    when either time is unknown."""
    child_at = created.get(pid)
    if child_at is None or parent_at is None:
        raise Undetermined(pid)
    return child_at >= parent_at


def tree_of(root: int, parents: dict[int, int], created: dict[int, int]) -> set[int] | None:
    """`root` and every process it started, directly or not; None when a process naming a tree
    member as its parent has no known creation time (or the root has none)."""
    if created.get(root) is None:
        return None
    tree = {root}
    try:
        while True:
            more = {pid for pid, parent in parents.items()
                    if parent in tree and pid not in tree and pid != parent
                    and _started_by(pid, created.get(parent), created)}
            if not more:
                return tree
            tree |= more
    except Undetermined:
        return None


def survivors(recorded: dict[int, int] | None, parents: dict[int, int], created: dict[int, int],
              same: set[int], baseline: set[int]) -> list[int] | None:
    """What is left of a recorded tree, plus anything running the same image that was not
    there before; None when that cannot be decided.

    `recorded` is the tree as it was taken: {pid: creation time}. None or empty means no tree
    was recorded, which is not evidence of a clean exit, so the answer is None (P2.1a).

    Processes are identities (pid, creation time), never PIDs alone (P2.2, P2.3):
    - a recorded identity is still there only if the same PID has the same time now;
    - a current process is a descendant if its actual parent identity belongs to the tree. The
      actual parent is the most recent process known to have had that parent PID and to have
      been created no later than the child: a recorded or already found identity, or the PID's
      current owner. A child of a newer owner of a reused PID is therefore not ours, and a new
      descendant that got the PID of a dead member is not mistaken for that member.
    A creation time the answer depends on that is unknown makes the result None."""
    if not recorded:
        return None
    if any(pid in parents and pid not in created for pid in recorded):
        return None  # a recorded PID is there, but whether it is the same process is unknown
    tree: set[tuple[int, int]] = set(recorded.items())
    alive = {pid for pid, at in recorded.items() if created.get(pid) == at}
    descendants: set[int] = set()
    try:
        while True:
            grew = False
            for pid, parent in parents.items():
                if pid == parent or pid in descendants or pid in alive:
                    continue
                known_parent = any(q == parent for q, _ in tree)
                if not known_parent:
                    continue
                child_at = created.get(pid)
                if child_at is None:
                    raise Undetermined(pid)
                owners = {at for q, at in tree if q == parent}
                if parent in parents:
                    if parent not in created:
                        raise Undetermined(parent)
                    owners.add(created[parent])
                earlier = [at for at in owners if at <= child_at]
                if not earlier or (parent, max(earlier)) not in tree:
                    continue  # its parent is a process outside the tree that had or has that PID
                tree.add((pid, child_at))
                descendants.add(pid)
                grew = True
            if not grew:
                break
    except Undetermined:
        return None
    return sorted((same - baseline) | alive | descendants)
