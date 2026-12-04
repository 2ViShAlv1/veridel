# INNOVATE INDIA – Hackathon 2026 · Round 2 submission (copy-paste)

Form: https://unstop.com/hackathons/innovate-hackathon-2026-devharbour-1792025 → Round 2 : Submission. Deadline **6 Dec 2026, 11:59 PM IST**.

| Field | Paste this |
|---|---|
| Full Name * | *(your name)* |
| Project Name/Website Name * | Veridel: verified data erasure for Indian startups |
| GitHub Repository Link * | https://github.com/2ViShAlv1/veridel |
| Live Project / Deployed Website Link * | https://huggingface.co/spaces/Vishal-2109/veridel |
| Project Demo Video Link * | https://drive.google.com/file/d/1uD5fjFLCam3HA2pVP6Zbeeiptni9B4Dg/view |
| Project Category / Domain * | Cybersecurity & Digital Safety (Data Privacy) · AI & Emerging Technologies |

## Project Description *

When a customer asks an Indian company to delete their data, the DPDP Act 2023 says the company must erase it (s.12(3)),
make its vendors erase it (s.8(7)(b)) and respond within 90 days (DPDP Rules 2025, r.14(3)). Failing to erase can cost up to ₹50 crore.
In a real startup one customer's data sits in the production database, a legacy table, the support desk, S3 exports, app logs,
the CRM, the helpdesk vendor and last night's backup, and today it is deleted with a hand-written script.

Veridel does it end to end and proves it: identity check → discover every copy across 7 systems → a deletion plan with the legal
basis for anything kept (checked by a safety validator, then approved by a human) → erase with retries → re-scan everything →
a tamper-evident evidence PDF and hash-chained audit log.

AI where it helps, measured: a small local LLM (Qwen 2.5 3B, zero data egress) decides whose phone number is in a Hinglish note
("naya number X… pati ka number Y"), seeing only masked text, never raw personal data. A rules veto stops it from attributing a
relative's number to the customer. On synthetic ground truth: a typical manual script leaves 5, 4 and 13 copies behind for three
customers; Veridel leaves 0 (independent checker). 43 automated tests cover every failure case (vendor down, DB down, wrong-person
plan, tampered log).

Honest limits: all data is synthetic, the CRM and helpdesk are mocks, emails are simulated, and the public link is a clickable static
snapshot of a real local-LLM run (free hosts can't run the 7 backing systems; the live run is in the video). Self-hosted with one command: `docker compose up`.

## Technology Stack Used *

Python 3.12 · FastAPI + Jinja (server-rendered dashboard) · PostgreSQL · MongoDB · S3 (SeaweedFS) · Microsoft Presidio + spaCy with
custom Indian recognisers (Aadhaar with Verhoeff checksum, PAN, GSTIN with checksum, +91 mobile in 8 formats, UPI, IFSC, PIN) ·
Ollama running Qwen 2.5 3B locally (optional Claude API on masked metadata) · JSON-schema-validated LLM output · SQLAlchemy ·
WeasyPrint (evidence PDF) · SHA-256 hash-chained audit log · Mailpit (simulated email) · Docker Compose · pytest (43 tests) ·
Hugging Face Spaces (static snapshot demo)
