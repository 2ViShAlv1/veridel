# Veridel: Phase 1 plan (for approval)

Written 21 Nov 2026. Deadline: **29 Nov 2026, 04:30 IST** (28 Nov, 15:00 PST).
Legal citations are in [`LEGAL_BASIS.md`](LEGAL_BASIS.md). Not legal advice.

---

## 1. Judge-style critique of the idea

### Strong
- **A real, dated problem with a named user.** The CTO or solo backend dev at a 15-person D2C startup receives a DPDP erasure request with a 90-day clock (Rule 14(3)). Duties apply from May 2027.
- **"Verify, not just log" is the right hook.** Checking with an independent re-scan that the data is gone is something you can demo and measure (residual = 0).
- **The privacy architecture is a genuine AI design decision.** "The LLM never sees raw values" can be tested, and it gives us an ablation (see §5).

### Weak or inaccurate (fix before anything is built)

| # | Problem | Severity | Fix |
|---|---|---|---|
| 1 | **"₹250 crore" is the wrong penalty for not deleting.** ₹250 crore is the cap for the s.8(5) security-safeguards failure. Failing to erase falls under the residual entry, **up to ₹50 crore** | High: a privacy-literate judge will catch it | Say "up to ₹50 crore for failing to erase, ₹250 crore if retained data is breached through weak safeguards" |
| 2 | **48-hour notice presented as universal.** It is Rule 8(2), for inactivity erasure by **Third Schedule** platforms only | High | Two triggers (A: request, B: retention). Already built into the design |
| 3 | **ChaiCart (a 15-person D2C brand) is not a Third Schedule fiduciary** (that needs ≥ 2 crore users). So the trigger B demo *as Rule 8* doesn't apply to our own persona | Medium | Trigger B runs under s.8(7)/(8) with the notice as `best-practice` mode; `mandatory` mode is for Third Schedule platforms. Say this on screen |
| 4 | **Rule 8(3) requires keeping processing logs for at least 1 year**, which conflicts with "delete the log line" | Medium, and it's an opportunity: few teams will spot it | Recent log lines → `retain-with-legal-basis (Rule 8(3))` with an expiry date. Older lines are deleted. The demo shows both |
| 5 | **The competitor gap is overstated.** truConsent advertises code and DB discovery plus erasure requests. Truyo, OneTrust and Securiti all market DPDP modules. "ConsentOS" turned up nothing in search. Ethyca ships the open-source Fides project (from memory, not re-verified) | High: one Google search by a judge breaks the claim | Drop "they don't find or delete". Claim only what we can prove: **independent verification re-scan + hash-chained evidence + LLM never sees raw values + Indian recognisers + self-hosted, free**. Never say "nobody else does X" |
| 6 | **"Only hashed receipts leave" is false in Claude mode.** Column names and masked samples go to Anthropic | Medium | State it exactly: *local mode = zero egress; Claude mode = schema metadata plus masked samples only, and that is proven by a test* |
| 7 | **The masked-sample example `98XXXXXX21` leaks 4 digits** of a real number | Low/Med | Default to **shape masking** (`NNNNNNNNNN`, `a***@gmail.com`, `AAAAA9999A`), and make partial masking a setting. Decision D4 |
| 8 | **Contradiction: the LLM must catch PII in free text that rules missed, but must not see raw values.** Names and street addresses in a Hinglish note *are* raw values | High: it is the core of the AI story | Free text is pre-masked (all digit runs, emails, handles, plus spaCy PERSON/LOC spans → typed placeholders) before Claude sees it. The LLM judges context ("mera naya number `<NUM10>` hai" → phone). **We measure what masking costs in recall** (§5, ablation b vs b′). Local mode can see unmasked text because nothing leaves the machine |
| 9 | **Scope is far too large for 7 days solo:** Next.js + Celery + MySQL + Mongo + MinIO + 2 vendors + Ollama + eval + PDF | High | Cut MySQL first. Recommend HTMX over Next.js and a Postgres job queue over Celery (decisions D1/D2) |
| 10 | **Identity verification is hand-waved** | Medium | Simulated OTP to the subject's registered email via Mailpit, **labelled simulated**. Unknown identity → rejected |
| 11 | **New Claude models reject `temperature`** (400 error), so "temperature 0" isn't possible there | Low | Repeat-run eval reports Claude's real variance; Ollama uses `temperature: 0, seed: 42`. Structured outputs keep the shape stable |
| 12 | **"Signed DPA, staging trial, AWS Mumbai"** in the deck aren't built | Low | They go in WON'T / roadmap only |

