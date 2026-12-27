#!/usr/bin/env python3
"""Raw image to Android sparse image: mksparse.py INPUT OUTPUT [USED]

The first chunk always holds exactly the first 64 KiB as raw data at file
offset 40. The installer replaces it with the settings (see phonectl/seed.py).

Zero blocks are written as zeros ("fill"), never skipped: the phone's storage
still holds the previous system, and file systems rely on their zeros. Only what lies behind the first USED bytes,
which the file system has not allocated yet, is skipped: bootloaders are slow at
writing large empty areas.
"""
import os
import struct
import sys

BLOCK = 4096
FIRST = 16                  # blocks in the first chunk
RAW, FILL, SKIP = 0xCAC1, 0xCAC2, 0xCAC3
MAX = 16384                 # blocks per raw chunk (64 MiB)


def convert(src, dst, used=None):
    size = os.path.getsize(src)
    used = size if used is None else used
    if size % BLOCK or used % BLOCK or not FIRST * BLOCK <= used <= size:
        raise SystemExit("image size is not a multiple of 4096")
    zero, chunks = bytes(BLOCK), 0
    with open(src, "rb") as i, open(dst, "wb") as o:
        o.write(bytes(28))

        def raw(data):
            nonlocal chunks
            o.write(struct.pack("<HHII", RAW, 0, len(data) // BLOCK, 12 + len(data)))
            o.write(data)
            chunks += 1

        def zeros(n):
            nonlocal chunks
            o.write(struct.pack("<HHIII", FILL, 0, n, 16, 0))
            chunks += 1
        raw(i.read(FIRST * BLOCK))
        run, gap = [], 0
        while i.tell() < used and (block := i.read(BLOCK)):
            if block == zero:
                if run:
                    raw(b"".join(run))
                    run = []
                gap += 1
                continue
            if gap:
                zeros(gap)
                gap = 0
            run.append(block)
            if len(run) == MAX:
                raw(b"".join(run))
                run = []
        if run:
            raw(b"".join(run))
        if gap:
            zeros(gap)
        if used < size:
            if i.read(1 << 20).strip(b"\0"):
                raise SystemExit("there is data behind the used part")
            o.write(struct.pack("<HHII", SKIP, 0, (size - used) // BLOCK, 12))
            chunks += 1
        o.seek(0)
        o.write(struct.pack("<IHHHHIIII", 0xED26FF3A, 1, 0, 28, 12, BLOCK, size // BLOCK, chunks, 0))


if __name__ == "__main__":
    convert(sys.argv[1], sys.argv[2], *map(int, sys.argv[3:]))
