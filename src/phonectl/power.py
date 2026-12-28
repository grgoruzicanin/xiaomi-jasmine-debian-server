"""Decisions about charging, power loss and heat. No I/O: see powerd.py.

The PMIC feeds the system from the USB input and charges the battery with a
separate, adjustable current. Charging can be switched off while the input
stays in use: then the battery rests and only helps out when the server needs
more than the USB port gives.
"""

CHARGE, HOLD, FIRMWARE, BATTERY, UNKNOWN = "charge", "hold", "firmware", "battery", "unknown"
RECOVERY_MA = 1000              # for a nearly empty battery
CHARGE_STEP = 25
SETTLE = 600        # s: load pulls the voltage and the estimated charge down, a rested battery recovers
RECOVERY_MIN_TEMP = 2.0         # C, for a nearly empty battery
FLOAT_MV = 4400
BACKSTOPS = (60, 4000), (80, 4150)      # up to this charge_stop: mV, about 10 % above it


class ChargeControl:
    """step() returns the charging current in mA to set, 0 = do not charge,
    None = leave it alone."""

    def __init__(self, cfg):
        self.cfg = cfg
        self.mode = UNKNOWN
        self.charging = False       # between the thresholds: which way we came
        self.rested = 0.0           # seconds on external power
        self.sent = None

    def step(self, b, dt):
        cfg, soc, mv, temp = self.cfg, b["soc"], b["voltage_mv"], b["temp"]
        if b["external"] is None or soc is None:
            return self._enter(UNKNOWN)
        if not b["external"]:
            self.charging, self.rested = False, 0.0
            return self._enter(BATTERY)
        self.rested += dt
        hot = temp is not None and temp >= cfg["battery.charge_max_temp"]
        cold = temp is not None and temp < cfg["battery.charge_min_temp"]
        # Nearly empty: gain a reserve quickly
        if soc <= cfg["power.emergency_level"] + 2 or (mv and mv < cfg["power.emergency_voltage_mv"] + 150):
            self.charging = True
            if not hot and (temp is None or temp >= RECOVERY_MIN_TEMP):
                return self._enter(FIRMWARE, max(RECOVERY_MA, cfg["battery.charge_current_ma"]))
        if soc <= cfg["battery.charge_start"] and self.rested >= SETTLE:
            self.charging = True
        elif soc >= cfg["battery.charge_stop"]:
            self.charging = False
        if self.charging and not hot and not cold:
            return self._enter(CHARGE, cfg["battery.charge_current_ma"] // CHARGE_STEP * CHARGE_STEP)
        return self._enter(HOLD, 0)

    def refresh(self):
        """Forget what was sent: the charger may have dropped it."""
        self.sent = None

    def _enter(self, mode, ma=None):
        self.mode = mode
        if ma == self.sent:
            return None
        self.sent = ma
        return ma


def charge_voltage(cfg):
    """Limit inside the charger, independent of the battery's level reading and
    of this software. Full if the settings ask for more than 80 %."""
    if cfg["battery.firmware_backstop"]:
        for stop, mv in BACKSTOPS:
            if cfg["battery.charge_stop"] <= stop:
                return mv
    return FLOAT_MV


class PowerGuard:
    """Decides when to shut down. step() returns None or a reason."""

    EMPTY_READINGS, EMPTY_SECONDS = 3, 4    # both: cable changes cause extra readings at once

    def __init__(self, cfg, *, armed=False, lost_at=None):
        self.cfg = cfg
        self.armed = armed
        self.lost_at = lost_at
        self.low = 0                # readings in a row with an empty battery
        self.low_since = None

    def connected(self):
        self.armed = True
        self.lost_at = None

    def run_on_battery(self):
        """Cancel the countdown, as if started on battery: the next one needs
        external power first. Returns whether there was one."""
        if self.lost_at is None:
            return False
        self.armed, self.lost_at = False, None
        return True

    def step(self, b, now):
        cfg, ext = self.cfg, b["external"]
        soc, ma, mv = b["soc"], b["current_ma"], b["voltage_mv"]

        # An empty battery ends it regardless of any timer. On external power
        # only when the supply is too weak and the battery still drains.
        draining = ext is False or (ma is not None and ma < -20)
        empty = (soc is not None and soc <= cfg["power.emergency_level"]) or \
                (mv is not None and mv < cfg["power.emergency_voltage_mv"])
        if empty and draining:
            self.low += 1
            if self.low_since is None:
                self.low_since = now
            # not a single bad reading or a short dip
            if self.low >= self.EMPTY_READINGS and now - self.low_since >= self.EMPTY_SECONDS:
                return "battery-empty"
        else:
            self.low, self.low_since = 0, None

        if cfg["power.shutdown_delay"] == "never":
            self.lost_at = None     # a delay set later counts from then on
            if ext:
                self.connected()
            return None
        if ext is None:             # firmware silent: keep a running timer
            return self._expired(now)
        if ext:
            self.connected()
            return None
        # Starting on battery is not a power failure.
        if self.armed and self.lost_at is None:
            self.lost_at = now
        return self._expired(now)

    def _expired(self, now):
        left = self.remaining(now)
        return "power-loss" if left is not None and left <= 0 else None

    def remaining(self, now):
        if self.lost_at is None or self.cfg["power.shutdown_delay"] == "never":
            return None
        return max(0.0, self.lost_at + self.cfg["power.shutdown_delay"] - now)


def last_seconds(left, cfg):
    """Is the shutdown so close that the display shows nothing but the countdown?"""
    return left is not None and cfg["display.countdown"] > 0 and left <= cfg["display.countdown"]


class ThermalGuard:
    """Throttle level 0..1 and, if heat stays dangerous, a shutdown."""

    PARTS = ("cpu", "pmic", "battery")

    def __init__(self, cfg):
        self.cfg = cfg
        self.level = 0.0
        self.over_since = {}

    def step(self, temps, now):
        worst = -100.0
        for part in self.PARTS:
            t = temps.get(part)
            if t is None:
                self.over_since.pop(part, None)
                continue
            worst = max(worst, t - self.cfg[f"thermal.{part}_throttle"])
            if t >= self.cfg[f"thermal.{part}_shutdown"]:
                since = self.over_since.setdefault(part, now)
                if now - since >= self.cfg["thermal.shutdown_after"]:
                    return "overheat"
            else:
                self.over_since.pop(part, None)
        # Quick to slow down, slow to speed up again, and never resting below a
        # limit: load that lasts ends up close to the limit, not far under it.
        if worst > 0:
            self.level = min(1.0, self.level + 0.02 + 0.02 * min(worst, 10))
        else:
            self.level = max(0.0, self.level - 0.004 * min(-worst, 10))
        return None


def cool_enough(temps, limit):
    """After an overheat shutdown: may the server start again?"""
    known = [temps.get(p) for p in ("cpu", "pmic", "battery")]
    known = [t for t in known if t is not None]
    return bool(known) and max(known) < limit


def charged_enough(b, cfg):
    """After an empty battery: is there a reserve again, so that a weak supply
    does not lead to an endless series of starts and shutdowns?"""
    return b["soc"] is not None and b["soc"] >= cfg["power.emergency_level"] + 5
