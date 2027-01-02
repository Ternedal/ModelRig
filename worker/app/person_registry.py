"""Multi-person Person Profile registry (#752).

One stable identity per person; versioned body, voice and personality
components underneath it. The rule this module exists to enforce:

    Body, voice and personality are NEVER activated independently.

Component revisions are candidates. The only thing that can be active is
an approved *Person Revision* -- a specific triple such as

    person-r0007 = body-r0003 + voice-r0002 + personality-r0005

and a Person Revision can only be created when a compatibility review has
explicitly confirmed all four checks (body<->voice, voice<->personality,
body<->personality, overall coherence). A new component revision changes
nothing about the active person until it is part of an approved revision.

Identity: ``person-<32 lowercase hex>``. Body ids, VoiceRig voice ids,
Stash performer ids and display names are component/source identities and
are deliberately not the person's stable id.

Persistence is a single JSON document written atomically; the registry is
small (people, not events) and this keeps the worker dependency-free.
"""

from __future__ import annotations

import errno
import json
import os
import re
import secrets
import tempfile
import threading
from contextlib import contextmanager, nullcontext
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from . import paths as _paths

PERSONS_STORE_ENV = "KALIV_PERSONS_STORE"
DEFAULT_STORE = "persons-registry.json"
MOVED = ".moved-to-the-data-root"
MOVING = ".being-moved"
MOVED_FROM = ".moved-from"
LOCK_WAIT = 2.0  # seconds; who has it writes one small file, or is a restore

PERSON_ID_RE = re.compile(r"^person-[0-9a-f]{32}$")
REVISION_RE = re.compile(r"^(body|voice|personality|person)-r\d{4}$")
REVIEW_CHECKS = ("body_voice", "voice_personality", "body_personality", "overall")
SCHEMA = "modelrig-person-registry/v1"


def registry_path() -> str:
    """Where the persons are: in the data root, as all else the rig has. One place, for the worker, the backup and the tools,
    from whatever folder they are started. Asking makes nothing."""
    return _paths.peek_resolve(DEFAULT_STORE, env=PERSONS_STORE_ENV)


class TwoRegistries(RuntimeError):
    """There is one in the data root and another one elsewhere, and only a person can say which is right."""


class NotMoved(RuntimeError):
    """There are persons from before that are not in their place, or not only there. The worker does not go on past it."""


def publish(source: str | os.PathLike[str], content: bytes | None = None) -> bool:
    """A registry from elsewhere put in its place, if there is none. Never over one that is there, also not one that came
    meanwhile: then it is False if they are the same, and [TwoRegistries] if not, and both are as they were."""
    from .memory.one_writer import hold

    _there(registry_path())
    home, content = Path(_paths.itself(registry_path())), Path(source).read_bytes() if content is None else content
    home.parent.mkdir(parents=True, exist_ok=True)
    with hold(home, wait=LOCK_WAIT):
        if not os.path.lexists(home):
            handle, new = tempfile.mkstemp(prefix=f".{DEFAULT_STORE}-", dir=home.parent)
            try:
                with os.fdopen(handle, "wb") as out:
                    out.write(content)
                    out.flush()
                    os.fsync(out.fileno())
                try:
                    if os.name == "nt":
                        os.rename(new, home)  # on Windows it refuses a name that is taken
                    else:
                        os.link(new, home)
                    return True
                except FileExistsError:
                    pass
            finally:
                if os.path.exists(new):
                    os.remove(new)
        if home.is_file() and home.read_bytes() == content:
            return False
    raise TwoRegistries(f"{home} and {source} are two different registries of persons. Nothing is changed")


# Where persons have been moved from is written beside the registry, and is never taken away. So there is no moment when
# the proof goes: whether a move is done is not only what was written, but what lies in those folders now.
_BEGUN, _DONE = "begun", "done"


def _record() -> Path:
    return Path(_paths.itself(registry_path()) + MOVED_FROM)


def _sources() -> dict[Path, str]:
    """Each old registry a move was begun for, and if it was seen to be done. An error if that cannot be read."""
    record = _record()
    try:
        doc = json.loads(record.read_text(encoding="utf-8"))
        sources = {Path(path): state for path, state in doc["sources"].items()}
    except FileNotFoundError:
        return {}
    except (ValueError, KeyError, TypeError, AttributeError) as why:
        raise OSError(errno.EIO, "it does not say where the persons are moved from", str(record)) from why
    if not all(path.is_absolute() and path.name == DEFAULT_STORE and state in (_BEGUN, _DONE) for path, state in sources.items()):
        raise OSError(errno.EIO, "it does not say where the persons are moved from", str(record))
    return sources


