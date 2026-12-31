#!/usr/bin/env python3
"""ADR-SYS-005 (draft) contract tests 1 and 2: the Stage B chain fingerprint.

These tests pin the fingerprint's properties on a throwaway Git repository
built here, so they hold on any checkout and any platform:

1. A one-byte change under every line of the input list moves the
   fingerprint, as do an added, deleted, renamed or re-moded input. A change
   outside the list does not, and neither does a dirty working tree.
2. The list is read from the commit, is root-anchored, and is rejected when
   it is empty, points outside the repository, matches nothing, or leaves out
   the machinery that interprets it.
3. ``materialize`` writes exactly the listed files, byte for byte, into an
   empty directory and refuses anything else.
4. The repository's own list is valid, is pinned verbatim here, and covers the
   five contracts the dispatcher starts as the admission slice's chain part.

Run: python3 tests/workflow_stage_b_chain_fingerprint.py
"""
from __future__ import annotations

import io
import os
import re
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.dont_write_bytecode = True
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "tests"))
import stage_b_chain as chain  # noqa: E402
from support.source_code import code_of  # noqa: E402

passed = failed = 0


def check(ok: bool, label: str) -> None:
    global passed, failed
    if ok:
        passed += 1
    else:
        failed += 1
        print(f"FAIL: {label}")


def git(repo: Path, *args: str) -> str:
    proc = subprocess.run(["git", *args], cwd=str(repo), capture_output=True, text=True, check=True)
    return proc.stdout.strip()


def commit_all(repo: Path, message: str) -> str:
    git(repo, "add", "-A")
    git(repo, "-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-q", "-m", message)
    return git(repo, "rev-parse", "HEAD")


def write(repo: Path, relative: str, text: str) -> None:
    path = repo / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


FIXTURE_LIST = """# fixture
devcontrol/**
docs/devcontrol/**
tests/support/rsi_*
tests/support/source_code.py
notes.txt
stage_b_chain_inputs.txt
scripts/stage_b_chain.py
scripts/stage_b_authority.py
scripts/release_fingerprint.py
.github/workflows/_stage_b_slices.yml
.github/workflows/exact-head-qualification.yml
"""

# One tracked file under every line of the fixture list.
SAMPLE_PER_GLOB = {
    "devcontrol/**": "devcontrol/src/pkg/deep/authority.py",
    "docs/devcontrol/**": "docs/devcontrol/ADR-DC-001.md",
    "tests/support/rsi_*": "tests/support/rsi_contract.py",
    "tests/support/source_code.py": "tests/support/source_code.py",
    "notes.txt": "notes.txt",
    "stage_b_chain_inputs.txt": "stage_b_chain_inputs.txt",
    "scripts/stage_b_chain.py": "scripts/stage_b_chain.py",
    "scripts/stage_b_authority.py": "scripts/stage_b_authority.py",
    "scripts/release_fingerprint.py": "scripts/release_fingerprint.py",
    ".github/workflows/_stage_b_slices.yml": ".github/workflows/_stage_b_slices.yml",
    ".github/workflows/exact-head-qualification.yml": ".github/workflows/exact-head-qualification.yml",
}

OUTSIDE = (
    "android/app/src/main/App.kt",
    "worker/app/main.py",
    "tests/support/other_helper.py",
    "tests/support/deeper/rsi_nested.py",
    "docs/README.md",
    "sub/notes.txt",
    "HANDOFF.md",
)


def build(repo: Path) -> str:
    git(repo, "init", "-q", "-b", "main")
    write(repo, "stage_b_chain_inputs.txt", FIXTURE_LIST)
    for relative in SAMPLE_PER_GLOB.values():
        if relative != "stage_b_chain_inputs.txt":
            write(repo, relative, f"content of {relative}\n")
    for relative in OUTSIDE:
        write(repo, relative, f"content of {relative}\n")
    return commit_all(repo, "base")


def fp(repo: Path, rev: str = "HEAD") -> str:
    return chain.compute(repo, rev)["chain_fingerprint"]


def rejects(fn, needle: str) -> bool:
    try:
        fn()
    except chain.ChainError as exc:
        return needle in str(exc)
    return False


