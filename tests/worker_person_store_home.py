"""Where the persons are kept: with the rest of the rig's data, found again from any folder, and in the backup."""
import asyncio
import os
import shutil
import sys
import tarfile
import tempfile
import unittest
from contextlib import asynccontextmanager
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "worker"))

from app import backup, migrate_data, paths, person_registry, person_runtime  # noqa: E402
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
        self.assertEqual({name for name in os.listdir(self.data) if person_registry.MOVED_FROM not in name}, {DEFAULT_STORE, DEFAULT_STORE + ".writer.lock"})
        self.assertEqual(person_registry.not_done(), "")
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
            if Path(f"{self.home}.writer.lock").exists():  # it is being put there
                self.home.write_bytes(new)
        with mock.patch("app.person_registry.os.fsync", side_effect=then), self.assertRaises(person_registry.NotMoved):
            take_home()
        self.assertEqual((self.home.read_bytes(), self.old.read_bytes()), (new, old))
        self.assertEqual({name for name in os.listdir(self.data) if person_registry.MOVED_FROM not in name}, {DEFAULT_STORE, DEFAULT_STORE + ".writer.lock"})
        os.chdir(self.other)
        self.assertRaisesRegex(person_registry.NotMoved, "CONFLICT", self.start)  # it was begun, and is not forgotten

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
        self.choose(self.old, "Lavet i den gamle")  # down without the setting, a change, and up: nobody goes on without it, and nothing is lost
        self.assertRaisesRegex(person_registry.NotMoved, "CONFLICT", self.start)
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
            with mock.patch(f"app.person_registry.os.{what}", side_effect=PermissionError("no")), self.assertRaises(person_registry.NotMoved):
                self.start()
            self.assertEqual({name for name in os.listdir(self.data) if person_registry.MOVED_FROM not in name} - {DEFAULT_STORE + ".writer.lock"}, set())
        for folder in (self.repo, self.other):
            os.chdir(folder)
            with mock.patch.object(migrate_data, "_known_dirs", return_value=[os.getcwd(), str(self.repo)]):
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

    def no_rename(self):
        """Only the new name of the old file fails. On Windows the publishing is a rename too."""
        real = os.rename

        def rename(old, new):
            if Path(old).name == DEFAULT_STORE:
                raise PermissionError("no")
            real(old, new)
        return mock.patch("app.person_registry.os.rename", side_effect=rename)

    def test_an_old_one_that_keeps_its_name_stops_the_start(self):
        """Or an older version would go on with it, and nobody would see that there are two."""
        who = self.choose(self.old, "Kaliv")
        before = self.old.read_bytes()
        for _ in range(2):
            with self.no_rename(), self.assertRaisesRegex(person_registry.NotMoved, "Rename it"):
                self.start()
            self.assertEqual((self.home.read_bytes(), self.old.read_bytes()), (before, before))
        self.start()
        other = self.choose(registry_path(), "En ny")
        self.assertEqual((self.chosen(), self.chosen(self.old), self.old.exists()), (other, None, False))
        self.assertNotEqual(who, other)

    def test_one_in_another_folder_that_is_known_is_not_passed_over(self):
        who = self.choose(self.old, "Kaliv")
        known = mock.patch.object(migrate_data, "_known_dirs", side_effect=lambda: [os.getcwd(), str(self.repo), str(self.root / "third"), str(self.root / "fourth")])
        known.start()
        self.addCleanup(known.stop)
        os.chdir(self.other)
        with self.assertRaisesRegex(person_registry.NotMoved, "migrate_data"):
            self.start()
        self.assertEqual((self.home.exists(), self.old.exists()), (False, True))
        # Several that differ: none is chosen, not by the worker and not by the tool.
        (self.root / "third").mkdir()
        third = self.root / "third" / DEFAULT_STORE
        self.choose(third, "En anden")
        for apply, keep in ((False, False), (True, True), (True, False)):
            self.assertEqual(migrate_data.run(apply, keep), 1)
        with self.assertRaises(person_registry.NotMoved):
            self.start()
        self.assertFalse(self.home.exists())
        # Several that are the same are one.
        third.write_bytes(self.old.read_bytes())
        self.assertEqual(migrate_data.run(True, False), 0)
        self.assertEqual((self.old.exists(), third.exists()), (False, False))
        self.assertEqual(self.start(), str(self.home))
        self.assertEqual(self.chosen(), who)
        self.assertEqual(backup.main(["create", "--out", str(self.root / "backups")]), 0)
        # One that turns up later where there was none is said, and not used.
        (self.root / "fourth").mkdir()
        third = self.root / "fourth" / DEFAULT_STORE
        self.choose(third, "Fra en gammel")
        with self.assertLogs("app.person_api", "ERROR") as said:
            self.start()
        self.assertIn(str(third), said.output[0])
        self.assertEqual(self.chosen(), who)

    def out_of_reach(self, folder):
        """As a folder without leave to look into it, for root and on Windows too."""
        real = os.stat

        def stat(path, *args, **more):
            if isinstance(path, (str, os.PathLike)) and Path(path).is_relative_to(folder) and Path(path) != folder:
                raise PermissionError(13, "no", str(path))
            return real(path, *args, **more)
        return mock.patch("os.stat", side_effect=stat)

    def test_a_known_folder_that_cannot_be_looked_into_is_not_an_empty_one(self):
        desktop = self.root / "machine" / "Desktop"
        old = desktop / "ModelRig" / DEFAULT_STORE
        out = str(self.root / "backups")
        self.start()  # nothing anywhere, and all of it can be seen
        self.assertEqual(backup.main(["create", "--out", out]), 0)
        old.parent.mkdir(parents=True)
        self.start()
        who = self.choose(old, "Kaliv")
        with self.out_of_reach(desktop):
            with self.assertRaisesRegex(person_registry.NotMoved, "ModelRig.*PermissionError"):
                self.start()
            archive = backup.create(out)
            self.assertEqual(backup._read_manifest(archive)["left_out"], [DEFAULT_STORE])
            self.assertEqual(backup.main(["create", "--out", out]), 1)
            self.choose(self.root / "machine" / DEFAULT_STORE, "En, der kan ses")
            self.assertEqual(migrate_data.run(True, False), 1)  # the one that is not seen can be the right one
        self.assertFalse(self.home.exists())
        (self.root / "machine" / DEFAULT_STORE).unlink()
        self.assertEqual(migrate_data.run(True, False), 0)
        self.start()
        self.assertEqual(self.chosen(), who)
        old.parent.mkdir(exist_ok=True)
        with self.out_of_reach(desktop), self.assertLogs("app.person_api", "WARNING") as said:  # with one in its place it is only said
            self.start()
        self.assertIn(str(old), "".join(said.output))

    def test_a_data_root_that_cannot_be_looked_into_is_not_an_empty_one(self):
        self.choose(registry_path(), "Kaliv")
        with self.out_of_reach(self.data):
            with self.assertRaisesRegex(person_registry.NotMoved, "PermissionError"):
                self.start()
            with self.assertRaises(PermissionError):
                backup.create(str(self.root / "backups"))
            self.assertEqual(migrate_data.run(True, False), 1)
            with mock.patch.dict(os.environ, {PERSONS_STORE_ENV: str(self.home)}), self.assertRaises(person_registry.NotMoved):
                self.start()

    @unittest.skipIf(os.name == "nt" or not hasattr(os, "geteuid") or os.geteuid() == 0, "needs a folder that is closed for who runs this")
    def test_a_folder_that_really_is_closed(self):
        folder = self.root / "machine" / "Desktop" / "ModelRig"
        folder.mkdir(parents=True)
        self.choose(folder / DEFAULT_STORE, "Kaliv")
        self.addCleanup(folder.chmod, 0o700)
        folder.chmod(0)
        with self.assertRaisesRegex(person_registry.NotMoved, "ModelRig.*PermissionError"):
            self.start()
        self.assertEqual(backup._read_manifest(backup.create(str(self.root / "backups")))["left_out"], [DEFAULT_STORE])
        self.assertEqual(migrate_data.run(True, False), 1)

    def test_a_link_to_nothing_or_a_drive_that_is_gone_is_not_known_and_a_file_for_a_folder_is(self):
        desktop = self.root / "machine" / "Desktop"
        desktop.mkdir(parents=True)
        (desktop / "ModelRig").write_text("a file", encoding="utf-8")
        self.start()
        if os.name == "nt":
            gone = next(f"{letter}:\\" for letter in "ZYXWVUQ" if not os.path.exists(f"{letter}:\\"))
            with mock.patch.object(migrate_data, "_known_dirs", return_value=[gone]), self.assertRaises(person_registry.NotMoved):
                self.start()
        for name, to in ((desktop / DEFAULT_STORE, self.root / "gone.json"), (desktop / "modelrig-new", self.root / "gone")):
            try:
                os.symlink(to, name, target_is_directory=name.suffix != ".json")
            except OSError:
                self.skipTest("no right to make a link here")
            with self.subTest(name.name), self.assertRaises(person_registry.NotMoved):
                self.start()
            name.unlink()

    def test_the_tool_moves_it_too(self):
        who = self.choose(self.old, "Kaliv")
        before = self.old.read_bytes()
        self.assertEqual((migrate_data.run(False, False), self.home.exists()), (0, False))
        self.assertEqual((migrate_data.run(True, True), self.home.read_bytes(), self.old.read_bytes()), (0, before, before))
        self.assertEqual((migrate_data.run(True, True), self.old.exists()), (0, True))  # the same twice is no conflict
        with self.no_rename():
            self.assertEqual((migrate_data.run(True, False), self.old.exists()), (1, True))
        self.assertEqual((migrate_data.run(True, False), self.old.exists()), (0, False))  # and then it is really gone from there
        self.assertEqual(self.chosen(), who)

    def test_all_go_to_the_file_itself_if_the_name_is_a_link(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient

        from app.person_api import build_person_router
        real, alias = self.root / "real" / "registry.json", self.root / "alias.json"
        real.parent.mkdir()
        try:
            os.symlink(real, alias)
        except OSError:
            self.skipTest("no right to make a link here")
        with mock.patch.dict(os.environ, {PERSONS_STORE_ENV: str(alias)}):
            self.assertRaises(OSError, PersonRegistry, registry_path())  # a link to nothing is not one that is not made yet
            self.choose(real, "Før")
            a = self.choose(registry_path(), "A")
            self.assertTrue(alias.is_symlink() and real.is_file())
            archive = backup.create(str(self.root / "backups"))
            b = self.choose(registry_path(), "B")
            # However a caller gets to it: by the place, or with a registry it has opened.
            held = [PersonRegistry(alias), PersonRegistry.open_whole(alias)]
            apis = []
            for registry in (None, *held):
                app = FastAPI()
                app.include_router(build_person_router(registry))
                apis.append(TestClient(app))
            plan, codes = backup._plan, []

            def meanwhile(*args, **more):  # the restore has its locks now
                with mock.patch.object(person_registry, "LOCK_WAIT", 0.1):
                    codes.extend(api.post("/persons/select", json={"person_id": b}).status_code for api in apis)
                    for registry in held:
                        self.assertRaises(person_registry.Busy, registry.select, b)
                return plan(*args, **more)
            with mock.patch.object(backup, "_plan", side_effect=meanwhile):
                backup.restore(archive, force=True)
            self.assertEqual((codes, [api.get("/persons").json()["selected_person_id"] for api in apis]), ([503] * 3, [a] * 3))
            whole = real.read_bytes()
            real.write_bytes(b"{")
            for registry in held:  # one that cannot be read is not nobody, for who had it open either
                self.assertRaises(ValueError, registry.read_again)
                self.assertEqual(registry.selected_person_id, a)
            real.write_bytes(whole)
            self.assertEqual((self.chosen(real), self.chosen(alias), PersonRegistry.open_whole(alias).selected_person_id), (a, a, a))
            self.assertEqual((alias.is_symlink(), sorted(os.listdir(real.parent))), (True, ["registry.json", "registry.json.moved-from.writer.lock", "registry.json.writer.lock"]))

    def test_the_worker_speaks_as_who_is_restored_also_with_the_same_time_on_the_file(self):
        def told():
            return person_runtime.resolve_system_prompt("klientens")[0].split("\n")[0], person_runtime.active_voice_source(), person_runtime.read_chosen_person()[0].split("\n")[0]
        self.with_text("A")
        archive = backup.create(str(self.root / "backups"))
        self.with_text("B")
        self.assertEqual(told(), ("Du er B.", "B.mrvoice", "Du er B."))
        was = self.home.stat()
        backup.restore(archive, force=True)
        os.utime(self.home, ns=(was.st_atime_ns, was.st_mtime_ns))
        self.assertEqual(told(), ("Du er A.", "A.mrvoice", "Du er A."))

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

    def test_a_note_beside_a_folder_that_is_a_link_is_in_nobodys_way(self):
        real, link, notes = self.root / "real", self.data / "persondir", self.root / "notes"
        real.mkdir()
        self.data.mkdir()
        notes.mkdir()
        try:
            os.symlink(real, link, target_is_directory=True)
        except OSError:
            self.skipTest("no right to make a link here")
        with mock.patch.dict(os.environ, {PERSONS_STORE_ENV: str(link / "persons.json")}):
            self.choose(registry_path(), "Kaliv")
            for name in ("persondir.tmp", "persondir.writer.lock"):
                (notes / name).write_text("min note", encoding="utf-8")
            archive = backup.create(str(self.root / "backups"))
            with mock.patch.dict(os.environ, {"KALIV_TOOLS_DIR": str(self.data)}):
                backup.would_restore(archive, force=True)
                backup.restore(archive, force=True)
                self.assertEqual((self.data / "persondir.tmp").read_text(encoding="utf-8"), "min note")
            for name, where in (("persondir", self.data), ("persons.json.tmp", real), ("persons.json.writer.lock", real)):
                for old in notes.iterdir():
                    old.unlink()
                (notes / name).write_text("min note", encoding="utf-8")
                archive = backup.create(str(self.root / "backups"))
                with self.subTest(name), mock.patch.dict(os.environ, {"KALIV_TOOLS_DIR": str(where)}):
                    for ask in (backup.would_restore, backup.restore):
                        with self.assertRaisesRegex(ValueError, "belongs to"):
                            ask(archive, force=True)

    def test_it_is_the_same_while_the_folder_it_leads_to_is_not_made_yet(self):
        """What the plan says and what the restore does: the restore makes that folder before it looks."""
        who = self.choose(registry_path(), "Kaliv")
        notes, place = self.root / "notes", self.root / "place"
        notes.mkdir()
        for links in (1, 2):  # the link leads there itself, or by way of another
            for name, where, refused in (("persondir.tmp", place, False), ("persondir.writer.lock", place, False), ("between.tmp", place, False),
                                         ("persondir", place, True), ("persons.json.tmp", self.root / "real", True), ("persons.json.writer.lock", self.root / "real", True)):
                for folder in (place, self.root / "real"):
                    shutil.rmtree(folder, ignore_errors=True)
                place.mkdir()
                try:
                    os.symlink(self.root / "real" if links == 1 else place / "between", place / "persondir", target_is_directory=True)
                    if links == 2:
                        os.symlink(self.root / "real", place / "between", target_is_directory=True)
                except OSError:
                    self.skipTest("no right to make a link here")
                for old in notes.iterdir():
                    old.unlink()
                (notes / name).write_text("min note", encoding="utf-8")
                archive = backup.create(str(self.root / "backups"))
                with self.subTest(f"{name}, {links}"), mock.patch.dict(os.environ, {"KALIV_TOOLS_DIR": str(where), PERSONS_STORE_ENV: str(place / "persondir" / "persons.json")}):
                    self.assertFalse((self.root / "real").exists())
                    if refused:
                        for ask in (backup.would_restore, backup.restore):
                            with self.assertRaisesRegex(ValueError, "belongs to"):
                                ask(archive, force=True)
                        continue
                    backup.would_restore(archive, force=True)
                    self.assertFalse((self.root / "real").exists())
                    backup.restore(archive, force=True)
                    self.assertEqual(((place / name).read_text(encoding="utf-8"), self.chosen(self.root / "real" / "persons.json")), ("min note", who))

    def link(self, name, to, folder=False):
        try:
            os.symlink(to, name, target_is_directory=folder)
        except OSError:
            self.skipTest("no right to make a link here")

    def everybody(self):
        """Who each of those that read the registry says is chosen: the person, or that it cannot be told."""
        from fastapi import FastAPI
        from fastapi.testclient import TestClient

        from app.person_api import build_person_router
        app = FastAPI()
        app.include_router(build_person_router())
        api = TestClient(app)
        said = {}
        for name, ask in (("lenient", lambda: PersonRegistry(registry_path()).selected_person_id), ("strict", lambda: PersonRegistry.open_whole(registry_path()).selected_person_id)):
            try:
                said[name] = ask()
            except (OSError, ValueError):
                said[name] = "?"
        said["turns"] = (person_runtime.active_person() or {}).get("person_id", "?")
        for name, path in (("api", "/persons"), ("active", "/persons/active"), ("chat", "/persons/active/prompt")):
            answer = api.get(path)
            said[name] = "?" if answer.status_code == 503 else answer.json()["person"]["person_id"] if name == "chat" else answer.json()["selected_person_id"]
        return set(said.values())

    def with_text(self, name, path=None):
        registry = PersonRegistry(path or registry_path())
        who = registry.create_person(name).person_id
        parts = dict(body=registry.add_body_revision(who, f"body-{name}").id, voice=registry.add_voice_revision(who, f"{name}.mrvoice").id,
                     personality=registry.add_personality_revision(who, system_instructions=f"Du er {name}.", default_language="da").id)
        registry.activate(who, registry.propose_person_revision(who, **parts, reviewer="Anders", review=dict.fromkeys(person_registry.REVIEW_CHECKS, True)).id)
        registry.select(who)
        return who

    def test_all_have_one_answer_to_where_a_name_leads(self):
        """The turns, the plain chat, the start, the backup and the restore: the person, or none of them."""
        real = self.data / "real.json"
        who = self.with_text("A", real)
        (self.data / "is").mkdir()
        for place in (self.data / "is" / ".." / "real.json", os.path.join(str(self.data), "absent", "..", "real.json")):  # without any link
            with self.subTest(place), mock.patch.dict(os.environ, {PERSONS_STORE_ENV: str(place)}):
                if os.path.exists(place):
                    self.assertEqual((self.everybody(), backup.main(["create", "--out", str(self.root / "backups")])), ({who}, 0))
                    continue
                self.assertEqual(self.everybody(), {"?"})
                self.assertRaises(person_registry.NotMoved, self.start)
                self.assertRaisesRegex(OSError, "leads back", backup.create, str(self.root / "backups"))
        ways = {"straight": ("real.json", True), "back out of one that is there": ("is/../real.json", True), "out of one that is not": ("absent/../real.json", False),
                "to nothing": ("gone.json", False), "in a ring": ("alias.json", False), "to a file as if it were a folder": ("real.json/", False),
                "to a file as if it were a folder, by a dot": ("real.json/.", False), "by a folder and a dot": ("is/./../real.json", True), "by a folder that is a file": ("real.json/../real.json", False)}
        restored = self.with_archive(real)
        for name, (to, leads) in ways.items():
            alias = self.data / "alias.json"
            alias.unlink(missing_ok=True)
            self.link(alias, to.replace("/", os.sep))
            with self.subTest(name), mock.patch.dict(os.environ, {PERSONS_STORE_ENV: str(alias)}):
                leads = leads if os.name != "nt" else os.path.exists(alias)  # the system itself is who knows
                if leads:
                    self.assertEqual(self.everybody(), {who})
                    self.start()
                    archive = backup.create(str(self.root / "backups"))
                    self.assertEqual((backup.verify(archive)["restorable"], backup._read_manifest(archive)["left_out"]), (True, []))
                    self.assertIn(DEFAULT_STORE, backup._read_manifest(archive)["files"])
                    backup.restore(archive, force=True)
                    self.assertEqual(self.everybody(), {who})
                    continue
                self.assertEqual(self.everybody(), {"?"})
                with self.assertRaises(person_registry.NotMoved):
                    self.start()
                self.assertEqual(backup.main(["create", "--out", str(self.root / "backups")]), 1)
                if name == "to nothing":  # it is put where the link leads, and then it is there
                    backup.restore(restored, force=True)
                    self.assertEqual(self.everybody(), {who})
                    self.start()
                    (self.data / "gone.json").unlink()
                    continue
                for ask in (backup.would_restore, backup.restore):
                    with self.assertRaises(OSError):
                        ask(restored, force=True)

    def with_archive(self, place):
        with mock.patch.dict(os.environ, {PERSONS_STORE_ENV: str(place)}):
            return backup.create(str(self.root / "backups"))

    def test_a_name_that_ends_as_a_folders_is_not_that_of_a_file(self):
        self.choose(registry_path(), "Kaliv")
        archive = self.with_archive(self.home)
        for end in ("/", "/."):
            place = str(self.root / "new.json") + end
            if os.name == "nt" and end == "/.":
                continue  # taken out of the name there
            with self.subTest(end), mock.patch.dict(os.environ, {PERSONS_STORE_ENV: place}):
                self.assertRaises(OSError, PersonRegistry, registry_path())
                for ask in (backup.would_restore, backup.restore):
                    with self.assertRaises(OSError):
                        ask(archive, force=True)
                self.assertFalse((self.root / "new.json").exists())

    def test_what_says_nothing_or_cannot_be_read_is_not_nobody_and_is_not_written_over(self):
        import json

        from fastapi import FastAPI
        from fastapi.testclient import TestClient

        from app.person_api import build_person_router
        who = self.with_text("A")
        whole = self.home.read_bytes()
        doc = json.loads(whole)
        no_body = {**doc, "persons": [{**doc["persons"][0], "body_revisions": []}]}
        gone = self.data / "elsewhere.json"

        def ask(held):
            app = FastAPI()
            app.include_router(build_person_router(held))
            api = TestClient(app, raise_server_exceptions=False)
            return [api.get("/persons").status_code, api.get("/persons/active").status_code, api.post("/persons", json={"display_name": "B"}).status_code,
                    api.post("/persons/select", json={"person_id": who}).status_code]
        for bad in (b"null", b"[]", b"0", b"", b"{", b"\xff", b'{"schema": null}'):
            self.home.write_bytes(whole)
            held = PersonRegistry.open_whole(registry_path())
            before = held.chosen_and_active()
            self.home.write_bytes(bad)
            with self.subTest(bad):
                self.assertEqual(ask(None) + ask(held), [503] * 8)
                self.assertRaises(person_registry.Unreadable, held.select, who)
                self.assertEqual((held.chosen_and_active(), self.home.read_bytes()), (before, bad))
                with mock.patch.object(PersonRegistry, "read_again", lambda it, **_: it):  # it became so after the first look
                    self.assertEqual(ask(held)[2:], [503] * 2)
                self.assertEqual(self.home.read_bytes(), bad)
        # One whose active body is not there can be listed, but nobody can say what is active.
        self.home.write_text(json.dumps(no_body), encoding="utf-8")
        api = FastAPI()
        api.include_router(build_person_router())
        api = TestClient(api, raise_server_exceptions=False)
        self.assertEqual([api.get(path).status_code for path in ("/persons", "/persons/active", "/persons/active/prompt")], [200, 503, 503])
        # A link that no longer leads anywhere, while the worker runs.
        self.home.unlink()
        gone.write_bytes(whole)
        self.link(self.home, gone)
        held = PersonRegistry(registry_path())
        before = held.chosen_and_active()
        gone.unlink()
        self.assertEqual(ask(None) + ask(held), [503] * 8)
        self.assertEqual((held.chosen_and_active(), gone.exists()), (before, False))
        self.choose(self.old, "Gammel")  # and it is not settled by putting another one there
        with self.assertRaises(person_registry.NotMoved):
            self.start()
        self.assertRaises(OSError, person_registry.publish, self.old)
        self.assertEqual((migrate_data.run(True, False), gone.exists(), self.old.exists()), (1, False, True))

    def test_what_is_missing_is_not_nobody_and_is_not_written_over(self):
        """Each name that has to be there, taken out, and each choice of something that is not in the file."""
        import copy
        import json

        from fastapi import FastAPI
        from fastapi.testclient import TestClient

        from app.person_api import build_person_router
        who = self.with_text("A")
        whole = json.loads(self.home.read_bytes())

        def without(*path):
            doc = copy.deepcopy(whole)
            at = doc
            for step in path[:-1]:
                at = at[step]
            del at[path[-1]]
            return doc

        def with_(value, *path):
            doc = copy.deepcopy(whole)
            at = doc
            for step in path[:-1]:
                at = at[step]
            at[path[-1]] = value
            return doc
        nobody = [{"schema": person_registry.SCHEMA}, without("persons"), without("selected_person_id"), with_("person-" + "0" * 32, "selected_person_id"), with_([], "persons")]
        nobody += [without("persons", 0, name) for name in whole["persons"][0]]
        part = [with_("person-r0009", "persons", 0, "active_person_revision"), with_([], "persons", 0, "person_revisions"), with_([], "persons", 0, "body_revisions"),
                with_(False, "persons", 0, "person_revisions", 0, "approved"), with_("body-r0009", "persons", 0, "person_revisions", 0, "body")]
        for docs, listed in ((nobody, 503), (part, 200)):
            for doc in docs:
                self.home.write_text(json.dumps(whole), encoding="utf-8")
                for held in (None, PersonRegistry(registry_path())):
                    bad = json.dumps(doc).encode()
                    self.home.write_bytes(bad)
                    app = FastAPI()
                    app.include_router(build_person_router(held))
                    api = TestClient(app, raise_server_exceptions=False)
                    with self.subTest(bad[:150]):
                        self.assertEqual([api.get(path).status_code for path in ("/persons", f"/persons/{who}", "/persons/active", "/persons/active/prompt")], [listed, listed, 503, 503])
                        for path, body in (("/persons", {"display_name": "B"}), ("/persons/select", {"person_id": who}), (f"/persons/{who}/body-revisions", {"source_id": "x"}),
                                           (f"/persons/{who}/activate", {"person_revision": "person-r0001"})):
                            self.assertEqual(api.post(path, json=body).status_code, 503, path)
                        if held:  # whoever asks, also without the API
                            self.assertRaises(person_registry.Unreadable, held.create_person, "B")
                        self.assertEqual(self.home.read_bytes(), bad)
        # None at all, and one with nobody in it, are no damage.
        for content in (None, {"schema": person_registry.SCHEMA, "selected_person_id": None, "persons": []}):
            self.home.unlink()
            if content:
                self.home.write_text(json.dumps(content), encoding="utf-8")
            app = FastAPI()
            app.include_router(build_person_router())
            api = TestClient(app)
            self.assertEqual((api.get("/persons").json(), api.get("/persons/active").json()), ({"selected_person_id": None, "persons": []}, {"selected_person_id": None, "active": None}))
            self.assertEqual(api.post("/persons", json={"display_name": "B"}).status_code, 201)

    def everywhere(self):
        """Every registry there is, by its folder and what it is called."""
        return {f"{folder.name}/{path.name}": path.read_bytes() for folder in (self.repo, self.data) if folder.is_dir() for path in folder.iterdir() if path.name.startswith(DEFAULT_STORE) and not path.name.endswith((".lock", person_registry.MOVED_FROM))}

    def test_what_an_older_version_saves_during_the_move_is_not_lost(self):
        """It knows of no lock. Whenever it saves, the move does not say that it is done, and what it saved is there."""
        rename, publish = os.rename, person_registry.publish
        for way in ("start", "tool"):
            for when in ("after it was read", "right before the new name", "right after it"):
                for path in (*self.repo.iterdir(), *(self.data.iterdir() if self.data.exists() else ())):
                    path.unlink()
                self.choose(self.old, "A")
                older, saved = PersonRegistry(self.old), []

                def save():
                    if not saved:
                        person = person_registry.Person(person_id=person_registry.new_person_id(), display_name="B", created_at=person_registry._now())
                        older._persons[person.person_id] = person
                        older._save()  # as it does: all it has, to the name it knows, and no lock
                        saved.append(self.old.read_bytes())

                def published(*args):
                    if when == "after it was read":
                        save()
                    return publish(*args)

                def renamed(source, to):
                    first = Path(source) == self.old
                    if first and when == "right before the new name":
                        save()
                    rename(source, to)
                    if first and when == "right after it":
                        save()
                with self.subTest(f"{way}, {when}"), mock.patch.object(migrate_data, "_known_dirs", return_value=[str(self.repo)]):
                    with mock.patch.object(person_registry, "publish", published), mock.patch("app.person_registry.os.rename", renamed):
                        if way == "start":
                            self.assertRaises(person_registry.NotMoved, self.start)
                        else:
                            self.assertEqual(migrate_data.run(True, False), 1)
                    self.assertIn(saved[0], self.everywhere().values())
                    self.assertEqual(migrate_data.run(True, False), 1)  # and it goes on saying so
                    self.assertIn(saved[0], self.everywhere().values())
                    for folder in (self.repo, self.other):
                        os.chdir(folder)
                        with self.assertRaisesRegex(person_registry.NotMoved, "CONFLICT"):
                            self.start()
                    os.chdir(self.repo)

    def test_a_move_that_is_cut_off_is_done_to_the_end_later(self):
        rename = os.rename
        for cut in (1, 2):
            for after in (False, True):
                for then in ("start", "start elsewhere", "tool"):
                    os.chdir(self.repo)
                    for path in (*self.repo.iterdir(), *(self.data.iterdir() if self.data.exists() else ())):
                        path.unlink()
                    who, count = self.choose(self.old, "A"), []
                    before = self.old.read_bytes()

                    def renamed(source, to):
                        if Path(source).parent == self.repo:
                            count.append(1)
                            if len(count) == cut:
                                if after:
                                    rename(source, to)
                                raise KeyboardInterrupt
                        rename(source, to)
                    with self.subTest(f"{cut}, {after}, {then}"), mock.patch.object(migrate_data, "_known_dirs", side_effect=lambda: list(dict.fromkeys([os.getcwd(), str(self.repo)]))):
                        with mock.patch("app.person_registry.os.rename", renamed), self.assertRaises(KeyboardInterrupt):
                            self.start()
                        if then == "start elsewhere":
                            os.chdir(self.other)
                        self.assertEqual(backup.main(["create", "--out", str(self.root / "backups")]), 1)
                        if then == "tool":
                            self.assertEqual(migrate_data.run(False, False), 1)
                            self.assertEqual(migrate_data.run(True, False), 0)
                        self.start()
                        self.assertEqual(backup.main(["create", "--out", str(self.root / "backups")]), 0)
                        self.assertEqual(self.chosen(), who)
                        self.assertEqual(self.everywhere(), {f"data/{DEFAULT_STORE}": before, f"repo/{DEFAULT_STORE}{person_registry.MOVED}": before})

    def quietly(self, run):
        import io
        from contextlib import redirect_stderr, redirect_stdout
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            return run()

    def judged(self, newest, case):
        """What is true of every end of a move, whatever happened: the worker starts with the newest, or it does not start, the tool
        says that it is not done, and no backup is called whole. What it all goes by is asked from another folder."""
        os.chdir(self.other)
        out = str(self.root / "backups")
        with self.subTest(case):
            begun = Path(f"{self.home}{person_registry.MOVED_FROM}").exists()
            whole = self.quietly(lambda: backup.main(["create", "--out", out])) == 0  # before the start, which can do it to the end
            if whole:
                self.assertEqual(self.home.read_bytes(), newest)
            try:
                self.start()
            except person_registry.NotMoved:
                self.assertEqual(self.quietly(lambda: backup.main(["create", "--out", out])), 1)
                if not begun:  # it is in another folder, where a start does not take it from by itself. The tool does
                    self.assertEqual(self.quietly(lambda: migrate_data.run(True, False)), 0)
                    self.start()
                    self.assertEqual(self.home.read_bytes(), newest)
                    return True
                self.assertEqual(self.quietly(lambda: migrate_data.run(True, False)), 1)
                self.assertIn(newest, self.everywhere().values())
                return False
            self.assertEqual(self.home.read_bytes(), newest)
            self.assertEqual((self.quietly(lambda: backup.main(["create", "--out", out])), self.quietly(lambda: migrate_data.run(True, False))), (0, 0))
            return True

    def test_no_order_of_saves_and_ends_hides_the_newest(self):
        """An older version saves, and the process ends, before or after any step of a first try, and again of a second; the folder is
        one that is known, or only the record knows it; with the variable set, or not."""
        import random

        real = {name: getattr(os, name) for name in ("rename", "link", "replace", "remove")}
        newest, state = [], {}

        def save():
            person = person_registry.Person(person_id=person_registry.new_person_id(), display_name=f"B{len(newest)}", created_at=person_registry._now())
            older = state["older"]
            older._persons = {**older._persons, person.person_id: person}
            state["inside"] = True
            older._save()
            state["inside"] = False
            newest.append(self.old.read_bytes())

        def attempt(save_at, end_at, run):
            state["at"] = 0

            def moment():
                state["at"] += 1
                if state["at"] == save_at:
                    save()
                if state["at"] == end_at:
                    raise KeyboardInterrupt

            def step(name):
                def call(*args, **more):
                    if state["inside"]:
                        return real[name](*args, **more)
                    moment()
                    done = real[name](*args, **more)
                    moment()
                    return done
                return call
            patches = [mock.patch.object(person_registry.os, name, step(name)) for name in real]
            for patch in patches:
                patch.start()
            try:
                run()
            except (KeyboardInterrupt, person_registry.NotMoved):
                pass
            finally:
                for patch in patches:
                    patch.stop()
            return state["at"]

        most = 10 if os.name == "nt" else 12  # there, a file gets its name in one step
        chance = random.Random(2814)
        cases = [(save_at, end_at, 0, 0) for save_at in range(most + 1) for end_at in range(most + 1) if not end_at or save_at <= end_at]
        cases += [tuple(chance.randint(0, most) for _ in range(4)) for _ in range(150 if os.name == "nt" else 400)]
        ends = {True: 0, False: 0}
        for number, case in enumerate(cases):
            way, known, by_name = ("start", "tool")[number % 2], number % 3 > 0, number % 5 == 0
            os.chdir(self.repo)
            for path in (*self.repo.iterdir(), *(self.data.iterdir() if self.data.exists() else ())):
                path.unlink()
            self.choose(self.old, "A")
            newest[:], state["older"], state["inside"] = [self.old.read_bytes()], PersonRegistry(self.old), False

            def run():
                self.start() if way == "start" else self.quietly(lambda: migrate_data.run(True, False))
            folders = mock.patch.object(migrate_data, "_known_dirs", side_effect=lambda: list(dict.fromkeys([os.getcwd(), *([str(self.repo)] if known else [])])))
            with folders:
                steps = attempt(case[0], case[1], run)
                if case == (0, 0, 0, 0):
                    self.assertEqual(steps, most)  # all the moments there are
                if not known and not Path(f"{self.home}{person_registry.MOVED_FROM}").exists():
                    continue  # nothing was begun, and it is in a folder nobody knows of
                os.chdir(self.other)
                attempt(case[2], case[3], run)
                with mock.patch.dict(os.environ, {PERSONS_STORE_ENV: str(self.home)} if by_name and Path(f"{self.home}{person_registry.MOVED_FROM}").exists() else {}):
                    well = self.judged(newest[-1], f"{case}, {way}, {known}, {by_name}")
                ends[well] += 1
                if not well:
                    # Somebody decides that the newest is right: the others are moved away, as they are told to.
                    for path in (self.home, self.old, self.repo / (DEFAULT_STORE + person_registry.MOVING)):
                        if path.exists() and path.read_bytes() != newest[-1]:
                            path.unlink()
                    self.quietly(lambda: migrate_data.run(True, False))
                    self.assertTrue(self.judged(newest[-1], f"{case}, then decided"))
        self.assertTrue(all(count > 50 for count in ends.values()), ends)

    def test_a_backup_goes_by_the_record_when_nothing_is_in_the_data_root_yet(self):
        for by_name in (False, True):
            with self.subTest(by_name):
                os.chdir(self.repo)
                for path in (*self.repo.iterdir(), *(self.data.iterdir() if self.data.exists() else ())):
                    path.unlink()
                who = self.choose(self.old, "A")
                with mock.patch.object(person_registry, "publish", side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
                    self.start()
                os.chdir(self.other)  # the folder is one that only the record knows
                with mock.patch.dict(os.environ, {PERSONS_STORE_ENV: str(self.home)} if by_name else {}):
                    self.assertFalse(self.home.exists())
                    self.assertEqual(person_registry.unmoved(), [])
                    self.assertEqual(backup.main(["create", "--out", str(self.root / "backups")]), 1)
                    archive = backup.create(str(self.root / "backups"))
                    self.assertEqual(backup.verify(archive)["left_out"], [DEFAULT_STORE])
                    record = Path(f"{self.home}{person_registry.MOVED_FROM}")
                    whole = record.read_bytes()
                    record.write_bytes(b"{")
                    self.assertEqual(backup._read_manifest(backup.create(str(self.root / "backups")))["left_out"], [DEFAULT_STORE])
                    record.write_bytes(whole)
                    self.start()
                    self.assertEqual(self.chosen(), who)
                    self.assertEqual(backup._read_manifest(backup.create(str(self.root / "backups")))["left_out"], [])

    def test_two_moves_at_once_do_not_touch_each_others_record(self):
        """From two folders into one data root: at every moment of the one, the other is turned away and changes nothing."""
        import threading

        second = self.root / "second"
        second.mkdir()
        real = {name: getattr(os, name) for name in ("rename", "link", "replace", "remove")}
        record, moments, said = Path(f"{self.home}{person_registry.MOVED_FROM}"), [], []
        a = self.choose(self.old, "A")
        self.choose(second / DEFAULT_STORE, "B")
        theirs = (second / DEFAULT_STORE).read_bytes()

        def other():
            try:
                person_registry.move(second / DEFAULT_STORE)
                said.append("moved")
            except person_registry.NotMoved as why:
                said.append(str(why))

        def step(name):
            def call(*args, **more):
                if threading.current_thread() is main:
                    before = record.read_bytes() if record.exists() else None
                    thread = threading.Thread(target=other)
                    thread.start()
                    thread.join(20)
                    moments.append((before, record.read_bytes() if record.exists() else None))
                return real[name](*args, **more)
            return call
        main = threading.current_thread()
        patches = [mock.patch.object(person_registry, "LOCK_WAIT", 0.05), *(mock.patch.object(person_registry.os, name, step(name)) for name in real)]
        for patch in patches:
            patch.start()
        try:
            self.assertTrue(take_home())
        finally:
            for patch in patches:
                patch.stop()
        self.assertGreaterEqual(len(moments), 5)
        self.assertTrue(all(before == after for before, after in moments))
        self.assertTrue(all("somebody else is moving" in one for one in said), said)
        self.assertEqual(self.chosen(), a)
        # Then it is that one's turn: the two differ, and that is said. Nothing is begun by it, and nothing of the first's is taken back.
        before = record.read_bytes()
        self.assertRaises(person_registry.TwoRegistries, person_registry.move, second / DEFAULT_STORE)
        self.assertEqual((record.read_bytes(), (second / DEFAULT_STORE).read_bytes()), (before, theirs))

    def test_what_an_older_version_saves_later_is_seen_at_the_next_start(self):
        """Long after the move, and from a folder that only the record knows."""
        self.choose(self.old, "A")
        older = PersonRegistry(self.old)
        self.start()
        os.chdir(self.other)
        self.start()
        older.create_person("B")
        for _ in range(2):
            self.assertRaisesRegex(person_registry.NotMoved, "CONFLICT", self.start)
        self.assertEqual((migrate_data.run(True, False), backup.main(["create", "--out", str(self.root / "backups")])), (1, 1))
        (self.old).rename(self.root / "looked at.json")  # the one in the data root is right
        self.start()
        self.assertEqual((migrate_data.run(True, False), backup.main(["create", "--out", str(self.root / "backups")])), (0, 0))
        shutil.rmtree(self.repo)  # and the old folder can be deleted when it is done
        self.start()

    def test_no_note_is_put_over_the_record(self):
        self.choose(registry_path(), "A")
        notes = self.root / "notes"
        notes.mkdir()
        for name in (person_registry.MOVED_FROM, person_registry.MOVED_FROM + ".writer.lock"):
            (notes / (DEFAULT_STORE + name)).write_text("min note", encoding="utf-8")
            archive = backup.create(str(self.root / "backups"))
            (notes / (DEFAULT_STORE + name)).unlink()
            with mock.patch.dict(os.environ, {"KALIV_TOOLS_DIR": str(self.data)}):
                for ask in (backup.would_restore, backup.restore):
                    with self.subTest(name), self.assertRaisesRegex(ValueError, "belongs to"):
                        ask(archive, force=True)

    def test_a_backup_while_persons_are_moved_has_them_or_says_so(self):
        """The other tries at every moment the backup looks for something: a move, the tool's copy, or an older version that saves."""
        import threading
        what = {"move": lambda: take_home(), "copy": lambda: migrate_data.run(True, True), "save": lambda: self.older.create_person("B")}
        tried = 0
        for name, act in what.items():
            for place in ("old folder", "data root, and not done", "data root"):
                for at in range(1, 12):
                    os.chdir(self.repo)
                    for path in (*self.repo.iterdir(), *(self.data.iterdir() if self.data.exists() else ())):
                        path.unlink()
                    self.choose(self.old, "A")
                    self.older, moments = PersonRegistry(self.old), []
                    if place == "data root, and not done":
                        with mock.patch("app.person_registry.os.rename" if os.name != "nt" else "app.person_registry._sync", side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
                            self.start()
                    elif place == "data root":
                        self.start()

                    def other():
                        os.chdir(self.repo)
                        try:
                            act()
                        except (person_registry.NotMoved, person_registry.TwoRegistries):
                            pass

                    def watched(real):
                        def call(*args, **more):
                            for after in (False, True):
                                moments.append((real.__name__, after))
                                if len(moments) == at:
                                    with mock.patch.object(person_registry, "LOCK_WAIT", 0.05):
                                        thread = threading.Thread(target=other)
                                        thread.start()
                                        thread.join(20)
                                if not after:
                                    answer = real(*args, **more)
                            return answer
                        return call
                    there = backup._is_there
                    patches = [mock.patch.object(backup, "_is_there", lambda it, there=watched(there), plain=there: (there if it.key == DEFAULT_STORE else plain)(it)),
                               mock.patch.object(backup, "unmoved", watched(backup.unmoved)), mock.patch.object(backup, "_copy_of_the_persons", watched(backup._copy_of_the_persons)),
                               mock.patch.object(person_registry, "not_done", watched(person_registry.not_done))]
                    for patch in patches:
                        patch.start()
                    try:
                        archive = backup.create(str(self.root / "backups"))
                        copied = ("_copy_of_the_persons", True)
                        asked = [number for number, moment in enumerate(moments, 1) if moment == ("not_done", False) and copied in moments[:number]]
                        late = bool(asked) and at > asked[0]  # it came when the backup had its copy, and had begun to look for more
                    finally:
                        for patch in patches:
                            patch.stop()
                    with self.subTest(f"{name}, {place}, {at}"):
                        manifest = backup._read_manifest(archive)
                        whole = DEFAULT_STORE in manifest["files"] and (name != "save" or late)
                        self.assertTrue(whole or manifest["left_out"] == [DEFAULT_STORE], manifest)
                        tried += len(moments) >= at
        self.assertGreater(tried, 20)

    def test_where_persons_are_is_not_forgotten_when_something_fails(self):
        """Any step of a move, or a lock it needs; and the next start is from another folder, which nobody knows the first one from."""
        real = {name: getattr(os, name) for name in ("rename", "link", "replace", "remove", "fsync")}

        def fails(at):
            count = []

            def step(name):
                def call(*args, **more):
                    count.append(name)
                    if len(count) == at:
                        raise PermissionError(13, "no")
                    return real[name](*args, **more)
                return call
            return [mock.patch.object(person_registry.os, name, step(name)) for name in real], count
        reached, first = 0, 3 if os.name == "nt" else 4  # when it is written where they are
        for at in range(first, 20):
            os.chdir(self.repo)
            for path in (*self.repo.iterdir(), *(self.data.iterdir() if self.data.exists() else ())):
                path.unlink()
            who = self.choose(self.old, "A")
            patches, count = fails(at)
            for patch in patches:
                patch.start()
            try:
                self.start()
            except person_registry.NotMoved:
                reached += 1
            finally:
                for patch in patches:
                    patch.stop()
            if len(count) < at:
                break
            os.chdir(self.other)
            with self.subTest(f"step {at}: {count[-1]}"):
                self.start()
                self.assertEqual(self.chosen(), who)
        self.assertGreater(reached, 3)
        for lock in (self.home, self.old):
            os.chdir(self.repo)
            for path in (*self.repo.iterdir(), *self.data.iterdir()):
                path.unlink()
            who = self.choose(self.old, "A")
            with mock.patch.object(person_registry, "LOCK_WAIT", 0.1), one_writer.hold(lock, wait=0), self.assertRaises(person_registry.NotMoved):
                self.start()
            os.chdir(self.other)
            with self.subTest(lock.parent.name):
                self.assertFalse(self.home.exists())
                self.assertEqual(backup.main(["create", "--out", str(self.root / "backups")]), 1)
                self.start()
                self.assertEqual(self.chosen(), who)

    def test_one_name_that_cannot_be_looked_at_hides_nothing_of_the_other(self):
        """After a move that was done, and after one that a person has settled."""
        real = os.stat
        moving = self.repo / (DEFAULT_STORE + person_registry.MOVING)
        for way in ("done", "settled"):
            for blocked, seen in ((moving, self.old), (self.old, moving)):
                for how in ("no leave", "ring"):
                    os.chdir(self.repo)
                    for path in (*self.repo.iterdir(), *(self.data.iterdir() if self.data.exists() else ())):
                        path.unlink()
                    self.choose(self.old, "A")
                    self.start()
                    newest = PersonRegistry(self.home)
                    os.chdir(self.other)
                    if way == "settled":
                        record = Path(f"{self.home}{person_registry.MOVED_FROM}")
                        record.write_text(record.read_text(encoding="utf-8").replace("done", "begun"), encoding="utf-8")
                    shutil.copy(self.home, seen)
                    PersonRegistry(seen).create_person("B")
                    if how == "ring":
                        self.link(blocked, blocked)
                    lstat = os.lstat

                    def refuse(ask):
                        def call(path, *args, **more):
                            if how == "no leave" and isinstance(path, (str, os.PathLike)) and os.path.basename(path) == blocked.name and Path(path).parent == self.repo:
                                raise PermissionError(13, "no", str(path))
                            return ask(path, *args, **more)
                        return call
                    with self.subTest(f"{way}, {how}, {blocked.name}"), mock.patch("os.stat", refuse(real)), mock.patch("os.lstat", refuse(lstat)):
                        for _ in range(2):
                            self.assertRaises(person_registry.NotMoved, self.start)
                            self.assertEqual(backup.main(["create", "--out", str(self.root / "backups")]), 1)
                            self.assertEqual(migrate_data.run(True, False, True), 1)  # and nobody can settle it away
                        self.assertEqual(len(newest.read_again().list_persons()), 1)

    def test_a_link_in_a_ring_in_the_old_folder_is_something(self):
        self.choose(self.old, "A")
        self.start()
        for name in (self.old, self.repo / (DEFAULT_STORE + person_registry.MOVING)):
            self.link(name, name)
            with self.subTest(name.name):
                self.assertRaises(person_registry.NotMoved, self.start)
            name.unlink()
        self.start()

    def test_a_backup_does_not_wait_for_ever_for_a_move(self):
        """And then there can be more than what it has."""
        self.choose(registry_path(), "A")
        for there in (True, False):
            with one_writer.hold(Path(f"{self.home}{person_registry.MOVED_FROM}"), wait=0):
                archive = backup.create(str(self.root / "backups"))
            manifest = backup._read_manifest(archive)
            self.assertEqual((DEFAULT_STORE in manifest["files"], manifest["left_out"]), (there, [DEFAULT_STORE]))
            self.home.unlink(missing_ok=True)

    def test_either_choice_ends_it(self):
        for right in ("data root", "older version"):
            with self.subTest(right):
                os.chdir(self.repo)
                for path in (*self.repo.iterdir(), *(self.data.iterdir() if self.data.exists() else ())):
                    path.unlink()
                self.choose(self.old, "A")
                rename, older = os.rename, PersonRegistry(self.old)

                def renamed(source, to):
                    if Path(source) == self.old:
                        person = person_registry.Person(person_id=person_registry.new_person_id(), display_name="B", created_at=person_registry._now())
                        older._persons[person.person_id] = person
                        older._save()
                    rename(source, to)
                with mock.patch("app.person_registry.os.rename", renamed), self.assertRaises(person_registry.NotMoved):
                    self.start()
                moving = self.repo / (DEFAULT_STORE + person_registry.MOVING)
                a, b = self.home.read_bytes(), moving.read_bytes()
                self.assertNotEqual(a, b)
                self.assertEqual(migrate_data.run(True, False, True), 1)  # what can be seen is not passed over by saying so
                self.assertRaises(person_registry.NotMoved, self.start)
                if right == "older version":
                    self.home.rename(self.root / "not this one.json")
                    self.assertEqual(migrate_data.run(True, False), 0)
                else:
                    moving.rename(self.root / "nor this one.json")
                    self.assertEqual(migrate_data.run(True, False), 1)  # it may be a disk that is away
                    self.assertRaisesRegex(person_registry.NotMoved, "--settled", self.start)
                    self.assertEqual(migrate_data.run(True, False, True), 0)
                self.start()
                self.assertEqual(self.home.read_bytes(), b if right == "older version" else a)

    def test_none_of_two_that_differ_is_put_in_the_data_root(self):
        """Neither if a move was begun, and the one in the data root has been moved away since."""
        self.choose(self.old, "A")
        with mock.patch("app.person_registry.os.rename", side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
            self.start()
        moving = self.repo / (DEFAULT_STORE + person_registry.MOVING)
        shutil.copy(self.old, moving)
        PersonRegistry(self.old).create_person("B")
        self.home.unlink(missing_ok=True)
        before = self.everywhere()
        self.assertRaises(person_registry.NotMoved, self.start)
        self.assertEqual(migrate_data.run(True, False), 1)
        self.assertEqual((self.everywhere(), self.home.exists()), (before, False))

    def test_an_old_folder_that_is_gone_does_not_end_the_move(self):
        self.choose(self.old, "A")
        with mock.patch.object(person_registry, "publish", side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
            self.start()
        PersonRegistry(self.old).create_person("B")
        os.chdir(self.other)
        self.repo.rename(self.root / "away")
        record, out = Path(f"{self.home}{person_registry.MOVED_FROM}"), str(self.root / "backups")
        self.assertEqual(migrate_data.run(True, False, True), 1)  # there is nobody in the data root either
        shutil.copy(self.root / "away" / DEFAULT_STORE, self.home)
        with self.assertRaisesRegex(person_registry.NotMoved, "--settled"):
            self.start()
        self.assertEqual(migrate_data.run(True, False), 1)
        whole = record.read_bytes()
        for bad in (b"{", b"{}", b'{"sources": {"x": "done"}}', b'{"sources": []}', b"null"):  # one that cannot be read is no proof of anything
            record.write_bytes(bad)
            self.assertRaises(person_registry.NotMoved, self.start)
            self.assertEqual((migrate_data.run(True, False), migrate_data.run(True, False, True), backup.main(["create", "--out", out])), (1, 1, 1))
        record.write_bytes(whole)
        self.assertEqual(migrate_data.run(True, False, True), 0)
        self.start()
        self.assertEqual(backup.main(["create", "--out", out]), 0)

    def test_the_plan_sees_a_lock_that_cannot_be_one(self):
        self.choose(registry_path(), "Kaliv")
        archive = backup.create(str(self.root / "backups"))
        self.home.unlink()
        without = backup.create(str(self.root / "backups"))
        places = {item.key: item.path for item in backup.items()}
        locks = [Path(places[key] + lock) for key, lock in backup._LOCKS.items()] + [Path(backup._alone_file() + ".writer.lock")]
        for lock in locks:
            for make in (lambda: lock.mkdir(), lambda: self.link(lock, self.root / "elsewhere"), lambda: lock.write_bytes(b"")):
                lock.parent.mkdir(parents=True, exist_ok=True)
                lock.unlink(missing_ok=True)
                make()
                usable = lock.is_file()
                with self.subTest(f"{lock.name}, {usable}"):
                    for one in (archive, without):
                        for ask in (backup.would_restore, backup.restore):
                            if usable:
                                ask(one, force=True)
                            else:
                                with self.assertRaisesRegex(OSError, "lock"):
                                    ask(one, force=True)
                lock.rmdir() if lock.is_dir() else lock.unlink()

    def test_a_link_that_is_changed_is_followed_by_who_has_it_open(self):
        one, two = self.data / "one.json", self.data / "two.json"
        a, b = self.choose(one, "A"), self.choose(two, "B")
        self.link(self.home, one)
        held = PersonRegistry(registry_path())
        self.assertEqual(held.selected_person_id, a)
        self.home.unlink()
        self.link(self.home, two)
        before = one.read_bytes()
        held.create_person("C")
        self.assertEqual((one.read_bytes(), held.selected_person_id, len(PersonRegistry(two).list_persons())), (before, b, 2))
        # While it waits for the lock: then it has that of another file, and nothing is written.
        files, real = (one.read_bytes(), two.read_bytes()), one_writer.hold

        def then(store, **more):
            lock = real(store, **more)
            self.home.unlink()
            self.link(self.home, one)
            return lock
        with mock.patch.object(one_writer, "hold", then), self.assertRaises(person_registry.Unreadable):
            held.create_person("D")
        self.assertEqual((one.read_bytes(), two.read_bytes()), files)

    def test_the_rule_for_names_is_the_systems_own(self):
        """Many small trees with links, and names made at random: what the rule answers is asked of the system."""
        import random
        chance, told = random.Random(2814), {"there": 0, "to be made": 0, "refused": 0}
        parts = ["a", "b", "f", "g", "l", "m", "n", ".", "..", "", "x"]

        def some(most):
            return "/".join(chance.choice(parts) for _ in range(chance.randint(1, most)))
        for turn in range(400):
            tree = self.root.joinpath(*"123456789") / f"tree{turn}"
            (tree / "a" / "b").mkdir(parents=True)
            (tree / "f").write_text("f", encoding="utf-8")
            (tree / "a" / "g").write_text("g", encoding="utf-8")
            for name in ("l", "m", "a/n"):
                to = some(4).strip("/") + chance.choice(("", "", "/", "/."))
                self.link(tree / name, to or ".")
            for _ in range(6):
                name = f"{tree}/{some(4)}"
                try:
                    real = paths.itself(name)
                except OSError as why:
                    self.assertNotIsInstance(why, FileNotFoundError, name)
                    self.assertFalse(os.path.exists(name), name)
                    told["refused"] += 1
                    continue
                if not Path(real).is_relative_to(self.root):
                    continue  # so many steps back that it is none of this test's
                if not os.path.lexists(real):
                    self.assertFalse(os.path.exists(name), name)
                    if os.name == "nt" and any(os.path.lexists(step) and not os.path.exists(step) for step in (name, *Path(name).parents)):
                        continue  # there it also depends on what kind each link was made as: [test_a_link_of_the_other_kind]
                    made = Path(real).parent
                    first = next(folder for folder in (Path(real), *Path(real).parents) if folder.parent.exists())
                    made.mkdir(parents=True, exist_ok=True)
                    Path(real).write_text("new", encoding="utf-8")
                    self.assertTrue(os.path.samefile(name, real), name)
                    shutil.rmtree(first) if first.is_dir() else first.unlink()
                    told["to be made"] += 1
                    continue
                self.assertTrue(os.path.samefile(name, real), name)
                self.assertFalse(os.path.islink(real), name)
                told["there"] += 1
        self.assertTrue(all(count > (20 if os.name == "nt" else 100) for count in told.values()), told)

    @unittest.skipUnless(os.name == "nt", "elsewhere a link is of no kind")
    def test_a_link_of_the_other_kind(self):
        for name, folder, place in (("for a file", False, "link/persons.json"), ("for a folder", True, "link")):
            link = self.root / name / "link"
            link.parent.mkdir()
            self.link(link, self.root / "gone", folder=folder)
            self.assertRaisesRegex(OSError, "is a link for a", paths.itself, str(self.root / name / place))
            right = self.root / name / ("link" if not folder else "link/persons.json")
            self.assertEqual(os.path.normcase(paths.itself(str(right))), os.path.normcase(str(self.root / "gone" / "persons.json" if folder else self.root / "gone")))

    def test_a_restore_that_nobody_could_find_again_is_refused(self):
        self.choose(registry_path(), "Kaliv")
        archive = backup.create(str(self.root / "backups"))
        target, real = self.root / "target", self.root / "real"
        target.mkdir()
        self.link(target / "link", self.root / "real" / "nested", folder=True)
        place = os.path.join(str(target / "link"), "..", "persons.json")
        with mock.patch.dict(os.environ, {PERSONS_STORE_ENV: place}):
            if os.name != "nt":  # there the name is made shorter before anybody looks, and it is target\\persons.json
                for ask in (backup.would_restore, backup.restore):
                    with self.assertRaisesRegex(OSError, "leads back"):
                        ask(archive, force=True)
                self.assertFalse(real.exists())
            (real / "nested").mkdir(parents=True)
            for ask in (backup.would_restore, backup.restore):
                ask(archive, force=True)
            self.assertTrue(os.path.isfile(place))
            self.start()
            self.assertEqual(backup.main(["create", "--out", str(self.root / "backups")]), 0)

    def test_a_note_is_not_put_where_a_folder_is_to_be_made_nor_a_folder_where_a_file_is(self):
        """For the registry or its lock, whether it is in the archive or not."""
        notes, target = self.root / "notes", self.root / "target"
        for persons in (True, False):
            for name, place in (("real", "real/persons.json"), ("real", "real/deep/persons.json"), ("persons.json.writer.lock/note", "persons.json"), ("persons.json/note", "persons.json")):
                for folder in (notes, target, self.data):
                    shutil.rmtree(folder, ignore_errors=True)
                if persons:
                    self.choose(self.home, "Kaliv")
                (notes / name).parent.mkdir(parents=True)
                (notes / name).write_text("min note", encoding="utf-8")
                archive = backup.create(str(self.root / "backups"))
                target.mkdir()
                with self.subTest(f"{name}, {place}, {persons}"), mock.patch.dict(os.environ, {PERSONS_STORE_ENV: str(target / place), "KALIV_TOOLS_DIR": str(target)}):
                    for ask in (backup.would_restore, backup.restore):
                        with self.assertRaises((ValueError, IsADirectoryError)):
                            ask(archive, force=True)
                    self.assertFalse((target / name).is_file())

    def test_a_registry_with_two_names_is_not_made_into_two(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient

        from app.person_api import build_person_router
        a = self.choose(registry_path(), "A")
        archive = backup.create(str(self.root / "backups"))
        b = self.choose(registry_path(), "B")
        other = self.data / "other.json"
        os.link(self.home, other)
        before, plan, codes = self.home.read_bytes(), backup._plan, []
        held = [PersonRegistry(other), PersonRegistry.open_whole(other), PersonRegistry(self.home)]

        def ask():
            for registry in held:
                app = FastAPI()
                app.include_router(build_person_router(registry))
                codes.append(TestClient(app).post("/persons/select", json={"person_id": b}).status_code)

        def meanwhile(*args, **more):
            with mock.patch.object(person_registry, "LOCK_WAIT", 0.1):
                ask()
            return plan(*args, **more)
        with mock.patch.object(backup, "_plan", side_effect=meanwhile), self.assertRaises(FileExistsError):
            backup.restore(archive, force=True)
        self.assertEqual(codes, [409, 409, 503])
        ask()
        self.assertEqual(codes[3:], [409] * 3)
        self.assertEqual((self.home.read_bytes(), other.read_bytes(), os.path.samefile(self.home, other)), (before, before, True))
        other.unlink()
        backup.restore(archive, force=True)
        self.assertEqual(self.chosen(), a)
        PersonRegistry(self.home).create_person("C")

    @unittest.skipIf(os.name == "nt", "there it gets its name without a second one")
    def test_a_publishing_that_was_cut_off_is_said_wherever_the_next_start_is(self):
        who = self.choose(self.old, "Kaliv")
        with mock.patch("app.person_registry.os.remove", side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
            take_home()
        [left] = self.data.glob(f".{DEFAULT_STORE}-*")
        for folder in (self.repo, self.other):
            os.chdir(folder)
            with self.assertLogs("app.person_api", "ERROR") as said:
                self.start()
            self.assertIn(str(left), "".join(said.output))
            self.assertEqual(self.chosen(), who)
            with self.assertRaisesRegex(person_registry.Conflict, left.name):
                PersonRegistry(registry_path()).select(who)
        left.unlink()  # as it says
        PersonRegistry(registry_path()).select(who)

    def test_the_one_in_the_data_root_is_never_taken_for_something_left_behind(self):
        """Whatever it, or another name of it, is called."""
        itself, alias = self.data / f".{DEFAULT_STORE}-active", self.data / f".{DEFAULT_STORE}-mine"
        a = self.choose(itself, "A")
        self.link(self.home, itself)
        self.link(alias, itself)
        for _ in range(2):
            self.choose(self.old, "B")
            before, old = itself.read_bytes(), self.old.read_bytes()
            with self.assertLogs("app.person_api", "ERROR"):
                self.start()
            self.assertEqual((itself.read_bytes(), self.old.read_bytes(), self.chosen(), self.home.is_symlink(), alias.is_symlink()), (before, old, a, True, True))
            self.assertEqual(migrate_data.run(True, False), 1)
            self.assertEqual((itself.read_bytes(), self.old.read_bytes()), (before, old))

    def test_a_registry_that_is_held_is_of_one_moment(self):
        import json
        import threading

        from fastapi import FastAPI
        from fastapi.testclient import TestClient

        from app.person_api import build_person_router
        b, a = self.with_text("B"), self.with_text("A")
        held, whole = PersonRegistry.open_whole(registry_path()), json.loads(self.home.read_text(encoding="utf-8"))
        before, other = (held.chosen_and_all(), held.chosen_and_active()), {**whole["persons"][0], "display_name": "Et andet navn"}
        wrong = ({**whole, "schema": "another"}, {**whole, "persons": [other, {}]}, {**whole, "persons": [other, {**whole["persons"][1], "body_revisions": [{"no": 1}]}]}, [])
        for doc in wrong:
            self.home.write_text(json.dumps(doc), encoding="utf-8")
            with self.assertRaises(Exception):
                held.read_again()
            self.assertEqual((held.chosen_and_all(), held.chosen_and_active()), before)
        self.home.write_text(json.dumps(whole), encoding="utf-8")
        with mock.patch("app.person_registry.os.replace", side_effect=OSError("full")), self.assertRaises(OSError):
            held.select(b)  # what was not written is not so
        self.assertEqual((held.chosen_and_all(), held.chosen_and_active()), before)
        app = FastAPI()
        app.include_router(build_person_router(held))
        answers, real, changed = [], PersonRegistry.active_bindings, []

        def select():
            answers.append(TestClient(app).post("/persons/select", json={"person_id": b}).status_code)

        def slow(registry):  # somebody else chooses between the one reading and the other
            if not changed:
                changed.append(threading.Thread(target=select))
                changed[0].start()
                changed[0].join(0.5)
            return real(registry)
        with mock.patch.object(PersonRegistry, "active_bindings", slow):
            seen = TestClient(app).get("/persons/active").json()
        changed[0].join(20)
        self.assertEqual((seen["selected_person_id"], seen["active"]["person_id"], answers), (a, a, [200]))
        self.assertEqual(held.chosen_and_active()[1]["person_id"], b)

    def test_one_that_is_damaged_does_not_take_the_place_of_one_that_works(self):
        import json
        who = self.with_text("A")
        whole, out = self.home.read_bytes(), str(self.root / "backups")
        doc = json.loads(whole)
        (self.root / "notes").mkdir()
        (self.root / "notes" / "n.md").write_text("min note", encoding="utf-8")
        for bad in (b"{", b"", whole[:-20], json.dumps({**doc, "selected_person_id": "person-" + "0" * 32}).encode(), json.dumps({**doc, "persons": [{}]}).encode()):
            with self.subTest(bad[:30]):
                self.home.write_bytes(bad)
                self.assertEqual(backup.main(["create", "--out", out]), 1)
                archive = backup.create(out)
                with tarfile.open(archive) as tar:
                    self.assertEqual(tar.extractfile(f"data/{DEFAULT_STORE}").read(), bad)  # all there is can be what somebody needs
                self.home.write_bytes(whole)
                # Also if the archive does not say so itself, as one from before this was looked at.
                with mock.patch.object(person_registry, "damage", return_value=""):
                    self.home.write_bytes(bad)
                    silent = backup.create(out)
                    self.home.write_bytes(whole)
                self.assertIn("damaged", backup._read_manifest(archive)["files"][DEFAULT_STORE])
                self.assertNotIn("damaged", backup._read_manifest(silent)["files"][DEFAULT_STORE])
                for one in (archive, silent):
                    told = backup.verify(one)
                    self.assertEqual((told["ok"], told["restorable"], told["damaged"]), (True, False, [DEFAULT_STORE]))
                    for ask in (backup.would_restore, backup.restore):
                        with self.assertRaisesRegex(ValueError, "damaged in the backup"):
                            ask(one, force=True)
                    self.assertEqual(backup.restore(one, force=True, skip_damaged=True)["skipped"], [DEFAULT_STORE])
                    self.assertEqual((self.home.read_bytes(), self.chosen()), (whole, who))

    def test_what_is_put_in_the_backup_is_what_was_looked_at(self):
        """Also if somebody chooses another while it is made."""
        a, b = self.with_text("A"), self.with_text("B")
        add = tarfile.TarFile.add

        def then(tar, name, arcname=None, **more):
            if arcname == f"data/{DEFAULT_STORE}":
                PersonRegistry(registry_path()).select(a)
            return add(tar, name, arcname=arcname, **more)
        with mock.patch.object(tarfile.TarFile, "add", then):
            archive = backup.create(str(self.root / "backups"))
        self.assertEqual((backup.verify(archive)["restorable"], self.chosen()), (True, a))
        backup.restore(archive, force=True)
        self.assertEqual(self.chosen(), b)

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