### Environment risks found on this laptop
- **Only 12 GB of disk free (94% used).** Images (Postgres, Mongo, MinIO, Mailpit, app with spaCy and WeasyPrint) come to ~3 GB, plus Qwen2.5-3B at ~2 GB. That fits, but **Next.js node_modules (~0.5 GB) and Qwen 7B (~4.7 GB) are a squeeze.** `gemma3` (4B) is already installed and can be the zero-download local fallback.
- **`docker` is podman 4.9 + docker-compose 1.29** and `podman.socket` is inactive. I'll run `systemctl --user enable --now podman.socket`, write a compose file that works on both real Docker and podman, and test with `docker-compose up`.
- **The Devpost page returns HTTP 403 to automated fetch.** I couldn't get the 25-check rubric. **Please paste it** (or allow me to open it in your Chrome).
- `gh` is not installed. We need it only for publishing the repo.

---

## 2. Final scope

| Item | Tier | Day | Notes |
|---|---|---|---|
| ChaiCart compose env: Postgres (users, orders, addresses, legacy_customers with `ref_no`/`contact`/`meta`/`notes`), Mongo (tickets, chats), MinIO (KYC/invoice/analytics CSV), log files, CRM stub, flaky helpdesk stub, pg_dump backup | MUST | 21–22 | Synthetic data only (Faker `en_IN` + hand-written Hinglish templates) |
| Ground-truth manifest (`seed/manifest.json`) | MUST | 21 | Generated by the seeder, so it can't drift from the data |
| Recognisers: Aadhaar + Verhoeff, PAN, GSTIN (+checksum), +91 mobile (all formats), UPI, PIN, IFSC, email | MUST | 22 | Unit-tested with valid and invalid examples |
| Schema profiler + masked-sample builder | MUST | 22 | |
| LLM gateway: `claude` / `ollama-local` / `rules-only`, JSON-schema validation, 1 retry → `needs_human_review`, prompt logging in test mode | MUST | 22 | |
| No-raw-value-in-prompt test | MUST | 22 | Asserts every seeded PII value is absent from every logged prompt |
| Identity resolution (phone/email normalisation, FK + value join graph, LLM-suggested link columns) | MUST | 23 | |
| Plan drafter (LLM) + rule validator + human approval | MUST | 23 | |
| Executor: idempotent connectors, backoff, dry-run, per-step status, resumable | MUST | 23 | |
| Verify re-scan (product) + **independent checker** (`eval/independent_check.py`, brute force, no shared code) | MUST | 24 | |
| Hash-chained audit log + `verify_chain` | MUST | 24 | |
| Evidence PDF (WeasyPrint) | MUST | 24 | |
| Dashboard: list, detail with live 6-step view, plan approval, PDF download | MUST | 25 | |
| Eval suite (ablation, completeness, baseline, repeat, hard case, tamper) | MUST | 26 | |
| Failure tests (all 9 rows of the failure table) | MUST | 26 | |
| Trigger B: retention → notice → cancel on login (accelerated, labelled) | SHOULD | 25 | Cut first if behind on the 25th |
| Mailpit notices | SHOULD | 24 | Cheap; needed for the simulated OTP anyway |
| MySQL connector | SHOULD → **cut** | — | Recommend cutting now; it adds nothing to the demo |
| Real SaaS, prod auth/RBAC, signed DPA, AWS, multi-tenant | WON'T | — | Listed in LIMITATIONS.md |

---

## 3. Stack decisions (my recommendation; waiting for your OK)

