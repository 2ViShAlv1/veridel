# Legal basis for Veridel's behaviour

> **Not legal advice.** This file explains how Veridel's engineering decisions map to India's
> Digital Personal Data Protection Act, 2023 ("the Act") and the DPDP Rules, 2025 ("the Rules").
> It was written by an engineering student for a hackathon. Get a qualified lawyer's opinion before you rely on it.

Status key: ✅ checked against a government source · 🟡 checked against a reputable secondary copy of the text, not yet against the Gazette PDF · ❓ unverified, so don't cite it yet

## 1. Dates

| Item | Value Veridel uses | Status | Source |
|---|---|---|---|
| Rules notified | Gazette notification **G.S.R. 846(E), dated 13 November 2025** (Gazette of India, Extraordinary, Part II Sec. 3(i)). PIB describes the Rules as notified on **14 November 2025** | ✅ | Gazette text (dpdpa.com copy of G.S.R. 846(E), header "New Delhi, the 13th November, 2025"); PIB backgrounder, 17 Nov 2025 |
| Rule 1(4): Rules 3, 5–16, 22, 23 commence | "eighteen months after the date of publication of this Gazette" → **13 May 2027** if publication was 13 Nov, 14 May 2027 if 14 Nov. We use the **earlier, conservative 13 May 2027** everywhere | ✅ text / 🟡 exact day | Rule 1(4) of G.S.R. 846(E); ELP (13 May 2027) vs AMSS (14 May 2027) |
| Rule 4 (Consent Managers) | one year after publication | 🟡 | Rule 1(3) |

**Checked 21 Nov 2026:** the notification itself is dated 13 Nov 2025; PIB says the Rules were notified on 14 Nov 2025. The Gazette cover page with the issue date wasn't available to us, so the commencement day is 13 or 14 May 2027. Veridel uses 13 May 2027: a deadline one day early is safe, one day late is not.

## 2. Erasure duties

| Provision | What it says (short quotes and paraphrase) | How Veridel implements it | Status |
|---|---|---|---|
| Act s.8(7)(a) | Unless retention is "necessary for compliance with any law", erase personal data "upon the Data Principal withdrawing her consent or as soon as it is reasonable to assume that the specified purpose is no longer being served, whichever is earlier" | Trigger A (request or consent withdrawal) and trigger B (retention policy) | 🟡 |
| Act s.8(7)(b) | "cause its Data Processor to erase any personal data that was made available" | Vendor connectors (CRM, helpdesk) and their deletion receipts are part of every plan; the plan validator rejects a plan that skips a discovered vendor | 🟡 |
| Act s.8(8) | The purpose is deemed no longer served if the Data Principal neither approaches the fiduciary nor exercises rights for the prescribed period; "different time periods may be prescribed for different classes" | Retention policy engine (trigger B) | 🟡 |
| Act s.12(3) | The Data Principal makes an erasure request "in such manner as may be prescribed"; the fiduciary "shall erase her personal data unless retention of the same is necessary for the specified purpose or for compliance with any law" | Trigger A. Retention-flagged records become `retain-with-legal-basis` | 🟡 |
| Rule 14(1)(a), (2) | The fiduciary publishes the means for making requests; the Data Principal makes a request "furnishing the particulars required" | Identity verification step (simulated OTP to the registered email via Mailpit in the demo) | 🟡 |
| Rule 14(3) | Respond to grievances "within a reasonable period not exceeding ninety days" | `due_at = received_at + 90 days` on every request, shown in the dashboard and the evidence pack. PIB says requests "related to access, correction, updating or erasure" must be handled "within a maximum of ninety days" | ✅ PIB / 🟡 Rule text |

## 3. Rule 8: inactivity erasure (trigger B), **not** the general erasure flow

| Sub-rule | Content | Status |
|---|---|---|
| 8(1) + Third Schedule | Fiduciaries **in the Third Schedule classes** must erase personal data if the Data Principal neither approaches them nor exercises rights for the period in the Schedule, unless retention is needed under law | 🟡 |
| Third Schedule classes | e-commerce entity with **≥ 2 crore** registered users in India; online gaming intermediary with **≥ 50 lakh**; social media intermediary with **≥ 2 crore** | 🟡 |
| Third Schedule period | **Three years** from the date the Data Principal last approached the fiduciary or exercised a right, or from the Rules' commencement, "whichever is latest". Exceptions for user-account access and virtual tokens | 🟡 |
| 8(2) | **At least 48 hours** before that period ends, inform the Data Principal that the data will be erased unless they log in, contact the fiduciary or exercise their rights | 🟡 |
| 8(3) | Retain personal data, "associated traffic data and other logs of the processing" for "a minimum period of one year from the date of such processing" for the Seventh Schedule purposes, then erase unless another law requires longer | 🟡 (our secondary source flags that the Seventh Schedule cross-reference is unclear) |

