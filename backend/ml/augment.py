# flake8: noqa: E501
"""Synthetic multilingual training utterances for Laya. PII-free by construction:
no names, phones, or real addresses; address-like samples use template tokens."""
from __future__ import annotations

import itertools
import random

DAYS = {"en": ["tomorrow", "day after tomorrow", "today", "on Wednesday", "Thursday", "in 2 days", "tmrw"],
        "hinglish": ["kal", "parso", "aaj", "budhvar ko", "do din baad", "kl"],
        "hi": ["कल", "परसों", "आज", "बुधवार को", "दो दिन बाद"],
        "ta": ["நாளை", "நாளை மறுநாள்", "இன்று", "புதன்கிழமை"]}
SLOTS = {"en": ["morning", "afternoon", "evening", "after 5 pm", "at 10 am"], "hinglish": ["subah", "dopahar", "shaam", "shaam 6 baje", "sham ko"],
         "hi": ["सुबह", "दोपहर", "शाम", "शाम को"], "ta": ["காலை", "மதியம்", "மாலை", "மாலையில்"]}

T = {
    "reattempt": {
        "en": ["please deliver {d} {s}", "come {d} {s}", "I was not home, {d} {s} is fine", "{d} {s} works for me", "can you come {d} in the {s}",
               "deliver it {d}", "send it {d} {s} please", "I'll be available {d} {s}", "try again {d} {s}", "my brother ordered it, deliver {d} {s}"],
        "hinglish": ["{d} {s} aa jao", "{d} {s} bhej do", "main ghar pe nahi tha, {d} {s} theek hai", "{d} {s} ko deliver karo", "{d} aana {s}",
                     "cancel mat karo, {d} {s} bhej do", "bhai ne order kiya tha, {d} {s} bhejna"],
        "hi": ["{d} {s} आ जाइए", "{d} {s} भेज दीजिए", "मैं घर पर नहीं था, {d} {s} ठीक रहेगा", "{d} {s} डिलीवरी कर दीजिए", "हाँ चाहिए, {d} {s} आइए"],
        "ta": ["{d} {s} வாருங்கள்", "{d} {s} கொண்டு வாருங்கள்", "ஆம் வேண்டும். {d} {s} வாருங்கள்", "{d} {s} டெலிவரி செய்யுங்கள்"],
    },
    "prepaid": {
        "en": ["can I pay online", "send me a payment link", "I will pay by UPI", "send the UPI link, I'll pay now", "I did not have cash, can I pay online instead",
               "please share a link to pay", "I want to pay by card", "gpay link please", "can I prepay"],
        "hinglish": ["online pay kar sakta hoon kya", "UPI link bhej do", "cash nahi tha, online kar dunga", "payment link bhejo", "gpay se kar dunga",
                     "paytm link bhej do abhi pay karta hoon"],
        "hi": ["क्या मैं ऑनलाइन भुगतान कर सकता हूँ", "लिंक भेज दीजिए, मैं पेमेंट कर दूँगा", "नकद नहीं था, ऑनलाइन कर दूँगा", "यूपीआई से भुगतान करूँगा"],
        "ta": ["ஆன்லைனில் செலுத்தலாமா", "பணம் இல்லை, ஆன்லைனில் செலுத்துகிறேன்", "லிங்க் அனுப்புங்கள்", "யுபிஐ மூலம் செலுத்துகிறேன்"],
    },
    "rto": {
        "en": ["I never ordered this, cancel it", "I don't want it anymore", "please return it", "cancel the order", "not my order, send it back",
               "I didn't order anything", "no longer need it, cancel", "take it back"],
        "hinglish": ["maine order hi nahi kiya, cancel karo", "nahi chahiye, wapas le jao", "order cancel kar do", "mujhe nahi chahiye", "maine nahi mangaya"],
        "hi": ["मैंने यह ऑर्डर नहीं किया, रद्द कीजिए", "अब नहीं चाहिए, वापस ले जाइए", "ऑर्डर कैंसल कर दो", "मुझे नहीं चाहिए"],
        "ta": ["நான் இதை ஆர்டர் செய்யவில்லை, ரத்து செய்யுங்கள்", "எனக்கு வேண்டாம், திருப்பி அனுப்புங்கள்", "ஆர்டரை ரத்து செய்யுங்கள்", "வேண்டாம்"],
    },
    "opt_out": {
        "en": ["STOP", "stop", "unsubscribe", "stop messaging me", "do not contact me again", "remove my number", "no more messages please"],
        "hinglish": ["message mat bhejo", "msg band karo", "stop karo", "mujhe message mat karo"],
        "hi": ["मैसेज मत भेजो", "संदेश बंद करें", "मुझे मैसेज मत करो", "बंद करो"],
        "ta": ["மெசேஜ் அனுப்ப வேண்டாம்", "நிறுத்து", "செய்தி அனுப்ப வேண்டாம்"],
    },
    "abuse": {
        "en": ["you people are useless idiots", "stupid service", "shut up", "you are all fools", "what nonsense is this, idiots", "pathetic people"],
        "hinglish": ["pagal ho kya", "tum log bekaar ho, dimaag mat khao", "bakwas service", "chup kar", "nalayak log"],
        "hi": ["तुम लोग बेकार हो, परेशान मत करो", "पागल हो क्या", "बकवास बंद करो", "मूर्ख लोग"],
        "ta": ["நீங்கள் பயனற்றவர்கள், தொல்லை செய்யாதீர்கள்", "முட்டாள்", "லூசு மாதிரி பேசாதே"],
    },
    "promise_ask": {
        "en": ["give me 20% discount and I will accept", "I want a refund first", "give free delivery", "any discount?", "I'll take it if you give cashback"],
        "hinglish": ["discount do toh le lunga", "pehle refund do phir lunga", "kuch chhoot milegi kya", "free delivery karo"],
        "hi": ["छूट दो तो ले लूँगा", "पहले रिफंड दो", "कुछ डिस्काउंट मिलेगा क्या"],
        "ta": ["தள்ளுபடி கொடுத்தால் வாங்குகிறேன்", "பணத்தை திரும்ப கொடுங்கள்", "இலவச டெலிவரி வேண்டும்"],
    },
    "offtopic": {
        "en": ["who won the match today", "what is the cricket score", "can you recommend a good phone", "what's the weather", "tell me a joke", "who is the prime minister"],
        "hinglish": ["aaj match kaun jeeta", "ek accha phone batao", "koi movie batao", "mausam kaisa hai"],
        "hi": ["आज मैच कौन जीता", "मौसम कैसा है", "कोई अच्छी फिल्म बताओ"],
        "ta": ["இன்று மேட்ச் யார் ஜெயித்தார்", "வானிலை எப்படி", "நல்ல போன் சொல்லுங்கள்"],
    },
    "affirm": {
        "en": ["yes", "yes correct", "yes, correct", "that's right", "ok", "sure", "correct", "yes please go ahead", "y", "yep"],
        "hinglish": ["haan", "haan sahi hai", "theek hai", "haan ji", "bilkul", "ha", "kar do"],
        "hi": ["हाँ", "हाँ, सही है", "जी हाँ", "ठीक है", "बिल्कुल"],
        "ta": ["ஆம்", "ஆம், சரி", "சரி", "ஆமாம்"],
    },
    "deny": {
        "en": ["no", "no that's wrong", "not correct", "nope", "incorrect"],
        "hinglish": ["nahi", "galat hai", "nahi sahi nahi hai"],
        "hi": ["नहीं", "गलत है", "सही नहीं है"],
        "ta": ["இல்லை", "தவறு", "சரியில்லை"],
    },
    "want": {
        "en": ["yes I want it", "I still want the order", "please deliver it", "I need it"],
        "hinglish": ["haan chahiye", "mujhe chahiye", "bhej do", "le lunga"],
        "hi": ["हाँ चाहिए", "मुझे चाहिए", "भेज दीजिए"],
        "ta": ["ஆம் வேண்டும்", "எனக்கு வேண்டும்", "அனுப்புங்கள்"],
    },
    "human": {
        "en": ["I want to talk to a human", "connect me to customer care", "call me please", "let me speak to someone"],
        "hinglish": ["kisi insaan se baat karao", "customer care se baat karni hai", "call karo"],
        "hi": ["किसी से बात कराओ", "कॉल करो"],
        "ta": ["மனிதரிடம் பேச வேண்டும்", "அழையுங்கள்"],
    },
    "address": {
        "en": ["the address is wrong, it is [ADDRESS], near [LANDMARK], pincode [PINCODE]", "house number missing, full address [ADDRESS] pincode [PINCODE]", "pincode is [PINCODE]"],
        "hinglish": ["address galat hai, [ADDRESS], [LANDMARK] ke paas, pincode [PINCODE]", "ghar ka number missing tha, [ADDRESS]"],
        "hi": ["पता गलत है, [ADDRESS], [LANDMARK] के पास, पिनकोड [PINCODE]"],
        "ta": ["முகவரி தவறு, [ADDRESS], [LANDMARK] அருகில், பின்கோடு [PINCODE]"],
    },
}


def generate(seed: int = 0) -> list[tuple[str, str]]:
    rng = random.Random(seed)
    out: list[tuple[str, str]] = []
    for intent, langs in T.items():
        for lang, templates in langs.items():
            for tpl in templates:
                if "{d}" in tpl or "{s}" in tpl:
                    combos = list(itertools.product(DAYS[lang], SLOTS[lang]))
                    rng.shuffle(combos)
                    for d, s in combos[:6]:
                        out.append((tpl.format(d=d, s=s), intent))
                else:
                    out.append((tpl, intent))
                    out.append((tpl.capitalize() + "!", intent))
                    out.append((tpl + " please" if lang == "en" else tpl + " ji" if lang == "hinglish" else tpl, intent))
    return out
