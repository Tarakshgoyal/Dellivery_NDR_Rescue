# Walkthrough notes (for the review conversation)

## 1. Role-play: "Your bot rescheduled the wrong shipment"
**Acknowledge first.** "That's on us. A courier going to the wrong slot costs you money and trust. Let me show you exactly what happened."

**Show, don't argue.** Open the conversation. The timeline shows every customer message, what the NLU understood (tier + confidence), the confirm-back message, the customer's "yes", the TMS write with its Idempotency-Key, and the TMS's own timeline from **Live TMS record**.

**Find the root cause together.** The usual suspects, and how the console separates them:
- *Misread date* (e.g. "next Friday" read as Friday this week): visible in the `nlu` event and the confirm text. The customer confirmed a wrong date, so the parser is at fault.
- *Customer changed their mind later*: a second customer message after `resolved`. The bot is **blocked** from booking a second slot and hands off to the desk; a desk override is explicit and audited.
- *TMS retry duplicated it*: impossible by construction (deterministic key + read-before-retry). The outbox writes tab shows a single write and its attempt log.

**Fix and prevent.** Fix the parser rule. Add the exact phrase to `eval/paraphrases.jsonl` (it becomes a CI regression test). The desk's **Log correction** becomes a DPO pair and a Laya training sample. Ship. Report back with the eval run that shows the case passing.

**Commit to a measure.** Wrong-reschedule complaints per 1,000 re-attempts, reviewed weekly with Fatima.

## 2. Scoping trade-offs I made
| Chose | Over | Why |
|---|---|---|
| Deterministic rules + own classifier first, LLM last | LLM-first agent | Free-tier LLMs are rate-limited and flaky; graders hit the hooks hard; legal forbids PII to vendors. Result: 100% on the pilot set at ₹0 LLM cost |
| Reviewed native-script templates | Free-form LLM replies | No promise leaks, consistent tone, correct Devanagari/Tamil, instant replies |
| Web chat that looks like WhatsApp | Real WhatsApp BSP | BSP onboarding + template approval doesn't fit in 5 days; the channel adapter is the only swap |
| Browser voice call (Web Speech) | Twilio | Free, demoable live; same state machine; Twilio adapter is a drop-in later |
| In-process workers, single instance | Celery/Redis | Pilot volume (a few thousand NDRs/day) fits; fewer moving parts on a free tier |
| Block a second reschedule (desk override only) | Let the bot rebook | Couriers are penalised for double-booking; a human should own that call |

## 3. Week-1 measurement plan
- **Day 1–2, shadow:** the bot drafts, the desk sends. Measure agreement with the desk's outcome and the share of turns needing an LLM.
- **Day 3–7, live on 10% of NDRs** for 2–3 brands, randomised by NDR id. The other 90% is the control (the desk as today).
- **Daily:** contact within 30 min, reply rate, rescued %, median TTR, takeover rate, opt-outs, ₹/rescue, double writes (must stay 0), promise violations (must stay 0).
- **Lagging (needs delivery data):** re-attempt delivered % and RTO rate, treatment vs control. 4-week target: RTO < 24%, re-attempt success > 70%.
- **Review:** every takeover and correction with Fatima at end of day. Each becomes an eval case or a template fix.
- **Kill switch:** Brands page (disable actions) or the Model router (`shadow`) if any safety metric moves.
