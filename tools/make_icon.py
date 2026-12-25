# -*- coding: utf-8 -*-
"""生成 CampusLink 品牌图标：assets/campuslink.ico（多尺寸）与预览 PNG。

用法（默认环境，需要 Pillow）：
  python tools/make_icon.py
"""
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "assets"
S = 1024  # 超采样画布


def lerp(a, b, t):
    return tuple(int(round(a[i] + (b[i] - a[i]) * t)) for i in range(3))


def squircle_mask(size, radius):
    m = Image.new("L", (size, size), 0)
    ImageDraw.Draw(m).rounded_rectangle([0, 0, size - 1, size - 1], radius=radius, fill=255)
    return m


def draw_arc_round(draw, cx, cy, r, start, end, width, fill):
    """粗弧线 + 圆端帽（PIL 的 arc 没端帽）。"""
    draw.arc([cx - r, cy - r, cx + r, cy + r], start=start, end=end, fill=fill, width=width)
    half = width / 2.0
    import math

    for ang in (start, end):
        rad = math.radians(ang)
        x = cx + r * math.cos(rad)
        y = cy + r * math.sin(rad)
        draw.ellipse([x - half, y - half, x + half, y + half], fill=fill)


def make_master() -> Image.Image:
    # 背景渐变：#2563EB（左上）→ #06B6D4（右下）
    grad = Image.new("RGB", (S, S), (0, 0, 0))
    px = grad.load()
    c1, c2 = (37, 99, 235), (6, 182, 212)
    for y in range(S):
        for x in range(S):
            t = min(1.0, max(0.0, (x * 0.45 + y * 0.75) / (S * 1.2)))
            px[x, y] = lerp(c1, c2, t)
    # 顶部柔光，提升质感
    shine = Image.new("L", (S, S), 0)
    sd = ImageDraw.Draw(shine)
    for y in range(420):
        a = int(46 * (1 - y / 420) ** 1.6)
        sd.line([(0, y), (S, y)], fill=a)
    white = Image.new("RGB", (S, S), (255, 255, 255))
    grad = Image.composite(white, grad, shine.split()[0].point(lambda a: int(a * 0.5)))

    # 圆角裁切（squircle）
    radius = int(S * 0.235)
    mask = squircle_mask(S, radius)
    icon = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    icon.paste(grad, (0, 0), mask)

    # Wi-Fi 信号弧（朝上）+ 圆点，白色
    d = ImageDraw.Draw(icon)
    cx, cy = int(S * 0.455), int(S * 0.725)
    w = int(S * 0.062)
    for r in (int(S * 0.150), int(S * 0.270), int(S * 0.390)):
        draw_arc_round(d, cx, cy, r, 225, 315, w, (255, 255, 255, 255))
    dot_r = int(S * 0.054)
    d.ellipse([cx - dot_r, cy - dot_r, cx + dot_r, cy + dot_r], fill=(255, 255, 255, 255))

    # 右下角小闪电徽标（≤32px 会省略，见 build_small）
    return icon


def add_badge(icon: Image.Image) -> Image.Image:
    """在 256 以上尺寸加「闪电」小徽标，表达一键秒连。"""
    layer = Image.new("RGBA", icon.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    cx, cy, r = int(S * 0.755), int(S * 0.745), int(S * 0.140)
    # 白色圆底 + 同色系描边隔离，避免与 Wi-Fi 弧粘连
    ring = int(S * 0.028)
    d.ellipse([cx - r - ring, cy - r - ring, cx + r + ring, cy + r + ring], fill=(14, 165, 233, 255))
    d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=(255, 255, 255, 255))
    # 闪电（蓝色 #1D4ED8）
    pts = [
        (cx + r * 0.10, cy - r * 0.66),
        (cx - r * 0.40, cy + r * 0.10),
        (cx - r * 0.02, cy + r * 0.10),
        (cx - r * 0.14, cy + r * 0.68),
        (cx + r * 0.40, cy - r * 0.12),
        (cx + r * 0.02, cy - r * 0.12),
    ]
    d.polygon(pts, fill=(29, 78, 216, 255))
    out = Image.alpha_composite(icon, layer)
    return out


def build_small(master: Image.Image, size: int) -> Image.Image:
    """小尺寸去掉徽标，避免糊成一团；加粗弧线保证 16px 可读。"""
    base = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    radius = int(S * 0.235)
    grad = master.resize((S, S))
    base.paste(grad, (0, 0), squircle_mask(S, radius))
    d = ImageDraw.Draw(base)
    cx, cy = S // 2, int(S * 0.775)
    w = int(S * 0.082)
    for r in (int(S * 0.180), int(S * 0.330), int(S * 0.470)):
        draw_arc_round(d, cx, cy, r, 225, 315, w, (255, 255, 255, 255))
    dot_r = int(S * 0.068)
    d.ellipse([cx - dot_r, cy - dot_r, cx + dot_r, cy + dot_r], fill=(255, 255, 255, 255))
    return base.resize((size, size), Image.LANCZOS).filter(ImageFilter.SMOOTH)


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    master = make_master()
    full = add_badge(master)

    # 大尺寸预览（256 / 512 png）
    for px in (512, 256, 128, 64, 32):
        img = full.resize((px, px), Image.LANCZOS)
        img.save(OUT / f"campuslink_{px}.png")

    # 小尺寸单独绘制
    small_16 = build_small(master, 16)
    small_24 = build_small(master, 24)
    small_32 = build_small(master, 32)
    small_16.save(OUT / "campuslink_16.png")
    small_32.save(OUT / "campuslink_32.png")

    frames = [
        small_16,
        small_24,
        small_32,
        full.resize((48, 48), Image.LANCZOS),
        full.resize((64, 64), Image.LANCZOS),
        full.resize((128, 128), Image.LANCZOS),
        full.resize((256, 256), Image.LANCZOS),
    ]
    ico = OUT / "campuslink.ico"
    frames[-1].save(ico, format="ICO", append_images=frames[:-1],
                    sizes=[(f.width, f.height) for f in frames])
    print("wrote", ico, ico.stat().st_size, "bytes")


if __name__ == "__main__":
    main()
