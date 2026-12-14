#!/usr/bin/env python3
"""Rig probe for the Ollama egress lock: when does each path refuse, and when does it recover?

The rig gate and the conditions before activation (docs/security/OLLAMA_EGRESS_LOCK.md) ask
for refusal and recovery to be *observed* on both paths to Ollama: after each break of the
barrier, after a reboot, after an Ollama update. Typing one request by hand after each step
gives one data point and no times. This probe samples continuously and writes down every
sample, so "refused within 150 s" and "admitted again after the next pass" become measured
numbers with a file behind them.

Run it on the rig itself (everything it talks to is 127.0.0.1), start it BEFORE the step you
want to observe, type a label and press Enter at the moment you make the change, and stop it
with Ctrl+C when both paths have recovered:

    $env:MODELRIG_TOKEN = '<device token>'
    python scripts\\ollama_egress_refusal_probe.py --model qwen3:14b

Three things are sampled:

  admission      GET  <worker>/internal/ollama-egress/admission
                 The worker's own verdict, the one it asks before every request to Ollama. No
                 inference, no token.
  backend_chat   POST <backend>/api/v1/chat, one synthetic turn (the backend path).
  worker_query   POST <backend>/api/v1/rag/query with synthesize off (the worker path): one
                 embedding request through the worker's Ollama client. It asks for nothing
                 back (top_k 1, min_score 1.0), so no document text enters the evidence file.

What this is NOT:

  * Not the app's screen. Rig gate item 9 asks for the worker path through the app; a person
    does that. This probe measures the same admission from the API.
  * Not a pass or a fail. It records states and times; the gate is judged by a person.
  * Not free of side effects. backend_chat is a real chat turn: when admitted, the model
    answers a few tokens, and whatever the appliance does for every chat turn (memory read or
    write, when those flags are on) happens for this one too. Use --no-backend-chat to leave it
    out. No model output is stored, only its length.

"admitted" on a request path means more than HTTP 200: the reply has the shape of that
route's completed work (a finished assistant message that shows generated tokens; a query
result, which the worker only returns after the embedding request came back). A 200 in any
other shape is recorded as "other" and is never counted as a recovery. It is still what the
rig answered, not a look inside Ollama.

"lock_off" means the worker reports the lock as not required. Every request is then admitted
whatever the firewall does; an "admitted" in that state says nothing about the barrier.

The device token is read from MODELRIG_TOKEN or --token-file, never from the command line.
With --pair the probe pairs itself over the loopback pairing API, which leaves a paired device
named "egress-lock-probe" in the rig's device list.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

SCHEMA = "kaliv-ollama-egress-refusal-probe/v1"
ADMISSION_SCHEMA = "kaliv-ollama-egress-admission/v2"
ADMISSION_PATH = "/internal/ollama-egress/admission"
PROMPT = "Svar kun med ordet ok."  # synthetic and fixed; never anything from a conversation
LOCK_CODE = "egress_lock_unverified"
MODEL_CODES = ("model_not_local", "model_not_installed", "model_unverified", "model_cloud_tagged")
PROBES = ("admission", "backend_chat", "worker_query")
MAX_REPLY = 1024 * 1024
MAX_DETAIL = 300

ADMITTED = "admitted"
REFUSED_LOCK = "refused_lock"
REFUSED_MODEL = "refused_model"
LOCK_OFF = "lock_off"
UNREACHABLE = "unreachable"
OTHER = "other"


class ProbeError(ValueError):
    pass


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise ProbeError("redirected; the probe talks to the address it was given and nowhere else")


def loopback_base(raw: str, what: str) -> str:
    """Exactly http://127.0.0.1:<port>: the probe carries a device token and reads an endpoint
    that only answers on loopback, so it runs on the rig and talks to nothing else."""
    try:
        url = urlsplit(raw.strip())
        port = url.port
    except ValueError as exc:
        raise ProbeError(f"{what} is not a URL: {raw}") from exc
    if (url.scheme != "http" or url.hostname != "127.0.0.1" or port is None or url.username
            or url.path not in ("", "/") or url.query or url.fragment):
        raise ProbeError(f"{what} must be http://127.0.0.1:<port>, got {raw}")
    return f"http://127.0.0.1:{port}"


def _short(value: object) -> str | None:
    if not isinstance(value, str) or not value:
        return None
    return value if len(value) <= MAX_DETAIL else value[:MAX_DETAIL] + "..."


def _json_object(body: bytes | None) -> dict | None:
    if not body:
        return None
    try:
        doc = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return None
    return doc if isinstance(doc, dict) else None


def _refusal_code(doc: dict | None) -> tuple[str | None, str | None]:
    """(code, detail) of a refusal body, in either shape Kaliv uses.

    The backend's guard, and the worker from #2573 on, answer
    {"error": ..., "reason": <code>, "detail": <why>}. The worker in 2.0.21 answers
    502 {"detail": "<code>: <why>; nothing was sent to Ollama"}.
    """
    if doc is None:
        return None, None
    known = (LOCK_CODE, *MODEL_CODES)
    reason = doc.get("reason")
    if isinstance(reason, str) and reason in known:
        return reason, _short(doc.get("detail"))
    detail = doc.get("detail")
    if isinstance(detail, str):
        for code in known:
            if detail.startswith(code + ":"):
                return code, _short(detail[len(code) + 1:].strip())
    return None, None


def _is_count(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


def chat_reply(doc: dict | None) -> tuple[dict | None, str | None]:
    """(evidence, None) when a 200 from /api/v1/chat is a finished chat reply that shows
    generation, otherwise (None, why not).

    A 200 is a status, not a chat. This asks for the shape Ollama answers a completed
    non-streaming chat with: no error, done true, an assistant message with text content, and
    some sign that tokens were generated (text, thinking text, or eval_count). With eight
    tokens to spend a thinking model can end with empty content, which is why eval_count and
    thinking count as that sign.
    """
    if doc is None:
        return None, "a 200 that is not one JSON object"
    if "error" in doc:
        return None, "a 200 that carries an error"
    message = doc.get("message")
    if (doc.get("done") is not True or not isinstance(message, dict) or message.get("role") != "assistant"
            or not isinstance(message.get("content"), str)):
        return None, "a 200 that is not a finished chat reply"
    content, thinking = message["content"], message.get("thinking")
    eval_count = doc.get("eval_count") if _is_count(doc.get("eval_count")) else None
    if not (content.strip() or (isinstance(thinking, str) and thinking.strip()) or eval_count):
        return None, "a 200 chat reply that shows no generated token"
    return {"reply_characters": len(content), "eval_count": eval_count}, None


def query_reply(doc: dict | None) -> tuple[dict | None, str | None]:
    """(evidence, None) when a 200 from /api/v1/rag/query is a query result, otherwise
    (None, why not). The worker embeds the query before it does anything else, so its result
    shape is only reached after the embedding request came back. Only the number of matches
    is kept; with min_score 1.0 that is normally zero."""
    if doc is None:
        return None, "a 200 that is not one JSON object"
    if "error" in doc:
        return None, "a 200 that carries an error"
    matches = doc.get("matches")
    if not isinstance(matches, list) or not all(isinstance(m, dict) for m in matches):
        return None, "a 200 that is not a query result"
    return {"matches": len(matches)}, None


def classify_request(status: int | None, body: bytes | None, error: str | None, success) -> dict:
    """One chat or query sample -> {"state", "status", "reason", "detail", ...evidence}.

    "admitted" needs more than a 200: ``success`` (chat_reply or query_reply) must recognise
    the body as that route's completed work. A 200 it does not recognise is "other": an error
    in a 200, an empty object, a page from something else that answered on the port. Only a
    403 or a 502 whose body names a known code is a refusal. Every other answer is "other"
    and proves nothing either way.
    """
    if status is None:
        return {"state": UNREACHABLE, "status": None, "reason": None, "detail": _short(error)}
    if status == 200:
        evidence, why_not = success(_json_object(body))
        if evidence is None:
            return {"state": OTHER, "status": 200, "reason": None, "detail": why_not}
        return {"state": ADMITTED, "status": 200, "reason": None, "detail": None, **evidence}
    if status in (403, 502):
        code, detail = _refusal_code(_json_object(body))
        if code == LOCK_CODE:
            return {"state": REFUSED_LOCK, "status": status, "reason": code, "detail": detail}
        if code is not None:
            return {"state": REFUSED_MODEL, "status": status, "reason": code, "detail": detail}
    doc = _json_object(body) or {}
    return {"state": OTHER, "status": status, "reason": None,
            "detail": _short(doc.get("error")) or _short(doc.get("detail"))}


def classify_admission(status: int | None, body: bytes | None, error: str | None) -> dict:
    """The worker's admission endpoint -> the same record shape, plus the mode it reports."""
    if status is None:
        return {"state": UNREACHABLE, "status": None, "reason": None, "detail": _short(error), "mode": None}
    doc = _json_object(body)
    if status != 200 or doc is None or doc.get("schema") != ADMISSION_SCHEMA or not isinstance(doc.get("admitted"), bool):
        return {"state": OTHER, "status": status, "reason": None,
                "detail": "not an admission verdict", "mode": None}
    mode = doc.get("mode") if isinstance(doc.get("mode"), str) else None
    detail = _short(doc.get("reason"))
    admitted = doc["admitted"]
    if mode == "off" and admitted:
        # Admitted because nothing is required. Never to be read as "the barrier is verified".
        return {"state": LOCK_OFF, "status": 200, "reason": None, "detail": detail, "mode": mode}
    if mode == "required" and admitted:
        return {"state": ADMITTED, "status": 200, "reason": None, "detail": detail, "mode": mode}
    if mode in ("required", "invalid") and not admitted:
        return {"state": REFUSED_LOCK, "status": 200, "reason": LOCK_CODE, "detail": detail, "mode": mode}
    return {"state": OTHER, "status": 200, "reason": None,
            "detail": "an admission verdict this probe does not know", "mode": mode}


