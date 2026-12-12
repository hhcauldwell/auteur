# otteur brand

The otter in 3D glasses with a "SCENE 1" clapperboard.

![preview](preview.png)

## Files

| File | Use |
| --- | --- |
| `otteur-logo.svg` / `png/otteur-logo-1024.png` | Primary logo, navy background |
| `otteur-logo-light.svg` / `png/otteur-logo-light-1024.png` | On light backgrounds |
| `otteur-logo-transparent.svg` / `png/otteur-logo-transparent-1024.png` | To place on your own navy background |
| `otteur-horizontal.svg` / `png/otteur-horizontal-1200x480.png` | Email header and banners (show at 600 px wide) |
| `otteur-icon.svg` / `png/otteur-icon-*.png` | App and profile icon, 16 to 512 px, rounded corners |
| `png/apple-touch-icon-180.png` | iOS home screen (square; iOS rounds it) |
| `favicon.ico` | Browser tab (16, 32 and 48 px) |

Text in the SVGs is converted to outlines, so they render the same everywhere.
Use the icon, not the full logo, below about 64 px.

## Colours

| Name | Hex |
| --- | --- |
| Navy (background) | `#1E3548` |
| Gold (wordmark) | `#E9B54B` |
| Otter brown | `#8A5634` |
| Cream | `#F4E3C8` |
| Ink | `#2A1B12` |
| 3D red / cyan | `#D5483A` / `#35B6E5` |
| Paper | `#FFF9EF` |

Wordmark: Avenir Next Heavy. Clapperboard: Menlo Bold. Both are macOS system
fonts, outlined here; if otteur becomes a commercial product, license them or
switch to an open-licensed typeface.

## Regenerating

`source/final.py` builds the SVGs (it reuses the drawing helpers in
`source/round2.py` and needs `fonttools` installed):

    python source/final.py brand

PNGs were rendered from the SVGs with headless Chrome and resized with Pillow.
