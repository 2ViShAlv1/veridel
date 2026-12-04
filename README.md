# Veridel: verified data erasure for Indian startups (DPDP Act 2023)

> A customer asks you to delete their data. Their data is in your Postgres, Mongo support desk,
> S3 exports, app logs, CRM vendor, helpdesk vendor and last night's backup.
> **Veridel finds every copy, deletes it, re-scans to prove it's gone, and gives you a tamper-evident PDF for the auditor.**
> It runs on your own servers. The AI never sees raw personal data.

**Built for:** the CTO or solo backend dev at a ~15-person Indian D2C startup with no privacy team. They get a DPDP
erasure request and have 90 days to act on it (DPDP Rules 2025 r.14(3)).

**Public demo:** https://huggingface.co/spaces/Vishal-2109/veridel (a clickable static snapshot of one real run; free hosts can't run the 7 backing systems, so run it live with the quick start below)  
**Demo video (2:58):** https://drive.google.com/file/d/1uD5fjFLCam3HA2pVP6Zbeeiptni9B4Dg/view

> ⚠️ **Demo honesty:** "ChaiCart" is a fictional company. **All data is synthetic.** The CRM and helpdesk are **mock**
> vendors. The OTP and emails are **simulated** (Mailpit). The trigger-B notice window is **accelerated** in the demo.
> **Not legal advice.** See [docs/LEGAL_BASIS.md](docs/LEGAL_BASIS.md) and [LIMITATIONS.md](LIMITATIONS.md).

---

## Quick start (one command)

```bash
cp .env.example .env
docker compose up --build        # or: docker-compose up --build (podman works too)
```
Then open **http://localhost:8000**, enter `kavya.reddy84@example.org`, choose an AI mode and press *Start request*.
The emails, including the one-time code, appear in Mailpit at **http://localhost:58025**.

