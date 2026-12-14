"""Generate Mimforge logo PNG renders + Windows ICO from the SVG emblem.

Outputs (src/mimforge_v2/assets/):
  mimforge-logo.png   512px emblem on transparent (sidebar/blueprint)
  mimforge-logo-256.png
  mimforge-icon.png   512px emblem on dark rounded square (window/installer icon)
  mimforge.ico        multi-size Windows icon from mimforge-icon.png
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
ASSETS = Path(__file__).resolve().parents[1] / "src" / "mimforge_v2" / "assets"


def render_svg(svg_path: Path, size: int):
    from PySide6.QtCore import QSize
    from PySide6.QtGui import QGuiApplication, QImage, QPainter
    from PySide6.QtSvg import QSvgRenderer
    app = QGuiApplication.instance() or QGuiApplication(sys.argv)
    renderer = QSvgRenderer(str(svg_path))
    img = QImage(size, size, QImage.Format_ARGB32)
    img.fill(0)
    p = QPainter(img)
    renderer.render(p)
    p.end()
    return img


def main():
    from PIL import Image, ImageDraw
    svg = ASSETS / "mimforge-logo.svg"
    for size, name in ((512, "mimforge-logo.png"), (256, "mimforge-logo-256.png")):
        img = render_svg(svg, size)
        img.save(str(ASSETS / name))
        print(f"[logo] {name} {size}px")
    # app icon: emblem centred on dark rounded square with cyan rim
    base = Image.new("RGBA", (512, 512), (0, 0, 0, 0))
    d = ImageDraw.Draw(base)
    d.rounded_rectangle([8, 8, 504, 504], radius=96, fill=(5, 11, 26, 255),
                        outline=(0, 180, 255, 255), width=6)
    emblem = Image.open(ASSETS / "mimforge-logo.png").resize((360, 360), Image.LANCZOS)
    base.paste(emblem, (76, 76), emblem)
    base.save(ASSETS / "mimforge-icon.png")
    print("[logo] mimforge-icon.png")
    sizes = [(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)]
    # BMP-format ICO entries: Inno Setup's icon loader rejects some
    # PNG-compressed ICOs at compile start; classic BMP entries are
    # accepted by every Inno/Windows version.
    base.save(ASSETS / "mimforge.ico", format="ICO", sizes=sizes,
              bitmap_format="bmp")
    print("[logo] mimforge.ico", sizes)


if __name__ == "__main__":
    main()
