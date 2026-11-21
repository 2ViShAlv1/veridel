# Veridel: Devpost submission text (draft)

**Tagline:** Delete a customer's data everywhere, then prove it. Self-hosted, DPDP-ready, and the AI never sees raw personal data.

> Numbers come from `eval/results/*.md` (synthetic data, CPU-only laptop). Re-run `make eval` if you change anything.
> Rubric labels: map each claim below to the official check IDs once the rubric is pasted in (see `docs/RUBRIC_MAP.md`).

---

## 1. Who it's for and why

**User:** the CTO or solo backend dev at a ~15-person Indian D2C startup with no privacy team.

**Situation:** a customer writes "please delete my data". Under the **DPDP Act 2023 s.12(3)** the company must erase it, unless the law
requires keeping it. Under **s.8(7)(b)** it must also make its Data Processors (vendors) erase it, and under **DPDP Rules 2025 r.14(3)** it must
respond within **90 days**. Failing to erase falls under the Act's residual penalty: **up to ₹50 crore**. If retained data is then breached because of weak
safeguards, the cap is **₹250 crore** (s.8(5)). The substantive duties apply from **13 May 2027**.

**The problem in practice:** one customer's data sits in the production DB, a legacy table nobody understands, the support
desk, S3 analytics exports, app logs, the CRM, the helpdesk vendor and last night's backup. Today it gets deleted with a hand-written script.
**Measured:** a typical manual script (delete the `users` row and the CRM contact) leaves **13** copies of our
hard-case customer behind (5 and 4 for the two ordinary customers). Veridel leaves **0** residual copies, confirmed by an independent checker (`eval/results/completeness_*.md`).

## 2. What we built during the event (and prior work)

All code, synthetic data, recognisers and evals were written between 21 and 28 Nov 2026; see the git history. Prior work: in Oct 2026 the author built
a separate deletion-audit agent ("Ghost Data Still Exists"). **No code was reused.** Only the general problem area overlaps.
Details are in `PRIOR_WORK.md`.

Built this week:
* **ChaiCart**, a fictional D2C company in `docker compose`: Postgres (including a messy `legacy_customers` table with
  `ref_no`, `contact`, `meta` JSON and Hinglish/Hindi notes), MongoDB support tickets and chats, S3 KYC PDFs and CSV exports, app logs,
  a mock CRM, a **deliberately flaky** mock helpdesk, and an immutable backup. **200 synthetic customers, 1,621 planted copies**, plus a
  ground-truth manifest.
* **Veridel's six steps**: discover, plan (with a validator and human approval), notify, delete (idempotent, retries, resumable),
  verify (a full re-scan), and evidence (a hash-chained audit log and PDF). Two triggers: **A** is the user's request; **B** is retention or inactivity with a 48-hour
  notice that is cancelled on login.
* Indian recognisers: Aadhaar with the Verhoeff checksum, PAN, GSTIN with its checksum, +91 mobile in 8 formats, UPI, IFSC, PIN.
* The eval suite, plus an **independent** residual checker that shares no code with the product.

## 3. How AI is used

### In the product
| Job | Model | Why this choice (evidence) |
|---|---|---|
| **Who owns an identifier inside free text** (Hinglish: "naya number X… pati ka number Y") | Qwen 2.5 3B locally via Ollama (default, zero egress) or Claude `claude-opus-5-5` | Rules can't read "pati ka number". A wrong guess deletes another person's data. Measured below |
| Ambiguous fields (`ref_no`, `contact`, `meta.d_o_b`, `awb_no`) | Rules in local mode; Claude only if configured | **We measured Qwen 3B making this worse** (field F1 0.844 → 0.822), so local mode doesn't use it there |
| Plan drafting | Policy engine; Claude only if configured | Qwen's drafts changed 0 actions, ordered worse, failed validation once, and took 3–5 min on CPU |
| Everything structured (Aadhaar/Verhoeff, PAN, GSTIN, +91 in 8 formats, UPI, IFSC, PIN) | **No AI**: Presidio + custom recognisers | Deterministic and auditable |

**Project-specific decision: the LLM never sees raw values.** It gets column statistics and **format-preserving masked
text**: `<W:Xxxxx> ji ne call kiya, bola naya number <PHONE_1 UNKNOWN shape=NN NNN NN NNN> pe WhatsApp karo`. An allowlist keeps
common English, Hindi and Hinglish words and masks everything else, including every Indian first and last name Faker knows.
**Rules may only make the AI more cautious:** a relationship word just before an identifier (pati, son, bhai, mummy, neighbour…)
downgrades a "subject" verdict to "unclear", and records linked only through an AI-attributed identifier are marked **CONFIRM** for the approver.

