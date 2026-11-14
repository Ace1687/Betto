"""Build the icon files from the drawing in ui/brand.py.

    python tools/make_icon.py

Writes assets/betto.ico (every size Windows asks for, in one file),
assets/betto.png (256px) and assets/betto-logo.png (the full lockup).

The .ico is assembled by hand because nothing in the standard library writes
one and Qt's own writer only stores a single size. The format is small: a
six-byte header, one sixteen-byte directory entry per image, then the images.
Sizes under 256 are stored as 32-bit bitmaps, which every Windows API that
loads an icon understands; 256 is stored as PNG, which is how Windows itself
stores that size.
"""

import struct
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
# Deliberately not the offscreen platform: it has no access to the system's
# fonts, and the B in the middle of the mark comes out as an empty box.

from PyQt6.QtCore import QBuffer, QIODevice  # noqa: E402
from PyQt6.QtGui import QGuiApplication, QImage  # noqa: E402

from ui import brand  # noqa: E402

ASSETS = ROOT / "assets"


def _png(image: QImage) -> bytes:
    buffer = QBuffer()
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    image.save(buffer, "PNG")
    return bytes(buffer.data())


def _bitmap(image: QImage) -> bytes:
    """A 32-bit icon bitmap: header, pixels bottom-up, then an empty mask."""
    image = image.convertToFormat(QImage.Format.Format_ARGB32)
    size = image.width()
    # In an icon the header's height counts the colour rows and the mask
    # rows together, so it is twice the picture's height.
    header = struct.pack(
        "<IiiHHIIiiII", 40, size, size * 2, 1, 32, 0, size * size * 4, 0, 0, 0, 0
    )
    flipped = image.mirrored(False, True)
    pixels = bytes(flipped.constBits().asarray(size * size * 4))
    # One bit per pixel, rows padded to four bytes. All zero: transparency
    # comes from the alpha channel, and the mask only exists for old loaders.
    mask = bytes(((size + 31) // 32) * 4 * size)
    return header + pixels + mask


def build_ico(path: Path) -> None:
    images = [brand.icon_pixmap(size).toImage() for size in brand.ICON_SIZES]
    blobs = [
        _png(image) if image.width() >= 256 else _bitmap(image) for image in images
    ]
    out = struct.pack("<HHH", 0, 1, len(images))
    offset = 6 + 16 * len(images)
    for image, blob in zip(images, blobs):
        size = image.width()
        # A byte holds 0-255, and 256 is written as 0 by convention.
        out += struct.pack(
            "<BBBBHHII", size % 256, size % 256, 0, 0, 1, 32, len(blob), offset
        )
        offset += len(blob)
    path.write_bytes(out + b"".join(blobs))


def main() -> None:
    app = QGuiApplication.instance() or QGuiApplication(sys.argv)  # noqa: F841
    ASSETS.mkdir(exist_ok=True)
    build_ico(ASSETS / "betto.ico")
    brand.icon_pixmap(256).save(str(ASSETS / "betto.png"), "PNG")
    brand.lockup_pixmap(1024).save(str(ASSETS / "betto-logo.png"), "PNG")
    for name in ("betto.ico", "betto.png", "betto-logo.png"):
        print(f"wrote assets/{name}  ({(ASSETS / name).stat().st_size:,} bytes)")


if __name__ == "__main__":
    main()