def _write_sources(sources: dict[Path, str]) -> None:
    record = _record()
    handle, new = tempfile.mkstemp(prefix=f".{DEFAULT_STORE}-", dir=record.parent)
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as out:
            json.dump({"sources": {str(path): state for path, state in sources.items()}}, out)
            out.flush()
            os.fsync(out.fileno())
        os.replace(new, record)
        _sync(record.parent)
    except BaseException:
        if os.path.exists(new):
            os.remove(new)
        raise


def _sync(folder: Path) -> None:
    """The names in it, and not only what is in the files. Windows has no such thing to ask for."""
    if os.name != "nt":
        handle = os.open(folder, os.O_RDONLY)
        try:
            os.fsync(handle)
        except OSError as why:
            if why.errno != errno.EINVAL:  # some file systems cannot do it for a folder
                raise
        finally:
            os.close(handle)


def _left(old: Path) -> tuple[list[Path], OSError | None]:
    """What is there now under the names an older version, or a move, has for the registry, and the error if one of them cannot
    be looked at. Each for itself: that one cannot be seen takes nothing from that the other can."""
    left: list[Path] = []
    unseen: OSError | None = None
    for path in (old.with_name(old.name + MOVING), old):
        try:
            if os.path.lexists(path) or _look(str(path)):  # also a link that leads nowhere, or in a ring, is something
                left.append(path)
        except NotADirectoryError:
            pass
        except OSError as why:
            unseen = why
    return left, unseen


def _unsettled() -> dict[Path, str]:
    """Of the folders that persons have been moved from, each where there can be something that is not in the data root, with
    why. One that is done is so only as long as nothing is there again: an older version can have saved at any moment of the
    move, and after it, and it is never taken for granted that it did not."""
    why_not = {}
    for old, state in _sources().items():
        if os.path.realpath(old) == os.path.realpath(registry_path()):
            continue
        left, unseen = _left(old)
        if left:
            why_not[old] = ", ".join(map(str, left))
        elif state != _DONE:
            why_not[old] = f"from {old}" + (f" (cannot be looked at: {type(unseen).__name__})" if unseen else "")
    return why_not


def not_done() -> str:
    """Why the persons in the data root may not be all there are, because a move of them is not done, or nothing. The one
    answer for the start, the tool and the backup, whether there is a registry in the data root or not."""
    try:
        recorded = _unsettled()
    except OSError as why:
        try:
            record = _record()
        except OSError:
            return ""  # nobody can say where they are at all, and [unmoved] says that
        return f"{record} cannot be read ({why.strerror or type(why).__name__})"
    return ", ".join([*recorded.values(), *(path for path in old_ones() if path.endswith(MOVING) and Path(path).with_name(DEFAULT_STORE) not in recorded)])


@contextmanager
def no_move_meanwhile(wait: float | None = None) -> Any:
    """One move at a time into a data root, wherever it is from: the record is read, and all is done, under this. Who wants to
    say what persons there are, and looks in more than one place for it, holds it too."""
    from .memory.one_writer import StoreInUse, hold

    record = _record()
    record.parent.mkdir(parents=True, exist_ok=True)
    try:
        held = hold(record, wait=LOCK_WAIT if wait is None else wait)
    except StoreInUse as why:
        raise NotMoved("somebody else is moving persons to the data root. Nothing is changed by this") from why
    with held:
        yield