with tempfile.TemporaryDirectory(prefix="stage-b-chain-fp-") as tmp:
    repo = Path(tmp) / "repo"
    repo.mkdir()
    base = build(repo)
    base_fp = fp(repo, base)
    summary = chain.compute(repo, base)

    # --- 1. shape and determinism -------------------------------------------
    check(re.fullmatch(r"[0-9a-f]{64}", base_fp) is not None, "the fingerprint is a SHA-256")
    check(summary["git_sha"] == base and summary["schema"] == chain.FINGERPRINT_SCHEMA, "the summary names the commit and the schema")
    check(summary["input_files"] == len(SAMPLE_PER_GLOB), "exactly the listed files are inputs")
    check(fp(repo, base) == base_fp, "the fingerprint is stable for one commit")
    check(set(chain.input_paths(repo, base)) == set(SAMPLE_PER_GLOB.values()), "inputs lists exactly the matched paths")

    # A dirty working tree, including a dirty list, does not move it.
    write(repo, "devcontrol/src/pkg/deep/authority.py", "dirty\n")
    write(repo, "stage_b_chain_inputs.txt", FIXTURE_LIST + "android/**\n")
    check(fp(repo, base) == base_fp, "a dirty working tree does not change the fingerprint")
    check(fp(repo, "HEAD") == base_fp, "an uncommitted list change does not change the fingerprint")
    git(repo, "checkout", "-q", "--", ".")

    # --- 1. every line of the list is load-bearing ---------------------------
    for glob, relative in SAMPLE_PER_GLOB.items():
        if relative == "stage_b_chain_inputs.txt":
            write(repo, relative, FIXTURE_LIST + "# one more comment\n")
        else:
            write(repo, relative, f"content of {relative}!\n")
        changed = commit_all(repo, f"touch {relative}")
        check(fp(repo, changed) != base_fp, f"a change under {glob!r} moves the fingerprint")
        git(repo, "reset", "-q", "--hard", base)

    # --- 1. nothing outside the list is ---------------------------------------
    for relative in OUTSIDE:
        write(repo, relative, f"changed {relative}\n")
    write(repo, "android/app/src/main/New.kt", "new file outside\n")
    outside = commit_all(repo, "touch everything outside the list")
    check(fp(repo, outside) == base_fp, "changes and additions outside the list leave the fingerprint alone")
    check(chain.compute(repo, outside)["git_sha"] != base, "...although the commit is a different one")
    git(repo, "reset", "-q", "--hard", base)

    write(repo, "tests/support/rsi_added.py", "new contract\n")
    added = commit_all(repo, "add an input")
    check(fp(repo, added) != base_fp, "a new file matched by the list moves the fingerprint")
    git(repo, "reset", "-q", "--hard", base)

    git(repo, "rm", "-q", "docs/devcontrol/ADR-DC-001.md")
    write(repo, "docs/devcontrol/ADR-DC-002.md", "content of docs/devcontrol/ADR-DC-001.md\n")
    renamed = commit_all(repo, "rename an input, same bytes")
    check(fp(repo, renamed) != base_fp, "a renamed input moves the fingerprint even with identical bytes")
    git(repo, "reset", "-q", "--hard", base)

    if os.name != "nt":
        os.chmod(repo / "tests/support/rsi_contract.py", 0o755)
        moded = commit_all(repo, "executable bit")
        check(fp(repo, moded) != base_fp, "a mode change on an input moves the fingerprint")
        git(repo, "reset", "-q", "--hard", base)

    # --- 2. root anchoring -----------------------------------------------------
    write(repo, "sub/notes.txt", "changed\n")
    nested = commit_all(repo, "nested file with a listed name")
    check(fp(repo, nested) == base_fp, "a slash-free pattern matches the root file only")
    check("sub/notes.txt" not in chain.input_paths(repo, nested), "...and the nested file is not an input")
    git(repo, "reset", "-q", "--hard", base)
    check("tests/support/deeper/rsi_nested.py" not in chain.input_paths(repo, base), "`*` does not cross a directory")

    # --- 2. the list comes from the commit --------------------------------------
    write(repo, "stage_b_chain_inputs.txt", FIXTURE_LIST + "android/**\n")
    widened = commit_all(repo, "widen the list")
    wide = chain.compute(repo, widened)
    check(wide["chain_fingerprint"] != base_fp and wide["inputs_list_sha256"] != summary["inputs_list_sha256"], "a committed list change moves the fingerprint and the list hash")
    check("android/app/src/main/App.kt" in chain.input_paths(repo, widened), "...and the new line selects its files")
    check(fp(repo, base) == base_fp, "the earlier commit still answers with its own list")
    git(repo, "reset", "-q", "--hard", base)

    # --- 2. unusable lists are rejected -----------------------------------------
    check(rejects(lambda: chain.parse_inputs("# only a comment\n\n"), "empty"), "an empty list is rejected")
    for bad, needle in (
        ("/devcontrol/**", "plain repository-relative"),
        ("!devcontrol/**", "plain repository-relative"),
        ("devcontrol\\src", "plain repository-relative"),
        ("../other/**", "'.' or '..'"),
        ("devcontrol/./src/**", "'.' or '..'"),
        ("*", "not a file pattern"),
        ("**", "not a file pattern"),
        ("**/*", "not a file pattern"),
        ("devcontrol/", "not a file pattern"),
        ("a.py\na.py", "listed twice"),
    ):
        check(rejects(lambda bad=bad: chain.parse_inputs(bad + "\n"), needle), f"list line {bad!r} is rejected")

    check(rejects(lambda: chain.parse_inputs("# comment\nok.txt\n\n/abs\n"), "line 4:"), "a rejected line is named by its number in the file, comments and blanks counted")
    check(rejects(lambda: chain.parse_inputs("../x\n"), "line 1:"), "...and the first line is line 1")
    check(chain.parse_inputs("a.txt  # trailing comment\n\n  b/**  \n") == ("a.txt", "b/**"), "comments, blank lines and surrounding spaces are not patterns")

    write(repo, "stage_b_chain_inputs.txt", FIXTURE_LIST + "does/not/exist/**\n")
    dead = commit_all(repo, "dead line")
    check(rejects(lambda: chain.compute(repo, dead), "matches no tracked file"), "a line that matches nothing is rejected")
    git(repo, "reset", "-q", "--hard", base)

    for required in chain.REQUIRED_SELF_INPUTS:
        kept = "".join(line + "\n" for line in FIXTURE_LIST.splitlines() if line != required)
        write(repo, "stage_b_chain_inputs.txt", kept)
        missing = commit_all(repo, f"drop {required}")
        check(rejects(lambda: chain.compute(repo, missing), "must cover"), f"a list without {required!r} is rejected")
        git(repo, "reset", "-q", "--hard", base)

    (repo / "stage_b_chain_inputs.txt").write_bytes(b"\xff\xfe" + FIXTURE_LIST.encode("utf-8"))
    undecodable = commit_all(repo, "list that is not UTF-8")
    check(rejects(lambda: chain.compute(repo, undecodable), "is not UTF-8"), "a list that is not UTF-8 is rejected")
    git(repo, "reset", "-q", "--hard", base)

    git(repo, "rm", "-q", "stage_b_chain_inputs.txt")
    listless = commit_all(repo, "no list")
    check(rejects(lambda: chain.compute(repo, listless), "is not tracked"), "a commit without the list is rejected")
    git(repo, "reset", "-q", "--hard", base)
    check(rejects(lambda: chain.compute(repo, "not-a-commit"), "is not a commit"), "an unknown commit is rejected")
    check(rejects(lambda: chain.input_paths(repo, "not-a-commit"), "is not a commit"), "...also when only the paths are asked for")
    check(rejects(lambda: chain.materialize(repo, Path(tmp) / "never", "not-a-commit"), "is not a commit") and not (Path(tmp) / "never").exists(), "...and nothing is materialized for it")

    git(repo, "update-index", "--add", "--cacheinfo", f"160000,{base},devcontrol/vendored")
    git(repo, "-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-q", "-m", "gitlink")
    gitlink = git(repo, "rev-parse", "HEAD")
    check(rejects(lambda: chain.compute(repo, gitlink), "submodule pointer"), "a submodule pointer among the inputs is rejected")
    git(repo, "reset", "-q", "--hard", base)

    # A link can point at a file outside the list, which the fingerprint never
    # sees. The chain reads regular files only.
    target_blob = subprocess.run(["git", "hash-object", "-w", "--stdin"], cwd=str(repo), input="../../android/App.kt", capture_output=True, text=True, check=True).stdout.strip()
    git(repo, "update-index", "--add", "--cacheinfo", f"120000,{target_blob},devcontrol/link-out")
    git(repo, "-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-q", "-m", "symlink")
    linked = git(repo, "rev-parse", "HEAD")
    check(rejects(lambda: chain.compute(repo, linked), "regular files only"), "a symbolic link among the inputs is rejected")
    check(rejects(lambda: chain.materialize(repo, Path(tmp) / "never-link", linked), "regular files only") and not (Path(tmp) / "never-link").exists(), "...and nothing is materialized for it")
    git(repo, "reset", "-q", "--hard", base)

    # --- 3. materialize ----------------------------------------------------------
    dest = Path(tmp) / "thin"
    result = chain.materialize(repo, dest, base)
    written = sorted(str(p.relative_to(dest)).replace(os.sep, "/") for p in dest.rglob("*") if p.is_file())
    check(written == sorted(SAMPLE_PER_GLOB.values()), "materialize writes exactly the listed files")
    check(result["materialized_files"] == len(SAMPLE_PER_GLOB) and result["chain_fingerprint"] == base_fp, "materialize reports the fingerprint it wrote")
    check(all((dest / rel).read_bytes() == (repo / rel).read_bytes() for rel in SAMPLE_PER_GLOB.values()), "materialized files are byte-identical")
    check(not (dest / ".git").exists() and not (dest / "android").exists(), "nothing outside the list is written")
    check(rejects(lambda: chain.materialize(repo, dest, base), "empty directory"), "materialize refuses a non-empty destination")
    empty = Path(tmp) / "empty-dir"
    empty.mkdir()
    check(chain.materialize(repo, empty, base)["materialized_files"] == len(SAMPLE_PER_GLOB) and (empty / "notes.txt").is_file(), "materialize accepts an existing empty directory")
    occupied = Path(tmp) / "a-file"
    occupied.write_text("not a directory\n", encoding="utf-8")
    check(rejects(lambda: chain.materialize(repo, occupied, base), "empty directory") and occupied.read_text(encoding="utf-8") == "not a directory\n", "materialize refuses a destination that is a file and leaves it alone")
    write(repo, "devcontrol/src/pkg/deep/authority.py", "dirty\n")
    dest2 = Path(tmp) / "thin2"
    chain.materialize(repo, dest2, base)
    check((dest2 / "devcontrol/src/pkg/deep/authority.py").read_text(encoding="utf-8") != "dirty\n", "materialize reads the commit, not the working tree")
    git(repo, "checkout", "-q", "--", ".")

    # materialize trusts nothing it did not check: an object that cannot be read,
    # or whose bytes are not the object the fingerprint names, writes no file.
    real_git_bytes = chain._git_bytes
    notes_blob = git(repo, "rev-parse", f"{base}:notes.txt")

    def objects_as(transform):
        def fake(repo_root, *args):
            code, data = real_git_bytes(repo_root, *args)
            return transform(code, data) if args[:2] == ("cat-file", "blob") and args[2] == notes_blob else (code, data)
        return fake

    for label, transform, needle in (
        ("an object cannot be read", lambda code, data: (1, b""), "could not be read"),
        ("an object's bytes are not that object", lambda code, data: (code, data + b"x"), "does not hash to its id"),
        ("an object comes back empty", lambda code, data: (code, b""), "does not hash to its id"),
    ):
        refused = Path(tmp) / f"refused-{len(label)}"
        chain._git_bytes = objects_as(transform)
        try:
            check(rejects(lambda: chain.materialize(repo, refused, base), needle), f"materialize refuses when {label}")
        finally:
            chain._git_bytes = real_git_bytes
        check(not refused.exists() or not any(refused.iterdir()), f"...and writes nothing when {label}")
    # The files written are the files the fingerprint covers: a second look at
    # the tree that gives another answer writes nothing.
    real_select = chain.select_inputs
    looks = []

    def shifting(repo_root, sha, globs):
        looks.append(sha)
        selected = real_select(repo_root, sha, globs)
        return selected if len(looks) == 1 else selected[:-1]

    chain.select_inputs = shifting
    try:
        check(rejects(lambda: chain.materialize(repo, Path(tmp) / "shifted", base), "not the inputs of the fingerprint") and not (Path(tmp) / "shifted").exists(),
              "materialize refuses, and writes nothing, when the inputs to write are not those of the fingerprint")
    finally:
        chain.select_inputs = real_select
    # Two names that are one file on disk (a file system that ignores case)
    # leave fewer files than inputs. That is seen afterwards.
    real_write = chain._write_input

    def colliding(target, mode, data):
        if target.name != "notes.txt":
            real_write(target, mode, data)

    chain._write_input = colliding
    try:
        check(rejects(lambda: chain.materialize(repo, Path(tmp) / "collided", base), "exactly the listed inputs"), "materialize refuses when the directory does not hold exactly the inputs afterwards")
    finally:
        chain._write_input = real_write
    calls: list[tuple[str, ...]] = []

    def recording(repo_root, *args):
        calls.append(args)
        return real_git_bytes(repo_root, *args)

    chain._git_bytes = recording
    try:
        chain.materialize(repo, Path(tmp) / "recorded", base)
    finally:
        chain._git_bytes = real_git_bytes
    check(calls and all(args[0] in {"show", "cat-file"} for args in calls) and not any(args[0] in {"archive", "checkout", "checkout-index", "worktree", "restore"} for args in calls),
          "materialize reads objects and never asks Git to export or check out, where attributes would apply")

    # --- 3a. One fingerprint, one set of bytes (review 6542977432, P2.1) -----------
    # What Git does on export depends on .gitattributes, which is outside the
    # list. A commit that changes nothing else must not change what the chain reads.
    write(repo, "tests/support/rsi_subst.py", "# $Format:%H$\nVALUE = 1\n")
    (repo / "devcontrol" / "mixed-endings.txt").write_bytes(b"lf line\ncrlf line\r\n")
    (repo / "devcontrol" / "run.sh").write_text("#!/bin/sh\necho hi\n", encoding="utf-8")
    os.chmod(repo / "devcontrol" / "run.sh", 0o755)
    plain = commit_all(repo, "inputs with a placeholder, mixed line endings and an executable")
    write(repo, ".gitattributes", "tests/support/rsi_subst.py export-subst\n*.txt text eol=crlf\ndocs/devcontrol/** export-ignore\ndevcontrol/run.sh export-ignore\n")
    # Only the attributes file is committed: with the new attributes in force,
    # "git add -A" would also renormalize the file with mixed line endings.
    git(repo, "add", ".gitattributes")
    git(repo, "-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-q", "-m", "attributes only")
    attributed = git(repo, "rev-parse", "HEAD")
    changed = git(repo, "diff", "--name-only", plain, attributed).split()
    check(changed == [".gitattributes"] and not any(chain._anchored_regex(g).match(".gitattributes") for g in chain.load_inputs(repo, attributed)[0]),
          "the second commit changes only .gitattributes, which the list does not match")
    check(chain.compute(repo, plain)["chain_fingerprint"] == chain.compute(repo, attributed)["chain_fingerprint"], "so both commits have one fingerprint")
    exported = subprocess.run(["git", "archive", "--format=tar", attributed, "--", "tests/support/rsi_subst.py"], cwd=str(repo), capture_output=True, check=True).stdout
    with tarfile.open(fileobj=io.BytesIO(exported), mode="r:") as tar:
        exported_bytes = tar.extractfile("tests/support/rsi_subst.py").read()
    check(attributed.encode("ascii") in exported_bytes and b"$Format:%H$" not in exported_bytes, "the premise holds: an export of the second commit rewrites the placeholder")
    listed = subprocess.run(["git", "archive", "--format=tar", attributed], cwd=str(repo), capture_output=True, check=True).stdout
    with tarfile.open(fileobj=io.BytesIO(listed), mode="r:") as tar:
        exported_names = set(tar.getnames())
        exported_notes = tar.extractfile("notes.txt").read()
    check("devcontrol/run.sh" not in exported_names and b"\r\n" in exported_notes and b"\r\n" not in (repo / "notes.txt").read_bytes(),
          "...and it leaves a marked file out and converts line endings")
    thin_plain, thin_attributed = Path(tmp) / "thin-plain", Path(tmp) / "thin-attributed"
    chain.materialize(repo, thin_plain, plain)
    chain.materialize(repo, thin_attributed, attributed)

    def tree_bytes(root: Path) -> dict[str, bytes]:
        return {p.relative_to(root).as_posix(): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()}

    check(tree_bytes(thin_plain) == tree_bytes(thin_attributed) and len(tree_bytes(thin_plain)) == len(SAMPLE_PER_GLOB) + 3, "one fingerprint materializes one set of bytes")
    blob_of = lambda rel: subprocess.run(["git", "cat-file", "blob", f"{attributed}:{rel}"], cwd=str(repo), capture_output=True, check=True).stdout
    check(all(data == blob_of(rel) for rel, data in tree_bytes(thin_attributed).items()), "every materialized file is the Git object of its path, byte for byte")
    check(tree_bytes(thin_attributed)["tests/support/rsi_subst.py"] == b"# $Format:%H$\nVALUE = 1\n", "a placeholder is not substituted")
    check(tree_bytes(thin_attributed)["devcontrol/mixed-endings.txt"] == b"lf line\ncrlf line\r\n", "line endings are not converted")
    check("devcontrol/run.sh" in tree_bytes(thin_attributed) and any(rel.startswith("docs/devcontrol/") for rel in tree_bytes(thin_attributed)), "a path marked export-ignore is still there")
    if os.name == "posix":
        check(os.access(thin_attributed / "devcontrol" / "run.sh", os.X_OK) and not os.access(thin_attributed / "notes.txt", os.X_OK), "the executable bit is the object's mode")
    git(repo, "reset", "-q", "--hard", base)

    # --- the CLI answers with exit codes -------------------------------------------
    cli = [sys.executable, "-B", str(ROOT / "scripts" / "stage_b_chain.py"), "--repository-root", str(repo)]
    r = subprocess.run([*cli, "fingerprint", base], capture_output=True, text=True)
    check(r.returncode == 0 and base_fp in r.stdout, "CLI fingerprint exits 0 and prints the fingerprint")
    r = subprocess.run([*cli, "inputs", base], capture_output=True, text=True)
    check(r.returncode == 0 and r.stdout.split() == sorted(SAMPLE_PER_GLOB.values()), "CLI inputs prints the sorted paths")
    for command in (["fingerprint"], ["inputs"], ["materialize", "--dest", str(Path(tmp) / "never-cli")]):
        r = subprocess.run([*cli, *command, "not-a-commit"], capture_output=True, text=True)
        check(r.returncode == 2 and '"ok": false' in r.stdout, f"CLI {command[0]} fails closed on an unknown commit")

    thin_cli = Path(tmp) / "thin-cli"
    r = subprocess.run([*cli, "materialize", "--dest", str(thin_cli), base], capture_output=True, text=True)
    cli_written = sorted(str(p.relative_to(thin_cli)).replace(os.sep, "/") for p in thin_cli.rglob("*") if p.is_file()) if thin_cli.is_dir() else []
    check(r.returncode == 0 and cli_written == sorted(SAMPLE_PER_GLOB.values()) and f'"materialized_files": {len(SAMPLE_PER_GLOB)}' in r.stdout, "CLI materialize writes exactly the listed files and reports the count")
    r = subprocess.run([*cli, "materialize", "--dest", str(thin_cli), base], capture_output=True, text=True)
    check(r.returncode == 2 and "empty directory" in r.stdout, "CLI materialize exits 2 on a non-empty destination")

