"""Is this Ollama model really local? One rule for every path (#2545).

A local Ollama daemon also runs Ollama Cloud models (tags like
``gpt-oss:120b-cloud``) by forwarding the prompt upstream. A local HTTP
connection therefore proves nothing about where inference happens. Measured on
the rig (Ollama 0.40.16, 18 Nov 2026, #2418 P2): ``/api/show`` for a cloud model
answers 200 with a ``details`` object and no ``remote_*`` field, so "no remote
field" is not evidence. The rule is an allowlist of what a local model looks
like, all of it required:

- the name is not cloud-tagged (``name:cloud``, ``*-cloud``);
- it is in the daemon's local inventory (``/api/tags``) with
  ``details.format == "gguf"``, a positive integer size and no ``remote*`` field;
- ``/api/show`` reports ``details.format == "gguf"``, a non-empty ``modelfile``
  and no non-empty ``remote*`` field.

Anything else -- not installed, malformed metadata, a timeout -- is a refusal,
never a fallback to cloud: the caller sends nothing (fail closed).

This module is the decision only. ``media_prompt_translation`` and
``ollama_client`` each fetch the two documents with their own transport and
ask :func:`assess`.
"""
from __future__ import annotations

NOT_LOCAL = "model_not_local"
NOT_INSTALLED = "model_not_installed"
UNVERIFIED = "model_unverified"
CLOUD_TAGGED = "model_cloud_tagged"


class ModelNotLocal(Exception):
    """The model is not proven local. ``code`` says why; no prompt was sent."""

    def __init__(self, code: str, model: str = ""):
        super().__init__(f"{code}: {model!r} is not verified as a local model; nothing was sent")
        self.code = code
        self.model = model


def is_cloud_tagged(model: str) -> bool:
    """Ollama Cloud models carry a ``cloud`` tag (``name:cloud``) or a ``-cloud`` suffix."""
    lowered = model.strip().lower()
    tag = lowered.rsplit(":", 1)[-1] if ":" in lowered else ""
    return tag == "cloud" or tag.endswith("-cloud") or lowered.endswith("-cloud")


def canonical_name(model: str) -> str:
    """Ollama lists an untagged name as ``name:latest``."""
    return model if ":" in model.rsplit("/", 1)[-1] else model + ":latest"


def looks_local(record: object) -> bool:
    if not isinstance(record, dict):
        return False
    details = record.get("details")
    return (isinstance(details, dict) and details.get("format") == "gguf"
            and not any(str(key).startswith("remote") and value for key, value in record.items()))


def assess(model: str, tags: object, show: object | None) -> str | None:
    """None when ``model`` is proven local by ``tags`` and ``show``; else the refusal code.

    ``show`` may be None to check the inventory alone (the caller then fetches
    /api/show and asks again); a None ``show`` is never a pass on its own.
    """
    if not isinstance(model, str) or not model.strip():
        return UNVERIFIED
    if is_cloud_tagged(model):
        return CLOUD_TAGGED
    if not isinstance(tags, dict) or not isinstance(tags.get("models"), list):
        return UNVERIFIED
    name = canonical_name(model)
    entry = next((m for m in tags["models"] if isinstance(m, dict) and m.get("name") == name), None)
    if entry is None:
        return NOT_INSTALLED
    if not looks_local(entry) or type(entry.get("size")) is not int or entry["size"] <= 0:
        return NOT_LOCAL
    if show is None:
        return UNVERIFIED
    if not isinstance(show, dict) or not isinstance(show.get("details"), dict):
        return UNVERIFIED
    if not looks_local(show) or not isinstance(show.get("modelfile"), str) or not show["modelfile"]:
        return NOT_LOCAL
    return None