def move(source: str | os.PathLike[str]) -> bool:
    """Puts the registry from an old folder in the data root ([publish]), and gives the old one another name, so that no
    older version goes on with it unseen. True if it came. Done again, it goes on from wherever it ended.

    An older version knows of no lock, and can save at any moment of this. So nothing is deleted, and each file that is there
    under a name of the registry's has to be what is in the data root before it gets the name of one that is moved. Before
    anything is done, where it is from is written in the data root, and it stays there: as long as there is a registry in that
    folder, the worker does not start, the tool does not say that it is done, and no backup is called whole ([not_done])."""
    from .memory.one_writer import StoreInUse, hold

    old = Path(source).with_name(DEFAULT_STORE)
    moving = old.with_name(DEFAULT_STORE + MOVING)
    with no_move_meanwhile():
        sources = _sources()
        left, unseen = _left(old)
        if left and old not in sources and not _there(registry_path()):
            # Before anything that can fail: one who starts from another folder next has to know of this one.
            sources[old] = _BEGUN
            _write_sources(sources)
        if unseen:
            raise NotMoved(f"what is at {old} cannot be looked at ({type(unseen).__name__}), so it cannot be moved from there") from unseen
        was = sources.get(old)
        held: Any = nullcontext()
        try:
            if left or old.parent.is_dir():
                held = hold(old, wait=LOCK_WAIT)
        except (StoreInUse, OSError) as why:
            raise NotMoved(f"{old} is in use, or its folder cannot be looked at or written in ({type(why).__name__}), so it cannot be moved from there") from why
        with held:
            there = {path: path.read_bytes() for path in _left(old)[0]}
            home = Path(_paths.itself(registry_path())) if _there(registry_path()) else None
            contents = {*there.values(), *([home.read_bytes()] if home else [])}
            if len(contents) > 1:
                raise TwoRegistries(f"{' and '.join(map(str, there))} and what is in the data root are not the same" if home else f"{moving} and {old} are not the same")
            if not there:
                if was != _BEGUN:
                    return False
                if not home or not any(path.read_bytes() in contents for path in old.parent.glob(old.name + MOVED + "*")):
                    # Not even the one that was moved: the folder may not be the one it was, such as one whose disk is away.
                    raise NotMoved(f"there is nothing of the persons at {old}, also not what a move leaves there. If there is nothing more to get from it, and the ones "
                                   "in the data root are right, run python -m app.migrate_data --apply --settled")
                _write_sources({**sources, old: _DONE})
                return False
            if was != _BEGUN:
                _write_sources({**sources, old: _BEGUN})
            try:
                came = [publish(path, content) for path, content in there.items()]  # if it fails, it stays written where they are
            except StoreInUse as why:
                raise NotMoved("somebody else has the registry in the data root, so nothing could be put there") from why
            _sync(_record().parent)
            try:
                for path, content in there.items():
                    if path == old:
                        os.rename(old, moving)
                    if moving.read_bytes() != content:
                        raise NotMoved(f"{old} was changed while it was moved. The newest is in {moving}, and what was there before is in the data root. Stop the "
                                       "older version, and decide which is right")
                    aside, n = old.with_name(old.name + MOVED), 1
                    while os.path.lexists(aside):
                        n += 1
                        aside = old.with_name(f"{old.name}{MOVED}-{n}")
                    os.rename(moving, aside)
            except OSError as why:
                raise NotMoved(f"the persons are in the data root, but {old} could not be given another name ({type(why).__name__}), and an older version would go on "
                               f"with it. Rename it, and run this again") from why
            if not any(_left(old)):
                _write_sources({**sources, old: _DONE})
            if any(_left(old)):  # also if it came right now. If it comes later, the next one who asks sees it
                raise NotMoved(f"{old} was made again while it was moved: an older version is running. Stop it. What it has saved is there, and not in the data root")
    return any(came)


def settle() -> list[str]:
    """A person says that there is nothing more to get from where the moves that are not done were from, and that the persons
    in the data root are right. What lies there and can be seen is not passed over by that. Returns what still is not done."""
    with no_move_meanwhile():
        if not _there(registry_path()):
            return ["there are no persons in the data root"]
        sources, still = _sources(), []
        for old in _unsettled():
            left, _unseen = _left(old)  # what cannot be looked at is what the person has answered for, and nothing that can be seen
            if left:
                still += map(str, left)
            else:
                sources[old] = _DONE
        _write_sources(sources)
    return still


