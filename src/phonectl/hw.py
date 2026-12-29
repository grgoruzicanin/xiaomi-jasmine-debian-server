"""Access to the hardware through sysfs. PHONECTL_SYSROOT redirects it for tests."""
import glob
import math
import os

from . import device

ROOT = os.environ.get("PHONECTL_SYSROOT", "")
PSY = "/sys/class/power_supply/"
BAT = PSY + "qcom-battery/"
USB = PSY + "pm660-charger/"
PD = PSY + "tcpm-source-psy-*/"
CPUFREQ = "/sys/devices/system/cpu/cpufreq/"
CPUS = "/sys/devices/system/cpu/"
PMIC_ZONES = ("pm660-thermal", "pm660l-thermal")
# mA a USB port promises without Type-C or Power Delivery saying more
PORT_CURRENT = {"SDP": 500, "CDP": 1500, "DCP": 1500}


def read(path, default=None):
    # Dozens of these files are read every few seconds: without Python's file
    # objects that takes a fraction of the processor time.
    try:
        fd = os.open(ROOT + path, os.O_RDONLY | os.O_CLOEXEC)
        try:
            data = b""
            while chunk := os.read(fd, 65536):
                data += chunk
        finally:
            os.close(fd)
    except OSError:
        return default
    return data.decode("utf-8", "replace").strip("\x00\n ")


def read_int(path, default=None):
    try:
        return int(read(path))
    except (TypeError, ValueError):
        return default


def write(path, value):
    with open(ROOT + path, "w", encoding="ascii") as f:
        f.write(str(value))


def paths(pattern):
    return [p[len(ROOT):] for p in sorted(glob.glob(ROOT + pattern))]


def _scaled(path, div):
    v = read_int(path)
    return None if v is None else v / div


def battery():
    """Battery and external power. Currents in mA, positive = charging."""
    usb = read_int(USB + "online")
    return {
        "soc": read_int(BAT + "capacity"),
        "status": read(BAT + "status"),
        "current_ma": _scaled(BAT + "current_now", 1000),
        "voltage_mv": _scaled(BAT + "voltage_now", 1000),
        "temp": _scaled(BAT + "temp", 10),
        "usb": usb,
        "external": None if usb is None else bool(usb),     # None = unknown: the charger does not answer
        "input_mv": _scaled(USB + "voltage_now", 1000),
        "input_ma": _scaled(USB + "current_now", 1000),
        "input_type": supply()[0],
    }


def supply():
    """What feeds the phone: (kind, mA it offers)."""
    kind = _selected(read(USB + "usb_type", ""))
    kind, ma = ("" if kind == "Unknown" else kind), PORT_CURRENT.get(kind, 500)
    for p in paths(PD.rstrip("/")):
        if read_int(p + "/online"):
            offer = (read_int(p + "/current_max") or 0) // 1000
            if offer > ma:
                kind, ma = "PD" if _selected(read(p + "/usb_type", "")).startswith("PD") else "Type-C", offer
    return kind, ma


def cable():
    """What is connected: USB power, anything in the USB port.
    None while the charger is not answering."""
    usb = read_int(USB + "online")
    if usb is None:
        return None
    return bool(usb), os.path.exists(ROOT + "/sys/class/typec/port0-partner")


def _selected(text):
    for w in text.split():
        if w.startswith("["):
            return w.strip("[]")
    return ""


def set_input_limit(ma):
    """Most the phone may take from USB, for the system and the battery together."""
    write(USB + "current_max", int(ma) * 1000)


def set_charging(ma):
    """Charge the battery with up to this current. 0: do not charge it, the
    system keeps running from USB."""
    want = "auto" if ma else "inhibit-charge"
    if ma:
        write(USB + "constant_charge_current", int(ma) * 1000)
    write(USB + "charge_behaviour", want)
    if ROOT == "" and _selected(read(USB + "charge_behaviour", "")) != want:
        raise OSError(f"the charger did not accept {want}")


def set_charge_voltage(mv):
    """The charger never charges the battery above this voltage."""
    write(USB + "constant_charge_voltage", int(mv) * 1000)


_zones = {}


def temperatures(*, battery_temp=None):
    """Hottest CPU and PMIC sensor and the battery, in degrees Celsius."""
    if not _zones:
        for z in paths("/sys/class/thermal/thermal_zone*"):
            name = read(z + "/type", "")
            if name.startswith(("cpu", "pwr-cluster")):
                _zones.setdefault("cpu", []).append(z)
            elif name in PMIC_ZONES:
                _zones.setdefault("pmic", []).append(z)
            elif name.startswith("gpu"):
                _zones.setdefault("gpu", []).append(z)
    out = {}
    for part in ("cpu", "pmic", "gpu"):
        vals = [read_int(z + "/temp") for z in _zones.get(part, [])]
        vals = [v / 1000 for v in vals if v is not None and -40000 < v < 200000]
        out[part] = max(vals) if vals else None
    out["battery"] = _scaled(BAT + "temp", 10) if battery_temp is None else battery_temp
    return out


def cpu_policies():
    """{policy path: available frequencies ascending}"""
    out = {}
    for p in paths(CPUFREQ + "policy*"):
        freqs = read(p + "/scaling_available_frequencies", "")
        freqs = sorted(int(f) for f in freqs.split())
        if freqs:
            out[p] = freqs
    return out


def cores_by_speed():
    """'online' files of all processor cores but the first, fast cores first."""
    return sorted((p for p in paths(CPUS + "cpu[0-9]*/online") if "/cpu0/" not in p), reverse=True,
                  key=lambda p: (read_int(os.path.dirname(p) + "/cpu_capacity", 0), p))


def cap_cpus(level, policies):
    """Limit CPU clocks. level 0 = no limit, 1.0 = lowest useful clock. A kernel
    without clock control switches fast cores off instead."""
    level = min(max(level, 0.0), 1.0)
    for p, freqs in policies.items():
        if not read(p + "/affected_cpus", ""):
            continue                    # its cores are asleep (off mode): empty or not readable
        idx = round((len(freqs) - 1) * (1 - level * 0.85))
        write(p + "/scaling_max_freq", freqs[idx])
    if not policies:
        cores = cores_by_speed()
        for i, p in enumerate(cores):
            want = int(i >= math.ceil(level * 4 - 0.01))
            if read_int(p) != want:
                write(p, want)


def machine_matches():
    return device.COMPATIBLE in (read("/proc/device-tree/compatible", "") or "").split("\x00")
