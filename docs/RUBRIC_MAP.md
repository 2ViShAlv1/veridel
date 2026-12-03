# Rubric → evidence map

Official rubric: the "Full judging rubric" on the challenge's Devpost Resources page (read 21 Nov 2026). 100 points: V 20 · A 30 · R 30 · D 20.
Each checkbox below points at where a judge can see the evidence: the video timestamp (`docs/DEMO_SCRIPT.md`), the Devpost text
(`docs/DEVPOST.md`, which carries the same labels), and the file, test, chart or screenshot behind it.

## V — Problem Value & Practicality (20)

| Check | Pts | Evidence |
|---|---|---|
| **V1a** Credible evidence of a specific need | 4 | Published sources: DPDP Act s.12(3), s.8(7)(b), Rules r.14(3) 90-day clock, penalty Schedule (₹50 cr residual; ₹250 cr for s.8(5)), commencement 13 May 2027 (Gazette G.S.R. 846(E)): `docs/LEGAL_BASIS.md`, DEVPOST §1. Concrete example: one customer's data spread over 8 places (DEVPOST §1, video 0:00–0:20) |
| **V1b** Realistic use example connecting capability to need | 4 | Kavya's request end to end: email → OTP → 20 records in 7 systems → plan with legal basis → erase → 0 residual → PDF. Video 0:20–2:40; screenshots 01–06 |
| **V2a** Reasonable comparison, with its source stated | 3 | Status quo = a hand-written deletion script (delete the `users` row and the CRM contact). Measured by our own head-to-head test on the same synthetic data, counted by an independent checker: `eval/results/completeness_ollama-local.md`. DEVPOST §1 and §4 |
| **V2b** Comparison supports a specific benefit | 5 | Manual script leaves **5 / 4 / 13** copies; Veridel leaves **0** (and lists the 6 / 3 / 11 kept on purpose with legal basis). It also produces evidence (PDF + hash chain) the script can't. `eval/results/completeness.png` |
| **V3** Workable for the intended users | 4 | Startup CTO runs it on their own servers: one `docker compose up`, ~3 GB RAM, no GPU, rules-only mode free and offline, local-LLM mode free with zero egress. Blocking requirement (access to each system) is met with read/delete credentials per connector; vendors via their deletion API. README "Quick start" + requirements table |

## A — AI Integration & Development (30)

| Check | Pts | Evidence |
|---|---|---|
| **A1a** Why this AI for this job | 3 | Ownership of identifiers in Hinglish/Hindi free text → a small instruction-following LLM. Local **Qwen 2.5 3B** chosen because the data is personal (zero egress), it is free, and it runs on the startup's CPU. Structured PII → rules (checksums are deterministic). README "How AI is used"; DEVPOST §3 |
| **A1b** Comparison evidence supports the choice | 3 | Ownership benchmark: rules 0/23 decided vs Qwen 3B 16/23 (0 dangerous with veto); second local model Gemma 3 4B on the same masked prompts (`eval/results/ownership_bench.md`). Field-typing ablation: Qwen made it worse (F1 0.844 → 0.822), so it was not chosen for that job (`eval/results/discovery_ablation.md`) |
| **A2a** Implemented project-specific AI design choice | 4 | (1) The LLM only ever sees **format-preserving masked text** (`<PHONE_1 shape=NN NNN NN NNN>`), enforced by a runtime privacy guard; (2) the LLM is used **only** for the ownership decision, with a **rules veto** that can only make it more cautious and a **CONFIRM** flag for the approver. Code: `veridel/discovery/masking.py`, `subject.py`; visible in screenshot 02 (identity expansion table, CONFIRM in plan step 1) |
| **A2b** Evidence the choice helps the goal | 6 | Customer-level recall **0.990 → 1.000** (the helpdesk ticket filed from Kavya's new number, found only via the LLM's ownership decision). Masked ≥ unmasked (ownership 16/23 vs 13/23). Veto: dangerous errors 1–2 → **0**. LLM calls 12 → 2 per 10 customers (~7 min → seconds). `eval/results/discovery_ablation.md`, `ownership_bench.md`, `ablation.png` |
| **A3a** AI checked against a clear reference, method + results | 4 | Ground-truth manifest of 1,680 planted copies (field F1, customer recall/precision); 34 hand-labelled identifiers in 28 notes incl. 10 **held-out** notes written after the veto was designed. Results tables in DEVPOST §3 |
| **A3b** When the AI can / cannot be relied on | 4 | 6/23 still "unclear" (not expanded → a human must look); temperature-0 runs still varied (1 vs 2 dangerous without veto); 3B harmful for field typing; Claude path implemented but **not measured**. `LIMITATIONS.md`, DEVPOST §3 "What it shows about the limits" |
| **A4a** Person checked a specific AI development contribution | 3 | `AI_DEV_LOG.md`: 16 entries, each with what Claude Code produced, how it was checked (test / eval / source check) |
| **A4b** What the check found and the keep/change/reject decision | 3 | Rejected the deck's competitor claim (truConsent check); changed masking after the guard caught `99999 99999`; fixed the D’Alia leak found by the all-values test; rejected local-LLM field typing and plan drafting after the ablation; corrected "₹250 crore for not deleting" |

