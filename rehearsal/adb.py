"""A tablet with Android 14, one profile and no Kaliv until it is installed."""
import pathlib, sys
a, there = sys.argv[1:], pathlib.Path(__file__).with_name("installed")
if a == ["devices"]: print("List of devices attached\nTAB1\tdevice\n")
elif a[2:] == ["shell", "getprop", "ro.build.version.sdk"]: print("34")
elif a[2:] == ["shell", "pm", "list", "users"]: print("Users:\n\tUserInfo{0:Ejer:4c13} running")
elif a[2:6] == ["shell", "pm", "list", "packages"]: print("package:android" + ("\npackage:dk.ternedal.modelrig" if there.exists() else ""))
elif a[2:4] == ["install", "-R"] and pathlib.Path(a[-1]).stat().st_size > 1_000_000:
    there.write_text("x"); print("Performing Streamed Install\nSuccess")
else: sys.exit(f"unknown: {a}")
