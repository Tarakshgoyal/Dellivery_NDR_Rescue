# Runbook

## Local
```bash
cd backend
python -m venv .venv && .venv/Scripts/pip install -r requirements-dev.txt   # (bin/ on macOS/Linux)
cp .env.example .env            # set TMS_API_KEY (scripts/probe_tms.py creates a sandbox tenant)
.venv/Scripts/python -m uvicorn app.main:app --port 8077
# second terminal
cd frontend && npm ci && npm run dev    # http://localhost:5173 (proxies /api to :8077)
```
Demo: **Live queue → + Simulate NDR** creates a real sandbox NDR and gives you the customer chat link.

## Checks
| Command (in `backend/`) | What it proves |
|---|---|
| `pytest -q` | Unit + end-to-end hook tests with a flaky fake TMS |
| `python -m eval.run_eval` | 300 pilot chats under injected faults → `eval/reports/latest.json` (shown on the Eval page) |
| `python -m eval.run_eval --file eval/paraphrases.jsonl --out eval/reports/paraphrases.json` | 73 extra paraphrases outside the pilot pack |
| `python scripts/smoke_eval_hooks.py --api <url> --key <tms key>` | Live: scripted customers in 4 languages through the hooks, then TMS read-back assertions |
| `python -m ml.train_laya` | Retrain Laya → gate → promote only if it passes |

