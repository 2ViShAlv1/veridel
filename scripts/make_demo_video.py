"""Record the demo video from the REAL running app (headless Chrome + DevTools protocol), add captions and a
synthetic voice-over (Piper TTS, local), and encode an MP4 with ffmpeg.

Nothing on screen is mocked up: every app frame is a screenshot of http://localhost:8000 while this script drives
it (types the email, reads the one-time code from Mailpit, clicks the buttons). The title, results and limits
cards are plain HTML slides. Long waits (the local LLM on CPU) are time-lapsed and labelled "sped up".

Needs (not project deps): `pip install imageio-ffmpeg piper-tts websockets pillow`, a Piper voice
(`en_US-lessac-medium.onnx`), google-chrome, pdftoppm, and the stack after `make reset` with the API on :8000.

    python scripts/make_demo_video.py --voice /path/en_US-lessac-medium.onnx --out demo.mp4
"""
from __future__ import annotations

import argparse
import asyncio
import base64
import io
import json
import math
import re
import shutil
import subprocess
import time
import urllib.request
import wave
from pathlib import Path

import imageio_ffmpeg
import websockets
from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parent.parent
APP, MAIL = "http://localhost:8000", "http://localhost:58025"
W, H, FPS = 1280, 800, 10
FONT = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
FONT_B = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
EMAIL = "kavya.reddy84@example.org"

# ---------------------------------------------------------------- narration (one entry per segment)
N = {
 "title": "A customer emails a fifteen-person Indian startup: delete my data. Under India's DPDP Act the company must "
          "erase it, and tell its vendors to erase it, within ninety days. Failing to erase can cost up to fifty crore "
          "rupees. But her data is in the database, the support desk, S3 exports, logs, two SaaS vendors and last night's backup.",
 "start": "Veridel runs on the company's own servers. This is ChaiCart, a fictional company. Every record is synthetic. "
          "The CTO types the customer's email and picks the local model, so no data leaves the server.",
 "otp": "The one-time code goes to the email registered on the account, not to whatever was typed, so nobody can erase "
        "someone else. The email is simulated with Mailpit.",
 "discover": "Discovery scans all seven systems. On this CPU-only laptop the local model takes about two minutes, so this part is sped up.",
 "found": "Twenty records in seven systems, including a legacy table where her number is written with a zero in front. "
          "Here is the AI part. A Hinglish note says: naya number, WhatsApp karo, and: pati ka number. A rule can't tell "
          "her new number from her husband's. The local model sees only masked text, with no digits and no names, and "
          "gets both right. Following her new number finds a helpdesk ticket that rules alone miss. And four records of "
          "another customer with the same name are never linked.",
 "plan": "The plan keeps tax invoices and recent processing logs, each with its legal basis, and suppresses the "
         "immutable backup. Steps that depend on an AI decision are marked confirm. Now a failure: I inject a step that "
         "deletes the other Kavya. The validator rejects the plan, and a safe plan replaces it.",
 "erase": "Approve and erase. The helpdesk vendor is a mock that fails on purpose: a server error, then a timeout. "
          "Veridel backs off, retries, and gets the vendor's deletion receipt. If a vendor stays down, the step is "
          "marked for manual action and the request never gets a green tick.",
 "verdict": "Then it re-scans every system. Zero residual copies. Only legally retained and suppressed data remains, "
            "and it is listed with the reason. An independent checker that shares no code with Veridel agrees.",
 "pdf": "The evidence pack for the auditor. No raw personal data inside, only salted hashes.",
 "tamper": "Every audit entry is hash-chained. If someone edits one row in the database, verify-chain names the exact row.",
 "results": "Measured on synthetic ground truth: a typical manual script leaves five, four and thirteen copies behind. "
            "Veridel leaves zero. The local model lifts recall from 0.99 to 1.0 by deciding whose number is in a note, "
            "with zero dangerous mistakes once a rules veto is added. Where it made things worse, classifying fields, "
            "we measured that too, and switched it off.",
 "limits": "Limits: the data is synthetic, the vendors are mocks, the emails are simulated, and on a CPU the local model "
           "takes minutes. Veridel. Delete everywhere, then prove it.",
}


