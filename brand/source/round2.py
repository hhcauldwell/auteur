"""Round 2: refined otter face; variations on reel, clapper and 3D glasses."""

import math
import sys
from pathlib import Path

OUT = Path(sys.argv[1])
OUT.mkdir(parents=True, exist_ok=True)

BROWN, DARK_BROWN, CREAM, INK = "#8A5634", "#5C351C", "#F4E3C8", "#2A1B12"
GOLD, NAVY, RED, CYAN, PAPER = "#E9B54B", "#1E3548", "#D5483A", "#35B6E5", "#FFF9EF"


def otter(x=0, y=0, s=1.0, extra="", whiskers=True):
    """Otter face: wide flat head, small low side ears, big whisker pads, broad nose."""
    whisk = (
        f'<g stroke="{INK}" stroke-width="1.6" stroke-linecap="round" opacity=".5">'
        '<path d="M-26 14 L-50 9"/><path d="M-26 19 L-50 21"/><path d="M-25 24 L-46 31"/>'
        '<path d="M26 14 L50 9"/><path d="M26 19 L50 21"/><path d="M25 24 L46 31"/></g>'
        if whiskers else ""
    )
    return f'''<g transform="translate({x} {y}) scale({s})">
  <circle cx="-41" cy="-12" r="8" fill="{BROWN}"/><circle cx="-41" cy="-12" r="4" fill="{DARK_BROWN}"/>
  <circle cx="41" cy="-12" r="8" fill="{BROWN}"/><circle cx="41" cy="-12" r="4" fill="{DARK_BROWN}"/>
  <path d="M-47 2 C-47 -26 -26 -36 0 -36 C26 -36 47 -26 47 2 C47 28 26 38 0 38 C-26 38 -47 28 -47 2 Z" fill="{BROWN}"/>
  <path d="M-34 14 C-34 0 -20 -2 0 2 C20 -2 34 0 34 14 C34 30 18 36 0 36 C-18 36 -34 30 -34 14 Z" fill="{CREAM}"/>
  <circle cx="-13" cy="15" r="14" fill="{CREAM}"/><circle cx="13" cy="15" r="14" fill="{CREAM}"/>
  <circle cx="-18" cy="-12" r="5" fill="{INK}"/><circle cx="-16.5" cy="-13.6" r="1.7" fill="#fff"/>
  <circle cx="18" cy="-12" r="5" fill="{INK}"/><circle cx="19.5" cy="-13.6" r="1.7" fill="#fff"/>
  <path d="M-10 3 C-10 -2 10 -2 10 3 C10 8 3 11 0 11 C-3 11 -10 8 -10 3 Z" fill="{INK}"/>
  <path d="M-7 17 Q-3.5 21.5 0 17 Q3.5 21.5 7 17" fill="none" stroke="{INK}" stroke-width="2" stroke-linecap="round"/>
  <path d="M0 11 V17" stroke="{INK}" stroke-width="2"/>
  {whisk}
  {extra}
</g>'''


GLASSES = (
    f'<rect x="-39" y="-22" width="33" height="22" rx="5" fill="{RED}" opacity=".88" stroke="#fff" stroke-width="3"/>'
    f'<rect x="6" y="-22" width="33" height="22" rx="5" fill="{CYAN}" opacity=".88" stroke="#fff" stroke-width="3"/>'
    f'<path d="M-6 -13 H6" stroke="#fff" stroke-width="3"/>'
    f'<path d="M-39 -15 L-47 -19 M39 -15 L47 -19" stroke="#fff" stroke-width="3"/>'
)


def text(t, x, y, size, fill=INK, font="Futura, Avenir Next, sans-serif", weight="700", spacing="2", extra=""):
    return (f'<text x="{x}" y="{y}" text-anchor="middle" font-family="{font}" font-size="{size}" '
            f'font-weight="{weight}" letter-spacing="{spacing}" fill="{fill}" {extra}>{t}</text>')


def svg(body, bg=PAPER, w=480, h=480, rx=0):
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}" width="{w}" height="{h}">'
            f'<rect width="{w}" height="{h}" rx="{rx}" fill="{bg}"/>{body}</svg>')


def reel(cx, cy, r, ring=NAVY, hub=GOLD, holes_fill=PAPER):
    holes = "".join(
        f'<circle cx="{cx + r * .74 * math.cos(a):.1f}" cy="{cy + r * .74 * math.sin(a):.1f}" r="{r * .1:.1f}" fill="{holes_fill}"/>'
        for a in [i * math.pi / 3 + math.pi / 6 for i in range(6)]
    )
    return f'<circle cx="{cx}" cy="{cy}" r="{r}" fill="{ring}"/>{holes}<circle cx="{cx}" cy="{cy}" r="{r * .56:.1f}" fill="{hub}"/>'


def clapper(x, y, w=180, label="TAKE 1", paws=True):
    stripes = "".join(
        f'<polygon points="{x + 10 + i * 34},{y + 2} {x + 26 + i * 34},{y + 2} {x + 42 + i * 34},{y + 28} {x + 26 + i * 34},{y + 28}" fill="{INK}"/>'
        for i in range(int(w / 36))
    )
    paw = (f'<ellipse cx="{x + 10}" cy="{y + 51}" rx="15" ry="12" fill="{BROWN}"/>'
           f'<ellipse cx="{x + w - 10}" cy="{y + 51}" rx="15" ry="12" fill="{BROWN}"/>') if paws else ""
    return (f'<g transform="rotate(-10 {x} {y + 18})"><rect x="{x}" y="{y}" width="{w}" height="30" rx="5" '
            f'fill="{PAPER}" stroke="{INK}" stroke-width="5"/>{stripes}</g>'
            f'<rect x="{x}" y="{y + 26}" width="{w}" height="96" rx="8" fill="{INK}"/>{paw}'
            + text(label, x + w / 2, y + 88, 24, PAPER, "Menlo, monospace", "700", "4"))