def take_home() -> bool:
    """Before, the file lay in whatever folder the worker was started from. One that is there is what this same start has
    used until now: it is moved to the data root. So is one that a move was begun for, from wherever it was. True if it was
    done. An error if it was not done to the end; then nothing is lost, and the next start goes on from there."""
    try:
        begun = _unsettled()
    except OSError:
        return False  # [not_done] says so, or [unmoved]
    came = []
    for place in begun:
        try:
            came.append(move(place))
        except (TwoRegistries, OSError) as why:
            raise NotMoved(f"the move of the persons from {place} is not done to the end: {why}. Stop any older version, and run python -m app.migrate_data --apply. "
                           "If it says CONFLICT, decide which is right, move the other away, and run it again") from why
    old = os.path.abspath(DEFAULT_STORE)
    if os.getenv(PERSONS_STORE_ENV) or os.path.realpath(old) == os.path.realpath(registry_path()):
        return any(came)
    if not any(path in old_ones() for path in (old + MOVING, old)):
        return any(came)
    try:
        beside = _there(registry_path())
    except OSError:
        return any(came)  # [unmoved] says so: it may not be settled by putting another one there
    try:
        return move(old) or any(came)
    except (TwoRegistries, OSError) as why:
        if beside:
            raise
        raise NotMoved(f"the persons in {old} could not be moved to the data root: {why}. Nothing is lost") from why


def _look(path: str) -> bool:
    """Whether there is something. An error if that cannot be known: out of reach is not the same as nothing. By the rule
    the backup has for all it takes."""
    from .backup import PERSONS_KEY, Item, _is_there

    return _is_there(Item(PERSONS_KEY, path, "file", required=False))


def _there(path: str) -> bool:
    """[_look], for the place the persons are to be in: a link to nothing there is somebody's word that they are, and is an
    error too. None of its errors is a FileNotFoundError."""
    try:
        if _look(path):
            return True
    except FileNotFoundError as why:
        raise OSError(errno.EINVAL, str(why)) from why
    if os.path.islink(path):
        raise OSError(errno.EINVAL, "a link to nothing", path)
    return False


def _read(path: str) -> tuple[Path, bytes | None]:
    """Which file the registry is, and what is in it, or None if it is known that there is none yet."""
    for _ in range(3):
        itself = Path(_paths.itself(path))
        try:
            return itself, itself.read_bytes()
        except FileNotFoundError:
            if not _there(path):
                return itself, None  # else it came meanwhile
    raise OSError(errno.EAGAIN, "it comes and goes", path)


def _also_called(path: Path) -> list[str]:
    """The other names of the file that are in its folder."""
    its = os.lstat(path)
    return [it.path for it in os.scandir(path.parent) if it.name != path.name and os.path.samestat(os.lstat(it.path), its)]


def two_names(path: str | os.PathLike[str]) -> str:
    """Why the registry cannot be changed, if it has more than one name: only one of them would get the new file, and the lock
    is beside that one alone. Nobody but a person knows whose the other is."""
    itself = Path(_paths.itself(path))
    if not itself.exists() or os.stat(itself).st_nlink < 2:
        return ""
    others = ", ".join(_also_called(itself)) or "in another folder"
    return f"{itself} has more than one name (a hard link: {others}), and must have one before it can be changed or restored. Delete the other, if it is not in use"


def _from_before() -> tuple[list[str], list[str]]:
    """What a worker is known to have used before: the registries that are there, and the places that could not be looked at."""
    from .migrate_data import _known_dirs

    old: list[str] = []
    unseen: list[str] = []
    if os.getenv(PERSONS_STORE_ENV):
        return old, unseen
    home = os.path.realpath(registry_path())
    for path in (os.path.join(folder, name) for folder in _known_dirs() for name in (DEFAULT_STORE, DEFAULT_STORE + MOVING)):
        if os.path.realpath(path) == home:
            continue
        try:
            if _look(path):
                if os.path.isfile(path):
                    old.append(path)
            elif os.path.lexists(path):
                unseen.append(f"{path} (a link to nothing)")
        except NotADirectoryError:
            pass  # one of the folders is a file: then there is nothing in it
        except OSError as why:
            unseen.append(f"{path} (cannot be looked at: {type(why).__name__})")
    return old, unseen


def old_ones() -> list[str]:
    """Registries from before that are still in a folder a worker is known to have been started from. An empty list is no
    proof: it can have been started from anywhere."""
    return _from_before()[0]


def unseen() -> list[str]:
    """Where there can be one, and nobody can tell, each with why."""
    return _from_before()[1]


def unmoved() -> list[str]:
    """Where there are persons, or can be, while none are known to be in their place."""
    home = registry_path()
    try:
        if _there(home):
            return []
    except OSError as why:
        return [f"{home} (cannot be looked at: {type(why).__name__}: {why.strerror or why})"]
    old, not_seen = _from_before()
    return old + not_seen


