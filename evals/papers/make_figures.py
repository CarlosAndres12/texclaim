"""Draw the image figures of the synthetic papers (PLAN_V4 §15.2).

Run `python evals/papers/make_figures.py`.

The PNG plots are drawn with Pillow (no matplotlib) and committed, so this only needs to run
again when the data below change. The pgfplots and TikZ figures live in the .tex files, and the
SVG chart is written here as plain SVG.
"""

from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

HERE = Path(__file__).resolve().parent
COLORS = ["#1f5fa8", "#c0392b", "#2e8b57"]


def _font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    """DejaVu Sans when installed (accents for the Spanish labels), else Pillow's own font."""
    try:
        return ImageFont.truetype("DejaVuSans.ttf", size)
    except OSError:
        return ImageFont.load_default(size=size)


def line_png(path: Path, title: str, xlabel: str, ylabel: str, xs: list[float],
             series: dict[str, list[float]], ylim: tuple[float, float],
             ticks: int = 4) -> None:  # fmt: skip
    W, H, L, R, T, B = 900, 600, 100, 40, 60, 90
    im = Image.new("RGB", (W, H), "white")
    d = ImageDraw.Draw(im)
    font, small = _font(22), _font(18)

    def px(x: float, y: float) -> tuple[float, float]:
        fx = (x - xs[0]) / (xs[-1] - xs[0])
        fy = (y - ylim[0]) / (ylim[1] - ylim[0])
        return L + fx * (W - L - R), H - B - fy * (H - T - B)

    d.rectangle([L, T, W - R, H - B], outline="black", width=2)
    d.text((W / 2, 25), title, fill="black", font=font, anchor="mm")
    d.text((W / 2, H - 30), xlabel, fill="black", font=font, anchor="mm")
    lab = Image.new("RGB", (int(d.textlength(ylabel, font=font)) + 8, 30), "white")
    ImageDraw.Draw(lab).text((4, 2), ylabel, fill="black", font=font)
    lab = lab.rotate(90, expand=True)
    im.paste(lab, (8, int(H / 2 - lab.height / 2)))
    step = (ylim[1] - ylim[0]) / ticks
    for i in range(ticks + 1):
        y = ylim[0] + i * step
        _, py = px(xs[0], y)
        d.line([L - 6, py, L, py], fill="black", width=2)
        d.line([L, py, W - R, py], fill="#dddddd", width=1)
        d.text((L - 10, py), f"{y:g}", fill="black", font=small, anchor="rm")
    for x in xs:
        qx, _ = px(x, ylim[0])
        d.line([qx, H - B, qx, H - B + 6], fill="black", width=2)
        d.text((qx, H - B + 10), f"{x:g}", fill="black", font=small, anchor="mt")
    for k, (name, ys) in enumerate(series.items()):
        pts = [px(x, y) for x, y in zip(xs, ys, strict=True)]
        d.line(pts, fill=COLORS[k], width=4)
        for p in pts:
            d.ellipse([p[0] - 5, p[1] - 5, p[0] + 5, p[1] + 5], fill=COLORS[k])
        ly = T + 20 + 30 * k
        d.line([W - R - 230, ly, W - R - 190, ly], fill=COLORS[k], width=4)
        d.text((W - R - 180, ly), name, fill="black", font=small, anchor="lm")
    im.save(path, optimize=True)


def line_svg(path: Path, title: str, xlabel: str, ylabel: str, xs: list[float],
             series: dict[str, list[float]], ylim: tuple[float, float]) -> None:  # fmt: skip
    W, H, L, R, T, B = 720, 480, 80, 30, 50, 70

    def px(x: float, y: float) -> tuple[float, float]:
        fx = (x - xs[0]) / (xs[-1] - xs[0])
        fy = (y - ylim[0]) / (ylim[1] - ylim[0])
        return round(L + fx * (W - L - R), 1), round(H - B - fy * (H - T - B), 1)

    out = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" '
           f'font-family="sans-serif" font-size="15">',
           f'<rect width="{W}" height="{H}" fill="white"/>',
           f'<rect x="{L}" y="{T}" width="{W - L - R}" height="{H - T - B}" fill="none" '
           'stroke="black"/>',
           f'<text x="{W / 2}" y="28" text-anchor="middle" font-size="18">{title}</text>',
           f'<text x="{W / 2}" y="{H - 20}" text-anchor="middle">{xlabel}</text>',
           f'<text x="22" y="{H / 2}" text-anchor="middle" '
           f'transform="rotate(-90 22 {H / 2})">{ylabel}</text>']  # fmt: skip
    step = (ylim[1] - ylim[0]) / 5
    for i in range(6):
        y = ylim[0] + i * step
        _, py = px(xs[0], y)
        out.append(f'<line x1="{L}" x2="{W - R}" y1="{py}" y2="{py}" stroke="#ddd"/>')
        out.append(f'<text x="{L - 8}" y="{py + 5}" text-anchor="end">{y:g}</text>')
    for x in xs[:: max(1, len(xs) // 6)] + [xs[-1]]:
        qx, _ = px(x, ylim[0])
        out.append(f'<text x="{qx}" y="{H - B + 20}" text-anchor="middle">{x:g}</text>')
    for k, (name, ys) in enumerate(series.items()):
        pts = " ".join(f"{a},{b}" for a, b in (px(x, y) for x, y in zip(xs, ys, strict=True)))
        out.append(f'<polyline points="{pts}" fill="none" stroke="{COLORS[k]}" stroke-width="3"/>')
        ly = T + 22 + 24 * k
        out.append(f'<line x1="{L + 20}" x2="{L + 55}" y1="{ly}" y2="{ly}" stroke="{COLORS[k]}" '
                   'stroke-width="3"/>')  # fmt: skip
        out.append(f'<text x="{L + 62}" y="{ly + 5}">{name}</text>')
    out.append("</svg>")
    path.write_text("\n".join(out) + "\n", encoding="utf-8")


def main() -> None:
    # gnn_en: accuracy on Cora as propagation steps grow (PropMix flat, a deep GCN falls)
    line_png(HERE / "gnn_en" / "depth.png", "Accuracy on Cora vs. propagation steps",
             "Propagation steps", "Accuracy (%)", [2, 4, 8, 16, 32],
             {"PropMix": [83.9, 84.1, 84.0, 84.1, 83.8],
              "Deep GCN": [81.6, 80.2, 76.5, 68.0, 59.3]},
             (50, 90))  # fmt: skip
    # vision_es: validation accuracy per epoch
    line_png(HERE / "vision_es" / "epocas.png", "Exactitud de validación por época", "Época",
             "Exactitud (%)", list(range(1, 11)),
             {"Nuestro": [70, 81, 85, 88, 90, 91.5, 92.5, 93.3, 93.8, 94.2],
              "ResNet-50": [72, 79, 83, 86, 88, 89, 90, 90.5, 90.8, 91.0]}, (60, 100))  # fmt: skip
    # rl_en: normalized return as environment steps grow (ReplayMix reaches 74 at 165k)
    steps = [0, 30, 60, 90, 120, 150, 165, 180, 210, 240, 270, 300]
    replay = [5, 22, 38, 51, 62, 70, 74, 77, 81, 84, 86, 87]
    sac = [5, 15, 26, 36, 45, 52, 55, 58, 63, 67, 71, 74]
    line_svg(HERE / "rl_en" / "curves.svg", "Average normalized return during training",
             "Environment steps (thousands)", "Normalized return", steps,
             {"ReplayMix": replay, "SAC": sac}, (0, 100))  # fmt: skip


if __name__ == "__main__":
    main()
