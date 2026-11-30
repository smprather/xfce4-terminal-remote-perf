"""Screenshots for the rendering checklist: `xlat shot` writes PPM; this turns it into PNG with the
standard library only (the bench images have no image tools)."""
import struct
import zlib


def _chunk(kind, data):
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xffffffff)


def ppm_to_png(src, dst):
    """Convert the binary (P6, maxval 255) PPM at `src` to an 8-bit RGB PNG at `dst`."""
    with open(src, "rb") as f:
        data = f.read()
    fields, pos = [], 0
    while len(fields) < 4:                      # magic, width, height, maxval
        while data[pos:pos + 1].isspace():
            pos += 1
        end = pos
        while not data[end:end + 1].isspace():
            end += 1
        fields.append(data[pos:end])
        pos = end
    if fields[0] != b"P6" or fields[3] != b"255":
        raise ValueError("%s is not an 8-bit binary PPM" % src)
    width, height = int(fields[1]), int(fields[2])
    pixels = data[pos + 1:]
    stride = 3 * width
    raw = b"".join(b"\0" + pixels[row * stride:(row + 1) * stride] for row in range(height))
    with open(dst, "wb") as f:
        f.write(b"\x89PNG\r\n\x1a\n")
        f.write(_chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)))
        f.write(_chunk(b"IDAT", zlib.compress(raw, 6)))
        f.write(_chunk(b"IEND", b""))
