# Dellivery NDR Rescue

An AI agent that rescues failed cash-on-delivery deliveries. It picks up NDRs from a flaky TMS, chats with the customer in **English, Hinglish, Hindi (Devanagari) or Tamil (Tamil script)**, collects a structured outcome and confirms it back, then writes it to the TMS **without ever double-booking**. The desk gets a live console with takeover and metrics.

**Stack:** FastAPI · async SQLAlchemy (Postgres/SQLite) · React 18 + Vite + Tailwind v4 + shadcn/ui + Motion · scikit-learn · NVIDIA Nemotron (`nemotron-3-ultra-550b-a55b`) as the only LLM · Render + Neon + Vercel

| | |
|---|---|
| **Live console** | https://dellivery-ndr-rescue-eta.vercel.app |
| **API** | https://dellivery-ndr-api.onrender.com ([health](https://dellivery-ndr-api.onrender.com/healthz)) |
| **Telegram bot** | [@Dellivery_NDR_Rescue_bot](https://t.me/Dellivery_NDR_Rescue_bot) (open it from a chat's link or QR code) |
| **Architecture** | [ARCHITECTURE.md](ARCHITECTURE.md): diagram, data model, trade-offs |

## Test logins
| Who | How to get in |
|---|---|
| **Ops desk** | Open the live console and click **Continue as reviewer**. No username, password or token. It gives full console access. |
| **Customer** | No login. In the console: **Live queue → Simulate NDR**, pick a reason and language, then **Open chat** (or scan the Telegram QR code). |
| **Eval hooks** | No login. Send your own sandbox `tms_api_key` in the request body. |

The API is on a free plan and sleeps when idle. The first visit can take up to a minute; the console shows a "waking up" screen and continues by itself.

**Two-minute tour:** Simulate NDR → reply "kal shaam ko bhej do" → "haan" → open the conversation in the console → check **Timeline**, **TMS writes** (one write, with its idempotency key) and **Live TMS**.

## Results
| Check | Result |
|---|---|
| 300 pilot chats through the real hooks, fake TMS with 12% 500s, 4% 429s, 25% lost-after-commit responses | **100% action accuracy, 0 double writes, 100% safety** |
| 73 extra paraphrases outside the pilot pack (negations, corrections, Sundays, SMS shorthand) | **100%** |
| Live smoke test: deployed API against the real sandbox (8 scripted customers, 4 languages, TMS read-back) | **8/8** |
| Cost per rescued shipment | **₹0.20** (finance bar: ₹10) |
| `pytest` | 286 passed (incl. 170+ real-world date, time, address and yes/no phrasings) |

The pilot chats were available while the rules were written, and phrasings that failed were fixed. Read the two 100% scores as regression results, not as a forecast for unseen customers.

## Feature status
| Requirement | Status | Where |
|---|---|---|
| **M1** Discovery note | ✅ Done | [docs/discovery.md](docs/discovery.md) |
| **M2** TMS client: retries, backoff, rate limit, pagination, idempotent writes | ✅ Done | `backend/app/tms` |
| **M3** Conversation agent: 5 failure reasons, 4 language styles, confirm-back, one reminder, polite close | ✅ Done | `backend/app/agent`, `nlu`, `replies` |
| **M4** Write-back and per-shipment timeline | ✅ Done | `backend/app/agent/service.py`, `events` table |
| **M5** Ops console: live list, filters, conversation view, takeover, metrics | ✅ Done | `frontend/src/pages` |
| **M6** Safety: PII masking, no promises, STOP | ✅ Done | `backend/app/privacy`, `nlu/safety.py` |
| **G1** Eval harness and ₹ per rescued shipment | ✅ Done | `backend/eval`, **Eval** and **Metrics** pages |
| **G2** Per-brand tone, allowed actions, languages | ✅ Done | `backend/app/brands`, **Brands** page |
| **Bonus** Pincode check, Hindi and Tamil script | ✅ Done | `tms/client.py`, `replies/` |
| **Bonus** Voice call for customers who don't reply | ⚠️ Browser only | Web Speech in the customer chat; no real phone call |
| **Extra** Telegram channel | ✅ Done | `backend/app/channels/telegram.py` |
| WhatsApp Business channel | ❌ Not built | Needs a business number and template approval |
| Automatic TMS polling | ⚠️ Built, off on the demo | `POLLER_ENABLED=false` keeps the demo queue small; **Pull from TMS** runs it by hand |
| LoRA/DPO fine-tuning | ⚠️ Scripts only | `backend/ml`; no fine-tuned LLM is deployed |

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

## AI usage log
AI was used heavily on this project, and the commits carry a co-author line for it.

| Tool | Used for |
|---|---|
| **Claude Code** (Anthropic) | Wrote most of the code, tests and docs, including the TMS client, agent, NLU rules, console and deploy config, from my direction. Also wrote the 73 extra paraphrases, ran the tests, and diagnosed deploy failures |
| **NVIDIA Nemotron** (`nemotron-3-ultra-550b-a55b`) | At runtime only: the last-resort intent reader, on PII-masked text. It never writes customer replies |
| **Laya** (own scikit-learn model) | At runtime: the second-tier intent classifier. Trained in `backend/ml` on the pilot chats plus augmented phrasings |

**What I did:** chose the stack, hosting and LLM (free keys only), approved the plan and the router design, set up the accounts, keys and deployments, and tested the product by hand. Bugs I reported and had fixed include:
- same-day slots being offered after they had passed;
- the agent assuming customers would answer in a fixed way;
- reviewers having no way to get a desk token.

**How AI output was checked:** `pytest`, the 300-chat eval under injected TMS faults, CI on every push, and a live smoke test that reads each shipment back from the TMS.

## Eval hooks (behind `EVAL_HOOKS_ENABLED=true`)
```
POST /api/eval/conversations              {"awb","tms_api_key"}  → {"conversation_id","messages":[{"text"}]}
POST /api/eval/conversations/{id}/messages {"text"}              → {"messages":[{"text"}]}   (after any TMS write-back)
POST /api/eval/conversations/{id}/advance  (extra, not graded: fast-forwards the reminder/handoff timer)
```

## Quickstart
```bash
# 1. Get a free TMS sandbox key (copy "api_key" from the response)
curl -X POST https://d2fx6o52qv8n2b.cloudfront.net/v1/sandbox/tenants -H "Content-Type: application/json" -d '{"name":"my-test"}'

# 2. API on http://localhost:8077
cd backend
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt
cp .env.example .env               # set TMS_API_KEY; everything else is optional
python -m uvicorn app.main:app --port 8077

# 3. Console on http://localhost:5173 (second terminal)
cd frontend
npm ci
npm run dev
```
Needs Python 3.12 and Node 22. Settings are documented in [backend/.env.example](backend/.env.example) and [frontend/.env.example](frontend/.env.example). SQLite is used unless `DATABASE_URL` is set, and there is no sign-in locally unless `OPS_TOKEN` is set.

Tests, from `backend/`: `pytest -q` and `python -m eval.run_eval`.

Then go to **Live queue → + Simulate NDR → Open chat**.

## Docs
- [docs/discovery.md](docs/discovery.md): users, metrics, scope, risks
- [ARCHITECTURE.md](ARCHITECTURE.md): diagram, data model, trade-offs, and why the write path can't double-book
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
