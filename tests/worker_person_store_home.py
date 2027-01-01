"""Where the persons are kept: with the rest of the rig's data, found again from any folder, and in the backup."""
import asyncio
import os
import sys
import tempfile
import unittest
from contextlib import asynccontextmanager
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "worker"))

from app import backup, migrate_data, person_registry, person_runtime  # noqa: E402
from app.memory import one_writer  # noqa: E402
from app.person_api import compose_person_store_lifespan  # noqa: E402
from app.person_registry import DEFAULT_STORE, PERSONS_STORE_ENV, PersonRegistry, registry_path, take_home  # noqa: E402


class Home(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        self.data, self.repo, self.other = self.root / "data", self.root / "repo", self.root / "other"
        self.repo.mkdir()
        self.other.mkdir()
        # Every place of the backup's is in here: none of them may be this machine's own.
        names = ("LOCALAPPDATA", "XDG_DATA_HOME", "HOME", "USERPROFILE")
        env = {name: value for name, value in os.environ.items() if not name.startswith(("KALIV_", "MODELRIG_"))}
        env.update({name: str(self.root / "machine") for name in names}, KALIV_DATA_DIR=str(self.data), KALIV_TOOLS_DIR=str(self.root / "notes"))
        patch = mock.patch.dict(os.environ, env, clear=True)
        patch.start()
        self.addCleanup(patch.stop)
        was = os.getcwd()
        self.addCleanup(os.chdir, was)  # before the folder goes, or Windows will not let it
        os.chdir(self.repo)
        self.home, self.old = self.data / DEFAULT_STORE, self.repo / DEFAULT_STORE
        person_runtime._cache.update(path=None, mtime=None, registry=None)

    def choose(self, path, name):
        registry = PersonRegistry(path)
        who = registry.create_person(name).person_id
        registry.select(who)
        return who

    def start(self):
        """As the worker starts: what the rest of it finds while it does."""
        seen = []

        @asynccontextmanager
        async def rest(_app):
            seen.append(registry_path())
            yield "state"

        async def run():
            async with compose_person_store_lifespan(rest)(None) as state:
                self.assertEqual(state, "state")
        asyncio.run(run())
        return seen[0]

    def test_it_is_the_same_from_any_folder_and_asking_makes_nothing(self):
        self.assertEqual(registry_path(), str(self.home))
        self.assertFalse(self.data.exists())
        who = self.choose(registry_path(), "Kaliv")
        os.chdir(self.other)
        self.assertEqual(PersonRegistry(registry_path()).selected_person_id, who)
        self.assertEqual(os.listdir(self.repo), [])

    def moved(self):
        return self.repo / (DEFAULT_STORE + person_registry.MOVED)

    def chosen(self, path=None):
        return PersonRegistry(path or registry_path()).selected_person_id

    def test_one_from_before_is_moved_when_the_worker_starts(self):
        who = self.choose(self.old, "Kaliv")
        before = self.old.read_bytes()
        self.assertEqual(registry_path(), str(self.home))  # one place, also before it is there
        self.assertEqual(self.start(), str(self.home))
        self.assertEqual((self.home.read_bytes(), self.moved().read_bytes(), self.old.exists()), (before, before, False))
        self.assertEqual(sorted(os.listdir(self.data)), [DEFAULT_STORE, DEFAULT_STORE + ".writer.lock"])
        os.chdir(self.other)
        self.assertEqual(self.chosen(), who)
        self.start()
        self.assertEqual(self.home.read_bytes(), before)

    def test_what_is_in_the_data_root_is_never_replaced(self):
        who = self.choose(self.home, "Ny")
        self.choose(self.old, "Gammel")
        for new in (self.home.read_bytes(), b"{"):  # damaged is not the same as not there
            self.home.write_bytes(new)
            old = self.old.read_bytes()
            for stamp in (1, 4_000_000_000):  # whichever is the newer
                os.utime(self.old, (stamp, stamp))
                with self.assertLogs("app.person_api", "ERROR") as said:
                    self.assertEqual(self.start(), str(self.home))
                self.assertIn(str(self.old), said.output[0])
                for apply, keep in ((False, False), (True, True), (True, False)):
                    self.assertEqual(migrate_data.run(apply, keep), 1)
                self.assertEqual((self.home.read_bytes(), self.old.read_bytes()), (new, old))
            if new != b"{":
                self.assertEqual(self.chosen(), who)

    def test_one_that_comes_while_the_old_is_copied_is_kept(self):
        """By somebody who does not know of the lock."""
        self.choose(self.old, "Gammel")
        old, new, real = self.old.read_bytes(), b'{"somebody": "else"}', os.fsync

        def then(handle):
            real(handle)
            self.home.write_bytes(new)
        with mock.patch("app.person_registry.os.fsync", side_effect=then), self.assertRaises(person_registry.TwoRegistries):
            take_home()
        self.assertEqual((self.home.read_bytes(), self.old.read_bytes()), (new, old))
        self.assertEqual(sorted(os.listdir(self.data)), [DEFAULT_STORE, DEFAULT_STORE + ".writer.lock"])

    def test_down_and_up_again(self):
        """The older version reads and writes in the folder it is started from, or where it is told to."""
        who = self.choose(self.old, "Kaliv")
        self.start()
        other = self.choose(registry_path(), "En ny")
        self.assertEqual(self.chosen(self.old), None)  # down without the setting: seen to be none, and not an old choice
        with mock.patch.dict(os.environ, {PERSONS_STORE_ENV: str(self.home)}):  # down as the document says, a change, and up
            old_version = PersonRegistry(os.environ[PERSONS_STORE_ENV])
            self.assertEqual(old_version.selected_person_id, other)
            old_version.select(who)
            self.assertEqual(self.start(), str(self.home))
        self.start()
        self.assertEqual(self.chosen(), who)
        self.choose(self.old, "Lavet i den gamle")  # down without the setting, a change, and up: it is said, and nothing is lost
        with self.assertLogs("app.person_api", "ERROR"):
            self.start()
        self.assertEqual((self.chosen(), self.old.exists()), (who, True))

    def test_a_place_that_is_set_is_the_place(self):
        self.choose(self.old, "Gammel")
        before = self.old.read_bytes()
        for place in (str(self.root / "mine.json"), "mine.json"):
            with mock.patch.dict(os.environ, {PERSONS_STORE_ENV: place}):
                self.assertEqual(registry_path(), place)
                self.assertFalse(take_home())
                self.assertEqual(migrate_data.run(True, False), 0)
        self.assertEqual((self.old.read_bytes(), self.home.exists()), (before, False))
        with mock.patch.dict(os.environ, {PERSONS_STORE_ENV: "", "KALIV_DATA_DIR": str(self.repo)}):  # as not set; and the two are one
            self.assertEqual(registry_path(), str(self.old))
            self.assertFalse(take_home())
        self.assertEqual(self.old.read_bytes(), before)

    def test_one_that_cannot_be_moved_is_not_nobody(self):
        """The worker does not start, and no backup from wherever it is known to be is called whole."""
        who = self.choose(self.old, "Kaliv")
        for what in ("fsync", "rename" if os.name == "nt" else "link"):
            with mock.patch(f"app.person_registry.os.{what}", side_effect=PermissionError("no")), self.assertRaises(PermissionError):
                self.start()
            self.assertEqual(os.listdir(self.data), [DEFAULT_STORE + ".writer.lock"])
        for folder in (self.repo, self.other):
            os.chdir(folder)
            with mock.patch.object(migrate_data, "_candidate_dirs", return_value=[os.getcwd(), str(self.repo)]):
                archive = backup.create(str(self.root / "backups"))
                self.assertEqual(backup._read_manifest(archive)["left_out"], [DEFAULT_STORE])
                self.assertEqual(backup.verify(archive)["left_out"], [DEFAULT_STORE])
                self.assertEqual(backup.main(["create", "--out", str(self.root / "backups")]), 1)
        os.chdir(self.repo)
        self.start()
        self.assertEqual(self.chosen(), who)
        self.assertEqual(backup.main(["create", "--out", str(self.root / "backups")]), 0)

    def test_the_new_name_of_the_old_one_takes_nobodys(self):
        self.choose(self.old, "Kaliv")
        self.moved().write_text("mit", encoding="utf-8")
        self.start()
        self.assertEqual(self.moved().read_text(encoding="utf-8"), "mit")
        self.assertEqual(Path(f"{self.moved()}-2").read_bytes(), self.home.read_bytes())

    def test_an_old_one_that_keeps_its_name_stops_nothing(self):
        who = self.choose(self.old, "Kaliv")
        if os.name != "nt":  # there the first rename is the publishing itself
            with mock.patch("app.person_registry.os.rename", side_effect=PermissionError("no")):
                self.start()
            self.assertTrue(self.old.exists())
        self.start()
        self.assertEqual((self.chosen(), self.old.exists()), (who, False))

    def test_the_tool_moves_it_too(self):
        who = self.choose(self.old, "Kaliv")
        before = self.old.read_bytes()
        self.assertEqual((migrate_data.run(False, False), self.home.exists()), (0, False))
        self.assertEqual((migrate_data.run(True, True), self.home.read_bytes(), self.old.read_bytes()), (0, before, before))
        self.assertEqual((migrate_data.run(True, True), migrate_data.run(True, False)), (0, 0))  # the same twice is no conflict
        self.assertEqual(self.chosen(), who)

    def test_a_restore_goes_to_the_one_place_from_any_folder(self):
        who = self.choose(registry_path(), "Kaliv")
        archive = backup.create(str(self.root / "backups"))
        self.home.unlink()
        self.choose(self.old, "Gammel")
        old = self.old.read_bytes()
        backup.restore(archive, force=True)
        self.assertEqual(self.old.read_bytes(), old)
        os.chdir(self.other)
        self.start()
        self.assertEqual(self.chosen(), who)

    def test_a_restore_is_not_written_over_by_who_had_it_open(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient

        from app.person_api import build_person_router
        app = FastAPI()
        app.include_router(build_person_router())
        api = TestClient(app)
        a = api.post("/persons", json={"display_name": "A"}).json()["person_id"]
        archive = backup.create(str(self.root / "backups"))
        b = api.post("/persons", json={"display_name": "B"}).json()["person_id"]
        self.assertEqual(api.post("/persons/select", json={"person_id": b}).status_code, 200)
        held = PersonRegistry(registry_path())  # somebody who has read both and keeps them
        self.assertEqual(held.get(b).display_name, "B")
        backup.restore(archive, force=True)
        self.assertEqual([person["person_id"] for person in api.get("/persons").json()["persons"]], [a])
        self.assertEqual(api.post("/persons/select", json={"person_id": b}).status_code, 404)
        for change in (lambda: held.select(b), lambda: held.add_body_revision(b, "x")):
            self.assertRaises(person_registry.NotFound, change)
        held.add_body_revision(a, "x")
        self.assertEqual(api.post("/persons/select", json={"person_id": a}).status_code, 200)
        again = PersonRegistry.open_whole(registry_path())
        self.assertEqual(([person.person_id for person in again.list_persons()], again.selected_person_id, len(again.get(a).body_revisions)), ([a], a, 1))
        # While a restore has the lock, nothing is written, and it is said.
        before = self.home.read_bytes()
        with one_writer.hold(self.home), mock.patch.object(person_registry, "LOCK_WAIT", 0.1):
            self.assertEqual(api.post("/persons", json={"display_name": "C"}).status_code, 503)
            self.assertEqual(api.get("/persons").status_code, 200)
        self.assertEqual(self.home.read_bytes(), before)
        # And while somebody writes, nothing is restored.
        with one_writer.hold(self.home), self.assertRaises(one_writer.StoreInUse):
            backup.restore(archive, force=True)
        self.assertEqual(self.home.read_bytes(), before)

    def test_no_note_is_put_where_the_registry_has_its_own_names(self):
        self.choose(registry_path(), "Kaliv")
        notes, place = self.root / "notes", self.root / "mine" / "persons.json"
        for name, where, env in ((DEFAULT_STORE + ".tmp", self.data, {}), ("PERSONS.JSON.tmp" if os.name == "nt" else "persons.json.tmp", place.parent, {PERSONS_STORE_ENV: str(place)}),
                                 (DEFAULT_STORE + ".writer.lock", self.data, {}), ("kaliv-tools-state.json.tmp", self.data, {})):
            for old in notes.glob("*") if notes.exists() else ():
                old.unlink()
            notes.mkdir(exist_ok=True)
            (notes / name).write_text("min note", encoding="utf-8")
            archive = backup.create(str(self.root / "backups"))
            with self.subTest(name), mock.patch.dict(os.environ, {"KALIV_TOOLS_DIR": str(where), **env}):
                before = {path: path.read_bytes() for path in self.root.rglob("*") if path.is_file() and not path.name.endswith(".lock")}
                for ask in (backup.would_restore, backup.restore):
                    with self.assertRaisesRegex(ValueError, "belongs to"):
                        ask(archive, force=True)
                self.assertEqual({path: path.read_bytes() for path in self.root.rglob("*") if path.is_file() and not path.name.endswith(".lock")}, before)

    def test_the_persons_are_in_the_backup_and_come_back(self):
        who = self.choose(registry_path(), "Kaliv")
        archive = backup.create(str(self.root / "backups"))
        self.assertIn(DEFAULT_STORE, backup._read_manifest(archive)["files"])
        self.choose(registry_path(), "En anden")
        backup.restore(archive, force=True)
        again = PersonRegistry.open_whole(registry_path())
        self.assertEqual(([person.display_name for person in again.list_persons()], again.selected_person_id), (["Kaliv"], who))
        os.remove(self.home)
        backup.restore(archive)
        self.assertEqual(PersonRegistry(registry_path()).selected_person_id, who)


if __name__ == "__main__":
    unittest.main()
