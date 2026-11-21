# Deletion completeness (ollama-local)

Counted by `eval/independent_check.py` (brute force, no shared code). *Expected* = kept on purpose (tax invoices, r.8(3) recent logs, suppressed backup). *Residual* = a missed copy.

| Subject | Copies before | Manual script: missed | Veridel: residual | Veridel: kept on purpose | Veridel status | Veridel time |
|---|---|---|---|---|---|---|
| u0001 Ananya Iyer | 14 | 5 (postgres:2, mongo:1, s3:2) | **0** | 6 | complete | 599.9s |
| u0002 Rohit Malhotra | 10 | 4 (postgres:1, mongo:1, s3:1, helpdesk:1) | **0** | 3 | complete | 199.3s |
| u0003 Kavya Reddy | 27 | 13 (postgres:3, mongo:2, s3:5, logs:2, helpdesk:1) | **0** | 11 | complete | 745.0s |
