"""Settings: /etc/phonectl/phonectl.conf plus /etc/phonectl/phonectl.conf.d/*.conf.

INI format. Every setting has a default and an allowed range, so a missing or
mistyped line can never disable a protection: the default is used and the
problem is reported.
"""
import configparser
import glob
import os

CONF = os.environ.get("PHONECTL_CONF", "/etc/phonectl/phonectl.conf")

# section.key: (default, minimum, maximum) for numbers, and optionally a word
#              that is allowed instead of a number,
#              (default, choices) for words, (default,) for booleans
SPEC = {
    "battery.charge_start": (40, 15, 95),
    "battery.charge_stop": (55, 20, 100),
    "battery.charge_current_ma": (500, 100, 1950),
    "battery.charge_min_temp": (10.0, 0.0, 20.0),
    "battery.charge_max_temp": (40.0, 20.0, 45.0),
    "battery.input_limit_max_ma": (2000, 500, 3000),
    "battery.firmware_backstop": (True,),
    "power.shutdown_delay": (300, 0, 86400, "never"),
    "power.emergency_level": (10, 3, 50),
    "power.emergency_voltage_mv": (3300, 3000, 3600),
    "power.standby_after_poweroff": (True,),
    "thermal.battery_throttle": (40.0, 35.0, 50.0),
    "thermal.battery_shutdown": (52.0, 45.0, 58.0),
    "thermal.cpu_throttle": (80.0, 50.0, 95.0),
    "thermal.cpu_shutdown": (102.0, 80.0, 105.0),
    "thermal.pmic_throttle": (85.0, 50.0, 95.0),
    "thermal.pmic_shutdown": (105.0, 80.0, 112.0),
    "thermal.shutdown_after": (20, 5, 300),
    "thermal.restart_below": (40.0, 25.0, 45.0),
    "display.timeout": (60, 0, 86400),
    "display.countdown": (60, 0, 3600),
    "display.brightness": (30, 10, 100),
    "display.refresh": (2, 1, 60),
    "buttons.long_press": (3.0, 1.0, 6.0),
    "buttons.battery_hold": (3.0, 1.0, 6.0),
    "buttons.maintenance_hold": (3.0, 1.0, 10.0),
    "buttons.brightness_step": (10, 1, 50),
    "maintenance.usb_network": ("maintenance", ("maintenance", "always")),
    "maintenance.offline_rescue": (300, 0, 86400),
    "maintenance.timeout": (3600, 0, 86400),
    "boot.healthy_after": (60, 10, 600),
    "boot.deadline": (600, 120, 3600),
}


class Config(dict):
    """Flat mapping 'section.key' -> value. `problems` lists rejected input."""

    def __init__(self, path=None):
        super().__init__({k: v[0] for k, v in SPEC.items()})
        self.problems = []
        self.path = path or CONF
        self.load()

    def load(self):
        for f in [self.path] + sorted(glob.glob(self.path + ".d/*.conf")):
            if not os.path.exists(f):
                continue
            cp = configparser.ConfigParser(inline_comment_prefixes=("#", ";"))
            try:
                with open(f, encoding="utf-8") as fh:
                    cp.read_file(fh)
            except (configparser.Error, OSError, UnicodeDecodeError) as e:
                self.problems.append(f"{f}: {str(e).splitlines()[0]}")
                continue
            for sec in cp.sections():
                for key, raw in cp.items(sec):
                    self._set(f"{sec}.{key}", raw, f)
        self._cross_check()

    def changed(self):
        """Settings that differ from the defaults."""
        return {k: v for k, v in self.items() if v != SPEC[k][0]}

    def _set(self, name, raw, src):
        try:
            self[name] = parse(name, raw)
        except ValueError as e:
            self.problems.append(f"{os.path.basename(src)}: {e}")

    def _cross_check(self):
        """Settings that only make sense together fall back together."""
        def fallback(why, *names):
            self.problems.append(f"{why}; using defaults for {', '.join(names)}")
            for n in names:
                self[n] = SPEC[n][0]
        if self["battery.charge_start"] + 2 > self["battery.charge_stop"]:
            fallback("battery.charge_start must be at least 2 below charge_stop",
                     "battery.charge_start", "battery.charge_stop")
        if self["power.emergency_level"] >= self["battery.charge_start"]:
            fallback("power.emergency_level must be below battery.charge_start",
                     "power.emergency_level", "battery.charge_start", "battery.charge_stop")
        for part in ("battery", "cpu", "pmic"):
            lo, hi = f"thermal.{part}_throttle", f"thermal.{part}_shutdown"
            if self[lo] + 3 > self[hi]:
                fallback(f"{lo} must be at least 3 below {hi}", lo, hi)


def parse(name, raw):
    """Text to a checked value. Raises ValueError with a readable reason."""
    if name not in SPEC:
        raise ValueError(f"unknown setting {name}")
    spec, raw = SPEC[name], str(raw).strip()
    default = spec[0]
    if isinstance(default, bool):
        table = {"yes": True, "true": True, "on": True, "1": True,
                 "no": False, "false": False, "off": False, "0": False}
        if raw.lower() not in table:
            raise ValueError(f"{name}: '{raw}' is not yes or no")
        return table[raw.lower()]
    if isinstance(default, str):
        if raw not in spec[1]:
            raise ValueError(f"{name}: '{raw}' is not one of {', '.join(spec[1])}")
        return raw
    word = spec[3] if len(spec) > 3 else None
    if word and raw.lower() == word:
        return word
    try:
        val = type(default)(raw)
    except ValueError:
        raise ValueError(f"{name}: '{raw}' is not a number{f' or {word}' if word else ''}") from None
    if not spec[1] <= val <= spec[2]:      # also rejects NaN
        raise ValueError(f"{name}: {raw} is outside {spec[1]}..{spec[2]}")
    return val


def show(val):
    return {True: "yes", False: "no"}[val] if isinstance(val, bool) else str(val)


def save(values, path=None):
    """Write {name: value} to phonectl.conf.d/90-local.conf, all or nothing."""
    values = {k: parse(k, v if not isinstance(v, bool) else show(v)) for k, v in values.items()}
    d = (path or CONF) + ".d"
    f = os.path.join(d, "90-local.conf")
    os.makedirs(d, exist_ok=True)
    cp = configparser.ConfigParser()
    old = None
    if os.path.exists(f):
        with open(f, "rb") as fh:
            old = fh.read()
        cp.read(f, encoding="utf-8")
    for name, val in values.items():
        sec, key = name.split(".")
        if not cp.has_section(sec):
            cp.add_section(sec)
        cp.set(sec, key, show(val))
    # the combination has to be valid too, not just the single value
    before = set(Config(path).problems)
    tmp = f + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
        fh.write("# Written by `phonectl set`. Overrides /etc/phonectl/phonectl.conf.\n")
        cp.write(fh)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, f)
    new = [p for p in Config(path).problems if p not in before]
    if new:
        if old is None:
            os.unlink(f)
        else:
            with open(f, "wb") as fh:
                fh.write(old)
        raise ValueError("; ".join(new))
    return values
