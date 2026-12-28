"""The screens of the phone's display: values in, coloured text lines out."""
import time

from .power import last_seconds

RESET, BOLD, GREY = "\033[0m", "\033[1m", "\033[90m"
RED, GREEN, YELLOW, CYAN = "\033[91m", "\033[92m", "\033[93m", "\033[96m"
ON_RED, ON_ORANGE, ON_CYAN = "\033[1;37;41m", "\033[1;37;43m", "\033[30;46m"

MODES = {"charge": "Charging slowly", "hold": "Holding charge", "firmware": "Firmware charging",
         "battery": "On battery", "unknown": "No charger data"}
ALARMS = {"power-loss": "POWER LOST", "battery-empty": "LOW BATTERY", "overheat": "OVERHEATING"}
SENSORS = (("cpu", "CPU"), ("pmic", "PMIC"), ("battery", "Bat"))


# --- building blocks -------------------------------------------------------
def plain_len(s):
    n, i = 0, 0
    while i < len(s):
        if s[i] == "\033":
            i = s.index("m", i) + 1
        else:
            n += 1
            i += 1
    return n


def fit(s, width):
    """Cut to width without breaking colour codes, pad with spaces."""
    out, n, i = [], 0, 0
    while i < len(s) and n < width:
        if s[i] == "\033":
            j = s.index("m", i) + 1
            out.append(s[i:j])
            i = j
        else:
            out.append(s[i])
            n += 1
            i += 1
    return "".join(out) + RESET + " " * (width - n)


def ink(text, colour=BOLD):
    if text == "--":            # a missing value looks the same everywhere
        colour = GREY
    return f"{colour}{text}{RESET}" if colour else str(text)


def badge(text, colour):
    return ink(f" {text} ", colour)


def pair(left, right, width):
    return left + " " * max(1, width - plain_len(left) - plain_len(right)) + right


