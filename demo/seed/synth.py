"""Synthetic Indian identifier generators. Every value produced here is fake.

Emails use RFC 2606 reserved domains (example.com / .in / .org) so no generated
address can belong to a real person.
"""
from __future__ import annotations

import random
import string

from veridel.discovery.checksums import gstin_check_char, verhoeff_check_digit

EMAIL_DOMAINS = ["example.com", "example.in", "example.org"]
UPI_HANDLES = ["okaxis", "okhdfcbank", "ybl", "paytm", "oksbi", "ibl"]
BANKS = ["HDFC", "ICIC", "SBIN", "UTIB", "KKBK", "PUNB"]
STATE_CODES = {"Maharashtra": "27", "Karnataka": "29", "Telangana": "36", "Delhi": "07",
               "Tamil Nadu": "33", "West Bengal": "19", "Gujarat": "24", "Uttar Pradesh": "09",
               "Kerala": "32", "Rajasthan": "08"}
CITIES = {
    "Mumbai": ("Maharashtra", "400"), "Pune": ("Maharashtra", "411"),
    "Bengaluru": ("Karnataka", "560"), "Hyderabad": ("Telangana", "500"),
    "New Delhi": ("Delhi", "110"), "Chennai": ("Tamil Nadu", "600"),
    "Kolkata": ("West Bengal", "700"), "Ahmedabad": ("Gujarat", "380"),
    "Lucknow": ("Uttar Pradesh", "226"), "Kochi": ("Kerala", "682"),
    "Jaipur": ("Rajasthan", "302"),
}


def mobile10(rng: random.Random) -> str:
    return rng.choice("6789") + "".join(rng.choice(string.digits) for _ in range(9))


def fmt_phone(p10: str, style: str) -> str:
    """Render one 10-digit mobile number in one of the formats seen in Indian data."""
    return {
        "e164": f"+91{p10}",
        "plain": p10,
        "spaced": f"+91 {p10[:5]} {p10[5:]}",
        "dashed": f"+91-{p10[:5]}-{p10[5:]}",
        "trunk0": f"0{p10[:5]} {p10[5:]}",
        "trunk0dash": f"0{p10[:5]}-{p10[5:]}",
        "cc91": f"91{p10}",
        "split": f"{p10[:2]} {p10[2:5]} {p10[5:7]} {p10[7:]}",
    }[style]


PHONE_STYLES = ["e164", "plain", "spaced", "dashed", "trunk0", "trunk0dash", "cc91", "split"]


def aadhaar(rng: random.Random) -> str:
    body = rng.choice("23456789") + "".join(rng.choice(string.digits) for _ in range(10))
    return body + verhoeff_check_digit(body)


def fmt_aadhaar(a: str) -> str:
    return f"{a[:4]} {a[4:8]} {a[8:]}"


def pan(rng: random.Random, surname: str) -> str:
    letters = string.ascii_uppercase
    first3 = "".join(rng.choice(letters) for _ in range(3))
    fifth = (surname[:1] or "X").upper()
    return f"{first3}P{fifth}{rng.randint(1000, 9999)}{rng.choice(letters)}"


def gstin(rng: random.Random, state: str, pan_no: str) -> str:
    first14 = f"{STATE_CODES.get(state, '27')}{pan_no}{rng.randint(1, 9)}Z"
    return first14 + gstin_check_char(first14)


def ifsc(rng: random.Random) -> str:
    return f"{rng.choice(BANKS)}0{rng.randint(100000, 999999)}"


def pincode(rng: random.Random, city: str) -> str:
    return CITIES[city][1] + f"{rng.randint(1, 99):03d}"


def email_for(rng: random.Random, first: str, last: str) -> str:
    sep = rng.choice([".", "_", ""])
    n = rng.choice(["", str(rng.randint(1, 99)), str(rng.randint(1980, 2004))])
    return f"{first.lower()}{sep}{last.lower()}{n}@{rng.choice(EMAIL_DOMAINS)}"


def upi_for(rng: random.Random, first: str, p10: str) -> str:
    local = rng.choice([p10, f"{first.lower()}{rng.randint(10, 999)}"])
    return f"{local}@{rng.choice(UPI_HANDLES)}"


def awb(rng: random.Random) -> str:
    """12-digit courier airway-bill number. NOT personal data, but about 10% of
    random 12-digit strings with a 2-9 first digit pass Verhoeff and so look
    exactly like an Aadhaar number. A deliberate trap for rules-only discovery."""
    return rng.choice("23456789") + "".join(rng.choice(string.digits) for _ in range(11))
