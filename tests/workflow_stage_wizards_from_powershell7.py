#!/usr/bin/env python3
"""Stage A and B can be started from PowerShell 7 (rig run 14/12: no Get-FileHash).

The folder cases use real folders on disk and run everywhere, and so do the two real entry
points, with only main() replaced. On Windows the last part runs the real powershell.exe.

Run: python3 tests/workflow_stage_wizards_from_powershell7.py
"""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from powershell51_environment import drop_powershell7_modules  # noqa: E402

CHECKS = 0
FAILED: list[str] = []


def check(condition: bool, label: str) -> None:
    global CHECKS
    CHECKS += 1
    print(f"  {'PASS' if condition else 'FAIL'}: {label}")
    if not condition:
        FAILED.append(label)


DISK = Path(tempfile.mkdtemp())


def folder(path: str, program: str | None = None) -> str:
    """A module folder on disk, with a program beside it when it belongs to a $PSHOME."""
    made = DISK / path
    made.mkdir(parents=True, exist_ok=True)
    if program:
        (made.parent / program).write_text("", encoding="utf-8")
    return str(made)


HOME7 = folder("Program Files/PowerShell/7/Modules", "pwsh.exe")
PORTABLE7 = folder("PortablePS7/7.5/Modules", "pwsh.exe")
TOOL7 = folder("dotnet/tools/any/Modules", "pwsh.dll")
HOME51 = folder("WINDOWS/system32/WindowsPowerShell/v1.0/Modules", "powershell.exe")
ALL51 = folder("Program Files/WindowsPowerShell/Modules")
NAMED51 = folder("Users/PowerShell/Documents/WindowsPowerShell/Modules")
LEGACY = folder("Tools/PowerShell/LegacyModules")
BESIDE = folder("Program Files/PowerShell/7/MyModules")
USER7 = folder("Users/an001/Documents/PowerShell/Modules")
ALL7 = folder("Program Files/PowerShell/Modules")
KEEP = [USER7, ALL7, ALL51, HOME51, NAMED51, LEGACY, BESIDE]


def cleaned(value: str, name: str = "PSModulePath") -> tuple[list[str], dict[str, str]]:
    environ = {name: value, "PATH": "x"}
    return drop_powershell7_modules(environ), environ


print("\n-- which folders go")
gone, env = cleaned(";".join([USER7, ALL7, HOME7, PORTABLE7, TOOL7, ALL51, HOME51, NAMED51, LEGACY, BESIDE]))
check(gone == [HOME7, PORTABLE7, TOOL7], "the folder beside pwsh goes: standard, portable and pwsh.dll")
check(env == {"PSModulePath": ";".join(KEEP), "PATH": "x"},
      "all others stay, in order: 5.1's, the user's own, and those only named PowerShell")
for spelled in (HOME7 + os.sep, HOME7[:-7] + "modules" + "/", f'"{HOME7}"'):
    check(cleaned(f"{spelled};{ALL51}") == ([spelled], {"PSModulePath": ALL51, "PATH": "x"}), f"spelled ...{spelled[-12:]}")
value = f"{ALL51};;{HOME51}; {LEGACY}"
check(cleaned(value, "PSMODULEPATH") == ([], {"PSMODULEPATH": value, "PATH": "x"}), "from cmd or by a double click: not one character changes")
check(cleaned(f"{HOME7};;") == ([HOME7], {"PATH": "x"}), "nothing else in it: the variable goes, and 5.1 builds its own")
env = {"PATH": "x"}
check(drop_powershell7_modules(env) == [] and env == {"PATH": "x"}, "no variable: nothing to do")

