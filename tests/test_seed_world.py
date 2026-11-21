import re

from demo.seed import synth as S
from demo.seed.world import build_world
from veridel.discovery.checksums import aadhaar_valid, gstin_valid, verhoeff_valid


def test_verhoeff_known_vectors():
    assert verhoeff_valid("2363")  # classic test vector: 236 + check digit 3
    assert not verhoeff_valid("2364")


def test_generated_identifiers_are_valid():
    import random
    rng = random.Random(1)
    for _ in range(200):
        a = S.aadhaar(rng)
        assert aadhaar_valid(a)
        p = S.pan(rng, "Iyer")
        assert re.fullmatch(r"[A-Z]{3}P[A-Z]\d{4}[A-Z]", p)
        assert gstin_valid(S.gstin(rng, "Telangana", p))


def test_world_is_deterministic():
    a, b = build_world(7, 50), build_world(7, 50)
    assert a.manifest == b.manifest


def test_emails_use_reserved_domains_only():
    w = build_world()
    assert all(p.email.split("@")[1] in S.EMAIL_DOMAINS for p in w.people)


def test_hard_case_spans_six_plus_systems():
    w = build_world()
    systems = {m["system"] for m in w.manifest if m["owner"] == w.subjects["hard"]}
    assert len(systems) >= 6
    kinds = {m["system"] for m in w.manifest if m["owner"] == "u0003" and m["expected_action"] == "delete"}
    assert {"postgres", "mongo", "s3", "logs", "crm", "helpdesk"} <= kinds


def test_decoy_shares_name_but_not_identifiers():
    w = build_world()
    k, d = (next(p for p in w.people if p.key == x) for x in ("u0003", "u0004"))
    assert k.name == d.name and k.email != d.email and k.phone != d.phone
