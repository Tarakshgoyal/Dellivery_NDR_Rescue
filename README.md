# Dellivery NDR Rescue

An AI agent that rescues failed cash-on-delivery deliveries. It picks up NDRs from a flaky TMS, chats with the customer in **English, Hinglish, Hindi (Devanagari) or Tamil (Tamil script)**, collects a structured outcome and confirms it back, then writes it to the TMS **without ever double-booking**. The desk gets a live console with takeover and metrics.

**Stack:** FastAPI · async SQLAlchemy (Postgres/SQLite) · React 18 + Vite + Tailwind v4 + shadcn/ui + Motion · scikit-learn · NVIDIA Nemotron (`nemotron-3-ultra-550b-a55b`) as the only LLM · Render + Vercel

## Results
| Check | Result |
|---|---|
| 300 pilot chats through the real hooks, fake TMS with 12% 500s, 4% 429s, 25% lost-after-commit responses | **100% action accuracy, 0 double writes, 100% safety** |
| 73 held-out hand-written paraphrases (negations, corrections, Sundays, SMS shorthand) | **100%** |
| Live smoke test against the real sandbox (8 scripted customers, 4 languages, TMS read-back) | **8/8** |
| Cost per rescued shipment | **₹0.20** (finance bar: ₹10) |
| `pytest` | 278 passed (incl. 170+ real-world date, time, address and yes/no phrasings) |

## What's inside
- **TMS client:** rate limiting at 28/min per key, Retry-After handling, full-jitter backoff, pagination with a checkpoint, deterministic Idempotency-Keys, an outbox written before every send, read-back verification when a response is lost, and a reconciler.
- **Agent:** a deterministic NLU core (safety gate → language → date/slot/address parsers → intents), then **Laya** (our own calibrated classifier), then an LLM on PII-masked text as a last resort. It confirms before every write, sends one reminder then hands off, closes politely on abuse, mutes forever on STOP, and never promises refunds or discounts (outbound filter on bot *and* desk messages).
- **Ops console:** live queue with SLA age, conversation view (thread, outcome, merged timeline, outbox writes with keys, live TMS record), takeover/handback, desk actions through the same idempotent path, corrections that feed training, metrics against the brief's targets, per-brand config, model-router panel, eval page.
- **Desk safety and workflow:** desk sign-in (`OPS_TOKEN`, plus a one-click **Continue as reviewer** on the graded deploy, so testers need no token); one owner per chat (a second agent must take over explicitly, and non-owners can't reply); internal notes on the timeline; canned replies in all 4 languages that pass the promise filter; CSV export of outcomes with masked phone numbers and no names or addresses.
- **Outreach hygiene:** quiet hours (21:00 to 09:00 IST) hold new chats, reminders and voice calls until morning. Customer replies are always answered. The public chat is rate-limited per conversation.
- **Closing the loop:** a background job re-reads resolved shipments from the TMS. It records what happened next (delivered, or RTO anyway), reports real re-attempt success, and flags **drift** to the desk (e.g. we booked a re-attempt but the TMS now says RTO).
- **Customer chat:** a WhatsApp-style page with one-tap Yes/No at the confirm step and, for non-repliers, a **browser voice call** (Web Speech, 4 languages).
- **Telegram channel:** with `TELEGRAM_BOT` set, every chat gets a deep link (`t.me/<bot>?start=<chat token>`, also as a QR code in **Simulate NDR**). The first Telegram account to open it owns the conversation; the same agent, confirm step, STOP handling, takeover and idempotent TMS writes apply, and desk replies are delivered to Telegram. Webhook with a secret on Render, long polling locally; the bot token is scrubbed from logs.
- **Console UI:** shadcn/ui on Tailwind v4, light and dark themes, ⌘K command palette (jump to an AWB or page), toasts, animated stat cards with target bars, mobile navigation.
- **Bonus:** pincode serviceability check before address writes; native Hindi/Tamil script; voice.

## Eval hooks (behind `EVAL_HOOKS_ENABLED=true`)
```
POST /api/eval/conversations              {"awb","tms_api_key"}  → {"conversation_id","messages":[{"text"}]}
POST /api/eval/conversations/{id}/messages {"text"}              → {"messages":[{"text"}]}   (after any TMS write-back)
POST /api/eval/conversations/{id}/advance  (extra, not graded: fast-forwards the reminder/handoff timer)
```

## Quickstart
```bash
cd backend && python -m venv .venv && .venv/Scripts/pip install -r requirements-dev.txt
cp .env.example .env    # add TMS_API_KEY
.venv/Scripts/python -m uvicorn app.main:app --port 8077
cd ../frontend && npm ci && npm run dev     # http://localhost:5173
```
Then go to **Live queue → + Simulate NDR → Open chat**.

## Docs
- [docs/discovery.md](docs/discovery.md): users, metrics, scope, risks
- [docs/architecture.md](docs/architecture.md): design, and why the write path can't double-book
- [docs/runbook.md](docs/runbook.md): run, test, deploy, operate
- [docs/walkthrough.md](docs/walkthrough.md): wrong-reschedule role-play, trade-offs, week-1 plan

## Layout
```
backend/app      FastAPI app (tms, agent, nlu, llm, replies, privacy, api, workers, brands)
backend/eval     fake TMS with fault injection + harness + paraphrases
backend/ml       Laya training, promotion gate, trace harvest, rewards, DPO export
backend/tests    pytest
frontend/        React ops console + customer chat
data/            pilot pack (brief, transcript, NDR events, sample conversations)
```
