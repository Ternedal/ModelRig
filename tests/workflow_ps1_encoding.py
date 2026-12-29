#!/usr/bin/env python3
"""Fail-closed gate: PowerShell files must be parseable on BOTH shells.

The 2.0.12 M2 campaign died before its first line: the owned-pairing wrapper
is UTF-8 with Danish text but had no BOM, so Windows PowerShell 5.1 read it
as ANSI and the parser broke on a mangled byte (#753). CI never parsed ps1
files at all. Two deterministic rules close the class:

1. Any .ps1 containing non-ASCII bytes MUST start with the UTF-8 BOM --
   that is the documented signal that makes 5.1 read UTF-8 instead of ANSI.
2. Every .ps1 must parse cleanly (pwsh AST parser), catching plain syntax
   errors the same way.

This gate also carries a small static contract for migration PowerShell that is
safety-critical but should not create another tests/*.py inventory entry.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BOM = b"\xef\xbb\xbf"

FAILED = 0


def check(ok: bool, message: str) -> None:
    global FAILED
    print(f"  {'PASS' if ok else 'FAIL'}: {message}")
    if not ok:
        FAILED = 1


# The parser, as one constant script. The path of the list comes in through the
# environment and is read literally: a path put into the script text would be
# read as a wildcard pattern where it holds brackets, and would end the string
# where it holds a quote. Any error stops the script. Every file that was
# parsed is named on a line of its own, so that what was parsed can be
# compared with what was asked for; an exit code alone cannot say that.
PARSER = (
    "$ErrorActionPreference = 'Stop'; "
    "$list = @(Get-Content -LiteralPath $env:PS1_GATE_LIST -ErrorAction Stop); "
    "if ($list.Count -eq 0) { throw 'the list of files is empty' }; "
    "$bad = 0; "
    "foreach ($p in $list) { $e = $null; "
    "[System.Management.Automation.Language.Parser]::ParseFile($p, [ref]$null, [ref]$e) > $null; "
    "if ($e) { $bad++; Write-Output ('ERROR|' + $p + '|' + $e[0].Message) } else { Write-Output ('PARSED|' + $p) } }; "
    "Write-Output ('DONE|' + $list.Count); "
    "if ($bad) { exit 1 }; exit 0"
)


def run_parser(files: list[Path], scratch: Path, *, listing: Path | None = None) -> tuple[int, str] | None:
    """Parse ``files`` with pwsh. None when pwsh is not there; otherwise its exit code and output."""
    if listing is None:
        listing = scratch / "ps1-gate-files.txt"
        listing.write_text("\n".join(str(p) for p in files), encoding="utf-8")
    try:
        proc = subprocess.run(["pwsh", "-NoProfile", "-NonInteractive", "-Command", PARSER],
                              capture_output=True, text=True, env={**os.environ, "PS1_GATE_LIST": str(listing)})
    except FileNotFoundError:
        return None
    return proc.returncode, proc.stdout


def judge_parse(files: list[Path], returncode: int, stdout: str) -> list[str]:
    """What is wrong with a parser run; nothing when each of ``files`` was parsed cleanly, once.

    A run that parsed nothing is not clean, whatever its exit code says: the
    parser must name every file it was asked for, name no other, and say how
    many it went through.
    """
    problems: list[str] = []
    parsed: list[str] = []
    done: list[str] = []
    for line in stdout.splitlines():
        kind, _, rest = line.partition("|")
        if kind == "PARSED":
            parsed.append(rest)
        elif kind == "ERROR":
            path, _, message = rest.partition("|")
            parsed.append(path)
            problems.append(f"parse: {path}: {message[:100]}")
        elif kind == "DONE":
            done.append(rest)
    expected = [str(p) for p in files]
    if not expected:
        problems.append("no file was asked for")
    if returncode != 0 and not problems:
        problems.append(f"the parser ended with exit {returncode}")
    if done != [str(len(expected))]:
        problems.append(f"the parser did not say that it went through {len(expected)} files (it said {done})")
    missing = [path for path in expected if path not in parsed]
    if missing:
        problems.append(f"{len(missing)} of {len(expected)} files were not parsed, first {missing[0]}")
    extra = [path for path in parsed if path not in expected]
    if extra:
        problems.append(f"the parser named a file it was not asked for: {extra[0]}")
    if len(parsed) != len(set(parsed)):
        problems.append("the parser named a file twice")
    return problems


def files_parse(files: list[Path], *, runner=run_parser, report=print) -> bool | None:
    """True when pwsh parsed every one of ``files`` cleanly, False when not, None when there is no pwsh."""
    with tempfile.TemporaryDirectory(prefix="ps1-gate-") as scratch:
        result = runner(files, Path(scratch))
    if result is None:
        return None
    problems = judge_parse(files, *result)
    for problem in problems:
        report(f"  FAIL: {problem}")
    return not problems


def self_test_judge() -> None:
    """The verdict on a parser run, without pwsh: nothing parsed is never green."""
    files = [Path("/r/a.ps1"), Path("/r/b.ps1")]
    clean = "PARSED|/r/a.ps1\nPARSED|/r/b.ps1\nDONE|2\n"
    check(judge_parse(files, 0, clean) == [], "self-test: every file named, the count said, exit 0 -> clean")
    for label, code, out in (
        ("the list could not be read: no output, exit 0", 0, ""),
        ("the list could not be read: no output, exit 1", 1, ""),
        ("only the count, no file named", 0, "DONE|2\n"),
        ("one file not parsed", 0, "PARSED|/r/a.ps1\nDONE|2\n"),
        ("one file not parsed, the count adjusted", 0, "PARSED|/r/a.ps1\nDONE|1\n"),
        ("no count said", 0, "PARSED|/r/a.ps1\nPARSED|/r/b.ps1\n"),
        ("a count of nothing", 0, "PARSED|/r/a.ps1\nPARSED|/r/b.ps1\nDONE|0\n"),
        ("the count said twice", 0, clean + "DONE|2\n"),
        ("another file named", 0, "PARSED|/r/a.ps1\nPARSED|/r/c.ps1\nDONE|2\n"),
        ("a file more than asked for", 0, clean.replace("DONE|2", "PARSED|/r/c.ps1\nDONE|2")),
        ("a file named twice", 0, "PARSED|/r/a.ps1\nPARSED|/r/a.ps1\nPARSED|/r/b.ps1\nDONE|2\n"),
        ("a parse error", 1, "PARSED|/r/a.ps1\nERROR|/r/b.ps1|Missing closing brace\nDONE|2\n"),
        ("a parse error and exit 0", 0, "PARSED|/r/a.ps1\nERROR|/r/b.ps1|Missing closing brace\nDONE|2\n"),
        ("everything named, but exit 1", 1, clean),
    ):
        check(judge_parse(files, code, out) != [], f"self-test: {label} -> not clean")
    check(judge_parse([], 0, "DONE|0\n") != [], "self-test: nothing asked for -> not clean")
    said: list[str] = []
    check(files_parse(files, runner=lambda asked, scratch: (0, clean), report=said.append) is True and said == []
          and files_parse(files, runner=lambda asked, scratch: (0, ""), report=said.append) is False and len(said) == 2
          and files_parse(files, runner=lambda asked, scratch: None, report=said.append) is None,
          "self-test: the gate's answer is the verdict on the run: clean, not clean with the reasons, or no pwsh")
    check("Get-Content -LiteralPath $env:PS1_GATE_LIST -ErrorAction Stop" in PARSER and PARSER.startswith("$ErrorActionPreference = 'Stop'; ")
          and PARSER.count("Get-Content") == 1 and "\n" not in PARSER and '"' not in PARSER,
          "self-test: the list is read by its literal path from the environment, any error stops the parser, and the script is one line without double quotes")


def self_test_parser(files: list[Path]) -> None:
    """The parser itself, with a real pwsh: awkward paths, a list that is not there, a file that does not parse."""
    with tempfile.TemporaryDirectory(prefix="ps1-gate-[rig]'s $x ") as awkward:
        scratch = Path(awkward)
        check("[" in scratch.name and "'" in scratch.name, "parser self-test: the scratch directory has brackets, a quote and a dollar sign in its name")
        result = run_parser(files, scratch)
        check(result is not None and judge_parse(files, *result) == [], "parser self-test: a list under such a path is read, and every file is parsed")
        result = run_parser(files, scratch, listing=scratch / "no-such-list.txt")
        check(result is not None and result[0] != 0 and "PARSED|" not in result[1] and judge_parse(files, *result) != [], "parser self-test: a list that is not there ends the parser, and nothing counts as parsed")
        empty = scratch / "empty-list.txt"
        empty.write_text("", encoding="utf-8")
        result = run_parser(files, scratch, listing=empty)
        check(result is not None and result[0] != 0 and judge_parse(files, *result) != [], "parser self-test: an empty list ends the parser")
        broken = scratch / "broken [1].ps1"
        broken.write_text("function {\n", encoding="utf-8")
        result = run_parser([files[0], broken], scratch)
        check(result is not None and result[0] != 0 and f"ERROR|{broken}|" in result[1] and f"PARSED|{files[0]}" in result[1]
              and judge_parse([files[0], broken], *result) != [], "parser self-test: a file that does not parse is named, beside one that does")
        result = run_parser([files[0], scratch / "gone.ps1"], scratch)
        check(result is not None and result[0] != 0 and judge_parse([files[0], scratch / "gone.ps1"], *result) != [], "parser self-test: a listed file that does not exist is not parsed and not clean")


def main() -> int:
    self_test_judge()
    files = sorted(ROOT.glob("scripts/*.ps1")) + sorted(ROOT.glob("*.ps1"))
    if not files:
        print("FAIL: no ps1 files found -- the discovery is broken, not the repo")
        return 1

    # Self-test: a BOM-less non-ASCII payload must be flagged.
    probe = "# kør\n".encode("utf-8")
    check(not probe.startswith(BOM) and any(b > 0x7F for b in probe),
          "self-test: a BOM-less non-ASCII payload is detectable")

    for path in files:
        raw = path.read_bytes()
        rel = path.relative_to(ROOT).as_posix()
        if any(b > 0x7F for b in raw):
            check(raw.startswith(BOM), f"{rel}: non-ASCII content carries the UTF-8 BOM (5.1 reads ANSI without it)")

    # The list of files for the parser is scratch: it holds this machine's
    # absolute paths. It used to be written into the repository, at a path that
    # had been committed, so every run of this gate left the checkout dirty and
    # the file came back in landings with a sandbox's paths in it.
    parsed = files_parse(files)
    if parsed is None:
        # Fail closed, and say why: without pwsh nothing was parsed.
        print("  FAIL: pwsh is not installed here; no ps1 file was parsed")
        return 1
    check(parsed, f"all {len(files)} ps1 files parse cleanly (pwsh AST), each named by the parser")
    self_test_parser(files)

    # BodyRig private assets must remain evidence-only. The parity operator hashes
    # the installed/runtime copies rather than trusting stale source paths, and it
    # must rehash the live SiTH model before accepting the setup report evidence.
    bodyrig_inventory = ROOT / "scripts" / "bodyrig-private-input-inventory.ps1"
    check(bodyrig_inventory.is_file(), "BodyRig migration: private-input inventory operator exists")
    if bodyrig_inventory.is_file():
        text = bodyrig_inventory.read_text(encoding="utf-8-sig")
        check(
            '"bodyrig-private-input-inventory/v1"' in text,
            "BodyRig migration: evidence schema is explicit",
        )
        check(
            "payload_bytes_included = $false" in text
            and "Licensed/private BodyRig model bytes are not included" in text,
            "BodyRig migration: inventory cannot claim or carry private payload bytes",
        )
        check(
            '"-m", "bodyrig.wsl_tree_digest"' in text
            and '"$sithRepo/data/body_models/smplx"' in text,
            "BodyRig migration: installed SMPL-X runtime tree is byte-bound",
        )
        check(
            '"-m", "bodyrig.sith_model"' in text
            and "Live SiTH diffusion model digest no longer matches" in text,
            "BodyRig migration: live diffusion bytes are rehashed and setup-report drift fails closed",
        )
        check(
            "Get-FileHash -LiteralPath $smplPath -Algorithm SHA256" in text
            and "Assert-AssetParity" in text
            and 'Name "SMPL-X" -Tree' in text
            and 'Name "SiTH diffusion model" -Tree' in text,
            "BodyRig migration: SMPL, SMPL-X and diffusion parity are all enforced",
        )

    print(f"ps1 encoding gate: {'GREEN' if not FAILED else 'DRIFT DETECTED'} across {len(files)} files")
    return FAILED


if __name__ == "__main__":
    sys.exit(main())
