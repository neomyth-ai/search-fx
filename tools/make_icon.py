#!/usr/bin/env python3
"""Draw the Search FX app icon (the in-app logo as a macOS icon) and write app/SearchFX.icns + a 1024 px PNG.

    python3 tools/make_icon.py          (needs Pillow)

The tile follows Apple's icon grid: an 824 px rounded square inside a 1024 px canvas, with the brand's hard
offset shadow. The mark inside is the same magnifier-with-waveform as the logo in the app's top bar."""
import os

from PIL import Image, ImageDraw

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(os.path.dirname(HERE), "app")
YELLOW, INK, RED, WHITE = (255, 210, 63, 255), (17, 17, 17, 255), (242, 72, 59, 255), (255, 255, 255, 255)
SS = 4  # draw big, scale down: smooth edges


def draw(size=1024):
    S = size * SS
    im = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    u = S / 1024.0
    # tile: 824 px square at (100, 100), radius 185; hard shadow down-right, thick ink border
    x0, y0, side, rad, sh, bw = 92 * u, 88 * u, 812 * u, 182 * u, 30 * u, 30 * u
    d.rounded_rectangle([x0 + sh, y0 + sh, x0 + side + sh, y0 + side + sh], rad, fill=RED)
    d.rounded_rectangle([x0, y0, x0 + side, y0 + side], rad, fill=INK)
    d.rounded_rectangle([x0 + bw, y0 + bw, x0 + side - bw, y0 + side - bw], rad - bw, fill=YELLOW)
    # the mark: the logo's 40x40 viewBox scaled into the tile
    k = side * 0.70 / 40.0
    ox, oy = x0 + side * 0.15, y0 + side * 0.15

    def P(x, y):
        return (ox + x * k, oy + y * k)

    def line(a, b, w):
        d.line([P(*a), P(*b)], fill=INK, width=int(w * k))
        r = w * k / 2.0
        for (x, y) in (a, b):
            cx, cy = P(x, y)
            d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=INK)

    line((25.5, 25.5), (35, 35), 4.5)                      # handle
    cx, cy = P(17, 17)
    r_out, r_in = (11.5 + 1.5) * k, (11.5 - 1.5) * k       # lens ring (stroke 3) with a white face
    d.ellipse([cx - r_out, cy - r_out, cx + r_out, cy + r_out], fill=INK)
    d.ellipse([cx - r_in, cy - r_in, cx + r_in, cy + r_in], fill=WHITE)
    w = 2.4 * k                                            # the waveform inside the lens: round-ended bars
    for x, y1, y2 in ((11, 17, 17), (14, 13, 21), (17, 10.5, 23.5), (20, 14, 20), (23, 16.5, 17.5)):
        (ax, ay), (_, by) = P(x, y1), P(x, y2)
        d.rounded_rectangle([ax - w / 2, ay - w / 2, ax + w / 2, by + w / 2], w / 2, fill=INK)
    return im.resize((size, size), Image.LANCZOS)


def main():
    os.makedirs(OUT, exist_ok=True)
    big = draw(1024)
    big.save(os.path.join(OUT, "SearchFX-1024.png"))
    big.save(os.path.join(OUT, "SearchFX.icns"), sizes=[(16, 16), (32, 32), (64, 64), (128, 128), (256, 256), (512, 512),
                                                         (1024, 1024)])
    print("wrote", os.path.join(OUT, "SearchFX.icns"))


if __name__ == "__main__":
    main()
