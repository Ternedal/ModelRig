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
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "worker"))
sys.path.insert(0, str(ROOT / "tests"))
from support.source_code import code_of  # noqa: E402
from app.ollama_egress_lock import SCHEMA, assess, daemon_family, known_generations  # noqa: E402
from app.ollama_egress_probe_windows import read_generation  # noqa: E402

SCRIPT = ROOT / "scripts" / "ollama-egress-lock.ps1"
D = 712  # the daemon



def g(**numbers):
    """{pid: (sequence number, interrupt time)}; both follow one count unless a pair is given."""
    return {int(k[1:]): v if isinstance(v, tuple) or v is None else (v, v * 1000) for k, v in numbers.items()}


# name -> (rows (pid, ppid), generations before the list, after it, the expected family)
CASES = {
    "nothing asked for: the parent numbers alone, as always": (
        [(D, 1), (20, D), (21, 20), (30, D)], {}, {}, {D, 20, 21, 30}),
    "a runner, and its own child": (
        [(D, 1), (20, D), (21, 20)], g(p712=100, p20=150, p21=160), None, {D, 20, 21}),
    "the reused number: processes older than the daemon, and their trees, are not its own": (
        [(D, 900), (30, D), (31, 30), (32, 31), (20, D)], g(p712=100, p30=5, p31=6, p32=500, p20=150), None, {D, 20}),
    "made just after the daemon: its own": (
        [(D, 1), (20, D)], g(p712=100, p20=101), None, {D, 20}),
    "made just before it: not": (
        [(D, 1), (20, D)], g(p712=100, p20=99), None, {D}),
    "a lower number but no earlier time counts in": (
        [(D, 1), (20, D)], g(p712=(100, 5000), p20=(99, 5000)), None, {D, 20}),
    "an earlier time but a higher number counts in": (
        [(D, 1), (20, D)], g(p712=(100, 5000), p20=(101, 4000)), None, {D, 20}),
    "left behind by a runner that ended, under a newer runner with its number: still the daemon's": (
        [(D, 1), (20, D), (50, 20), (51, 50)], g(p712=100, p20=300, p50=200, p51=210), None, {D, 20, 50, 51}),
    "older than the daemon under that newer runner: not": (
        [(D, 1), (20, D), (50, 20), (51, 50)], g(p712=100, p20=300, p50=7, p51=8), None, {D, 20}),
    "newer than the daemon under a runner's number, whoever made it, counts in": (
        [(D, 1), (20, D), (60, 20)], g(p712=100, p20=300, p60=101), None, {D, 20, 60}),
    "a process without numbers counts in": (
        [(D, 1), (41, D), (42, D)], g(p712=100, p41=None), None, {D, 41, 42}),
    "a daemon without numbers keeps everything under it": (
        [(D, 1), (30, D)], g(p30=5), None, {D, 30}),
    "a number that changed hands while the list was taken counts in": (
        [(D, 1), (30, D)], g(p712=100, p30=5), g(p712=100, p30=180), {D, 30}),
    "the same number with another time is not the same process": (
        [(D, 1), (30, D)], g(p712=100, p30=5), g(p712=100, p30=(5, 5001)), {D, 30}),
    "a daemon whose number changed hands keeps everything under it": (
        [(D, 1), (30, D)], g(p712=100, p30=5), g(p712=200, p30=5), {D, 30}),
    "a process that ended before the second reading counts in": (
        [(D, 1), (30, D)], g(p712=100, p30=5), g(p712=100, p30=None), {D, 30}),
    "an unknown process under the daemon keeps its own newer children": (
        [(D, 1), (41, D), (43, 41)], g(p712=100, p41=None, p43=150), None, {D, 41, 43}),
    "numbers beyond 32 bits are compared whole": (
        [(D, 1), (20, D), (30, D)], g(p712=2**40, p20=2**40 + 1, p30=2**33), None, {D, 20}),
    "a ring of parents ends": (
        [(D, 21), (20, D), (21, 20)], g(p712=100, p20=150, p21=160), None, {D, 20, 21}),
    "the order of the list does not matter": (
        [(21, 20), (20, D), (31, 30), (30, D), (D, 1)], g(p712=100, p20=150, p21=160, p30=5, p31=6), None, {D, 20, 21}),
}
CASES = {n: (rows, b, b if a is None else a, want) for n, (rows, b, a, want) in CASES.items()}

