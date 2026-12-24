"""One rule for "the daemon's descendants" in both halves of the Ollama egress lock.

Get-DaemonFamily (scripts/ollama-egress-lock.ps1, the watchdog) and daemon_family
(worker/app/ollama_egress_lock.py, Kaliv's admission) must agree: if they differ, one half
attests what the other refuses. The same process lists run through the real function of each.

The fault this pins (CI job 159722480231, 24/12): the daemon had been given the number of a
parent that had ended, and lsass.exe, svchost.exe and about 40 others counted as its children.

Run: python3 tests/workflow_ollama_egress_family.py   (needs pwsh)
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "worker"))
from app.ollama_egress_lock import daemon_family  # noqa: E402

SCRIPT = ROOT / "scripts" / "ollama-egress-lock.ps1"
D = 712  # the daemon
IN, OUT = "C:\\Ollama\\lib\\runner.exe", "C:\\Windows\\System32\\x.exe"

# name -> (rows (pid, ppid, created in seconds or None, path or None), the expected family)
CASES = {
    "a runner, and its own child": (
        [(D, 1, 100, IN), (20, D, 150, IN), (21, 20, 160, OUT)], {D, 20, 21}),
    "the reused number: older processes and their whole trees are not its children": (
        [(D, 900, 100, IN), (30, D, 5, OUT), (31, 30, 6, OUT), (32, 31, 500, OUT), (20, D, 150, IN)], {D, 20}),
    "created in the same instant is a child": (
        [(D, 1, 100, IN), (20, D, 100, OUT)], {D, 20}),
    "a foreign newer child is still a child (it must be refused, not overlooked)": (
        [(D, 1, 100, IN), (40, D, 101, OUT)], {D, 40}),
    "an unknown creation time counts as a child": (
        [(D, 1, 100, IN), (41, D, None, OUT), (42, D, None, None)], {D, 41, 42}),
    "an unknown creation time on the parent keeps its children": (
        [(D, 1, 100, IN), (41, D, None, OUT), (43, 41, 5, OUT)], {D, 41, 43}),
    "the clock was set back: a runner from the installation is still a child, with its own": (
        [(D, 1, 100, IN), (20, D, 40, IN), (21, 20, 41, OUT)], {D, 20, 21}),
    "older, and its path cannot be read: not a child": (
        [(D, 1, 100, IN), (44, D, 5, None)], {D}),
    "a number reused further down the tree": (
        [(D, 1, 100, IN), (20, D, 150, IN), (50, 20, 7, OUT), (51, 50, 8, OUT)], {D, 20}),
    "a folder whose name only begins like the installation's is outside it": (
        [(D, 1, 100, IN), (45, D, 5, "C:\\Ollama-old\\a.exe")], {D}),
    "the installation is recognised in any case": (
        [(D, 1, 100, IN), (20, D, 5, "c:\\OLLAMA\\lib\\runner.exe")], {D, 20}),
    "a ring of parents ends": (
        [(D, 21, 100, IN), (20, D, 150, IN), (21, 20, 160, IN)], {D, 20, 21}),
    "the order of the list does not matter": (
        [(21, 20, 160, OUT), (20, D, 150, IN), (31, 30, 6, OUT), (30, D, 5, OUT), (D, 1, 100, IN)], {D, 20, 21}),
}

failed = 0


def check(ok: bool, label: str) -> None:
    global failed
    failed += not ok
    print(("  ok   " if ok else "  FAIL ") + label)


def python_family(rows) -> set[int]:
    paths = {p: path for p, _parent, _made, path in rows}
    table = [(p, parent, "x.exe", made) for p, parent, made, _path in rows]
    born = next(made for p, _parent, made, _path in rows if p == D)
    return daemon_family(table, D, born, lambda p: (paths.get(p) or "").lower().startswith("c:\\ollama\\"))


def powershell_families() -> dict[str, set[int]]:
    source = SCRIPT.read_text(encoding="utf-8")
    m = re.search(r"^function Get-DaemonFamily\b.*?^}", source, re.S | re.M)
    if not m:
        raise SystemExit("FAIL: Get-DaemonFamily is not in the script")
    program = "\n".join([
        "$ErrorActionPreference = 'Stop'", "Set-StrictMode -Version Latest",
        "function Get-LongPath([string]$path) { $path }",  # the real one asks Windows
        m.group(0),
        "$cases = Get-Content -Raw -LiteralPath $args[0] | ConvertFrom-Json",
        "$out = [ordered]@{}",
        "foreach ($c in $cases) {",
        "  $procs = @($c.rows | ForEach-Object { [pscustomobject]@{ ProcessId = [uint32]$_.pid; ParentProcessId = [uint32]$_.ppid;",
        "    CreationDate = $(if ($null -ne $_.created) { [datetime]::SpecifyKind([datetime]'2026-12-24', 'Local').AddSeconds($_.created) } else { $null });",
        "    ExecutablePath = $_.path } })",
        "  $out[$c.name] = @((Get-DaemonFamily $procs @([int]$c.daemon) 'C:\\Ollama\\').Keys | Sort-Object)",
        "}",
        "$out | ConvertTo-Json -Depth 4",
    ])
    data = [{"name": n, "daemon": D, "rows": [
        {"pid": p, "ppid": parent, "created": made, "path": path} for p, parent, made, path in rows]}
        for n, (rows, _want) in CASES.items()]
    with tempfile.TemporaryDirectory() as d:
        (Path(d) / "run.ps1").write_text(program, encoding="utf-8-sig")
        (Path(d) / "cases.json").write_text(json.dumps(data), encoding="utf-8")
        run = subprocess.run([shell, "-NoProfile", "-NonInteractive", "-File", str(Path(d) / "run.ps1"), str(Path(d) / "cases.json")],
                             capture_output=True, text=True, timeout=120)
    if run.returncode != 0:
        raise SystemExit(f"FAIL: pwsh exit {run.returncode}: {run.stderr[-800:]}")
    return {n: {ids} if isinstance(ids, int) else set(ids) for n, ids in json.loads(run.stdout).items()}


shell = shutil.which("pwsh") or shutil.which("powershell")
if not shell:
    raise SystemExit("FAIL: pwsh is needed; without it only one half of the rule would be tested")
ps = powershell_families()
for name, (rows, want) in CASES.items():
    py = python_family(rows)
    check(py == want and ps[name] == want, f"{name} (python {sorted(py)}, powershell {sorted(ps[name])})")

source = SCRIPT.read_text(encoding="utf-8")
inventory = re.search(r"^function Get-Inventory\b.*?^}", source, re.S | re.M).group(0)
check("$family = Get-DaemonFamily $procs $roots" in inventory and "ParentProcessId" not in inventory,
      "Get-Inventory follows parents only through Get-DaemonFamily")
check(source.count("ParentProcessId") == 2, "and nothing else in the script follows a parent's number")
print("OK" if not failed else "NOT OK", len(CASES), "process lists through both halves")
sys.exit(1 if failed else 0)
