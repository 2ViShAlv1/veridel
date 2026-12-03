---
title: Veridel
emoji: 🧾
colorFrom: blue
colorTo: indigo
sdk: docker
app_port: 7860
pinned: false
license: mit
short_description: Verified DPDP data erasure, live demo on synthetic data
---

# Veridel: live demo

Delete a customer's data everywhere, then prove it. Built for Indian startups under the DPDP Act 2023.

**This is a public demo on synthetic data.** "ChaiCart" is a fictional company, the CRM and helpdesk are mock vendors,
and the one-time code and emails are simulated (open *Mailbox* in the top bar). This free 2-CPU host runs Veridel in
**rules-only** mode; the local-LLM run (Qwen 2.5 3B, masked text only) is shown in the demo video.

Try it: enter `kavya.reddy84@example.org`, press *Start request*, copy the code from *Mailbox*, approve the plan, and
download the evidence PDF. The helpdesk mock fails twice on purpose so you can watch the retries.
Press **Reset demo data** to start again with fresh synthetic data. It is one shared instance, so someone else may have run a request before you.

Source, results and limitations: https://github.com/2ViShAlv1/veridel