def summarize(records: list[dict], interval: float, chat_interval: float) -> dict:
    """Transitions per probe, and for each mark (until the next mark):

      first_refusal_after_seconds  from the mark to the first refused sample;
      readmitted_after_seconds     from the mark to the first admitted sample that follows a
                                   refusal, whether that refusal began after the mark (the
                                   mark is the break) or before it (the mark is the repair);
      refused_for_seconds          from the first sample of that refusal to that admission.

    Times are when a request was sent: a change is seen at the first sample after it happened,
    so a figure can be late by up to the gap between two samples. The largest gap that
    actually occurred is reported per probe.
    """
    out: dict = {"schema": SCHEMA, "probes": {}, "marks": [],
                 "configured_interval_seconds": {"admission": interval, "backend_chat": chat_interval,
                                                 "worker_query": chat_interval}}
    samples = {name: sorted((r for r in records if r.get("probe") == name), key=lambda r: r["mono"])
               for name in PROBES}
    for name, rows in samples.items():
        counts: dict[str, int] = {}
        transitions = []
        previous = None
        for row in rows:
            counts[row["state"]] = counts.get(row["state"], 0) + 1
            if previous is not None and row["state"] != previous["state"]:
                transitions.append({"t": row["t"], "mono": row["mono"], "from": previous["state"],
                                    "to": row["state"], "reason": row.get("reason"),
                                    "detail": row.get("detail")})
            previous = row
        gaps = [b["mono"] - a["mono"] for a, b in zip(rows, rows[1:])]
        out["probes"][name] = {"samples": len(rows), "states": counts, "transitions": transitions,
                               "max_gap_seconds": round(max(gaps), 1) if gaps else None}
    marks = sorted((r for r in records if "mark" in r), key=lambda r: r["mono"])
    for index, mark in enumerate(marks):
        until = marks[index + 1]["mono"] if index + 1 < len(marks) else float("inf")
        entry: dict = {"mark": mark["mark"], "t": mark["t"], "mono": mark["mono"], "probes": {}}
        for name, rows in samples.items():
            window = [r for r in rows if mark["mono"] <= r["mono"] < until]
            before = [r for r in rows if r["mono"] < mark["mono"]]
            state_before = before[-1]["state"] if before else None
            refused = next((r for r in window if r["state"] == REFUSED_LOCK), None)
            # The refusal that a recovery ends may have begun before this mark (the mark is
            # the repair) or after it (the mark is the break).
            streak_start = None
            if state_before == REFUSED_LOCK:
                for earlier in reversed(before):
                    if earlier["state"] != REFUSED_LOCK:
                        break
                    streak_start = earlier["mono"]
                readmitted = next((r for r in window if r["state"] == ADMITTED), None)
            elif refused is not None:
                streak_start = refused["mono"]
                readmitted = next((r for r in window if r["mono"] > refused["mono"] and r["state"] == ADMITTED), None)
            else:
                readmitted = None
            entry["probes"][name] = {
                "state_before": state_before,
                "samples_after": len(window),
                "first_refusal_after_seconds": None if refused is None else round(refused["mono"] - mark["mono"], 1),
                "refusal_detail": None if refused is None else refused.get("detail"),
                "readmitted_after_seconds": None if readmitted is None else round(readmitted["mono"] - mark["mono"], 1),
                "refused_for_seconds": None if readmitted is None or streak_start is None
                else round(readmitted["mono"] - streak_start, 1),
            }
        out["marks"].append(entry)
    return out