# The whole look, through assess and Get-Inventory, on a scripted Windows: what each successive
# question answers. RUNNER is installed and covered; STRANGER is a program from elsewhere.
RUNNER, STRANGER = 20, 30
LIST = [(D, 900), (RUNNER, D), (STRANGER, D)]
ALONE = [(D, "127.0.0.1")]
OLD = g(p712=100, p20=150, p30=5)
LOOKS = {  # name -> (process lists, listeners, generations, admitted; a pair if Kaliv and the watchdog differ)
    "a stranger older than the daemon": ([LIST] * 2, [ALONE] * 3, [OLD] * 2, True),
    "nothing foreign: no second look": ([LIST[:2]], [ALONE], [], True),
    "a stranger newer than the daemon": ([LIST] * 2, [ALONE] * 3, [g(p712=100, p20=150, p30=170)] * 2, False),
    "a stranger without numbers": ([LIST] * 2, [ALONE] * 3, [g(p712=100, p20=150)] * 2, False),
    "a stranger that starts during the look": ([LIST, LIST + [(40, D)]], [ALONE] * 3, [OLD] * 2, False),
    "the port changes hands before the second list": ([LIST] * 2, [ALONE, [(77, "127.0.0.1")], ALONE], [OLD] * 2, False),
    "the port changes hands after it": ([LIST] * 2, [ALONE, ALONE, [(77, "127.0.0.1")]], [OLD] * 2, False),
    "the daemon begins to listen beyond loopback": ([LIST] * 2, [ALONE, ALONE, ALONE + [(D, "0.0.0.0")]], [OLD] * 2, False),
    "the port is lent to a runner for the second list only": (
        [LIST] * 2, [ALONE, [(RUNNER, "127.0.0.1")], ALONE], [OLD] * 2, False),
    # The stranger is gone from the second list. Kaliv knows the daemon by its attested creation
    # time; the watchdog, which is about to attest it, has only the numbers and keeps refusing.
    "a stranger that has left, under a daemon without numbers": (
        [LIST, LIST[:2]], [ALONE] * 3, [g(p20=150, p30=5)] * 2, (True, False)),
    "a stranger that has left": ([LIST, LIST[:2]], [ALONE] * 3, [OLD, g(p712=100, p20=150)], True),
    "the port is let go": ([LIST] * 2, [ALONE, ALONE, []], [OLD] * 2, False),
    "the daemon is another process under the same number": ([LIST] * 2, [ALONE] * 3, [OLD, g(p712=190, p20=150, p30=5)], False),
    "the daemon gives no numbers": ([LIST] * 2, [ALONE] * 3, [g(p20=150, p30=5)] * 2, False),
}


def answer(pid=D, number=100, made=9000, header=96, about=None, key=None, size=128) -> bytes:
    """PROCESS_TELEMETRY_ID_INFORMATION as Windows returns it."""
    key = (7 << 48) | number if key is None else key
    return struct.pack("<IIQQQQQQII", header, pid if about is None else about, key & (2**64 - 1), 1, made & (2**64 - 1), 3,
                       number & (2**64 - 1), 4, 1, 7).ljust(size, b"\x5a")


# name -> (the bytes, the length Windows returned, the expected (number, time) or None)
ANSWERS = {
    "a whole answer": (answer(), 128, (100, 9000)),
    "numbers beyond 32 bits": (answer(number=2**40 + 3, made=2**45 + 1), 128, (2**40 + 3, 2**45 + 1)),
    "only the fixed part, exactly": (answer(header=64, size=64), 64, (100, 9000)),
    "one byte short of the fixed part": (answer(), 63, None),
    "nothing returned": (answer(), 0, None),
    "a returned length beyond the buffer": (answer(), 129, None),
    "a header larger than the answer": (answer(header=200), 128, None),
    "a header smaller than the fixed part": (answer(header=48), 128, None),
    "about another process": (answer(about=D + 4), 128, None),
    "the start key carries another number": (answer(key=(7 << 48) | 101), 128, None),
    "no number": (answer(number=0), 128, None),
    "a number wider than the start key can carry": (answer(number=2**48 + 100, key=(7 << 48) | 100), 128, None),
    "a number with the sign bit": (answer(number=2**63 + 5), 128, None),
    "no time": (answer(made=0), 128, None),
    "a time with the sign bit": (answer(made=2**63 + 5), 128, None),
}

