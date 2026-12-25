"""The second look of the Ollama egress lock ends with its own check, in both halves.

A refusal may be lifted by a second look at the processes (workflow_ollama_egress_family.py).
Then everything the answer rests on must still hold when the answer is given. This drives the real
Get-Status (the watchdog's attestation) and the real assess (Kaliv's admission) through a scripted
Windows that logs every question in order, and lets one thing change just before question number k,
for EVERY k from the start of the second look to the last question that could show it. None of
them may be admitted. Moving the last check up, before anything it covers, fails here.
It also drives the real Invoke-Apply: rules are replaced only if that last check holds.

Run: python3 tests/workflow_ollama_egress_second_look.py   (needs pwsh)
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "worker"))
from app.ollama_egress_lock import SCHEMA, assess  # noqa: E402

SOURCE = (ROOT / "scripts" / "ollama-egress-lock.ps1").read_text(encoding="utf-8")
D, RUNNER, STRANGER, NEW = 712, 20, 30, 40
# What changes -> the questions that can show it (the last of them must be asked late enough).
CHANGES = {
    "the port changes hands": {"listen"},
    "the port is opened beyond loopback": {"listen"},
    "the port is let go": {"listen"},
    "the daemon is replaced under its own number": {"created", f"generation {D}"},
    "a program is added to the installation": {"files", "fingerprint"},
    "a foreign child starts": {"list"},
}
NEVER = 10 ** 6
failed = 0


def check(ok: bool, label: str) -> None:
    global failed
    failed += not ok
    print(("  ok   " if ok else "  FAIL ") + label)


def python_run(change: str | None, k: int) -> tuple[bool, list[str]]:
    log: list[str] = []

    def ask(what: str, *shows: str) -> bool:
        """Logs one question; True if the change is there and is of the kind this question shows."""
        log.append(what)
        return len(log) >= k and change in shows

    names = list(CHANGES)
    now = datetime(2026, 12, 25, tzinfo=timezone.utc)
    images = {D: "/opt/ollama/ollama.exe", RUNNER: "/opt/ollama/runner.exe"}
    doc = json.dumps({"schema": SCHEMA, "locked": True, "state": "locked", "checked_at": "2026-12-25T00:00:00Z",
                      "endpoint": "http://127.0.0.1:11434", "daemon": {"pid": D, "created": 100, "path": images[D]},
                      "installation": {"dir": "/opt/ollama", "fingerprint": "ab", "count": 2}, "covered": list(images.values())}).encode()

    def listeners(_port):
        log.append("listen")
        if len(log) < k:
            return [(D, "127.0.0.1")]
        return {names[0]: [(77, "127.0.0.1")], names[1]: [(D, "127.0.0.1"), (D, "0.0.0.0")], names[2]: []}.get(change, [(D, "127.0.0.1")])

    def processes():
        extra = [(NEW, D, "new.exe")] if ask("list", names[5]) else []
        return [(D, 900, "ollama.exe"), (RUNNER, D, "runner.exe"), (STRANGER, D, "stranger.exe")] + extra

    def generation(p):
        replaced = ask(f"generation {p}", names[3])
        n = {D: 190 if replaced else 100, RUNNER: 150, STRANGER: 5, NEW: 180}[p]
        return (n, n * 1000)

    reason = assess(doc, "http://127.0.0.1:11434", now, listeners=listeners, processes=processes, generation=generation,
                    created=lambda _p: 190 if ask("created", names[3]) else 100,
                    fingerprint=lambda _d: ("cd", 3) if ask("fingerprint", names[4]) else ("ab", 2),
                    image=lambda p: ask("image") or images.get(p, "/elsewhere/stranger.exe"))
    return reason is None, log


WORLD = r"""
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
$OllamaDir = 'C:\Ollama'; $script:Port = 11434; $Group = 'g'; $RulePrefix = 'r-'
function Ask([string]$what, [string]$shows) {
    $script:log.Add($what)
    $script:log.Count -ge $script:k -and $script:change -eq $shows
}
function Get-Listening {
    $script:log.Add('listen')
    $me = [pscustomobject]@{ OwningProcess = 712; LocalAddress = '127.0.0.1' }
    if ($script:log.Count -lt $script:k) { return $me }
    switch ($script:change) {
        'the port changes hands' { [pscustomobject]@{ OwningProcess = 77; LocalAddress = '127.0.0.1' } }
        'the port is opened beyond loopback' { $me; [pscustomobject]@{ OwningProcess = 712; LocalAddress = '0.0.0.0' } }
        'the port is let go' { }
        default { $me }
    }
}
function Row($id, $parent, $name, $path) { [pscustomobject]@{ ProcessId = $id; ParentProcessId = $parent; Name = $name; ExecutablePath = $path } }
function Get-CimInstance($class) {
    $new = Ask 'list' 'a foreign child starts'
    Row 712 900 'ollama.exe' 'C:\Ollama\ollama.exe'; Row 20 712 'runner.exe' 'C:\Ollama\runner.exe'; Row 30 712 'stranger.exe' 'C:\Else\stranger.exe'
    if ($new) { Row 40 712 'new.exe' 'C:\Else\new.exe' }
}
function Get-Generation([int]$id) {
    $n = @{ 712 = 100; 20 = 150; 30 = 5; 40 = 180 }[$id]
    if ((Ask "generation $id" 'the daemon is replaced under its own number') -and $id -eq 712) { $n = 190 }
    if (-not $n) { return $null }
    , [long[]]@($n, ($n * 1000))
}
function Get-ProcessCreated($id) { if (Ask 'created' 'the daemon is replaced under its own number') { 190 } else { 100 } }
function Get-ChildItem {
    [pscustomobject]@{ Name = 'ollama.exe'; FullName = 'C:\Ollama\ollama.exe' }; [pscustomobject]@{ Name = 'runner.exe'; FullName = 'C:\Ollama\runner.exe' }
    if (Ask 'files' 'a program is added to the installation') { [pscustomobject]@{ Name = 'added.exe'; FullName = 'C:\Ollama\added.exe' } }
}
function Get-InstallationFingerprint($d) { if (Ask 'fingerprint' 'a program is added to the installation') { 'cd' } else { 'ab' } }
function Get-LongPath([string]$path) { $path }
function Find-ReparsePoint([string]$path) { $null }
function Join-Path($a, $b) { "$a\$b" }
function Test-Path { $true }
function Get-RuleGap($rule) { $null }
$FailAfterRules = 0; $NonLoopback = @()
function Get-InstallDirProblem { $null }
function Get-NetFirewallRule { process { @($script:rules) } }
function New-NetFirewallRule($Name, $Program) { $script:log.Add('rule'); $script:rules += [pscustomobject]@{ Name = $Name; File = $Program } }
function Remove-NetFirewallRule($Name) { $script:log.Add('remove'); $script:rules = @($script:rules | Where-Object { $_.Name -ne $Name }) }
function Get-NetFirewallApplicationFilter { process { [pscustomobject]@{ Program = $_.File } } }
function Get-NetFirewallProfile { [pscustomobject]@{ Name = 'Public'; Enabled = 'True'; AllowLocalFirewallRules = 'NotConfigured' } }
function Get-NetFirewallSecurityFilter { }
function Get-Service { [pscustomobject]@{ Status = 'Running' } }
"""
REAL = ("Get-DaemonFamily", "Get-KnownGenerations", "Get-Generations", "Get-InstalledExecutables", "Get-ListeningKey",
        "Get-Inventory", "Get-SecondLookProblems", "Get-InventoryFrom", "Get-RuntimeProblems", "Get-Status", "Invoke-Apply")
RUN = r"""
$out = @(foreach ($r in (Get-Content -Raw -LiteralPath $args[0] | ConvertFrom-Json)) {
    $script:log = [System.Collections.Generic.List[string]]::new(); $script:k = $r.k; $script:change = "$($r.change)"
    $script:rules = @('ollama.exe', 'runner.exe' | ForEach-Object { [pscustomobject]@{ Name = "r-old-$_"; File = "C:\Ollama\$_" } })
    if ($r.apply) { $s = (Invoke-Apply).result } else { $s = Get-Status -InstallationOnly:$r.offline }
    @{ ok = [bool]$s.ok; locked = [bool]$s.installation_locked; rules = @($script:rules | ForEach-Object { $_.Name }); created = $(if ($s.daemon) { $s.daemon.created }); log = @($script:log); problems = @($s.runtime_problems) }
})
ConvertTo-Json -InputObject $out -Depth 5 -Compress
"""


def powershell_runs(runs: list[dict]) -> list[dict]:
    parts = [WORLD]
    for name in REAL:
        head = r"^function " + re.escape(name) + r"\b"
        m = re.search(head + r"[^\n]*}$", SOURCE, re.M) or re.search(head + r".*?^}", SOURCE, re.S | re.M)
        if not m:
            raise SystemExit(f"FAIL: {name} is not in the script")
        parts.append(m.group(0))
    with tempfile.TemporaryDirectory() as d:
        (Path(d) / "run.ps1").write_text("\n".join(parts + [RUN]), encoding="utf-8-sig")
        (Path(d) / "in.json").write_text(json.dumps(runs), encoding="utf-8")
        done = subprocess.run([shell, "-NoProfile", "-NonInteractive", "-File", str(Path(d) / "run.ps1"), str(Path(d) / "in.json")],
                              capture_output=True, text=True, timeout=300)
    if done.returncode != 0:
        raise SystemExit(f"FAIL: pwsh exit {done.returncode}: {done.stderr[-900:]}")
    return json.loads(done.stdout)


def last(log: list[str], shows: set[str]) -> int:
    return max((n for n, what in enumerate(log, 1) if what in shows), default=0)


def sweep(half: str, calm: list[str], runs) -> None:
    """[calm] is the log when nothing changes; runs(change, k, before) -> wrongly admitted. [before]:
    the change is there already at the first question of the second look."""
    start = next(n for n, what in enumerate(calm, 1) if what.startswith("generation"))
    total = 0
    for change, shows in CHANGES.items():
        end = last(calm, shows)
        let_in = [k for k in range(start, end + 1) if runs(change, k, k == start)]
        total += end - start + 1
        check(end > start and not let_in, f"{half}: {change}, at each of {end - start + 1} moments -> refused (admitted at {let_in})")
    print(f"         {half}: {total} moments, {len(calm)} questions")


shell = shutil.which("pwsh") or shutil.which("powershell")
if not shell:
    raise SystemExit("FAIL: pwsh is needed; without it only one half would be tested")

ok, calm = python_run(None, NEVER)
check(ok, "Kaliv: a stranger older than the daemon, and nothing changes -> admitted")
evidence = last(calm, {"list", "image"})
check(all(last(calm, {q}) > evidence for q in ("listen", "created", "fingerprint")),
      "Kaliv: the port, the daemon and the installation are asked again after the last process and image")
sweep("Kaliv", calm, lambda change, k, _before: python_run(change, k)[0])

def ask(offline: bool = False, apply: bool = False, change: str = "", k: int = NEVER) -> dict:
    return {"k": k, "change": change, "offline": offline, "apply": apply}


first = powershell_runs([ask(), ask(offline=True), ask(apply=True)])
check(first[0]["ok"], f"watchdog: the same -> locked ({first[0]['problems']})")
for mode, answer in zip(("", ", installation only"), first[:2]):
    check(answer["ok"] and answer["locked"], f"watchdog{mode}: ok and installation_locked")
    calm = answer["log"]
    read = [n for n, what in enumerate(calm, 1) if what == "created"]
    evidence = max(last(calm, {"list", "fingerprint"}), read[0] if read else 0)
    check(all(last(calm, {q}) > evidence for q in ("files", "listen", f"generation {D}")),
          f"watchdog{mode}: the installation, the port and the daemon are asked again after everything the answer is made of")
REPLACED = "the daemon is replaced under its own number"
for mode, offline, answer in (("watchdog", False, first[0]), ("watchdog, installation only", True, first[1])):
    calm = answer["log"]
    plan = [ask(offline, change=change, k=k) for change in CHANGES for k in range(1, len(calm) + 1)]
    results = {(r["change"], r["k"]): a for r, a in zip(plan, powershell_runs(plan))}

    def wrong(change: str, k: int, before: bool) -> bool:
        got = results[(change, k)]
        # A daemon replaced before the second look read anything is simply the daemon: all evidence
        # is about the new one. That may be attested, but only as the new one, never with the old time.
        new_daemon = before and change == REPLACED and got["created"] in ((None,) if offline else (190,))
        return (got["ok"] or got["locked"]) and not new_daemon

    sweep(mode, calm, wrong)

# Replacing the rules. The new rules are looked at after they are made; from the moment that look
# has its new list, listeners and numbers, a change must leave the old rules in place. Before that,
# a change of port or daemon means that the first look stands, which every program is covered in.
calm = first[2]["log"]
check(first[2]["ok"] and len(first[2]["rules"]) == 2 and not any("old" in r for r in first[2]["rules"]),
      f"rules: nothing changes -> the old ones are replaced ({first[2]['rules']})")
made, retired = last(calm, {"rule"}), calm.index("remove") + 1


def nth(what: str, n: int) -> int:
    return [i for i, q in enumerate(calm, 1) if q == what and made < i < retired][n]


number = f"generation {D}"
SPANS = {"the port changes hands": (nth("listen", 1), nth("listen", -1)),
         "the port is opened beyond loopback": (nth("listen", 1), nth("listen", -1)),
         "the port is let go": (nth("listen", 1), nth("listen", -1)),
         REPLACED: (nth(number, 1), nth(number, -1)),
         # also one that comes while the rules are being made: they do not cover it
         "a program is added to the installation": (max(i for i, q in enumerate(calm, 1) if q == "files" and i < made), nth("files", -1))}
plan = [ask(apply=True, change=change, k=k) for change, (a, b) in SPANS.items() for k in range(a + 1, b + 1)]
answers = powershell_runs(plan)
for change, (a, b) in SPANS.items():
    mine = [(r["k"], x) for r, x in zip(plan, answers) if r["change"] == change]
    lost = [k for k, x in mine if x["ok"] or sum("old" in r for r in x["rules"]) != 2 or len(x["rules"]) != 4]
    check(b > a and not lost, f"rules: {change}, at each of {len(mine)} moments -> old and new both kept (lost at {lost})")
# A program from outside the installation gets no rule and does not hold the replacement back.
moments = range(made + 1, retired)
answers = powershell_runs([ask(apply=True, change="a foreign child starts", k=k) for k in moments])
check(all(len(x["rules"]) == 2 and not any("old" in r for r in x["rules"]) for x in answers),
      f"rules: a foreign child starts, at each of {len(moments)} moments -> replaced all the same")
print("OK" if not failed else "NOT OK")
sys.exit(1 if failed else 0)
