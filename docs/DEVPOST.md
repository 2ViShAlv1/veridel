# Veridel: Devpost submission text (draft)

**Tagline:** Delete a customer's data everywhere, then prove it. Self-hosted, DPDP-ready, and the AI never sees raw personal data.

> Numbers come from `eval/results/*.md` (synthetic data, CPU-only laptop). Re-run `make eval` if you change anything.
> Labels in brackets (V1, A2, R3, D4…) are the official rubric checks. The full evidence map is in `docs/RUBRIC_MAP.md`.

---

## 1. Who it's for and why  [V1, V2, V3]

**User:** the CTO or solo backend dev at a ~15-person Indian D2C startup with no privacy team.

**Situation [V1]:** a customer writes "please delete my data". Under the **DPDP Act 2023 s.12(3)** the company must erase it, unless the law
requires keeping it. Under **s.8(7)(b)** it must also make its Data Processors (vendors) erase it, and under **DPDP Rules 2025 r.14(3)** it must
respond within **90 days**. Failing to erase falls under the Act's residual penalty: **up to ₹50 crore**. If retained data is then breached because of weak
safeguards, the cap is **₹250 crore** (s.8(5)). The substantive duties apply from **13 May 2027**.

**The problem in practice [V1, V2]:** one customer's data sits in the production DB, a legacy table nobody understands, the support
desk, S3 analytics exports, app logs, the CRM, the helpdesk vendor and last night's backup. Today it gets deleted with a hand-written script.
**Measured against the status quo [V2]:** a typical manual script (delete the `users` row and the CRM contact) leaves **13** copies of our
hard-case customer behind (5 and 4 for the two ordinary customers). Veridel leaves **0** residual copies, confirmed by an independent checker (`eval/results/completeness_*.md`).

## 2. What we built during the event (and prior work): development disclosure

All code, synthetic data, recognisers and evals were written between 21 and 28 Nov 2026; see the git history. Prior work: in Oct 2026 the author built
a separate deletion-audit agent ("Ghost Data Still Exists"). **No code was reused.** Only the general problem area overlaps.
Details are in `PRIOR_WORK.md`.

Built this week:
* **ChaiCart**, a fictional D2C company in `docker compose`: Postgres (including a messy `legacy_customers` table with
  `ref_no`, `contact`, `meta` JSON and Hinglish/Hindi notes), MongoDB support tickets and chats, S3 KYC PDFs and CSV exports, app logs,
  a mock CRM, a **deliberately flaky** mock helpdesk, and an immutable backup. **200 synthetic customers, 1,680 planted copies**, plus a
  ground-truth manifest.
* **Veridel's six steps**: discover, plan (with a validator and human approval), notify, delete (idempotent, retries, resumable),
  verify (a full re-scan), and evidence (a hash-chained audit log and PDF). Two triggers: **A** is the user's request; **B** is retention or inactivity with a 48-hour
  notice that is cancelled on login.
* Indian recognisers: Aadhaar with the Verhoeff checksum, PAN, GSTIN with its checksum, +91 mobile in 8 formats, UPI, IFSC, PIN.
* The eval suite, plus an **independent** residual checker that shares no code with the product.

## 3. How AI is used: AI disclosure  [A1–A4]

### In the product  [A1, A2]
| Job | Model | Why this choice (evidence) |
|---|---|---|
| **Who owns an identifier inside free text** (Hinglish: "naya number X… pati ka number Y") | Qwen 2.5 3B locally via Ollama (default, zero egress) or Claude `claude-opus-5-5` | Rules can't read "pati ka number". A wrong guess deletes another person's data. Measured below |
| Ambiguous fields (`ref_no`, `contact`, `meta.d_o_b`, `awb_no`) | Rules in local mode; Claude only if configured | **We measured Qwen 3B making this worse** (field F1 0.844 → 0.822), so local mode doesn't use it there |
| Plan drafting | Policy engine; Claude only if configured | Qwen's drafts changed 0 actions, ordered worse, failed validation once, and took 3–5 min on CPU |
| Everything structured (Aadhaar/Verhoeff, PAN, GSTIN, +91 in 8 formats, UPI, IFSC, PIN) | **No AI**: Presidio + custom recognisers | Deterministic and auditable |

**Project-specific decision [A2]: the LLM never sees raw values.** It gets column statistics and **format-preserving masked
text**: `<W:Xxxxx> ji ne call kiya, bola naya number <PHONE_1 UNKNOWN shape=NN NNN NN NNN> pe WhatsApp karo`. An allowlist keeps
common English, Hindi and Hinglish words and masks everything else, including every Indian first and last name Faker knows.
**Rules may only make the AI more cautious:** a relationship word just before an identifier (pati, son, bhai, mummy, neighbour…)
downgrades a "subject" verdict to "unclear", and records linked only through an AI-attributed identifier are marked **CONFIRM** for the approver.

**Evidence [A1, A2, A3]** (synthetic ChaiCart data, ground-truth manifest, `eval/results/`):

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
| Gemma 3 4B masked, no veto (second local model) | 15/23 | 0 | 8/11 | 1 |
| Gemma 3 4B masked + rules veto | 15/23 | 0 | 8/11 | **0** |

\*dangerous = a third party's identifier attributed to the customer (would delete someone else's data).

**What it shows about the limits [A3]:** masking did *not* cost accuracy here (ownership was 16/23 masked vs 13/23 unmasked). A 3B model is
useful for one narrow judgement (ownership) and harmful for others (field typing), so we use it only where it measurably helps. It
still leaves 6/23 "unclear", and those copies are not expanded, so a human must look. Temperature-0 runs of the local model still
varied across runs (1 vs 2 dangerous without the veto), which is why the veto and human confirmation exist. A second local model (Gemma 3 4B) made a dangerous error on a held-out note that the veto had never seen, and the veto removed it too, so the veto is not tuned to one model. Claude was **not measured**:
no API key was available. The code path, schema validation and refusal fallback are implemented.

