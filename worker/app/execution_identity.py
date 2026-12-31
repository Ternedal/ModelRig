"""What a cloud model is told about where it runs.

The product's own default says that Kaliv runs on Anders' own machine. That is true on the rig. The
clients correct it before a cloud call, but the person chosen on the rig replaces the client's text
(person_runtime), so the rig corrects the final text itself.

The same rule as Android's KalivPersona.forCloud and the desktop's messagesForChatSource;
tests/worker_cloud_identity.py holds the three to the same words.
"""

from __future__ import annotations

CLOUD_IDENTITY = (
    "KØRSELSIDENTITET: Denne modelkørsel foregår via en cloud-model. "
    "Den foregår ikke på brugerens egen maskine; påstå ikke at den gør."
)
CLOUD_TOOLS = "- Brug kun værktøjer, hvis den aktuelle kørselsvej eksplicit stiller dem til rådighed."
_DESKTOP_TOOLS = (
    "- Du er en lokal assistent med værktøjer (bl.a. læse riggens status og "
    "tilføje noter) når de er slået til. Kald et værktøj når det giver mening"
)
# The product's own claims, word for word; Android's line about tools is the longer one.
CLAIMS = (
    ("Du er Kaliv, en personlig AI-assistent der kører på Anders' egen maskine.", "Du er Kaliv, en personlig AI-assistent."),
    (_DESKTOP_TOOLS + " — beskriv det ikke bare, og pral ikke med evner du ikke bruger.", CLOUD_TOOLS),
    (_DESKTOP_TOOLS + ".", CLOUD_TOOLS),
)


def for_cloud(system: str) -> str:
    """[system] with where it runs said first, once, and the product's claims about the rig
    rewritten. Everything else is left as it was written."""
    rest = system.strip()
    while rest.startswith(CLOUD_IDENTITY):
        rest = rest[len(CLOUD_IDENTITY):].strip()
    for claim, instead in CLAIMS:
        rest = rest.replace(claim, instead)
    return "\n\n".join(part for part in (CLOUD_IDENTITY, rest) if part)
