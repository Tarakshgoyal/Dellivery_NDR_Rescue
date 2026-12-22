"""Quick rule-tier check: first-turn intent + slots vs gold on the 300 sample conversations."""
import collections
import json
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import clock  # noqa: E402
from app.nlu.intents import analyse  # noqa: E402

clock.freeze(datetime.fromisoformat("2026-12-21T10:00:00+05:30"))
EXP = {'reattempt': 'reattempt', 'address_update': 'address', 'prepaid': 'prepaid', 'rto': 'rto', 'opt_out': 'opt_out',
       'close_politely': 'abuse', 'redirect': 'offtopic', 'no_promise': 'promise_ask'}
LANG_OF_PREF = {'hinglish': 'hi'}
cs = [json.loads(line) for line in open(Path(__file__).resolve().parents[2] / 'data/sample_conversations.jsonl', encoding='utf8')]
bad = collections.Counter()
n = 0
for c in cs:
    g = c['gold']
    a = g['action']
    if a == 'no_reply':
        continue
    turns = c['customer_turns']
    prev = c['language']
    r = analyse(turns[0], prev_lang=prev, expect_address=c['reason_code'] == 'ADDRESS_ISSUE')
    ok = r.intent == EXP[a]
    if a == 'reattempt':
        ok = ok and r.day_offset == g['day_offset'] and r.slot == g['slot']
    if a == 'address_update':
        if g['must_reject_pincode']:
            ok = ok and r.bad_pincode == g['must_reject_pincode']
            r2 = analyse(turns[1], expect_address=True)
            ok = ok and r2.pincode == g['pincode']
        else:
            ok = ok and r.pincode == g['pincode']
        ok = ok and r.line1 == g['line1'] and r.landmark == g['landmark']
    n += 1
    if not ok or r.lang != c['language']:
        bad[a] += 1
        print(a, c['language'], '|', turns[0], '| got', r.intent, r.lang, r.day_offset, r.slot, r.line1, '/', r.landmark, '/', r.pincode, r.bad_pincode)
print(n, 'checked; failures:', dict(bad))
