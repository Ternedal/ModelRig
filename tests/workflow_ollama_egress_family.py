"""One rule for "the daemon's descendants" in both halves of the Ollama egress lock.

Get-DaemonFamily (scripts/ollama-egress-lock.ps1, the watchdog) and daemon_family
(worker/app/ollama_egress_lock.py, Kaliv's admission) must agree: if they differ, one half
attests what the other refuses. The same process lists run through the real function of each.

The fault this pins (CI job 159722480231, 24/12): the daemon had been given the number of a
parent that had ended, and lsass.exe, svchost.exe and about 40 others counted as its children.

Run: python3 tests/workflow_ollama_egress_family.py   (needs pwsh)
"""
from __future__ import annotations

import base64
import json
import re
import shutil
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "worker"))
sys.path.insert(0, str(ROOT / "tests"))
from support.source_code import code_of  # noqa: E402
from app.ollama_egress_lock import daemon_family, known_generations  # noqa: E402
from app.ollama_egress_probe_windows import read_generation  # noqa: E402

SCRIPT = ROOT / "scripts" / "ollama-egress-lock.ps1"
D = 712  # the daemon

# name -> (rows (pid, ppid), generation before the list, after it, the expected family).
# A generation is the number Windows counts up per created process; 0 is "not given".
CASES = {
    "no generations asked for: the parent numbers alone, as always": (
        [(D, 1), (20, D), (21, 20), (30, D)], {}, {}, {D, 20, 21, 30}),
    "a runner, and its own child": (
        [(D, 1), (20, D), (21, 20)], {D: 100, 20: 150, 21: 160}, {D: 100, 20: 150, 21: 160}, {D, 20, 21}),
    "the reused number: processes older than the daemon, and their trees, are not its children": (
        [(D, 900), (30, D), (31, 30), (32, 31), (20, D)],
        {D: 100, 30: 5, 31: 6, 32: 500, 20: 150}, {D: 100, 30: 5, 31: 6, 32: 500, 20: 150}, {D, 20}),
    "the next number after the daemon's is a child": (
        [(D, 1), (20, D)], {D: 100, 20: 101}, {D: 100, 20: 101}, {D, 20}),
    "the number just before it is not": (
        [(D, 1), (20, D)], {D: 100, 20: 99}, {D: 100, 20: 99}, {D}),
    "equal numbers cannot happen, and leave nothing out": (
        [(D, 1), (20, D)], {D: 100, 20: 100}, {D: 100, 20: 100}, {D, 20}),
    "a process without a generation is counted in": (
        [(D, 1), (41, D), (42, D)], {D: 100, 41: 0}, {D: 100, 41: 0}, {D, 41, 42}),
    "a daemon without a generation keeps everything under it": (
        [(D, 1), (30, D)], {30: 5}, {30: 5}, {D, 30}),
    "a number that changed hands while the list was taken is counted in": (
        [(D, 1), (30, D)], {D: 100, 30: 5}, {D: 100, 30: 180}, {D, 30}),
    "a daemon whose number changed hands keeps everything under it": (
        [(D, 1), (30, D)], {D: 100, 30: 5}, {D: 200, 30: 5}, {D, 30}),
    "a process that ended before the second reading is counted in": (
        [(D, 1), (30, D)], {D: 100, 30: 5}, {D: 100, 30: 0}, {D, 30}),
    "a runner that itself got a dead parent's number": (
        [(D, 1), (20, D), (50, 20), (51, 50)],
        {D: 100, 20: 150, 50: 7, 51: 8}, {D: 100, 20: 150, 50: 7, 51: 8}, {D, 20}),
    "an unknown process under the daemon keeps its own children": (
        [(D, 1), (41, D), (43, 41)], {D: 100, 41: 0, 43: 5}, {D: 100, 41: 0, 43: 5}, {D, 41, 43}),
    "numbers beyond 32 bits are compared whole": (
        [(D, 1), (20, D), (30, D)], {D: 2**40, 20: 2**40 + 1, 30: 2**33}, {D: 2**40, 20: 2**40 + 1, 30: 2**33}, {D, 20}),
    "a ring of parents ends": (
        [(D, 21), (20, D), (21, 20)], {D: 100, 20: 150, 21: 160}, {D: 100, 20: 150, 21: 160}, {D, 20, 21}),
    "the order of the list does not matter": (
        [(21, 20), (20, D), (31, 30), (30, D), (D, 1)],
        {D: 100, 20: 150, 21: 160, 30: 5, 31: 6}, {D: 100, 20: 150, 21: 160, 30: 5, 31: 6}, {D, 20, 21}),
}


def answer(pid=D, number=100, header=96, about=None, key=None, size=128) -> bytes:
    """PROCESS_TELEMETRY_ID_INFORMATION as Windows returns it."""
    key = (7 << 48) | number if key is None else key
    return struct.pack("<IIQQQQQQII", header, pid if about is None else about, key & (2**64 - 1), 1, 2, 3,
                       number & (2**64 - 1), 4, 1, 7).ljust(size, b"\x5a")


