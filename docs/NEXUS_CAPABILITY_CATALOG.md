# Nexus capability catalog in the Control Center (X-A05b1)

Status: **worker part implemented on a branch; no PR yet** (ModelRig WIP is
full). The Go backend route and the desktop Control Center section are slice
X-A05b2. Not released, not run on the rig, not activated.

Decided by Anders on 2026-12-19 (ModelRig #2541; KalivNexus
`docs/PROPOSAL_CAPABILITY_SNAPSHOT.md`, option A): capabilities approved in
KalivNexus are shown as a **catalog**, never as tools. Operator file import,
no network to Nexus, no signing in v0, Control Center only, reviewer identity
shown only there. Manifests are checked by a vendored strict v0.1 validator, so
the worker gets no new dependency.

## What it is not

- Not registered in ToolGate or the code registry (tools.py rule 1).
- Not put in any prompt, system prompt, RAG, memory or other model input.
- Not proof of origin: the hashes prove consistency; the operator's import is
  the trust boundary.

## Operator use on the rig

```powershell
# In KalivNexus: export (writes a new file, never overwrites)
python -m scripts.export_capability_snapshot --database registry.sqlite3 `
  --nexus-commit (git rev-parse HEAD) --output snapshot.json

# In ModelRig\worker: import, inspect, reset
python -m app.nexus_capability_catalog import C:\path\snapshot.json
python -m app.nexus_capability_catalog show
python -m app.nexus_capability_catalog reset --reason "new Nexus database"
```

The catalog lives in `nexus-capability-catalog.db` under the worker data root
(override: `KALIV_NEXUS_CATALOG_DB`).

## Rules the import enforces

| Rule | Behaviour |
|---|---|
| Invariants 1–5 | Same checks as KalivNexus `verify_snapshot`: exact fields, format, `source_id`, `generation`, `generated_at`, `execution == "none"`, hashes, ID bindings, `disabled`, `approved`, strict JSON (duplicate keys, NaN/Infinity, overflow), size ≤ 4 MiB, ≤ 500 entries. |
| Manifest v0.1 | Vendored strict validator. Stricter than JSON Schema in two places: patterns must match the whole string, and `input_schema`/`output_schema` are only checked to be objects (never shown). |
| Invariant 6 | Higher generation replaces; same generation and hash is a no-op; lower, or same with another hash, is refused. Another source needs `reset`. Reset keeps every source's high-water mark. |
| Invariant 7 | Catalog, active source, generation, hash and marks change in one `BEGIN IMMEDIATE` transaction, `synchronous=FULL`, rollback journal. Concurrent imports take turns. |
| Projection | `GET /control-center/nexus-catalog` (loopback). Read-only, never creates the database, re-verifies the stored copy, removes control and bidi characters, never returns `secret_ref` or the schemas, and marks every entry `active: false`. |
