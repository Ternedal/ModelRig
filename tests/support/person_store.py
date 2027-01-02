"""The persons kept on the rig, as the persona tests arrange them (U4-P4a)."""
import json
import os
import time

from app.person_registry import PersonRegistry

REVIEW = ("body_voice", "voice_personality", "body_personality", "overall")


def choose_person(store: str, name: str, text: str) -> str:
    registry = PersonRegistry(store)
    pid = registry.create_person(name).person_id
    body, voice = registry.add_body_revision(pid, "unbound"), registry.add_voice_revision(pid, "unbound")
    mind = registry.add_personality_revision(pid, system_instructions=text, default_language="dansk")
    rev = registry.propose_person_revision(pid, body=body.id, voice=voice.id, personality=mind.id,
                                           review={k: True for k in REVIEW}, reviewer="test")
    registry.activate(pid, rev.id)
    registry.select(pid)
    _seen_as_new(store)
    return pid


def take_the_text_away(store: str) -> None:
    """A file that can be read, with an approved person in it who is told nothing."""
    with open(store, encoding="utf-8") as f:
        kept = json.load(f)
    emptied = 0
    for person in kept["persons"].values() if isinstance(kept["persons"], dict) else kept["persons"]:
        for mind in person["personality_revisions"]:
            mind.update(system_instructions="", default_language="", style_notes="")
            emptied += 1
    assert emptied
    with open(store, "w", encoding="utf-8") as f:
        json.dump(kept, f)
    _seen_as_new(store)


def _seen_as_new(store: str) -> None:
    _seen_as_new.at = max(time.time(), _seen_as_new.at) + 2
    os.utime(store, (_seen_as_new.at, _seen_as_new.at))


_seen_as_new.at = 0.0


class ThenChoose(list):
    """The recorder of what the model is sent; another person is chosen the moment it is asked."""

    def __init__(self, choose):
        super().__init__()
        self.choose = choose

    def append(self, item):
        super().append(item)
        choose, self.choose = self.choose, None
        if choose:
            choose()
