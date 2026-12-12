"""Final otteur brand assets: clapper (dark) logo with outlined text, plus icon."""

import sys
from pathlib import Path

from fontTools.pens.svgPathPen import SVGPathPen
from fontTools.pens.transformPen import TransformPen
from fontTools.ttLib import TTCollection

OUT = Path(sys.argv[1])
OUT.mkdir(parents=True, exist_ok=True)

# Reuse the round-2 drawing helpers (otter face, glasses, clapper, colours).
src = Path(__file__).with_name("round2.py").read_text().split("\no = {}")[0]
ns = {"__name__": "round2_helpers", "sys": sys}
sys_argv, sys.argv = sys.argv, [sys.argv[0], str(OUT / "_unused")]
exec(src, ns)
sys.argv = sys_argv
otter, GLASSES, PAPER, NAVY, GOLD, INK, BROWN = (ns[k] for k in ("otter", "GLASSES", "PAPER", "NAVY", "GOLD", "INK", "BROWN"))
(OUT / "_unused").rmdir()

FONTS = {
    "heavy": TTCollection("/System/Library/Fonts/Avenir Next.ttc").fonts[8],
    "mono": TTCollection("/System/Library/Fonts/Menlo.ttc").fonts[1],
}


def text_path(text, font_key, size, cx, baseline, fill, tracking=0.0):
    """Outline ``text`` as one SVG path, centred on cx. Tracking is in px."""
    font = FONTS[font_key]
    glyphs = font.getGlyphSet()
    cmap = font.getBestCmap()
    hmtx = font["hmtx"]
    scale = size / font["head"].unitsPerEm
    names = [cmap[ord(ch)] for ch in text]
    width = sum(hmtx[n][0] * scale for n in names) + tracking * (len(names) - 1)
    x = cx - width / 2
    parts = []
    for n in names:
        pen = SVGPathPen(glyphs)
        glyphs[n].draw(TransformPen(pen, (scale, 0, 0, -scale, x, baseline)))
        parts.append(pen.getCommands())
        x += hmtx[n][0] * scale + tracking
    return f'<path fill="{fill}" d="{" ".join(parts)}"/>'


def clapper(x, y, w=180, label="SCENE 1", board=INK, label_fill=PAPER):
    stripes = "".join(
        f'<polygon points="{x + 10 + i * 34},{y + 2} {x + 26 + i * 34},{y + 2} {x + 42 + i * 34},{y + 28} {x + 26 + i * 34},{y + 28}" fill="{board}"/>'
        for i in range(int(w / 36))
    )
    return (
        f'<g transform="rotate(-10 {x} {y + 18})"><rect x="{x}" y="{y}" width="{w}" height="30" rx="5" '
        f'fill="{PAPER}" stroke="{board}" stroke-width="5"/>{stripes}</g>'
        f'<rect x="{x}" y="{y + 26}" width="{w}" height="96" rx="8" fill="{board}"/>'
        f'<ellipse cx="{x + 10}" cy="{y + 51}" rx="15" ry="12" fill="{BROWN}"/>'
        f'<ellipse cx="{x + w - 10}" cy="{y + 51}" rx="15" ry="12" fill="{BROWN}"/>'
        + text_path(label, "mono", 24, x + w / 2, y + 88, label_fill, tracking=4)
    )


def mark(cx, top):
    """Otter in 3D glasses holding the clapperboard; ~180 wide, ~245 tall from ``top``."""
    return otter(cx, top + 46, 1.15, GLASSES) + clapper(cx - 90, top + 92)


def svg(body, w, h, bg=None, rx=0, title="otteur"):
    back = f'<rect width="{w}" height="{h}" rx="{rx}" fill="{bg}"/>' if bg else ""
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}" width="{w}" height="{h}" role="img">'
            f"<title>{title}</title>{back}{body}</svg>")


assets = {
    # Primary logo: the chosen "clapper dark".
    "otteur-logo": svg(mark(240, 72) + text_path("otteur", "heavy", 62, 240, 385, GOLD, tracking=1), 480, 480, NAVY),
    # Same artwork on a transparent background, for placing on navy elsewhere.
    "otteur-logo-transparent": svg(mark(240, 72) + text_path("otteur", "heavy", 62, 240, 385, GOLD, tracking=1), 480, 480),
    # Light variant for white pages: navy wordmark.
    "otteur-logo-light": svg(mark(240, 72) + text_path("otteur", "heavy", 62, 240, 385, NAVY, tracking=1), 480, 480, PAPER),
    # Horizontal lockup for email headers and banners (2.5:1).
    "otteur-horizontal": svg(
        f'<g transform="translate(0 -6) scale(.78)">{mark(150, 62)}</g>'
        + text_path("otteur", "heavy", 96, 395, 160, GOLD, tracking=1),
        600, 240, NAVY),
    # Icon: just the otter face in 3D glasses (stays readable at 16 px).
    "otteur-icon": svg(otter(240, 250, 3.0, GLASSES, whiskers=False), 480, 480, NAVY, rx=96),
    "otteur-icon-square": svg(otter(240, 250, 3.0, GLASSES, whiskers=False), 480, 480, NAVY),
}

for name, content in assets.items():
    (OUT / f"{name}.svg").write_text(content)
print(f"wrote {len(assets)} SVGs to {OUT}")
