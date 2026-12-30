"""Import this before anything of the worker, in a test that opens a store or mounts a part of it.

The worker finds its files by the environment, and with personal memory on it begins at once to look
for old backups to delete. On a machine that is also somebody's rig, that must not be the rig's: not by
a setting that is inherited, and not by the default place. So the test gets a data root of its own.
"""
import atexit
import os
import shutil
import tempfile

for _name in [name for name in os.environ if name.startswith(("KALIV_", "MODELRIG_")) and name != "MODELRIG_BIN"]:
    del os.environ[_name]
DATA = tempfile.mkdtemp(prefix="kaliv-test-rig-")
os.environ.update({"KALIV_DATA_DIR": DATA, "KALIV_TOOLS_DIR": os.path.join(DATA, "notes"), "LOCALAPPDATA": DATA, "XDG_DATA_HOME": DATA})
atexit.register(shutil.rmtree, DATA, ignore_errors=True)
