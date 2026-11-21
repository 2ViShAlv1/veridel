import random

import pytest

from demo.seed import synth as S
from veridel.discovery.recognisers import extract, norm_phone


def types(text):
    return [(h.type, h.norm) for h in extract(text)]


@pytest.mark.parametrize("style", S.PHONE_STYLES)
def test_phone_all_formats(style):
    s = f"call me on {S.fmt_phone('9848012345', style)} please"
    assert ("PHONE", "9848012345") in types(s)


def test_phone_not_inside_longer_number():
    assert not [h for h in extract("AWB 298480123451 shipped") if h.type == "PHONE"]


def test_aadhaar_requires_verhoeff():
    rng = random.Random(3)
    good = S.aadhaar(rng)
    assert ("AADHAAR", good) in types(f"Aadhaar: {S.fmt_aadhaar(good)}")
    bad = good[:-1] + str((int(good[-1]) + 1) % 10)
    assert not [h for h in extract(bad) if h.type == "AADHAAR"]


def test_pan_gstin_upi_ifsc_email():
    rng = random.Random(5)
    pan = S.pan(rng, "Reddy")
    gst = S.gstin(rng, "Telangana", pan)
    text = f"PAN {pan} GST {gst} pay kavya568@okhdfcbank or kavya@example.org IFSC HDFC0123456"
    got = types(text)
    assert ("PAN", pan) in got and ("GSTIN", gst) in got
    assert ("UPI", "kavya568@okhdfcbank") in got and ("EMAIL", "kavya@example.org") in got
    assert ("IFSC", "HDFC0123456") in got
    # The PAN embedded inside the GSTIN must not be reported twice.
    assert sum(1 for t, _ in got if t == "PAN") == 1


def test_upi_is_not_email_and_vice_versa():
    assert types("a.b@example.com") == [("EMAIL", "a.b@example.com")]
    assert types("9848012345@ybl") == [("UPI", "9848012345@ybl")]


def test_hinglish_note():
    note = "Kavya ji ne call kiya, bola naya number 70 135 52 468 pe WhatsApp karo. pati ka number +91 97055 66778."
    phones = [n for t, n in types(note) if t == "PHONE"]
    assert phones == ["7013552468", "9705566778"]


def test_norm_phone():
    assert norm_phone("098480 12345") == "9848012345"
    assert norm_phone("919848012345") == "9848012345"
    assert norm_phone("12345") is None


def test_pincode_needs_context():
    assert ("PINCODE", "600012") in types("Anna Salai, Chennai 600012")
    assert not [h for h in extract("order 600012 shipped") if h.type == "PINCODE"]


def test_audit_guard_ignores_hex_digests_but_catches_phones():
    import re
    blob = '{"receipt_hash": "3fa9876543210bcd9e8f7a6b5c4d3e2f1a0b9c8d7e6f5a4b3c2d1e0f9a8b7c6d"}'
    scan = re.sub(r"(?<![0-9a-zA-Z])[0-9a-f]{12,}(?![0-9a-zA-Z])", "<hash>", blob)
    assert not extract(scan)
    assert [h.type for h in extract('{"note": "call 9876543210"}')] == ["PHONE"]
