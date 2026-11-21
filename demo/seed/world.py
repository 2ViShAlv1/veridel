"""Build the synthetic ChaiCart world in memory, together with its ground-truth manifest.

Pure and deterministic (seeded). No I/O, so it can be unit-tested without Docker.

The manifest records every place each person's personal data was planted:
    {"owner": "u0003", "system": "postgres", "locator": {...}, "pii_types": [...],
     "values": [...], "expected_action": "delete" | "retain_tax" | "retain_log" | "suppress"}
The eval scores discovery and deletion against it. Veridel itself never reads it.
"""
from __future__ import annotations

import random
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from faker import Faker

from . import synth as S

IST = timezone(timedelta(hours=5, minutes=30))
NOW = datetime(2026, 11, 21, 12, 0, tzinfo=IST)  # fixed "today" so data is reproducible
LOG_RETENTION_CUTOFF = NOW - timedelta(days=365)  # DPDP Rules 8(3): keep processing logs >= 1 year


@dataclass
class Person:
    key: str
    id: int
    first: str
    last: str
    email: str
    phone: str  # 10 digits
    city: str
    state: str
    pincode: str
    line1: str
    line2: str
    upi: str
    created_at: datetime
    last_login_at: datetime
    marketing_opt_in: bool
    name_dev: str | None = None  # Devanagari rendering, demo subjects only
    reseller: bool = False
    aadhaar: str | None = None
    pan: str | None = None
    gstin: str | None = None
    dob: str | None = None
    legacy: bool = False
    alt_phone: str | None = None  # secondary number owned by this person
    spouse_key: str | None = None

    @property
    def name(self) -> str:
        return f"{self.first} {self.last}"


@dataclass
class World:
    people: list[Person] = field(default_factory=list)
    pg: dict[str, list[dict]] = field(default_factory=dict)
    mongo: dict[str, list[dict]] = field(default_factory=dict)
    s3: dict[str, bytes | str] = field(default_factory=dict)  # "bucket/key" -> content (str = text, or a PDF spec)
    s3_pdf: dict[str, str] = field(default_factory=dict)  # "bucket/key" -> HTML to render as PDF
    logs: dict[str, list[str]] = field(default_factory=dict)
    crm: list[dict] = field(default_factory=list)
    helpdesk: list[dict] = field(default_factory=list)
    manifest: list[dict] = field(default_factory=list)
    schema_truth: list[dict] = field(default_factory=list)
    subjects: dict[str, str] = field(default_factory=dict)  # role -> person key

    def plant(self, owner: str, system: str, locator: dict, pii: list[tuple[str, str]],
              action: str = "delete") -> None:
        self.manifest.append({
            "owner": owner, "system": system, "locator": locator,
            "pii_types": sorted({t for t, _ in pii}), "values": [v for _, v in pii],
            "expected_action": action,
        })


# Free-text templates. {placeholders} are filled per person. Each template lists
# the PII types it plants, so the manifest stays exact.
NOTE_TEMPLATES = [
    ("Loves masala chai, ordered 3 times in Diwali sale.", []),
    ("Prefers delivery after 6pm. Leave parcel with security.", []),
    ("रिफंड प्रोसेस हो गया, ग्राहक संतुष्ट है।", []),
    ("Customer ne bola delivery jaldi chahiye, koi issue nahi.", []),
    ("{name} ji ne call kiya, bola naya number {alt} pe WhatsApp karo, purana wala band hai.",
     ["PERSON", "PHONE"]),
    ("Customer ne address change karwaya: {line1}, {line2}, {city} {pincode}.",
     ["ADDRESS", "PINCODE"]),
    ("ग्राहक {name_dev} ने कहा कि अगला ऑर्डर {city} वाले पते पर भेजें।", ["PERSON"]),
    ("Called from office landline, asked for GST invoice in name of {name}.", ["PERSON"]),
]

TICKET_TEMPLATES = [
    ("Order delayed", "Hi, my order {order} is delayed by 5 days. Please check. - {name}", ["PERSON"]),
    ("Wrong item", "Mujhe galat chai mili, Assam ki jagah Darjeeling aayi. Order {order}. Call me on {phone_fmt}.",
     ["PHONE"]),
    ("Refund status", "Refund abhi tak nahi aaya. UPI {upi} pe bhejiye please.", ["UPI"]),
    ("Address update", "Please update my address to {line1}, {city} - {pincode}. Thanks, {name}",
     ["ADDRESS", "PINCODE", "PERSON"]),
    ("Subscription", "I want to pause my monthly chai subscription.", []),
]