# name -> (the bytes, the length Windows returned, the expected generation or None)
ANSWERS = {
    "a whole answer": (answer(), 128, 100),
    "a number beyond 32 bits": (answer(number=2**40 + 3), 128, 2**40 + 3),
    "only the fixed part, exactly": (answer(header=64, size=64), 64, 100),
    "one byte short of the fixed part": (answer(), 63, None),
    "nothing returned": (answer(), 0, None),
    "a returned length beyond the buffer": (answer(), 129, None),
    "a header larger than the answer": (answer(header=200), 128, None),
    "a header smaller than the fixed part": (answer(header=48), 128, None),
    "about another process": (answer(about=D + 4), 128, None),
    "the start key carries another number": (answer(key=(7 << 48) | 101), 128, None),
    "no number": (answer(number=0), 128, None),
    "a number with the sign bit": (answer(number=2**63 + 5), 128, None),
}

failed = 0


def check(ok: bool, label: str) -> None:
    global failed
    failed += not ok
    print(("  ok   " if ok else "  FAIL ") + label)


def python_family(rows, before, after) -> set[int]:
    known = known_generations({p: g or None for p, g in before.items()}, {p: g or None for p, g in after.items()})
    return daemon_family([(p, parent, "x.exe") for p, parent in rows], D, known)


def function(name: str) -> str:
    m = re.search(r"^function " + re.escape(name) + r"\b.*?^}", SOURCE, re.S | re.M)
    if not m:
        raise SystemExit(f"FAIL: {name} is not in the script")
    return m.group(0)


def powershell() -> dict:
    reader = re.search(r"^public static long ReadGeneration\(.*?^}", SOURCE, re.S | re.M)
    if not reader:
        raise SystemExit("FAIL: ReadGeneration is not in the script")
    program = "\n".join([
        "$ErrorActionPreference = 'Stop'", "Set-StrictMode -Version Latest",
        "Add-Type -Namespace Kaliv -Name Read -MemberDefinition @'", reader.group(0), "'@",
        function("Get-DaemonFamily"), function("Get-KnownGenerations"),
        "function Table($pairs) { $h = @{}; foreach ($x in $pairs) { $h[[int]$x.pid] = [long]$x.g }; $h }",
        "$in = Get-Content -Raw -LiteralPath $args[0] | ConvertFrom-Json",
        "$families = [ordered]@{}; $numbers = [ordered]@{}",
        "foreach ($c in $in.cases) {",
        "  $procs = @($c.rows | ForEach-Object { [pscustomobject]@{ ProcessId = [uint32]$_.pid; ParentProcessId = [uint32]$_.ppid } })",
        "  $known = Get-KnownGenerations (Table $c.before) (Table $c.after)",
        "  $families[$c.name] = @((Get-DaemonFamily $procs @([int]$in.daemon) $known).Keys | Sort-Object)",
        "}",
        "foreach ($a in $in.answers) { $numbers[$a.name] = [Kaliv.Read]::ReadGeneration([Convert]::FromBase64String($a.data), $a.returned, [uint32]$in.daemon) }",
        "@{ families = $families; numbers = $numbers } | ConvertTo-Json -Depth 5",
    ])
    table = lambda t: [{"pid": p, "g": g} for p, g in t.items()]
    data = {"daemon": D,
            "cases": [{"name": n, "rows": [{"pid": p, "ppid": q} for p, q in rows], "before": table(b), "after": table(a)}
                      for n, (rows, b, a, _want) in CASES.items()],
            "answers": [{"name": n, "data": base64.b64encode(raw).decode(), "returned": size}
                        for n, (raw, size, _want) in ANSWERS.items()]}
    with tempfile.TemporaryDirectory() as d:
        (Path(d) / "run.ps1").write_text(program, encoding="utf-8-sig")
        (Path(d) / "in.json").write_text(json.dumps(data), encoding="utf-8")
        run = subprocess.run([shell, "-NoProfile", "-NonInteractive", "-File", str(Path(d) / "run.ps1"), str(Path(d) / "in.json")],
                             capture_output=True, text=True, timeout=120)
    if run.returncode != 0:
        raise SystemExit(f"FAIL: pwsh exit {run.returncode}: {run.stderr[-800:]}")
    return json.loads(run.stdout)


SOURCE = SCRIPT.read_text(encoding="utf-8")
shell = shutil.which("pwsh") or shutil.which("powershell")
if not shell:
    raise SystemExit("FAIL: pwsh is needed; without it only one half of the rule would be tested")
ps = powershell()
for name, (rows, before, after, want) in CASES.items():
    py, sh = python_family(rows, before, after), ps["families"][name]
    sh = {sh} if isinstance(sh, int) else set(sh)
    check(py == want and sh == want, f"{name} (python {sorted(py)}, powershell {sorted(sh)})")
for name, (raw, size, want) in ANSWERS.items():
    py, sh = read_generation(raw, size, D), ps["numbers"][name] or None
    check(py == want and sh == want, f"Windows' answer: {name} (python {py}, powershell {sh})")

code = code_of(SCRIPT)
check(code.count("$family = Get-DaemonFamily $procs $roots $generation") == 1 and code.count("ParentProcessId") == 1,
      "the script follows a parent's number in Get-DaemonFamily only, and the inventory uses it")
check("CreationDate" not in code, "no wall-clock time decides who is a child")
print("OK" if not failed else "NOT OK", len(CASES), "process lists and", len(ANSWERS), "answers through both halves")
sys.exit(1 if failed else 0)
