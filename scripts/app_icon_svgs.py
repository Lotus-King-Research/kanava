(
    """Draws Kanava's app icon: the letter ཀ with its tsheg, from the bundled Noto Serif Tibetan (SIL OFL """
    "1.1) at its bold\n"
    "weight, in the three palette colours. Writes the SVG sources in frontend/public/icons; scripts/"
    "app_icons.mjs renders\n"
    "the PNGs from them. Needs fontTools, without adding it to the project: uvx --from fonttools python "
    "scripts/app_icon_svgs.py"
)

from pathlib import Path

from fontTools.pens.boundsPen import BoundsPen
from fontTools.pens.svgPathPen import SVGPathPen
from fontTools.ttLib import TTFont

root = Path(__file__).resolve().parent.parent
font = TTFont(root / 'frontend/public/fonts/NotoSerifTibetan.ttf')
glyphs, cmap = font.getGlyphSet(location={'wght': 700}), font.getBestCmap()


def glyph(char):
    shape = glyphs[cmap[ord(char)]]
    path, bounds = SVGPathPen(glyphs), BoundsPen(glyphs)
    shape.draw(path)
    shape.draw(bounds)
    return {'advance': shape.width, 'bounds': bounds.bounds, 'd': path.getCommands()}


ka, tsheg = glyph('ཀ'), glyph('་')
ground, ink, accent = '#262421', '#E0DBD2', '#B8913A'
# The letter and its tsheg as one mark, centred on its ink.
left, right = ka['bounds'][0], ka['advance'] + tsheg['bounds'][2]
bottom, top = ka['bounds'][1], ka['bounds'][3]


def mark(height, centre=256.0):
    scale = height / (top - bottom)
    x = centre - (right - left) * scale / 2 - left * scale
    y = centre - height / 2 + top * scale
    return (
        f'<path fill="{ink}" transform="translate({x:.2f} {y:.2f}) '
        f'scale({scale:.4f} {-scale:.4f})" d="{ka["d"]}"/>'
        f'<path fill="{accent}" transform="translate({x + ka["advance"] * scale:.2f} {y:.2f}) '
        f'scale({scale:.4f} {-scale:.4f})" d="{tsheg["d"]}"/>'
    )


head = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 512 512"><!-- ཀ་ from Noto Serif Tibetan (SIL OFL '
    '1.1), '
    'drawn by scripts/app_icon_svgs.py --><title>Kanava</title>'
)
out = root / 'frontend/public/icons'
out.mkdir(exist_ok=True)
# Rounded, with the margin a Dock icon keeps (macOS draws app icons at 824 of 1024).
(out / 'kanava.svg').write_text(
    head + f'<rect x="50" y="50" width="412" height="412" rx="92" fill="{ground}"/>' + mark(272) + '</svg>\n'
)
# Full bleed, the mark inside the maskable safe circle (radius 40%), for systems that cut their own shape.
(out / 'kanava-maskable.svg').write_text(
    head + f'<rect width="512" height="512" fill="{ground}"/>' + mark(300) + '</svg>\n'
)
