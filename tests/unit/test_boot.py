"""Partition table and boot image code.

The table is generated to look like the phone's. If PHONECTL_GPT_DUMP (a directory with
the start and end of the real one: gpt-primary.bin, gpt-backup.bin) or
PHONECTL_BOOT_IMG are set, the same code also runs against data from a real phone.
"""
import gzip
import os
import struct
import uuid
import zlib

import pytest
from phonectl import bootimg, gpt

REAL = {"boot": "20117f86-e985-4357-b9ee-374bc1d8487d", "abl": "bd6928a1-4ce0-a038-4f3a-1495e3eddffb"}
B = gpt.BLOCK
BLOCKS = 128
TABLE = 72 * 128 // B          # blocks of one copy of the table
BACKUP = BLOCKS - 1 - TABLE


def entry(name, typ, first, last, attr):
    return typ + uuid.uuid5(uuid.NAMESPACE_DNS, name).bytes_le + struct.pack("<QQQ", first, last, attr) \
        + name.encode("utf-16le").ljust(72, b"\0")


def make(path, a=0x4F, b=0x02):
    ents = []
    for i, n in enumerate(("abl_a", "tz_a", "boot_a", *(f"pad{k}" for k in range(35)), "abl_b", "tz_b", "boot_b")):
        t = uuid.UUID(REAL.get(n[:-2], REAL["abl"])).bytes_le if not n.endswith("_b") else gpt.PLACEHOLDER
        at = {"boot_a": a << 48, "boot_b": b << 48, "abl_a": 0x104F << 48}.get(n, 0)
        ents.append(entry(n, t, 24 + i, 24 + i, at))
    e = b"".join(ents).ljust(72 * 128, b"\0")
    disk = bytearray(os.urandom(BLOCKS * B))

    def head(my, alt, ent):
        h = bytearray(gpt.HEADER.pack(b"EFI PART", 0x10000, 92, 0, 0, my, alt, 24, BACKUP - 1, b"u" * 16, ent, 72, 128,
                                      zlib.crc32(e)))
        struct.pack_into("<I", h, 16, zlib.crc32(h))
        return bytes(h).ljust(B, b"\0")
    disk[B:2 * B] = head(1, BLOCKS - 1, 2)
    disk[2 * B:2 * B + len(e)] = e
    disk[BACKUP * B:BACKUP * B + len(e)] = e
    disk[(BLOCKS - 1) * B:] = head(BLOCKS - 1, 1, BACKUP)
    path.write_bytes(disk)
    return str(path)


@pytest.fixture
def disk(tmp_path):
    return make(tmp_path / "disk")


def test_read(disk):
    t = gpt.Table(disk)
    assert t.active() == "a"
    assert t.attrs("a") == {"priority": 3, "active": 1, "retry": 1, "successful": 1, "unbootable": 0, "real_type": True}
    assert t.attrs("b")["priority"] == 2 and not t.attrs("b")["real_type"]


def diff_bits(old, new):
    return [(i, old[i] ^ new[i]) for i in range(len(old)) if old[i] != new[i]]


def test_update_changes_only_attributes_and_checksums(disk):
    before = open(disk, "rb").read()
    assert gpt.Table(disk).update({"a": {"successful": 0, "retry": 3}, "b": {"successful": 1, "priority": 2}})
    after = open(disk, "rb").read()
    t = gpt.Table(disk)         # validates all checksums again
    assert t.attrs("a")["retry"] == 3 and not t.attrs("a")["successful"] and t.attrs("a")["active"]
    assert t.attrs("b")["successful"] == 1 and t.active() == "a"
    allowed = set()
    for ent, head in ((2, 1), (BACKUP, BLOCKS - 1)):
        allowed |= {ent * B + t.find("boot_" + s) + 54 for s in "ab"}
        allowed |= set(range(head * B + 16, head * B + 20)) | set(range(head * B + 88, head * B + 92))
    assert {i for i, _ in diff_bits(before, after)} <= allowed
    assert not gpt.Table(disk).update({"a": {"retry": 3}})      # nothing to do


def test_forbidden_changes(disk):
    before = open(disk, "rb").read()
    for bad in ({"a": {"active": 0}}, {"a": {"real_type": 0}}, {"b": {"retry": 8}}):
        with pytest.raises(gpt.GptError):
            gpt.Table(disk).update(bad)
    assert open(disk, "rb").read() == before


