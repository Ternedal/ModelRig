# Nexus capability catalog in the Control Center (X-A05b1)

Status: **X-A05b1 (worker) is merged** (#2644, 2026-12-19). X-A05b2, the Go
backend route and the desktop Control Center section, was merged as #2648 and
reverted by #2652: it changed the DC-L16-sealed `server.go` and
`ControlCenterDialog.kt` without a registered transition, so main's Stage-B
failed. It is re-landed through two registered transitions (Anders 2026-12-20,
#2541 comment 7887516030; see "DC-L16 seal" below). Not released, not run on the
rig, not activated. Android shows nothing (decision: desktop first).

Decided by Anders on 2026-12-19 (ModelRig #2541; KalivNexus
`docs/PROPOSAL_CAPABILITY_SNAPSHOT.md`, option A): capabilities approved in
KalivNexus are shown as a **catalog**, never as tools. Operator file import,
no network to Nexus, no signing in v0, Control Center only, reviewer identity
shown only there. Manifests are checked by a vendored strict v0.1 validator, so
the worker gets no new dependency (Anders, 2026-12-19).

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
| Invariants 1–5 | Same checks as KalivNexus `verify_snapshot`: exact fields, format, `source_id`, `generation`, `generated_at`, `execution == "none"`, hashes, ID bindings, `disabled`, `approved`, strict JSON (duplicate keys, NaN/Infinity, overflow). |
| ModelRig-only limits | Not in Nexus, added as local resource protection: snapshot ≤ 4 MiB, ≤ 500 entries, `generation` ≤ 2^63−1 (a SQLite INTEGER). |
| Manifest v0.1 | Vendored strict validator. Everything it accepts Nexus accepts too: patterns must match the whole string, and `input_schema`/`output_schema` must be valid JSON Schema built from an allowlist of keywords (`type`, `enum`, `const`, `properties`, `required`, `additionalProperties`, `items`, `uniqueItems`, length/size bounds, numeric bounds, `multipleOf`, `title`, `description`, `format`, `default`, `examples`), each checked against the Draft 2020-12 metaschema rules, nesting ≤ 32. Other keywords (`$ref`, `pattern`, `oneOf`, …) are refused although Nexus allows them. |
| Invariant 6 | Higher generation replaces; same generation and hash is a no-op; lower, or same with another hash, is refused. Another source needs `reset`. Reset keeps every source's high-water mark. |
| Invariant 7 | Catalog, active source, generation, hash and marks change in one `BEGIN IMMEDIATE` transaction, `synchronous=FULL`, rollback journal. Concurrent imports take turns. |
| Projection | `GET /control-center/nexus-catalog` (loopback). Read-only, never creates the database, and reads state, stored snapshot and high-water mark in one statement. It shows the catalog only if the stored copy verifies and its source, generation, hash and `generated_at` match the state and the mark (so an older valid snapshot put back is not shown). It removes control and bidi characters, never returns `secret_ref` or the schemas, and marks every entry `active: false`. |

## DC-L16 seal (X-A05b2)

Both files the catalog needs are sealed by DC-L16 and may only move through a
registered transition authorized by Anders:

| File | Transition record | Blob chain |
|---|---|---|
| `backend/internal/httpapi/server.go` | `docs/devcontrol/dc-l16/nexus-catalog-route-transition.json` | `b2164d06…` → `b7e67392…` |
| `desktop/.../ControlCenterDialog.kt` | `docs/devcontrol/dc-l16/nexus-catalog-control-center-transition.json` | `ccf60576…` → `c312d873…` |

The change in each is minimal: one guarded route registration and one section
call. The inventory, implementation-handoff, UI-observer and VisionRig-sensor
contracts (`tests/support/rsi_pilot_*_contract.py`) extend their chains with
these exact links; none of the earlier checks is relaxed. The inventory contract
also binds the source: exactly one registration, GET only, behind `authMW`,
inside the exact opt-in, and the route path nowhere else in the non-test httpapi
sources. Any further change to either file needs a new, reviewed transition.

These contracts run in Stage-B, which does not run on draft PRs. Run them
locally before opening a PR that touches a sealed file.

## Remote boundary and desktop (X-A05b2)

- **Default-off:** the route is mounted only with the exact opt-in
  `KALIV_NEXUS_CATALOG_API=1`. Any other value, unset included, gives 404 even for
  a valid paired token, and the worker is never contacted. The desktop treats 404
  as absence and shows nothing, not even the heading. Activation is Anders'
  separate decision. Before X-A05c, N17 (no deadline on the body) blocked
  activation (ChatGPT review 6431470509, #2653 comment 7891060718); X-A05c
  closes it, but activation still needs its own decision.
- `GET /api/v1/control-center/nexus-catalog` (Bearer, read-only) never forwards
  the worker's bytes. It parses them strictly (duplicate keys refused at any
  level, exact fields and JSON types at every level, integers without float
  rounding up to 2^63−1), validates every value by the producer's rules (IDs,
  UTC times, hosts, hashes, enums, free text without control or format
  characters), and writes a **new closed v1 projection** from those fields.
  `execution` must be `"none"`, `signed` and `production_activation` false and
  every entry `active: false`. Reasons are reduced to safe tokens
  (`provider_error:RuntimeError` becomes `provider_error`). Redirects from the
  worker are refused, not followed. Anything else is a generic 502. Limit 4 MiB.
- Only `X-Request-ID` is passed on to the worker, as on the status route; never
  the query, the Bearer token or other client headers.
- The desktop client applies the same contract again: a strict scanner refuses
  duplicate keys first, then each field must have exactly its JSON type
  (`"false"` is not a boolean), and the same producer rules apply. It never
  follows redirects.
- The desktop section "Godkendt i KalivNexus" shows the catalog with its
  generation, age and import time, says that it shows approval at export time
  and is not signed, and has **no buttons** on the entries. Hosts are plain
  text, never links.
- The reviewer's name is shown only in the Control Center section, but any
  paired client can read it from this API: the token is not desktop-specific.
- **One contract for producer and consumers** (#2648 review P2.2a–c): the
  worker refuses at import what the backend and desktop would refuse, so an
  imported catalog can always be shown.
  - *Display text* (`display_name` ≤ 100, `description` ≤ 1000, `reviewer` ≤ 100
    code points): the worker removes control and format characters, then the
    same rule applies in all three layers to that exact text, with no
    truncation afterwards: at most the limit, no control, format, line or
    paragraph separator characters, and at least one character that is not a
    separator.
  - *Times*: ASCII digits only, years 0001–9999, real dates and times;
    `generated_at`/`imported_at` as `YYYY-MM-DDTHH:MM:SSZ`, `reviewed_at` as
    KalivNexus writes it, `YYYY-MM-DDTHH:MM:SS[.f…]Z` with 1–6 fraction digits.
    One validator (`valid_utc_stamp`, X-A05c N16/N20) checks `generated_at`,
    the stored `imported_at` and the `now=` test seam: an invalid `now=` is refused
    before anything is written, and a corrupted stored `imported_at` makes the
    projection `unavailable` / `stored_state_inconsistent`.
  - *Size*: 4 MiB end to end. The worker refuses a snapshot whose compact
    projection could exceed 4 MiB − 1 KiB once its metadata is at its largest;
    the backend serializes without HTML escaping and checks what it sends; the
    desktop accepts at most 4 MiB of body bytes: a bounded subscriber cancels
    the exchange the moment the body would exceed it (X-A05c). That bounds the
    bytes received, not the process's memory as a whole: buffers, the copy into
    a string, parsing and TCP prefetch come on top.
  - *Deadline* (X-A05c N17): the desktop gives the whole exchange (connect,
    headers and body) one deadline of 15 s; when it expires the caller gets an
    error at once and the exchange is cancelled. The JDK releases the
    connection asynchronously and does not promise when: over HTTP/1.1 (the
    rig's backend) the connection is closed, which a test observes from the
    server side within about a second; over HTTP/2 only the stream would be
    reset (not tested). A non-2xx answer's body is never read: 404 is absence at
    once. A body that ends before its Content-Length is an error even when the
    bytes received are complete, valid JSON.
  - *UTF-8* (X-A05c N15): the desktop checks the raw byte count, then decodes
    strictly (a malformed sequence is refused, never replaced with U+FFFD). An
    unpaired surrogate can still arrive through a JSON `\u` escape; the worker
    refuses one anywhere in a snapshot, keys included (as a catalog error, not a
    crash), and in an operator's reset reason; the display-text rule refuses one
    in Kotlin and Python. Go decodes such an escape to U+FFFD, so it cannot
    pass a surrogate on.
  - *Reasons* are tied to their state: `empty` has `no_snapshot_imported` or
    `catalog_reset_or_empty`; `unavailable` has `stored_snapshot_invalid`,
    `stored_state_inconsistent`, `store_error` or `provider_error`. The desktop
    also enforces 500 entries and a nesting depth of 32 on its own.
  - Residual, accepted (N18): the three runtimes use their own Unicode tables. A
    character whose category differs between Unicode versions can still be
    judged differently. The effect is fail-closed (a catalog that one layer
    refuses is not shown) and display-only.
- `tests/fixtures/nexus_catalog_projection_v1.json` and
  `nexus_catalog_projection_v1_edge.json` (cleaned text, review times without
  and with six fraction digits) are projections produced by the worker; worker
  tests keep them exact, and the Go and desktop tests must accept both as they
  are.
- **Chain test** (X-A05c N19): `nexus_catalog_projection_v1_near_limit.json.gz`
  is the exact body of the worker route's real HTTP response (router and
  FastAPI serialization; only the clock is fixed) for a 500-entry catalog whose
  displayed texts are all at their limits in 4-byte characters and ten long
  hosts per entry. The snapshot is 4,033,374 bytes (limit 4 MiB) and the
  projection about 3.47 MiB (transport limit 4 MiB). The Go test relays it,
  checks that no value changes, and pins its own output in
  `nexus_catalog_backend_v1_near_limit.json.gz`; the desktop test parses that
  output and compares every displayed text with the worker's. Regenerate both
  with `KALIV_REGENERATE_NEXUS_FIXTURES=1`, worker first.