# Without --repository-root the tool answers for the repository it lives in.
own = subprocess.run([sys.executable, "-B", str(ROOT / "scripts" / "stage_b_chain.py"), "inputs"], capture_output=True, text=True)
check(own.returncode == 0 and "scripts/stage_b_chain.py" in own.stdout.split() and "stage_b_chain_inputs.txt" in own.stdout.split(), "the default repository root is the repository the tool lives in")

# --- 4. the real repository ------------------------------------------------------
EXPECTED_GLOBS = (
    "devcontrol/**",
    "docs/devcontrol/**",
    "tests/support/rsi_*",
    "tests/support/source_code.py",
    "tests/workflow_stage_b_physical_gate.py",
    "backend/internal/httpapi/build_identity.go",
    "backend/internal/httpapi/system_status.go",
    "worker/app/build_identity.py",
    "scripts/stamp_build_identity.py",
    "stage_b_chain_inputs.txt",
    "scripts/stage_b_chain.py",
    "scripts/stage_b_authority.py",
    "scripts/release_fingerprint.py",
    "scripts/stage_b_cache_manifest.py",
    ".github/workflows/_stage_b_slices.yml",
    ".github/workflows/exact-head-qualification.yml",
    "worker/requirements.txt",
)
real_globs = chain.parse_inputs((ROOT / "stage_b_chain_inputs.txt").read_text(encoding="utf-8"))
check(real_globs == EXPECTED_GLOBS, "the repository's input list is pinned verbatim; change the list and this test together")

