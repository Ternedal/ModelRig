"""U4-P2a: it is Kaliv who answers a question to the documents.

The model got one English line about the context and nothing about who it is. The person chosen on
the rig, or else the app's own instructions, comes before that line now. The endpoints, the store
and the person registry are the real ones; what the rig's model would be sent is read off the wire.

    PYTHONPATH=worker python tests/worker_rag_persona.py
"""
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "tests"), str(ROOT / "worker")]
os.environ["MODELRIG_DB"] = os.path.join(tempfile.mkdtemp(prefix="rag_persona_"), "docs.db")

import worker_cloud_identity as identity  # noqa: E402  (its registry and its recorder)

wire = identity.wire
oc = wire.oc
RULE = "Answer using ONLY the provided context. If the answer is not in the context, say you don't know."
APP, HERS = "Du er Kaliv. CLIENT 4410", "Du er Alva. PERSON 9127"
QUESTION = "hvor er cyklen"
CONTEXT = {"role": "user", "content": f"Context:\n[noter] Cyklen er i skuret.\n\nQuestion: {QUESTION}"}
passed = failed = 0


def check(cond, msg):
    global passed, failed
    passed, failed = passed + bool(cond), failed + (not cond)
    print(f"  {'PASS' if cond else 'FAIL'}: {msg}")


async def one_place(text, model=None):
    return [1.0, 0.0] if "cykl" in text.lower() else [0.0, 1.0]


async def places(texts, model=None):
    return [await one_place(t) for t in texts]


def asked(client, route, question=QUESTION, **body):
    wire.sent.clear()
    resp = client.post(route, json={"query": question, "model": "hermes3:8b", **body})
    check(resp.status_code == 200, f"answered ({resp.status_code})")
    return [r["body"]["messages"] for r in wire.sent], resp.text


def run():
    embed, embed_many, oc.embed, oc.embed_many = oc.embed, oc.embed_many, one_place, places
    oc.httpx.AsyncClient = wire.client_factory
    try:
        client = wire.TestClient(wire.MAIN.app)
        client.post("/rag/ingest", json={"documents": [{"text": "Cyklen er i skuret.", "source": "noter"}]})
        routes = ("/rag/chat", "/rag/query")
        for route in routes:
            print(f"== {route}, nobody chosen")
            for body, system in (({"system": APP}, f"{APP}\n\n{RULE}"), ({"system": f" {APP}\n"}, f"{APP}\n\n{RULE}"),
                                 ({}, RULE), ({"system": None}, RULE), ({"system": "  "}, RULE)):
                got, _ = asked(client, route, **body)
                check(got == [[{"role": "system", "content": system}, CONTEXT]], f"{body or 'an older app'}")
            got, text = asked(client, route, question="hvad er klokken", system=APP)
            check(got == [] and "Jeg kan ikke finde noget relevant" in text, "nothing found: no model is asked, as before")
        identity.choose_person(HERS)
        for route in routes:
            print(f"== {route}, a person chosen on the rig")
            for body in ({"system": APP}, {}):
                got, _ = asked(client, route, **body)
                check(got == [[{"role": "system", "content": f"{HERS}{identity.LANGUAGE}\n\n{RULE}"}, CONTEXT]],
                      f"she answers, and the rule stands last ({sorted(body)})")
    finally:
        oc.embed, oc.embed_many, oc.httpx.AsyncClient = embed, embed_many, wire.real_client


if __name__ == "__main__":
    run()
    print(f"rag persona: {passed} passed, {failed} failed")
    sys.exit(1 if failed or not passed else 0)