class Rig:
    """The three requests. No proxy from the environment, no redirects, loopback only."""

    def __init__(self, backend: str, worker: str, token: str, model: str, timeout: float):
        self.backend = loopback_base(backend, "--backend")
        self.worker = loopback_base(worker, "--worker")
        self.token = token
        self.model = model
        self.timeout = timeout
        self._open = build_opener(ProxyHandler({}), _NoRedirect()).open

    def _send(self, request: Request, timeout: float) -> tuple[int | None, bytes | None, str | None, int]:
        started = time.monotonic()
        try:
            with self._open(request, timeout=timeout) as response:
                status, body = response.status, response.read(MAX_REPLY + 1)
        except HTTPError as exc:
            status, body = exc.code, exc.read(MAX_REPLY + 1)
        except (URLError, OSError, ProbeError) as exc:
            reason = getattr(exc, "reason", exc)
            return None, None, f"{type(reason).__name__}: {reason}", int((time.monotonic() - started) * 1000)
        return status, body[:MAX_REPLY], None, int((time.monotonic() - started) * 1000)

    def _post(self, path: str, payload: dict) -> Request:
        request = Request(self.backend + path, data=json.dumps(payload).encode("utf-8"), method="POST")
        request.add_header("Content-Type", "application/json")
        request.add_header("Authorization", "Bearer " + self.token)
        return request

    def admission(self) -> dict:
        status, body, error, ms = self._send(Request(self.worker + ADMISSION_PATH), min(self.timeout, 10.0))
        return {**classify_admission(status, body, error), "elapsed_ms": ms}

    def backend_chat(self) -> dict:
        payload = {"model": self.model, "stream": False, "options": {"num_predict": 8},
                   "messages": [{"role": "user", "content": PROMPT}]}
        status, body, error, ms = self._send(self._post("/api/v1/chat", payload), self.timeout)
        return {**classify_request(status, body, error, chat_reply), "elapsed_ms": ms}

    def worker_query(self) -> dict:
        payload = {"query": PROMPT, "top_k": 1, "synthesize": False, "min_score": 1.0}
        status, body, error, ms = self._send(self._post("/api/v1/rag/query", payload), self.timeout)
        return {**classify_request(status, body, error, query_reply), "elapsed_ms": ms}

    def pair(self) -> str:
        """Pair over the loopback pairing API (loopback callers need no admin key)."""
        def post(path: str, payload: dict) -> dict:
            request = Request(self.backend + path, data=json.dumps(payload).encode("utf-8"), method="POST")
            request.add_header("Content-Type", "application/json")
            status, body, error, _ = self._send(request, 10.0)
            doc = _json_object(body)
            if status != 200 or doc is None:
                raise ProbeError(f"pairing failed at {path} (status {status}, {error or 'no JSON object'})")
            return doc
        code = post("/api/v1/pair/start", {}).get("code")
        token = post("/api/v1/pair/claim", {"device_name": "egress-lock-probe", "code": code}).get("token")
        if not isinstance(token, str) or not token:
            raise ProbeError("pairing answered without a token")
        return token


