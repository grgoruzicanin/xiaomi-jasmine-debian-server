"""A/B attributes of boot_a and boot_b in the phone's partition table.

This changes eight attribute bits of two entries and nothing else. It never
touches partition types or the active flag: a slot switch on this phone also
swaps the types of all firmware partitions, and a
half-done switch leaves a phone that only reaches fastboot. Switching is left
to the bootloader.
"""
import os
import struct
import uuid
import zlib

from .device import GPT_BLOCK_SIZE as BLOCK

HEADER = struct.Struct("<8sIIIIQQQQ16sQIII")
PLACEHOLDER = uuid.UUID("77036cd4-03d5-42bb-8ed1-37e5a88baa34").bytes_le    # type of inactive slots
FIELDS = {"priority": (48, 3), "active": (50, 1), "retry": (51, 7), "successful": (54, 1), "unbootable": (55, 1)}
WRITABLE = ("priority", "retry", "successful", "unbootable")


class GptError(Exception):
    pass


class Table:
    def __init__(self, path):
        self.path = path
        with open(path, "rb") as f:
            self.blocks = f.seek(0, 2) // BLOCK
            self.primary = self._load(f, 1)
            self.backup = self._load(f, self.blocks - 1)
        if self.primary[1] != self.backup[1]:
            raise GptError("the two copies of the partition table differ")

    def _load(self, f, lba):
        f.seek(lba * BLOCK)
        raw = f.read(BLOCK)
        h = HEADER.unpack_from(raw)
        if h[0] != b"EFI PART" or h[2] != HEADER.size or h[5] != lba:
            raise GptError(f"no valid partition table header in block {lba}")
        if zlib.crc32(raw[:16] + b"\0\0\0\0" + raw[20:HEADER.size]) != h[3]:
            raise GptError(f"bad header checksum in block {lba}")
        size = h[11] * h[12]
        if h[12] != 128 or not 0 < size <= 32 * BLOCK:
            raise GptError("unexpected table layout")
        f.seek(h[10] * BLOCK)
        entries = f.read(size)
        if zlib.crc32(entries) != h[13]:
            raise GptError(f"bad table checksum for the header in block {lba}")
        return raw, entries, h[10]

    def find(self, name):
        want = name.encode("utf-16le").ljust(72, b"\0")
        e = self.primary[1]
        hits = [o for o in range(0, len(e), 128) if e[o + 56:o + 128] == want and e[o:o + 16] != bytes(16)]
        if len(hits) != 1:
            raise GptError(f"partition {name}: {len(hits)} entries")
        return hits[0]

    def names(self):
        e = self.primary[1]
        out = {}
        for o in range(0, len(e), 128):
            if e[o:o + 16] != bytes(16):
                first, last = struct.unpack_from("<QQ", e, o + 32)
                out[e[o + 56:o + 128].decode("utf-16le").rstrip("\0")] = last - first + 1
        return out

    def attrs(self, slot):
        o = self.find("boot_" + slot)
        v = struct.unpack_from("<Q", self.primary[1], o + 48)[0]
        out = {k: v >> s & m for k, (s, m) in FIELDS.items()}
        out["real_type"] = self.primary[1][o:o + 16] != PLACEHOLDER
        return out

    def active(self):
        """The slot the bootloader boots. Refuses inconsistent tables."""
        a, b = self.attrs("a"), self.attrs("b")
        if a["active"] == b["active"]:
            raise GptError("not exactly one active slot")
        slot = "a" if a["active"] else "b"
        if not (a if slot == "a" else b)["real_type"] or (b if slot == "a" else a)["real_type"]:
            raise GptError("partition types do not match the active slot; see the recovery guide")
        return slot

    def update(self, changes):
        """changes: {"a": {"retry": 3, ...}, ...}. Returns True if written."""
        self.active()
        e = bytearray(self.primary[1])
        for slot, fields in changes.items():
            o = self.find("boot_" + slot) + 48
            v = struct.unpack_from("<Q", e, o)[0]
            for k, x in fields.items():
                if k not in WRITABLE:
                    raise GptError(f"{k} must not be changed")
                shift, mask = FIELDS[k]
                if not 0 <= x <= mask:
                    raise GptError(f"{k}={x} out of range")
                v = v & ~(mask << shift) | x << shift
            struct.pack_into("<Q", e, o, v)
        e = bytes(e)
        if e == self.primary[1]:
            return False
        crc = zlib.crc32(e)
        fd = os.open(self.path, os.O_RDWR | getattr(os, "O_BINARY", 0))
        try:
            # one complete copy exists at any moment, whenever power is lost
            for lba, (raw, _, entry_lba) in ((self.blocks - 1, self.backup), (1, self.primary)):
                h = bytearray(raw)
                struct.pack_into("<I", h, 88, crc)
                struct.pack_into("<I", h, 16, 0)
                struct.pack_into("<I", h, 16, zlib.crc32(h[:HEADER.size]))
                padded = e + b"\0" * (-len(e) % BLOCK)
                for at, data in ((entry_lba, padded), (lba, bytes(h))):
                    os.lseek(fd, at * BLOCK, 0)
                    if os.write(fd, data) != len(data):
                        raise GptError("short write")
                os.fsync(fd)
        finally:
            os.close(fd)
        self.__init__(self.path)
        if self.primary[1] != e:
            raise GptError("the partition table did not read back as written")
        return True


def boot_disk():
    """The whole disk that holds boot_a, e.g. /dev/mmcblk0."""
    part = os.path.realpath("/dev/disk/by-partlabel/boot_a")
    name = os.path.basename(part)
    parent = os.path.basename(os.path.dirname(os.path.realpath("/sys/class/block/" + name)))
    if not name.startswith(parent) or name == parent:
        raise GptError("boot_a not found")
    return "/dev/" + parent
