"""Build the free public demo: a clickable, static snapshot of ONE real run of the dashboard.

Free hosts can't run Veridel's 7 backing systems, so the public link shows pages captured from a real local run
(curl of the live dashboard at each step), with buttons rewired to move between those captured steps.
Nothing executes in the snapshot; a banner on every page says so. Run it live with `docker compose up`.

    python scripts/build_static_demo.py <capture-dir> <out-dir>

<capture-dir> holds 00_home.html 01_identity.html 02_plan.html 04_complete.html 05_audit.html 06_retention.html
evidence.pdf mail.json, captured from http://localhost:8000 during one request.
"""
from __future__ import annotations

import html
import json
import re
import shutil
import sys
from pathlib import Path

REPO = "https://github.com/2ViShAlv1/veridel"
VIDEO = "https://drive.google.com/file/d/1uD5fjFLCam3HA2pVP6Zbeeiptni9B4Dg/view"
PAGES = [  # (captured file, output file, tour label)
    ("00_home.html", "index.html", "Start"),
    ("01_identity.html", "step-1-identity.html", "1 · Identity check"),
    ("02_plan.html", "step-2-plan.html", "2 · Discovery + plan"),
    ("04_complete.html", "step-3-complete.html", "3 · Erased + verified"),
    ("05_audit.html", "audit.html", "Audit log"),
    ("06_retention.html", "retention.html", "Retention (trigger B)"),
]
NEXT = {  # where each captured form leads in the snapshot
    r"/requests": "step-1-identity.html",
    r"/requests/[^/\"]+/verify-identity": "step-2-plan.html",
    r"/requests/[^/\"]+/approve": "step-3-complete.html",
    r"/requests/[^/\"]+/replan": "step-2-plan.html",
    r"/retention/(scan|login)": "retention.html",
}


def banner(current: str) -> str:
    tour = " ".join(
        f'<a href="{out}" style="color:#fff;{"font-weight:700;text-decoration:underline" if out == current else "opacity:.85"}">'
        f"{html.escape(label)}</a>" for _, out, label in PAGES)
    return (
        '<div style="background:#111827;color:#e5e7eb;font:14px/1.5 system-ui,sans-serif;padding:10px 18px">'
        "<b style=\"color:#fbbf24\">Static snapshot of a real run</b> (4 Dec 2026, local Qwen 2.5 3B, synthetic data). "
        "Buttons step through the captured pages; nothing runs here. "
        f'Run it live: <code>docker compose up</code> (<a href="{REPO}" style="color:#93c5fd">GitHub</a>) · '
        f'<a href="{VIDEO}" style="color:#93c5fd">demo video</a>'
        f'<div style="margin-top:6px;display:flex;gap:16px;flex-wrap:wrap">Tour: {tour} '
        '<a href="mailbox.html" style="color:#fff;opacity:.85">Mailbox</a> '
        '<a href="evidence.pdf" style="color:#fff;opacity:.85">Evidence PDF</a></div></div>')


def rewrite(page: str, out: str) -> str:
    for pat, dest in NEXT.items():
        page = re.sub(rf'<form method="post" action="{pat}"', f'<form method="get" action="{dest}"', page)
    page = re.sub(r'href="/requests/[^"/]+/evidence\.pdf"', 'href="evidence.pdf"', page)
    page = re.sub(r'href="/requests/[^"/]+"', 'href="step-3-complete.html"', page)
    page = page.replace('href="/"', 'href="index.html"').replace('href="/audit"', 'href="audit.html"')
    page = page.replace('href="/retention"', 'href="retention.html"')
    page = page.replace('href="http://localhost:58025"', 'href="mailbox.html"')
    page = page.replace('"/static/', '"static/')
    page = page.replace('data-busy="1"', 'data-busy="0"')
    page = page.replace('<option value="ollama-local"  >', '<option value="ollama-local" selected>')
    page = page.replace('<option value="rules-only" selected>', '<option value="rules-only">')
    page = page.replace('placeholder="kavya.reddy84@example.org"', 'value="kavya.reddy84@example.org"')
    return page.replace("<body>", "<body>\n" + banner(out), 1)


def mailbox(mails: list[dict], head: str) -> str:
    items = "".join(
        f'<div class="card"><p class="small muted">To {html.escape(m["to"])} · {html.escape(m["date"][:16].replace("T", " "))} UTC</p>'
        f'<h2>{html.escape(m["subject"])}</h2><pre style="white-space:pre-wrap">{html.escape(m["text"])}</pre></div>'
        for m in mails)
    return (f"{head}<body>\n{banner('mailbox.html')}<main style=\"max-width:900px;margin:24px auto;padding:0 16px\">"
            "<h1>Mailbox (simulated email, captured from Mailpit)</h1>"
            "<p class=\"small muted\">In the live app these land in Mailpit. The one-time code below is the one used in this run.</p>"
            f"{items}</main></body></html>")


def main(src: Path, dst: Path) -> None:
    if dst.exists():
        shutil.rmtree(dst)
    dst.mkdir(parents=True)
    shutil.copytree(Path(__file__).resolve().parent.parent / "veridel/web/static", dst / "static")
    for raw, out, _ in PAGES:
        (dst / out).write_text(rewrite((src / raw).read_text(), out))
    head = (src / "00_home.html").read_text().split("<body>")[0].replace('"/static/', '"static/')
    (dst / "mailbox.html").write_text(mailbox(json.loads((src / "mail.json").read_text()), head))
    shutil.copy(src / "evidence.pdf", dst / "evidence.pdf")
    leftovers = sorted({m for f in dst.glob("*.html") for m in re.findall(r'(?:href|action|src)="(/[^"]*)"', f.read_text())})
    print(f"built {dst} ({len(list(dst.iterdir()))} entries); absolute links left: {leftovers or 'none'}")


if __name__ == "__main__":
    main(Path(sys.argv[1]), Path(sys.argv[2]))
