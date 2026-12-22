#!/usr/bin/env python3
"""A happy corgi astronaut slurping ramen in zero gravity.

Pure standard library: hand-rolled rasteriser (scanline fills, thick
strokes, alpha blending) rendered at 2x and box-downsampled for
anti-aliasing, then encoded as PNG with zlib + struct.
Writes /output/entry.png, falling back to ./entry.png.
"""
import math
import os
import random
import struct
import zlib

W = H = 1024
SS = 2                      # supersampling factor
CW, CH = W * SS, H * SS    # canvas size


def hexrgb(s):
    return (int(s[1:3], 16), int(s[3:5], 16), int(s[5:7], 16))


class Canvas:
    def __init__(self):
        self.px = bytearray(CW * CH * 3)
        self.clip = None    # (cx, cy, r) in canvas coords, or None

    # -- low level -----------------------------------------------------
    def _span(self, y, x0, x1, col, alpha):
        if y < 0 or y >= CH:
            return
        if self.clip is not None:
            cx, cy, r = self.clip
            dy = y - cy
            if abs(dy) >= r:
                return
            half = math.sqrt(r * r - dy * dy)
            x0 = max(x0, int(cx - half))
            x1 = min(x1, int(cx + half))
        x0 = max(x0, 0)
        x1 = min(x1, CW - 1)
        if x1 < x0:
            return
        base = (y * CW + x0) * 3
        n = x1 - x0 + 1
        if alpha >= 255:
            self.px[base:base + n * 3] = bytes(col) * n
        else:
            a = alpha / 255.0
            ia = 1.0 - a
            r, g, b = col
            px = self.px
            for i in range(base, base + n * 3, 3):
                px[i] = int(px[i] * ia + r * a)
                px[i + 1] = int(px[i + 1] * ia + g * a)
                px[i + 2] = int(px[i + 2] * ia + b * a)

    # -- shapes (coords in 1024-space) ---------------------------------
    def rect(self, x, y, w, h, col, alpha=255):
        for yy in range(int(y * SS), int((y + h) * SS)):
            self._span(yy, int(x * SS), int((x + w) * SS) - 1, col, alpha)

    def ellipse(self, cx, cy, rx, ry, col, alpha=255):
        cx, cy, rx, ry = cx * SS, cy * SS, rx * SS, ry * SS
        for yy in range(int(cy - ry), int(cy + ry) + 1):
            t = (yy - cy) / ry
            if abs(t) >= 1:
                continue
            half = rx * math.sqrt(1 - t * t)
            self._span(yy, int(cx - half), int(cx + half), col, alpha)

    def circle(self, cx, cy, r, col, alpha=255):
        self.ellipse(cx, cy, r, r, col, alpha)

    def poly(self, pts, col, alpha=255):
        pts = [(x * SS, y * SS) for x, y in pts]
        ys = [p[1] for p in pts]
        for yy in range(int(min(ys)), int(max(ys)) + 1):
            nodes = []
            for i in range(len(pts)):
                x1, y1 = pts[i]
                x2, y2 = pts[(i + 1) % len(pts)]
                if (y1 <= yy < y2) or (y2 <= yy < y1):
                    nodes.append(x1 + (yy - y1) * (x2 - x1) / (y2 - y1))
            nodes.sort()
            for i in range(0, len(nodes) - 1, 2):
                self._span(yy, int(nodes[i]), int(nodes[i + 1]), col, alpha)

    def blob(self, cx, cy, rx, ry, col, alpha=255, wobble=0.0, phase=0.0,
             rot=0.0):
        """Organic closed shape: ellipse with sinusoidal radius wobble."""
        pts = []
        for i in range(72):
            a = 2 * math.pi * i / 72
            k = 1.0 + wobble * math.sin(3 * a + phase)
            x, y = rx * k * math.cos(a), ry * k * math.sin(a)
            xr = x * math.cos(rot) - y * math.sin(rot)
            yr = x * math.sin(rot) + y * math.cos(rot)
            pts.append((cx + xr, cy + yr))
        self.poly(pts, col, alpha)

    def line(self, x1, y1, x2, y2, width, col, alpha=255):
        dist = math.hypot(x2 - x1, y2 - y1)
        steps = max(2, int(dist * SS / max(1.0, width * SS * 0.35)))
        for i in range(steps + 1):
            t = i / steps
            self.circle(x1 + (x2 - x1) * t, y1 + (y2 - y1) * t,
                        width / 2, col, alpha)

    def path(self, pts, width, col, alpha=255):
        for i in range(len(pts) - 1):
            self.line(pts[i][0], pts[i][1], pts[i + 1][0], pts[i + 1][1],
                      width, col, alpha)

    def arc(self, cx, cy, r, a0, a1, width, col, alpha=255):
        steps = max(8, int(abs(a1 - a0) * r * SS / 4))
        prev = None
        for i in range(steps + 1):
            a = a0 + (a1 - a0) * i / steps
            p = (cx + r * math.cos(a), cy + r * math.sin(a))
            if prev:
                self.line(prev[0], prev[1], p[0], p[1], width, col, alpha)
            prev = p

    def ring(self, cx, cy, r, width, col, alpha=255):
        self.arc(cx, cy, r, 0, 2 * math.pi, width, col, alpha)

    # -- finish --------------------------------------------------------
    def downsample(self):
        out = bytearray(W * H * 3)
        px = self.px
        for y in range(H):
            row0 = (2 * y) * CW * 3
            row1 = (2 * y + 1) * CW * 3
            obase = y * W * 3
            for x in range(W):
                i0 = row0 + 6 * x
                i1 = row1 + 6 * x
                o = obase + 3 * x
                out[o] = (px[i0] + px[i0 + 3] + px[i1] + px[i1 + 3]) >> 2
                out[o + 1] = (px[i0 + 1] + px[i0 + 4] + px[i1 + 1]
                              + px[i1 + 4]) >> 2
                out[o + 2] = (px[i0 + 2] + px[i0 + 5] + px[i1 + 2]
                              + px[i1 + 5]) >> 2
        return bytes(out)


