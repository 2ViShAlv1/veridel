"""The privacy guarantee behind Claude mode: masked text contains no seeded personal value.

Runs over EVERY text value in the synthetic world (Postgres rows, Mongo docs, CSVs, logs,
vendor records) and checks every person's identifiers and name tokens."""
import re

import pytest

from demo.seed.world import build_world
from veridel.connectors.base import flatten
from veridel.discovery.masking import contains_identifier, mask_value, vocab


def sensitive_tokens(p) -> list[str]:
    vals = [p.email, p.phone, p.alt_phone, p.upi, p.pan, p.aadhaar, p.gstin, p.dob, p.line1]
    toks = [v for v in vals if v]
    for part in (p.first, p.last, *(p.name_dev or "").split()):
        if len(part) >= 3 and part.lower() not in vocab():
            toks.append(part)
    return toks


@pytest.fixture(scope="module")
def world():
    return build_world()


def all_texts(w):
    for rows in list(w.pg.values()) + list(w.mongo.values()) + [w.crm, w.helpdesk]:
        for r in rows:
            for v in flatten(r).values():
                if isinstance(v, str) and v:
                    yield v
    for content in w.s3.values():
        yield from content.splitlines()
    for lines in w.logs.values():
        yield from lines


def test_no_seeded_value_survives_masking(world):
    toks = {t for p in world.people for t in sensitive_tokens(p)}
    alt = "|".join(sorted((re.escape(t) for t in toks), key=len, reverse=True))
    pattern = re.compile(rf"(?<![A-Za-z\u0900-\u097F])(?:{alt})(?![A-Za-z\u0900-\u097F])", re.I)
    leaks = []
    n = 0
    for text in all_texts(world):
        n += 1
        m = mask_value(text)
        if re.search(r"\d", re.sub(r"<[A-Z]+_\d+", "<REF", m)):
            leaks.append(("digit survived", text[:60], m[:80]))
        hit = pattern.search(m)
        if hit:
            leaks.append((hit.group(), text[:60], m[:80]))
    assert n > 3000
    assert not leaks, leaks[:10]


def test_guard_finds_nothing_in_masked_text(world):
    for text in list(all_texts(world))[:2000]:
        assert contains_identifier(mask_value(text)) == []


def test_masking_keeps_useful_context():
    m = mask_value("Kavya ji ne call kiya, bola naya number 70 135 52 468 pe WhatsApp karo")
    assert "naya number" in m and "<PHONE_1" in m and "Kavya" not in m
