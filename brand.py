"""SayCast branding: the pixel-art logo (drawn in code, no image files) and the UI themes."""

import struct
from io import BytesIO

from PIL import Image, ImageColor

OUTLINE, BODY, SHINE, GOLD, WHITE = (ImageColor.getrgb(c) for c in
                                     ("#1b1633", "#7b5cff", "#9a82ff", "#ffd24a", "#ffffff"))


def logo(status: "str | None" = None, scale: int = 1) -> Image.Image:
    """16x16 speech bubble with a gold spark. `status` adds a coloured dot (tray icon state)."""
    img = Image.new("RGBA", (16, 16), (0, 0, 0, 0))
    px = img.load()

    def put(pts, color):
        for x, y in pts:
            px[x, y] = color

    for y in range(1, 12):  # bubble outline, then fill
        for x in range(1, 15):
            px[x, y] = OUTLINE
    for y in range(2, 11):
        for x in range(2, 14):
            px[x, y] = BODY
    put([(x, 2) for x in range(2, 14)], SHINE)
    put([(1, 1), (14, 1), (1, 11), (14, 11)], (0, 0, 0, 0))  # rounded corners
    put([(4, 11), (5, 11)], BODY)  # tail
    put([(3, 12), (6, 12), (3, 13), (5, 13), (4, 14)], OUTLINE)
    put([(4, 12), (5, 12), (4, 13)], BODY)
    # big spark
    put([(7, 3), (7, 4), (6, 5), (7, 5), (8, 5), (4, 6), (5, 6), (6, 6), (7, 6), (8, 6), (9, 6), (10, 6),
         (6, 7), (7, 7), (8, 7), (7, 8), (7, 9)], GOLD)
    put([(7, 6)], WHITE)
    # small spark
    put([(11, 3), (10, 4), (11, 4), (12, 4), (11, 5)], GOLD)
    if status:
        for y in range(10, 16):
            for x in range(10, 16):
                px[x, y] = OUTLINE
        put([(10, 10), (15, 10), (10, 15), (15, 15)], (0, 0, 0, 0))
        for y in range(11, 15):
            for x in range(11, 15):
                px[x, y] = ImageColor.getrgb(status)
    return img.resize((16 * scale, 16 * scale), Image.NEAREST) if scale != 1 else img


def write_ico(path: str):
    """Crisp multi-size .ico (each size is an exact pixel-multiple of the 16x16 art)."""
    sizes = [16, 32, 48, 64, 128, 256]
    blobs = []
    for s in sizes:
        buf = BytesIO()
        logo(None, s // 16).save(buf, "PNG")
        blobs.append(buf.getvalue())
    head = struct.pack("<HHH", 0, 1, len(sizes))
    offset = 6 + 16 * len(sizes)
    entries = b""
    for s, b in zip(sizes, blobs):
        entries += struct.pack("<BBBBHHII", s % 256, s % 256, 0, 0, 1, 32, len(b), offset)
        offset += len(b)
    with open(path, "wb") as f:
        f.write(head + entries + b"".join(blobs))


# font: family name used by Tk, pixel: square/chunky styling, size: font size (negative = pixels)
THEMES = {
    "minimal": dict(label="Minimal (dark)", pixel=False, font="Segoe UI", size=10, border=1,
                    bg="#15151c", panel="#1f1f29", field="#262633", fg="#ececf4", dim="#8b8ba3",
                    accent="#7b5cff", edge="#34344a", on_accent="#ffffff"),
    "minimal-light": dict(label="Minimal (light)", pixel=False, font="Segoe UI", size=10, border=1,
                          bg="#f5f5f9", panel="#ffffff", field="#ffffff", fg="#1d1d2b", dim="#6b6b82",
                          accent="#6a4cf0", edge="#d0d0de", on_accent="#ffffff"),
    "parchment": dict(label="Pixel - Parchment & Gold", pixel=True, font="Press Start 2P", size=-10, border=3,
                      bg="#2a1c10", panel="#3b2815", field="#f1e0b4", fg="#f4e6c0", dim="#b79a63",
                      accent="#f2c14e", edge="#8a6a2f", on_accent="#2a1c10", field_fg="#2a1c10"),
    "arcane": dict(label="Pixel - Arcane", pixel=True, font="Press Start 2P", size=-10, border=3,
                   bg="#120b26", panel="#1d1240", field="#0b0618", fg="#e6dcff", dim="#9a86d6",
                   accent="#6ee7ff", edge="#5a3fb0", on_accent="#120b26"),
    "fel": dict(label="Pixel - Fel", pixel=True, font="Press Start 2P", size=-10, border=3,
                bg="#0a170c", panel="#102515", field="#050d07", fg="#d9ffc9", dim="#79b46a",
                accent="#8dff3a", edge="#2f7a22", on_accent="#0a170c"),
    "frost": dict(label="Pixel - Frost", pixel=True, font="Press Start 2P", size=-10, border=3,
                  bg="#0a1830", panel="#10264a", field="#06101f", fg="#e3f4ff", dim="#7fa8cf",
                  accent="#8fd8ff", edge="#2e5f9c", on_accent="#0a1830"),
    "ember": dict(label="Pixel - Ember", pixel=True, font="Press Start 2P", size=-10, border=3,
                  bg="#1f0c0a", panel="#341410", field="#120605", fg="#ffe6d6", dim="#c98b6e",
                  accent="#ff8a2e", edge="#8f2c1a", on_accent="#1f0c0a"),
}
DEFAULT_THEME = "minimal"
