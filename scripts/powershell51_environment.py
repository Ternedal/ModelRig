"""Lets a wizard that was started from PowerShell 7 use Windows PowerShell 5.1.

pwsh puts the modules it ships with ($PSHOME\\Modules) in PSModulePath, and a child inherits
them. powershell.exe then finds PowerShell 7's Microsoft.PowerShell.Utility first, cannot
load it, and commands like Get-FileHash "are not recognized" (rig run 14/12).
"""
from __future__ import annotations

import os
import re
from collections.abc import MutableMapping

_MODULES = re.compile(r"(?i)(?<=[\\/])modules[\\/]*$")


def _ships_with_powershell7(folder: str) -> bool:
    """Is this $PSHOME\\Modules? Only the program beside it says so, never a folder name."""
    home, found = _MODULES.subn("", folder.strip().strip('"'))
    return bool(found) and any(os.path.isfile(home + name) for name in ("pwsh.exe", "pwsh.dll"))


def drop_powershell7_modules(environ: MutableMapping[str, str]) -> list[str]:
    """Remove every $PSHOME\\Modules of a PowerShell 7 from PSModulePath; returns what went.

    Every other folder stays as it is, in order, also PowerShell 7's folders for installed
    modules: they do not hold the built-in commands. Without such a folder nothing changes.
    With nothing left the variable goes, and 5.1 builds its own.
    """
    key = next((name for name in environ if name.upper() == "PSMODULEPATH"), None)
    if key is None:
        return []
    folders = environ[key].split(";")
    gone = [folder for folder in folders if _ships_with_powershell7(folder)]
    if gone:
        kept = [folder for folder in folders if folder not in gone]
        if any(folder.strip() for folder in kept):
            environ[key] = ";".join(kept)
        else:
            del environ[key]
    return gone