def read_token(token_file: str | None) -> str | None:
    if token_file:
        text = Path(token_file).read_text(encoding="utf-8-sig").strip()
        return text or None
    return (os.environ.get("MODELRIG_TOKEN") or "").strip() or None


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _describe(record: dict) -> str:
    text = record["state"]
    if record.get("status") not in (None, 200):
        text += f" ({record['status']})"
    if record.get("detail"):
        text += f": {record['detail']}"
    return text


class Session:
    """The evidence file. Every record is written and synced at once, so a reboot or a crash
    loses nothing that was observed. Safe to use from several threads."""

    def __init__(self, out_path: Path, echo=print, clock=time.monotonic):
        self.records: list[dict] = []
        self._clock = clock
        self._started = clock()
        self._echo = echo
        self._last: dict[str, str] = {}
        self._lock = threading.Lock()
        self._handle = out_path.open("a", encoding="utf-8")

    def _write(self, record: dict) -> None:
        self.records.append(record)
        self._handle.write(json.dumps(record, ensure_ascii=False) + "\n")
        self._handle.flush()
        os.fsync(self._handle.fileno())

    def mark(self, label: str) -> None:
        label = label.strip()
        if not label:
            return
        with self._lock:
            record = {"schema": SCHEMA, "t": _now(), "mono": round(self._clock() - self._started, 3),
                      "mark": label[:MAX_DETAIL]}
            self._write(record)
            self._echo(f"  {record['t']}  MARK          {record['mark']}")

    def sample(self, name: str, probe) -> None:
        # Stamped when the request is SENT: that is the moment the rig decided.
        at, stamp = round(self._clock() - self._started, 3), _now()
        result = probe()
        with self._lock:
            record = {"schema": SCHEMA, "t": stamp, "mono": at, "probe": name, **result}
            self._write(record)
            if self._last.get(name) != record["state"]:
                self._echo(f"  {stamp}  {name:<13} {self._last.get(name, 'start')} -> {_describe(record)}")
                self._last[name] = record["state"]

    def close(self) -> None:
        with self._lock:
            self._handle.close()


