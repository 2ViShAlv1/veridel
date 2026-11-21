# Veridel: verified data erasure for Indian startups (DPDP Act 2023)

> A customer asks you to delete their data. Their data is in your Postgres, Mongo support desk,
> S3 exports, app logs, CRM vendor, helpdesk vendor and last night's backup.
> **Veridel finds every copy, deletes it, re-scans to prove it's gone, and gives you a tamper-evident PDF for the auditor.**
> It runs on your own servers. The AI never sees raw personal data.

**Built for:** the CTO or solo backend dev at a ~15-person Indian D2C startup with no privacy team. They get a DPDP
erasure request and have 90 days to act on it (DPDP Rules 2025 r.14(3)).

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
| Ambiguous fields: `ref_no`, `contact`, `meta.d_o_b`, `awb_no` | **LLM** on profile stats + **masked** samples | Meaning comes from context. Rules flag random 12-digit courier numbers as Aadhaar |
| **Who owns a number in a Hinglish note**: "naya number X pe WhatsApp karo… pati ka number Y" | **LLM** on **masked** text | Rules can't tell the subject's new number from her husband's. Getting it wrong deletes another person's data |
| Deletion plan | Policy engine, plus an LLM draft with plain-English rationale | The **validator** has the final word: wrong person, missed system or retention-flagged → rejected |

**The project-specific AI decision:** the LLM **never sees raw values**, not even in local mode by default.
`<W:Xxxxx> ji ne call kiya, bola naya number <PHONE_1 UNKNOWN shape=NN NNN NN NNN> pe WhatsApp karo…`
is all the model gets, and it is enough to decide ownership. This is checked three ways:
1. `tests/test_masking.py` masks all ~4,000 synthetic text values and searches for every seeded value;
2. `tests/test_integration.py::test_llm_prompts_never_contain_raw_values` captures every prompt Veridel builds;
3. at runtime the gateway's **privacy guard** blocks any remote call whose payload still contains a recognisable identifier.

Every LLM response is JSON-schema validated. Veridel retries once, then marks the item **needs human review** and falls back
to rules. It never guesses silently.

Evaluation results (precision, recall and F1 per set-up, latency, cost, and what masking costs): **[eval/results/](eval/results/)**.

## Failure handling

| Failure | Detection | Handling | Test |
|---|---|---|---|
| Vendor 500 / timeout | HTTP status / timeout | Exponential backoff (4 tries), then `failed_manual`. Excluded from "verified" | `test_flaky_vendor_is_retried_with_backoff`, `test_vendor_down_…` |
| DB connector down | Connection error | Request **paused**, resumable; no evidence pack with gaps | `test_db_down_pauses_and_resumes`, `test_discovery_with_system_down_is_paused` |
| Invalid LLM JSON | Schema validation | 1 retry, then "needs human review" | `test_invalid_llm_json_retries_once_then_needs_review` |
| Plan targets the wrong person | Plan validator | Plan rejected with reasons; rules fallback shown for approval | `test_plan_targeting_another_person_is_rejected` |
| Residual PII after delete | Verify re-scan | Request "incomplete", residual locations listed, never a green tick | `test_residual_after_delete_makes_request_incomplete` |
| Audit log tampered with | `verify-chain` | Reports the exact row | `test_tampered_audit_row_is_detected_exactly` |
| Unknown / unverified identity | Account lookup + OTP to registered email | Rejected, nothing searched | `test_unknown_identity_is_rejected` |
| Retention-flagged record | Policy rule | Kept, with legal basis and expiry in the evidence | `test_retention_and_backup_handling` |
| Backup can't be edited | Connector capability `immutable` | "suppressed: expires with rotation" + suppression list | `test_retention_and_backup_handling` |

## Repo map

`veridel/` product · `demo/` the ChaiCart demo company (synthetic seed + mock vendors) · `eval/` evaluation (with an
**independent** checker that shares no code with the product) · `tests/` · `docs/LEGAL_BASIS.md` · `AI_DEV_LOG.md` ·
`PRIOR_WORK.md` · `LIMITATIONS.md` · `TESTS.md`

Built during the Global AI Builder's Challenge, 21–28 Nov 2026. See the git history and `PRIOR_WORK.md`.
