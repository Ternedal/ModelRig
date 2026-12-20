# ModelRig tools

## `modelrig-cli.py` — reference CLI

A dependency-free (stdlib only) client for the ModelRig backend. Useful for
smoke-testing a running stack and as a reference for how the API is used, while
the desktop/Android clients are built locally.

Runs on Python 3.9+, Windows included. Config (server URL + token) is saved to
`~/.modelrig/cli.json` after pairing.

### Commands
```
pair --code XXXX-XXXX [--name NAME]   claim a code, save the token
status                                device + upstream health
doctor [--deep]                       diagnose backend/worker/ollama; --deep round-trips an embedding
rotate                                re-issue this device's token (old one dies)
models                                list model names
chat [--model M] "message"            streaming chat (tokens print as they arrive)
rag-ingest [--source S] [--chunk-size N] [--overlap N] "text"
rag-query [--top-k K] [--no-synth] [--model M] [--source S] "query"
rag-chat [--top-k K] [--model M] [--source S] "query"   streamed RAG answer (sources on stderr)
rag-sources                           list ingested sources + chunk counts
rag-stats                             corpus totals (sources, chunks)
rag-delete --source S                 delete all chunks for a source
devices                               list paired devices
revoke DEVICE_ID                      revoke a device (its token dies)
whoami                                show saved config (token masked)
```
Global: `--url`, `--token`, `--config` override the saved config.

### Example session
```bash
python modelrig-cli.py --url http://192.168.1.10:8080 pair --code 5Z2T-Q7KR
python modelrig-cli.py models
python modelrig-cli.py chat "explain the pairing flow in one sentence"
python modelrig-cli.py rag-ingest --source notes "ModelRig binds 0.0.0.0 for LAN."
python modelrig-cli.py rag-query "what host does it bind?"
python modelrig-cli.py devices
```

### Verified
Exercised end to end by `tests/e2e.py` against the real backend + worker: pair →
models → streaming chat → rag-ingest → rag-query (matches + synthesis) → devices →
revoke → post-revoke auth failure (12/12).

## `nexus_schema_subset_differential.py` — development evidence (X-A05b1)

Not part of the worker and not run by CI. It needs `jsonschema`, which the
worker deliberately does not depend on. It checks that the worker's fail-closed
JSON Schema subset validator never accepts a schema that KalivNexus refuses
(`Draft202012Validator.check_schema`). Fixed seed; see the script's docstring.
