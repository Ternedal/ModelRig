import os, pathlib
p = pathlib.Path("docs/RIGDAG_UNIFIED.md"); s = p.read_bytes().decode().replace("\r\n", "\n")
phone = '& "$Dag\\python\\Scripts\\python.exe" -I scripts\\trial_kit.py phone "$Dag\\kit" --sha $Sha'
a, b = {"none": ("# RIGDAG", "# RIGDAG"),
        "no-documents": (" --documents --speech\n", " --speech\n"),
        "no-rehearsal-check": ("if ($Oevet.Count -eq 1) {", "if ($true) {"),
        "early-exit": (phone, "exit 0"),
        "blank-block": (phone, ""),
        "other-voice": ("piper_tts.download_voices da_DK-talesyntese-medium`", "piper_tts.download_voices en_US-lessac-medium`"),
        "other-cleanup": ('worktree remove "$Dag\\kode"', 'worktree remove "$Dag\\python"'),
        "wrong-event": ('-eq "workflow_dispatch"', '-eq "push"'),
        "no-sha": ('trial_kit.py phone "$Dag\\kit" --sha $Sha', 'trial_kit.py phone "$Dag\\kit"'),
        "daily-data": ('--data "$Dag\\pc"', '--data "$HOME"')}[os.environ["BROKEN"]]
assert s.count(a) == 1, (a, s.count(a))
p.write_bytes(s.replace(a, b).encode())