### What this means for Veridel (corrections to the pitch deck)

1. **The 48-hour notice is not part of a user's own erasure request.** It is a Rule 8(2) duty for Third Schedule fiduciaries before **inactivity** erasure. Veridel models two separate triggers (A: request, B: retention or inactivity).
2. **Our demo company, ChaiCart (a 15-person D2C brand), is far below 2 crore users, so Rule 8(1)–(2) does not bind it.** ChaiCart still has the s.8(7)/(8) duty to erase once the purpose is served. In Veridel the 48-hour notice is a policy setting: `mandatory` for Third Schedule fiduciaries, `best-practice` (opt-in) for everyone else. The demo runs it as best practice, with the timer **labelled as accelerated**.
3. **Rule 8(3) creates a tension with deleting application logs.** Log lines about processing that are under a year old may have to be *retained*. Veridel's default policy plans log lines younger than 1 year as `retain-with-legal-basis (Rule 8(3), expires <date>)` with restricted access, and deletes older lines. This is our interpretation, and the evidence pack says so.

## 4. Penalties: correcting the deck's ₹250 crore claim

Schedule to the Act (s.33):

| Breach | Maximum |
|---|---|
| s.8(5): failure to take reasonable security safeguards to prevent a personal data breach | ₹250 crore |
| s.8(6): failure to notify a breach | ₹200 crore |
| s.9: children's data | ₹200 crore |
| s.10: Significant Data Fiduciary obligations | ₹150 crore |
| s.15: Data Principal duties | ₹10,000 |
| Any other provision of the Act or Rules (**this covers failure to erase under s.8(7) or s.12(3)**) | **₹50 crore** |

Status: ✅ PIB confirms ₹250 crore is the cap for the security-safeguards failure. 🟡 The other rows come from dpdpa.com's copy of the Schedule.

**Wording to use in the video and the write-up:** "Failing to erase can cost up to ₹50 crore. If data you should have deleted is then breached because of weak safeguards, the cap is ₹250 crore." Do **not** say "₹250 crore for not deleting".

## 5. Retention exceptions Veridel ships as policy rules

| Record type | Rule | Status |
|---|---|---|
| Tax invoices / books of account | CGST Act s.36: retain until 72 months after the due date of the annual return (longer while an appeal or proceeding is pending: 1 year after its disposal, if later). **This is the rule Veridel ships** | 🟡 consistent across secondary copies of s.36 and a CBIC GST flier (checked 4 Dec 2026); not yet read in the Gazette text |
| Income-tax books | The Income-tax Act, 2025 (in force 1 Apr 2026) moved this from s.44AA / Rule 6F (6 years) to **s.62 / Income-tax Rules 2026 r.46**. Commentary on the draft r.46 mentions 7 tax years; the notified period was not confirmed. **Not shipped as a policy rule** | ❓ verify before citing |
| Processing logs | DPDP Rules 8(3): at least 1 year (see above) | 🟡 |

Retained records are **kept with their legal basis recorded** and appear in the evidence pack as "retained (legal basis)", never as "deleted".

## 6. Backups

The Act and Rules don't mention backups explicitly. Veridel cannot rewrite an immutable `pg_dump` file. It records the backup as **"suppressed: expires with backup rotation (N days)"** and adds the subject's salted identifier hashes to a **suppression list**, which is re-applied automatically if that backup is ever restored. This is an engineering control, not a legal safe harbour.

## Sources

- PIB backgrounder "DPDP Rules, 2025 Notified" (17 Nov 2025): https://static.pib.gov.in/WriteReadData/specificdocs/documents/2025/nov/doc20251117695301.pdf
- Rule texts (secondary copy): https://dpdpa.com/dpdparules/rule1.html, rule8.html, rule14.html; Third Schedule: https://dpdpa.com/schedule/schedule3.html; Seventh Schedule: https://dpdpa.com/schedule/schedule7.html
- Act texts (secondary copy): https://dpdpa.com/dpdpa2023/chapter-2/section8.html, https://dpdpa.com/dpdpa2023/chapter-3/section12.html, penalty Schedule: https://dpdpa.com/theschedule.html
- Commencement-date commentary: ELP (https://elplaw.in/wp-content/uploads/2025/11/Shaping-Indias-Data-Protection-Regime-DPDP-Rules-Published-1.pdf), AMSS (https://www.amsshardul.com/wp-content/uploads/2025/11/Regulatory-Alert-Enforcement-of-DPDP-Act-and-Notification-of-DPDP-Rules.pdf)