class RegistryError(Exception):
    status = 400


class NotFound(RegistryError):
    status = 404


class Invalid(RegistryError):
    status = 422


class Conflict(RegistryError):
    status = 409


class Busy(RegistryError):
    status = 503


class Unreadable(RegistryError):
    status = 503


def _stamp(when: datetime) -> str:
    return when.isoformat().replace("+00:00", "Z")


def _now() -> str:
    return _stamp(datetime.now(timezone.utc))


def new_person_id() -> str:
    return "person-" + secrets.token_hex(16)


@dataclass
class ComponentRevision:
    id: str
    created_at: str
    source_id: str
    note: str = ""


@dataclass
class PersonalityRevision:
    id: str
    created_at: str
    system_instructions: str
    default_language: str
    style_notes: str = ""
    feedback: str = ""


@dataclass
class PersonRevision:
    id: str
    created_at: str
    body: str
    voice: str
    personality: str
    review: dict[str, bool]
    reviewer: str
    note: str = ""
    approved: bool = True


@dataclass
class Person:
    person_id: str
    display_name: str
    created_at: str
    body_revisions: list[ComponentRevision] = field(default_factory=list)
    voice_revisions: list[ComponentRevision] = field(default_factory=list)
    personality_revisions: list[PersonalityRevision] = field(default_factory=list)
    person_revisions: list[PersonRevision] = field(default_factory=list)
    active_person_revision: str | None = None

    def revision(self, rev_id: str) -> PersonRevision | None:
        return next((r for r in self.person_revisions if r.id == rev_id), None)


def _next_id(prefix: str, existing: list[Any]) -> str:
    return f"{prefix}-r{len(existing) + 1:04d}"


def _must(held: bool, what: str) -> None:
    if not held:
        raise Invalid(f"the registry file is not whole: {what}")


def _is_text(value: Any) -> bool:
    return _is_note(value) and bool(value.strip())


def _is_note(value: Any) -> bool:
    """Text that _save can write. JSON can spell half a character (a lone surrogate),
    which UTF-8 has no way to say."""
    try:
        return isinstance(value, str) and value.encode("utf-8") is not None
    except UnicodeEncodeError:
        return False


def _is_time(value: Any) -> bool:
    """A time exactly as _now writes it."""
    try:
        return (isinstance(value, str) and value.endswith("Z")
                and _stamp(datetime.fromisoformat(value[:-1] + "+00:00")) == value)
    except ValueError:
        return False


# What the registry writes in each kind of revision, said here in its own right: the
# dataclasses above fill in what is missing and do not hold anything to its type.
_COMPONENT_V1 = {"id": _is_text, "created_at": _is_time, "source_id": _is_text, "note": _is_note}
_REVISIONS_V1 = {
    "body": ("body_revisions", _COMPONENT_V1),
    "voice": ("voice_revisions", _COMPONENT_V1),
    "personality": ("personality_revisions", {
        "id": _is_text, "created_at": _is_time, "system_instructions": _is_text,
        "default_language": _is_text, "style_notes": _is_note, "feedback": _is_note}),
    "person": ("person_revisions", {
        "id": _is_text, "created_at": _is_time, "body": _is_text, "voice": _is_text,
        "personality": _is_text, "reviewer": _is_text, "note": _is_note,
        "review": lambda v: isinstance(v, dict) and v == {c: True for c in REVIEW_CHECKS}
        and all(x is True for x in v.values()),
        "approved": lambda v: isinstance(v, bool)}),
}
_PERSON_V1 = {
    "person_id": lambda v: isinstance(v, str) and PERSON_ID_RE.fullmatch(v) is not None,
    "display_name": _is_text,
    "created_at": _is_time,
}


def _require_listed(doc: Any) -> None:
    """Raise unless it can be told from doc who there is and who is chosen: every name of the file and of a person there,
    with a value of its own kind. What is in a person's revisions is not looked at; see [_require_whole]."""
    _must(isinstance(doc, dict) and doc.get("schema") == SCHEMA, "schema")
    _must("selected_person_id" in doc and isinstance(doc.get("persons"), list), "its own fields")
    ids = set()
    for person in doc["persons"]:
        _must(isinstance(person, dict), "a person")
        for name, holds in _PERSON_V1.items():
            _must(name in person and holds(person[name]), name)
        _must(person["person_id"] not in ids, "the same person twice")
        ids.add(person["person_id"])
        for listed, _fields in _REVISIONS_V1.values():
            _must(isinstance(person.get(listed), list), listed)
        _must("active_person_revision" in person, "active_person_revision")
    chosen = doc["selected_person_id"]
    _must(chosen is None or (isinstance(chosen, str) and chosen in ids), "selected_person_id")


