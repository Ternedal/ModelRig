"""A process tree from a Windows process table, safe against reused parent PIDs.

Pure logic, so it runs on any OS (tests/workflow_process_tree.py); the Windows egress-lock
contract feeds it Win32_Process rows.

Windows keeps a process's ParentProcessId after the parent has exited, and PIDs are reused.
A process started long ago can therefore name, as its parent, a PID that now belongs to a
process started much later. Following ParentProcessId alone then pulls unrelated processes
into the tree: on #2662 (cc0652b9, job 157076394915) the frozen worker's "tree" was 123
system processes, and the cleanup check reported all of them as survivors. A real child is
started after its parent, so a link counts only when the child's creation time is not
earlier than the parent's. A process whose creation time is unknown is not linked.
"""
from __future__ import annotations


def is_child(pid: int, parent: int, parents: dict[int, int], created: dict[int, int]) -> bool:
    """`pid` was started by the process that now has PID `parent`."""
    if parents.get(pid) != parent or pid == parent:
        return False
    child_at, parent_at = created.get(pid), created.get(parent)
    return child_at is not None and parent_at is not None and child_at >= parent_at


def tree_of(root: int, parents: dict[int, int], created: dict[int, int]) -> set[int]:
    """`root` and every process it started, directly or not."""
    tree = {root}
    while True:
        more = {pid for pid, parent in parents.items()
                if parent in tree and pid not in tree and is_child(pid, parent, parents, created)}
        if not more:
            return tree
        tree |= more


def survivors(tree: set[int], recorded: dict[int, int], parents: dict[int, int],
              created: dict[int, int], same: set[int], baseline: set[int]) -> list[int]:
    """Processes of a recorded tree, or running the same image, that are still there.

    `recorded` holds the tree's creation times as they were when the tree was taken, and they
    win over the table's: the root may be gone (an orphan keeps its dead parent's PID, and the
    parent has no row any more), or its PID may belong to a newer process. A recorded PID
    counts only while its parent is a recorded PID that really started it, so a reused PID is
    not mistaken for a survivor."""
    times = {**created, **recorded}
    linked = {pid for pid in tree
              if pid in parents and parents[pid] in tree and is_child(pid, parents[pid], parents, times)}
    return sorted((same - baseline) | linked)
