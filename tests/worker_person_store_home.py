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

    def test_one_from_before_is_used_at_once_and_copied_when_the_worker_starts(self):
        who = self.choose(self.old, "Kaliv")
        before = self.old.read_bytes()
        self.assertEqual(registry_path(), str(self.old))
        self.assertEqual(self.start(), str(self.home))
        self.assertEqual((self.home.read_bytes(), self.old.read_bytes(), os.listdir(self.data)), (before, before, [DEFAULT_STORE]))
        os.chdir(self.other)
        self.assertEqual(PersonRegistry(registry_path()).selected_person_id, who)

    def test_what_is_in_the_data_root_is_never_replaced(self):
        who = self.choose(self.home, "Ny")
        self.choose(self.old, "Gammel")
        before = self.home.read_bytes()
        self.assertEqual(self.start(), str(self.home))
        self.assertEqual(self.home.read_bytes(), before)
        self.assertEqual(PersonRegistry(registry_path()).selected_person_id, who)
        self.home.write_bytes(b"{")  # damaged is not the same as not there
        self.assertFalse(take_home())
        self.assertEqual(self.home.read_bytes(), b"{")

    def test_a_place_that_is_set_is_the_place(self):
        self.choose(self.old, "Gammel")
        for place in (str(self.root / "mine.json"), "mine.json"):
            with mock.patch.dict(os.environ, {PERSONS_STORE_ENV: place}):
                self.assertEqual(registry_path(), place)
                self.assertFalse(take_home())
        self.assertFalse(self.data.exists())
        with mock.patch.dict(os.environ, {PERSONS_STORE_ENV: ""}):  # as not set
            self.assertEqual(registry_path(), str(self.old))

    def test_one_that_cannot_be_copied_is_used_where_it_is(self):
        who = self.choose(self.old, "Kaliv")
        for what in ("os.replace", "os.fsync"):
            with mock.patch(f"app.person_registry.{what}", side_effect=PermissionError("no")), self.assertLogs("app.person_api", "WARNING"):
                self.assertEqual(self.start(), str(self.old))
            self.assertEqual(os.listdir(self.data), [])
        self.assertEqual(PersonRegistry(registry_path()).selected_person_id, who)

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

    def test_one_from_before_is_in_the_backup_too(self):
        self.choose(self.old, "Kaliv")
        self.assertIn(DEFAULT_STORE, backup._read_manifest(backup.create(str(self.root / "backups")))["files"])

    def test_the_old_files_are_looked_for_by_name(self):
        self.assertIn(person_registry.DEFAULT_STORE, migrate_data.DATA_FILES)


if __name__ == "__main__":
    unittest.main()
