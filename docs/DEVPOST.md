# Veridel: Devpost submission text (draft)

**Tagline:** Delete a customer's data everywhere, then prove it. Self-hosted, DPDP-ready, and the AI never sees raw personal data.

> Numbers in this draft come from `eval/results/*.md`. Re-run `make eval` (or the commands in TESTS.md) and update them if you change anything.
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
**Measured:** a typical manual script (delete the `users` row and the CRM contact) leaves **{MANUAL_MISSED}** copies of our
hard-case customer behind. Veridel leaves **0** residual copies, confirmed by an independent checker (`eval/results/completeness_*.md`).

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
| Job | Model | Why this choice |
|---|---|---|
| Ambiguous columns (`ref_no`, `contact`, `meta.d_o_b`, `awb_no`) | Qwen 2.5 3B (local, Ollama) **or** Claude (`claude-opus-5-5`) | Meaning comes from context. Rules flag random 12-digit courier numbers as Aadhaar |
| **Who owns an identifier inside free text** (Hinglish: "naya number X… pati ka number Y") | the same | Rules can't tell the customer's new number from her husband's. A wrong guess deletes another person's data |
| Plan draft with plain-English rationale | the same | Explains the plan to the approver. A rule **validator** has the final say |
| Everything structured | **No AI**: Presidio + custom recognisers | Deterministic and auditable |

**Project-specific decision: the LLM never sees raw values.** It gets column statistics and **format-preserving masked
samples** (`<PHONE_1 shape=NN NNN NN NNN>`, `<W:Xxxxx>` for unknown words, `<HI>` for unknown Hindi words). An allowlist keeps
common English, Hindi and Hinglish words and masks everything else, minus every Indian first and last name Faker knows.
**Evidence that it works and what it costs** (synthetic data, `eval/results/discovery_ablation.md`):

{ABLATION_TABLE}

Reading it: {ABLATION_READING}

**Quality checks and limits:** every response is validated against a JSON schema (one retry, then *needs human review*). The plan validator
rejects wrong-person, missed-system and retention violations, and that is tested. The privacy guard blocks any remote payload that still contains a
recognisable identifier. **Limits:** on a CPU the local model takes minutes ({CLASSIFY_S} s schema classification, cached per company);
masking hides names, so name-only evidence is lost; LLM ownership verdicts are shown to the approver, not trusted blindly.
Repeat runs: {REPEAT_SUMMARY}.

### In development (Claude Code)
Claude Code (Opus 5.5) wrote most of the code under my direction. Every significant output was checked by a test, an eval or
a review, and the outcomes are logged in `AI_DEV_LOG.md`. Examples:
* **Rejected:** the deck's claim that consent managers "don't find or delete data". A competitor check found truConsent advertises both.
* **Changed:** the masking layer's first version wrote shapes as `99999 99999`, which *itself* matched the phone regex. The privacy guard caught it.
* **Changed:** the all-values masking test found a real leak (the surname "D’Alia" survived as "Alia", a common English word). Name fragments are now blocked.
* **Kept, with corrections:** the legal research. The deck's "48-hour notice for every deletion" and "₹250 crore for not deleting" were both wrong and are corrected throughout.

## 4. Access, use and results
* Repo: {REPO_URL} · one command: `cp .env.example .env && docker compose up --build`, then open http://localhost:8000.
* Video: {VIDEO_URL}
* Results: `eval/results/` (ablation, completeness vs manual script, repeat runs, tamper test). Test matrix: `TESTS.md`.

## 5. Limitations and failure handling
Synthetic data only. CRM and helpdesk are **mocks**. The OTP and emails are **simulated** (Mailpit). The trigger-B notice window is **accelerated** in the
demo. Backups are suppressed, not rewritten. Single tenant, with no auth. The full list is in `LIMITATIONS.md`.

Failure handling (each has a test, listed in `TESTS.md`): a vendor 500 or timeout is retried with backoff and then becomes `failed_manual`, with no green tick ·
a DB that goes down pauses the request so it can resume, and no evidence pack is produced with gaps · invalid LLM JSON gets 1 retry, then human review · a wrong-person plan is
rejected by the validator · residual PII makes the request "incomplete" with locations listed · a tampered audit row is named exactly · an unknown identity is
rejected · retention-flagged records are kept with their legal basis · an immutable backup is suppressed with an expiry.

*Not legal advice.*
