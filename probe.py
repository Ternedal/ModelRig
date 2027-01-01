import os, pathlib
p = pathlib.Path("docs/RIGDAG_UNIFIED.md"); s = p.read_bytes().decode().replace("\r\n", "\n")
phone = '& "$Dag\\python\\Scripts\\python.exe" -I scripts\\trial_kit.py phone "$Dag\\kit" --sha $Sha'
order = "gh workflow run trial-kit.yml -R Ternedal/ModelRig --ref main -f sha=$Sha"
a, b = {"none": ("# RIGDAG", "# RIGDAG"),
        "one-argument": (order, 'gh "workflow run trial-kit.yml -R Ternedal/ModelRig --ref main -f sha=$Sha"'),
        "one-address": ('gh api "repos/Ternedal/ModelRig/actions/artifacts', 'gh "api repos/Ternedal/ModelRig/actions/artifacts'),
        "ignored-refusal": (phone, 'gh auth token 2>&1 | Out-Null\n' + phone),
        "no-documents": (" --documents --speech\n", " --speech\n"),
        "early-exit": (phone, "exit 0")}[os.environ["BROKEN"]]
assert s.count(a) == 1, (a, s.count(a))
p.write_bytes(s.replace(a, b).encode())
