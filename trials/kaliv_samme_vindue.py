#!/usr/bin/env python3
"""Does the thinking route still work, and stop costing a reload, in the window the model already has?

Needs kaliv_tankeprove3.py beside it. Lays the change over the code while it runs; changes no
file in the checkout and no setting. Reads from Ollama's own log only which version started when.
All text is made up. A trial, not a release gate.
"""
from __future__ import annotations

import sys

sys.dont_write_bytecode = True

import argparse
import asyncio
import json
import logging
import os
import re
import time
from pathlib import Path

ANSWER_LIMIT = 4096
FULL = re.compile(r"time=(\S+?)[ ].*Listening on .*\(version ([0-9A-Za-z.\-]+)\)")


def versions() -> list[str]:
    found = set()
    folder = Path(os.environ.get("LOCALAPPDATA", "/nonexistent")) / "Ollama"
    for log in folder.glob("server*.log"):
        try:
            for line in log.read_text(encoding="utf-8", errors="replace").splitlines():
                hit = FULL.search(line)
                if hit:
                    found.add((hit[1][:19], hit[2]))
        except OSError:
            pass
    return [f"{when}  {version}" for when, version in sorted(found)]


def same_window() -> None:
    """The change being tried: no window asked for, and a limit on the answer instead."""
    from app import ollama_client

    build = ollama_client._local_client

    def client(timeout):
        built = build(timeout)
        post = built.post

        async def changed(url, *, json=None, **kwargs):
            if str(url).endswith("/api/chat") and "format" in (json or {}):
                json = {**json, "options": {"num_predict": ANSWER_LIMIT}}
            return await post(url, json=json, **kwargs)

        built.post = changed
        return built

    ollama_client._local_client = client


async def raw(model: str, text: str, **extra) -> tuple[int, dict]:
    from app import ollama_client

    async with ollama_client._local_client(300) as c:
        answer = await c.post(f"{ollama_client.OLLAMA_URL}/api/chat", json={
            "model": model, "stream": False, "think": False, "keep_alive": "30m",
            "messages": [{"role": "user", "content": text}], **extra})
    return answer.status_code, answer.json()


async def trial(t, model: str) -> dict:
    # Innermost first: the watcher sees the times, the change is what is sent.
    same_window()
    t.watch_ollama()
    report: dict = {"skift": []}
    await t.ordinary(model)
    for number in range(1, 4):
        print(f"Skift {number} af 3 ...", flush=True)
        session, profile = t.build(model)
        thinking = await t.one(session, profile, 1, "Sig hej.")
        ordinary = await t.ordinary(model)
        report["skift"].append({"tankerute": thinking, "almindelig": ordinary})
    turns = (await t.variant(model, "Tankeruten i modellens eget vindue", False, "", len(t.TURNS)))["ture"]
    report["samlet"], report["ture"] = t.total("ti ture", turns), turns

    print("\nPrøver grænserne ...", flush=True)
    small = {"num_ctx": 2048}
    await raw(model, "Hej", options=small)  # loaded the ordinary way, as on a shared model
    status, _ = await raw(model, "Hunden gik en tur. " * 1500, options=small, truncate=False, shift=False)
    report["for lang tekst"] = status
    status, said = await raw(model, "Skriv alle tal fra 1 til 3000, adskilt af komma. Spring intet over.",
                             options=small, truncate=False, shift=False)
    report["fuldt vindue"] = [status, said.get("done_reason"), said.get("prompt_eval_count"), said.get("eval_count")]
    status, said = await raw(model, "Skriv alle tal fra 1 til 3000, adskilt af komma. Spring intet over.",
                             options={"num_predict": 50}, truncate=False, shift=False)
    report["svargrænse"] = [status, said.get("done_reason"), said.get("eval_count")]
    await t.ordinary(model)
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--repo", required=True, type=Path)
    parser.add_argument("--model", default="qwen3:14b")
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    logging.disable(logging.CRITICAL)
    repo = args.repo.resolve()
    sys.path.insert(0, str(repo / "worker"))
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import kaliv_tankeprove3 as t

    sha = t.ref(repo)
    print(f"Prøver {sha} med {args.model}")
    report = {"sha": sha, "model": args.model, "tid": time.strftime("%Y-%m-%d %H:%M:%S"),
              "ollama_startet": versions(), **asyncio.run(trial(t, args.model))}
    args.out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    def load(item):
        return (item["ollama"] or {}).get("indlæs_s")

    print("\n===== SAMLET")
    for item in report["skift"]:
        print(f"indlæsning: tankerute {load(item['tankerute'])} s, almindelig chat bagefter {load(item['almindelig'])} s"
              f"   (fejl: {item['tankerute']['fejl'] or item['almindelig']['fejl'] or 'ingen'})")
    s = report["samlet"]
    print(f"ti ture: svar {s['med_svar']}/{s['ture']}   forkert sprog {s['forkert_sprog']}   17+25 rigtigt {s['regning_42']}   "
          f"fejl {s['fejl']}   median {s['median_sekunder']:.1f} s   længste {s['længste']} s")
    print(f"for lang tekst afvist: {'ja' if report['for lang tekst'] == 400 else 'NEJ'} ({report['for lang tekst']})")
    print(f"stopper ved fuldt vindue: {'ja' if report['fuldt vindue'][1] == 'length' else 'NEJ'} {report['fuldt vindue']}")
    print(f"stopper ved svargrænsen: {'ja' if report['svargrænse'][1:] == ['length', 50] else 'NEJ'} {report['svargrænse']}")
    print("Ollama startet (tid, version):")
    for line in report["ollama_startet"][-12:] or ["fandt ingen log"]:
        print(f"  {line}")
    print(f"RAPPORT: {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
