# Demo video script (target 3:40, hard limit 4:00)

**Generated cut:** `scripts/make_demo_video.py` records this flow from the real running app (headless Chrome driven over
the DevTools protocol: it types the email, reads the code from Mailpit and clicks the buttons), adds captions and a local
Piper TTS voice-over, and time-lapses the CPU-bound LLM wait with a visible "sped up" label. A version recorded with your own
voice over the same flow is a drop-in replacement.

Record at 1280×800 or more, browser zoom 110%. Before recording: `docker compose up`, reseed
(`docker compose run --rm seed`), open Mailpit in a second tab, and pre-warm the local model cache.
Say "synthetic data" and "mock vendor" out loud where marked. The judges score honesty.

| Time | On screen | Voice-over (say it plainly) |
|---|---|---|
| **0:00–0:20** | Title card → `docs/LEGAL_BASIS.md` penalty table | "Meet the CTO of a 15-person D2C brand. A customer emails: *delete my data.* Under India's DPDP Act they have 90 days, and failing to erase can cost up to ₹50 crore. Up to ₹250 crore if that leftover data later leaks. Her data is in the database, the support desk, S3 exports, logs, two SaaS vendors and last night's backup." |
| **0:20–0:35** | Dashboard home. Type `kavya.reddy84@example.org`, choose **Local LLM**, *Start* | "Veridel runs on the company's own servers. This is ChaiCart, a fictional company, and every record is synthetic." |
| **0:35–0:50** | The identity step. Switch to Mailpit, copy the code, paste it | "The one-time code goes to the email registered on the account, not to whatever was typed. That stops anyone erasing someone else. The email is simulated." |
| **0:50–1:25** | Discovery card: **20 records, 7 systems**. Point at the identity-expansion table: *PHONE: subject (llm)*, *PHONE: third party (llm)*. Point at "same-name records not linked: 4" | "Discovery found her in 7 systems, including an old legacy table where her number is written `098480 12345`. Here's the AI part: a Hinglish note says *naya number … pe WhatsApp karo* and *pati ka number …*. A rule can't tell her new number from her husband's. The local model sees only a masked version, no digits and no names, and gets both right. Following her new number finds a helpdesk ticket that rules-only mode misses. And there's another customer called Kavya Reddy. Same name, never touched." |
| **1:25–1:45** | Plan card: retain rows for invoices (CGST) and recent logs (r.8(3)), suppress for the backup. Click **Test validator** quickly, show the red "rejected" box | "The plan keeps tax invoices and recent processing logs, with the legal basis, and suppresses the immutable backup. If a plan ever targets the wrong person, the validator rejects it. Watch: I inject a step deleting the other Kavya, and it's refused." |
| **1:45–2:15** | Click **Approve and erase**. The activity log shows yellow `step_retry helpdesk attempt 1: HTTP 500`, then a timeout, then done with a receipt id | "Execution. The helpdesk vendor is a mock that fails on purpose: a 500, then a timeout. Veridel backs off and retries, then gets the vendor's deletion receipt. If a vendor stays down, the step is marked for manual action and the request never gets a green tick." |
| **2:15–2:30** | The green verdict: **0 residual copies**. Verification table: PASS ×7, "kept on purpose" column | "Then it re-scans every system. Zero residual copies. Only legally retained and suppressed data remains, and it's listed. An independent checker that shares no code with Veridel agrees." |
| **2:30–2:40** | Download the PDF, scroll through it quickly | "The evidence pack for the auditor. No raw personal data inside, only salted hashes." |
| **2:40–2:55** | Terminal: `veridel tamper --seq 30` then `veridel verify-chain` → red "CHAIN BROKEN at entry #30". Show the /audit page with the row highlighted | "Every audit entry is hash-chained. Edit one row in the database and verify-chain names the exact row." |
| **2:55–3:25** | `eval/results/ablation.png` + the completeness table | "Where AI helps, measured on the ground truth: it lifts recall from 0.990 to 1.000 by deciding whose number is in a note, with 0 dangerous mistakes once a rules veto is added. Where it didn't help, classifying fields, we measured that too and switched it off. Compared with a typical manual script that deletes the user row and the CRM contact, which leaves 13 of Kavya's copies behind, Veridel leaves zero." |
| **3:25–3:40** | README limitations section | "Built this week: the code, the synthetic company and the eval. Limits: the data is synthetic, the vendors are mocks, the notice timer was accelerated for the demo, and on a CPU the local model takes minutes. Veridel: delete everywhere, then prove it." |

**Backup clips to record separately (in case of time):** trigger-B retention (*Run retention check* → 60 s accelerated
countdown → *User logs in* → cancelled), and a DB-down pause and resume.
