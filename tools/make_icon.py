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
OBSIDIAN, SLATE, CYAN = (19, 21, 27, 255), (32, 37, 48, 255), (56, 212, 235, 255)
SS = 4  # draw big, scale down: smooth edges


def _draw_vector_test_label(d, cx, cy, u, color):
    """Draw crisp vector block letters 'TEST' centered at (cx, cy) so no external font file is required."""
    sw = max(2, int(round(9.5 * u)))
    h = 44.0 * u
    w_ch = 28.0 * u
    gap = 12.0 * u
    total_w = 4 * w_ch + 3 * gap
    x_start = cx - total_w / 2.0
    y_top = cy - h / 2.0
    y_mid = cy
    y_bot = cy + h / 2.0

    def seg(x1, y1, x2, y2):
        d.line([(x1, y1), (x2, y2)], fill=color, width=sw)
        r = sw / 2.0
        for px, py in ((x1, y1), (x2, y2)):
            d.ellipse([px - r, py - r, px + r, py + r], fill=color)

    # 1. T
    x = x_start
    seg(x, y_top, x + w_ch, y_top)
    seg(x + w_ch / 2.0, y_top, x + w_ch / 2.0, y_bot)
    # 2. E
    x += w_ch + gap
    seg(x, y_top, x, y_bot)
    seg(x, y_top, x + w_ch, y_top)
    seg(x, y_mid, x + w_ch * 0.82, y_mid)
    seg(x, y_bot, x + w_ch, y_bot)
    # 3. S
    x += w_ch + gap
    seg(x, y_top, x + w_ch, y_top)
    seg(x, y_top, x, y_mid)
    seg(x, y_mid, x + w_ch, y_mid)
    seg(x + w_ch, y_mid, x + w_ch, y_bot)
    seg(x, y_bot, x + w_ch, y_bot)
    # 4. T
    x += w_ch + gap
    seg(x, y_top, x + w_ch, y_top)
    seg(x + w_ch / 2.0, y_top, x + w_ch / 2.0, y_bot)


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


def draw_test(size=1024):
    """Dark Obsidian Test Environment icon (Search FX Test.app): exact same 1:1 logo & geometry as Production,
    in contrasting Obsidian + Cyan shadow + Gold/Cyan waveform colors."""
    S = size * SS
    im = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    u = S / 1024.0
    # Exact 1:1 geometry with draw(): 812 px square at (92, 88), radius 182, shadow 30, border 30
    x0, y0, side, rad, sh, bw = 92 * u, 88 * u, 812 * u, 182 * u, 30 * u, 30 * u
    d.rounded_rectangle([x0 + sh, y0 + sh, x0 + side + sh, y0 + side + sh], rad, fill=CYAN)
    d.rounded_rectangle([x0, y0, x0 + side, y0 + side], rad, fill=YELLOW)
    d.rounded_rectangle([x0 + bw, y0 + bw, x0 + side - bw, y0 + side - bw], rad - bw, fill=OBSIDIAN)

    k = side * 0.70 / 40.0
    ox, oy = x0 + side * 0.15, y0 + side * 0.15

    def P(x, y):
        return (ox + x * k, oy + y * k)

    def line(a, b, w, col=YELLOW):
        d.line([P(*a), P(*b)], fill=col, width=int(w * k))
        r = w * k / 2.0
        for (x, y) in (a, b):
            cx, cy = P(x, y)
            d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=col)

    line((25.5, 25.5), (35, 35), 4.5, YELLOW)
    cx, cy = P(17, 17)
    r_out, r_in = (11.5 + 1.5) * k, (11.5 - 1.5) * k
    d.ellipse([cx - r_out, cy - r_out, cx + r_out, cy + r_out], fill=YELLOW)
    d.ellipse([cx - r_in, cy - r_in, cx + r_in, cy + r_in], fill=SLATE)
    w = 2.4 * k
    bars = (
        (11, 17, 17, CYAN),
        (14, 13, 21, CYAN),
        (17, 10.5, 23.5, YELLOW),
        (20, 14, 20, CYAN),
        (23, 16.5, 17.5, CYAN),
    )
    for x, y1, y2, bcol in bars:
        (ax, ay), (_, by) = P(x, y1), P(x, y2)
        d.rounded_rectangle([ax - w / 2, ay - w / 2, ax + w / 2, by + w / 2], w / 2, fill=bcol)
    return im.resize((size, size), Image.LANCZOS)


def main():
    os.makedirs(OUT, exist_ok=True)
    icon_sizes = [(16, 16), (32, 32), (64, 64), (128, 128), (256, 256), (512, 512), (1024, 1024)]
    big = draw(1024)
    big.save(os.path.join(OUT, "SearchFX-1024.png"))
    big.save(os.path.join(OUT, "SearchFX.icns"), sizes=icon_sizes)
    print("wrote", os.path.join(OUT, "SearchFX.icns"))

    test_big = draw_test(1024)
    test_big.save(os.path.join(OUT, "SearchFXTest-1024.png"))
    test_big.save(os.path.join(OUT, "SearchFXTest.icns"), sizes=icon_sizes)
    print("wrote", os.path.join(OUT, "SearchFXTest.icns"))


if __name__ == "__main__":
    main()
