# Architecture

```
                 poll every 60s (paginated, checkpointed)      webhook (fast path, may drop)
   Mock TMS  ─────────────────────────────────────────────►  Ingest (dedupe on ndr_id)
      ▲                                                              │
      │ idempotent writes (outbox → client → read-back)              ▼
      │                                               Orchestrator: one state machine per shipment
  TMS client                                          opened → collecting ⇄ confirming → resolved
  · 28/min sliding window per key                     side exits: opted_out · closed_abuse · handoff · human
  · Retry-After pause, full-jitter backoff                    │
  · Idempotency-Key = sha256(tenant|ndr|action|payload)       ├─ NLU: safety gate → language → parsers → intents
  · read-before-retry (effect_present)                        │        → Laya (own classifier) → LLM (PII-masked)
  · reconciler for "unknown" outcomes                          ├─ Replies: reviewed native-script templates × brand tone
                                                               ├─ Promise filter on every outbound message
                                                               └─ Event store (timeline) ──► SSE ──► React console
```

## Backend (`backend/app`)
| Module | Responsibility |
|---|---|
| `tms/client.py`, `ratelimit.py`, `idempotency.py`, `registry.py` | One client per API key. Sliding-window limiter (reserve slots for background work), 429 Retry-After pauses the key, exponential backoff with full jitter, pagination, a 24 h pincode cache, `write()` returns `succeeded / verified_after_loss / failed_business / unknown`. |
| `agent/service.py` | Persistence and side effects. **Outbox row is committed before the HTTP call**, writes are deduped by key, the second-reschedule guard lives here, plus a per-conversation async lock, reminders/handoff, takeover/handback, desk actions and corrections. |
| `agent/orchestrator.py` | Pure state machine: collect → confirm → execute; strikes (3 → handoff); brand rules (allowed actions, tone). |
| `nlu/*` | Deterministic tier. `safety` (STOP, abuse, promise asks, outbound promise check), `lang` (script + Hinglish lexicon + city-state fallback), `dates` (relative days and slots in 4 languages, Sunday and out-of-range handling), `address` (pincode, landmark and line1 in 4 languages; rejects 4/5/7-digit pincodes), `intents` (precedence-ordered lexicons, negation-aware). |
| `nlu/laya` | **Laya**: char + word TF-IDF + calibrated logistic regression. Its threshold is calibrated on validation data (floor 0.6). It abstains below the threshold, never auto-decides opt-out/abuse below 0.9, and never sees addresses. |
| `llm/router.py`, `providers.py` | `ModelRouter` modes: teacher_only / **laya_gated** (default) / student_routed / shadow. One LLM: NVIDIA NIM `nvidia/nemotron-3-ultra-550b-a55b` (OpenAI-compatible, thinking on, temperature 0, reasoning trace discarded) behind a circuit breaker. JSON intent extraction on **masked** text. |
| `privacy/vault.py` | Mask/restore for phone, name, AWB, pincode and address parts; a logging filter scrubs every log record. |
| `replies/` | Templates in en / Hinglish / hi (Devanagari) / ta (Tamil script), friendly and formal tones. |
| `api/eval.py` | The graded hooks, exactly as specified, behind `EVAL_HOOKS_ENABLED`. Each turn is `asyncio.shield`-ed and returns only after the TMS write reaches a final state. It never returns a 500. |
| `api/ops.py`, `metrics.py`, `chat.py`, `webhooks.py` | Console API + SSE, metrics, customer chat + voice, TMS webhook. |
| `api/auth.py`, `quiet.py` | Desk token check (constant-time) for the console API; the IST quiet-hours window for proactive outreach. |
| `workers/` | Poller (checkpointed, waits out quiet hours), reminder/handoff tick (holds reminders and voice calls at night), outbox reconciler, **status sync** (re-reads resolved shipments at background priority; records delivered / RTO and flags drift between our outcome and the TMS). All run in the app's own asyncio loop, so there is no Redis. |

### Why the write path can't double-book
1. The key is deterministic: a retry, restart or duplicate eval message produces the **same** Idempotency-Key, and the TMS dedupes it.
2. The outbox row (unique on key) is written before sending, so a concurrent duplicate finds it and is deduped locally.
3. On a timeout or 5xx we **read the shipment first**. If the effect is already there (status, `next_attempt`, timeline), it's `verified_after_loss` and nothing is re-sent. Otherwise we retry with the same key. This protects us even if the TMS lost the idempotency record.
4. A *different* second reschedule for the same NDR is blocked for the bot. A desk agent must explicitly confirm "Replace booking", and that is audited on the timeline.

Covered by `tests/test_tms_client.py` (lost response with **no** server dedupe → exactly 1 write; 30 seeds of flaky 500s + drops) and `tests/test_eval_hooks.py`.

## Learning loop (offline, gated)
`ml/harvest.py` (PII-scrubbed traces) → `rewards.py` (anchored to verified outcomes: delivered, RTO, takeover, correction; safety violations are a veto) → `dpo_export.py` (desk correction = chosen, bot output = rejected) → `train_laya.py` / `train_lora_dpo.py` → `gate.py` (100% of the safety suite + precision ≥ baseline on the frozen set) → promote. The student never trains on its own unverified outputs.

## Frontend (`frontend/`)
React 18 + Vite + TypeScript + Tailwind 4 + TanStack Query. One SSE stream invalidates queries.
- Pages: live queue (filters, needs-human banner, CSV export, TMS-mismatch badges), conversation (thread, outcome, timeline, outbox writes, live TMS record, single-owner takeover, canned replies, internal notes, drift banner, desk actions, corrections), metrics (including after-rescue delivery), brands, model router, eval.
- Desk sign-in when the API has `OPS_TOKEN`; the tab title shows how many chats need a human.
- `/chat/:token` is the customer's WhatsApp-style page with a browser voice-call overlay (Web Speech TTS + recognition, plus tap options).

## Eval harness (`backend/eval`)
`run_eval.py` replays chats through the **real HTTP hooks** against `FakeTMS`, which injects 12% 500s, 4% 429s and 25% committed-then-lost responses. It scores action, slots, double writes, opt-out silence, reminder-once + handoff, reply script/language, and ₹/rescue. CI fails below 95% accuracy, on any double write, or below 100% safety.