def center(text, width):
    return " " * max(0, (width - plain_len(text)) // 2) + text


def section(title, width):
    return ink(title, CYAN) + " " + rule(width - len(title) - 1)


def rule(width):
    return ink("─" * max(0, width), GREY)


def meter(pct, width, colour, glyph="■"):
    """Never looks empty above 0 % or full below 100 %."""
    width = max(0, width)
    pct = pct or 0
    n = width if pct >= 100 else 0 if pct <= 0 else min(width - 1, max(1, round(width * pct / 100)))
    n = max(0, n)
    return ink(glyph * n, colour) + ink(glyph * (width - n), GREY)


def wrap(text, width):
    return [text[i:i + width] for i in range(0, len(text), width)] or [""]


def wrap_words(text, width):
    lines, cur = [], ""
    for w in text.split():
        if cur and len(cur) + 1 + len(w) > width:
            lines.append(cur)
            cur = w
        else:
            cur = f"{cur} {w}".strip()
    return lines + [cur]


def frame(body, foot, width, height):
    """Body at the top, foot at the bottom."""
    body = body[:max(0, height - len(foot) - 1)]
    body = body + [""] * (height - len(body) - len(foot))
    return [fit(x, width) for x in body + foot][:height]


def middle(block, width, height, head=(), foot=()):
    """The block in the middle of the whole display, whatever is above or below it."""
    top = max(len(head), (height - len(block)) // 2)
    body = [*head, *[""] * (top - len(head)), *(center(x, width) for x in block)]
    return frame(body, list(foot), width, height)


# --- values ----------------------------------------------------------------
def duration(s):
    s = int(s)
    d, h, m = s // 86400, s % 86400 // 3600, s % 3600 // 60
    return f"{d}d {h}h {m}m" if d else f"{h}h {m}m" if h else f"{m}m {s % 60}s"


def percent(v):
    return "--" if v is None else f"{v:.0f}%"


def grade(v, warn, bad, normal=BOLD):
    return GREY if v is None else RED if v >= bad else YELLOW if v >= warn else normal


def amount(used, total):
    """Bytes as '2.8/7.5 GiB'."""
    if not total:
        return "--"
    return "/".join(f"{v:.1f}" if v < 10 else f"{v:.0f}" for v in (used / 2 ** 30, total / 2 ** 30)) + " GiB"


def rate(v):
    """Bytes per second, never more than 8 characters."""
    if v is None:
        return "--"
    for unit in ("B/s", "kB/s", "MB/s"):
        if v < 999.5:
            return f"{v:.1f} {unit}" if v < 99.95 and unit == "MB/s" else f"{v:.0f} {unit}"
        v /= 1000
    return f"{v:.1f} GB/s"


def battery_colour(soc, cfg):
    return GREY if soc is None else RED if soc <= cfg["power.emergency_level"] + 5 else \
        YELLOW if soc < cfg["battery.charge_start"] - 5 else GREEN


def temperature(key, v, cfg):
    colour = grade(v, cfg[f"thermal.{key}_throttle"] - 5, cfg[f"thermal.{key}_shutdown"] - 5)
    return ink("--" if v is None else f"{v:.0f}°C", colour)


def reserve(cfg):
    """The charge at which the server starts again, see power.charged_enough()."""
    return f"{cfg['power.emergency_level'] + 5}%"


def hints(cfg, width, volume="Maintenance", counting=False):
    battery = [pair("Run on battery", ink(f"Hold Vol+ {cfg['buttons.battery_hold']:g}s", YELLOW), width)]
    return [rule(width), *(battery if counting else []),
            pair(volume, ink(f"Hold both Vol {cfg['buttons.maintenance_hold']:g}s"), width),
            pair("Shut down", ink(f"Hold Power {cfg['buttons.long_press']:g}s"), width)]


# --- status ----------------------------------------------------------------
def render(s, cfg, width, height=None):
    """List of exactly `height` strings, each `width` characters wide. Without a
    height, for `phonectl status`: all values, as many lines as they need and
    nothing about buttons."""
    terminal = height is None
    p, left = s["power"], s["power"].get("shutdown_in")
    clock = time.strftime("%H:%M", time.localtime(s["time"]))
    out = [pair(badge(s["host"][:max(4, width - 8)], ON_CYAN), ink(clock), width), ""]

    title = what = None
    if p.get("stopping"):
        title, what = ALARMS[p["stopping"]], "Shutting down"
    elif left is not None:
        title, what = ALARMS["power-loss"], f"Off in {f'{left}s' if left < 60 else duration(left)}"
    if title and not terminal and (p.get("stopping") or last_seconds(left, cfg)):
        block = [badge(title, ON_RED), "", ink(what, RED), "", *alarm(s, cfg)]
        return middle(block, width, height, out, [] if p.get("stopping") else hints(cfg, width, counting=True))
    if title:
        out += [pair(badge(title, ON_RED), ink(what, RED), width)]
        out += ["" if p.get("stopping") else ink("Reconnect power to stay on."), ""]
        if terminal and not p.get("stopping"):
            out[-1:] = ["Or: sudo phonectl run-on-battery", ""]

    out += [section("POWER", width), *battery_rows(s, cfg, width)]
    cells = [f"{label} {temperature(key, s['temps'].get(key), cfg)}" for key, label in SENSORS]
    gap = max(2, width - sum(map(plain_len, cells)))
    out += ["", section("TEMPERATURE", width),
            cells[0] + " " * (gap // 2) + cells[1] + " " * (gap - gap // 2) + cells[2]]
    if p.get("throttle"):
        out.append(pair(ink("Thermal throttling", YELLOW), ink(f"{p['throttle'] * 100:.0f}%", YELLOW), width))
    out += ["", section("SYSTEM", width), *system_rows(s, width)]

    out += ["", section("NETWORK", width)]
    if terminal:
        return [fit(x, width) for x in out + network_rows(s["networks"], cfg, width)]
    foot = hints(cfg, width, counting=left is not None and not p.get("stopping"))
    if s.get("trial"):
        foot.insert(0, pair("New system", ink(f"On trial, slot {(s.get('slot') or '?').upper()}", YELLOW), width))
    if s.get("usb_closing"):        # maintenance mode has ended, a login over USB has not
        foot[:0] = [ink("Maintenance off", YELLOW), pair("USB network", ink("Closes after logout", YELLOW), width)]
    room = height - len(foot) - 1 - len(out)
    return frame(out + network_rows(s["networks"], cfg, width, room), foot, width, height)


def alarm(s, cfg):
    """What matters when the server is about to go off: the cause and the way back."""
    b, why = s["battery"], s["power"].get("stopping")
    if why == "overheat":
        known = [(t - cfg[f"thermal.{key}_shutdown"], key, label) for key, label in SENSORS
                 if (t := s["temps"].get(key)) is not None]
        key, label = max(known)[1:] if known else SENSORS[0]        # the one that caused it
        return [f"{'Battery' if key == 'battery' else label} {temperature(key, s['temps'].get(key), cfg)}", "",
                ink("Keep power connected." if b["external"] else "Connect power.", YELLOW),
                ink(f"Starts below {cfg['thermal.restart_below']:g}°C.")]
    level = battery_block(b["soc"], cfg)
    if why == "battery-empty":
        return [*level, "", ink("Use a stronger charger." if b["external"] else "Connect a charger.", YELLOW),
                ink(f"Starts at {reserve(cfg)}.")]
    if why:
        return [*level, "", ink("Starts when power returns.")]
    return [ink("Reconnect power to stay on.", YELLOW), "", *level]


def battery_block(soc, cfg):
    colour = battery_colour(soc, cfg)
    return [f"Battery {ink(percent(soc), colour)}", meter(soc, 21, colour)]


def battery_rows(s, cfg, width):
    b, soc = s["battery"], s["battery"]["soc"]
    if soc is None:
        out = [pair("Battery", ink("No battery data", YELLOW), width)]
    else:
        colour = battery_colour(soc, cfg)
        out = [pair(f"Battery {ink(f'{soc}%', colour)}", ink(MODES.get(s["power"].get("mode"), "Starting")), width),
               meter(soc, width, colour)]
    ma, mv = b["current_ma"], b["voltage_mv"]
    if ma is not None and mv is not None:
        out.append(pair("Battery flow", ink(f"{ma:+.0f} mA  {ma * mv / 1e6:+.2f} W"), width))
    if b["external"]:
        kind = f"USB {b['input_type'] or ''}".strip()
        volts = ink(f"{b['input_mv'] / 1000:.1f} V" if b["input_mv"] else "--")
        out += [pair("Input", f"{ink(kind)}  {volts}", width),
                pair("Charge limits", ink(f"{cfg['battery.charge_start']}-{cfg['battery.charge_stop']}%"), width)]
    elif b["external"] is False:
        out.append(pair("Shuts down at", ink(f"{cfg['power.emergency_level']}%"), width))
    return out


def system_rows(s, width):
    m, d = s["memory"], s["disk"]
    out = []
    for label, pct, detail, warn, bad in (
            ("CPU", s["cpu"], None, 70, 90),
            ("RAM", 100 * m["used_kb"] / m["total_kb"] if m["total_kb"] else None,
             amount(m["used_kb"] * 1024, m["total_kb"] * 1024), 75, 90),
            ("Disk", 100 * d["used"] / d["total"] if d["total"] else None, amount(d["used"], d["total"]), 80, 92)):
        colour = grade(pct, warn, bad)
        warning = colour in (YELLOW, RED)
        # the percentage is the reading; the amount only stands out as a warning
        right = ink(detail, colour if warning else "") if detail else "Load " + ink(s["load"])
        dots = meter(pct, width - 24, colour if warning else CYAN, "•")
        out.append(pair(f"{label:<5}{' ' * (4 - len(percent(pct)))}{ink(percent(pct), colour)}  {dots}", right, width))
    if s["drives"]:
        out.append(pair("External drives", ink(s["drives"]), width))
    return out + [pair("Uptime", ink(duration(s["uptime"])), width)]


# --- network ---------------------------------------------------------------
def addresses(nets):
    """[(interface, address)] of the active ones. IPv6 only if none has IPv4,
    None for one that has only IPv6 while another has IPv4."""
    active = [n for n in nets if n["up"] and (n["ip"] or n["ip6"])]
    family = "ip" if any(n["ip"] for n in active) else "ip6"
    return [(n, n[family]) for n in active]


def address_lines(ip, width):
    out, width = [], max(1, width)
    while len(ip) > width:
        cut = ip.rfind(":", 0, min(width, 25)) + 1 or width
        out.append(ink(ip[:cut]))
        ip = ip[cut:]
    return out + [ink(ip)]


def network_rows(nets, cfg, width, room=float("inf")):
    """Addresses before rates, and a count of what does not fit into `room` lines."""
    blocks = []
    for n, ip in addresses(nets):
        left, sig = ink(f"• {n['name']}", GREEN), n.get("signal")
        if sig:
            left += " " + ink(f"{sig} dBm", grade(-sig, 68, 78, ""))
        right = ink(ip) if ip else ink("No IPv4", YELLOW)
        if plain_len(left) + plain_len(right) < width:
            head = [pair(left, right, width)]
        else:
            head = [left, *(address_lines(ip, width) if ip else [right])]
        rates = pair(f"↓ {ink(rate(n.get('rx_rate')))}", f"↑ {ink(rate(n.get('tx_rate')))}", width)
        blocks.append((head, [rates]))
    if cfg["maintenance.usb_network"] == "always" and not any(n["name"] == "usb0" for n, _ in addresses(nets)):
        blocks.append(([pair(ink("•", YELLOW) + ink(" usb0", GREEN), ink("No link", YELLOW), width)], []))
    if not blocks:
        return [ink("Not connected", YELLOW)]
    full = [head + rates for head, rates in blocks]
    return limit(full if sum(map(len, full)) <= room else [head for head, _ in blocks], room)


def limit(blocks, room):
    out = []
    for i, block in enumerate(blocks):
        more = i + 1 < len(blocks)
        if len(out) + len(block) + more > room:
            return out + [f"+ {len(blocks) - i} more"]
        out += block
    return out


# --- other screens ---------------------------------------------------------
def maintenance(info, cfg, width, height):
    """info: user, usb (address or None), error, ssh (does it run), networks, fingerprint, remaining"""
    left = info.get("remaining")
    out = [pair(badge("MAINTENANCE", ON_ORANGE),
                ink("No timeout" if left is None else f"{duration(left)} left", YELLOW), width), ""]
    others = [(n["name"], ip) for n, ip in addresses(info["networks"]) if ip and ip != info["usb"]]
    key = host_key(info["fingerprint"], width)
    foot = hints(cfg, width, "Exit")

    if info["usb"]:
        out += [section("USB LOGIN", width), "1. Connect USB to a computer.", "2. After 10 seconds, run:", "",
                *login(info["user"], info["usb"], width), "", *key]
        tail = ["", section("REINSTALL", width), "Open the installer and select", ink("Reinstall over SSH") + "."]
    else:
        out += usb_error(info.get("error") or "", width) if info["ssh"] else [ink("SSH failed to start", RED)]
        if info["ssh"] and others:
            ip = others[0][1]
            short = len(f"ssh {info['user']}@{ip}") <= width
            tail = ["", section("LAN LOGIN", width), "Try on a computer:" if short else "Use the address above with:",
                    "", *login(info["user"], ip if short else "ADDRESS", width), "", *key]
        else:
            tail = ["", section("NEXT STEP", width), "Restart with both volume", "buttons held for rescue."]
    if others:
        rows = [[pair(name, ink(ip), width)] if len(name) + len(ip) < width else [name, *address_lines(ip, width)]
                for name, ip in others]
        out += ["", section("OTHER ADDRESSES" if info["usb"] else "NETWORK", width)]
        out += limit(rows, height - len(foot) - 1 - len(out) - len(tail))
    return frame(out + tail, foot, width, height)


def login(user, address, width):
    """Continued on the next line if it is too long, never cut."""
    return [ink(x, GREEN) for x in wrap(f"ssh {user}@{address}", width)]


def host_key(fingerprint, width):
    kind, _, value = fingerprint.partition(":")
    if not value:
        kind, value = "SHA256", fingerprint
    return [section("HOST KEY", width), f"ED25519 / {kind}", *map(ink, wrap(value, min(24, width)))]


def usb_error(text, width):
    out = [ink("USB network unavailable", RED)]
    if "no USB device controller" in text:
        return out + ["No USB device controller.", "Check for USB host mode."]
    return out + wrap_words(text.removeprefix("usb-net: "), width)


def standby(reason, b, temps, cfg, width, height):
    soc = b["soc"]
    level, title, then = battery_block(soc, cfg), ink("Standby"), "Press Power to start."
    if reason == "battery-empty":
        title, then = ink("Low battery", YELLOW), f"Starts at {reserve(cfg)}."
    elif reason == "overheat":
        # all sensors have to be below the limit, see power.cool_enough()
        known = [t for key, _ in SENSORS if (t := temps.get(key)) is not None]
        hottest = f"{max(known):.0f}°C" if known else "--"
        level = [f"Temperature {ink(hottest, YELLOW)}", level[0]]
        title, then = ink("Cooling down", YELLOW), f"Starts below {cfg['thermal.restart_below']:g}°C."
    return middle([badge("SERVER OFF", ON_CYAN), "", title, "", *level, "", ink(then)], width, height)


def shutting_down(width, height):
    return middle([badge("SHUTTING DOWN", ON_ORANGE), "", ink("Release the Power button.")], width, height)
