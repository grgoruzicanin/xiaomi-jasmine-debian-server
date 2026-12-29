"""Android boot image, header version 0, as this phone's bootloader wants it."""
import hashlib
import struct
import zlib

from . import device

PAGE = 4096
HEAD = struct.Struct("<8s10I16s512s32s1024s")
KERNEL, RAMDISK, SECOND, TAGS = 0x8000, 0x01000000, 0x00F00000, 0x100
DTB_MAGIC = b"\xd0\x0d\xfe\xed"
SIZE_LIMIT = device.BOOT_SIZE


def pad(b):
    return b + b"\0" * (-len(b) % PAGE)


def build(kernel, ramdisk, dtb, cmdline):
    """kernel is the gzip-compressed Image; the bootloader wants the DTB
    appended to it."""
    if kernel[:2] != b"\x1f\x8b" or dtb[:4] != DTB_MAGIC:
        raise ValueError("kernel or device tree has the wrong format")
    product = device.PRODUCT.encode("ascii")
    if len(product) > 16:
        raise ValueError("boot image product name exceeds 16 bytes")
    cmd = cmdline.encode("ascii")
    if len(cmd) > 512 + 1024 - 2 or "\n" in cmdline:
        raise ValueError("kernel command line too long")
    payload = kernel + dtb
    h = hashlib.sha1()
    for part in (payload, ramdisk, b""):
        h.update(part + struct.pack("<I", len(part)))
    head = HEAD.pack(b"ANDROID!", len(payload), KERNEL, len(ramdisk), RAMDISK, 0, SECOND, TAGS, PAGE, 0, 0,
                     product, cmd[:511], h.digest(), cmd[511:])
    img = pad(head) + pad(payload) + pad(ramdisk)
    if len(img) > SIZE_LIMIT:
        raise ValueError(f"boot image too large: {len(img)} bytes")
    return img


def split(payload):
    """The kernel and the DTB behind it, which ends the payload."""
    at = payload.rfind(DTB_MAGIC)
    while at > 0 and struct.unpack_from(">I", payload.ljust(at + 8, b"\0"), at + 4)[0] != len(payload) - at:
        at = payload.rfind(DTB_MAGIC, 0, at)
    return (payload[:at], payload[at:]) if at > 0 else (payload, b"")


def parse(data):
    """Returns the header fields, total size and whether the id matches."""
    if len(data) < PAGE or data[:8] != b"ANDROID!":
        raise ValueError("not an Android boot image")
    f = HEAD.unpack_from(data)
    if f[8] != PAGE or f[9] != 0:
        raise ValueError(f"unexpected page size {f[8]} or header version {f[9]}")
    sizes = (f[1], f[3], f[5])         # kernel with the DTB, ramdisk, second
    out = {"cmdline": (f[12].rstrip(b"\0") + f[14].rstrip(b"\0")).decode("ascii", "replace")}
    off, parts = PAGE, []
    for n in sizes:
        parts.append(data[off:off + n])
        off += n + (-n % PAGE)
    out["size"] = off
    h = hashlib.sha1()
    for part in parts:
        h.update(part + struct.pack("<I", len(part)))
    out["ok"] = len(data) >= off and f[13][:20] == h.digest()
    out["kernel"], out["dtb"] = split(parts[0])
    out["ramdisk"] = parts[1]
    return out


def unpacks(kernel):
    """Can the compressed kernel be unpacked completely? The bootloader may stop in
    fastboot if not, instead of going back to the other slot by itself."""
    z = zlib.decompressobj(31)      # gzip, with its checksum; a DTB may follow
    try:
        while kernel and not z.eof:
            z.decompress(kernel, 1 << 20)
            kernel = z.unconsumed_tail
        z.flush()
    except zlib.error:
        return False
    return z.eof


def image_id(cmdline):
    for w in cmdline.split():
        if w.startswith("phonectl.image="):
            return w.partition("=")[2]
    return None
