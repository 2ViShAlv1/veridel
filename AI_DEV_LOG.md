# AI-assisted development log

What Claude Code (the AI coding assistant) did, how its output was checked, what the check found, and whether it was kept, changed or rejected.

| # | Date | Tool | What it produced | How it was checked | What the check found | Outcome |
|---|---|---|---|---|---|---|
| 1 | 2026-11-21 | Claude Code (Opus 5.5) | Phase 1 legal review of the pitch deck: Rule 8, Third Schedule, Rule 14, penalty Schedule, commencement | Cross-checked against the official PIB backgrounder (17 Nov 2025) and the Rule/Act text on dpdpa.com | The deck was wrong on 2 points: the 48-hour notice is only for Rule 8 inactivity erasure, and failing to erase is capped at ₹50 crore, not ₹250 crore. The Gazette date (13 vs 14 Nov) is still unverified | Kept; written into `docs/LEGAL_BASIS.md` with status markers |
| 2 | 2026-11-21 | Claude Code (Opus 5.5) | Competitor check | Web search | truConsent advertises discovery and erasure, so the deck's "consent managers don't find or delete data" claim is unsafe | **Deck claim rejected**; differentiation reworded (see PHASE1_PLAN §1, #5) |
