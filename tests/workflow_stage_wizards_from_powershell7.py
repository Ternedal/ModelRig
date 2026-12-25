#!/usr/bin/env python3
"""Stage A and B can be started from PowerShell 7 (rig run 14/12: no Get-FileHash).

The pure cases run everywhere. On Windows, started from pwsh, the last part runs the real
powershell.exe with the inherited environment and with the cleaned one.

Run: python3 tests/workflow_stage_wizards_from_powershell7.py
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "tests" / "support"))
from powershell51_environment import drop_powershell7_modules  # noqa: E402
from source_code import code_of  # noqa: E402

CHECKS = 0
FAILED: list[str] = []


def check(condition: bool, label: str) -> None:
    global CHECKS
    CHECKS += 1
    print(f"  {'PASS' if condition else 'FAIL'}: {label}")
    if not condition:
        FAILED.append(label)


USER7 = r"C:\Users\an001\Documents\PowerShell\Modules"
ALL7 = r"C:\Program Files\PowerShell\Modules"
HOME7 = r"c:\program files\powershell\7\Modules"
ALL51 = r"C:\Program Files\WindowsPowerShell\Modules"
HOME51 = r"C:\WINDOWS\system32\WindowsPowerShell\v1.0\Modules"
OTHER = r"C:\Tools\MyModules"

print("\n-- which folders go")
env = {"PSModulePath": ";".join([USER7, ALL7, HOME7, ALL51, HOME51, OTHER]), "PATH": "x"}
gone = drop_powershell7_modules(env)
check(gone == [USER7, ALL7, HOME7], f"PowerShell 7's three folders go ({gone})")
check(env == {"PSModulePath": ";".join([ALL51, HOME51, OTHER]), "PATH": "x"}, "5.1's folders and others stay, in order; nothing else changes")
env = {"PSMODULEPATH": f"{ALL51};{HOME51}"}
check(drop_powershell7_modules(env) == [] and env == {"PSMODULEPATH": f"{ALL51};{HOME51}"}, "started from cmd or by a double click: untouched")
env = {"PSMODULEPATH": f"{HOME7};;"}
check(drop_powershell7_modules(env) == [HOME7] and env == {}, "only PowerShell 7's: the variable goes, and 5.1 builds its own")
env = {}
check(drop_powershell7_modules(env) == [] and env == {}, "no variable: nothing to do")

print("\n-- both wizards do it before main()")
for name in ("stage_a_one_click.py", "stage_b_one_click_v2.py"):
    start = code_of(ROOT / "scripts" / name).split('if _name == "__main__":')[-1]
    clean, run = start.find("drop_powershell7_modules(_os.environ)"), start.find("raise SystemExit(main())")
    check(0 <= clean < run, name)

if os.name == "nt":
    print("\n-- the real powershell.exe, as the wizards start it")

    def hashes(environ: dict[str, str]) -> bool:
        done = subprocess.run(
            ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command",
             f"(Get-FileHash -Algorithm SHA256 -LiteralPath '{ROOT / 'VERSION'}' -ErrorAction Stop).Hash"],
            env=environ, text=True, capture_output=True, check=False, timeout=120)
        print(f"        exit {done.returncode}: {(done.stdout or done.stderr).strip()[:140]}")
        return done.returncode == 0 and len(done.stdout.strip()) == 64

    inherited = dict(os.environ)
    check(bool(drop_powershell7_modules(dict(inherited))), "this run was started from PowerShell 7")
    check(not hashes(inherited), "control: with the inherited environment Get-FileHash fails, as on the rig")
    drop_powershell7_modules(inherited)
    check(hashes(inherited), "with PowerShell 7's folders gone it answers")

print(f"\n===== STAGE WIZARDS FROM POWERSHELL 7: {CHECKS - len(FAILED)} passed, {len(FAILED)} failed =====")
raise SystemExit(1 if FAILED else 0)
