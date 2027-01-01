import os, pathlib
p = pathlib.Path("docs/RIGDAG_UNIFIED.md"); s = p.read_bytes().decode().replace("\r\n", "\n")
a, b = {"none": ("# RIGDAG", "# RIGDAG"),
        "no-voice-list": (' -r "$Dag\\kode\\worker\\requirements-release-voice.txt"', ""),
        "wrong-event": ('-eq "workflow_dispatch"', '-eq "push"'),
        "no-sha": ('trial_kit.py phone "$Dag\\kit" --sha $Sha', 'trial_kit.py phone "$Dag\\kit"'),
        "daily-data": ('--data "$Dag\\pc"', '--data "$HOME"'),
        "wrong-folder": ('-D "$Dag\\kit"', '-D "$Dag\\kittet"'),
        "wrong-order": ('-f sha=$Sha', '-f ref=$Sha')}[os.environ["BROKEN"]]
assert s.count(a) == 1, (a, s.count(a))
p.write_bytes(s.replace(a, b).encode())