def test_damaged_or_inconsistent_tables_are_refused(disk, tmp_path):
    good = open(disk, "rb").read()
    for off in (B + 40, 2 * B + 10, BACKUP * B + 3, (BLOCKS - 1) * B + 72):
        d = bytearray(good)
        d[off] ^= 1
        (tmp_path / "bad").write_bytes(d)
        with pytest.raises(gpt.GptError):
            gpt.Table(str(tmp_path / "bad"))
    # both or no slot active: what a broken slot switch leaves behind
    for a, b in ((0x4F, 0x4F), (0x02, 0x02), (0x02, 0x4F)):
        t = gpt.Table(make(tmp_path / "odd", a, b))
        with pytest.raises(gpt.GptError):
            t.update({"a": {"retry": 1}})


def test_power_cut_at_any_write_leaves_a_valid_copy(disk, monkeypatch):
    good, real = open(disk, "rb").read(), os.write
    for cut in range(4):
        with open(disk, "wb") as f:
            f.write(good)
        n = [0]

        def write(fd, data):
            if n[0] == cut:
                raise KeyboardInterrupt
            n[0] += 1
            return real(fd, data)
        monkeypatch.setattr(os, "write", write)
        with pytest.raises(KeyboardInterrupt):
            gpt.Table(disk).update({"a": {"retry": 5}})
        monkeypatch.setattr(os, "write", real)
        ok = 0
        t = gpt.Table.__new__(gpt.Table)
        with open(disk, "rb") as f:
            for lba in (1, BLOCKS - 1):
                try:
                    t._load(f, lba)
                    ok += 1
                except gpt.GptError:
                    pass
        assert ok >= 1, cut


@pytest.mark.skipif("PHONECTL_GPT_DUMP" not in os.environ, reason="no dump of a real phone")
def test_real_table(tmp_path):
    first, last = (open(os.path.join(os.environ["PHONECTL_GPT_DUMP"], n), "rb").read()
                   for n in ("gpt-primary.bin", "gpt-backup.bin"))
    blocks = struct.unpack_from("<Q", first, B + 32)[0] + 1
    p = tmp_path / "mmcblk0"
    with open(p, "wb") as f:
        f.write(first)
        f.seek(blocks * B - len(last))
        f.write(last)
    t = gpt.Table(str(p))
    assert t.active() == "a"
    assert t.update({"a": {"retry": 3, "successful": 0}, "b": {"successful": 1, "unbootable": 0}})
    assert gpt.Table(str(p)).attrs("a")["retry"] == 3


DTB = b"\xd0\x0d\xfe\xed" + struct.pack(">I", 308) + b"dtb" * 100


def test_boot_image_product_name_limit(monkeypatch):
    kernel = gzip.compress(b"kernel")
    product = "0123456789abcdef"
    monkeypatch.setattr(bootimg.device, "PRODUCT", product)
    assert bootimg.build(kernel, b"ramdisk", DTB, "")[48:64] == product.encode("ascii")
    monkeypatch.setattr(bootimg.device, "PRODUCT", product + "x")
    with pytest.raises(ValueError, match="product name exceeds 16 bytes"):
        bootimg.build(kernel, b"ramdisk", DTB, "")


def test_boot_image():
    k = gzip.compress(b"kernel" * 1000)
    cmd = "phonectl.image=7.3.11-1-abc " + "x" * 600
    p = bootimg.parse(bootimg.build(k, b"ramdisk", DTB, cmd))
    assert p["ok"] and p["kernel"] == k and p["ramdisk"] == b"ramdisk" and p["dtb"] == DTB
    assert p["cmdline"] == cmd and bootimg.image_id(cmd) == "7.3.11-1-abc"
    img = bytearray(bootimg.build(k, b"ramdisk", DTB, cmd))
    img[4096 + 20] ^= 1
    assert not bootimg.parse(bytes(img))["ok"]
    for bad in ((b"raw", b"", DTB, ""), (k, b"", b"x", ""), (k, b"", DTB, "x" * 1600)):
        with pytest.raises(ValueError):
            bootimg.build(*bad)


@pytest.mark.skipif("PHONECTL_BOOT_IMG" not in os.environ, reason="no boot image from a real phone")
def test_rebuilds_a_working_image():
    d = open(os.environ["PHONECTL_BOOT_IMG"], "rb").read()
    p = bootimg.parse(d)
    assert p["ok"] and p["dtb"]
    again = bytearray(bootimg.build(p["kernel"], p["ramdisk"], p["dtb"], p["cmdline"]))
    again[48:64] = d[48:64]     # product name
    assert bytes(again) == d[:p["size"]]
