"""Collects what the status screen, `phonectl status` and reports show."""
import os
import socket
import struct
import time

from . import hw, state

try:
    import fcntl
except ImportError:             # tests on other systems
    fcntl = None

SHOWN_NET = ("wl", "en", "eth", "usb", "ww", "rmnet", "qmap", "bnep", "wg", "tailscale")


SHORTEST = 0.4      # s between samples; draws in quick succession repeat the last result


class CpuMeter:
    """Load since the last call, None until there are two samples to compare."""
    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self.at = self.last = self.result = None

    def percent(self):
        now = self.clock()
        if self.at is not None and now - self.at < SHORTEST:
            return self.result
        self.at = now
        v = [int(x) for x in (hw.read("/proc/stat", "") or "cpu 0 0 0 0 0").split("\n")[0].split()[1:]]
        idle, total = v[3] + (v[4] if len(v) > 4 else 0), sum(v[:8])
        last, self.last = self.last, (idle, total)
        self.result = 100.0 * (1 - (idle - last[0]) / (total - last[1])) if last and total > last[1] else None
        return self.result


class NetMeter:
    """Adds rx_rate and tx_rate, bytes per second, to the interfaces: the change
    since the last call, None until there are two samples to compare."""
    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self.at, self.last, self.rates = None, {}, {}

    def measure(self, nets):
        now = self.clock()
        if self.at is None or now - self.at >= SHORTEST:
            self.rates = {}
            for n in nets:
                old = self.last.get(n["name"])
                # smaller counters: the interface was removed and came back
                if old and n["up"] and n["rx"] >= old[0] and n["tx"] >= old[1]:
                    dt = now - self.at
                    self.rates[n["name"]] = (n["rx"] - old[0]) / dt, (n["tx"] - old[1]) / dt
            self.last = {n["name"]: (n["rx"], n["tx"]) for n in nets if n["up"]}
            self.at = now
        for n in nets:
            n["rx_rate"], n["tx_rate"] = self.rates.get(n["name"], (None, None))


def memory():
    m = {}
    for line in (hw.read("/proc/meminfo", "") or "").split("\n"):
        k, _, v = line.partition(":")
        m[k] = int(v.split()[0]) if v.split() else 0
    total = m.get("MemTotal", 0)
    return {"total_kb": total, "used_kb": total - m.get("MemAvailable", total)}


def ipv4(name):
    if fcntl is None:
        return None
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        try:
            r = fcntl.ioctl(s.fileno(), 0x8915, struct.pack("256s", name[:15].encode()))
            return socket.inet_ntoa(r[20:24])
        except OSError:
            return None


def ipv6():
    out = {}
    for line in (hw.read("/proc/net/if_inet6", "") or "").split("\n"):
        f = line.split()
        if len(f) == 6 and f[3] == "00":        # global scope
            addr = socket.inet_ntop(socket.AF_INET6, bytes.fromhex(f[0]))
            if not addr.startswith("fd") or f[5] not in out:
                out[f[5]] = addr
    return out


def networks():
    out, six = [], ipv6()
    for p in hw.paths("/sys/class/net/*"):
        name = os.path.basename(p)
        if not name.startswith(SHOWN_NET):
            continue
        if name.startswith("rmnet_ipa"):        # carrier of the modem links, never has an address
            continue
        up = hw.read(p + "/operstate") in ("up", "unknown")
        addr = ipv4(name) if up else None
        out.append({"name": name, "up": up, "ip": addr, "ip6": six.get(name) if up else None,
                    "rx": hw.read_int(p + "/statistics/rx_bytes", 0),
                    "tx": hw.read_int(p + "/statistics/tx_bytes", 0)})
    return out


def wifi_signal(name):
    for line in (hw.read("/proc/net/wireless", "") or "").split("\n"):
        if line.strip().startswith(name + ":"):
            try:
                return int(float(line.split()[3]))
            except (IndexError, ValueError):
                return None
    return None


def disk(path="/"):
    try:
        s = os.statvfs(path)
        return {"total": s.f_blocks * s.f_frsize, "used": (s.f_blocks - s.f_bfree) * s.f_frsize}
    except (OSError, AttributeError):
        return {"total": 0, "used": 0}


def external_drives():
    n = 0
    for p in hw.paths("/sys/block/sd*"):
        try:
            n += "/usb" in os.readlink(hw.ROOT + p)     # leads to the device
        except OSError:
            pass
    return n


def uptime():
    try:
        return float(hw.read("/proc/uptime", "0").split()[0])
    except (ValueError, IndexError):
        return 0.0


# powerd cancels its countdown on this signal
RUN_ON_BATTERY = ("systemctl", "kill", "--kill-whom=main", "--signal=SIGUSR1", "phonectl-powerd.service")


def counting_down():
    p = state.get(state.RUN, "power.json")
    return p.get("shutdown_at") is not None and not p.get("stopping")


def collect(cpu, net):
    power = state.get(state.RUN, "power.json")
    if power.get("shutdown_at") is not None:    # powerd writes this only every few seconds
        power["shutdown_in"] = max(0, int(power["shutdown_at"] - time.monotonic()))
    nets = networks()
    net.measure(nets)
    for n in nets:
        if n["name"].startswith("wl"):
            n["signal"] = wifi_signal(n["name"])
    boot = state.get(state.RUN, "boot.json")
    battery = hw.battery()
    return {
        "time": time.time(), "host": socket.gethostname(), "uptime": uptime(),
        "battery": battery, "temps": hw.temperatures(battery_temp=battery["temp"]),
        "power": power, "cpu": cpu.percent(),
        "load": (hw.read("/proc/loadavg", "0") or "0").split()[0], "memory": memory(), "disk": disk(),
        "drives": external_drives(), "networks": nets, "slot": boot.get("slot"), "trial": boot.get("trial", False),
        "usb_closing": bool(state.get(state.RUN, "usb-closing.json")),
    }
