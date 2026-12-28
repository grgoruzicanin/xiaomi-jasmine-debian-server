"""Uses the firmware, Wi-Fi board data and radio addresses that Xiaomi stored on the phone.

The modem, which also runs Wi-Fi, only accepts firmware signed for this phone.
It is in the modem partition, the GPU's in the vendor partition, Bluetooth's in
a partition of its own. The files are copied once and never leave the phone.
This has to happen before udev loads the drivers.

The drivers do not know the phone's own addresses either and would take new
ones at every start; routers would then hand out a new IP address, too.
"""
import contextlib
import glob
import hashlib
import json
import os
import re
import shutil
import struct
import subprocess
import sys

from . import device, hw, seed, state

FIRMWARE = "/usr/lib/firmware/"
DEVICE = FIRMWARE + device.FIRMWARE_DIR
BOARD = FIRMWARE + "updates/ath10k/WCN3990/hw1.0"
BLUETOOTH = FIRMWARE + "updates/qca"
MODEM_FILES = ("mba.mbn", "modem.mdt", "modem.b[0-9][0-9]", "modemr.jsn", "modemuw.jsn", "wlanmdsp.mbn",
               "venus.mdt", "venus.b[0-9][0-9]", "modem_pr")
MODEM_NEEDS = ("mba.mbn", "modem.mdt", "wlanmdsp.mbn")
GPU_FILES = ("a512_zap.mdt", "a512_zap.b[0-9][0-9]")
BLUETOOTH_FILES = ("crbtfw21.tlv", "crnv21.bin")
LINK = "/etc/systemd/network/10-phonectl-wifi.link"
COUNTRY = "/etc/modprobe.d/phonectl-wifi-country.conf"


def ie(kind, body, fill=b"\0"):
    """One element of ath10k's containers."""
    return struct.pack("<II", kind, len(body)) + body + fill * (-len(body) % 4)


def board2(files):
    """All board files, {board id: data}. The driver picks the one for this phone's antennas."""
    out = b"QCA-ATH10K-BOARD\0"
    out += b"\0" * (-len(out) % 4)
    for i, data in sorted(files.items()):
        out += ie(0, ie(0, f"bus=snoc,qmi-board-id={i:x}".encode()) + ie(1, data))
    return out


def features():
    """firmware-5.bin: the firmware itself runs in the modem, this only tells
    the driver what it can do (ath10k's core.h) and which interface it has."""
    bits = sum(1 << b for b in (6, 8, 16, 18, 19, 20))
    return b"QCA-ATH10K\0w" + ie(2, bits.to_bytes(3, "little"), b"w") + ie(5, struct.pack("<I", 4)) \
        + ie(6, struct.pack("<I", 3))


def boards(base):
    out = {}
    for p in glob.glob(os.path.join(glob.escape(base), "bdwlan.*")):
        ext = p.rpartition(".")[2]
        if ext == "bin" or re.fullmatch("b?[0-9a-f]{2,3}", ext):
            with open(p, "rb") as f:
                # .bin is the default; b04 is board 4, 102 is board 0x102
                out[0xFF if ext == "bin" else int(ext.removeprefix("b") if len(ext) == 3 and ext[0] == "b" else ext, 16)] = f.read()
    return out


def replace(dest, fill):
    """Fills a new directory and puts it in the place of the old one."""
    tmp = dest + ".new"
    shutil.rmtree(tmp, ignore_errors=True)
    os.makedirs(tmp)
    fill(tmp)
    shutil.rmtree(dest, ignore_errors=True)
    os.rename(tmp, dest)


def copy(base, patterns, dest):
    for pattern in patterns:
        for p in glob.glob(os.path.join(glob.escape(base), pattern)):
            to = os.path.join(dest, os.path.basename(p))
            shutil.copytree(p, to) if os.path.isdir(p) else shutil.copyfile(p, to)


def collect(source, dest, board):
    """Copies from a mounted modem partition. Returns False if files are missing."""
    base, found = os.path.join(source, "image"), {}
    if all(os.path.isfile(os.path.join(base, f)) for f in MODEM_NEEDS):
        found = boards(base)
    if not found:
        return False
    replace(dest, lambda d: copy(base, MODEM_FILES, d))

    def containers(d):
        for name, data in (("board-2.bin", board2(found)), ("firmware-5.bin", features())):
            with open(os.path.join(d, name), "wb") as f:
                f.write(data)
    replace(board, containers)
    return True


def collect_bluetooth(source, dest):
    base = os.path.join(source, "image")
    if not all(os.path.isfile(os.path.join(base, f)) for f in BLUETOOTH_FILES):
        return False
    replace(dest, lambda d: copy(base, BLUETOOTH_FILES, d))
    return True


def collect_gpu(source, dest):
    base = os.path.join(source, "firmware")
    if not os.path.isfile(os.path.join(base, GPU_FILES[0])):
        return False
    copy(base, GPU_FILES, dest)
    return True


