# SPDX-License-Identifier: Apache-2.0
"""Draws cronica-title.png, cronica-c.png and tools/icon-raven.png, the repository's avatar on Gitea,
in the drome family's form, after icons.py and titles.py of drome's tools/python/titles: a disc of
black figure on terracotta, then the name in Palatino Linotype Bold with a line under it. cronica's figure is
a raven, Apollo's messenger, which watches and tells what it saw.

    python tools/artwork.py        # Windows, for its Palatino; needs Pillow"""
import math
import random
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

HERE = Path(__file__).resolve().parents[1]
FONT = "C:/Windows/Fonts/palab.ttf"
S = 2400
C = S / 2
TERRA, BLACK, CREAM = (212, 92, 42, 255), (26, 22, 20, 255), (236, 214, 176, 255)
INK = (212, 89, 41)
K, CAP, BASE, GAP, START, H = 4, 97, 115, 27, 190, 150


def curve(p0, p1, p2, n=60):
    return [tuple((1 - t) ** 2 * a + 2 * t * (1 - t) * b + t * t * c for a, b, c in zip(p0, p1, p2))
            for t in (i / n for i in range(n + 1))]


def raven():
    im = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)

    def circle(x, y, r, **how):
        d.ellipse((x - r, y - r, x + r, y + r), **how)

    R = C - 4
    circle(C, C, R, fill=TERRA)
    circle(C, C, R * 0.955, fill=BLACK)
    circle(C, C, R * 0.895, outline=CREAM, width=7)
    circle(C, C, R * 0.845, outline=CREAM, width=7)
    f = R * 0.78
    circle(C, C, f, fill=TERRA)

    def at(x, y):
        return C + f * (1.15 * x - 0.04), C + f * (1.15 * y + 0.05)  # The raven fills the disc.

    def line(points, fill, width):
        ends = [at(*p) for p in points]
        d.line(ends, fill=fill, width=width, joint="curve")
        for x, y in (ends[0], ends[-1]):
            circle(x, y, width / 2, fill=fill)

    def shape(points, fill=BLACK):
        d.polygon([at(*p) for p in points], fill=fill)

    # The branch, with a leaf.
    line(curve((-0.52, 0.48), (0, 0.42), (0.54, 0.49)), BLACK, 50)
    shape(curve((0.34, 0.47), (0.38, 0.31), (0.54, 0.29)) + curve((0.54, 0.29), (0.52, 0.47), (0.34, 0.47)))
    # The body, from the nape down the back to the tail, and up the belly to the throat; then the head.
    shape(curve((0.18, -0.5), (-0.02, -0.46), (-0.1, -0.2)) + curve((-0.1, -0.2), (-0.3, 0), (-0.62, 0.34))
          + [(-0.5, 0.38), (-0.42, 0.33)] + curve((-0.36, 0.33), (-0.2, 0.3), (-0.08, 0.28))
          + curve((-0.08, 0.28), (0.3, 0.34), (0.38, -0.02)) + curve((0.38, -0.02), (0.42, -0.2), (0.38, -0.36)))
    circle(*at(0.22, -0.4), f * 0.2, fill=BLACK)
    # The beak, open: it tells.
    shape(curve((0.3, -0.54), (0.52, -0.54), (0.72, -0.4)) + [(0.36, -0.39)])
    shape([(0.34, -0.37)] + curve((0.6, -0.33), (0.5, -0.26), (0.32, -0.27)))
    circle(*at(0.25, -0.43), f * 0.055, fill=CREAM)
    circle(*at(0.25, -0.43), f * 0.025, fill=BLACK)
    # The wing and its feathers, and the breast's.
    line(curve((0.08, -0.12), (0.26, 0.14), (-0.12, 0.2)) + curve((-0.12, 0.2), (-0.3, 0.24), (-0.44, 0.27)), CREAM, 24)
    line(curve((0.02, -0.08), (-0.2, 0.06), (-0.42, 0.24)), CREAM, 24)
    for k in range(3):
        x, y = -0.07 * k, 0.04 * k
        line(curve((0.06 + x, 0.02 + y), (-0.08 + x, 0.1 + y), (-0.26 + x, 0.16 + y * 0.75)), CREAM, 16)
        line(curve((0.2 + 0.03 * k, -0.19 + 0.09 * k), (0.26, -0.15 + 0.09 * k), (0.33, -0.19 + 0.09 * k)), CREAM, 16)
    for x in (0.04, 0.18):
        line([(x, 0.26), (x + 0.02, 0.44)], BLACK, 38)
        line([(x - 0.05, 0.445), (x + 0.1, 0.445)], BLACK, 38)

    # A little unevenness, as fired clay has.
    random.seed(7)
    small = Image.new("L", (S // 16, S // 16))
    small.putdata([random.randint(112, 144) for _ in range((S // 16) ** 2)])
    texture = small.resize((S, S), Image.BICUBIC).filter(ImageFilter.GaussianBlur(6))
    light = Image.composite(Image.new("RGB", (S, S), "white"), Image.new("RGB", (S, S), "black"), texture)
    out = Image.blend(im.convert("RGB"), light, 0.045)
    out.putalpha(im.getchannel("A"))
    return out


def font():
    for size in range(200, 900):
        f = ImageFont.truetype(FONT, size)
        _, top, _, bottom = f.getbbox("R", anchor="ls")
        if bottom - top >= CAP * K:
            return f


def square():
    """The first C as three sides of a square, its upright thick and the other two thin, as a Π's are."""
    wide, thick, thin, top = 82, 21, 13, BASE - CAP
    im = Image.new("L", (wide, H), 0)
    d = ImageDraw.Draw(im)
    for box in ((0, top, thick - 1, BASE - 1), (0, top, wide - 1, top + thin - 1), (0, BASE - thin, wide - 1, BASE - 1)):
        d.rectangle(box, fill=255)
    return im


def glyph(ch, f):
    im = Image.new("L", (400 * K, H * K), 0)
    ImageDraw.Draw(im).text((100 * K, BASE * K), ch, font=f, fill=255, anchor="ls")
    left, _, right, _ = im.getbbox()
    im = im.crop((left // K * K, 0, ((right - 1) // K + 1) * K, H * K))
    return im.resize((im.width // K, H), Image.LANCZOS)


def inked(alpha):
    im = Image.new("RGBA", alpha.size, INK + (0,))
    im.putalpha(alpha)
    return im


def main():
    f = font()
    letters, x, spans = [square()] + [glyph(ch, f) for ch in "RONICA"], START, []
    for g in letters:
        spans.append((x, g))
        x += g.width + GAP - 1
    end = spans[-1][0] + letters[-1].width - 1
    alpha = Image.new("L", (end + 5, H), 0)
    for x, g in spans:
        alpha.paste(g, (x, 0))
    ImageDraw.Draw(alpha).rectangle((START - 2, 137, end + 3, 145), fill=255)
    title = inked(alpha)
    icon = raven()
    title.alpha_composite(icon.resize((153, H), Image.LANCZOS))
    title.save(HERE / "cronica-title.png")
    icon.resize((600, 600), Image.LANCZOS).save(HERE / "tools" / "icon-raven.png")
    inked(letters[0].crop((0, letters[0].getbbox()[1], letters[0].width, letters[0].getbbox()[3]))).save(
        HERE / "cronica-c.png")
    return title.size


if __name__ == "__main__":
    print(main())
