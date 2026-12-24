"""U5-V6b: Android deletes a conversation only from the answer to the delete dialog."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))
from support.source_code import code_of  # noqa: E402

SRC = ROOT / "android/app/src/main"
CALL = "deleteConversation("
ANSWER = "onDelete = {\n deleting = null\n runCatching { db.deleteConversation(c.id) }"


def squeeze(text: str) -> str:
    return "\n".join(" " + " ".join(x.split()) for x in text.splitlines() if x.strip())


def problems(code: dict[str, str]) -> list[str]:
    out = []
    used = {n: c.count("." + CALL) + c.count("::deleteConversation") for n, c in code.items()}
    if {n: k for n, k in used.items() if k} != {"AppUi.kt": 1}:
        out.append(f"deleteConversation must be used once, in the dialog's answer: {used}")
    if ANSWER not in squeeze(code.get("AppUi.kt", "")):
        out.append("the only delete must be the dialog's onDelete")
    return out


code: dict[str, str] = {}
for path in sorted(SRC.rglob("*.kt")):
    text = code_of(path)
    if "deleteConversation" in text or path.name == "AppUi.kt":
        code[path.name] = text
bad = problems(code)
app = code["AppUi.kt"]
mutants = {
    "a menu that deletes at once": app.replace("deleting = c to db.bindingOf(id)", "db.deleteConversation(id)"),
    "a second delete by reference": app.replace("deleting = c to db.bindingOf(id)", "id.let(db::deleteConversation)"),
    "Behold deletes": app.replace("onKeep = { deleting = null }", "onKeep = { db.deleteConversation(c.id) }"),
    "delete while drawing": app.replace("onDelete = {\n                deleting = null\n", "onDelete = {},\n x = run {\n"),
}
for name, mutant in mutants.items():
    if mutant == app or not problems({**code, "AppUi.kt": mutant}):
        bad.append(f"not caught: {name}")
for b in bad:
    print("FAIL:", b)
print("OK" if not bad else "NOT OK", len(mutants), "mutations")
sys.exit(1 if bad else 0)