CHAT_LINES = [
    ("Mera order kab aayega?", []),
    ("Payment fail ho gaya, {upi} se dobara try karun?", ["UPI"]),
    ("Can you call me at {phone_fmt}?", ["PHONE"]),
    ("Thank you!", []),
]


def _fill(tpl: str, p: Person, **extra) -> str:
    return tpl.format(name=p.name, name_dev=p.name_dev or p.name, alt=extra.get("alt", ""),
                      line1=p.line1, line2=p.line2, city=p.city, pincode=p.pincode,
                      order=extra.get("order", ""), phone_fmt=extra.get("phone_fmt", ""),
                      upi=p.upi)


def _pii_values(types: list[str], p: Person, **extra) -> list[tuple[str, str]]:
    out = []
    for t in types:
        out.append((t, {
            "PERSON": p.name_dev if (t == "PERSON" and extra.get("dev")) else p.name,
            "PHONE": extra.get("phone_value", p.phone),
            "UPI": p.upi, "ADDRESS": p.line1, "PINCODE": p.pincode,
        }[t]))
    return out


def build_world(seed: int = 42, n_users: int = 200) -> World:
    rng = random.Random(seed)
    fake = Faker("en_IN")
    fake.seed_instance(seed)
    w = World()

    # ---------- people ----------
    def new_person(i: int, first=None, last=None, city=None, **kw) -> Person:
        first = first or fake.first_name()
        last = last or fake.last_name()
        city = city or rng.choice(list(S.CITIES))
        state = S.CITIES[city][0]
        p10 = kw.pop("phone", None) or S.mobile10(rng)
        created = NOW - timedelta(days=rng.randint(30, 2200))
        given = kw.pop("last_login_at", None)
        d = 0 if given else rng.randint(0, 2000)  # same RNG draw order as before, so planted data is unchanged
        last_login = given or min(NOW, created + timedelta(days=d))
        if last_login < NOW - timedelta(days=3 * 365) and i > 6:
            last_login = NOW - timedelta(days=d % 900)  # only the deliberate demo accounts are inactive > 3 years
        p = Person(
            key=f"u{i:04d}", id=i, first=first, last=last,
            email=kw.pop("email", None) or S.email_for(rng, first, last), phone=p10,
            city=city, state=state, pincode=S.pincode(rng, city),
            line1=f"{rng.randint(1, 450)}, {fake.street_name()}", line2=fake.street_suffix() + " " + fake.city_suffix(),
            upi=kw.pop("upi", None) or S.upi_for(rng, first, p10), created_at=created, last_login_at=last_login,
            marketing_opt_in=rng.random() < 0.6, **kw,
        )
        p.legacy = p.legacy or created < NOW - timedelta(days=3 * 365) and rng.random() < 0.6
        if p.reseller or rng.random() < 0.08:
            p.reseller = True
            p.aadhaar = p.aadhaar or S.aadhaar(rng)
            p.pan = p.pan or S.pan(rng, p.last)
            p.gstin = p.gstin or (S.gstin(rng, state, p.pan) if rng.random() < 0.7 else None)
        if p.legacy and rng.random() < 0.5:
            p.dob = p.dob or f"{rng.randint(1965, 2003)}-{rng.randint(1, 12):02d}-{rng.randint(1, 28):02d}"
        return p

    # Hand-built demo subjects (all fictional).
    ananya = new_person(1, "Ananya", "Iyer", "Chennai", name_dev="अनन्या अय्यर",
                        email="ananya.iyer@example.in", phone="9840011223")
    ananya.marketing_opt_in, ananya.legacy = True, False
    rohit = new_person(2, "Rohit", "Malhotra", "New Delhi", name_dev="रोहित मल्होत्रा",
                       email="rohit.malhotra91@example.com", phone="9811122334")
    rohit.legacy = False
    kavya = new_person(3, "Kavya", "Reddy", "Hyderabad", name_dev="काव्या रेड्डी",
                       email="kavya.reddy84@example.org", phone="9848012345", reseller=True, legacy=True,
                       alt_phone="7013552468", spouse_key="u0005", dob="1984-07-19")
    kavya.created_at = NOW - timedelta(days=1900)
    kavya.last_login_at = NOW - timedelta(days=40)
    kavya.marketing_opt_in = True
    # Decoy: same name as Kavya, different person. Must never be touched.
    kavya2 = new_person(4, "Kavya", "Reddy", "Bengaluru", email="k.reddy@example.com", phone="9900123456")
    kavya2.legacy = False
    # Kavya's spouse: his number appears inside Kavya's support note as an emergency contact.
    arjun = new_person(5, "Arjun", "Reddy", "Hyderabad", email="arjun.r@example.org", phone="9705566778")
    arjun.legacy = False
    # Inactive user for trigger B (retention erasure): no login for > 3 years.
    meera = new_person(6, "Meera", "Joshi", "Pune", email="meera.joshi@example.in", phone="9922334455",
                       last_login_at=NOW - timedelta(days=3 * 365 + 20))
    meera.created_at = NOW - timedelta(days=2100)
    meera.legacy = False
    w.people = [ananya, rohit, kavya, kavya2, arjun, meera]
    w.subjects = {"ordinary_1": "u0001", "ordinary_2": "u0002", "hard": "u0003",
                  "decoy_same_name": "u0004", "spouse": "u0005", "inactive": "u0006"}
    for i in range(7, n_users + 1):
        w.people.append(new_person(i))
    # A second inactive account for the trigger-B demo: its notice expires (Meera's gets cancelled by a login).
    w.people[6].last_login_at = NOW - timedelta(days=3 * 365 + 50)
    by_key = {p.key: p for p in w.people}

    # ---------- Postgres: chaicart ----------
    users, addresses, orders, invoices, legacy, products = [], [], [], [], [], []
    for sku, name, price in [("ASM-500", "Assam CTC 500g", 349), ("DRJ-250", "Darjeeling First Flush 250g", 549),
                             ("MSL-200", "Masala Chai Blend 200g", 299), ("GRN-100", "Kashmiri Kahwa 100g", 399)]:
        products.append({"sku": sku, "name": name, "price_inr": price})

    addr_id = order_id = inv_id = 0
    for p in w.people:
        users.append({"id": p.id, "full_name": p.name, "email": p.email, "phone": S.fmt_phone(p.phone, "e164"),
                      "created_at": p.created_at, "last_login_at": p.last_login_at,
                      "marketing_opt_in": p.marketing_opt_in})
        w.plant(p.key, "postgres", {"table": "users", "pk": {"id": p.id}},
                [("PERSON", p.name), ("EMAIL", p.email), ("PHONE", p.phone)])

        addr_id += 1
        a_phone_style = "split" if p.key == "u0003" else rng.choice(["spaced", "plain", "dashed"])
        addresses.append({"id": addr_id, "user_id": p.id, "line1": p.line1, "line2": p.line2, "city": p.city,
                          "state": p.state, "pincode": p.pincode, "phone": S.fmt_phone(p.phone, a_phone_style)})
        w.plant(p.key, "postgres", {"table": "addresses", "pk": {"id": addr_id}},
                [("ADDRESS", p.line1), ("PINCODE", p.pincode), ("PHONE", p.phone)])
        my_addr = addr_id

        n_orders = 2 if p.key in ("u0001", "u0003") else 1 if p.key == "u0002" else rng.choice([0, 0, 1, 1, 2, 3])
        for _ in range(n_orders):
            order_id += 1
            placed = NOW - timedelta(days=rng.randint(1, 700))
            if p.key in ("u0001", "u0003") and order_id % 2:
                placed = datetime(2026, 10, rng.randint(1, 28), 11, 0, tzinfo=IST)
            pays_upi = rng.random() < 0.7 or p.key in ("u0001", "u0003")
            gift = None
            if rng.random() < 0.12 or (p.key == "u0001" and order_id % 2 == 0):
                gift = f"Happy birthday {p.first}! Love, family"
            meta = {"utm_source": rng.choice(["instagram", "google", "direct", "whatsapp"])}
            if gift:
                meta["gift_msg"] = gift
            orders.append({"id": order_id, "user_id": p.id, "order_no": f"CC{100000 + order_id}",
                           "placed_at": placed, "status": rng.choice(["delivered", "delivered", "shipped", "returned"]),
                           "total_inr": rng.choice([299, 349, 549, 648, 898, 1196]),
                           "upi_id": p.upi if pays_upi else None, "awb_no": S.awb(rng),
                           "shipping_address_id": my_addr, "meta": meta})
            # Every order row is personal data: user_id links it to the person (purchase history).
            pii = [("USER_ID", str(p.id))] + ([("UPI", p.upi)] if pays_upi else [])
            if gift:
                pii.append(("PERSON", p.first))
            w.plant(p.key, "postgres", {"table": "orders", "pk": {"id": order_id}}, pii)
            inv_id += 1
            invoices.append({"id": inv_id, "order_id": order_id, "invoice_no": f"INV/2026/{inv_id:05d}",
                             "billing_name": p.name, "billing_address": f"{p.line1}, {p.city} {p.pincode}",
                             "gstin": p.gstin if p.reseller else None, "amount_inr": orders[-1]["total_inr"],
                             "issued_at": placed})
            ipii = [("PERSON", p.name), ("ADDRESS", p.line1), ("PINCODE", p.pincode)]
            if p.reseller and p.gstin:
                ipii.append(("GSTIN", p.gstin))
            w.plant(p.key, "postgres", {"table": "invoices", "pk": {"id": inv_id}}, ipii, action="retain_tax")

        if p.legacy:
            ref_no = p.pan if (p.pan and rng.random() < 0.8) or p.key == "u0003" else f"OLD-{rng.randint(10000, 99999)}"
            contact_style = rng.choice(["trunk0", "trunk0dash", "cc91", "email"])
            if p.key == "u0003":
                contact_style = "trunk0"
            contact = p.email if contact_style == "email" else S.fmt_phone(p.phone, contact_style)
            meta: dict = {"src": rng.choice(["shopify_2022", "wa_orders", "fb_shop"]), "tier": rng.choice(["gold", "std"])}
            pii = [("PERSON", p.name), ("EMAIL" if contact_style == "email" else "PHONE",
                                       p.email if contact_style == "email" else p.phone)]
            if p.dob:
                meta["d_o_b"] = p.dob
                pii.append(("DOB", p.dob))
            if rng.random() < 0.5 or p.key == "u0003":
                meta["c2"] = p.upi
                pii.append(("UPI", p.upi))
            if ref_no == p.pan:
                pii.append(("PAN", p.pan))
            # Notes
            if p.key == "u0003":
                note = (f"{p.first} ji ne call kiya, bola naya number {S.fmt_phone(p.alt_phone, 'split')} pe "
                        f"WhatsApp karo, purana wala band hai. Emergency ke liye pati ka number "
                        f"{S.fmt_phone(by_key['u0005'].phone, 'spaced')}. ग्राहक {p.name_dev} ने कहा कि अगला "
                        f"ऑर्डर बंजारा हिल्स वाले पते पर भेजें।")
                pii += [("PERSON", p.first), ("PHONE", p.alt_phone), ("PERSON", p.name_dev)]
                w.plant("u0005", "postgres", {"table": "legacy_customers", "pk": {"ref_no": ref_no}, "field": "notes"},
                        [("PHONE", by_key["u0005"].phone)], action="delete_with_host_record")
            else:
                tpl, types = rng.choice(NOTE_TEMPLATES)
                if "{alt}" in tpl:
                    p.alt_phone = p.alt_phone or S.mobile10(rng)
                if "{name_dev}" in tpl and not p.name_dev:
                    tpl, types = NOTE_TEMPLATES[0]
                note = _fill(tpl, p, alt=S.fmt_phone(p.alt_phone, "spaced") if p.alt_phone else "")
                pii += _pii_values(types, p, phone_value=p.alt_phone or p.phone)
            legacy.append({"ref_no": ref_no, "cust_name": f"{p.last.upper()}, {p.first.upper()}",
                           "contact": contact, "meta": meta, "notes": note,
                           "migrated_at": datetime(2023, 3, 1, tzinfo=IST)})
            w.plant(p.key, "postgres", {"table": "legacy_customers", "pk": {"ref_no": ref_no}}, pii)

    w.pg = {"users": users, "addresses": addresses, "orders": orders, "invoices": invoices,
            "legacy_customers": legacy, "products": products}

    # ---------- MongoDB: support.tickets / support.chats ----------
    tickets, chats = [], []
    tno = 0
    my_orders = {}
    for o in orders:
        my_orders.setdefault(o["user_id"], []).append(o["order_no"])
    for p in w.people:
        if p.key in ("u0001", "u0003") or (p.key not in ("u0002", "u0004", "u0005", "u0006") and rng.random() < 0.3):
            tno += 1
            subj, body_t, types = TICKET_TEMPLATES[1] if p.key == "u0003" else rng.choice(TICKET_TEMPLATES)
            style = "trunk0dash" if p.key == "u0003" else rng.choice(S.PHONE_STYLES)
            order = (my_orders.get(p.id) or ["CC000000"])[0]
            body = _fill(body_t, p, order=order, phone_fmt=S.fmt_phone(p.phone, style))
            _id = f"T{tno:05d}"
            tickets.append({"_id": _id, "customer_email": p.email, "subject": subj, "status": "closed",
                            "created_at": NOW - timedelta(days=rng.randint(1, 400)),
                            "messages": [{"from": "customer", "body": body},
                                         {"from": "agent", "body": "Thanks, we have resolved this."}]})
            w.plant(p.key, "mongo", {"collection": "tickets", "_id": _id},
                    [("EMAIL", p.email)] + _pii_values(types, p))
        if p.key in ("u0002", "u0003") or (p.key not in ("u0004", "u0005", "u0006") and rng.random() < 0.15):
            lines = [CHAT_LINES[0], CHAT_LINES[2] if p.key == "u0003" else rng.choice(CHAT_LINES[1:]), CHAT_LINES[3]]
            style = "plain" if p.key == "u0003" else rng.choice(S.PHONE_STYLES)
            transcript, pii = [], []
            for text, types in lines:
                transcript.append({"role": "customer", "text": _fill(text, p, phone_fmt=S.fmt_phone(p.phone, style))})
                pii += _pii_values(types, p)
            _id = f"C{len(chats) + 1:05d}"
            # Only user_id links this chat to a person: an ID reused from another system.
            chats.append({"_id": _id, "user_id": p.id, "started_at": NOW - timedelta(days=rng.randint(1, 300)),
                          "transcript": transcript})
            w.plant(p.key, "mongo", {"collection": "chats", "_id": _id}, pii or [("USER_ID", str(p.id))])
    w.mongo = {"tickets": tickets, "chats": chats}

    # ---------- Object storage ----------
    for p in w.people:
        if p.reseller and p.aadhaar:
            key = f"kyc/{p.key}/aadhaar_{p.id}.pdf"
            w.s3_pdf[key] = (f"<h2>Reseller KYC form (SYNTHETIC)</h2><p>Name: {p.name}</p>"
                             f"<p>Mobile: {S.fmt_phone(p.phone, 'spaced')}</p>"
                             f"<p>Aadhaar: {S.fmt_aadhaar(p.aadhaar)}</p><p>DOB: {p.dob or '1990-01-01'}</p>"
                             f"<p>Address: {p.line1}, {p.city} {p.pincode}</p>")
            w.plant(p.key, "s3", {"bucket": "kyc", "key": key.split("/", 1)[1]},
                    [("PERSON", p.name), ("PHONE", p.phone), ("AADHAAR", p.aadhaar), ("ADDRESS", p.line1),
                     ("PINCODE", p.pincode)])
            key = f"kyc/{p.key}/pan_{p.id}.txt"
            w.s3[key] = f"PAN CARD (SYNTHETIC)\nName: {p.name.upper()}\nPAN: {p.pan}\n"
            w.plant(p.key, "s3", {"bucket": "kyc", "key": key.split("/", 1)[1]}, [("PERSON", p.name), ("PAN", p.pan)])
    # Analytics exports: many people per file. Deleting = rewriting the file without the subject's rows.
    rows = ["order_no,email,phone,city,pincode,total_inr"]
    oct_orders = [o for o in orders if o["placed_at"].year == 2026 and o["placed_at"].month == 10]
    for o in oct_orders:
        p = by_key[f"u{o['user_id']:04d}"]
        rows.append(f"{o['order_no']},{p.email},{S.fmt_phone(p.phone, 'cc91')},{p.city},{p.pincode},{o['total_inr']}")
        w.plant(p.key, "s3", {"bucket": "analytics", "key": "exports/orders_2026-10.csv", "row": o["order_no"]},
                [("EMAIL", p.email), ("PHONE", p.phone), ("PINCODE", p.pincode)])
    w.s3["analytics/exports/orders_2026-10.csv"] = "\n".join(rows) + "\n"
    nl = ["email,first_name,subscribed_on"]
    for p in w.people:
        if p.marketing_opt_in:
            nl.append(f"{p.email},{p.first},{p.created_at.date()}")
            w.plant(p.key, "s3", {"bucket": "analytics", "key": "exports/newsletter_2026.csv", "row": p.email},
                    [("EMAIL", p.email), ("PERSON", p.first)])
    w.s3["analytics/exports/newsletter_2026.csv"] = "\n".join(nl) + "\n"

    # ---------- Application logs ----------
    log_days = [datetime(2025, 6, 14, tzinfo=IST), datetime(2025, 9, 2, tzinfo=IST),
                datetime(2026, 10, 30, tzinfo=IST), datetime(2026, 11, 18, tzinfo=IST)]
    for d in log_days:
        fname = f"app-{d.date()}.log"
        lines: list[str] = []
        for p in w.people:
            force = p.key == "u0003" or (p.key == "u0001" and d.year == 2026)
            if not force and (p.key in ("u0004", "u0005") or rng.random() > 0.12):
                lines.append(f"{d.date()}T09:{rng.randint(0, 59):02d}:00+05:30 INFO healthcheck ok latency_ms={rng.randint(3, 40)}")
                continue
            ts = f"{d.date()}T{rng.randint(10, 22)}:{rng.randint(0, 59):02d}:{rng.randint(0, 59):02d}+05:30"
            kind = rng.choice(["login", "checkout", "otp"])
            if kind == "login":
                line, pii = f"{ts} INFO auth.login ok user={p.email} ip=10.0.{rng.randint(0, 9)}.{rng.randint(1, 250)}", [("EMAIL", p.email)]
            elif kind == "checkout":
                line, pii = (f"{ts} INFO checkout.success user_id={p.id} email={p.email} phone={S.fmt_phone(p.phone, 'e164')}",
                             [("EMAIL", p.email), ("PHONE", p.phone)])
            else:
                line, pii = f"{ts} DEBUG otp.sent to={S.fmt_phone(p.phone, 'plain')} channel=sms", [("PHONE", p.phone)]
            lines.append(line)
            action = "retain_log" if d >= LOG_RETENTION_CUTOFF else "delete"
            w.plant(p.key, "logs", {"file": fname, "line": len(lines)}, pii, action=action)
        w.logs[fname] = lines

    # ---------- SaaS vendors (Data Processors) ----------
    for p in w.people:
        if p.marketing_opt_in and p.key != "u0006":
            cid = f"crm_{p.id:04d}"
            w.crm.append({"id": cid, "name": p.name, "email": p.email, "phone": S.fmt_phone(p.phone, "dashed"),
                          "city": p.city, "tags": ["newsletter"], "notes": ""})
            w.plant(p.key, "crm", {"vendor": "crm", "id": cid}, [("PERSON", p.name), ("EMAIL", p.email), ("PHONE", p.phone)])
    hid = 0
    for p in w.people:
        if p.key == "u0002" or (p.key not in ("u0001", "u0003", "u0004", "u0005", "u0006") and rng.random() < 0.2):
            hid += 1
            w.helpdesk.append({"id": f"hd_{hid:04d}", "requester_name": p.name, "requester_email": p.email,
                               "requester_phone": S.fmt_phone(p.phone, "spaced"), "subject": "Bulk order enquiry",
                               "description": "Need 20 packs for office pantry."})
            w.plant(p.key, "helpdesk", {"vendor": "helpdesk", "id": f"hd_{hid:04d}"},
                    [("PERSON", p.name), ("EMAIL", p.email), ("PHONE", p.phone)])
    # Kavya's helpdesk ticket was raised from her NEW number only: no email, no old phone.
    # Only found by expanding identity to the alt number mentioned in her legacy note.
    hid += 1
    w.helpdesk.append({"id": f"hd_{hid:04d}", "requester_name": "K. Reddy", "requester_email": None,
                       "requester_phone": S.fmt_phone(kavya.alt_phone, "dashed"), "subject": "Reseller pricing",
                       "description": "Wholesale rate for 50 packs Assam CTC? Call back on this number."})
    w.plant("u0003", "helpdesk", {"vendor": "helpdesk", "id": f"hd_{hid:04d}"},
            [("PERSON", "K. Reddy"), ("PHONE", kavya.alt_phone)])
    # Arjun (the spouse) has his own helpdesk ticket: must NOT be deleted when Kavya asks.
    hid += 1
    w.helpdesk.append({"id": f"hd_{hid:04d}", "requester_name": arjun.name, "requester_email": arjun.email,
                       "requester_phone": S.fmt_phone(arjun.phone, "spaced"), "subject": "Gift card",
                       "description": "Do you sell gift cards?"})
    w.plant("u0005", "helpdesk", {"vendor": "helpdesk", "id": f"hd_{hid:04d}"},
            [("PERSON", arjun.name), ("EMAIL", arjun.email), ("PHONE", arjun.phone)])

    # ---------- Backup ----------
    for p in w.people:
        w.plant(p.key, "backup", {"file": "chaicart-backup-2026-11-20.sql"},
                [("EMAIL", p.email), ("PHONE", p.phone)], action="suppress")

    w.schema_truth = _schema_truth()
    return w