**Evidence** (synthetic ChaiCart data, ground-truth manifest, `eval/results/`):

| Set-up | Field F1 | Customer-level recall / precision | LLM calls (10 customers) |
|---|---|---|---|
| Rules only | 0.844 | 0.990 / 1.000 | 0 |
| Rules + Qwen for everything (masked) | 0.822 | 1.000 / 1.000 | 12 (~7 min) |
| Rules + Qwen for everything (UNMASKED, eval only) | 0.836 | 1.000 / 1.000 | 12 |
| **Shipped local default**: rules fields + Qwen ownership (masked) | **0.844** | **1.000 / 1.000** | **2** |

Ownership benchmark (18 dev + 10 **held-out** notes in English/Hinglish/Hindi, 34 labelled identifiers):

| Set-up | Dev correct | Dev dangerous* | Held-out correct | Held-out dangerous* |
|---|---|---|---|---|
| Rules only | 0/23 (all "unclear") | 0 | 0/11 | 0 |
| Qwen 3B masked, no veto | 16/23 | 1 (2 in an earlier run) | 7/11 | 0 |
| **Qwen 3B masked + rules veto (shipped)** | **16/23** | **0** | **7/11** | **0** |

\*dangerous = a third party's identifier attributed to the customer (would delete someone else's data).

**What it shows about the limits:** masking did *not* cost accuracy here (ownership was 16/23 masked vs 13/23 unmasked). A 3B model is
useful for one narrow judgement (ownership) and harmful for others (field typing), so we use it only where it measurably helps. It
still leaves 6/23 "unclear", and those copies are not expanded, so a human must look. Temperature-0 runs of the local model still
varied across runs (1 vs 2 dangerous without the veto), which is why the veto and human confirmation exist. Claude was **not measured**:
no API key was available during the event. The code path, schema validation and refusal fallback are implemented.

### In development (Claude Code)
Claude Code (Opus 5.5) wrote most of the code under my direction. Every significant output was checked by a test, an eval or
a review, and the outcomes are logged in `AI_DEV_LOG.md`. Examples:
* **Rejected:** the deck's claim that consent managers "don't find or delete data". A competitor check found truConsent advertises both.
* **Changed:** the masking layer's first version wrote shapes as `99999 99999`, which *itself* matched the phone regex. The privacy guard caught it.
* **Changed:** the all-values masking test found a real leak (the surname "D’Alia" survived as "Alia", a common English word). Name fragments are now blocked.
* **Rejected (by our own eval):** using the local LLM for field classification and plan drafting. The ablation showed they made things worse or added nothing.
* **Changed:** the ground-truth manifest (order rows are personal data through `user_id`) and the audit PII guard (it false-flagged hex hashes). Both were found by evals and tests, fixed, and logged.
* **Kept, with corrections:** the legal research. The deck's "48-hour notice for every deletion" and "₹250 crore for not deleting" were both wrong and are corrected throughout.

## 4. Access, use and results
* Repo: {REPO_URL} · one command: `cp .env.example .env && docker compose up --build`, then open http://localhost:8000.
* Video: {VIDEO_URL}
* Results: `eval/results/` (ablation, ownership benchmark, completeness vs manual script, 3 identical repeat runs, tamper test). **40/40 tests pass** (`TESTS.md`). Screenshots: `docs/screenshots/`.

## 5. Limitations and failure handling
Synthetic data only. CRM and helpdesk are **mocks**. The OTP and emails are **simulated** (Mailpit). The trigger-B notice window is **accelerated** in the
demo. Backups are suppressed, not rewritten. Single tenant, with no auth. The full list is in `LIMITATIONS.md`.

Failure handling (each has a test, listed in `TESTS.md`): a vendor 500 or timeout is retried with backoff and then becomes `failed_manual`, with no green tick ·
a DB that goes down pauses the request so it can resume, and no evidence pack is produced with gaps · invalid LLM JSON gets 1 retry, then human review · a wrong-person plan is
rejected by the validator · residual PII makes the request "incomplete" with locations listed · a tampered audit row is named exactly · an unknown identity is
rejected · retention-flagged records are kept with their legal basis · an immutable backup is suppressed with an expiry.

*Not legal advice.*