| # | Decision | Recommendation | Why |
|---|---|---|---|
| D1 | UI | **FastAPI + Jinja + HTMX + Tailwind (standalone CLI, no Node)** | Saves ~1 day and ~0.5 GB of disk. One container, and no duplicated TypeScript API types. Live progress works through HTMX SSE. Judges score the video, and HTMX can look just as clean. Deviation from the deck: disclose it |
| D2 | Jobs | **Postgres-backed job queue** (`SELECT … FOR UPDATE SKIP LOCKED`) + one worker process + `tenacity` backoff. **Drop Celery and Redis** | Resumability ("DB connector down → paused, resumable") needs per-step state in Postgres anyway. Celery adds a broker, config and failure modes, but no demo value. Retry-on-screen is our own code, which shows better |
| D3 | Local LLM | **Ollama on the host** (already installed, v0.24), `qwen2.5:3b-instruct` Q4 (~1.9 GB) as primary, `gemma3` 4B (already on disk) as a second point. Skip 7B unless disk allows | CPU-only, so 3B keeps classification latency sensible. Ollama supports JSON-schema `format` and `seed` |
| D4 | Claude model | **`claude-opus-5-5`** ($4 / $20 per M tokens) via the official `anthropic` SDK with structured outputs (`messages.parse` / `output_config.format`), effort `low` for column classification | Highest quality for the comparison. If you want a cheaper Claude tier in the ablation too (e.g. Haiku 5.5 at $0.10/$0.50), that's your call; it's easy to add as a fourth set-up |
| D5 | Masking | **Shape masking by default** (digits → `N`, keep the email domain and separators), partial masking (`98NNNNNN21`) as an option | Fixes critique #7 |
| D6 | Our own state DB | Same Postgres server, separate database `veridel` (ChaiCart uses `chaicart`) | Saves RAM and disk; the separation is still clear |

---

## 4. Architecture

```mermaid
flowchart LR
  subgraph Company["Company network (docker compose)"]
    direction LR
    UI["Dashboard<br/>FastAPI + HTMX"] --> API["Veridel API<br/>FastAPI"]
    API --> VDB[("veridel DB<br/>requests, plans, steps,<br/>audit_log (hash chain)")]
    W["Worker<br/>pg job queue + backoff"] --> VDB
    W --> CONN{{"Connectors<br/>(idempotent, capability flags)"}}
    CONN --> PG[("ChaiCart Postgres")]
    CONN --> MG[("MongoDB<br/>tickets, chats")]
    CONN --> S3[("MinIO<br/>KYC, invoices, CSV")]
    CONN --> LOG["App log files"]
    CONN --> CRM["CRM stub"]
    CONN --> HD["Helpdesk stub<br/>(flaky)"]
    CONN --> BK["pg_dump backup<br/>(read-only → suppress)"]
    W --> DISC["Discovery<br/>Presidio + Indian recognisers<br/>+ schema profiler"]
    DISC --> MASK["Masking layer<br/>(no raw values out)"]
    MASK --> GW["LLM gateway<br/>schema-validated JSON"]
    GW --> OLL["Ollama (host)<br/>qwen2.5:3b"]
    W --> PDF["Evidence PDF<br/>WeasyPrint"]
    W --> MAIL["Mailpit<br/>(OTP + notices)"]
  end
  GW -. "masked metadata only<br/>(Claude mode)" .-> CL["Claude API"]
  IND["eval/independent_check.py<br/>(no shared code)"] -.-> PG & MG & S3 & LOG & CRM & HD
```

Request lifecycle (trigger A):
`received → identity_verified → discovering → plan_draft → plan_approved → executing → verifying → complete | incomplete | paused`

---

## 5. AI design and the key ablation