def write_png(path, rgb):
    raw = bytearray()
    stride = W * 3
    for y in range(H):
        raw.append(0)
        raw += rgb[y * stride:(y + 1) * stride]

    def chunk(tag, data):
        c = struct.pack(">I", len(data)) + tag + data
        return c + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    png = (b"\x89PNG\r\n\x1a\n"
           + chunk(b"IHDR", struct.pack(">IIBBBBB", W, H, 8, 2, 0, 0, 0))
           + chunk(b"IDAT", zlib.compress(bytes(raw), 9))
           + chunk(b"IEND", b""))
    with open(path, "wb") as f:
        f.write(png)
    return len(png)


# palette -----------------------------------------------------------------
INK = hexrgb("#2b2135")
SPACE_TOP = hexrgb("#0b1030")
SPACE_BOT = hexrgb("#2a1b4d")
NEBULA = hexrgb("#5b3a8e")
NEBULA2 = hexrgb("#1f5f7a")
METAL = hexrgb("#9fb4c7")
METAL_D = hexrgb("#5d7285")
METAL_L = hexrgb("#d7e6f2")
EARTH = hexrgb("#2f7fd0")
EARTH_D = hexrgb("#1d5fa8")
LAND = hexrgb("#4caf6d")
LAND2 = hexrgb("#8fce62")
CLOUD = hexrgb("#ffffff")
FUR = hexrgb("#e8913a")
FUR_D = hexrgb("#c96f22")
CREAM = hexrgb("#fff3e0")
PINK = hexrgb("#f7a8b8")
BLUSH = hexrgb("#ff9d9d")
SUIT = hexrgb("#f4f7fb")
SUIT_SH = hexrgb("#c9d6e4")
RED = hexrgb("#e84a4a")
TEAL = hexrgb("#2bb3a3")
GOLD = hexrgb("#f5b93f")
BROTH = hexrgb("#f2a541")
NOODLE = hexrgb("#ffd873")
NOODLE_D = hexrgb("#e8a83e")
BOWL = hexrgb("#d63c3c")
BOWL_D = hexrgb("#a82626")
WOOD = hexrgb("#8a5a33")
GLASS = hexrgb("#bfe6ff")


