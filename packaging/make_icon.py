"""Gera packaging/icon.ico com a identidade ManageEngine (fundo grafite e os quatro arcos do logo).

    python packaging/make_icon.py
"""
from pathlib import Path

from PIL import Image, ImageDraw

COLORS = ["#CA2031", "#009A50", "#0078B6", "#FFCD22"]   # vermelho, verde, azul, amarelo


def draw(size: int) -> Image.Image:
    s = 1024
    img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((0, 0, s - 1, s - 1), radius=220, fill="#231F20")
    width = 78
    # arcos concêntricos saindo do canto inferior esquerdo, como no logo
    for i, color in enumerate(COLORS):
        r = 330 + i * 120
        cx, cy = 300, 880
        d.arc((cx - r, cy - r, cx + r, cy + r), start=270 + i * 4, end=345 - i * 2, fill=color, width=width)
    return img.resize((size, size), Image.LANCZOS)


def main() -> None:
    out = Path(__file__).with_name("icon.ico")
    sizes = [16, 24, 32, 48, 64, 128, 256]
    draw(256).save(out, sizes=[(s, s) for s in sizes])
    draw(256).save(out.with_name("icon-preview.png"))
    print(out)


if __name__ == "__main__":
    main()