def _schema_truth() -> list[dict]:
    """Field-level ground truth: which fields hold personal data, and what kind."""
    T = lambda system, container, fld, types: {"system": system, "container": container, "field": fld, "pii_types": types}
    return [
        T("postgres", "users", "full_name", ["PERSON"]), T("postgres", "users", "email", ["EMAIL"]),
        T("postgres", "users", "phone", ["PHONE"]), T("postgres", "users", "id", []),
        T("postgres", "users", "created_at", []), T("postgres", "users", "last_login_at", []),
        T("postgres", "users", "marketing_opt_in", []),
        T("postgres", "addresses", "line1", ["ADDRESS"]), T("postgres", "addresses", "line2", ["ADDRESS"]),
        T("postgres", "addresses", "city", []), T("postgres", "addresses", "state", []),
        T("postgres", "addresses", "pincode", ["PINCODE"]), T("postgres", "addresses", "phone", ["PHONE"]),
        T("postgres", "addresses", "user_id", ["USER_ID"]),
        T("postgres", "orders", "order_no", []), T("postgres", "orders", "upi_id", ["UPI"]),
        T("postgres", "orders", "awb_no", []), T("postgres", "orders", "total_inr", []),
        T("postgres", "orders", "status", []), T("postgres", "orders", "meta", ["PERSON"]),
        T("postgres", "orders", "user_id", ["USER_ID"]),
        T("postgres", "invoices", "billing_name", ["PERSON"]), T("postgres", "invoices", "billing_address", ["ADDRESS", "PINCODE"]),
        T("postgres", "invoices", "gstin", ["GSTIN"]), T("postgres", "invoices", "invoice_no", []),
        T("postgres", "invoices", "amount_inr", []),
        T("postgres", "legacy_customers", "ref_no", ["PAN"]), T("postgres", "legacy_customers", "cust_name", ["PERSON"]),
        T("postgres", "legacy_customers", "contact", ["PHONE", "EMAIL"]),
        T("postgres", "legacy_customers", "meta", ["UPI", "DOB"]),
        T("postgres", "legacy_customers", "notes", ["PERSON", "PHONE", "ADDRESS", "PINCODE"]),
        T("postgres", "products", "sku", []), T("postgres", "products", "name", []), T("postgres", "products", "price_inr", []),
        T("mongo", "tickets", "customer_email", ["EMAIL"]),
        T("mongo", "tickets", "messages.body", ["PERSON", "PHONE", "UPI", "ADDRESS", "PINCODE"]),
        T("mongo", "tickets", "subject", []), T("mongo", "tickets", "status", []),
        T("mongo", "chats", "user_id", ["USER_ID"]), T("mongo", "chats", "transcript.text", ["PHONE", "UPI"]),
    ]