## R — Functionality & Reliability (30)

| Check | Pts | Evidence |
|---|---|---|
| **R1** Complete main process works, conditions disclosed | 6 | Video 0:20–2:40 shows request → identity → discover → plan → approve → erase (with retries) → verify → PDF on the real app. Disclosed: synthetic data, mock vendors, simulated email, accelerated trigger-B timer (DEMO banner on every page) |
| **R2a** First ordinary example | 3 | Ananya (u0001): 14 copies; expected all erased except invoices/recent logs/backup → complete, **0 residual**, 6 kept on purpose. `test_ordinary_case_complete_and_independently_clean`; completeness table |
| **R2b** Second ordinary example | 3 | Rohit (u0002), different systems incl. helpdesk vendor: 10 copies → **0 residual**, 3 kept. `test_retention_and_backup_handling`; completeness table |
| **R2c** Repeat meets the same requirements | 4 | 3 runs on Kavya, each on freshly re-seeded data: identical findings, plan and expansions, all complete, 0 residual (`eval/results/repeat_ollama-local_u0003.json`); re-running finished steps is idempotent (`test_rerun_is_idempotent`) |
| **R2d** Demanding example | 6 | Kavya (u0003): 27 copies in 7 systems, legacy table with `098480 12345`, Hinglish note with her new number and her husband's, KYC PDF, log lines, a same-name decoy customer → **0 residual**, decoy untouched (screenshots 02, 05) |
| **R3a** First failure, detected and handled | 4 | **Unavailable service:** flaky helpdesk vendor (500, timeout) → backoff retries → receipt (video 1:45–2:15, screenshot 04); permanently down → `failed_manual`, no green tick, retry after recovery (screenshot 07). Earlier deletions preserved |
| **R3b** Second failure, different cause | 4 | **Wrong model/plan result:** a plan targeting another person is rejected by the validator (video 1:25–1:45, screenshot 03). Also: DB down mid-run → paused and resumed (08); tampered audit row named exactly (09); invalid LLM JSON → retry → human review. All in `TESTS.md` |

## D — Design Quality & User Experience (20)

| Check | Pts | Evidence |
|---|---|---|
| **D1** Main action and key information stand out | 4 | One primary (filled blue) button per state: *Start request* → *Verify and start discovery* → *Approve and erase* → *Download evidence PDF*; secondary actions are outlined. Page title states the state in words ("Plan ready for your approval", "Erased and verified"); the verdict banner sits above all detail. Screenshots 02, 05 |
| **D2** Coherent, finished design | 4 | Same 6-step stepper, card layout, status pills (done / retained / suppressed / failed), type scale and colours on every page, including the error states (red validator box, red paused / failed steps, "needs manual action") and completion. Screenshots 01–12 |
| **D3** Removes a specific user burden | 4 | Instead of searching 7 systems by hand with each identifier in each format, the user types **one** email; Veridel finds the other identifiers and copies itself and pre-drafts every step with its legal basis, so the human does **one** review and **one** click. The plan appears above discovery once ready, so the decision is at the top |
| **D4a** Content grouped and labelled to find information | 3 | Discovery is grouped into summary counts → identity expansion → records; the plan lists system / where / action / legal basis / status; verification is one row per system |
| **D4b** A useful relationship made directly visible | 5 | Each identifier shows *where it was found, who decided, owner and why* side by side; each plan step shows *action next to its legal basis and expiry*; the verification table shows *residual next to kept on purpose with reason*; CONFIRM marks the steps that depend on an AI decision. Screenshots 02, 05 |
