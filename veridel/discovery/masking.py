"""Format-preserving masking. Nothing that could identify a person reaches a remote LLM.

Two layers:
 1. Recogniser hits (email, phone, Aadhaar, PAN, ...) become typed placeholders that keep
    the *shape* but not the value:  098480 12345  ->  <PHONE_1 shape=NNNNNN NNNNN>
 2. Every remaining word is kept only if it is on an allowlist of common English, Hindi
    and Hinglish words, minus every first and last name Faker knows for India. Anything
    else (names, street names, Devanagari names) becomes <W:Xxxxx> or <HI>.

So "Kavya ji ne call kiya, bola naya number 70 135 52 468 pe WhatsApp karo" becomes
"<W:Xxxxx> ji ne call kiya, bola naya number <PHONE_1 shape=NN NNN NN NNN> pe WhatsApp karo".
That's still enough context for an LLM to decide that PHONE_1 belongs to the customer.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from functools import lru_cache

from .recognisers import Hit, extract

HINGLISH = """
hai hain tha thi the ho hoga hogi ka ki ke ko ne se me mein pe par aur ya bhi nahi nahin na mat kya kyu kyun
kab kaha kahan kaise kaun jo jab tab ab abhi phir fir toh to bas sirf bahut thoda zyada jaldi der baad pehle
mera meri mere mujhe hum humara tum tera teri aap aapka aapki unka unki uska uski iska iski woh wo yeh ye
naya nayi naye purana purani purane band chalu wala wali wale ghar pata address gali mohalla nagar colony
bola boli bole kaha kiya karo kare karna karein karwaya karwana diya dena lena liya bhejo bhejna bhejiye
bhejein aaya aayi aayega aayegi gaya gayi milega mili mila chahiye chahte chahti hoon hu raha rahi rahe
sakte sakta sakti call phone number whatsapp msg message order delivery parcel refund paisa paise payment
ji madam sir bhai didi bhaiya behen pati patni beta beti maa papa ghar ke liye liye emergency office kaam
jagah galat sahi theek thik accha acha haan ha nahi dobara try please thanks shukriya dhanyavad
"""


@lru_cache
def vocab() -> frozenset[str]:
    from faker import Faker
    from wordfreq import top_n_list

    words = set(top_n_list("en", 30000)) | set(top_n_list("hi", 3000)) | set(HINGLISH.split())
    names: set[str] = set()
    for loc in ("en_IN", "hi_IN"):
        f = Faker(loc)
        for attr in ("first_names", "first_names_male", "first_names_female", "last_names"):
            vals = getattr(f.provider("faker.providers.person"), attr, None) or []
            for n in vals:
                names.add(n.lower())
                names |= {part for part in re.split(r"[^a-z\u0900-\u097f]+", n.lower()) if len(part) >= 3}
    keep = {"chai", "masala", "assam", "darjeeling"}  # product words, not personal
    return frozenset((words - names) | keep)


_WORD = re.compile(r"[A-Za-z]+|[ऀ-ॿ‌‍]+|\d+")


def _shape(s: str) -> str:
    return "".join("N" if c.isdigit() else "A" if c.isupper() else "a" if c.islower() else c for c in s)


def _partial(s: str) -> str:
    d = [i for i, c in enumerate(s) if c.isdigit()]
    keep = set(d[:2] + d[-2:])
    return "".join(c if (not c.isdigit() or i in keep) else "X" for i, c in enumerate(s))


@dataclass
class Masked:
    text: str
    refs: dict[str, Hit] = field(default_factory=dict)  # placeholder id -> original hit (stays local)


def placeholder(h: Hit, ref: str, mode: str) -> str:
    if h.type == "EMAIL":
        return f"<{ref} email domain={h.raw.split('@')[-1].lower()}>"
    if h.type == "UPI":
        return f"<{ref} upi handle={h.raw.split('@')[-1].lower()}>"
    shape = _partial(h.raw) if (mode == "partial" and h.type == "PHONE") else _shape(h.raw)
    return f"<{ref} shape={shape}>"


def mask_text(text: str, mode: str = "shape", counters: dict | None = None) -> Masked:
    """mode: 'shape' (default; no digits survive) | 'partial' (phones keep 2+2 digits)."""
    if text is None:
        return Masked("")
    text = str(text)
    counters = counters if counters is not None else {}
    voc = vocab()
    hits = extract(text)
    out, refs, pos = [], {}, 0

    def mask_plain(chunk: str) -> str:
        def rep(m: re.Match) -> str:
            w = m.group()
            if w.isdigit():
                return _shape(w)
            if w.lower() in voc:
                return w
            if re.match(r"[ऀ-ॿ]", w):
                return "<HI>"
            return "<W:" + ("X" + "x" * (len(w) - 1) if w[0].isupper() else "x" * len(w)) + ">"
        return _WORD.sub(rep, chunk)

    for h in hits:
        out.append(mask_plain(text[pos:h.start]))
        counters[h.type] = counters.get(h.type, 0) + 1
        ref = f"{h.type}_{counters[h.type]}"
        refs[ref] = h
        out.append(placeholder(h, ref, mode))
        pos = h.end
    out.append(mask_plain(text[pos:]))
    return Masked("".join(out), refs)


def mask_json(obj, mode: str = "shape", counters: dict | None = None):
    """Mask values, keep keys (key names are schema, not personal data)."""
    counters = counters if counters is not None else {}
    if isinstance(obj, dict):
        return {k: mask_json(v, mode, counters) for k, v in obj.items()}
    if isinstance(obj, list):
        return [mask_json(v, mode, counters) for v in obj]
    if isinstance(obj, (int, float)) and not isinstance(obj, bool):
        return _shape(str(obj))
    if isinstance(obj, str):
        return mask_text(obj, mode, counters).text
    return obj


def mask_value(v, mode: str = "shape") -> str:
    import json
    if isinstance(v, str) and v[:1] in "{[":
        try:
            return json.dumps(mask_json(json.loads(v), mode), ensure_ascii=False)
        except ValueError:
            pass
    return mask_text(str(v), mode).text


def mask_samples(samples: list[str], mode: str = "shape") -> list[str]:
    return [mask_value(s, mode)[:300] for s in samples]


def contains_identifier(payload: str) -> list[str]:
    """Privacy guard: identifier types still present in an outgoing payload (should be empty)."""
    return sorted({h.type for h in extract(payload) if h.type != "PINCODE"})