| Job | Who does it | Why |
|---|---|---|
| Structured PII (Aadhaar, PAN, GSTIN, phone, email, UPI, IFSC, PIN) | Rules (Presidio + checksums) | Deterministic and auditable; checksums kill false positives |
| Ambiguous columns (`ref_no`, `contact`, `meta`) | LLM on **profile + masked samples** | Column semantics come from context, not values |
| Free text and Hinglish notes | Rules mask what they can → LLM classifies the masked text | Rules miss "mera naya no. hai…", names and addresses in prose |
| Identity linking | Deterministic graph (normalised phone/email, FKs) + LLM-suggested link columns | The LLM proposes; values are matched in code |
| Deletion plan | LLM drafts → **rule validator** → human approves | The validator rejects wrong subject, missed system, or a retention-flagged record |

**Eval set-ups (discovery P/R/F1 per system and per PII type, plus latency and cost):**
- (a) rules only
- (b) rules + Claude (masked input: the product)
- (b′) rules + Claude, **unmasked**: synthetic data, eval only. This measures **what the privacy guarantee costs**, and it is our project-specific AI decision with evidence
- (c) rules + local Qwen (masked)
- (c′) rules + local Qwen, unmasked (allowed in local mode)

The headline chart is F1 by set-up, plus a table of the fields that only the LLM caught and the ones it got wrong.

---

## 6. Repo tree

```
veridel/
├── docker-compose.yml          # demo env + veridel
├── .env.example
├── pyproject.toml              # uv, Python 3.12
├── veridel/
│   ├── config.py
│   ├── api/                    # FastAPI routes (JSON + HTMX views)
│   ├── web/templates/, static/ # dashboard
│   ├── worker.py               # pg job queue runner
│   ├── models.py, db.py        # SQLAlchemy + Alembic-lite migrations
│   ├── discovery/
│   │   ├── recognisers/        # aadhaar.py (Verhoeff), pan.py, gstin.py, phone_in.py, upi.py, ifsc.py, pin.py
│   │   ├── profiler.py
│   │   ├── masking.py
│   │   └── scanner.py
│   ├── identity.py             # normalisation + link graph
│   ├── llm/
│   │   ├── gateway.py          # provider switch, schema validation, retry, prompt log
│   │   ├── claude.py, ollama.py, rules_only.py
│   │   └── schemas/            # JSON schemas for every LLM response
│   ├── planning/drafter.py, validator.py, policy.py   # retention rules, Rule 8(3)
│   ├── connectors/             # base.py (capabilities), postgres.py, mongo.py, s3.py, logs.py, http_vendor.py, backup.py
│   ├── executor.py
│   ├── verify.py
│   ├── audit.py                # hash chain + verify_chain
│   ├── evidence/pdf.py, templates/
│   ├── retention.py            # trigger B
│   └── cli.py                  # `veridel ...`
├── demo/
│   ├── seed/generate.py        # writes data + manifest.json
│   ├── vendors/crm.py, helpdesk.py
│   └── backup/
├── eval/
│   ├── independent_check.py
│   ├── discovery_ablation.py, completeness.py, baseline_manual.py, repeat.py, hard_case.py, tamper.py
│   └── results/
├── tests/
├── docs/LEGAL_BASIS.md, PHASE1_PLAN.md, architecture.md
├── README.md, TESTS.md, LIMITATIONS.md, AI_DEV_LOG.md, PRIOR_WORK.md
```

---

## 7. Data model (`veridel` DB)

| Table | Key columns |
|---|---|
| `erasure_request` | id, trigger (`A_request` / `B_retention`), status, subject_ref (salted hash), identifiers_enc (Fernet-encrypted raw identifiers, **purged after evidence**), identity_verified_at, received_at, due_at (+90 d), llm_provider |
| `finding` | id, request_id, system, locator (JSON: table/pk/column, collection/_id/path, bucket/key, file/line, vendor/id), pii_type, detector (`rule`/`llm`), confidence, masked_preview, retention_flag, needs_review |
| `plan` | id, request_id, version, status (`draft`/`rejected`/`approved`), plan_json, validator_report, drafted_by, approved_by, approved_at |
| `plan_step` | id, plan_id, ord, system, locator, action (`delete`/`anonymise`/`retain_legal_basis`/`suppress`), legal_basis, rollback_note, idempotency_key, status (`pending`/`running`/`done`/`failed_manual`/`suppressed`/`retained`), attempts, last_error, receipt_hash |
| `verification` | request_id, system, passed, residual (masked locators), checked_at |
| `audit_log` | seq, ts, request_id, event, payload (hashes only), prev_hash, hash = SHA-256(prev_hash ‖ canonical JSON) |
| `suppression` | identifier_hash, source, expires_at |
| `notice` | id, subject_ref, kind, sent_at, window_ends_at, cancelled_at, cancel_reason, accelerated (bool) |
| `llm_call` | id, provider, model, purpose, prompt (test mode only), response, valid, latency_ms, tokens_in/out, cost |
| `job` | id, kind, request_id, run_after, attempts, locked_at, status |