**Local LLM (optional, zero egress):** install [Ollama](https://ollama.com), run `ollama pull qwen2.5:3b-instruct`
(~1.9 GB download) and expose it to containers with `OLLAMA_HOST=0.0.0.0 ollama serve`.
**Claude (optional):** put `ANTHROPIC_API_KEY=...` in `.env`.
**Rules only** needs nothing extra.

| Requirement | Value |
|---|---|
| Docker + Compose | Docker 24+ (or podman 4.9 + docker-compose 1.29) |
| RAM | ~3 GB for the stack, +2.5 GB if local Qwen is loaded |
| Disk | ~3 GB of images, +1.9 GB for the Qwen model |
| GPU | Not needed (everything was built and measured on a 12th-gen i7 CPU) |
| Internet | Only to pull images/models, and for Claude mode. Rules-only and local-LLM modes run fully offline |
| Cost | Free for rules-only and local mode. Claude mode: see the measured cost per request in `eval/results/` |
| Third-party services | Anthropic API (optional). Everything else is local: Postgres, MongoDB, SeaweedFS (S3 API), Mailpit, Ollama |

**Before recording a demo:** `make reset` empties Veridel's state, re-seeds ChaiCart, and re-arms the flaky helpdesk (fails twice, then succeeds).
If Ollama runs on the host and the app runs in Docker, Ollama must listen beyond localhost: `sudo systemctl edit ollama` →
`Environment="OLLAMA_HOST=0.0.0.0"`. Without it, local mode safely degrades: ownership questions become "unclear" and aren't expanded.

CLI without the UI:
```bash
uv sync && uv run veridel init-db
uv run veridel run --email kavya.reddy84@example.org --provider ollama-local
uv run veridel verify-chain
```

---

## What it does: six steps

| # | Step | What happens |
|---|---|---|
| 1 | **Discover** | Scans Postgres, MongoDB, S3, log files, CRM, helpdesk and backups. Matches identifiers in any format (`098480 12345` = `+91-98480-12345`), follows foreign keys and IDs reused across systems, and expands identity from the subject's own records |
| 2 | **Plan** | A policy engine (with an optional LLM draft) proposes delete / anonymise / rewrite / redact / **retain-with-legal-basis** / suppress for every record. A **rule validator** rejects unsafe plans. **A human approves** |
| 3 | **Notify** | Trigger A: confirmation to the *registered* email. Trigger B: a 48-hour pre-erasure notice that is cancelled if the user logs in |
| 4 | **Delete** | Idempotent connectors, exponential-backoff retries, dry-run, resumable after an outage |
| 5 | **Verify** | A full re-scan of every system. Anything left that wasn't retained on purpose is a **residual**, and blocks the green tick |
| 6 | **Evidence** | A hash-chained audit log (`verify-chain`) plus an auditor PDF (no raw PII inside) |

Two triggers, because the law has two different flows:
* **A, the user's erasure request** (Act s.12(3)): identity check, then the six steps, then a confirmation.
* **B, retention or inactivity** (Act s.8(7)(a), s.8(8)): notice, then a window to log in, then the six steps. The r.8(2) 48-hour notice is *mandatory*
  only for Third Schedule platforms (≥ 2 crore users). For a small startup, Veridel runs it as best practice.

## Architecture

```mermaid
flowchart LR
  UI[Dashboard] --> API[Veridel API + worker]
  API --> VDB[(veridel DB: requests, plans, steps, hash-chained audit_log)]
  API --> C{{Connectors: idempotent, capability flags}}
  C --> PG[(Postgres)] & MG[(MongoDB)] & S3[(S3 / SeaweedFS)] & LG[App logs] & CRM[CRM mock] & HD[Helpdesk mock, flaky] & BK[Backup: immutable]
  API --> D[Discovery: Presidio + Indian recognisers]
  D --> M[Masking layer] --> GW[LLM gateway: schema-validated]
  GW --> Q[Ollama Qwen 2.5 3B, local]
  GW -. masked metadata only .-> CL[Claude API]
```

## How AI is used (in the product)

| Job | Who does it | Why |
|---|---|---|
| Structured PII: Aadhaar (Verhoeff checksum), PAN, GSTIN (checksum), +91 mobile in 8 formats, UPI, IFSC, PIN, email | **Rules** (Presidio + custom recognisers) | Deterministic, auditable, and checksums cut false positives |
| **Who owns an identifier inside free text**: "naya number X pe WhatsApp karo… pati ka number Y" | **LLM** (local Qwen 2.5 3B or Claude) on **masked** text, plus a rules veto | Rules can't tell the customer's new number from her husband's. Getting it wrong deletes another person's data |
| Ambiguous fields (`ref_no`, `contact`, `meta.d_o_b`, `awb_no`) | Rules in local mode. LLM only with Claude (`VERIDEL_LLM_FIELDS`) | **Measured**: Qwen 3B made field classification *worse* (F1 0.844 → 0.822), so local mode doesn't use it there |
| Plan rationale | Policy engine. LLM draft only with Claude (`VERIDEL_LLM_PLAN`) | **Measured**: Qwen's drafts changed no actions, ordered steps worse, failed validation once, and took 3–5 min |
| Safety net for all of it | **Rule validator + human approval** | Rejects wrong-person, missed-system and retention violations |

**The project-specific AI decision: the LLM never sees raw values.** All it gets is
`<W:Xxxxx> ji ne call kiya, bola naya number <PHONE_1 UNKNOWN shape=NN NNN NN NNN> pe WhatsApp karo…`
and that's enough to decide ownership. The guarantee is checked three ways: a test that masks all ~4,000 synthetic values,
a test that captures every prompt Veridel builds, and a runtime **privacy guard** that blocks any remote payload still
containing a recognisable identifier. Every LLM answer is JSON-schema validated, with one retry, then *needs human review*.

**Rules may only make the AI more cautious.** If a relationship word (pati, son, bhai, mummy, neighbour, office…) appears
just before an identifier, a "subject" verdict becomes "unclear" (not expanded). Records linked *only* through an
AI-attributed identifier are marked **CONFIRM** in the plan, for the human approver.

## Results (synthetic data, measured on a CPU-only laptop)

| Question | Result | Source |
|---|---|---|
| Does Veridel leave copies behind? | **0 residual** for all 3 test customers (independent checker). A typical manual script (delete the user row and the CRM contact) **missed 5, 4 and 13 copies** | [completeness](eval/results/completeness_ollama-local.md) |
| Does AI help discovery? | Customer-level recall **0.990 → 1.000** (precision 1.000). The miss was a helpdesk ticket filed from the customer's *new* number, mentioned only in a Hinglish note | [ablation](eval/results/discovery_ablation.md) |
| Can it tell whose number it is? | Rules: 0/23 decided (safe, never guesses). Qwen 3B masked: **16/23 correct, 0 dangerous** with the veto (1–2 dangerous without it across runs); held-out notes 7/11, **0 dangerous**. A second local model (Gemma 3 4B, same masked prompts): 15/23 and 8/11; its one dangerous held-out error was also removed by the veto | [ownership](eval/results/ownership_bench.md) |
| Does masking cost accuracy? | Not here: masked was as good as or better than unmasked (ownership 16/23 vs 13/23; same customer-level recall) | ablation + ownership |
| Is it stable? | 3 runs on freshly re-seeded data: identical findings, plan and expansions, all complete, 0 residual | [repeat](eval/results/repeat_ollama-local_u0003.json) |
| Is the log tamper-evident? | Editing one row → `verify-chain` names exactly that row | [tamper](eval/results/tamper.json) |
| Tests | **43/43 pass**, including every failure-table row | [TESTS.md](TESTS.md) |
| Cost and speed | Rules-only ~2 s per request. Local Qwen ~2–3 min for the hard case on CPU, $0. Claude: **not measured** (no API key was available) | LIMITATIONS.md |

![Discovery ablation](eval/results/ablation.png)
![Completeness vs manual script](eval/results/completeness.png)

Screenshots of every state, including failures: [docs/screenshots/](docs/screenshots/).

## Failure handling

| Failure | Detection | Handling | Test |
|---|---|---|---|
| Vendor 500 / timeout | HTTP status / timeout | Exponential backoff (4 tries), then `failed_manual`. Excluded from "verified" | `test_flaky_vendor_is_retried_with_backoff`, `test_vendor_down_…` |
| DB connector down | Connection error | Request **paused**, resumable; no evidence pack with gaps | `test_db_down_pauses_and_resumes`, `test_discovery_with_system_down_is_paused` |
| Invalid LLM JSON | Schema validation | 1 retry, then "needs human review" | `test_invalid_llm_json_retries_once_then_needs_review` |
| Plan targets the wrong person | Plan validator | Plan rejected with reasons; rules fallback shown for approval | `test_plan_targeting_another_person_is_rejected` |
| Residual PII after delete | Verify re-scan | Request "incomplete", residual locations listed, never a green tick | `test_residual_after_delete_makes_request_incomplete` |
| Audit log tampered with | `verify-chain` | Reports the exact row | `test_tampered_audit_row_is_detected_exactly` |
| Audit history rewritten *and* re-hashed (insider with DB write access) | `verify-chain --anchor SEQ:HASH`, using the anchor printed in an earlier evidence PDF | Reports that history before that entry was rewritten | `test_rewritten_history_is_caught_by_an_external_anchor` |
| Unknown / unverified identity | Account lookup + OTP to registered email | Rejected, nothing searched | `test_unknown_identity_is_rejected` |
| Retention-flagged record | Policy rule | Kept, with legal basis and expiry in the evidence | `test_retention_and_backup_handling` |
| Backup can't be edited | Connector capability `immutable` | "suppressed: expires with rotation" + suppression list | `test_retention_and_backup_handling` |

## Repo map

`veridel/` product · `demo/` the ChaiCart demo company (synthetic seed + mock vendors) · `eval/` evaluation (with an
**independent** checker that shares no code with the product) · `tests/` · `docs/LEGAL_BASIS.md` · `AI_DEV_LOG.md` ·
`PRIOR_WORK.md` · `LIMITATIONS.md` · `TESTS.md`

`Veridel Verified Data Deletion for Indian Startups.pdf` is the pitch deck written **before** the event (idea only, no code).
Two of its legal claims were wrong and are corrected everywhere else in this repo (see `AI_DEV_LOG.md` #1): the 48-hour
notice applies only to Rule 8 inactivity erasure, and failing to erase is capped at ₹50 crore, not ₹250 crore.

Built 21 Nov – 4 Dec 2026: first developed for the Global AI Builder's Challenge (21–28 Nov), then redesigned, hardened and deployed as a live demo for **INNOVATE INDIA – Hackathon 2026** (DevHarbour, Round 2). See the git history and `PRIOR_WORK.md`. Licence: MIT.
