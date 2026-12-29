# C15 — Authoritative cognitive cycle / inner-monologue boundary

Status: draft, isolated, `production_activation=false`.

C15 turns the earlier state and ThoughtEngine contracts into one bounded cognitive
cycle. It deliberately keeps the architectural split:

> **Kaliv owns continuity. The model supplies cognition.**

The ThoughtEngine is therefore an external, replaceable inner-monologue engine,
not SelfState, identity, durable memory, a scheduler, or an executor.

## Cycle

```text
PersistentSelfState
  + exact WorldState
  + bounded CognitiveWorkspace
  + PersonalitySnapshot
  + selected Memory 4 refs
  + optional EmbodimentState ref
  + ephemeral CognitiveProfile
        |
        v
authoritative binding + canonical refs
        |
        v
ThoughtRequest
        |
        +---- bounded materialized CognitiveContextPacket ----+
        |                                                     |
        v                                                     v
             replaceable external ThoughtEngine / LLM
                              |
                              v
                       ThoughtProposal
                              |
                              v
                 immutable CognitiveCycleReceipt
```

The reference-only ThoughtRequest remains the auditable contract. The ephemeral
ContextPacket solves a separate runtime problem: the external model needs the
bounded materialized state it is supposed to reason about, not only opaque hashes.

### What the model reads

`OllamaThoughtEngine` puts the packet in the prompt as `context`. Until
27 December 2026 it received the packet and left it out, so the model saw refs
and hashes only.

- **One turn to answer.** When the plan selected exactly one user turn, the
  packet carries it as `reply_to` (words and evidence ref). It is the turn C23-A
  binds the answer to. Newer words that wait for their own cycle are background.
  With none or several user turns selected there is no `reply_to`, and no
  guidance is created.
- **A copy, without what only Kaliv can use.** Unselected workspace candidates,
  ids and the reference-only request are left out. The packet and the refs bound
  to it are unchanged.
- **Size.** Prompt and answer share a budget of 12288 tokens, or less if the
  profile says less. 256 of them are for the template and at least 2048 for the
  answer. The answer gets what the prompt left, up to 4096, reasoning included,
  and is refused if it reaches that. The same budget holds for a request without
  a context: it is refused if it is too long. The prompt is counted in UTF-8
  bytes, because a token stands for at least one byte in the tokenizers local
  models use. Too much context loses, in this order: the memory
  refs, the embodiment ref (the model cannot look either up), the episode outline,
  the oldest observations, the least salient workspace entries, the
  present context, continuity, self state. `reply_to` is never left out; if it
  does not fit, the call is refused before the model is asked.
- **The window is the model's own.** The call does not ask for a window, so the
  thinking route and the ordinary chat share the loaded model. Asking for another
  size loads it again, both ways. Ollama's window must therefore be at least 12288
  (`CONTEXT` in `ollama ps`); in a smaller one long prompts and answers are
  refused, not cut. In a larger one the budget above still holds: the call sends
  the answer's limit, and an answer for which Ollama counts more tokens than the
  budget, or gives no count, is refused.
- **Ollama does not cut the prompt either.** The call sends `truncate: false` and
  `shift: false`. Ollama 0.40.26 then refuses a prompt that is too long, counted
  with the model's own tokenizer and template. An answer counts as finished only
  if `done` is true and `done_reason` is `"stop"`: `"length"` means that the room
  or the limit ran out, and a missing reason that the connection to the model was
  lost. A key that appears twice is refused. This was read in the source of 0.40.26 and tried on the rig on 29 December 2026: a prompt that
  was too long got status 400, and a full window and a reached limit both gave
  `"length"`. In 0.40.16 a different `shift` also loads the model again, so there
  the two routes do not share it. For an Ollama that ignores these fields there is no such guarantee: the byte count is a careful estimate,
  since a tokenizer may rewrite the text first and make it longer. Check the
  version on the rig before private use, and that Ollama's own request log is
  off, because it stores whole prompts.
- **Profiles.** With `context_capacity_tokens` below about 6600 a cycle that
  answers a user cannot run: the instructions alone take more. At 8192 little
  background fits. Use 12288 or more, for both profiles in a model swap.
- **The longest turn.** A turn holds at most 2048 characters. At 12288 there is
  room for about 5450 bytes of it, counted as UTF-8 in JSON, once all background
  is left out; a little more when the refs are short. The longest Danish turn takes
  4096 and is tested through the whole cycle with 64 memory refs. Bytes decide,
  not the script: from three bytes per character (Chinese, but also Latin letters
  such as U+1E17) a turn is refused from somewhere between 1820 and 1900
  characters, and emoji sooner. This limit is accepted for an experimental route
  that is off by default: the turn is refused before the model is asked, never cut.