def outlined_blob(c, cx, cy, rx, ry, col, wobble=0.0, phase=0.0, rot=0.0,
                  outline=7):
    c.blob(cx, cy, rx + outline, ry + outline, INK, wobble=wobble,
           phase=phase, rot=rot)
    c.blob(cx, cy, rx, ry, col, wobble=wobble, phase=phase, rot=rot)


def draw_background(c):
    for y in range(H):
        t = y / H
        col = tuple(int(SPACE_TOP[i] + (SPACE_BOT[i] - SPACE_TOP[i]) * t)
                    for i in range(3))
        c.rect(0, y, W, 1, col)
    # nebula washes
    for (x, y, r, col, a) in [(150, 880, 300, NEBULA, 46),
                              (920, 140, 260, NEBULA2, 42),
                              (880, 920, 240, NEBULA, 36),
                              (90, 120, 200, NEBULA2, 30)]:
        for k in range(5, 0, -1):
            c.circle(x, y, r * k / 5, col, a // 2)
    rng = random.Random(42)
    for _ in range(340):
        x, y = rng.uniform(0, W), rng.uniform(0, H)
        r = rng.choice([1.2, 1.6, 2.2, 3.0])
        c.circle(x, y, r, CLOUD, rng.randint(90, 255))
    for _ in range(26):                     # sparkle crosses
        x, y = rng.uniform(20, W - 20), rng.uniform(20, H - 20)
        s = rng.uniform(6, 13)
        c.line(x - s, y, x + s, y, 2.4, CLOUD, 200)
        c.line(x, y - s, x, y + s, 2.4, CLOUD, 200)
        c.circle(x, y, 2.6, CLOUD, 255)


def draw_porthole(c):
    cx, cy, r = 292, 322, 252
    # wall panel hint
    c.circle(cx, cy, r + 46, hexrgb("#3a4468"), 120)
    # Earth + space inside, clipped to the glass
    c.clip = (cx * SS, cy * SS, r * SS)
    c.circle(cx, cy, r, hexrgb("#071228"))
    rng = random.Random(7)
    for _ in range(90):
        c.circle(rng.uniform(cx - r, cx + r), rng.uniform(cy - r, cy + r),
                 rng.choice([1.4, 2.0, 2.8]), CLOUD, rng.randint(120, 255))
    ex, ey, er = cx - 60, cy + 190, 300        # Earth low in the window
    c.circle(ex, ey, er, EARTH)
    c.circle(ex - 70, ey - 90, er * 0.82, EARTH_D, 90)   # shading wash
    for (x, y, rx, ry, col, ph) in [
            (ex - 120, ey - 150, 95, 55, LAND, 0.5),
            (ex + 60, ey - 190, 80, 46, LAND2, 2.1),
            (ex + 150, ey - 90, 70, 60, LAND, 4.0),
            (ex - 30, ey - 70, 60, 38, LAND2, 1.2),
            (ex - 190, ey - 60, 55, 42, LAND, 3.3)]:
        c.blob(x, y, rx, ry, col, wobble=0.22, phase=ph)
    for (x, y, s) in [(ex - 150, ey - 190, 1.0), (ex + 40, ey - 152, 1.25),
                      (ex + 175, ey - 172, 0.8), (ex - 60, ey - 104, 0.9),
                      (ex + 120, ey - 58, 1.0), (ex - 200, ey - 120, 0.7)]:
        for (dx, dy, rx, ry) in [(-46, 4, 42, 15), (-14, -8, 40, 19),
                                 (20, -6, 38, 17), (48, 5, 34, 13)]:
            c.ellipse(x + dx * s, y + dy * s, rx * s, ry * s, CLOUD, 205)
    c.arc(ex, ey, er - 4, math.pi * 1.05, math.pi * 1.95, 10,
          hexrgb("#8fd4ff"), 230)               # atmosphere rim
    c.ellipse(cx - 95, cy - 120, 130, 52, CLOUD, 34)   # glass glare
    c.clip = None
    # metal rim + bolts
    c.ring(cx, cy, r + 16, 34, METAL)
    c.ring(cx, cy, r + 30, 5, METAL_L)
    c.ring(cx, cy, r + 2, 5, METAL_D)
    for i in range(12):
        a = 2 * math.pi * i / 12 + 0.13
        bx, by = cx + (r + 16) * math.cos(a), cy + (r + 16) * math.sin(a)
        c.circle(bx, by, 10, METAL_D)
        c.circle(bx - 3, by - 3, 4, METAL_L)


def draw_corgi(c):
    hx, hy = 648, 372          # head centre
    # ---- tail: fluffy nub poking out behind the suit
    outlined_blob(c, 874, 788, 46, 52, CREAM, wobble=0.16, phase=1.0)
    c.blob(862, 764, 24, 22, FUR, wobble=0.16, phase=1.0)
    # ---- legs: short, floating, bent
    for (x1, y1, x2, y2, bx, by, rot) in [
            (560, 838, 500, 920, 478, 946, -0.5),
            (742, 838, 812, 906, 842, 928, 0.45)]:
        c.line(x1, y1, x2, y2, 74, INK)
        c.line(x1, y1, x2, y2, 60, SUIT)
        c.line(x1, y1, x2, y2, 60, SUIT_SH, 0)  # keep palette referenced
        outlined_blob(c, bx, by, 52, 36, RED, rot=rot)      # boot
        c.blob(bx, by - 14, 40, 16, hexrgb("#ff7a6b"), rot=rot)
    # ---- torso suit
    outlined_blob(c, 648, 700, 205, 205, SUIT, wobble=0.03, phase=0.6)
    c.blob(648, 760, 165, 140, SUIT_SH, alpha=110, wobble=0.03, phase=0.6)
    c.blob(648, 688, 178, 178, SUIT, wobble=0.03, phase=0.6)
    # belly / chest panel
    outlined_blob(c, 648, 716, 96, 84, hexrgb("#e8f0f8"), outline=5)
    for (x, y, col) in [(600, 690, RED), (648, 682, TEAL), (696, 690, GOLD)]:
        c.circle(x, y, 17, INK)
        c.circle(x, y, 13, col)
        c.circle(x - 4, y - 4, 4, CLOUD, 220)
    c.rect(596, 724, 104, 16, METAL_D)
    c.rect(596, 724, 66, 16, TEAL)
    for i in range(4):
        c.circle(612 + i * 26, 764, 7, METAL_D)
    # mission patch
    c.circle(796, 756, 34, INK)
    c.circle(796, 756, 29, hexrgb("#274b8f"))
    c.circle(796, 764, 15, EARTH)
    c.blob(790, 760, 9, 6, LAND, wobble=0.3)
    c.circle(810, 742, 4, GOLD)
    c.arc(796, 756, 22, math.pi * 1.15, math.pi * 1.75, 4, GOLD)
    # suit stripes + hose
    c.arc(648, 700, 196, math.pi * 0.18, math.pi * 0.42, 16, RED, 235)
    hose = [(520 + 26 * math.sin(i / 3.2), 600 + i * 22) for i in range(9)]
    c.path(hose, 30, INK)
    c.path(hose, 20, METAL)
    for i in range(1, 9):
        c.circle(hose[i][0], hose[i][1], 11, METAL_D, 160)

    # ---- arms (behind bowl / chopsticks, paws added later)
    c.line(492, 640, 408, 724, 78, INK)          # left arm to bowl
    c.line(492, 640, 408, 724, 64, SUIT)
    c.line(806, 628, 884, 540, 78, INK)          # right arm raised
    c.line(806, 628, 884, 540, 64, SUIT)
    c.arc(884, 540, 34, 0, 2 * math.pi, 12, RED)  # cuff stripe hint

    # ---- ears (big corgi ears, inside helmet)
    for (pts, inner) in [
            ([(520, 300), (452, 108), (612, 196)], [(522, 272), (486, 160),
                                                   (578, 212)]),
            ([(776, 300), (848, 112), (688, 196)], [(776, 272), (816, 164),
                                                   (722, 212)])]:
        c.poly([(x, y + 8) for x, y in pts], INK)
        c.poly(pts, FUR)
        c.poly(inner, PINK)
    # ---- head
    outlined_blob(c, hx, hy, 196, 178, FUR, wobble=0.02, phase=2.0)
    c.blob(hx - 118, hy + 66, 74, 62, FUR_D, alpha=70, wobble=0.1)
    c.blob(hx + 118, hy + 66, 74, 62, FUR_D, alpha=70, wobble=0.1)
    # white blaze + muzzle
    c.poly([(hx - 26, hy - 168), (hx + 26, hy - 168), (hx + 40, hy + 30),
            (hx - 40, hy + 30)], CREAM)
    c.ellipse(hx, hy - 166, 26, 16, CREAM)
    outlined_blob(c, hx, hy + 92, 118, 82, CREAM, wobble=0.04, phase=0.4,
                  outline=5)
    # eyes: happy, shiny
    for ex in (hx - 92, hx + 92):
        c.ellipse(ex, hy - 28, 27, 34, INK)
        c.circle(ex - 8, hy - 42, 10, CLOUD)
        c.circle(ex + 9, hy - 16, 5, CLOUD, 230)
        c.arc(ex, hy - 66, 30, math.pi * 1.15, math.pi * 1.7, 9, FUR_D)
    # blush
    c.ellipse(hx - 142, hy + 52, 34, 19, BLUSH, 170)
    c.ellipse(hx + 142, hy + 52, 34, 19, BLUSH, 170)
    # nose
    outlined_blob(c, hx, hy + 52, 34, 24, INK, outline=0)
    c.ellipse(hx - 11, hy + 43, 12, 7, hexrgb("#6b5a72"))
    # open happy mouth + tongue (noodles land here)
    c.blob(hx + 6, hy + 118, 52, 40, hexrgb("#7a2e35"), wobble=0.05)
    c.blob(hx + 8, hy + 140, 34, 24, hexrgb("#ff8fa3"), wobble=0.08,
           phase=2.0)
    c.line(hx + 8, hy + 124, hx + 8, hy + 152, 5, hexrgb("#e56b84"))
    c.blob(hx - 34, hy + 96, 16, 10, CLOUD)      # little fang
    # freckle dots
    for (x, y) in [(hx - 66, hy + 84), (hx - 48, hy + 96),
                   (hx + 66, hy + 84), (hx + 50, hy + 98)]:
        c.circle(x, y, 4, FUR_D, 200)

    # ---- helmet dome over everything on the head
    c.circle(hx, hy - 6, 262, GLASS, 30)
    c.arc(hx, hy - 6, 262, math.pi * 0.95, math.pi * 2.05, 9,
          hexrgb("#dff4ff"), 235)
    c.arc(hx, hy - 6, 262, math.pi * 0.12, math.pi * 0.62, 9,
          hexrgb("#9fd0ee"), 200)
    c.arc(hx - 60, hy - 96, 168, math.pi * 1.12, math.pi * 1.44, 13,
          CLOUD, 95)                              # dome highlight
    c.arc(hx + 150, hy + 120, 120, math.pi * -0.15, math.pi * 0.3, 12,
          CLOUD, 70)
    # neck ring
    c.ellipse(hx, hy + 196, 168, 40, INK)
    c.ellipse(hx, hy + 192, 168, 40, METAL)
    c.ellipse(hx, hy + 182, 150, 30, METAL_L)
    for i in range(7):
        bx = hx - 120 + i * 40
        c.circle(bx, hy + 196, 7, METAL_D)
    # headlamp + antenna on helmet
    c.circle(hx + 238, hy - 150, 20, INK)
    c.circle(hx + 238, hy - 150, 15, GOLD)
    c.circle(hx + 233, hy - 155, 5, CLOUD)
    c.line(hx - 210, hy - 168, hx - 268, hy - 258, 8, METAL_D)
    c.circle(hx - 272, hy - 264, 14, RED)
    c.circle(hx - 277, hy - 269, 5, CLOUD, 230)


def wavy(c, x1, y1, x2, y2, amp, waves, width, col, alpha=255, phase=0.0):
    pts = []
    dx, dy = x2 - x1, y2 - y1
    dist = math.hypot(dx, dy)
    nx, ny = -dy / dist, dx / dist
    for i in range(41):
        t = i / 40
        off = amp * math.sin(phase + t * waves * 2 * math.pi) * math.sin(
            math.pi * t)
        pts.append((x1 + dx * t + nx * off, y1 + dy * t + ny * off))
    c.path(pts, width, col, alpha)


def draw_ramen(c):
    bx, by = 392, 742            # bowl centre
    mouth = (660, 492)
    tip = (838, 452)             # chopstick tips holding the noodle bundle
    paw = (892, 536)
    # lifted noodles: bowl -> chopstick tips -> mouth (the slurp!)
    for i, (off, col, w) in enumerate([(-16, NOODLE_D, 11), (-6, NOODLE, 12),
                                       (4, NOODLE, 12), (14, NOODLE_D, 10)]):
        wavy(c, bx + 30 + off, by - 58, tip[0] + off // 2, tip[1] + 26,
             17, 3.2, w, col, phase=i * 1.7)
    for i, (off, col) in enumerate([(-10, NOODLE), (0, NOODLE_D),
                                    (10, NOODLE)]):
        wavy(c, tip[0] + off // 2, tip[1] + 20, mouth[0] + off, mouth[1],
             13, 2.4, 11, col, phase=i * 2.3)
    # a stray noodle loop floating free (zero-G!)
    for (rr, col, w, ph) in [(1.0, NOODLE_D, 9, 0.0), (0.78, NOODLE, 8, 1.3),
                             (0.55, NOODLE, 7, 2.6)]:
        loop = [(300 + 62 * rr * math.cos(a)
                 + 7 * math.sin(3 * a + ph),
                 512 + 44 * rr * math.sin(a) + 5 * math.cos(2 * a + ph))
                for a in [i * 2 * math.pi / 44 for i in range(45)]]
        c.path(loop, w, col)
    wavy(c, 356, 548, 430, 640, 14, 2.0, 9, NOODLE, phase=1.0)
    # slurp motion arcs by the mouth
    for rr in (34, 52):
        c.arc(mouth[0] + 66, mouth[1] - 6, rr, math.pi * -0.42,
              math.pi * 0.30, 6, CLOUD, 150)
    # broth droplets + peas drifting
    for (x, y, r) in [(560, 560, 13), (612, 606, 9), (726, 560, 11),
                      (772, 620, 8), (500, 640, 8), (262, 640, 10),
                      (940, 700, 9), (180, 470, 8)]:
        c.circle(x, y, r, BROTH, 235)
        c.circle(x - r * 0.35, y - r * 0.35, r * 0.32, CLOUD, 220)
    for (x, y) in [(596, 522), (748, 512), (452, 586), (884, 640)]:
        c.circle(x, y, 11, hexrgb("#57b84c"))
        c.circle(x - 4, y - 4, 4, hexrgb("#a8e063"))
    # carrot stars
    for (x, y) in [(520, 486), (806, 700)]:
        star = []
        for i in range(10):
            a = -math.pi / 2 + i * math.pi / 5
            rr = 20 if i % 2 == 0 else 9
            star.append((x + rr * math.cos(a), y + rr * math.sin(a)))
        c.poly(star, hexrgb("#ff8c42"))
    # ---- bowl
    c.poly([(bx - 138, by - 44), (bx + 138, by - 44), (bx + 92, by + 74),
            (bx - 92, by + 74)], INK)
    c.poly([(bx - 130, by - 50), (bx + 130, by - 50), (bx + 86, by + 66),
            (bx - 86, by + 66)], BOWL)
    c.ellipse(bx, by + 78, 62, 16, INK)          # foot
    c.ellipse(bx, by + 72, 62, 16, BOWL_D)
    c.arc(bx, by - 118, 128, math.pi * 0.22, math.pi * 0.78, 9, GOLD, 220)
    for i in range(5):                            # bowl pattern dots
        c.circle(bx - 72 + i * 36, by + 34, 8, CLOUD, 200)
    # broth surface + toppings
    c.ellipse(bx, by - 52, 134, 40, INK)
    c.ellipse(bx, by - 54, 130, 38, BROTH)
    c.ellipse(bx - 30, by - 60, 84, 24, hexrgb("#ffc46b"), 200)
    for i in range(6):                            # noodle swirls in broth
        a = i * 1.15
        c.arc(bx + 58 * math.cos(a), by - 54 + 16 * math.sin(a), 20,
              a, a + 4.2, 8, NOODLE)
    # egg half
    c.ellipse(bx - 72, by - 66, 34, 24, CLOUD)
    c.circle(bx - 72, by - 68, 14, hexrgb("#ff9f2e"))
    c.circle(bx - 77, by - 73, 5, hexrgb("#ffc46b"))
    # narutomaki swirl
    c.circle(bx + 78, by - 62, 24, CLOUD)
    c.arc(bx + 78, by - 62, 13, 0, 4.6, 7, PINK)
    c.circle(bx + 78, by - 62, 5, PINK)
    # spring onions
    for (x, y) in [(bx - 14, by - 78), (bx + 22, by - 44), (bx - 108, by - 48),
                   (bx + 40, by - 76)]:
        c.ring(x, y, 8, 5, hexrgb("#57b84c"))
    # steam curls (drifting sideways in zero-G)
    for (x, y, ph) in [(bx - 60, by - 110, 0.0), (bx + 6, by - 124, 2.0),
                       (bx + 66, by - 108, 4.0)]:
        wavy(c, x, y, x - 26, y - 66, 11, 1.4, 8, CLOUD, alpha=78, phase=ph)
    # ---- chopsticks + paws on top
    c.line(paw[0] + 44, paw[1] - 34, tip[0] - 16, tip[1] - 14, 15, INK)
    c.line(paw[0] + 44, paw[1] - 34, tip[0] - 16, tip[1] - 14, 9, WOOD)
    c.line(paw[0] + 20, paw[1] + 40, tip[0] + 6, tip[1] + 30, 15, INK)
    c.line(paw[0] + 20, paw[1] + 40, tip[0] + 6, tip[1] + 30, 9, WOOD)
    outlined_blob(c, paw[0], paw[1], 46, 42, SUIT, wobble=0.06)   # right glove
    for i in range(3):
        c.arc(paw[0] - 22 + i * 20, paw[1] + 18, 12, math.pi * 0.1,
              math.pi * 0.9, 5, SUIT_SH)
    outlined_blob(c, bx - 118, by + 22, 44, 40, SUIT, wobble=0.06)  # left glove
    for i in range(3):
        c.arc(bx - 140 + i * 20, by + 40, 11, math.pi * 0.1,
              math.pi * 0.9, 5, SUIT_SH)


def draw_foreground(c):
    # floating spoon + a tiny flag patch of sparkles near the bottom
    c.line(150, 820, 214, 892, 16, INK)
    c.line(150, 820, 214, 892, 10, METAL)
    c.ellipse(138, 806, 30, 22, INK)
    c.ellipse(138, 806, 25, 17, METAL_L)
    c.ellipse(132, 800, 13, 8, CLOUD)
    # soft vignette
    for k in range(5):
        c.ring(512, 512, 772 - k * 30, 34, hexrgb("#05081c"), 13)


def main():
    c = Canvas()
    draw_background(c)
    draw_porthole(c)
    draw_corgi(c)
    draw_ramen(c)
    draw_foreground(c)
    rgb = c.downsample()
    try:
        os.makedirs("/output", exist_ok=True)
        path = "/output/entry.png"
        size = write_png(path, rgb)
    except OSError:
        path = os.path.join(os.getcwd(), "entry.png")
        size = write_png(path, rgb)
    print(f"wrote {path} ({size} bytes, {W}x{H})")


if __name__ == "__main__":
    main()