o = {}

# Reel family
o["A-reel"] = svg(reel(240, 190, 125) + otter(240, 196, 1.2) + text("otteur", 240, 390, 64, NAVY))
o["B-reel-3d"] = svg(reel(240, 190, 125) + otter(240, 196, 1.2, GLASSES) + text("otteur", 240, 390, 64, NAVY))
o["C-reel-dark"] = svg(reel(240, 190, 125, ring=GOLD, hub=PAPER, holes_fill=NAVY) + otter(240, 196, 1.2, GLASSES)
                       + text("otteur", 240, 390, 64, PAPER), bg=NAVY)
o["D-reel-horizontal"] = svg(reel(110, 120, 80) + otter(110, 124, .78) + text("otteur", 330, 145, 76, NAVY),
                             w=480, h=240)

# Clapper family
o["E-clapper"] = svg(otter(240, 118, 1.15) + clapper(150, 164) + text("otteur", 240, 385, 62, INK, "Avenir Next, Helvetica, sans-serif", "800", "1"))
o["F-clapper-3d"] = svg(otter(240, 118, 1.15, GLASSES) + clapper(150, 164) + text("otteur", 240, 385, 62, INK, "Avenir Next, Helvetica, sans-serif", "800", "1"))
o["G-clapper-dark"] = svg(otter(240, 118, 1.15, GLASSES) + clapper(150, 164, label="SCENE 1").replace(f'fill="{INK}" ', f'fill="{INK}" ')
                          + text("otteur", 240, 385, 62, GOLD, "Avenir Next, Helvetica, sans-serif", "800", "1"), bg=NAVY)

# 3D glasses family
o["H-3d"] = svg(otter(240, 190, 1.9, GLASSES) + text("otteur", 240, 395, 70, PAPER, "Rockwell, American Typewriter, serif", "700", "2"), bg=NAVY)
o["I-3d-light"] = svg(otter(240, 190, 1.9, GLASSES) + text("otteur", 240, 395, 70, NAVY, "Rockwell, American Typewriter, serif", "700", "2"))
o["J-3d-split"] = svg(
    otter(240, 190, 1.9, GLASSES)
    + f'<text x="240" y="395" text-anchor="middle" font-family="Rockwell, American Typewriter, serif" font-size="70" font-weight="700" letter-spacing="2">'
    f'<tspan fill="{RED}" dx="-3">otteur</tspan></text>'
    + f'<text x="240" y="395" text-anchor="middle" font-family="Rockwell, American Typewriter, serif" font-size="70" font-weight="700" letter-spacing="2" fill="{CYAN}" opacity=".75" dx="4">otteur</text>'
    + text("otteur", 240, 395, 70, PAPER, "Rockwell, American Typewriter, serif", "700", "2"),
    bg=NAVY)

# App icons (no wordmark)
o["K-icon-reel"] = svg(reel(240, 240, 190) + otter(240, 248, 1.9, GLASSES, whiskers=False), bg=PAPER, rx=96)
o["L-icon-3d"] = svg(otter(240, 250, 3.0, GLASSES, whiskers=False), bg=NAVY, rx=96)

for name, content in o.items():
    (OUT / f"{name}.svg").write_text(content)

icons = ["A-reel", "B-reel-3d", "E-clapper", "F-clapper-3d", "H-3d", "K-icon-reel", "L-icon-3d"]
small = "".join(
    f'<div class="small"><span>{n}</span>' + "".join(f'<img src="{n}.svg" style="width:{px}px;height:{px}px">' for px in (16, 32, 64)) + "</div>"
    for n in icons
)
cards = "\n".join(
    f'<figure class="{"wide" if "horizontal" in n else ""}"><img src="{n}.svg"><figcaption>{n[0]}. {n[2:].replace("-", " ")}</figcaption></figure>'
    for n in o
)
(OUT / "index.html").write_text(f"""<!doctype html><meta charset="utf-8"><title>otteur logos, round 2</title>
<style>
body {{ margin: 0; padding: 24px; background: #eee; font-family: -apple-system, sans-serif; }}
main {{ display: grid; grid-template-columns: repeat(4, 300px); gap: 18px; }}
figure {{ margin: 0; background: #fff; border-radius: 10px; overflow: hidden; box-shadow: 0 1px 3px rgba(0,0,0,.15); }}
figure img {{ display: block; width: 300px; height: 300px; object-fit: contain; background: #fff; }}
figcaption {{ padding: 7px 12px; font-size: 14px; color: #333; }}
h2 {{ font-size: 16px; color: #333; margin: 22px 0 8px; }}
.smalls {{ display: grid; grid-template-columns: repeat(4, 300px); gap: 10px 18px; }}
.small {{ display: flex; align-items: center; gap: 12px; background: #fff; padding: 8px 12px; border-radius: 8px; }}
.small span {{ font-size: 12px; color: #555; width: 90px; }}
</style><main>{cards}</main><h2>Small sizes (16, 32, 64 px)</h2><div class="smalls">{small}</div>""")
print(f"wrote {len(o)} options to {OUT}")