### In development (Claude Code)  [A4]
Claude Code (Opus 5.5) wrote most of the code under my direction. Every significant output was checked by a test, an eval or
a review, and the outcomes are logged in `AI_DEV_LOG.md`. Examples:
* **Rejected:** the deck's claim that consent managers "don't find or delete data". A competitor check found truConsent advertises both.
* **Changed:** the masking layer's first version wrote shapes as `99999 99999`, which *itself* matched the phone regex. The privacy guard caught it.
* **Changed:** the all-values masking test found a real leak (the surname "D’Alia" survived as "Alia", a common English word). Name fragments are now blocked.
* **Rejected (by our own eval):** using the local LLM for field classification and plan drafting. The ablation showed they made things worse or added nothing.
* **Changed:** the ground-truth manifest (order rows are personal data through `user_id`) and the audit PII guard (it false-flagged hex hashes). Both were found by evals and tests, fixed, and logged.
* **Kept, with corrections:** the legal research. The deck's "48-hour notice for every deletion" and "₹250 crore for not deleting" were both wrong and are corrected throughout.

## 4. Access, use and results  [V3, R1, R2]
* Repo: https://github.com/2ViShAlv1/veridel · one command: `cp .env.example .env && docker compose up --build`, then open http://localhost:8000.
* Public demo (static snapshot of a real run): https://huggingface.co/spaces/Vishal-2109/veridel
* Video: https://drive.google.com/file/d/1uD5fjFLCam3HA2pVP6Zbeeiptni9B4Dg/view
* Results: `eval/results/` (ablation, ownership benchmark, completeness vs manual script, 3 identical repeat runs, tamper test). **43/43 tests pass** (`TESTS.md`). Screenshots: `docs/screenshots/`.
* **Practical to run [V3]:** self-hosted on the startup's own server: ~3 GB RAM, no GPU, no paid service needed (rules-only and
  local-LLM modes are free and run offline). The one real requirement, credentials for each system, is the same access the
  manual script already needs; vendors are reached through their own deletion APIs.

**Main process [R1]** (video 0:20–2:40, real app, no manual steps beyond typing the email, the emailed code and one approval click):
request → identity check → discover → plan (validator + approval) → erase with retries → verify re-scan → evidence PDF.

**Results across situations [R2]** (expected = every copy erased except those kept on purpose with a legal basis; checked by the independent checker):

| Case | What makes it different | Expected | Actual |
|---|---|---|---|
| R2 ordinary #1: Ananya | 14 copies in Postgres, Mongo, S3, logs, CRM, backup | complete, 0 residual | complete, **0 residual**, 6 kept on purpose (invoices, recent logs, backup), 4.1 s |
| R2 ordinary #2: Rohit | 10 copies, including the flaky helpdesk vendor | complete, 0 residual | complete, **0 residual**, 3 kept on purpose, 2.7 s |
| R2 repeat | Kavya 3×, each on freshly re-seeded data | same result each time | identical findings, plan and expansions; all complete; **0 residual** ×3 |
| R2 demanding: Kavya | 27 copies in 7 systems (the dashboard shows 20 *records*: it groups backup findings per file, while the independent checker counts every row, document, object and log line); legacy table `098480 12345`; Hinglish note with her new number and her husband's; KYC PDF; a same-name decoy customer | complete, 0 residual, decoy untouched, husband's number not followed | complete, **0 residual**, 11 kept on purpose, decoy untouched, husband = third party (113 s on CPU with local LLM) |

**Design [D1–D4]** (screenshots 02 and 05):
* **[D1]** One filled primary button per state (*Start request* → *Verify and start discovery* → *Approve and erase* → *Download evidence PDF*); the page title says the state in words ("Plan ready for your approval", "Erased and verified"); the verdict banner sits above all detail.
* **[D2]** The same six-step stepper, cards, status pills and colours on every page, including the error states (validator rejection, paused, failed step, incomplete).
* **[D3]** The user types **one** email. Veridel finds the other identifiers and every copy, and drafts each step with its legal basis, so the human does one review and one click instead of searching seven systems in eight phone formats.
* **[D4]** Related facts sit side by side: each identifier with *where found · who decided · owner · why*; each plan step with *action · legal basis · keep-until*; the verification table with *residual · kept on purpose + reason*; **CONFIRM** marks steps that depend on an AI decision.

## 5. Limitations and failure handling  [R3, A3]
Synthetic data only. CRM and helpdesk are **mocks**. The OTP and emails are **simulated** (Mailpit). The trigger-B notice window is **accelerated** in the
demo. Backups are suppressed, not rewritten. Single tenant, with no auth. The full list is in `LIMITATIONS.md`.

**Failure handling [R3]** (each has a test, listed in `TESTS.md`; two different causes are shown in the video: an *unavailable service* (flaky vendor, 1:45) and a *wrong plan* (validator, 1:25)): a vendor 500 or timeout is retried with backoff and then becomes `failed_manual`, with no green tick ·
a DB that goes down pauses the request so it can resume, and no evidence pack is produced with gaps · invalid LLM JSON gets 1 retry, then human review · a wrong-person plan is
rejected by the validator · residual PII makes the request "incomplete" with locations listed · a tampered audit row is named exactly, and a history rewritten *and* re-hashed is caught by the anchor printed in an earlier evidence PDF · an unknown identity is
rejected · retention-flagged records are kept with their legal basis · an immutable backup is suppressed with an expiry.

*Not legal advice.*
