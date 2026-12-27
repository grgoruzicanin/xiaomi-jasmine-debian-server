"""Gives the Bluetooth controller its address; its own memory has none.

Talks to the kernel's Bluetooth management interface directly, because the
btmgmt tool only works with a terminal.
"""
import ctypes
import hashlib
import os
import socket
import struct
import sys
import time

from . import hw, state

SET_PUBLIC_ADDRESS, COMPLETE, STATUS = 0x0039, 0x0001, 0x0002
INVALID_INDEX = 0x11


def factory():
    """What wifi.py found in the persist partition."""
    try:
        addr = bytes.fromhex(state.get(state.VAR, "bluetooth.json")["address"])
    except (KeyError, TypeError, ValueError):
        return None
    return addr if len(addr) == 6 else None


def address(serial):
    """Locally administered address derived from the phone's serial number."""
    h = bytearray(hashlib.sha256(b"phonectl-bluetooth " + serial.encode()).digest()[:6])
    h[0] = h[0] & 0xFC | 0x02
    return bytes(h)


def request(index, addr):
    return struct.pack("<HHH", SET_PUBLIC_ADDRESS, index, 6) + addr[::-1]


def answer(data, index):
    """Status of our command in an event of the kernel, None for other events."""
    if len(data) < 9:
        return None
    event, idx, _, op, status = struct.unpack_from("<HHHHB", data)
    if event in (COMPLETE, STATUS) and idx == index and op == SET_PUBLIC_ADDRESS:
        return status
    return None


def control_socket():
    s = socket.socket(socket.AF_BLUETOOTH, socket.SOCK_RAW | socket.SOCK_CLOEXEC, socket.BTPROTO_HCI)
    # Python cannot name the control channel: struct sockaddr_hci {family, no device, HCI_CHANNEL_CONTROL}
    sa = struct.pack("<HHH", socket.AF_BLUETOOTH, 0xFFFF, 3)
    libc = ctypes.CDLL(None, use_errno=True)
    if libc.bind(s.fileno(), sa, len(sa)):
        raise OSError(ctypes.get_errno(), os.strerror(ctypes.get_errno()))
    return s


def main():
    index = int(sys.argv[1]) if len(sys.argv) > 1 else 0
    serial = (hw.read("/sys/devices/soc0/serial_number") or hw.read("/etc/machine-id") or "").strip("\0\n ")
    addr = factory() or address(serial)
    status = None
    with control_socket() as s:
        s.settimeout(5)
        for _ in range(20):     # the controller is still loading its firmware
            s.send(request(index, addr))
            try:
                while (status := answer(s.recv(1024), index)) is None:
                    pass
            except TimeoutError:
                continue
            if status != INVALID_INDEX:
                break
            time.sleep(1)
    print(f"Bluetooth address of hci{index}: {addr.hex(':')}" + (f", refused with status {status}" if status else ""),
          flush=True)
    return 0 if status == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