## Deploy
1. **Backend (Render):** New → Blueprint → this repo (`render.yaml`, Docker, Singapore). Render generates `OPS_TOKEN` itself and asks for `DATABASE_URL` (see **Database** below), `TMS_API_KEY`, `CORS_ORIGINS`, `PUBLIC_CHAT_BASE` and the optional `NVDIA_API` (NVIDIA Nemotron, the only LLM; leave `CORS_ORIGINS` / `PUBLIC_CHAT_BASE` empty on the first deploy if you don't have the Vercel URL yet). Check `https://<render-app>.onrender.com/healthz`.
2. **Frontend (Vercel):** Add New → Project → this repo, **Root Directory `frontend`** (Vite is detected from `vercel.json`). Env: `VITE_API_URL=https://<render-app>.onrender.com` (no trailing slash). Deploy.
3. Back in Render, set `CORS_ORIGINS` and `PUBLIC_CHAT_BASE` to the Vercel URL and redeploy.
4. Keep the free instance warm during grading: an uptime pinger (e.g. cron-job.org) on `/healthz` every 10 minutes. A cold start takes ~1 minute and can time out the first eval call.
5. Seed demo data (daytime, IST): `python scripts/seed_demo.py --api https://<render-app>.onrender.com` plays 28 pilot chats through the real API (fresh sandbox NDRs, real agent and TMS write-backs): resolved, opted out, closed, handed to the desk and mid-conversation.
6. Run the live smoke test: `python scripts/smoke_eval_hooks.py --api https://<render-app>.onrender.com --key <tms key>`.

**Desk access for graders:** `REVIEWER_ACCESS=true` (set in `render.yaml`) puts a **Continue as reviewer** button on the sign-in page, so nobody needs the token. The reviewer token is derived from `OPS_TOKEN` (the admin token is never sent to the browser); set `REVIEWER_ACCESS=false` or rotate `OPS_TOKEN` to revoke it.

**Database (Neon):** create a free project at neon.com (Singapore region), open **Connect**, turn **Connection pooling** off, and set the string as `DATABASE_URL` in Render. Tables are created on startup; run step 5 to fill the demo data. Render's own free Postgres is not used because it expires after 30 days. Neon's free plan includes 100 compute-hours a month (about 400 hours running), so the database must be able to sleep: with `POLLER_ENABLED=false` the background loops go quiet about 70 minutes after the last API request and then wake for 90 seconds an hour. `/healthz` does not touch the database; `/healthz?db=1` does, and should report `"db_engine":"postgresql"` on Render (`sqlite` means `DATABASE_URL` is missing and data is lost on restart). With the poller on, the database runs all month and needs a paid plan.

**Telegram (optional):** create a bot with @BotFather and set `TELEGRAM_BOT` in Render. On startup the API registers its webhook at `<RENDER_EXTERNAL_URL>/api/telegram/webhook/<secret>` (the secret is derived from the token and also checked in the `X-Telegram-Bot-Api-Secret-Token` header). Telegram allows one webhook *or* one poller per bot, so a local copy must use a different bot or `TELEGRAM_MODE=off`; local long polling never removes an existing webhook unless `TELEGRAM_MODE=polling`. Test: **Simulate NDR → Telegram tab → scan the QR**, then reply in Telegram.

## Operating it
| Symptom | Where to look | Action |
|---|---|---|
| Queue shows "⚑ waiting for the desk" | Live queue banner | Open, read `handoff_reason`, take over or resolve via **Resolve in TMS** |
| TMS slow or failing | Model router → TMS client (limiter, stats), Conversation → TMS writes | Writes retry with the same key; `unknown` ones are finished by the reconciler. Nothing to do unless the outbox `unknown` count keeps growing |
| Customer changed their mind after a booking | Conversation → Resolve in TMS | You'll be warned that a re-attempt exists; **Replace booking** only after talking to the customer |
| Bot misread a chat | Conversation → **Log correction** | It becomes a labelled sample and a DPO pair for the next training run |
| NVIDIA Nemotron down or rate-limited | Model router → LLM providers (circuit open, last error) | No action: rules and Laya continue; the bot asks clarifying questions |
| Need to stop the bot for a brand | Brands → untick resolutions | Disabled actions route those customers to the desk |
| Queue row shows "⚠ TMS mismatch" | Conversation → red banner, Timeline → *TMS disagrees with our outcome* | Check with the courier. Fix it with **Resolve in TMS**, or **Checked, clear flag** if the TMS is right |
| "X is already handling this chat" | Conversation header | Leave it, add an internal note, or **Take over anyway** (audited) |
| No new chats or reminders at night | Yellow quiet-hours bar under the header | Expected: outreach resumes at 09:00 IST. Customers who write in are still answered |
| Finance or brand wants numbers | Live queue → **Export CSV** (uses current filters) | Masked phone numbers and city only; no names or addresses |
| Telegram replies not arriving | Sidebar → Channels (Telegram status), API log (`telegram`) | Check `TELEGRAM_BOT`; only one deployment may use a bot. A customer whose link says "already linked" opened it from a second account; the desk can still reply on the web chat |
| Switch the classifier to observe-only | Model router → `shadow` | Laya logs agreement but decides nothing |

## Environment variables
See `backend/.env.example`. Important: `EVAL_HOOKS_ENABLED=true` must be set on the graded deployment.

| Variable | Default | Meaning |
|---|---|---|
| `OPS_TOKEN` | empty (console open) | When set, `/api/ops/*` and metrics need it (`X-Ops-Token` header; `?token=` for the live stream, masked in logs). The eval hooks and customer chat are not affected |
| `REVIEWER_ACCESS` | `false` (`true` in `render.yaml`) | Sign-in page offers one-click **Continue as reviewer** (needs `OPS_TOKEN` set). For demo and graded deploys |
| `NVDIA_API` (or `NVIDIA_API_KEY`) | empty (no LLM) | NVIDIA NIM key. The LLM fallback runs only when rules and Laya both abstain, on PII-masked text |
| `NVIDIA_MODEL`, `NVIDIA_THINKING`, `LLM_TIMEOUT_S` | `nvidia/nemotron-3-ultra-550b-a55b`, `true`, `15` | Model, reasoning mode (trace discarded), per-call timeout |
| `TELEGRAM_BOT` | empty (off) | BotFather token. Enables the Telegram channel and deep links in the console and customer chat |
| `TELEGRAM_MODE` | `auto` | `auto` (webhook if a public URL is known, else polling), `webhook`, `polling`, `off` |
| `TELEGRAM_WEBHOOK_BASE` | empty | Public API base for the webhook; falls back to `RENDER_EXTERNAL_URL` |
| `QUIET_HOURS_ENABLED`, `QUIET_START_HOUR`, `QUIET_END_HOUR` | `true`, `21`, `9` | IST window with no proactive outreach |
| `STATUS_SYNC_ENABLED`, `STATUS_SYNC_INTERVAL_S` | `true`, `300` | Re-read resolved shipments from the TMS; flag drift |
