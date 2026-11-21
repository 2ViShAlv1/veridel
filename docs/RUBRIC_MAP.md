# Rubric → evidence map

> ⚠️ The official 25-check rubric couldn't be fetched (Devpost returns 403 to automated clients). The rows below follow the
> four published sections and the guidance in the master prompt. **Replace the "Check" column with the official IDs (A1, R2, …)
> once the rubric text is pasted.** Every row points at a file, test, chart or video timestamp.

## Problem Value & Practicality (20)
| Check (to confirm) | Evidence |
|---|---|
| Named user | README top, "Built for…"; DEVPOST §1 |
| Concrete situation | Video 0:00–0:20; DEVPOST §1 (request arrives, 90-day clock) |
| Need backed by sources | docs/LEGAL_BASIS.md (s.8(7), s.12(3), r.8, r.14(3), penalty Schedule, with status markers) |
| Measured benefit vs status quo | eval/results/completeness_*.md + completeness.png (manual script vs Veridel, copies missed) |
| Practical to adopt | One-command `docker compose up`, self-hosted, rules-only mode free/offline, README requirements table |

## AI Integration & Development (30: 24 product + 6 development)
| Check (to confirm) | Evidence |
|---|---|
| Which model does which job | README "How AI is used" table; DEVPOST §3 |
| Why that choice + comparison | eval/results/discovery_ablation.md + ablation.png (rules vs Qwen vs Claude*) |
| Project-specific AI decision + proof it helped | Masked-input design + ownership disambiguation; ablation (masked vs raw, rules vs LLM); hard-case recall |
| AI quality assessment / limits | Ablation error tables (fields the LLM got wrong); LIMITATIONS (CPU latency, masking cost) |
| Safe AI use | Schema validation + retry + needs-review; privacy guard; plan validator; `test_llm_prompts_never_contain_raw_values` |
| AI in development: what, how checked, outcome | AI_DEV_LOG.md (entries include a rejection and changes driven by tests) |

## Functionality & Reliability (30)
| Check (to confirm) | Evidence |
|---|---|
| Two ordinary cases | TESTS.md R rows (`test_ordinary_case…`, `test_retention_and_backup_handling`); completeness for u0001/u0002 |
| Repeat-run check | `test_rerun_is_idempotent`; eval/results/repeat_*.json (3 fresh re-seeds) |
| Harder case | u0003 Kavya: 7 systems, Hinglish note, a different phone format, KYC PDF, log lines, alt number → helpdesk; completeness + ablation |
| Real failures: detection + handling | README failure table; each row has a test in TESTS.md; screenshots in docs/screenshots/ |
| Evidence the result is correct | Independent checker (eval/independent_check.py, no shared code) |

## Design Quality & UX (20)
| Check (to confirm) | Evidence |
|---|---|
| One clear main flow | Dashboard: new request → identity → discovery → approve → live erase → verdict → PDF (video 0:20–2:40) |
| Little user effort | Two inputs (email/phone), one approval click; everything else automatic |
| Readable status and results | 6-step stepper, green/red verdict, per-system verification table, plain-English plan rationale, evidence PDF |
| Honest labelling | Demo banner on every page; ACCELERATED pill; "simulated" on OTP; LIMITATIONS.md |

\* Claude rows are filled in only when an `ANTHROPIC_API_KEY` is provided for the eval run.