print("\n-- the real entry points: what main() and its child processes get")
# The shim and its retained wizard run as they are; only main() is replaced, after the
# retained source has defined it. The stand-in starts a child and touches nothing.
LAUNCH = r'''
import builtins, json, os, runpy, subprocess, sys
real, path = builtins.exec, sys.argv[1]
def main(*_a, **_k):
    child = subprocess.run([sys.executable, "-c", "import os; print(os.environ.get('PSModulePath'))"], text=True, capture_output=True)
    print("SEEN " + json.dumps([os.environ.get("PSModulePath"), child.stdout.strip()]))
    return 0
def replaced(code, scope, *rest):
    real(code, scope, *rest)
    if getattr(code, "co_filename", "").endswith(".retained"):
        if not callable(scope.get("main")):
            raise SystemExit("the retained wizard has no main()")
        scope["main"] = main
builtins.exec = replaced
sys.path.insert(0, os.path.dirname(path))
sys.argv = [path]
runpy.run_path(path, run_name="__main__")
'''
for name in ("stage_a_one_click.py", "stage_b_one_click_v2.py"):
    done = subprocess.run(
        [sys.executable, "-B", "-c", LAUNCH, str(ROOT / "scripts" / name)], cwd=DISK, text=True, capture_output=True,
        env={**{k: v for k, v in os.environ.items() if k.upper() != "PSMODULEPATH"},
             "PSModulePath": f"{HOME7};{ALL51};{NAMED51}", "PYTHONUTF8": "1"},
        check=False, timeout=120)
    seen = [json.loads(line[5:]) for line in done.stdout.splitlines() if line.startswith("SEEN ")]
    want = f"{ALL51};{NAMED51}"
    check(done.returncode == 0 and seen == [[want, want]], f"{name} (exit {done.returncode}) {done.stderr.strip()[-160:]}")

if os.name == "nt":
    print("\n-- the real powershell.exe")
    VERSION = ROOT / "VERSION"
    EXPECTED = hashlib.sha256(VERSION.read_bytes()).hexdigest().upper()
    SYSTEM51 = Path(os.environ["SystemRoot"]) / "system32" / "WindowsPowerShell" / "v1.0" / "Modules"
    PROGRAM51 = Path(os.environ["ProgramFiles"]) / "WindowsPowerShell" / "Modules"
    pshome = Path(subprocess.run(["pwsh", "-NoProfile", "-Command", "$PSHOME"], text=True, capture_output=True, check=True).stdout.strip())
    portable = DISK / "Portable" / "ps"
    portable.parent.mkdir()
    subprocess.run(["cmd", "/c", "mklink", "/J", str(portable), str(pshome)], check=True, capture_output=True)

    def ask51(environ: dict[str, str]) -> list[str]:
        """Edition, folder of the module Get-FileHash came from, and the hash."""
        done = subprocess.run(
            ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command",
             f"$h = (Get-FileHash -Algorithm SHA256 -LiteralPath '{VERSION}' -ErrorAction Stop).Hash; "
             "$PSVersionTable.PSEdition; (Get-Command Get-FileHash).Module.ModuleBase; $h"],
            env=environ, text=True, capture_output=True, check=False, timeout=120)
        print(f"        exit {done.returncode}: {done.stdout.splitlines()} {done.stderr.strip()[:110]}")
        return done.stdout.splitlines() if done.returncode == 0 else []

    def right(answer: list[str]) -> bool:
        return (len(answer) == 3 and answer[0] == "Desktop" and answer[2] == EXPECTED
                and answer[1].lower() == str(SYSTEM51.parent).lower())  # 5.1 reports v1.0 itself as the base

    print(f"        the file's SHA-256 by Python: {EXPECTED}")
    base = {k: v for k, v in os.environ.items() if k.upper() != "PSMODULEPATH"}
    for label, home in (("installed", pshome), ("in another folder", portable)):
        broken = {**base, "PSModulePath": f"{home}\\Modules;{PROGRAM51};{SYSTEM51}"}
        check(not right(ask51(broken)), f"control, PowerShell 7 {label}: with its modules first, 5.1 has no working Get-FileHash")
        drop_powershell7_modules(broken)
        check(right(ask51(broken)), f"PowerShell 7 {label}: cleaned, 5.1 uses its own module and the hash is the file's")
    actual = dict(os.environ)
    print(f"        this run's own PSModulePath: {actual.get('PSModulePath', actual.get('PSMODULEPATH'))}")
    print(f"        removed from it: {drop_powershell7_modules(actual)}")
    check(right(ask51(actual)), "this run's own environment, cleaned")
    portable.rmdir()

print(f"\n===== STAGE WIZARDS FROM POWERSHELL 7: {CHECKS - len(FAILED)} passed, {len(FAILED)} failed =====")
raise SystemExit(1 if FAILED else 0)
