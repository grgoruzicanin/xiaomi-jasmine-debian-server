"""The diagnostics service that the modem firmware insists on.

The diagnostics task of this firmware waits at every start for a service on the
Linux side. While it waits it does not answer the modem's own watchdog, which
restarts the modem, and Wi-Fi with it, every 16 seconds. Announcing the service
is enough. What the modem sends is discarded and no diagnostics access is opened.
"""
import errno
import selectors
import socket
import struct
import sys

SERVICE = 4097
CHANNELS = {0: "control", 2: "data", 4: "dci"}      # channels the modem looks for
CONTROL_PORT = 0xFFFFFFFE
NEW_SERVER = 4


def announcement(channel, node, port):
    return struct.pack("<5I", NEW_SERVER, SERVICE, channel, node, port)


def publish(channel, family=None):
    s = socket.socket(family or socket.AF_QIPCRTR, socket.SOCK_DGRAM)
    node, port = s.getsockname()
    s.sendto(announcement(channel, node, port), (node, CONTROL_PORT))
    return s


def discard(s):
    try:
        s.recv(65536)
    except OSError as e:
        if e.errno != errno.ENETRESET:      # the modem has restarted
            raise


def main():
    sel = selectors.DefaultSelector()
    for channel in CHANNELS:
        sel.register(publish(channel), selectors.EVENT_READ)
    while True:
        for key, _ in sel.select():
            discard(key.fileobj)


if __name__ == "__main__":
    sys.exit(main())