# ---------------------------------------------------------------- Chrome DevTools protocol
class CDP:
    def __init__(self, ws):
        self.ws, self.i, self.wait = ws, 0, {}

    async def reader(self):
        async for msg in self.ws:
            m = json.loads(msg)
            fut = self.wait.pop(m.get("id"), None)
            if fut is not None and not fut.done():  # a timed-out request's late reply is dropped
                fut.set_result(m)

    async def send(self, method, timeout=60, **params):
        self.i += 1
        mid, fut = self.i, asyncio.get_event_loop().create_future()
        self.wait[mid] = fut
        await self.ws.send(json.dumps({"id": mid, "method": method, "params": params}))
        try:
            m = await asyncio.wait_for(fut, timeout)
        finally:
            self.wait.pop(mid, None)
        if "error" in m:
            raise RuntimeError(f"{method}: {m['error']}")
        return m.get("result", {})

    async def js(self, expr):
        r = await self.send("Runtime.evaluate", expression=expr, awaitPromise=True, returnByValue=True)
        return r.get("result", {}).get("value")


HELPERS = r"""
window.__find = (text, sel) => { let best = null;
  for (const el of document.querySelectorAll(sel || 'tr, h1, h2, h3, button, a, .card, div, b, li'))
    if ((el.innerText || '').includes(text) && (!best || best.contains(el))) best = el;
  return best; };
window.__hl = (text, sel, block) => { const el = __find(text, sel); if (!el) return false;
  el.scrollIntoView({behavior: 'smooth', block: block || 'center'});
  el.style.outline = '3px solid #eb6834'; el.style.outlineOffset = '2px'; el.style.borderRadius = '6px'; return true; };
window.__to = (text, sel) => { const el = __find(text, sel); if (!el) return false;
  el.scrollIntoView({behavior: 'smooth', block: 'start'}); return true; };
"""


class Recorder:
    def __init__(self, cdp, work: Path):
        self.cdp, self.work, self.seg, self.t0, self.on = cdp, work, None, 0.0, True
        self.errors = 0

    async def capture_loop(self):
        while self.on:
            if self.seg is not None:
                try:
                    # Chrome drops a screenshot request issued mid-navigation without replying, so never wait long for one frame.
                    r = await self.cdp.send("Page.captureScreenshot", timeout=2, format="jpeg", quality=82, optimizeForSpeed=True)
                    self.seg["frames"].append((time.time() - self.t0, base64.b64decode(r["data"])))
                except Exception as ex:  # report, don't hide: a silent failure here gives a video with no frames
                    self.errors += 1
                    if self.errors <= 3:
                        print(f"capture failed: {ex!r}"[:300], flush=True)
            await asyncio.sleep(1 / FPS)

    async def go(self, url):
        await self.cdp.send("Page.navigate", url=url)
        await self.settle()

    async def settle(self, t=0.6):
        for _ in range(100):
            await asyncio.sleep(0.15)
            if await self.cdp.js("document.readyState") == "complete":
                break
        await self.cdp.js(HELPERS)
        await asyncio.sleep(t)

    async def click(self, text, sel="button, a"):
        await self.cdp.js(f"(__find({json.dumps(text)}, {json.dumps(sel)}) || {{click(){{}}}}).click()")
        await asyncio.sleep(0.4)
        await self.settle()

    async def type(self, selector, text, delay=0.06):
        await self.cdp.js(f"document.querySelector({json.dumps(selector)}).focus()")
        for ch in text:
            await self.cdp.js(f"(e => {{ e.value += {json.dumps(ch)}; }})(document.querySelector({json.dumps(selector)}))")
            await asyncio.sleep(delay)

    async def until(self, expr, timeout=600, poll=1.0):
        t = time.time()
        while time.time() - t < timeout:
            if await self.cdp.js(expr):
                await self.cdp.js(HELPERS)
                return True
            await asyncio.sleep(poll)
        raise TimeoutError(expr)


# ---------------------------------------------------------------- audio + slides
def tts(voice: str, text: str, out: Path) -> float:
    subprocess.run([str(Path(shutil.which("piper") or "piper")), "-m", voice, "-f", str(out), "--length_scale", "0.95",
                    "--sentence_silence", "0.25"], input=text.encode(), check=True, capture_output=True)
    with wave.open(str(out)) as w:
        return w.getnframes() / w.getframerate()


