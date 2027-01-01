"""A tablet with Android 14, one profile, and no Kaliv until it is installed. It knows six questions, word for word.
Any other is refused, and written down in unknown.txt beside this file, which the rehearsal reads at the end."""
import pathlib
import re
import sys

HERE = pathlib.Path(__file__).resolve().parent
asked, there = sys.argv[1:], HERE / "installed"
on = ["-s", "TAB1"]
if asked == ["devices"]:
    print("List of devices attached\nTAB1\tdevice\n")
elif asked == [*on, "shell", "getprop", "ro.build.version.sdk"]:
    print("34")
elif asked == [*on, "shell", "pm", "list", "users"]:
    print("Users:\n\tUserInfo{0:Ejer:4c13} running")
elif asked == [*on, "shell", "pm", "list", "packages", "-u", "--user", "0"]:
    print("package:android" + ("\npackage:dk.ternedal.modelrig" if there.exists() else ""))
elif (len(asked) == 7 and asked[:6] == [*on, "install", "-R", "--user", "0"] and not there.exists()
      and re.fullmatch(r"kaliv-\d+\.\d+\.\d+-[0-9a-f]{10}\.apk", pathlib.Path(asked[6]).name)
      and pathlib.Path(asked[6]).read_bytes()[:2] == b"PK"):
    there.write_text("x")
    print("Performing Streamed Install\nSuccess")
else:
    with (HERE / "unknown.txt").open("a", encoding="utf-8") as book:
        book.write(f"adb: {asked}\n")
    sys.exit(f"adb: unknown: {asked}")