- **On this machine.** The call is refused unless the configured Ollama is
  `http://127.0.0.1:<port>`, checked before anything is sent, and then the model
  must be proven local. This applies also when the egress lock is off. It does not
  show that nothing behind that port forwards the text; that is what the model
  proof and the egress barrier are for.
- **Not a control.** The prompt says that the context is data. What limits the
  model is the authority below.

### Language and time

When `reply_to` is present, the prompt also says: write in the language of the
turn, answer a statement too, and leave out what is not needed. A cycle with
nobody waiting does not get these rules. They are wishes to a model, not a
guarantee; nothing in the code checks the language of the answer.

The words were chosen on the rig on 28 December 2026: `qwen3:14b`, Ollama 0.40.26,
the same ten turns, nine in Danish, one in English. Seconds are the median without
the first turn. The language was judged by a word count, and the answers were read.

| Way of asking | Answered | Wrong language | 17 + 25 | Seconds |
|---|---|---|---|---|
| Before | 19 of 20 | 3 | not counted | 25.4 |
| Language rule | 30 of 30 | 0 | 3 of 3 | 24.1 |
| **Language rule, brief (chosen)** | 30 of 30 | 0 | 3 of 3 | 19.6 |
| The same, reasoning off | 30 of 30 | 5 | 2 of 3 | 12.4 |

The first line is from an earlier run the same morning, two rounds and not three.
In that run the language rule answered one Danish turn in English. The samples
are small. The words were laid over main (`804164b2`) by a trial script; the code
as it stands here has not itself been run on the rig. The longest single turn with the chosen words took 41.8 seconds.

Reasoning stays on, because without it the model fell back to English and got a
sum wrong. The call does not send `think`, so Ollama's default applies.

Until 29 December 2026 the call asked for a window of 12288, while the ordinary
chat had 40960, and each change between them loaded the model again: 8 to 9
seconds for the ordinary chat. Without a window of its own nothing was loaded in
three changes each way. Ten turns were then all answered in the right language,
17 + 25 was right, the median was 19.2 seconds and the longest 32.0. This too was
measured with a trial script over main (`39aa6b1a`), not with the code as it
stands here.

## Authority

The context packet may expose information for cognition. Exposure is not authority.

The ThoughtEngine still cannot:

- activate or rebind a Person Revision;
- mutate or persist SelfState;
- mutate WorldState or the active workspace;
- write Memory 4;
- call tools or Agent 3;
- schedule work;
- actuate BodyRig or VoiceRig;
- claim that a candidate intention was executed.

`ThoughtProposal.actions` and `state_mutations` remain schema-bound empty arrays,
and all proposal authority bits remain false.

## Workspace / attention

C15 implements the C2 workspace contract at runtime.

Candidate attention is deterministic:

1. descending salience;
2. stable `candidate_id` tie-break;
3. at most `max_active`, where 1 <= max_active <= 16.

The complete candidate set is bounded to 256 entries. Selection changes what is
shown as active cognitive material; it does not execute anything.

## Exact state binding

Before the model is called, C15 verifies:

- `SelfState.world_state_ref` is the canonical hash of the exact WorldState;
- `SelfState.workspace_ref` is the canonical hash of the exact workspace;
- `SelfState.personality_state_ref` matches the PersonalitySnapshot;
- the PersonalitySnapshot belongs to the exact active Person Revision;
- the CognitiveProfile is canonical-hash bound into the ThoughtRequest;
- memory refs are bounded and deduplicated;
- the workspace belongs to the request's exact cycle.

A mismatched object fails closed before cognition.

## Model swap

Provider/model identity exists only in `CognitiveProfile`.

Changing the model may therefore change:

- interpretation;
- hypotheses;
- candidate intentions;
- predictions;
- questions;
- response/body intent;
- uncertainty.

It does not change:

- `self_id`;
- `person_id`;
- `person_revision`;
- durable personality authority;
- durable memory authority.

The CycleReceipt records the exact self/person binding before and after cognition
and requires `self_state_unchanged=true`.

## Chain-of-thought boundary

C15 does not persist a raw/private model reasoning trace. The engine is instructed
to return only the bounded structured ThoughtProposal fields. The receipt records:

```text
raw_chain_of_thought_persisted=false
model_state_mutation_applied=false
execution_authority=false
scheduling_authority=false
durable_memory_write_authority=false
production_activation=false
```

The `interpretation`, hypotheses and predictions are bounded product-level
outputs, not a stored hidden reasoning transcript.

## Still missing after C15

C15 deliberately runs one cycle only. Later slices may add separately reviewed:

- Core-owned state transitions after a proposal;
- Memory 4 materialized recall content rather than refs only;
- prediction-resolution feedback into the next cycle;
- body/voice observation refresh;
- a wake-to-first-cycle transition;
- an event-driven continuous cognition supervisor.

None of those are authorized by C15.