SLIDE_CSS = """<style>body{margin:0;background:#0f1b2d;color:#f4f6fa;font-family:Inter,'DejaVu Sans',sans-serif;
width:1280px;height:800px;display:flex;flex-direction:column;justify-content:center;padding:0 90px;box-sizing:border-box}
h1{font-size:58px;margin:0 0 10px}h1 span{color:#6aa5ff}.sub{font-size:26px;color:#b9c4d6;margin-bottom:34px}
table{border-collapse:collapse;font-size:21px;width:100%}td,th{padding:9px 12px;border-bottom:1px solid #2b3a52;text-align:left}
th{color:#8fa3bf;font-weight:600}.big{font-size:30px;font-weight:700}.tag{display:inline-block;background:#3a2a10;color:#ffc56b;
padding:4px 10px;border-radius:6px;font-size:18px;margin-top:26px}img{max-width:100%;max-height:330px;background:#fff;border-radius:8px}
.row{display:flex;gap:24px;align-items:flex-start}.row img{max-height:300px;width:540px;object-fit:contain}ul{font-size:25px;line-height:1.6}</style>"""

SLIDES = {
 "title": """<h1>Veri<span>del</span></h1><div class="sub">Delete a customer's data everywhere, then prove it. Self-hosted, for Indian startups under the DPDP Act 2023.</div>
<table><tr><th>What the law says</th><th>Source</th></tr>
<tr><td>Erase on request, and make vendors erase</td><td>DPDP Act s.12(3), s.8(7)(b)</td></tr>
<tr><td>Respond within <b>90 days</b></td><td>DPDP Rules 2025 r.14(3)</td></tr>
<tr><td>Failure to erase: up to <b>₹50 crore</b> (₹250 crore if leftover data leaks)</td><td>Act, Schedule</td></tr>
<tr><td>Substantive duties apply from <b>13 May 2027</b></td><td>Rules r.1(4)</td></tr></table>
<div class="tag">Demo company "ChaiCart" is fictional · all data synthetic · not legal advice</div>""",
 "results": """<h1 style="font-size:40px">Measured results <span style="font-size:22px;color:#8fa3bf">(synthetic ground truth, CPU laptop)</span></h1>
<div class="row"><img src="file://{root}/eval/results/completeness.png"><img src="file://{root}/eval/results/ablation.png"></div>
<table style="margin-top:18px"><tr><td>Copies left behind: manual script <b>5 / 4 / 13</b> → Veridel <b>0 / 0 / 0</b></td></tr>
<tr><td>Customer recall 0.990 → <b>1.000</b> with the local LLM's ownership decision · dangerous ownership errors with veto: <b>0</b></td></tr>
<tr><td>Local LLM for field typing made it worse (F1 0.844 → 0.822): <b>switched off</b></td></tr></table>""",
 "limits": """<h1 style="font-size:44px">Limits, stated plainly</h1><ul>
<li>All data is <b>synthetic</b>; CRM and helpdesk are <b>mock</b> vendors</li>
<li>One-time code and emails are <b>simulated</b> (Mailpit)</li>
<li>Local Qwen 2.5 3B on CPU: ~2 minutes for the hard case; 6/23 ownership calls stay "unclear" for a human</li>
<li>Claude mode is implemented but was <b>not measured</b> (no API key during the event)</li></ul>
<h1 style="margin-top:40px">Veri<span>del</span>: delete everywhere, then prove it.</h1>""",
}


def terminal_html(lines: list[str]) -> str:
    esc = lambda s: s.replace("&", "&amp;").replace("<", "&lt;")
    body = "\n".join(f"<div style='color:{'#7ee787' if l.startswith('$') else ('#ff7b72' if 'BROKEN' in l or 'FAIL' in l else '#e6edf3')}'>{esc(l)}</div>" for l in lines)
    return (f"<body style='margin:0;background:#0d1117;font:20px/1.6 \"DejaVu Sans Mono\",monospace;padding:60px;box-sizing:border-box;"
            f"width:1280px;height:800px'><div style='color:#8b949e;margin-bottom:18px'>terminal · ~/veridel</div>{body}</body>")


