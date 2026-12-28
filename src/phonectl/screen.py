"""The phone's display: text console on tty1, backlight and panel power."""
import os
import socket
import struct
import subprocess

from . import hw, state

try:
    import fcntl
    import termios
except ImportError:             # only when the tests run on Windows
    fcntl = termios = None

FONT = "Uni2-TerminusBold32x16"         # doubled to 32x64 pixels: about 33 x 33 characters
TIOCGWINSZ = 0x5413
MARGIN = 1
CABLE, ALERT = b"cable", b"alert"       # messages of wake(); the panel limits how often CABLE works
DIMMEST = 10        # %, below that the display looks as if it were off


def listen():
    """The panel's end of wake()."""
    path = os.path.join(state.RUN, "panel")
    os.makedirs(state.RUN, exist_ok=True)
    if os.path.lexists(path):
        os.unlink(path)
    s = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM | socket.SOCK_NONBLOCK)
    s.bind(path)
    return s


def wake(what):
    """Something happened that is worth a look: CABLE or ALERT. Never blocks, never fails."""
    with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM | socket.SOCK_NONBLOCK) as s:
        try:
            s.sendto(what, os.path.join(state.RUN, "panel"))
        except OSError:
            pass                    # no panel running


class Screen:
    def __init__(self, tty="/dev/tty1", brightness=30):
        self.tty = tty
        self.brightness = brightness
        self.on = False
        self.shown = []
        self.cells = None
        bl = hw.paths("/sys/class/backlight/*")
        self.backlight = bl[0] if bl else None
        self.max = hw.read_int(self.backlight + "/max_brightness", 0) if bl else 0
        self.fd = os.open(tty, os.O_RDWR | os.O_NOCTTY)

    def setup(self):
        """Large font, UTF-8, no cursor, no kernel messages and no blanking by the console."""
        subprocess.run(["setfont", "-C", self.tty, "-d", FONT], check=False)
        try:
            hw.write("/proc/sys/kernel/printk", "1 4 1 7")
        except OSError:
            pass
        if termios and os.isatty(self.fd):
            a = termios.tcgetattr(self.fd)      # buttons and keyboards must not write on the display
            a[3] &= ~(termios.ECHO | termios.ICANON)
            termios.tcsetattr(self.fd, termios.TCSANOW, a)
        os.write(self.fd, b"\033%G\033[9;0]\033[14;0]\033[?25l\033[2J\033[H")
        self.shown = []
        self.cells = self.size()

    def check(self):
        """Updates of Ubuntu's console-setup reset the font of a running console."""
        if self.cells is not None and self.size() != self.cells:
            self.setup()

    def size(self):
        try:
            rows, cols = struct.unpack("HHHH", fcntl.ioctl(self.fd, TIOCGWINSZ, b"\0" * 8))[:2]
        except (OSError, AttributeError):
            rows, cols = 0, 0
        # the corners of the display are round: keep a margin
        return (cols or 33) - 2 * MARGIN, (rows or 33) - 2 * MARGIN

    def draw(self, lines):
        """Only lines that changed are written."""
        out = []
        for i, line in enumerate(lines):
            if i >= len(self.shown) or self.shown[i] != line:
                out.append(f"\033[{i + 1 + MARGIN};{1 + MARGIN}H{line}")
        self.shown = list(lines)
        if out:
            os.write(self.fd, "".join(out).encode())

    def power(self, on):
        if on == self.on:
            return
        try:
            hw.write("/sys/class/graphics/fb0/blank", 0 if on else 4)
        except OSError:
            pass
        self.on = on
        if on:
            self.apply()
            self.shown = []

    def step(self, delta):
        self.brightness = max(DIMMEST, min(100, self.brightness + delta))
        self.apply()

    def apply(self):
        if self.backlight and self.max:
            # perceived brightness is roughly quadratic
            v = max(1, round((self.brightness / 100) ** 2 * self.max))
            # Every write is an event for udev, systemd and logind, even if nothing
            # changes. The kernel keeps the value while the display is off.
            if hw.read_int(self.backlight + "/brightness") == v:
                return
            try:
                hw.write(self.backlight + "/brightness", v)
            except OSError:
                pass
