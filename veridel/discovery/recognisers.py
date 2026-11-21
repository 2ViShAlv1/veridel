"""Deterministic recognisers for Indian personal identifiers.

`extract(text)` is the fast path: regex plus checksum, no NLP. It's used for
subject search over every record. `presidio_analyzer()` registers the same
logic as Presidio recognisers (alongside spaCy NER for names and locations)
for schema profiling.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache

from .checksums import aadhaar_valid, gstin_valid

UPI_HANDLES = ("okaxis|okhdfcbank|oksbi|okicici|ybl|ibl|axl|paytm|upi|apl|yapl|ikwik|kotak|icici|sbi|hdfcbank|"
               "axisbank|barodampay|freecharge|jupiteraxis|fbl|waaxis|wahdfcbank|wasbi")


@dataclass(frozen=True)
class Hit:
    type: str        # EMAIL | PHONE | AADHAAR | PAN | GSTIN | UPI | IFSC | PINCODE
    start: int
    end: int
    raw: str
    norm: str        # canonical form used for matching

    @property
    def key(self) -> tuple[str, str]:
        return (self.type, self.norm)


_EMAIL = re.compile(r"(?<![\w.+-])[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}(?![\w-])")
_UPI = re.compile(rf"(?<![\w.-])[A-Za-z0-9._-]{{2,64}}@(?:{UPI_HANDLES})(?![\w.@-])", re.I)
# +91 / 91 / 0 prefixes; separators (space, dash) allowed between any digits of the 10-digit number.
_PHONE = re.compile(r"(?<![\d+])(?:(?:\+91|91)[\s-]?|0)?[6-9](?:[\s-]?\d){9}(?![\d])")
_AADHAAR = re.compile(r"(?<!\d)[2-9]\d{3}[\s-]?\d{4}[\s-]?\d{4}(?!\d)")
_PAN = re.compile(r"(?<![A-Z0-9])[A-Z]{3}[PCHABGJLFT][A-Z]\d{4}[A-Z](?![A-Z0-9])")
_GSTIN = re.compile(r"(?<![A-Z0-9])\d{2}[A-Z]{5}\d{4}[A-Z][1-9A-Z]Z[0-9A-Z](?![A-Z0-9])")
_IFSC = re.compile(r"(?<![A-Z0-9])[A-Z]{4}0[A-Z0-9]{6}(?![A-Z0-9])")
# A 6-digit PIN needs context (a "PIN" label, or a capitalised place name right before it),
# otherwise every order number would count as a PIN code.
_PIN_CTX = re.compile(r"(?:[Pp][Ii][Nn](?:\s*[Cc]ode)?|[A-Z][a-z]{2,})\s*[:,\-]?\s*([1-9]\d{2}\s?\d{3})(?!\d)")


def digits(s: str) -> str:
    return "".join(c for c in s if c.isdigit())


def norm_phone(s: str) -> str | None:
    d = digits(s)
    if len(d) == 12 and d.startswith("91"):
        d = d[2:]
    elif len(d) == 11 and d.startswith("0"):
        d = d[1:]
    return d if len(d) == 10 and d[0] in "6789" else None


def extract(text: str, types: set[str] | None = None) -> list[Hit]:
    if not text:
        return []
    want = (lambda t: True) if types is None else (lambda t: t in types)
    hits: list[Hit] = []
    taken: list[tuple[int, int]] = []

    def free(a: int, b: int) -> bool:
        return all(b <= x or a >= y for x, y in taken)

    def add(t: str, m: re.Match, norm: str, group: int = 0) -> None:
        a, b = m.span(group)
        hits.append(Hit(t, a, b, m.group(group), norm))
        taken.append((a, b))

    for m in _EMAIL.finditer(text):
        if want("EMAIL"):
            add("EMAIL", m, m.group().lower())
        else:
            taken.append(m.span())
    for m in _UPI.finditer(text):
        if free(*m.span()) and want("UPI"):
            add("UPI", m, m.group().lower())
    for m in _GSTIN.finditer(text):
        if free(*m.span()) and gstin_valid(m.group()) and want("GSTIN"):
            add("GSTIN", m, m.group().upper())
    for m in _PAN.finditer(text):
        if free(*m.span()) and want("PAN"):
            add("PAN", m, m.group().upper())
    for m in _IFSC.finditer(text):
        if free(*m.span()) and want("IFSC"):
            add("IFSC", m, m.group().upper())
    for m in _AADHAAR.finditer(text):
        d = digits(m.group())
        if free(*m.span()) and aadhaar_valid(d) and not d.startswith("91") and want("AADHAAR"):
            add("AADHAAR", m, d)
    for m in _PHONE.finditer(text):
        n = norm_phone(m.group())
        if n and free(*m.span()) and want("PHONE"):
            add("PHONE", m, n)
    if want("PINCODE"):
        for m in _PIN_CTX.finditer(text):
            if free(*m.span(1)):
                add("PINCODE", m, digits(m.group(1)), group=1)
    hits.sort(key=lambda h: h.start)
    return hits


def normalise(kind: str, value: str) -> str | None:
    kind = kind.upper()
    if kind == "PHONE":
        return norm_phone(value)
    if kind in ("EMAIL", "UPI"):
        return value.strip().lower()
    if kind in ("PAN", "GSTIN", "IFSC"):
        return value.strip().upper()
    if kind == "AADHAAR":
        d = digits(value)
        return d if aadhaar_valid(d) else None
    return value.strip()


# ---------------------------------------------------------------- Presidio wiring
@lru_cache
def presidio_analyzer():
    """Presidio AnalyzerEngine: spaCy (en_core_web_sm) NER for PERSON/LOCATION, plus
    our Indian recognisers. Built lazily because loading spaCy takes about 1 s."""
    from presidio_analyzer import AnalyzerEngine, EntityRecognizer, RecognizerResult
    from presidio_analyzer.nlp_engine import NlpEngineProvider

    class IndianIdRecognizer(EntityRecognizer):
        ENTITIES = ["EMAIL", "PHONE", "AADHAAR", "PAN", "GSTIN", "UPI", "IFSC", "PINCODE"]

        def __init__(self):
            super().__init__(supported_entities=self.ENTITIES, name="IndianIdRecognizer", supported_language="en")

        def load(self) -> None:  # noqa: D401 - Presidio hook
            pass

        def analyze(self, text, entities, nlp_artifacts=None):
            return [RecognizerResult(h.type, h.start, h.end, 1.0 if h.type != "PINCODE" else 0.6)
                    for h in extract(text) if h.type in entities]

    provider = NlpEngineProvider(nlp_configuration={
        "nlp_engine_name": "spacy", "models": [{"lang_code": "en", "model_name": "en_core_web_sm"}]})
    engine = AnalyzerEngine(nlp_engine=provider.create_engine(), supported_languages=["en"])
    # Drop Presidio's US-centric pattern recognisers that misfire on Indian data (US phone, SSN, ...).
    for r in list(engine.registry.recognizers):
        if r.name not in ("SpacyRecognizer",):
            engine.registry.remove_recognizer(r.name)
    engine.registry.add_recognizer(IndianIdRecognizer())
    return engine


def ner(text: str) -> list[tuple[str, int, int, str]]:
    """PERSON / LOCATION spans from Presidio's spaCy recogniser: (type, start, end, text)."""
    res = presidio_analyzer().analyze(text=text, language="en", entities=["PERSON", "LOCATION"])
    return [("PERSON" if r.entity_type == "PERSON" else "ADDRESS", r.start, r.end, text[r.start:r.end])
            for r in res if r.score >= 0.5]