def caption_frame(jpeg: bytes, text: str, badge: str | None) -> Image.Image:
    im = Image.open(io.BytesIO(jpeg)).convert("RGB").resize((W, H))
    d = ImageDraw.Draw(im, "RGBA")
    if text:
        f = ImageFont.truetype(FONT, 25)
        words, lines, cur = text.split(), [], ""
        for w_ in words:
            if d.textlength(cur + " " + w_, font=f) > W - 120 and cur:
                lines.append(cur); cur = w_
            else:
                cur = (cur + " " + w_).strip()
        lines.append(cur)
        lines = lines[-2:]
        hh = 18 + 34 * len(lines)
        d.rectangle([0, H - hh - 10, W, H], fill=(10, 16, 28, 215))
        for k, ln in enumerate(lines):
            d.text((W / 2, H - hh + 4 + 34 * k), ln, font=f, fill=(255, 255, 255), anchor="ma")
    if badge:
        fb = ImageFont.truetype(FONT_B, 22)
        tw = d.textlength(badge, font=fb)
        d.rounded_rectangle([W - tw - 46, 18, W - 18, 58], 8, fill=(235, 104, 52, 235))
        d.text((W - tw - 32, 26), badge, font=fb, fill=(255, 255, 255))
    return im


CAPTIONS = {  # short on-screen captions (the voice-over carries the detail)
 "title": "A DPDP erasure request: 90 days, 7 systems, up to ₹50 crore",
 "start": "Self-hosted · fictional company · synthetic data · local model (zero egress)",
 "otp": "Identity: one-time code to the REGISTERED email (simulated with Mailpit)",
 "discover": "Discovery across 7 systems (local LLM on CPU)",
 "found": "AI decides whose number is in a Hinglish note, on masked text only · same-name customer never linked",
 "plan": "Plan: retain with legal basis · suppress backup · failure test: validator rejects a wrong-person step",
 "erase": "Failure test: mock vendor returns 500, then times out → backoff retries → deletion receipt",
 "verdict": "Re-scan of every system: 0 residual copies · kept-on-purpose data listed with reason",
 "pdf": "Evidence PDF for the auditor: no raw personal data, salted hashes only",
 "tamper": "Hash-chained audit log: an edited row is named exactly",
 "results": "Measured on synthetic ground truth (eval/results/)",
 "limits": "Synthetic data · mock vendors · simulated email · CPU latency",
}