---

## 8. API

| Method & path | Purpose |
|---|---|
| `POST /api/requests` | Create a trigger A request (email and/or phone) |
| `POST /api/requests/{id}/otp` · `POST /api/requests/{id}/verify-identity` | Simulated OTP via Mailpit |
| `POST /api/requests/{id}/discover` | Queue discovery |
| `GET /api/requests/{id}` · `/findings` · `/events` (SSE) | Status, findings, live progress |
| `POST /api/requests/{id}/plan` | Draft plan (LLM + validator) |
| `POST /api/plans/{id}/approve` · `/reject` | Human gate |
| `POST /api/requests/{id}/execute?dry_run=true` | Run the plan |
| `POST /api/requests/{id}/resume` | Resume a paused request |
| `POST /api/requests/{id}/verify` | Re-scan |
| `GET /api/requests/{id}/evidence.pdf` | Evidence pack |
| `GET /api/audit/verify` | `verify_chain` |
| `POST /api/retention/run` · `POST /api/hooks/login` · `POST /api/notices/{id}/cancel` | Trigger B |
| `GET /api/requests` · `GET /healthz` | List, health |
| Mock vendor (CRM, helpdesk): `GET /contacts?q=`, `GET /contacts/{id}`, `DELETE /contacts/{id}` → `{receipt_id, deleted_at}` | Data Processor stubs |

CLI: `veridel request new --email … && veridel run <id> --auto-approve`, `veridel verify-chain`, `veridel eval all`.

---

## 9. Day-by-day plan

| Date (IST) | Goal | Definition of done |
|---|---|---|
| **Fri 21** (rest of today) | Repo, compose env, seeder + manifest | `docker-compose up` brings up all ChaiCart systems with ~200 synthetic users; manifest written; first commits |
| **Sat 22** | Recognisers, profiler, masking, LLM gateway, discovery | Discovery CLI produces findings; no-raw-value test green; first ablation numbers (rules only) |
| **Sun 23** | Identity resolution, plan drafter + validator, executor | CLI goes from request to executed plan in dry-run, then for real; flaky vendor retries |
| **Mon 24** | Verify, independent checker, audit chain, PDF, Mailpit | **The whole 6-step CLI flow works end to end** ← checkpoint: if it doesn't, cut trigger B |
| **Tue 25** | Dashboard (+ trigger B if on track) | Main flow clickable "new request → PDF" |
| **Wed 26** | Eval suite + failure tests | `eval/results/*` tables and charts; TESTS.md filled in |
| **Thu 27** | Polish, README, LIMITATIONS, AI_DEV_LOG, record video | Video draft |
| **Fri 28 → Sat 29 04:30** | Devpost write-up, secret scan, publish repo, buffer | Submitted by **Fri 28, 23:00 IST** (5.5 h buffer) |

---

## 10. Decisions I need from you

1. **D1** HTMX instead of Next.js?
2. **D2** Postgres job queue instead of Celery + Redis?
3. Cut the **MySQL** connector now?
4. Claude model for the ablation: `claude-opus-5-5` only, or also a cheaper tier?
5. Do you have an **Anthropic API key** for the eval runs? (Rough cost: a few dollars; I'll measure it.)
6. **Paste the Devpost rubric** (25 checks); the page blocks automated fetches.
7. OK to run `systemctl --user enable --now podman.socket` and pull ~3 GB of images plus `qwen2.5:3b` (~1.9 GB)?
