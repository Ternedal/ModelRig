#!/usr/bin/env python3
"""What window does the ordinary chat get, and what would the thinking route's window cost it?

Talks to Ollama on this machine only. Changes no setting and no file but the report;
it loads one model with different windows and leaves it loaded as the ordinary chat does.
All text is made up. A trial, not a release gate.
"""
from __future__ import annotations

import argparse
import json
import os
import statistics
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

BASE = "http://127.0.0.1:11434"
THINKING = 12288
OPEN = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def ask(path: str, body: dict | None = None) -> dict:
    data = None if body is None else json.dumps(body).encode()
    request = urllib.request.Request(BASE + path, data=data, headers={"Content-Type": "application/json"})
    with OPEN.open(request, timeout=300) as answer:
        return json.loads(answer.read() or b"{}")


def loaded(model: str) -> dict:
    for item in ask("/api/ps").get("models", []):
        if model in (item.get("name"), item.get("model")):
            size, vram = item.get("size", 0), item.get("size_vram", 0)
            return {"vindue": item.get("context_length"), "gb": round(size / 1e9, 1),
                    "på_gpu_procent": round(100 * vram / size) if size else None}
    return {}


def gpu() -> str:
    try:
        return subprocess.run(["nvidia-smi", "--query-gpu=index,memory.used,memory.total", "--format=csv,noheader"],
                              capture_output=True, text=True, timeout=20).stdout.strip().replace("\n", " | ")
    except (OSError, subprocess.SubprocessError):
        return "ukendt"


def chat(model: str, window: int | None, messages: list | None = None, words: int = 120, shift: bool | None = None) -> dict:
    body: dict = {"model": model, "stream": False, "think": False, "keep_alive": "30m",
                  "messages": messages or [{"role": "user", "content": "Fortæl kort om Københavns havn."}],
                  "options": {"num_predict": words, "temperature": 0}}
    if window:
        body["options"]["num_ctx"] = window
    if shift is not None:
        body["shift"] = shift
    started = time.monotonic()
    said = ask("/api/chat", body)
    wrote = said.get("eval_duration", 0) / 1e9
    return {"sekunder": round(time.monotonic() - started, 1), "indlæsning": round(said.get("load_duration", 0) / 1e9, 1),
            "tokens_i_sekundet": round(said.get("eval_count", 0) / wrote, 1) if wrote else None,
            "læste_tokens": said.get("prompt_eval_count"), "svar": (said.get("message") or {}).get("content", "")}


def unload(model: str) -> None:
    ask("/api/generate", {"model": model, "prompt": "", "keep_alive": 0})
    for _ in range(30):
        if not loaded(model):
            return
        time.sleep(1)


def long_talk() -> list:
    """About 7000 tokens in many turns, with the thing to remember in the first."""
    talk = [{"role": "user", "content": "Husk dette: min cykel hedder Karoline."},
            {"role": "assistant", "content": "Det husker jeg."}]
    for number in range(1, 41):
        talk += [{"role": "user", "content": f"Notat {number}: " + "Vejret var gråt, og vi gik en lang tur langs søerne, før vi drak kaffe. " * 6},
                 {"role": "assistant", "content": f"Notat {number} er læst."}]
    return talk + [{"role": "user", "content": "Hvad hedder min cykel? Svar med ét ord."}]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--model", default="qwen3:14b")
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    model = args.model
    about = ask("/api/show", {"model": model})
    if about.get("remote_host") or about.get("remote_model"):
        print("STOP: modellen kører ikke på denne maskine")
        return 2
    report: dict = {"tid": time.strftime("%Y-%m-%d %H:%M:%S"), "model": model, "ollama": ask("/api/version").get("version"),
                    "indstillinger_i_dette_vindue": {k: v for k, v in os.environ.items() if k in (
                        "OLLAMA_CONTEXT_LENGTH", "OLLAMA_NUM_PARALLEL", "OLLAMA_MAX_LOADED_MODELS",
                        "OLLAMA_FLASH_ATTENTION", "OLLAMA_KV_CACHE_TYPE", "OLLAMA_KEEP_ALIVE")},
                    "vinduer": [], "skift": []}
    for name, window in (("som i dag", None), ("12288", THINKING)):
        print(f"Måler {name} ...", flush=True)
        unload(model)
        empty = gpu()
        first = chat(model, window)
        state, full = loaded(model), gpu()
        warm = [chat(model, window) for _ in range(3)]
        memory = chat(model, window, long_talk(), words=20)
        report["vinduer"].append({
            "navn": name, **state, "gpu_før": empty, "gpu_efter": full, "indlæsning_kold": first["indlæsning"],
            "tokens_i_sekundet": statistics.median(w["tokens_i_sekundet"] or 0 for w in warm),
            "lang_samtale": memory, "husker_første_besked": "karoline" in memory["svar"].lower()})
    # The model is now loaded as the thinking route leaves it. What does the ordinary chat pay?
    for number in range(1, 4):
        print(f"Skift {number} af 3 ...", flush=True)
        chat(model, THINKING, shift=False)
        same = chat(model, THINKING)
        chat(model, THINKING, shift=False)
        today = chat(model, None)
        report["skift"].append({"som i dag": today["indlæsning"], "12288": same["indlæsning"]})
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n===== SAMLET  (Ollama {report['ollama']}, {model})")
    print(f"indstillinger: {report['indstillinger_i_dette_vindue'] or 'ingen sat'}")
    for item in report["vinduer"]:
        print(f"{item['navn']:<10} vindue {item['vindue']}   {item['gb']} GB, {item['på_gpu_procent']} % på GPU   "
              f"{item['tokens_i_sekundet']} tokens/s   kold indlæsning {item['indlæsning_kold']} s")
        print(f"           GPU tom: {item['gpu_før']}   fyldt: {item['gpu_efter']}")
        print(f"           lang samtale: læste {item['lang_samtale']['læste_tokens']} tokens, husker første besked: "
              f"{'ja' if item['husker_første_besked'] else 'NEJ'}  ({item['lang_samtale']['svar'].strip()[:60]})")
    for item in report["skift"]:
        print(f"indlæsning efter tankeruten: som i dag {item['som i dag']} s, med 12288 {item['12288']} s")
    print(f"RAPPORT: {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
