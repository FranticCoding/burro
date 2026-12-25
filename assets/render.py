"""Render burro.svg to burro.png (1024px) and burro.ico. Needs GdkPixbuf with SVG support."""
import struct
from pathlib import Path
import gi
gi.require_version("GdkPixbuf", "2.0")
from gi.repository import GdkPixbuf
here = Path(__file__).parent
def png(size):
    ok, data = GdkPixbuf.Pixbuf.new_from_file_at_size(str(here / "burro.svg"), size, size).save_to_bufferv("png", [], [])
    return bytes(data)
(here / "burro.png").write_bytes(png(1024))
images = [(s, png(s)) for s in (16, 24, 32, 48, 64, 128, 256)]
offset, head, body = 6 + 16 * len(images), struct.pack("<HHH", 0, 1, len(images)), b""
for size, data in images:
    head += struct.pack("<BBBBHHII", size % 256, size % 256, 0, 0, 1, 32, len(data), offset + len(body))
    body += data
(here / "burro.ico").write_bytes(head + body)
