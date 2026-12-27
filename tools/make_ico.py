#!/usr/bin/env python3
"""Generate a crisp multi-resolution Windows SearchFX.ico (16, 32, 48, 64, 128, 256 px PNG frames)
from app/SearchFX-1024.png using macOS sips or pure-Python PNG Lanczos/area downsampling (zero Pillow required).
"""
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import zlib

SIZES = (16, 32, 48, 64, 128, 256)


def _png_dims(data):
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError("Not a valid PNG")
    w, h = struct.unpack(">II", data[16:24])
    return w, h


def _resize_with_sips(src_png, size, tmp_dir):
    out_p = os.path.join(tmp_dir, "icon_%d.png" % size)
    r = subprocess.run(
        ["/usr/bin/sips", "-z", str(size), str(size), src_png, "--out", out_p],
        capture_output=True, text=True, timeout=30,
    )
    if r.returncode == 0 and os.path.isfile(out_p):
        with open(out_p, "rb") as f:
            return f.read()
    raise RuntimeError("sips failed: %s" % r.stderr)


def _decode_rgba_png_pure(data):
    """Minimal pure-Python RGBA/RGB PNG decoder fallback for Linux CI hosts without sips."""
    import numpy as np
    pos = 8
    w = h = bit_depth = color_type = 0
    idat = bytearray()
    while pos < len(data):
        ln = struct.unpack(">I", data[pos:pos + 4])[0]
        ctype = data[pos + 4:pos + 8]
        chunk = data[pos + 8:pos + 8 + ln]
        pos += 12 + ln
        if ctype == b"IHDR":
            w, h, bit_depth, color_type = struct.unpack(">IIBB", chunk[:10])
        elif ctype == b"IDAT":
            idat.extend(chunk)
        elif ctype == b"IEND":
            break
    if bit_depth != 8 or color_type not in (2, 6):
        raise ValueError("Unsupported PNG mode for pure fallback")
    bpp = 4 if color_type == 6 else 3
    raw = zlib.decompress(bytes(idat))
    stride = w * bpp
    img = np.zeros((h, w, bpp), dtype=np.uint8)
    prev = np.zeros(stride, dtype=np.int32)
    off = 0
    for y in range(h):
        filt = raw[off]
        row = np.frombuffer(raw[off + 1:off + 1 + stride], dtype=np.uint8).astype(np.int32).copy()
        off += 1 + stride
        if filt == 1:
            for i in range(bpp, stride):
                row[i] = (row[i] + row[i - bpp]) & 0xFF
        elif filt == 2:
            row = (row + prev) & 0xFF
        elif filt == 3:
            for i in range(stride):
                a = row[i - bpp] if i >= bpp else 0
                row[i] = (row[i] + ((a + prev[i]) >> 1)) & 0xFF
        elif filt == 4:
            for i in range(stride):
                a = int(row[i - bpp]) if i >= bpp else 0
                b = int(prev[i])
                c = int(prev[i - bpp]) if i >= bpp else 0
                p = a + b - c
                pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                pr = a if (pa <= pb and pa <= pc) else (b if pb <= pc else c)
                row[i] = (row[i] + pr) & 0xFF
        prev = row
        img[y] = row.astype(np.uint8).reshape(w, bpp)
    if bpp == 3:
        rgba = np.zeros((h, w, 4), dtype=np.uint8)
        rgba[:, :, :3] = img
        rgba[:, :, 3] = 255
        return rgba
    return img


def _encode_rgba_png_pure(rgba):
    h, w = rgba.shape[:2]

    def _chunk(tag, body):
        crc = zlib.crc32(tag + body) & 0xFFFFFFFF
        return struct.pack(">I", len(body)) + tag + body + struct.pack(">I", crc)

    raw_rows = b"".join(b"\x00" + rgba[y].tobytes() for y in range(h))
    ihdr = struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", ihdr) + _chunk(b"IDAT", zlib.compress(raw_rows, 9)) + _chunk(b"IEND", b"")


def _resize_pure(src_png, size):
    import numpy as np
    with open(src_png, "rb") as f:
        rgba = _decode_rgba_png_pure(f.read())
    h, w = rgba.shape[:2]
    if h % size == 0 and w % size == 0:
        bh, bw = h // size, w // size
        small = rgba.reshape(size, bh, size, bw, 4).mean(axis=(1, 3)).round().astype(np.uint8)
    else:
        ys = np.linspace(0, h - 1, size).astype(np.int32)
        xs = np.linspace(0, w - 1, size).astype(np.int32)
        small = rgba[ys][:, xs]
    return _encode_rgba_png_pure(small)


def make_ico(src_png, dst_ico):
    tmp = tempfile.mkdtemp(prefix="sfx-ico-")
    try:
        frames = []
        use_sips = os.path.exists("/usr/bin/sips")
        for sz in SIZES:
            png_bytes = _resize_with_sips(src_png, sz, tmp) if use_sips else _resize_pure(src_png, sz)
            w, h = _png_dims(png_bytes)
            assert (w, h) == (sz, sz), "Expected %dx%d got %dx%d" % (sz, sz, w, h)
            frames.append((sz, png_bytes))

        # Standard Windows ICONDIR + ICONDIRENTRY table + embedded PNG payloads (Vista / Win 7 / Win 10 / Win 11+)
        header = struct.pack("<HHH", 0, 1, len(frames))
        offset = 6 + 16 * len(frames)
        entries = []
        payloads = []
        for sz, data in frames:
            dim_byte = 0 if sz >= 256 else sz
            entries.append(struct.pack("<BBBBHHII", dim_byte, dim_byte, 0, 0, 1, 32, len(data), offset))
            payloads.append(data)
            offset += len(data)

        os.makedirs(os.path.dirname(os.path.abspath(dst_ico)), exist_ok=True)
        with open(dst_ico, "wb") as f:
            f.write(header)
            for e in entries:
                f.write(e)
            for p in payloads:
                f.write(p)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def main():
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    src = sys.argv[1] if len(sys.argv) > 1 else os.path.join(root, "app", "SearchFX-1024.png")
    dst = sys.argv[2] if len(sys.argv) > 2 else os.path.join(root, "app", "SearchFX.ico")
    make_ico(src, dst)
    print("[ico] wrote %s (%d bytes, %d sizes)" % (dst, os.path.getsize(dst), len(SIZES)))


if __name__ == "__main__":
    main()
