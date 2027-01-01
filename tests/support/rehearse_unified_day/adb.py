"""A tablet with Android 14, one profile, and no Kaliv until it is installed. What it does not know is an error."""
import pathlib
import sys

asked, there = sys.argv[1:], pathlib.Path(__file__).with_name("installed")
if asked == ["devices"]:
    print("List of devices attached\nTAB1\tdevice\n")
elif asked[:2] != ["-s", "TAB1"]:
    sys.exit(f"which device? {asked}")
elif asked[2:] == ["shell", "getprop", "ro.build.version.sdk"]:
    print("34")
elif asked[2:] == ["shell", "pm", "list", "users"]:
    print("Users:\n\tUserInfo{0:Ejer:4c13} running")
elif asked[2:] == ["shell", "pm", "list", "packages", "-u", "--user", "0"]:
    print("package:android" + ("\npackage:dk.ternedal.modelrig" if there.exists() else ""))
elif asked[2:6] == ["install", "-R", "--user", "0"] and pathlib.Path(asked[6]).read_bytes()[:2] == b"PK":
    there.write_text("x")
    print("Performing Streamed Install\nSuccess")
else:
    sys.exit(f"unknown: {asked}")