failed = 0


def check(ok: bool, label: str) -> None:
    global failed
    failed += not ok
    print(("  ok   " if ok else "  FAIL ") + label)


def python_family(rows, before, after) -> set[int]:
    return daemon_family([(p, parent, "x.exe") for p, parent in rows], D, known_generations(before, after))


def in_turn(answers):
    """The answers in order; the last one again if asked more often."""
    left = list(answers)
    return lambda: left.pop(0) if len(left) > 1 else left[0]


def python_look(lists, listeners, generations) -> bool:
    """assess itself. The daemon's creation time follows its generation, as Windows' does."""
    install = "/opt/ollama"
    images = {D: install + "/ollama.exe", RUNNER: install + "/runner.exe"}
    now = datetime(2026, 12, 25, tzinfo=timezone.utc)
    doc = json.dumps({"schema": SCHEMA, "locked": True, "state": "locked", "checked_at": "2026-12-25T00:00:00Z",
                      "endpoint": "http://127.0.0.1:11434", "daemon": {"pid": D, "created": 100, "path": images[D]},
                      "installation": {"dir": install, "fingerprint": "ab", "count": 2}, "covered": list(images.values())}).encode()
    tables, ports, asked = in_turn(lists), in_turn(listeners), {}

    def generation(p):
        asked[p] = asked.get(p, 0) + 1
        return generations[min(asked[p], len(generations)) - 1].get(p)

    def created(_p):  # asked again after the generations: then it is the later process's time
        if asked.get(D, 0) < 2:
            return 100
        return (generations[-1].get(D) or (100,))[0]

    return assess(doc, "http://127.0.0.1:11434", now, listeners=lambda port: ports(), created=created,
                  fingerprint=lambda d: ("ab", 2), processes=lambda: [(p, q, "x.exe") for p, q in tables()],
                  image=lambda p: images.get(p, "/elsewhere/stranger.exe"), generation=generation) is None


def function(name: str) -> str:
    head = r"^function " + re.escape(name) + r"\b"
    m = re.search(head + r"[^\n]*}$", SOURCE, re.M) or re.search(head + r".*?^}", SOURCE, re.S | re.M)
    if not m:
        raise SystemExit(f"FAIL: {name} is not in the script")
    return m.group(0)


