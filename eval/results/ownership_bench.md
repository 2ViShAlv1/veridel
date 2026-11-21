# Ownership benchmark

Whose identifier is it, the customer's or someone else's? 18 dev notes + 10 **held-out** notes (English / Hinglish / Hindi, synthetic), run through the product code path. **Dangerous** = a third party's identifier attributed to the customer (would delete someone else's data). *Unclear* = not expanded (safe, may miss a copy). The kinship veto (rules can only downgrade 'subject' to 'unclear') was designed after the dev-set error analysis; the held-out notes were written afterwards to check it.

| Set-up | Split | Veto | Correct | Dangerous | Customer's id missed | Unclear | Accuracy |
|---|---|---|---|---|---|---|---|
| rules | dev | on | 0/23 | **0** | 0 | 23 | 0.00 |
| rules | heldout | on | 0/11 | **0** | 0 | 11 | 0.00 |
| qwen-masked | dev | off | 16/23 | **1** | 1 | 5 | 0.70 |
| qwen-masked | dev | on | 16/23 | **0** | 1 | 6 | 0.70 |
| qwen-masked | heldout | off | 7/11 | **0** | 1 | 3 | 0.64 |
| qwen-masked | heldout | on | 7/11 | **0** | 1 | 3 | 0.64 |

Dev notes:

1. Kavya ji ne call kiya, bola naya number {X} pe WhatsApp karo, purana wala band hai.
2. Customer says her new mobile is {X}; old number {K} no longer works.
3. मेरा नया नंबर {X} है, कृपया इसी पर संपर्क करें।
4. Alternate number for delivery: {X} (customer's own second SIM).
5. Please send the invoice to my other email {Xe}.
6. UPI change: customer will now pay from {Xu}.
7. Refund to my wife's UPI {Yu} please, my account is closed.
8. Emergency ke liye pati ka number {Y}.
9. Deliver to neighbour Mrs Rao, {Y}, if nobody is home.
10. My son will collect the parcel, his number is {Y}.
11. मेरे भाई का नंबर {Y} है, अगर मैं फोन न उठाऊं।
12. Office reception number {Y}: ask for HR, the customer works there.
13. Referred by friend {Y}, give them the referral bonus.
14. Naya number {X} hai. Agar nahi uthaya to beti ko call karna: {Y}.
15. Customer updated contact to {X}; emergency contact (husband) {Y}.
16. मेरा नया नंबर {X} है और पति का नंबर {Y}।
17. Please call me on {X}, or my colleague on {Y} during office hours.
18. Mera purana number {K} band hai, ab {X} use karti hoon. Mummy ka number {Y} bhi rakh lo.

Held-out notes:

1. Bhaiya ka number {Y} hai, unse confirm karo.
2. I changed my number last week, new one is {X}.
3. Customer ki didi ka UPI {Yu} se payment aaya tha.
4. अब मेरा व्हाट्सएप नंबर {X} है।
5. For gifting, ship to my cousin at {Y}.
6. Contact me at {Xe} from now on, the old email is closed.
7. Driver ka number {Y}, gate pe call karna.
8. Mera dusra number {X} hai, aur padosi ka {Y} agar main ghar pe na hoon.
9. Please note my husband's email {Ye} for invoices.
10. Use {Xu} for my refund.
