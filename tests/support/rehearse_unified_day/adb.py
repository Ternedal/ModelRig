"""A tablet with Android 14, one profile, and no Kaliv until it is installed. It knows six questions, word for word."""
import pathlib
import re
import sys

from book import HERE, played

ON = ["-s", "TAB1"]


def answer(asked: list[str]) -> str | None:
    there = HERE / "installed"
    if asked == ["devices"]:
        return "List of devices attached\nTAB1\tdevice\n"
    if asked == [*ON, "shell", "getprop", "ro.build.version.sdk"]:
        return "34"
    if asked == [*ON, "shell", "pm", "list", "users"]:
        return "Users:\n\tUserInfo{0:Ejer:4c13} running"
    if asked == [*ON, "shell", "pm", "list", "packages", "-u", "--user", "0"]:
        return "package:android" + ("\npackage:dk.ternedal.modelrig" if there.exists() else "")
    if len(asked) == 7 and asked[:6] == [*ON, "install", "-R", "--user", "0"] and not there.exists():
        apk = pathlib.Path(asked[6])
        if re.fullmatch(r"kaliv-\d+\.\d+\.\d+-[0-9a-f]{10}\.apk", apk.name) and apk.read_bytes()[:2] == b"PK":
            there.write_text("x")
            return "Performing Streamed Install\nSuccess"
    return None


if __name__ == "__main__":
    sys.exit(played("adb", sys.argv[1:], answer))
