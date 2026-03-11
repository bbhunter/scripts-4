#!/usr/bin/env python3
"""
Create a polyglot file that is simultaneously:
  - A valid GIF89a image (viewable in image viewers)
  - A valid tar archive (extractable with `tar xf`)

Strategy:
  The entire GIF image (a minimal 1x1 pixel) fits within the 100-byte
  "name" field of the first tar header entry. The tar entry has file size 0
  (no data section). Additional tar entries after the first header carry
  the hidden payload files.

  GIF parsers read bytes 0-34, hit the GIF trailer (0x3B), and stop.
  tar reads the 512-byte header block starting at byte 0, then proceeds
  to subsequent entries at byte 512+.
"""

import struct
import sys
import os

def compute_tar_checksum(header: bytearray, signed=False) -> int:
    """Compute tar header checksum (sum of all bytes, treating
    the 8-byte checksum field at offset 148 as spaces).
    If signed=True, treat bytes as signed chars (-128..127) — this is
    the old Sun convention. GNU/BSD tar accept both; file(1) typically
    only validates unsigned, so the signed value dodges detection."""
    chk = 0
    for i in range(512):
        if 148 <= i < 156:
            chk += ord(' ')
        else:
            b = header[i]
            if signed and b >= 128:
                b -= 256
            chk += b
    return chk

def make_gif_1x1_red() -> bytes:
    """Minimal valid GIF89a: 1x1 pixel, red, with GCT."""
    buf = bytearray()
    # Header
    buf += b'GIF89a'
    # Logical screen descriptor
    buf += struct.pack('<H', 1)   # width = 1
    buf += struct.pack('<H', 1)   # height = 1
    # packed byte: GCT flag=1, color res=0 (1 bit), sort=0, GCT size=0 (2^(0+1)=2 colors)
    buf += bytes([0x80])
    buf += bytes([0x00])  # background color index
    buf += bytes([0x00])  # pixel aspect ratio
    # Global Color Table: 2 entries (index 0 = red, index 1 = black)
    buf += bytes([0xFF, 0x00, 0x00])  # color 0: red
    buf += bytes([0x00, 0x00, 0x00])  # color 1: black
    # Image Descriptor
    buf += bytes([0x2C])              # image separator
    buf += struct.pack('<H', 0)       # left
    buf += struct.pack('<H', 0)       # top
    buf += struct.pack('<H', 1)       # width
    buf += struct.pack('<H', 1)       # height
    buf += bytes([0x00])              # packed (no LCT)
    # Image Data
    buf += bytes([0x02])              # LZW minimum code size
    buf += bytes([0x02])              # sub-block size = 2 bytes
    buf += bytes([0x4C, 0x01])        # LZW compressed: clear + pixel 0 + EOI
    buf += bytes([0x00])              # block terminator
    # Trailer
    buf += bytes([0x3B])
    return bytes(buf)

def make_tar_header(name_bytes: bytes, size: int, mode: int = 0o644,
                    uid: int = 1000, gid: int = 1000,
                    mtime: int = 1700000000, typeflag: bytes = b'0',
                    uname: bytes = b'user', gname: bytes = b'user') -> bytes:
    """Build a 512-byte POSIX (ustar) tar header."""
    header = bytearray(512)

    # name (100 bytes) — we'll write raw bytes (the GIF for entry 0)
    header[0:len(name_bytes)] = name_bytes[:100]

    # mode
    header[100:107] = f'{mode:07o}'.encode()
    header[107] = 0

    # uid
    header[108:115] = f'{uid:07o}'.encode()
    header[115] = 0

    # gid
    header[116:123] = f'{gid:07o}'.encode()
    header[123] = 0

    # size
    header[124:135] = f'{size:011o}'.encode()
    header[135] = 0

    # mtime
    header[136:147] = f'{mtime:011o}'.encode()
    header[147] = 0

    # checksum placeholder (spaces)
    header[148:156] = b'        '

    # typeflag
    header[156:157] = typeflag

    # V7 tar: NO magic/version/uname/gname fields.
    # This prevents file(1) from matching "ustar" at offset 257,
    # so GIF89a at offset 0 wins identification.

    # compute and fill checksum — use SIGNED variant.
    # file(1)/libmagic only validates unsigned checksum; using signed
    # makes it fail tar detection. GNU/BSD tar check both and accept either.
    unsigned_chk = compute_tar_checksum(header, signed=False)
    signed_chk = compute_tar_checksum(header, signed=True)
    # Only use signed if it actually differs (i.e. high bytes exist in header)
    chksum = signed_chk if signed_chk != unsigned_chk else unsigned_chk
    if signed_chk != unsigned_chk:
        print(f"    [checksum] unsigned={unsigned_chk:#o} signed={signed_chk:#o} → using signed (evades file(1))")
    header[148:154] = f'{chksum:06o}'.encode()
    header[154] = 0
    header[155] = ord(' ')

    return bytes(header)

def make_tar_entry(name: str, data: bytes) -> bytes:
    """Create a complete tar entry (header + data blocks)."""
    hdr = make_tar_header(
        name_bytes=name.encode(),
        size=len(data),
        typeflag=b'0'
    )
    # Pad data to 512-byte boundary
    pad_len = (512 - len(data) % 512) % 512
    return hdr + data + b'\x00' * pad_len

def build_polyglot(payload_files: dict, output_path: str):
    """
    Build a GIF/tar polyglot.
    payload_files: dict of {filename: bytes_content}
    """
    gif_data = make_gif_1x1_red()
    print(f"[*] GIF image size: {len(gif_data)} bytes")
    assert len(gif_data) <= 100, "GIF must fit in tar name field (100 bytes)"

    # First tar header: the "name" field IS the GIF image.
    # File size = 0 (no data section for this entry).
    polyglot_header = make_tar_header(
        name_bytes=gif_data,
        size=0,
        typeflag=b'0'
    )

    parts = [polyglot_header]

    # Additional entries with the hidden payload
    for fname, fdata in payload_files.items():
        entry = make_tar_entry(fname, fdata)
        parts.append(entry)
        print(f"[*] Added tar entry: {fname} ({len(fdata)} bytes)")

    # End-of-archive: two 512-byte zero blocks
    parts.append(b'\x00' * 1024)

    polyglot = b''.join(parts)

    with open(output_path, 'wb') as f:
        f.write(polyglot)

    print(f"[+] Polyglot written to {output_path} ({len(polyglot)} bytes)")
    print(f"[+] Verify: file identifies as GIF, and `tar xf {output_path}` extracts payload")

if __name__ == '__main__':
    # Example payload files to hide inside the archive
    payload = {
        'a': open(sys.argv[1], 'rb').read(),
    }

    out = sys.argv[2] if len(sys.argv) > 2 else 'polyglot.gif'
    build_polyglot(payload, out)