# Read as code: a commented-out line must not satisfy a pin.
dispatcher = code_of(ROOT / "tests" / "workflow_stage_b_physical_gate.py")
attached = re.findall(r'^_run_support_contract\(\n    "([a-z0-9_]+\.py)",', dispatcher, flags=re.MULTILINE)
tuple_block = dispatcher.split("_CHAIN_ADMISSION_CONTRACTS = (", 1)[1].split("\n)\n", 1)[0]
chain_part = re.findall(r'"(rsi_[a-z0-9_]+\.py)"', tuple_block)
check(len(attached) == 16, "the dispatcher attaches sixteen support contracts one by one")
undivided = re.findall(r'^_run_support_contract\(\n    "([a-z0-9_]+)\.py",\n    "([a-z0-9_]+)",\n\)\nprint\("([^"]+)"\)$', dispatcher, flags=re.MULTILINE)
divided = re.findall(r'\(\n        "([a-z0-9_]+)\.py",\n        "([^"]+)",\n    \),', tuple_block + "\n")
check(len(undivided) == 16 and all(name == module for name, module, _ in undivided), "every attached contract is loaded under its own file name")
check([(name, label) for name, _, label in undivided[-5:]] == divided and len(divided) == 5, "the chain part runs the same five contracts and prints the same five verdict lines as the undivided slice")
check('_run_support_contract(_filename, _filename[: -len(".py")])' in dispatcher, "...and loads each under the same module name")
check(len(chain_part) == 5 and attached[-5:] == chain_part, "the chain part is the last five attached contracts, in order")
prefix_stop = dispatcher.find('if _STAGE_B_PART == "prefix":')
last_prefix = dispatcher.find(f'    "{attached[10]}",') if len(attached) == 16 else -1
first_chain = dispatcher.rfind(f'    "{attached[11]}",') if len(attached) == 16 else -1
check(0 < last_prefix < prefix_stop < first_chain, "the prefix part stops after the eleventh contract and before the twelfth")
check(0 < dispatcher.find('\nif _STAGE_B_PART == "chain":\n') < dispatcher.find("module = load_module()"), "the chain part starts before the Stage B gate script is loaded")
check(dispatcher.count('_STAGE_B_PART == "chain"') == 1 and dispatcher.count('_STAGE_B_PART == "prefix"') == 1, "each part is selected in exactly one place")


