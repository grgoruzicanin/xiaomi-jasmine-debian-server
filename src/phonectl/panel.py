"""phonectl-panel: the phone's buttons and its status screen.

With the display off and no button held the process sleeps until a button
event, a message from another service or a signal arrives; it has no periodic wake-ups.
"""
import errno
import os
import select
import signal
import struct
import subprocess
import sys
import time

from . import hw, state, status, tui
from .buttons import DOWN, POWER, UP, Buttons
from .config import Config
from .power import last_seconds
from .screen import CABLE, Screen, listen

KEYS = {116: POWER, 115: UP, 114: DOWN}
EVENT = struct.Struct("llHHi")
MAINT = "phonectl-maintenance.service"
EVENTS_PER_HOUR = 20        # a loose cable must not keep the display on


def log(msg):
    print(msg, flush=True)


def open_inputs():
    """The input devices that have one of our keys."""
    fds = {}
    for p in hw.paths("/sys/class/input/event*"):
        words = (hw.read(p + "/device/capabilities/key", "0") or "0").split()
        bits = 0
        for w in words:
            bits = bits << 64 | int(w, 16)
        name = hw.read(p + "/device/name", "")
        # only the phone's own buttons, not keyboards on a dock
        if name in ("pm8941_pwrkey", "pm8941_resin", "gpio-keys") and any(bits >> k & 1 for k in KEYS):
            fds[os.open("/dev/input/" + os.path.basename(p), os.O_RDONLY | os.O_NONBLOCK)] = name
    return fds


