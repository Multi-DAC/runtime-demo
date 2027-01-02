"""Draws the banner and the charts of the README and docs/BENCHMARKS.md, each for a light and a dark page.

    python docs/assets/draw.py

Every figure shown is in this file, so a new measurement or another name for the project is one line here and one run. Nothing but Python is needed."""
from __future__ import annotations

from html import escape
from pathlib import Path

HERE = Path(__file__).resolve().parent
NAME, LINE = "Perseverantia", "One agent. Any model. Every day."
FONT = "system-ui,-apple-system,'Segoe UI',Helvetica,Arial,sans-serif"
LOOKS = {  # the page's own green, a stronger one for the bars, and GitHub's ink on its two grounds
    "light": {"ground": "#fbfaf7", "edge": "#dfdbd1", "ink": "#1f2328", "soft": "#59636e", "main": "#2f6b4f", "bar": "#1a8754", "rest": "#b9c0c7", "base": "#d1d9e0", "hole": "#fbfaf7"},
    "dark": {"ground": "#161b18", "edge": "#2c3a32", "ink": "#f0f6fc", "soft": "#9198a1", "main": "#7fc3a0", "bar": "#2da56c", "rest": "#59616b", "base": "#3d444d", "hole": "#161b18"},
}
W = 760

# title, what is counted, panels of (heading, rows of (label, per cent, is it the one that matters))
CHARTS = {
    "recall": ("Finding the right memory", "Recall@5: share of the evidence found in the first five results",
               [("LoCoMo, 400 questions", [("Keywords", 51.1, 0), ("Embeddings", 53.9, 0), ("Both", 55.0, 0), ("Both + reranker", 74.3, 1)]),
                ("LongMemEval-S, 80 questions", [("Keywords", 90.5, 0), ("Embeddings", 97.3, 0), ("Both", 96.1, 0), ("Both + reranker", 97.6, 1)])]),
    "unprompted": ("Using a memory nobody mentioned", "Right answers to requests that go wrong unless the agent thinks of what it knows about you",
                   [("13 memories", [("Aids off", 42, 0), ("Aids on", 100, 1)]),
                    ("About 1,000 memories", [("Aids off", 42, 0), ("Aids on", 78, 1)])]),
    "switch": ("Switching from Opus 5.6 to Haiku 5.5", "Rules, memories, skills and promises kept, in exams written from the agent's own files",
               [("", [("Opus 5.6, retake", 98, 0), ("Haiku 5.5", 96, 1), ("Haiku 5.5, aids off", 64, 0)])]),
}


def text(x: float, y: float, s: str, fill: str, size: float, weight: int = 400, anchor: str = "start", more: str = "") -> str:
    return f'<text x="{x:g}" y="{y:g}" fill="{fill}" font-size="{size:g}" font-weight="{weight}" text-anchor="{anchor}"{more}>{escape(s)}</text>'


def page(w: int, h: float, label: str, parts: list[str]) -> str:
    return f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h:g}" role="img" aria-label="{escape(label, True)}" font-family="{FONT}">\n' + "\n".join(parts) + "\n</svg>\n"


def chart(c: dict, title: str, counted: str, panels: list) -> str:
    out, left, top = [text(0, 20, title, c["ink"], 18, 600), text(0, 42, counted, c["soft"], 14)], 176, 62
    wide = W - left - 60
    for heading, rows in panels:
        if heading:
            out.append(text(0, top + 16, heading, c["ink"], 14, 600))
            top += 26
        first = top
        for label, value, matters in rows:
            x, y, r = left + wide * value / 100, top + 5, 4
            out += [text(left - 12, top + 18, label, c["ink"] if matters else c["soft"], 14, anchor="end"),
                    f'<path d="M{left} {y}H{x - r:.1f}a{r} {r} 0 0 1 {r} {r}V{y + 18 - r}a{r} {r} 0 0 1 -{r} {r}H{left}Z" fill="{c["bar" if matters else "rest"]}"/>',
                    text(x + 8, top + 19, f"{value}%", c["ink"], 14, 600 if matters else 400)]
            top += 28
        out.append(f'<path d="M{left - .5} {first}V{top}" stroke="{c["base"]}"/>')
        top += 12
    said = "; ".join(f"{h + ': ' if h else ''}" + ", ".join(f"{n} {v}%" for n, v, _ in rows) for h, rows in panels)
    return page(W, top, f"{title}. {counted}. {said}", out)


def banner(c: dict) -> str:
    """One thread through five different beads: the agent goes on, the models change."""
    w, h, y = 1280, 320, 250
    out = [f'<rect x="1" y="1" width="{w - 2}" height="{h - 2}" rx="20" fill="{c["ground"]}" stroke="{c["edge"]}" stroke-width="2"/>',
           f'<rect x="80" y="62" width="84" height="84" rx="21" fill="{c["main"]}"/><circle cx="122" cy="104" r="16" fill="{c["hole"]}"/>',
           text(192, 128, NAME, c["ink"], 72, 700, more=' letter-spacing="-1.5"'), text(82, 196, LINE, c["soft"], 30),
           f'<path d="M1 {y}H{w - 1}" stroke="{c["main"]}" stroke-width="4"/>']
    for x, r in ((180, 11), (410, 16), (640, 13), (870, 19), (1100, 24)):
        out.append(f'<circle cx="{x}" cy="{y}" r="{r}" fill="{c["ground"]}" stroke="{c["main"]}" stroke-width="4"/>')
    out.append(f'<circle cx="1100" cy="{y}" r="11" fill="{c["main"]}"/>')
    return page(w, h, f"{NAME}. {LINE}", out)


def main() -> None:
    for look, c in LOOKS.items():
        for name, draw in {"banner": lambda: banner(c), **{k: (lambda v=v: chart(c, *v)) for k, v in CHARTS.items()}}.items():
            (HERE / f"{name}-{look}.svg").write_text(draw(), encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