def powershell() -> dict:
    reader = re.search(r"^public static long\[\] ReadGeneration\(.*?^}", SOURCE, re.S | re.M)
    if not reader:
        raise SystemExit("FAIL: ReadGeneration is not in the script")
    program = "\n".join([
        "$ErrorActionPreference = 'Stop'", "Set-StrictMode -Version Latest",
        "Add-Type -Namespace Kaliv -Name Read -MemberDefinition @'", reader.group(0), "'@",
        *map(function, ("Get-DaemonFamily", "Get-KnownGenerations", "Get-ListeningKey", "Get-Inventory", "Get-InventoryFrom", "Get-SecondLookProblems")),
        "function Table($pairs) { $h = @{}; foreach ($x in $pairs) { $h[[int]$x.pid] = $(if ($x.g) { ,[long[]]@($x.g) } else { $null }) }; $h }",
        # A scripted Windows for Get-Inventory: each question gets the next answer.
        "function Next($name) { $q = $script:turn[$name]; $n = $script:at[$name]; $script:at[$name] = $n + 1; $q[[Math]::Min($n, $q.Count - 1)] }",
        "function Get-CimInstance($class) { Next 'lists' }",
        "function Get-Listening { Next 'listeners' }",
        "function Get-Generations($procs) { Next 'generations' }", function("Get-InstalledExecutables"),
        "function Get-Generation([int]$id) { ,$script:last[$id] }",
        "function Get-LongPath([string]$path) { $path }",
        "function Find-ReparsePoint([string]$path) { $null }",
        "function Join-Path($a, $b) { 'C:\\Windows\\System32\\' + $b }",
        "function Get-ChildItem { [pscustomobject]@{ Name = 'ollama.exe'; FullName = 'C:\\Ollama\\ollama.exe' }; [pscustomobject]@{ Name = 'runner.exe'; FullName = 'C:\\Ollama\\runner.exe' } }",
        "$OllamaDir = 'C:\\Ollama'",
        "$exe = @{ 712 = 'C:\\Ollama\\ollama.exe'; 20 = 'C:\\Ollama\\runner.exe' }",
        "$in = Get-Content -Raw -LiteralPath $args[0] | ConvertFrom-Json",
        "$families = [ordered]@{}; $numbers = [ordered]@{}; $looks = [ordered]@{}",
        "foreach ($c in $in.cases) {",
        "  $procs = @($c.rows | ForEach-Object { [pscustomobject]@{ ProcessId = [uint32]$_.pid; ParentProcessId = [uint32]$_.ppid } })",
        "  $known = Get-KnownGenerations (Table $c.before) (Table $c.after)",
        "  $families[$c.name] = @((Get-DaemonFamily $procs @([int]$in.daemon) $known).Keys | Sort-Object)",
        "}",
        "foreach ($a in $in.answers) { $numbers[$a.name] = [Kaliv.Read]::ReadGeneration([Convert]::FromBase64String($a.data), $a.returned, [uint32]$in.daemon) }",
        "foreach ($l in $in.looks) {",
        "  $script:at = @{ lists = 0; listeners = 0; generations = 0 }",
        "  $lists = @(foreach ($t in $l.lists) { ,@($t.rows | ForEach-Object { [pscustomobject]@{ ProcessId = [uint32]$_.pid; ParentProcessId = [uint32]$_.ppid; Name = 'x.exe';",
        "    ExecutablePath = $(if ($exe.ContainsKey([int]$_.pid)) { $exe[[int]$_.pid] } else { 'C:\\Else\\stranger.exe' }) } }) })",
        "  $ports = @(foreach ($t in $l.listeners) { ,@($t.rows | ForEach-Object { [pscustomobject]@{ OwningProcess = [uint32]$_.pid; LocalAddress = $_.address } }) })",
        "  $gens = @(foreach ($t in $l.generations) { Table $t.rows })",
        "  $script:turn = @{ lists = $lists; listeners = $ports; generations = $gens }",
        "  $inv = Get-Inventory",
        "  if ($inv.second) { $script:last = Next 'generations' }",
        "  $late = @(Get-SecondLookProblems $inv $null)",
        "  $foreign = @($inv.paths.Values | Where-Object { -not $_.StartsWith('C:\\Ollama\\') })",
        "  $looks[$l.name] = ($foreign.Count -eq 0 -and @($inv.unknown).Count -eq 0 -and $late.Count -eq 0)",
        "}",
        "@{ families = $families; numbers = $numbers; looks = $looks } | ConvertTo-Json -Depth 5",
    ])
    table = lambda t: [{"pid": p, "g": pair} for p, pair in t.items()]
    data = {"daemon": D,
            "cases": [{"name": n, "rows": [{"pid": p, "ppid": q} for p, q in rows], "before": table(b), "after": table(a)}
                      for n, (rows, b, a, _want) in CASES.items()],
            "answers": [{"name": n, "data": base64.b64encode(raw).decode(), "returned": size}
                        for n, (raw, size, _want) in ANSWERS.items()],
            "looks": [{"name": n, "lists": [{"rows": [{"pid": p, "ppid": q} for p, q in t]} for t in lists],
                       "listeners": [{"rows": [{"pid": p, "address": a} for p, a in t]} for t in ports],
                       "generations": [{"rows": table(t)} for t in gens]}
                      for n, (lists, ports, gens, _want) in LOOKS.items()]}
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
    py, sh = read_generation(raw, size, D), ps["numbers"][name]
    sh = tuple(sh) if sh else None
    check(py == want and sh == want, f"Windows' answer: {name} (python {py}, powershell {sh})")

for name, (lists, ports, gens, want) in LOOKS.items():
    py, sh = python_look(lists, ports, gens), ps["looks"][name]
    check((py, sh) == (want if isinstance(want, tuple) else (want, want)), f"the whole look: {name} (admitted: python {py}, powershell {sh})")

code = code_of(SCRIPT)
check(code.count("$family = Get-DaemonFamily $procs $roots $generation") == 1 and code.count("ParentProcessId") == 1,
      "the script follows a parent's number in Get-DaemonFamily only, and the inventory uses it")
check("CreationDate" not in code, "no wall-clock time decides who is a child")
print("OK" if not failed else "NOT OK", len(CASES), "process lists and", len(ANSWERS), "answers and", len(LOOKS), "whole looks through both halves")
sys.exit(1 if failed else 0)