def dispatch(**env: str) -> tuple[int, str]:
    base = {k: v for k, v in os.environ.items() if not k.startswith("MODELRIG_STAGE_B_")}
    base.update(env)
    proc = subprocess.run([sys.executable, "-B", str(ROOT / "tests" / "workflow_stage_b_physical_gate.py")], env=base, capture_output=True, text=True)
    return proc.returncode, proc.stdout + proc.stderr


# The selector fails closed before any contract runs.
for part in ("bogus", "PREFIX", "chain,prefix", "all"):
    code, text = dispatch(MODELRIG_STAGE_B_PART=part)
    check(code != 0 and "unsupported Stage-B part" in text, f"the dispatcher refuses the part {part!r}")
for slice_name in ("midchain", "downstream"):
    for part in ("prefix", "chain"):
        code, text = dispatch(MODELRIG_STAGE_B_SLICE=slice_name, MODELRIG_STAGE_B_PART=part)
        check(code != 0 and "applies to the admission slice only" in text, f"the dispatcher refuses the part {part!r} in the {slice_name} slice")
check(all(f"tests/support/{name}" not in OUTSIDE for name in chain_part), "fixture sanity")
real_patterns = [chain._anchored_regex(glob) for glob in real_globs]
for name in chain_part + ["rsi_pilot_exact_task_execution_admission_stage_b_driver.py"]:
    check(any(regex.match(f"tests/support/{name}") for regex in real_patterns), f"the input list covers {name}")
for required in chain.REQUIRED_SELF_INPUTS:
    check(any(regex.match(required) for regex in real_patterns), f"the input list covers {required}")
for product in ("android/app/src/main/java/dk/ternedal/modelrig/ui/ControlCenterScreen.kt", "backend/internal/httpapi/server.go", "worker/app/main.py", "CURRENT_STATE.md", "HANDOFF.md", "tests/workflow_current_state.py"):
    check(not any(regex.match(product) for regex in real_patterns), f"the input list does not reach {product}")

print(f"{passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