class Panel:
    def __init__(self, cfg, screen, run=None, clock=time.monotonic, standby=False):
        self.cfg, self.screen, self.clock = cfg, screen, clock
        self.run = run or (lambda *cmd: subprocess.run(cmd, check=False))
        self.buttons = Buttons(cfg)
        self.cpu, self.net = status.CpuMeter(), status.NetMeter()
        self.standby = standby
        self.off_at = None
        self.next_draw = 0.0
        self.first = False          # the next draw is the first one since the display was off
        self.counting = False       # a countdown is on the display
        self.last_seconds = False   # and nothing else: it stays on until the end
        self.stopping = False
        self.events = []            # when cable changes turned the display on

    # --- display -----------------------------------------------------------
    def wake(self, seconds=None):
        now = self.clock()
        if not self.screen.on:
            # The meters keep their last sample: the first draw shows the average since
            # then instead of gaps, a second one soon after shows current values.
            self.first = True
        self.screen.power(True)
        self.stay(seconds)
        self.next_draw = now

    def stay(self, seconds=None):
        """Start the time until the display goes off again."""
        t = self.cfg["display.timeout"] if seconds is None else seconds
        self.off_at = self.clock() + t if t else None

    def event(self, what):
        """Something happened without a button: show it for the usual time."""
        if self.stopping:
            return
        if what == CABLE:           # anything else is always shown
            now = self.clock()
            self.events = [t for t in self.events if now - t < 3600]
            if len(self.events) >= EVENTS_PER_HOUR:
                return
            if not self.events or now - self.events[-1] > 5:    # one plug, several messages
                self.events.append(now)
        self.wake(10 if self.standby else None)

    def sleep(self):
        self.screen.power(False)
        self.off_at = None

    def maintenance_state(self):
        return state.get(state.RUN, "maintenance.json")

    def draw(self):
        self.screen.check()
        w, h = self.screen.size()
        m = self.maintenance_state()
        self.counting = self.last_seconds = False
        if self.stopping:
            lines = tui.shutting_down(w, h)
        elif self.standby:
            why = state.get(state.RUN, "standby.json").get("reason")
            battery = hw.battery()
            temps = hw.temperatures(battery_temp=battery["temp"])
            lines = tui.standby(why, battery, temps, self.cfg, w, h)
        elif m:
            if m.get("until"):
                m["remaining"] = max(0, m["until"] - time.time())
            m["networks"] = status.networks()
            self.cpu.percent()          # not on this screen, but current when the status is back
            self.net.measure(m["networks"])
            lines = tui.maintenance(m, self.cfg, w, h)
        else:
            s = status.collect(self.cpu, self.net)
            left = s["power"].get("shutdown_in")
            self.counting, self.last_seconds = left is not None, last_seconds(left, self.cfg)
            lines = tui.render(s, self.cfg, w, h)
        self.screen.draw(lines)

    # --- gestures ------------------------------------------------------------
    def act(self, what):
        if self.stopping:
            return
        if what == "battery":
            if not self.standby and status.counting_down():
                log("volume up held: running on battery")
                self.run(*status.RUN_ON_BATTERY)
                self.wake()
                return
            what = "up"             # held for no reason: an ordinary press
        if what == "tap":
            if self.standby:
                log("power button: starting the server")
                state.put(state.RUN, "start-now", {"by": "button"})
                self.run("systemctl", "--no-block", "start", "phonectl-leave-standby.service")
            elif self.screen.on:
                self.sleep()
            else:
                self.wake()
        elif what in ("up", "down"):
            # the first press on a dark display only turns it on
            if self.screen.on:
                self.screen.step(self.cfg["buttons.brightness_step"] * (1 if what == "up" else -1))
                self.stay()             # the text does not show the brightness: no need to draw it
            else:
                self.wake()
        elif what == "maintenance" and not self.standby:
            active = bool(self.maintenance_state())
            log(f"both volume buttons: maintenance mode {'off' if active else 'on'}")
            self.run("systemctl", "--no-block", "stop" if active else "start", MAINT)
            self.wake()
        elif what == "shutdown" and not self.standby:
            log("power button held: shutting down")
            self.stopping = True
            self.wake(0)
            self.run("systemctl", "--no-block", "poweroff")

    def key(self, key, pressed):
        self.events.clear()         # somebody is here
        for g in self.buttons.feed(key, pressed, self.clock()):
            self.act(g)

    def tick(self):
        """Do what is due; return seconds until something is due again or None."""
        now = self.clock()
        for g in self.buttons.poll(now):
            self.act(g)
        if self.off_at is not None and now >= self.off_at and not self.stopping:
            if self.screen.on and self.last_seconds:
                self.off_at = now + 1
            else:
                self.sleep()
        if self.screen.on and now >= self.next_draw:
            self.draw()
            self.next_draw = now + (1 if self.counting or self.first else self.cfg["display.refresh"])
            self.first = False
        due = [t for t in (self.buttons.next_deadline(), self.off_at, self.next_draw if self.screen.on else None)
               if t is not None]
        return max(0.0, min(due) - self.clock()) if due else None


def main():
    cfg = Config()
    standby = "--standby" in sys.argv
    screen = Screen(brightness=cfg["display.brightness"])
    screen.setup()
    p = Panel(cfg, screen, standby=standby)
    fds = open_inputs()
    log(f"buttons: {', '.join(fds.values()) or 'none found'}")
    r, w = os.pipe2(os.O_NONBLOCK | os.O_CLOEXEC)
    signal.set_wakeup_fd(w)
    flags = {"stop": False}
    signal.signal(signal.SIGTERM, lambda *_: flags.update(stop=True))
    events = listen()
    poll = select.poll()
    for fd in [r, events.fileno(), *fds]:
        poll.register(fd, select.POLLIN)
    p.wake(10 if standby else None)
    while not flags["stop"]:
        wait = p.tick()
        for fd, _ in poll.poll(None if wait is None else int(wait * 1000) + 1):
            try:
                data = os.read(fd, EVENT.size * 32)
            except OSError as e:
                if e.errno == errno.ENODEV:
                    poll.unregister(fd)
                continue
            if fd == events.fileno():
                p.event(data)
            if fd not in fds:
                continue
            for off in range(0, len(data) - EVENT.size + 1, EVENT.size):
                _, _, typ, code, value = EVENT.unpack_from(data, off)
                if typ == 1 and code in KEYS and value in (0, 1):
                    p.key(KEYS[code], value == 1)
    if not p.stopping and not standby:      # leave no dark display behind; in off mode it stays dark
        screen.power(True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
