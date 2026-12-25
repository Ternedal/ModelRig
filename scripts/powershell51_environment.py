"""Lets a wizard that was started from PowerShell 7 use Windows PowerShell 5.1.

pwsh puts its own module folders in PSModulePath, and a child inherits them. powershell.exe
then finds PowerShell 7's modules first, cannot load them, and commands like Get-FileHash
"are not recognized" (rig run 14/12). Windows PowerShell's own folders are kept.
"""
from __future__ import annotations

import re
from collections.abc import MutableMapping


def drop_powershell7_modules(environ: MutableMapping[str, str]) -> list[str]:
    """Remove PowerShell 7's folders from PSModulePath in `environ`; returns what was removed.

    A folder is PowerShell 7's when one part of its path is exactly "PowerShell": Windows
    PowerShell's part is "WindowsPowerShell". With nothing left the variable goes, and 5.1
    builds its own.
    """
    key = next((name for name in environ if name.upper() == "PSMODULEPATH"), None)
    if key is None:
        return []
    folders = [folder for folder in environ[key].split(";") if folder.strip()]
    foreign = [folder for folder in folders
               if any(part.strip().lower() == "powershell" for part in re.split(r"[\\/]", folder))]
    if foreign:
        kept = [folder for folder in folders if folder not in foreign]
        if kept:
            environ[key] = ";".join(kept)
        else:
            del environ[key]
    return foreign