def factory_address(text):
    """From wlan_mac.bin in the persist partition, None if there is no usable one."""
    m = re.search(r"^(?:wlan0|Intf0MacAddress)\s*=\s*([0-9A-Fa-f]{12})\b", text or "", re.M)
    if not m or m[1].strip("0") == "" or int(m[1][:2], 16) & 1:
        return None
    return bytes.fromhex(m[1])


def fallback_address(serial):
    h = bytearray(hashlib.sha256(b"phonectl-wifi " + serial.encode()).digest()[:6])
    h[0] = h[0] & 0xFC | 0x02
    return bytes(h)


def link_file(addr):
    return ("# The phone's own Wi-Fi address, see phonectl/wifi.py\n[Match]\nDriver=ath10k_snoc\nType=wlan\n\n"
            f"[Link]\nNamePolicy=keep kernel database onboard slot path\nMACAddress={addr.hex(':')}\n")


def factory_bluetooth_address(data):
    """From bluetooth/.bt_nv.bin in the persist partition: a header and the address backwards."""
    if not data or len(data) < 9 or data[:3] != b"\x01\x01\x06":
        return None
    addr = data[8:2:-1]
    return None if not any(addr) or addr[0] & 1 or addr == b"\xff" * 6 else addr


@contextlib.contextmanager
def mounted(partition, fstype, options="ro"):
    """A partition of the phone, read-only; None if that does not work."""
    mnt = "/run/phonectl/" + partition
    os.makedirs(mnt, exist_ok=True)
    if subprocess.run(["mount", "-t", fstype, "-o", options + ",nosuid,nodev,noexec",
                       "/dev/disk/by-partlabel/" + partition, mnt], check=False).returncode:
        yield None
        return
    try:
        yield mnt
    finally:
        subprocess.run(["umount", mnt], check=False)


def set_address():
    text = bt = None
    with mounted("persist", "ext4", "ro,noload") as mnt:
        if mnt:
            text = hw.read(mnt + "/wlan_mac.bin")
            with contextlib.suppress(OSError), open(mnt + "/bluetooth/.bt_nv.bin", "rb") as f:
                bt = factory_bluetooth_address(f.read(16))
    if bt:
        state.put(state.VAR, "bluetooth.json", {"address": bt.hex()})
    addr = factory_address(text)
    print("Wi-Fi address: " + ("from the factory" if addr else "derived from the serial number"), flush=True)
    if not addr:
        addr = fallback_address(hw.read("/sys/devices/soc0/serial_number") or hw.read("/etc/machine-id") or "")
    os.makedirs(os.path.dirname(LINK), exist_ok=True)
    with open(LINK, "w") as f:
        f.write(link_file(addr))


def set_country(cc):
    """The card learns the country only when its driver starts."""
    if cc and re.fullmatch("[A-Z]{2}", cc):
        os.makedirs(os.path.dirname(COUNTRY), exist_ok=True)
        with open(COUNTRY, "w") as f:
            f.write(f"options cfg80211 ieee80211_regdom={cc}\n")


def seed_country(device="/dev/disk/by-partlabel/userdata"):
    """On the very first start the installer's settings are not applied yet. A
    reinstallation over SSH leaves them in a file, one over USB on the partition."""
    try:
        s = state.get(state.VAR, "seed.json")
        if not s:
            with open(device, "rb") as f:
                s = json.loads((seed.unpack(f.read(seed.AREA)) or {})["seed.json"])
        return s["wifi"]["country"]
    except (OSError, ValueError, KeyError, TypeError):
        return None


def main():
    set_country(seed_country())
    set_address()
    slot = "b" if "androidboot.slot_suffix=_b" in hw.read("/proc/cmdline", "") else "a"
    result = {}
    for what, partition, fstype, options, func, dest in (
            ("modem", "modem", "vfat", "ro", collect, (DEVICE, BOARD)),     # first: replaces DEVICE
            ("gpu", "vendor", "ext4", "ro,noload", collect_gpu, (DEVICE,)),
            ("bluetooth", "bluetooth", "vfat", "ro", collect_bluetooth, (BLUETOOTH,))):
        result[what] = False
        for s in (slot, "a" if slot == "b" else "b"):
            with mounted(f"{partition}_{s}", fstype, options) as mnt:
                try:
                    result[what] = bool(mnt) and func(mnt, *dest)
                except OSError as e:
                    print(f"{partition}_{s}: {e}", flush=True)
            if result[what]:
                break
        print(f"{what} firmware: " + ("copied from the phone" if result[what] else "not found"), flush=True)
    if result["modem"]:                 # otherwise try again at the next start
        state.put(state.VAR, "wifi-firmware", result)
    return 0


def fall_back():
    """Called when there is no Wi-Fi device long after the start."""
    if not os.path.isdir(BOARD):
        return False
    print("Wi-Fi does not start with the phone's board data: using Debian's", flush=True)
    shutil.rmtree(BOARD, ignore_errors=True)
    subprocess.run(["modprobe", "-r", "ath10k_snoc"], check=False)
    subprocess.run(["modprobe", "ath10k_snoc"], check=False)
    return True


if __name__ == "__main__":
    sys.exit(main())
