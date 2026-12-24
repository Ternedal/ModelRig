"""U5-V6b: Android deletes a conversation the user chose only from the answer to the delete dialog.

Read as Kotlin tokens, so spacing, line breaks and backticks make no difference. The name
`deleteConversation` may stand in two places in the whole app: its declaration and the
dialog's `onDelete`. The clean-up of empty conversations (`deleteConversationIfEmpty`) is a
name of its own and stays allowed; no other statement deletes from the conversation table.
"""
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))
from support.source_code import code_of  # noqa: E402

SRC = ROOT / "android/app/src"
NAME = "deleteConversation"
PAIRS = {"(": ")", "{": "}", "[": "]"}
SQL = re.compile(r"delete\s+from\s+[\"'`\[]?conversation\b", re.I)


def tokens(text: str) -> list[str]:
    return re.findall(r"\w+|[^\w\s`]", text)


def block(t: list[str], start: int) -> list[str]:
    """The tokens inside the bracket that opens at [start]."""
    depth = 0
    for i in range(start, len(t)):
        depth += (t[i] in PAIRS) - (t[i] in PAIRS.values())
        if depth == 0:
            return t[start + 1:i]
    return []


def argument(args: list[str], name: str) -> list[str]:
    """The lambda given to [name] at the top level of a call's arguments."""
    depth, found = 0, []
    for i, x in enumerate(args):
        if depth == 0 and args[i:i + 3] == [name, "=", "{"]:
            found.append(block(args, i + 2))
        depth += (x in PAIRS) - (x in PAIRS.values())
    return found[0] if len(found) == 1 else []


def problems(code: dict[str, str]) -> list[str]:
    out = []
    toks = {n: tokens(c) for n, c in code.items()}
    named = {n: t.count(NAME) for n, t in toks.items() if NAME in t}
    if named != {"ChatDb.kt": 1, "AppUi.kt": 1}:
        out.append(f"{NAME} may stand only in its declaration and in the dialog's answer: {named}")
    db = toks.get("ChatDb.kt", [])
    if not any(db[i:i + 3] == ["fun", NAME, "("] for i in range(len(db))):
        out.append("the declaration is not where it was")
    app = toks.get("AppUi.kt", [])
    calls = [i for i, x in enumerate(app) if x == "DeleteConversationDialog"]
    args = block(app, calls[0] + 1) if len(calls) == 1 and app[calls[0] + 1] == "(" else []
    answer = argument(args, "onDelete")
    want = tokens("deleting = null runCatching { db.deleteConversation(id) }")
    if answer[:len(want)] != want:
        out.append("the only delete must be the first thing the dialog's onDelete does")
    if argument(args, "onKeep") != tokens("deleting = null"):
        out.append("onKeep must only close the dialog")
    table = tokens('delete("conversation",')
    direct = {n: sum(t[i:i + len(table)] == table for i in range(len(t))) + 10 * len(SQL.findall(code[n])) for n, t in toks.items()}
    direct = {n: k for n, k in direct.items() if k}
    if direct != {"ChatDb.kt": 11}:
        out.append(f"another statement deletes conversations: {direct}")
    return out


code = {str(p.relative_to(SRC)): code_of(p) for p in sorted(SRC.rglob("*")) if p.suffix in (".kt", ".java")
        and not re.match(r"(test|androidTest)(?![a-z])", p.relative_to(SRC).parts[0])}
short = {n: n.rsplit("/", 1)[-1] for n in code}
code = {short[n] if short[n] in ("AppUi.kt", "ChatDb.kt") else n: c for n, c in code.items()}
bad = problems(code)
app, db = code["AppUi.kt"], code["ChatDb.kt"]
MENU = "if (body != null) deleting = id to body"
KEEP = "onKeep = { deleting = null }"
DECL = "    fun deleteConversation(convId: Long) {"


def menu(x: str) -> dict[str, str]:
    return {"AppUi.kt": app.replace(MENU, x + "\n" + MENU)}


mutants = {
    "a menu that deletes at once": menu("db.deleteConversation(id)"),
    "a space before the bracket": menu("db.deleteConversation (id)"),
    "a line break before the bracket": menu("db.deleteConversation\n(id)"),
    "a line break before the name": menu("db\n    .\n    deleteConversation(id)"),
    "a safe call": menu("db?.deleteConversation(id)"),
    "a backticked name": menu("db.`deleteConversation`(id)"),
    "spaces everywhere": menu("db. deleteConversation  ( id )"),
    "a reference": menu("id.let(db::deleteConversation)"),
    "a spaced reference": menu("id.let(db :: deleteConversation)"),
    "with(db)": menu("with(db) { deleteConversation(id) }"),
    "another file": {"ui/Other.kt": "fun x(db: ChatDb) = db.deleteConversation (1)"},
    "a wrapper in the database": {"ChatDb.kt": db.replace(DECL, "    fun drop(id: Long) = deleteConversation(id)\n" + DECL)},
    "the table directly": {"ChatDb.kt": db.replace(DECL, '    fun drop(id: Long) = writableDatabase.delete( "conversation", "id=$id", null)\n' + DECL)},
    "the table in SQL": {"ui/Other.kt": 'val q = "delete  from conversation WHERE id=1"'},
    "Behold deletes": {"AppUi.kt": app.replace(KEEP, "onKeep = { deleting = null; db.deleteConversation(id) }")},
    "the answers are swapped": {"AppUi.kt": app.replace(KEEP, "onKeep = { }").replace("onDelete = {", "onOther = {")},
    "delete while drawing": {"AppUi.kt": app.replace("onDelete = {", "onDelete = { }, other = run {")},
    "another dialog's answer": {"AppUi.kt": app.replace("chat.DeleteConversationDialog(", "chat.OtherDialog(")},
}
for name, change in mutants.items():
    if all(code.get(n) == c for n, c in change.items()) or not problems({**code, **change}):
        bad.append(f"not caught: {name}")
if problems({**code, "ui/Other.kt": "fun x(db: ChatDb) = db.deleteConversationIfEmpty(1)"}):
    bad.append("the clean-up of empty conversations must stay allowed")
for b in bad:
    print("FAIL:", b)
print("OK" if not bad else "NOT OK", len(mutants), "mutations,", len(code), "production files")
sys.exit(1 if bad else 0)
