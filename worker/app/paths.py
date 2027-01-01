"""One place that decides WHERE the worker's persistent data lives.

Why this module exists: every persistent file the worker owns -- the RAG index,
the tool audit log, the kill-switch state -- used to default to a RELATIVE path
("./modelrig-rag.db" etc.). Relative to the working directory, that is: start
the worker from a different folder and it reads a *different* (or empty) file.

That is exactly the bug that made a paired phone get 401 (the server's device
token file was relative too, fixed separately): the rig "forgot" its state
purely because it was launched from a different directory. For the RAG index the
same footgun silently empties the knowledge base; for the kill-switch it silently
re-arms tools; for the audit log it splits a security record across files.

The fix, in one place so it cannot drift: anchor every data file under a single
DATA ROOT that does NOT depend on the working directory.

Resolution order for the root:
  1. KALIV_DATA_DIR, if set (an explicit absolute location wins).
  2. %LOCALAPPDATA%\\Kaliv on Windows / ~/.local/share/kaliv elsewhere -- a
     stable per-user location, created if missing.

Each individual file keeps its own env override (MODELRIG_DB, KALIV_AUDIT_DB,
KALIV_TOOLS_STATE) for people who set absolute paths already; those are honoured
untouched. Only the RELATIVE defaults get anchored -- so this is backwards
compatible: anyone already passing an absolute path sees no change.

Control Center read projections are different: observing a stopped/empty rig must
not create the data root merely by asking where a database would live. For that
case ``peek_data_root`` / ``peek_resolve`` compute the exact same path WITHOUT
mkdir or migration side effects. Writer code should keep using ``data_root`` /
``resolve``.
"""
from __future__ import annotations

import errno
import os


def itself(path: str | os.PathLike[str], *, folder: bool = False) -> str:
    """The one file or folder that the system opens by this name, or makes: every link followed, also to what is not made
    yet. ``os.path.realpath`` answers for a name that cannot be opened too, where ``..`` leads back from a folder that is
    not there, and is then another file than the one a reader gets. Here that is an error, and no FileNotFoundError: it
    may not be taken for a file that is not made yet. What is there is also asked for by the name itself: whatever the
    rule here says, one the system does not open is refused. A name for a file may not end as one for a folder."""
    name = os.fspath(path)
    if os.name == "nt":  # it takes ".." out of a name before it looks
        real, for_a_folder = os.path.realpath(name), name.endswith(("\\", "/"))
    else:
        real, for_a_folder = _walked(name)
    try:
        os.stat(name)  # any other error than that it is not there is what somebody who opens it would get too
    except FileNotFoundError as why:
        if os.path.lexists(real):
            raise OSError(errno.EINVAL, "this name does not lead to the file it seems to", name) from why
        if for_a_folder and not folder:
            raise OSError(errno.EINVAL, "this is the name of a folder, and is to be a file", name) from why
        above = os.path.dirname(real)
        while not os.path.lexists(above) and os.path.dirname(above) != above:
            above = os.path.dirname(above)
        if os.path.lexists(above) and not os.path.isdir(above):  # Windows only says that it is not there
            raise NotADirectoryError(errno.ENOTDIR, f"{above} is a file", name) from why
        if os.name == "nt":
            _of_its_kind(os.path.abspath(name), folder)
    return real


def _of_its_kind(path: str, folder: bool) -> None:
    """On Windows a link is made for a file or for a folder, and one to what is not there yet does not open when it comes if
    it is the other kind."""
    step, to_a_folder = path, folder
    while os.path.dirname(step) != step:
        if os.path.islink(step) and not os.path.exists(step) and bool(os.lstat(step).st_file_attributes & 0x10) != to_a_folder:
            raise OSError(errno.EINVAL, f"{step} is a link for a {'file' if to_a_folder else 'folder'}, and is to lead to the other", path)
        step, to_a_folder = os.path.dirname(step), True


def _walked(path: str) -> tuple[str, bool]:
    """Step by step, as the system goes, and whether it ends as only the name of a folder does."""
    todo = os.path.join(os.getcwd(), path).split("/")[::-1]
    here, links, made, for_a_folder = "/", 0, True, True
    while todo:
        part = todo.pop()
        for_a_folder = part in ("", ".", "..")
        if part in ("", "."):
            continue
        if part == "..":
            if not made:
                raise OSError(errno.EINVAL, f"this name leads back out of a folder that is not there ({here})", path)
            if not os.path.isdir(here):
                raise NotADirectoryError(errno.ENOTDIR, f"{here} is a file", path)
            here = os.path.dirname(here)
            continue
        here = os.path.join(here, part)
        if not made or not os.path.lexists(here) and _is_none(here):
            made = False
        elif os.path.islink(here):
            links += 1
            if links > 40:
                raise OSError(errno.ELOOP, "links that lead in a ring", path)
            to = os.readlink(here)
            here = "/" if os.path.isabs(to) else os.path.dirname(here)
            todo += to.split("/")[::-1]
    return here, for_a_folder


def _is_none(path: str) -> bool:
    """True, or the error that kept it from being seen."""
    try:
        os.lstat(path)
        return False
    except FileNotFoundError:
        return True


def peek_data_root() -> str:
    """Return the stable data-root path without creating it."""
    explicit = os.getenv("KALIV_DATA_DIR")
    if explicit:
        return explicit
    if os.name == "nt":
        base = os.getenv("LOCALAPPDATA") or os.path.join(
            os.path.expanduser("~"), "AppData", "Local")
        return os.path.join(base, "Kaliv")
    base = os.getenv("XDG_DATA_HOME") or os.path.join(
        os.path.expanduser("~"), ".local", "share")
    return os.path.join(base, "kaliv")


def data_root() -> str:
    """The stable directory all relative data files are anchored under."""
    root = peek_data_root()
    os.makedirs(root, exist_ok=True)
    return root


def peek_resolve(
    path: str,
    *,
    env: str | None = None,
    default_name: str | None = None,
) -> str:
    """Resolve the same persistent path as :func:`resolve`, without mutation.

    Explicit env overrides and absolute paths preserve the existing semantics.
    Only a relative default needs the computed (but uncreated) data root.
    """
    if env:
        value = os.getenv(env)
        if value:
            return value
    if os.path.isabs(path):
        return path
    name = default_name or os.path.basename(path)
    return os.path.join(peek_data_root(), name)


def resolve(path: str, *, env: str | None = None, default_name: str | None = None) -> str:
    """Resolve a data file path so it never depends on the working directory.

    - If `env` is set and holds a value, use it verbatim (absolute or not -- the
      caller asked for it explicitly).
    - Else if `path` is already absolute, use it.
    - Else anchor the file's BASENAME under data_root(). A relative default like
      "./modelrig-rag.db" becomes "<data_root>/modelrig-rag.db".

    default_name lets a caller force the basename under the root regardless of
    the relative default's spelling.
    """
    if env:
        value = os.getenv(env)
        if value:
            return value
    if os.path.isabs(path):
        return path
    name = default_name or os.path.basename(path)
    return os.path.join(data_root(), name)
