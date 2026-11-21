"""Charts for the README/video, from eval/results/*.json.  python -m eval.charts

Palette: validated reference categorical slots (blue #2a78d6, orange #eb6834) on surface #fcfcfb
(scripts/validate_palette.js: all checks pass). Text uses ink tokens, never series colour."""
from __future__ import annotations

import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

R = Path("eval/results")
SURFACE, INK, INK2, GRID = "#fcfcfb", "#0b0b0b", "#52514e", "#e6e5e1"
BLUE, ORANGE = "#2a78d6", "#eb6834"
LABELS = {"rules": "Rules only", "qwen-masked": "Rules + Qwen 3B for everything\n(masked)",
          "qwen-raw": "Rules + Qwen 3B for everything\n(UNMASKED, eval only)",
          "qwen-ownership-only": "Rules fields + Qwen ownership only\n(masked) = SHIPPED local default", "claude-masked": "Rules + Claude\n(masked: product)",
          "claude-raw": "Rules + Claude\n(unmasked, eval only)"}


def _style(ax):
    ax.set_facecolor(SURFACE)
    for s in ("top", "right", "left"):
        ax.spines[s].set_visible(False)
    ax.spines["bottom"].set_color(GRID)
    ax.tick_params(colors=INK2, length=0, labelsize=10)
    ax.xaxis.grid(True, color=GRID, linewidth=0.8)
    ax.set_axisbelow(True)


def ablation() -> None:
    d = json.loads((R / "discovery_ablation.json").read_text())
    order = [k for k in LABELS if k in d]
    metrics = [("Field-level F1\n(which fields hold personal data)", lambda r: r["field_level"]["overall"]["f1"]),
               ("Subject-level recall\n(records found per customer)", lambda r: r["subject_level"]["overall"]["recall"])]
    fig, axes = plt.subplots(1, 2, figsize=(11, 0.75 * len(order) + 1.9), sharey=True, facecolor=SURFACE)
    for ax, (title, fn) in zip(axes, metrics):
        _style(ax)
        vals = [fn(d[k]) for k in order]
        y = list(range(len(order)))[::-1]
        # Dots, not bars: the axis is truncated to show small differences, and bars must start at zero.
        ax.scatter(vals, y, s=90, color=BLUE, edgecolor=SURFACE, linewidth=2, zorder=3)
        lo = max(0.0, round(min(vals) - 0.06, 2))
        ax.set_xlim(lo, 1.0 + (1.0 - lo) * 0.04)
        ax.set_ylim(-0.6, len(order) - 0.4)
        ax.set_xticks([t for t in ax.get_xticks() if lo <= t <= 1.0])
        for yi, v in zip(y, vals):
            ax.text(v, yi + 0.26, f"{v:.3f}", va="center", ha="center", color=INK, fontsize=10, fontweight="bold")
        ax.yaxis.grid(True, color=GRID, linewidth=0.8)
        ax.set_title(title, loc="left", color=INK, fontsize=11.5, fontweight="bold")
        ax.set_yticks(y, [LABELS[k] for k in order], color=INK)
        ax.text(0, -0.16, f"axis starts at {lo:.2f}", transform=ax.transAxes, color=INK2, fontsize=8.5)
    fig.suptitle("Discovery accuracy against the ground-truth manifest (synthetic ChaiCart data)", x=0.01, ha="left",
                 color=INK, fontsize=12.5, fontweight="bold")
    fig.tight_layout()
    fig.savefig(R / "ablation.png", dpi=160, facecolor=SURFACE)


def completeness() -> None:
    files = sorted(R.glob("completeness_*.json"))
    if not files:
        return
    d = json.loads(files[-1].read_text())
    subs = list(d["subjects"].items())
    fig, ax = plt.subplots(figsize=(9, 0.9 * len(subs) + 1.6), facecolor=SURFACE)
    _style(ax)
    y = list(range(len(subs)))[::-1]
    man = [s.get("manual", {}).get("residual", 0) for _, s in subs]
    ver = [s["veridel"]["residual"] for _, s in subs]
    ax.barh([v + 0.17 for v in y], man, height=0.3, color=ORANGE, edgecolor=SURFACE, linewidth=2, label="Typical manual script: copies missed")
    ax.barh([v - 0.17 for v in y], ver, height=0.3, color=BLUE, edgecolor=SURFACE, linewidth=2, label="Veridel: residual copies")
    for yi, m, v in zip(y, man, ver):
        ax.text(m + 0.2, yi + 0.17, str(m), va="center", color=INK, fontsize=10)
        ax.text(v + 0.2, yi - 0.17, str(v), va="center", color=INK, fontsize=10, fontweight="bold")
    ax.set_yticks(y, [f"{s['name']}" for _, s in subs], color=INK)
    ax.set_xlabel("copies of the customer's personal data left behind (independent checker)", color=INK2, fontsize=9.5)
    ax.legend(loc="lower right", frameon=False, fontsize=9.5, labelcolor=INK)
    ax.set_title("After erasure: what's left?  (retained-by-law and suppressed backup excluded)", loc="left",
                 color=INK, fontsize=11.5, fontweight="bold")
    fig.tight_layout()
    fig.savefig(R / "completeness.png", dpi=160, facecolor=SURFACE)


if __name__ == "__main__":
    ablation()
    completeness()
    print("charts written to", R)