def _require_whole(doc: Any) -> None:
    """Raise unless doc is a registry as this version writes it: every name there, each
    value of its own kind, and every reference to something the file holds. An explicit
    null for who is chosen, or for what is activated, is an answer. Names this version
    does not know are let through beside those of the file and of a person, as they are
    when it is loaded; in a revision they are not, there either."""
    _require_listed(doc)
    for person in doc["persons"]:
        known: dict[str, dict[str, Any]] = {}
        for kind, (listed, fields) in _REVISIONS_V1.items():
            revisions = person[listed]
            for number, revision in enumerate(revisions, 1):
                _must(isinstance(revision, dict) and set(revision) == set(fields), listed)
                for name, holds in fields.items():
                    _must(holds(revision[name]), f"{listed}.{name}")
                _must(revision["id"] == f"{kind}-r{number:04d}", f"{listed}.id")
            known[kind] = {revision["id"]: revision for revision in revisions}
        for revision in known["person"].values():
            for kind in ("body", "voice", "personality"):
                _must(revision[kind] in known[kind], f"person_revisions.{kind}")
        active = person["active_person_revision"]
        _must(active is None or (isinstance(active, str) and active in known["person"]
                                 and known["person"][active]["approved"]), "active_person_revision")


def _each_name_once(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    _must(len({name for name, _ in pairs}) == len(pairs), "a name twice")
    return dict(pairs)


def damage(content: bytes) -> str:
    """What is wrong with a registry of these bytes, or nothing: by the rule of [PersonRegistry.open_whole]."""
    try:
        _require_whole(json.loads(content.decode("utf-8"), object_pairs_hook=_each_name_once))
        return ""
    except Exception as why:
        return str(why) or type(why).__name__


class PersonRegistry:
    def __init__(self, path: str | os.PathLike[str]):
        # The file itself, if the name is a link: the lock and the new file are then beside the same one for everybody, a
        # restore among them, and the link stays a link.
        self._path, self._asked = Path(_paths.itself(path)), os.path.abspath(path) if os.name == "nt" else os.path.join(os.getcwd(), os.fspath(path))
        self._lock = threading.RLock()
        self._persons: dict[str, Person] = {}
        self._selected: str | None = None
        self._load()

    # ---- persistence -------------------------------------------------------

    def _load(self, held_to: Callable[[Any], None] | None = None, *, locked: bool = False) -> dict[str, Any] | None:
        """All of it, or an error and nothing is changed. None, and nobody, if it is known that there is no file yet: one
        that cannot be read, or says nothing, is not that. Held to a rule, what is missing is an error and not a default."""
        itself, content = _read(self._asked)
        if locked and itself != self._path:
            raise OSError(errno.EAGAIN, "the link was changed, and leads to another file", self._asked)
        self._path = itself
        if content is None:
            self._persons, self._selected = {}, None
            return None
        doc = json.loads(content.decode("utf-8"), object_pairs_hook=_each_name_once if held_to else None)
        if held_to:
            held_to(doc)
        self._take(doc)
        return doc

    def read_again(self, *, whole: bool = False) -> "PersonRegistry":
        """What is in the file now: a restore, or another process, can have put something else there. For one who tells others
        who there is, so the constructor's defaults are not for it: it must be there in the file, and with [whole] all of it."""
        with self._lock:
            self._load(_require_whole if whole else _require_listed)
        return self

    @classmethod
    def open_whole(cls, path: str | os.PathLike[str]) -> "PersonRegistry":
        """The registry in the file, or an error unless the file is there and whole.

        The constructor is lenient: a field that is missing becomes its default, and a
        choice the file does not hold becomes no choice. That is right for a turn that must
        go on, and wrong for a caller that has to tell nobody chosen from not known. The
        file is read once, so what is checked is what is used."""
        itself = Path(_paths.itself(path))  # as in the constructor: what is read, locked and written is one file
        doc = json.loads(itself.read_text(encoding="utf-8"), object_pairs_hook=_each_name_once)
        _require_whole(doc)
        registry = cls.__new__(cls)
        registry._path, registry._asked = itself, os.path.abspath(path) if os.name == "nt" else os.path.join(os.getcwd(), os.fspath(path))
        registry._lock = threading.RLock()
        registry._persons = {}
        registry._selected = None
        registry._take(doc)
        return registry

    def _take(self, doc: Any) -> None:
        """All of it, or an error and nothing is changed. What is handed out before is not changed either: each time there
        are new persons."""
        if not isinstance(doc, dict) or doc.get("schema") != SCHEMA:
            raise Invalid(f"unsupported registry schema: {doc.get('schema') if isinstance(doc, dict) else None!r}")
        persons: dict[str, Person] = {}
        for raw in doc.get("persons", []):
            person = Person(
                person_id=raw["person_id"],
                display_name=raw["display_name"],
                created_at=raw["created_at"],
                body_revisions=[ComponentRevision(**x) for x in raw.get("body_revisions", [])],
                voice_revisions=[ComponentRevision(**x) for x in raw.get("voice_revisions", [])],
                personality_revisions=[PersonalityRevision(**x) for x in raw.get("personality_revisions", [])],
                person_revisions=[PersonRevision(**x) for x in raw.get("person_revisions", [])],
                active_person_revision=raw.get("active_person_revision"),
            )
            persons[person.person_id] = person
        selected = doc.get("selected_person_id")
        self._persons, self._selected = persons, selected if isinstance(selected, str) and selected in persons else None

    @contextmanager
    def _writing(self):
        """For every change: the lock beside the file, which a restore has too, and then what is in the file now. What this
        object read earlier can be from before a restore, or before another one wrote."""
        from .memory.one_writer import StoreInUse, hold

        with self._lock:
            try:
                self._path = Path(_paths.itself(self._asked))  # a link can have been changed since
            except OSError as why:
                raise Unreadable("the person registry could not be read; nothing is changed") from why
            self._path.parent.mkdir(parents=True, exist_ok=True)
            try:
                held = hold(self._path, wait=LOCK_WAIT)
            except (StoreInUse, PermissionError) as why:
                raise Busy("the persons are in use by another, or by a restore; nothing is changed") from why
            with held:
                try:
                    if why := two_names(self._path):
                        raise Conflict(why)
                    was = self._load(_require_whole, locked=True)  # or what is damaged would be written over, and be gone
                except Conflict:
                    raise
                except Exception as why:
                    raise Unreadable("the person registry could not be read; nothing is changed") from why
                try:
                    yield
                except BaseException:
                    if was is None:
                        self._persons, self._selected = {}, None
                    else:
                        self._take(was)  # what was not written is not so
                    raise

    def _save(self) -> None:
        doc = {
            "schema": SCHEMA,
            "selected_person_id": self._selected,
            "persons": [asdict(p) for p in self._persons.values()],
        }
        self._path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self._path.with_suffix(self._path.suffix + ".tmp")
        tmp.write_text(json.dumps(doc, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, self._path)

    # ---- persons -----------------------------------------------------------

    def list_persons(self) -> list[Person]:
        with self._lock:
            return list(self._persons.values())

    def get(self, person_id: str) -> Person:
        with self._lock:
            person = self._persons.get(person_id)
            if person is None:
                raise NotFound(f"unknown person: {person_id}")
            return person

    def create_person(self, display_name: str) -> Person:
        name = (display_name or "").strip()
        if not name:
            raise Invalid("display_name is required")
        with self._writing():
            person = Person(person_id=new_person_id(), display_name=name, created_at=_now())
            self._persons[person.person_id] = person
            self._save()
            return person

    # ---- component revisions (candidates only) ----------------------------

    def add_body_revision(self, person_id: str, source_id: str, note: str = "") -> ComponentRevision:
        return self._add_component(person_id, "body", source_id, note)

    def add_voice_revision(self, person_id: str, source_id: str, note: str = "") -> ComponentRevision:
        return self._add_component(person_id, "voice", source_id, note)

    def _add_component(self, person_id: str, kind: str, source_id: str, note: str) -> ComponentRevision:
        src = (source_id or "").strip()
        if not src:
            raise Invalid(f"{kind} source_id is required")
        with self._writing():
            person = self.get(person_id)
            bucket = person.body_revisions if kind == "body" else person.voice_revisions
            rev = ComponentRevision(id=_next_id(kind, bucket), created_at=_now(), source_id=src, note=note or "")
            bucket.append(rev)
            self._save()
            return rev

    def add_personality_revision(
        self,
        person_id: str,
        *,
        system_instructions: str,
        default_language: str,
        style_notes: str = "",
        feedback: str = "",
    ) -> PersonalityRevision:
        if not (system_instructions or "").strip():
            raise Invalid("system_instructions is required")
        if not (default_language or "").strip():
            raise Invalid("default_language is required")
        with self._writing():
            person = self.get(person_id)
            rev = PersonalityRevision(
                id=_next_id("personality", person.personality_revisions),
                created_at=_now(),
                system_instructions=system_instructions,
                default_language=default_language.strip(),
                style_notes=style_notes or "",
                feedback=feedback or "",
            )
            person.personality_revisions.append(rev)
            self._save()
            return rev

    # ---- person revisions (the only activatable unit) ----------------------

    def propose_person_revision(
        self,
        person_id: str,
        *,
        body: str,
        voice: str,
        personality: str,
        review: dict[str, Any],
        reviewer: str,
        note: str = "",
    ) -> PersonRevision:
        if not (reviewer or "").strip():
            raise Invalid("reviewer is required")
        missing = [c for c in REVIEW_CHECKS if review.get(c) is not True]
        if missing:
            raise Invalid("compatibility review incomplete: " + ", ".join(missing))
        with self._writing():
            person = self.get(person_id)
            if not any(r.id == body for r in person.body_revisions):
                raise Invalid(f"unknown body revision: {body}")
            if not any(r.id == voice for r in person.voice_revisions):
                raise Invalid(f"unknown voice revision: {voice}")
            if not any(r.id == personality for r in person.personality_revisions):
                raise Invalid(f"unknown personality revision: {personality}")
            rev = PersonRevision(
                id=_next_id("person", person.person_revisions),
                created_at=_now(),
                body=body,
                voice=voice,
                personality=personality,
                review={c: True for c in REVIEW_CHECKS},
                reviewer=reviewer.strip(),
                note=note or "",
            )
            person.person_revisions.append(rev)
            self._save()
            return rev

    def activate(self, person_id: str, person_revision: str) -> Person:
        """The ONLY way any body, voice or personality becomes active."""
        with self._writing():
            person = self.get(person_id)
            rev = person.revision(person_revision)
            if rev is None:
                raise NotFound(f"unknown person revision: {person_revision}")
            if not rev.approved:
                raise Conflict(f"{person_revision} is not approved")
            person.active_person_revision = rev.id
            self._save()
            return person

    # ---- selection and resolution -----------------------------------------

    def select(self, person_id: str) -> Person:
        with self._writing():
            person = self.get(person_id)
            self._selected = person.person_id
            self._save()
            return person

    @property
    def selected_person_id(self) -> str | None:
        with self._lock:
            return self._selected

    def chosen_and_all(self) -> tuple[str | None, list[Person]]:
        """Of one and the same moment."""
        with self._lock:
            return self._selected, self.list_persons()

    def chosen_and_active(self) -> tuple[str | None, dict[str, Any] | None]:
        """Of one and the same moment."""
        with self._lock:
            return self._selected, self.active_bindings()

    def active_bindings(self) -> dict[str, Any] | None:
        """Resolved body/voice/personality for the selected person, or None.

        All three come from the SAME approved Person Revision by
        construction -- there is no field anywhere that could hold a
        different active body than the revision names.
        """
        with self._lock:
            if self._selected is None:
                return None
            person = self._persons[self._selected]
            if person.active_person_revision is None:
                return None
            rev = person.revision(person.active_person_revision)
            if rev is None:
                return None
            body = next(r for r in person.body_revisions if r.id == rev.body)
            voice = next(r for r in person.voice_revisions if r.id == rev.voice)
            personality = next(r for r in person.personality_revisions if r.id == rev.personality)
            return {
                "person_id": person.person_id,
                "display_name": person.display_name,
                "person_revision": rev.id,
                "body": asdict(body),
                "voice": asdict(voice),
                "personality": asdict(personality),
            }