# ---------------------------------------------------------------- the demo
async def main(a):
    work = Path(a.work); shutil.rmtree(work, ignore_errors=True); work.mkdir(parents=True)
    dur = {k: tts(a.voice, v, work / f"{k}.wav") for k, v in N.items()}
    print("voice-over seconds:", round(sum(dur.values()), 1), dur, flush=True)

    chrome = subprocess.Popen(["google-chrome", "--headless=new", "--no-sandbox", "--disable-gpu", "--hide-scrollbars",
                               "--remote-debugging-port=9333", f"--user-data-dir={work}/profile", f"--window-size={W},{H}",
                               "--allow-file-access-from-files", "about:blank"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(50):
            try:
                tabs = json.loads(urllib.request.urlopen("http://127.0.0.1:9333/json/list").read())
                ws_url = [t for t in tabs if t["type"] == "page"][0]["webSocketDebuggerUrl"]
                break
            except Exception:
                await asyncio.sleep(0.2)
        async with websockets.connect(ws_url, max_size=50_000_000) as ws:
            cdp = CDP(ws); asyncio.create_task(cdp.reader())
            await cdp.send("Page.enable")
            await cdp.send("Emulation.setDeviceMetricsOverride", width=W, height=H, deviceScaleFactor=1, mobile=False)
            rec = Recorder(cdp, work); cap = asyncio.create_task(rec.capture_loop())
            segs = []

            async def seg(name, body):
                s = {"name": name, "frames": []}
                rec.seg, rec.t0 = s, time.time()
                await body()
                rest = dur[name] + 0.7 - (time.time() - rec.t0)
                if rest > 0:
                    await asyncio.sleep(rest)
                s["elapsed"] = time.time() - rec.t0
                rec.seg = None
                segs.append(s)
                print(f"{name}: {s['elapsed']:.1f}s recorded, {len(s['frames'])} frames, voice {dur[name]:.1f}s", flush=True)

            async def slide(html):
                p = work / "slide.html"; p.write_text("<meta charset=utf-8>" + SLIDE_CSS + html.replace("{root}", str(ROOT)))
                await rec.go(p.as_uri())

            # 1 title
            async def s_title(): await slide(SLIDES["title"])
            await seg("title", s_title)

            # 2 start a request
            async def s_start():
                await rec.go(APP + "/")
                await asyncio.sleep(1.5)
                await rec.type("#email", EMAIL)
                await cdp.js(f"document.querySelector('#provider').value='{a.provider}'")
                await cdp.js("__hl('Local LLM', 'select, label, div')")
                await asyncio.sleep(max(0.5, dur["start"] - 5))
                await rec.click("Start request")
            await seg("start", s_start)
            req_url = await cdp.js("location.href")

            # 3 identity
            async def s_otp():
                await asyncio.sleep(1.5)
                msgs = json.loads(urllib.request.urlopen(MAIL + "/api/v1/messages").read())["messages"]
                mid = msgs[0]["ID"]
                txt = json.loads(urllib.request.urlopen(f"{MAIL}/api/v1/message/{mid}").read())["Text"]
                code = re.search(r"\b(\d{6})\b", txt).group(1)
                await rec.go(f"{MAIL}/view/{mid}")
                await asyncio.sleep(max(2.0, dur["otp"] - 7))
                await rec.go(req_url)
                await rec.type("input[name=otp]", code, 0.12)
                await asyncio.sleep(0.6)
                await rec.click("Verify and start discovery")
            await seg("otp", s_otp)

            # 4 discovery (time-lapsed)
            async def s_discover():
                await rec.until("!!document.querySelector('.card .big') && /approval|Plan ready/.test(document.querySelector('.card .big').innerText)", 900)
                await asyncio.sleep(1.0)
            await seg("discover", s_discover)

            # 5 findings
            async def s_found():
                await cdp.js("__to('Discovery', 'h2')"); await asyncio.sleep(3.5)
                await cdp.js("__hl('extra identifiers linked', 'div')"); await asyncio.sleep(3)
                await cdp.js("__hl('legacy_customers', 'tr')"); await asyncio.sleep(5)
                await cdp.js("__hl('third party', 'tr')"); await asyncio.sleep(9)
                await cdp.js("__hl('llm_expansion', 'tr')"); await asyncio.sleep(5)
                await cdp.js("__to('Discovery', 'h2')"); await cdp.js("__hl('not linked', 'div')")
            await seg("found", s_found)

            # 6 plan + validator failure
            async def s_plan():
                await cdp.js("__to('Deletion plan', 'h2')"); await asyncio.sleep(2)
                await cdp.js("__hl('CGST', 'tr')"); await asyncio.sleep(3.5)
                await cdp.js("__hl('immutable', 'tr')"); await asyncio.sleep(3)
                await cdp.js("__hl('CONFIRM', 'tr')"); await asyncio.sleep(4)
                await rec.click("Test validator", "button")
                await rec.until("!!__find('rejected by the safety validator')", 120, 0.5)
                await cdp.js("__hl('rejected by the safety validator', 'div')")
            await seg("plan", s_plan)

            # 7 approve and erase (retries visible in the activity log)
            async def s_erase():
                await rec.click("Approve and erase", "button")
                await cdp.js("__to('Activity', 'h2')")
                await rec.until("!!__find('step_retry')", 180, 0.5)
                await cdp.js("__to('Activity', 'h2')")
                await rec.until("!!document.querySelector('.card .big') && /verified|Erased|incomplete|manual/i.test(document.querySelector('.card .big').innerText)", 600, 0.7)
                await cdp.js("__to('Activity', 'h2')"); await asyncio.sleep(2.5)
            await seg("erase", s_erase)

            # 8 verdict
            async def s_verdict():
                await cdp.js("window.scrollTo({top:0, behavior:'smooth'})"); await asyncio.sleep(1)
                await cdp.js("__hl('residual copies', 'div')"); await asyncio.sleep(4)
                await cdp.js("__to('Verification re-scan', 'h2')"); await asyncio.sleep(2)
                await cdp.js("__hl('Kept on purpose', 'tr, th')")
            await seg("verdict", s_verdict)

            # 9 evidence PDF (downloaded from the app, rasterised)
            pdf = work / "evidence.pdf"
            rid = req_url.rstrip("/").split("/")[-1]
            pdf.write_bytes(urllib.request.urlopen(f"{APP}/requests/{rid}/evidence.pdf").read())
            subprocess.run(["pdftoppm", "-png", "-r", "90", "-f", "1", "-l", "2", str(pdf), str(work / "ev")], check=True)
            pages = sorted(work.glob("ev*.png"))

            async def s_pdf():
                imgs = "".join(f"<img src='{p.as_uri()}' style='width:820px;display:block;margin:0 auto 20px;box-shadow:0 2px 12px #0006'>" for p in pages)
                p = work / "pdf.html"; p.write_text(f"<body style='margin:0;background:#525659;padding:24px 0'>{imgs}</body>")
                await rec.go(p.as_uri()); await asyncio.sleep(2)
                await cdp.js("window.scrollTo({top: 900, behavior: 'smooth'})"); await asyncio.sleep(2.5)
                await cdp.js("window.scrollTo({top: 1700, behavior: 'smooth'})")
            await seg("pdf", s_pdf)

            # 10 tamper: real CLI output, then the audit page
            def cli(*args):
                r = subprocess.run(["uv", "run", "veridel", *args], cwd=ROOT, capture_output=True, text=True)
                return [l for l in (r.stdout + r.stderr).strip().splitlines() if l.strip()][-3:]
            out1 = cli("tamper", "--seq", "30")
            out2 = cli("verify-chain")
            if not any("CHAIN BROKEN" in l for l in out2):  # never record a tamper demo that didn't tamper
                raise SystemExit(f"tamper demo failed: {out1} / {out2}")

            async def s_tamper():
                p = work / "term.html"
                p.write_text("<meta charset=utf-8>" + terminal_html(["$ veridel tamper --seq 30"] + out1)); await rec.go(p.as_uri())
                await asyncio.sleep(2.5)
                p.write_text("<meta charset=utf-8>" + terminal_html(["$ veridel tamper --seq 30"] + out1 + ["", "$ veridel verify-chain"] + out2))
                await rec.go(p.as_uri()); await asyncio.sleep(3)
                await rec.go(APP + "/audit"); await cdp.js("__hl('Tampering detected', 'div, p, b')"); await asyncio.sleep(2)
                await cdp.js("(() => { const r = [...document.querySelectorAll('tr')].find(t => t.style.background); if (r) { r.scrollIntoView({behavior:'smooth', block:'center'}); r.style.outline='3px solid #eb6834'; } })()")
            await seg("tamper", s_tamper)

            async def s_results(): await slide(SLIDES["results"])
            await seg("results", s_results)

            async def s_limits(): await slide(SLIDES["limits"])
            await seg("limits", s_limits)

            rec.on = False; await cap
    finally:
        chrome.terminate()

    # ------------------------------------------------------------ encode
    ff = imageio_ffmpeg.get_ffmpeg_exe()
    parts = []
    for k, s in enumerate(segs):
        name, frames, el = s["name"], s["frames"], s["elapsed"]
        D = dur[name] + 0.7
        speed = el / D
        badge = f"sped up {speed:.0f}×" if speed > 1.5 else None
        d = work / f"seg{k:02d}"; d.mkdir()
        n = math.ceil(D * FPS)
        for i in range(n):
            t = (i / FPS) * (speed if speed > 1 else 1)
            src = [f for f in frames if f[0] <= t] or frames[:1]
            caption_frame(src[-1][1], CAPTIONS[name], badge).save(d / f"f{i:05d}.jpg", quality=88)
        out = work / f"seg{k:02d}.mp4"
        subprocess.run([ff, "-y", "-loglevel", "error", "-framerate", str(FPS), "-i", str(d / "f%05d.jpg"), "-i", str(work / f"{name}.wav"),
                        "-af", "apad", "-t", f"{n / FPS:.2f}", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-r", "30",
                        "-c:a", "aac", "-ar", "44100", "-ac", "1", str(out)], check=True)
        parts.append(out)
    lst = work / "parts.txt"; lst.write_text("".join(f"file '{p}'\n" for p in parts))
    subprocess.run([ff, "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", str(lst), "-c", "copy", a.out], check=True)
    total = sum(dur[s["name"]] + 0.7 for s in segs)
    print(f"wrote {a.out}: {total:.0f}s")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--voice", required=True)
    ap.add_argument("--out", default="demo.mp4")
    ap.add_argument("--work", default="/tmp/veridel-demo-video")
    ap.add_argument("--provider", default="ollama-local", help="rules-only for a quick dry run of the recorder")
    asyncio.run(main(ap.parse_args()))
