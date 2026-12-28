"""Does the slow part of /health/full once, right after the worker has started.

The first call hashed the whole packed worker (over 1 GiB) and imported the speech
libraries. On the rig that took 5.5 to 5.9 s after every worker start, and a caller with a
5 s limit saw a healthy rig as broken (#2275, 8101138727). Every later call is quick, so
the work is only moved to a time when nobody waits for it. A failure here changes nothing:
the health call does the work itself and reports what it finds.

Only what this process can keep is done here: its own hash and its own imports. Nothing is
asked of another process. Whether VoiceRig or Ollama answers is found out when somebody asks.
"""
from __future__ import annotations

import contextlib
import functools
import logging
import threading
import time
from collections.abc import Callable
from typing import Any

log = logging.getLogger("modelrig.worker")


def _steps() -> list[tuple[str, Callable[[], object]]]:
    from . import build_identity, rag_docx, rag_pdf, rag_pptx, voice_asr, voice_tts

    return [
        ("identity", build_identity.describe),
        ("asr", voice_asr.is_available),
        ("cuda", voice_asr.cuda_available),
        ("piper", voice_tts._piper_available),  # not status(): that asks VoiceRig
        ("documents", lambda: (rag_pdf.is_available(), rag_docx.is_available(), rag_pptx.is_available())),
    ]


class Progress:
    """Which step the warm-up is in. One lock covers the change and the line about it, so the
    order of the lines in the log is the order in which it happened."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._step: str | None = None
        self._over = False

    def enter(self, step: str | None) -> None:
        with self._lock:
            self._step = step

    def begin(self) -> None:
        with self._lock:
            log.info("level=info health_warmup=started")

    def end(self, level: int, line: str) -> None:
        with self._lock:
            self._step, self._over = None, True
            log.log(level, line)

    def stopping(self) -> None:
        """The worker is stopping: say which step is cut short, if the work is not over."""
        with self._lock:
            if not self._over:
                log.info("level=info health_warmup=unfinished_at_stop step=%s", self._step or "none")


def run(progress: Progress | None = None) -> None:
    """Every step, each on its own: one that fails does not stop the next."""
    progress = progress or Progress()
    took = []
    try:
        steps = _steps()
    except Exception as exc:  # noqa: BLE001 - as below
        progress.end(logging.WARNING, f"level=warn health_warmup=not_loaded error={type(exc).__name__}")
        return
    progress.begin()
    for name, step in steps:
        began = time.perf_counter()
        progress.enter(name)
        try:
            step()
            word = ""
        except Exception as exc:  # noqa: BLE001 - /health/full meets it again and reports it
            word = f"({type(exc).__name__})"
        progress.enter(None)
        took.append(f"{name}_ms={int((time.perf_counter() - began) * 1000)}{word}")
    progress.end(logging.INFO, f"level=info health_warmup=done {' '.join(took)}")


def compose_health_warmup_lifespan(inner_lifespan: Callable[[Any], Any]) -> Callable[[Any], Any]:
    """Production lifespan hook: start the warm-up after the inner startup, never wait for it.

    ``__wrapped__`` keeps pointing at the innermost owner, as in compose_asr_prewarm_lifespan.
    """
    owner = getattr(inner_lifespan, "__wrapped__", inner_lifespan)

    @functools.wraps(inner_lifespan)
    @contextlib.asynccontextmanager
    async def composed(app: Any):
        async with inner_lifespan(app) as state:
            progress = Progress()
            try:
                threading.Thread(target=run, args=(progress,), name="health-warmup", daemon=True).start()
            except RuntimeError:
                progress.end(logging.WARNING, "level=warn health_warmup=not_started")
            try:
                yield state
            finally:
                progress.stopping()

    composed.__wrapped__ = owner  # type: ignore[attr-defined]
    return composed