def _sampler(session: Session, stop: threading.Event, name: str, probe, every: float) -> None:
    while not stop.is_set():
        began = time.monotonic()
        session.sample(name, probe)
        stop.wait(max(0.0, every - (time.monotonic() - began)))


def start(rig: Rig, session: Session, stop: threading.Event, *, interval: float, chat_interval: float,
          backend_chat: bool, worker_query: bool) -> list[threading.Thread]:
    """One thread per probe, so a slow chat turn (a cold model, a daemon that is restarting)
    never delays the admission samples or the other path."""
    plan = [("admission", rig.admission, interval)]
    if backend_chat:
        plan.append(("backend_chat", rig.backend_chat, chat_interval))
    if worker_query:
        plan.append(("worker_query", rig.worker_query, chat_interval))
    threads = [threading.Thread(target=_sampler, args=(session, stop, name, probe, every), daemon=True)
               for name, probe, every in plan]
    for thread in threads:
        thread.start()
    return threads


def _read_marks(session: Session) -> None:
    for line in sys.stdin:
        session.mark(line)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--backend", default="http://127.0.0.1:8080", help="the backend, on loopback")
    parser.add_argument("--worker", default="http://127.0.0.1:8099", help="the worker, on loopback")
    parser.add_argument("--model", required=True, help="an installed local model for the backend chat turn")
    parser.add_argument("--token-file", help="a file holding the device token (default: MODELRIG_TOKEN)")
    parser.add_argument("--pair", action="store_true",
                        help="pair over loopback when no token is given (adds a device named egress-lock-probe)")
    parser.add_argument("--interval", type=float, default=5.0, help="seconds between admission samples")
    parser.add_argument("--chat-interval", type=float, default=15.0,
                        help="seconds between samples of the two request paths")
    parser.add_argument("--duration", type=float, help="stop after this many seconds (default: until Ctrl+C)")
    parser.add_argument("--timeout", type=float, default=60.0, help="seconds to wait for one request")
    parser.add_argument("--no-backend-chat", action="store_true", help="do not send chat turns")
    parser.add_argument("--no-worker-query", action="store_true", help="do not send worker queries")
    parser.add_argument("--out", help="evidence file (JSON lines); default: a new file in the current directory")
    args = parser.parse_args(argv)
    if args.interval < 1 or args.chat_interval < args.interval:
        parser.error("--interval must be at least 1 s and --chat-interval at least --interval")

    try:
        token = read_token(args.token_file)
        rig = Rig(args.backend, args.worker, token or "", args.model, args.timeout)
        if token is None and args.pair:
            rig.token = rig.pair()
            print("  paired over loopback as 'egress-lock-probe'")
        elif token is None and not (args.no_backend_chat and args.no_worker_query):
            print("No device token: set MODELRIG_TOKEN, pass --token-file, or pass --pair.", file=sys.stderr)
            return 2
    except (ProbeError, OSError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2

    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    out_path = Path(args.out) if args.out else Path(f"ollama-egress-refusal-probe-{stamp}.jsonl")
    session = Session(out_path)
    stop = threading.Event()
    print(f"Writing every sample to {out_path}")
    print("Type a label and press Enter at the moment you change something. Ctrl+C stops.")
    threads = start(rig, session, stop, interval=args.interval, chat_interval=args.chat_interval,
                    backend_chat=not args.no_backend_chat, worker_query=not args.no_worker_query)
    threading.Thread(target=_read_marks, args=(session,), daemon=True).start()
    try:
        stop.wait(args.duration)
    except KeyboardInterrupt:
        print("  stopped by the operator")
    stop.set()
    for thread in threads:
        thread.join(args.timeout + 15)
    session.close()
    summary = summarize(session.records, args.interval, args.chat_interval)
    summary_path = out_path.with_suffix(".summary.json")
    summary_path.write_text(json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps(summary, indent=2, ensure_ascii=False))
    print(f"\nSamples: {out_path}\nSummary: {summary_path}")
    print("This is a record of what was observed, not a pass. A change is seen at the first sample after it;")
    print("max_gap_seconds per probe says how late that can have been.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
