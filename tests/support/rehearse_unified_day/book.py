"""The book of what a played program was asked and would not answer. The rehearsal reads it at the end, and one
line in it is a fault, whatever the asker made of the refusal. So every refusal goes through here."""
import pathlib

HERE = pathlib.Path(__file__).resolve().parent


def write_down(who: str, what: object) -> None:
    with (HERE / "unknown.txt").open("a", encoding="utf-8") as book:
        book.write(f"{who}: {what}\n")


def played(who: str, asked: list[str], answer) -> int:
    """Run answer(asked): text for a question it knows, None for any other. What goes wrong is a refusal too."""
    why = "not known"
    try:
        told = answer(asked)
    except Exception as fault:
        told, why = None, f"{type(fault).__name__}: {fault}"
    if told is None:
        write_down(who, f"{asked} ({why})")
        return 1
    print(told)
    return 0
