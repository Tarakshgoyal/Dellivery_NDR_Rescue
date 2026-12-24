# Discovery: NDR rescue pilot (Dellivery)

## The problem in one line
18% of COD shipments fail on the first attempt. The 40-person desk reaches about 35% of those customers, often after the courier has already marked the shipment for return. Every RTO costs the brand ₹150–200, and brands are leaving over RTO rates.

## Who is involved, and what each one needs
| Who | Needs | Implication for the build |
|---|---|---|
| **Customer** (COD buyer) | A quick, low-effort way to fix the delivery, in their own language and script | Chat-first, one question at a time, native Hindi/Tamil script, Hinglish mirrored, confirm before acting |
| **Fatima + NDR desk** (40 agents) | See every conversation, jump in, end abusive chats politely | Live queue, human takeover, handback, desk actions through the same safe write path |
| **Ritu** (Head of Last-Mile Ops) | Rescued %, time to resolve, **₹ per rescued shipment ≤ ₹10** | Metrics page, cost model, targets on screen |
| **Karan** (TMS team) | Don't break the sandbox, don't double-book | Rate limit under 30/min/key, retries with idempotency keys, read-before-retry, polling (the webhook drops events) |
| **Brands** | No unauthorised promises, a consistent tone | Promise filter on every outbound message, per-brand tone and allowed actions |
| **Legal** | No phone numbers or addresses in third-party AI; STOP is final | PII masking before any LLM call, log scrubbing, addresses never sent to an LLM, opt-out enforced at send time |
| **Couriers** | One clear instruction per shipment | Exactly one re-attempt per NDR; any rebooking needs an explicit, audited desk override |

## How it works today
NDR feed → spreadsheet → desk agents phone customers in order → they reach about 35%, late → the outcome is typed into the TMS by hand, if at all. There is no single timeline, no language matching, and nobody measures cost per rescue.

## What the pilot data says (2,000 NDRs, 300 sample chats)
- Reasons: not reachable 38%, address issue 23%, future delivery 14%, refused 13%, COD not ready 12%. 31% of NDRs have no preferred language, so we infer one from the city's state.
- Chat languages: English 31%, Hinglish 29%, Hindi script 23%, Tamil script 16%.
- Every write is preceded by a **confirm turn**. Address chats often give a **5-digit pincode first**. About 7% never reply. Abuse, off-topic, discount/refund asks and STOP all occur, so they are core cases, not edge cases.

## Metrics we will track
- **North star:** RTO rate on pilot brands, 31% → **< 24%** (4 weeks).
- **Outcome:** re-attempt success > 70%; rescued % of contacted (re-attempt, address fix or prepaid).
- **Speed:** contact within 30 min of NDR (target 100%); median time to resolve < 2 h; p90.
- **Quality and safety:** takeover rate, ops corrections, opt-out rate, double writes (must be 0), promise violations (must be 0).
- **Cost:** ₹ per rescued shipment (LLM list-price equivalent + channel), against Ritu's ₹10 bar.

## Scope (pilot, 5 days)
In: all 5 reason codes; web chat that looks like WhatsApp; en / hi / Hinglish / ta; reminder + handoff; TMS write-back for re-attempt, address, prepaid, RTO and opt-out; ops console; eval harness; per-brand config; bonus pincode check, native script and a browser voice call for non-repliers.

Out (on purpose): a real WhatsApp BSP integration (needs template approval and a business number), real telephony (Twilio adapter only stubbed), processing payments (the TMS sends the link), courier-app changes, refunds and discounts (forbidden), multi-instance scaling (a single Render instance is enough for the pilot).

## Risks and mitigations
| Risk | Mitigation |
|---|---|
| **Wrong reschedule or double-booking** (couriers penalised) | Deterministic Idempotency-Key, outbox-before-send, read-back after a lost response, a local one-reschedule guard, a desk override that must be explicit |
| False "never ordered" | RTO only after the customer insists **and** confirms; one gentle re-offer first |
| Sandbox slow, 500s, 429s, lost responses | Retries with full-jitter backoff, honour Retry-After, reconciler for unknown outcomes, eval harness with injected faults |
| Free-tier LLM rate limits or outages | Rules + own classifier decide 100% of the pilot set; LLM is the last resort behind circuit breakers; a clarifying question if all fail |
| PII leak to AI vendors | Masking vault, log scrubber, address parsing kept local; LLM never sees a phone number, address or pincode |
| Spamming customers | One reminder, then the desk; STOP checked before every send, including reminders and voice |
| Dates: Sundays, IST midnight, "next Friday" | IST clock, valid window today to +3 with no Sunday, nearest valid day offered |
| Paraphrases unlike the samples | 73 extra paraphrases outside the pilot pack in the eval gate; LLM fallback for the long tail |

## Open questions for the client
1. Public holidays: should they be blocked like Sundays? (We'd need the courier holiday calendar.)
2. When a customer changes their mind after a confirmed reschedule: is a desk override acceptable to couriers, or should we only add a note?
3. Who owns the brand-tone templates: the brand or Dellivery? A review workflow is needed before WhatsApp rollout.
4. What is the real WhatsApp utility-conversation price on Dellivery's BSP contract? It drives the ₹/rescue figure.
