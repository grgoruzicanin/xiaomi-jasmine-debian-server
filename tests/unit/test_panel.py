import copy
import os
import re
import subprocess

import pytest
from phonectl import hw, screen, state, status, tui
from phonectl.buttons import DOWN, POWER, UP, Buttons
from phonectl.config import Config
from phonectl.panel import Panel


@pytest.fixture
def cfg(tmp_path):
    return Config(str(tmp_path / "none"))


def play(b, events, until):
    """events: [(time, key, pressed)]; polls every 10 ms like deadlines would"""
    out, ev, t = [], list(events), 0.0
    while t <= until:
        while ev and ev[0][0] <= t + 1e-9:
            _, k, p = ev.pop(0)
            out += [(round(t, 2), g) for g in b.feed(k, p, t)]
        out += [(round(t, 2), g) for g in b.poll(t)]
        t += 0.01
    return out


def names(x):
    return [g for _, g in x]


def test_tap_and_long_press(cfg):
    assert names(play(Buttons(cfg), [(0, POWER, 1), (0.2, POWER, 0)], 5)) == ["tap"]
    r = play(Buttons(cfg), [(0, POWER, 1), (5, POWER, 0)], 6)
    assert names(r) == ["shutdown"] and 2.95 <= r[0][0] <= 3.05     # no tap on release


def test_volume(cfg):
    assert names(play(Buttons(cfg), [(0, UP, 1), (.1, UP, 0), (.5, DOWN, 1), (.6, DOWN, 0)], 2)) == ["up", "down"]


def test_both_volume_buttons(cfg):
    r = play(Buttons(cfg), [(0, UP, 1), (.3, DOWN, 1), (4, UP, 0), (4.1, DOWN, 0)], 6)
    assert names(r) == ["maintenance"] and 3.25 <= r[0][0] <= 3.35
    assert names(play(Buttons(cfg), [(0, UP, 1), (.1, DOWN, 1), (1, DOWN, 0), (1.1, UP, 0)], 6)) == []


def test_volume_up_held(cfg):
    r = play(Buttons(cfg), [(0, UP, 1), (5, UP, 0)], 6)
    assert names(r) == ["battery"] and 2.95 <= r[0][0] <= 3.05      # no brightness on release
    assert names(play(Buttons(cfg), [(0, UP, 1), (1, DOWN, 1), (6, UP, 0), (6, DOWN, 0)], 7)) == ["maintenance"]


def test_bootloader_combinations_do_nothing(cfg):
    for vol in (UP, DOWN):
        ev = [(0, vol, 1), (.1, POWER, 1), (8, POWER, 0), (8.1, vol, 0)]
        assert "shutdown" not in names(play(Buttons(cfg), ev, 9))
        assert "tap" not in names(play(Buttons(cfg), ev, 9))


def test_no_deadline_when_idle(cfg):
    b = Buttons(cfg)
    assert b.next_deadline() is None
    b.feed(POWER, True, 0)
    assert b.next_deadline() == 3


class FakeScreen:
    on, brightness, lines = False, 30, None

    def check(self):
        pass

    def size(self):
        return 33, 37

    def power(self, on):
        self.on = on

    def step(self, d):
        self.brightness += d

    def draw(self, lines):
        self.lines = lines


@pytest.fixture
def panel(cfg, tmp_path, monkeypatch):
    monkeypatch.setattr(state, "RUN", str(tmp_path / "run"))
    monkeypatch.setattr(status, "collect", lambda cpu, net: SAMPLE)
    now = {"t": 0.0}
    ran = []
    p = Panel(cfg, FakeScreen(), run=lambda *c: ran.append(" ".join(c)), clock=lambda: now["t"])
    p.now, p.ran = now, ran
    return p


def press(p, key, seconds=0.1):
    p.key(key, True)
    end = p.now["t"] + seconds
    while True:
        w = p.tick()
        if w is None or p.now["t"] + w >= end:
            break
        p.now["t"] += max(w, 0.001)
    p.now["t"] = end
    p.key(key, False)
    p.tick()


def test_display_toggles_and_times_out(panel):
    press(panel, POWER)
    assert panel.screen.on and panel.screen.lines
    press(panel, POWER)
    assert not panel.screen.on and panel.tick() is None     # nothing to wake up for
    press(panel, POWER)
    panel.now["t"] += 59
    panel.tick()
    assert panel.screen.on
    panel.now["t"] += 2
    panel.tick()
    assert not panel.screen.on


def test_events_wake_for_a_while_only(panel):
    panel.event(screen.CABLE)
    panel.tick()
    assert panel.screen.on
    panel.now["t"] += 61
    assert panel.tick() is None and not panel.screen.on


def test_loose_cable_does_not_keep_the_display_on(panel):
    lit = 0
    for _ in range(350):            # nearly an hour, every 10 s
        panel.event(screen.CABLE)
        panel.tick()
        lit += panel.screen.on
        panel.now["t"] += 10
    assert lit < 40 and not panel.screen.on
    panel.event(screen.ALERT)       # is shown all the same
    assert panel.screen.on
    panel.now["t"] += 61
    panel.tick()
    panel.event(screen.CABLE)       # and does not lift the limit
    assert not panel.screen.on
    press(panel, POWER)
    press(panel, POWER)
    assert not panel.screen.on
    panel.event(screen.CABLE)
    assert panel.screen.on


def test_alerts_do_not_use_up_the_limit(panel):
    for _ in range(30):
        panel.event(screen.ALERT)
        panel.now["t"] += 61
        panel.tick()
    panel.event(screen.CABLE)
    assert panel.screen.on


def test_wake_message(tmp_path, monkeypatch):
    monkeypatch.setattr(state, "RUN", str(tmp_path))
    screen.wake(screen.ALERT)       # nobody listens
    screen.listen().close()
    with screen.listen() as s:      # also after an unclean end
        for what in (screen.CABLE, screen.ALERT):
            screen.wake(what)
            assert s.recv(16) == what


def test_first_volume_press_only_wakes(panel):
    press(panel, UP)
    assert panel.screen.on and panel.screen.brightness == 30
    press(panel, UP)
    press(panel, DOWN)
    press(panel, DOWN)
    assert panel.screen.brightness == 20


def test_brightness_does_not_draw_but_keeps_the_display_on(panel):
    press(panel, POWER)
    panel.now["t"] += 1
    panel.tick()                    # the second draw, with current values
    panel.now["t"] += 0.5
    panel.screen.lines = None
    press(panel, UP)
    assert panel.screen.brightness == 40 and panel.screen.lines is None
    panel.now["t"] += 2
    panel.tick()
    assert panel.screen.lines       # the usual refresh goes on
    panel.now["t"] += 57
    panel.tick()
    assert panel.screen.on          # the press started the time again
    panel.now["t"] += 1
    panel.tick()
    assert not panel.screen.on


def test_brightness_is_written_only_when_it_changes(tmp_path, monkeypatch):
    light = tmp_path / "sys/class/backlight/panel"
    light.mkdir(parents=True)
    (light / "max_brightness").write_text("4095")
    (light / "brightness").write_text("4095")
    monkeypatch.setattr(hw, "ROOT", str(tmp_path))
    written, write = [], hw.write
    monkeypatch.setattr(hw, "write", lambda p, v: (written.append(p.split("/")[-1]), write(p, v)))
    s = screen.Screen(tty=os.devnull)
    s.power(True)
    assert "brightness" in written and hw.read_int("/sys/class/backlight/panel/brightness") == 369
    written.clear()
    s.power(False)
    s.power(True)
    assert "brightness" not in written
    s.step(10)
    assert written.count("brightness") == 1
    os.close(s.fd)


def test_volume_up_held_runs_on_battery_only_during_a_countdown(panel):
    kill = "systemctl kill --kill-whom=main --signal=SIGUSR1 phonectl-powerd.service"
    panel.wake()
    press(panel, UP, 4)
    assert not panel.ran and panel.screen.brightness == 40
    state.put(state.RUN, "power.json", {"shutdown_at": 100.0, "stopping": "power-loss"})
    press(panel, UP, 4)
    assert not panel.ran
    state.put(state.RUN, "power.json", {"shutdown_at": 100.0, "stopping": None})
    panel.sleep()
    press(panel, UP, 4)
    assert panel.ran == [kill] and panel.screen.on and panel.screen.brightness == 50


def test_long_press_shuts_down_once(panel):
    press(panel, POWER, 5)
    press(panel, POWER, 5)
    assert panel.ran == ["systemctl --no-block poweroff"]
    assert "SHUTTING DOWN" in "".join(panel.screen.lines)


def test_maintenance_toggles(panel):
    panel.key(UP, True)
    panel.key(DOWN, True)
    panel.now["t"] += 3.1
    panel.tick()
    assert panel.ran == ["systemctl --no-block start phonectl-maintenance.service"] and panel.screen.on


def test_standby_only_starts(panel):
    panel.standby = True
    press(panel, POWER, 5)
    assert panel.ran == []
    press(panel, POWER)
    assert panel.ran == ["systemctl --no-block start phonectl-leave-standby.service"]


SAMPLE = {
    "time": 1766610000, "host": "home-server", "uptime": 93784,
    "battery": {"soc": 62, "status": "Not charging", "current_ma": -12.0, "voltage_mv": 3921.0, "temp": 29.4,
                "usb": 1, "external": True, "input_mv": 5012.0, "input_ma": 300.0,
                "input_type": "PD"},
    "temps": {"cpu": 41.2, "pmic": 37.0, "gpu": 38.0, "battery": 29.4},
    "power": {"mode": "hold", "charge_ma": 0, "throttle": 0, "stopping": None, "shutdown_in": None},
    "cpu": 7.3, "load": "0.21", "memory": {"total_kb": 7079000, "used_kb": 1203000},
    "disk": {"total": 236e9, "used": 21e9}, "drives": 1,
    "networks": [
        {"name": "wlp1s0", "up": True, "ip": "192.168.8.104", "ip6": "2001:db8:1234:5678:9abc:def0:1234:5678",
         "rx": 123456789, "tx": 9876543, "signal": -52},
        {"name": "enx001122334455", "up": True, "ip": "192.168.8.105", "ip6": None, "rx": 1, "tx": 2},
        {"name": "wwan0", "up": True, "ip": "10.22.1.9", "ip6": None, "rx": 10000, "tx": 222}],
    "slot": "a", "trial": False}


def text(lines):
    return re.sub("\033\\[[0-9;]*m", "", "\n".join(lines))


def on_battery(**power):
    s = copy.deepcopy(SAMPLE)
    s["battery"].update(external=False, usb=0)
    s["power"].update(mode="battery", **power)
    return s


def test_screen_always_fits(cfg):
    empty = copy.deepcopy(SAMPLE)
    empty["battery"] = dict.fromkeys(empty["battery"])
    empty["temps"] = dict.fromkeys(empty["temps"])
    empty.update(power={}, cpu=None, networks=[], memory={"total_kb": 0, "used_kb": 0},
                 disk={"total": 0, "used": 0})
    alarms = [{**empty, "power": {"stopping": why}} for why in tui.ALARMS]
    for s in (SAMPLE, empty, on_battery(shutdown_in=42, throttle=0.5), on_battery(shutdown_in=4200), *alarms):
        for w, h in ((31, 35), (67, 75), (24, 20)):
            lines = tui.render(s, cfg, w, h)
            assert len(lines) == h and all(tui.plain_len(x) == w for x in lines)
    full = text(tui.render({**SAMPLE, "trial": True}, cfg, 31, 35))
    assert all(x in full for x in ("192.168.8.104", "192.168.8.105", "10.22.1.9", "62%", "40-55%", "On trial, slot A"))
    assert "2001:" not in full          # there is IPv4
    assert "slot" not in text(tui.render(SAMPLE, cfg, 31, 35))


def test_missing_values_look_the_same(cfg):
    s = copy.deepcopy(SAMPLE)
    s["battery"]["input_mv"] = None
    s.update(cpu=None, temps={}, disk={"total": 0, "used": 0}, memory={"total_kb": 0, "used_kb": 0})
    screens = [tui.render(s, cfg, 31, 35), tui.standby("overheat", {"soc": None}, {}, cfg, 31, 35),
               tui.standby("user", {"soc": None}, {}, cfg, 31, 35)]
    for out in map("".join, screens):
        assert out.count("--") == out.count(f"{tui.GREY}--{tui.RESET}") > 0


def test_terminal_output_is_as_long_as_its_content(cfg):
    s = {**SAMPLE, "networks": nets(*(f"10.0.0.{i}" for i in range(40)))}
    out = text(tui.render(s, cfg, 60)).split("\n")
    assert out[-1].startswith("↓") and "10.0.0.39" in out[-2]       # nothing left out, nothing added
    long = nets("2001:db8:aa12:34ff:ec15:9eff:fe42:8210")
    for width in (0, 1, 5):         # must come to an end
        assert tui.render({**SAMPLE, "networks": long}, cfg, width)


def test_countdown(cfg):
    near = text(tui.render(on_battery(shutdown_in=42), cfg, 31, 35))
    assert "Off in 42s" in near and "NETWORK" not in near
    far = text(tui.render(on_battery(shutdown_in=758), cfg, 31, 35))
    assert "Off in 12m 38s" in far and "NETWORK" in far
    assert all("Run on battery" in x and "Hold Vol+ 3s" in x for x in (near, far))
    assert "Run on battery" not in text(tui.render(on_battery(shutdown_in=None), cfg, 31, 35))
    terminal = text(tui.render(on_battery(shutdown_in=42), cfg, 60))
    assert "sudo phonectl run-on-battery" in terminal
    assert "Off in 42s" in terminal and "NETWORK" in terminal and "Hold" not in terminal


def test_shutdown_names_the_cause_and_the_way_back(cfg):
    hot = copy.deepcopy(SAMPLE)
    hot["power"]["stopping"] = "overheat"
    hot["temps"].update(cpu=70, battery=53)
    out = text(tui.render(hot, cfg, 31, 35))
    assert "Battery 53°C" in out and "CPU" not in out and "Starts below 40°C." in out
    out = text(tui.render(on_battery(stopping="battery-empty"), cfg, 31, 35))
    assert "Connect a charger." in out and "Starts at 15%." in out
    assert "Starts when power returns." in text(tui.render(on_battery(stopping="power-loss"), cfg, 31, 35))


def test_standby_screen(cfg):
    b, temps = {"soc": 56}, {"cpu": 47.0, "pmic": 52.0, "battery": None}
    assert "Press Power to start." in text(tui.standby("user", b, temps, cfg, 31, 35))
    assert "Starts at 15%." in text(tui.standby("battery-empty", b, temps, cfg, 31, 35))
    assert "Temperature 52°C" in text(tui.standby("overheat", b, temps, cfg, 31, 35))
    lines = tui.standby("overheat", {"soc": None}, {}, cfg, 31, 35)
    assert len(lines) == 35 and "--" in text(lines)


def nets(*addresses):
    return [{"name": f"eth{i}", "up": True, "ip": None if ":" in a else a, "ip6": a if ":" in a else None}
            for i, a in enumerate(addresses)]


def test_many_networks(cfg):
    def rows(n, room):
        return text(tui.network_rows(nets(*(f"10.0.0.{i}" for i in range(n))), cfg, 31, room)).split("\n")
    assert len(rows(3, 6)) == 6
    assert len(rows(3, 5)) == 3 and "↓" not in "".join(rows(3, 5))      # addresses are worth more than rates
    assert rows(9, 5)[-1] == "+ 5 more" and len(rows(9, 5)) == 5
    assert rows(2, -3) == ["+ 2 more"]


def test_ipv6_only_without_ipv4(cfg):
    long = "2001:db8:aa12:34ff:ec15:9eff:fe42:8210"
    out = text(tui.network_rows(nets(long), cfg, 31, 9))
    assert out.replace("\n", "").count(long) == 1
    assert "No IPv4" in text(tui.network_rows(nets(long, "10.0.0.2"), cfg, 31, 9))


def test_permanent_usb_network_is_always_listed(cfg):
    assert "usb0" not in text(tui.network_rows([], cfg, 31, 9))
    cfg["maintenance.usb_network"] = "always"
    assert "No link" in text(tui.network_rows([], cfg, 31, 9))


def test_rates():
    now = [0.0]
    m = status.NetMeter(clock=lambda: now[0])

    def at(t, rx, tx=0, up=True):
        now[0] = t
        n = {"name": "eth0", "up": up, "rx": rx, "tx": tx}
        m.measure([n])
        return n["rx_rate"], n["tx_rate"]
    assert at(0, 1000) == (None, None)
    assert at(2, 5000, 100) == (2000, 50)
    assert at(2.1, 9000, 100) == (2000, 50)         # too soon for a new one
    assert at(4, 5000, 100) == (0, 0)
    assert at(6, 10) == (None, None)                # new counters
    assert at(8, 20, up=False) == (None, None) and at(10, 30) == (None, None)       # was down in between
    assert at(3610, 36030) == (10, 0)               # the display was off for an hour
    assert [tui.rate(v) for v in (None, 0, 999.6, 840e3, 12.4e6, 99.96e6, 999.6e6)] == \
        ["--", "0 B/s", "1 kB/s", "840 kB/s", "12.4 MB/s", "100 MB/s", "1.0 GB/s"]


def test_cpu_load(monkeypatch):
    now, stat = [0.0], [""]
    monkeypatch.setattr(status.hw, "read", lambda *_: stat[0])
    m = status.CpuMeter(clock=lambda: now[0])

    def at(t, busy, idle):
        now[0], stat[0] = t, f"cpu {busy} 0 0 {idle} 0 0 0 0"
        return m.percent()
    assert at(0, 0, 0) is None
    assert at(2, 50, 150) == 25
    assert at(2.1, 60, 150) == 25                   # too soon: mostly the work of drawing
    assert round(at(3602, 150, 1050)) == 10                # the display was off for an hour


def test_values_survive_a_dark_display(panel, monkeypatch):
    t = panel.now
    net = lambda: [{"name": "eth0", "up": True, "rx": int(t["t"] * 100), "tx": 0}]
    seen = []
    monkeypatch.setattr(status, "networks", net)

    def collect(cpu, meter):
        n = net()
        meter.measure(n)
        seen.append(n[0]["rx_rate"])
        return SAMPLE
    monkeypatch.setattr(status, "collect", collect)
    panel.net.clock = panel.cpu.clock = panel.clock
    panel.wake()
    assert panel.tick() == 1                        # nothing to compare yet: again soon
    t["t"] += 1
    assert panel.tick() == 2 and seen == [None, 100]
    panel.sleep()
    assert panel.tick() is None                     # no work in the dark
    t["t"] += 3600
    panel.wake()
    assert panel.tick() == 1 and seen[2:] == [100]
    t["t"] += 1
    assert panel.tick() == 2 and len(seen) == 4
    # maintenance mode has no rates on its screen, but keeps measuring
    monkeypatch.setattr(panel, "maintenance_state", lambda: {"until": None})
    monkeypatch.setattr(tui, "maintenance", lambda *_: [])
    t["t"] += 2
    panel.tick()
    assert panel.net.at == t["t"] and len(seen) == 4


@pytest.mark.parametrize("first", [325, 0, None])
def test_status_reuses_battery_temperature_only_within_one_sample(monkeypatch, first):
    readings = iter([first, 330, 340])
    read_int = hw.read_int

    def read(path, default=None):
        if path == hw.BAT + "temp":
            return next(readings)
        return read_int(path, default)

    monkeypatch.setattr(hw, "read_int", read)
    sample = status.collect(status.CpuMeter(), status.NetMeter())
    assert sample["temps"]["battery"] == (33 if first is None else first / 10)
    # Independent safety checks must always read the sensor again.
    assert hw.temperatures()["battery"] == (34 if first is None else 33)


def test_countdown_is_live(monkeypatch):
    """powerd writes its state every few seconds only."""
    monkeypatch.setattr(state, "get", lambda d, name: {"shutdown_in": 60, "shutdown_at": 142.5}
                        if name == "power.json" else {})
    monkeypatch.setattr(status.time, "monotonic", lambda: 100.0)
    assert status.collect(status.CpuMeter(), status.NetMeter())["power"]["shutdown_in"] == 42


def test_countdown_is_drawn_every_second(panel, monkeypatch):
    panel.wake()
    panel.tick()
    panel.now["t"] += 1
    assert panel.tick() == 2
    monkeypatch.setattr(status, "collect", lambda cpu, net: on_battery(shutdown_in=42))
    panel.wake()
    assert panel.tick() == 1


def test_large_countdown_starts_as_configured(cfg):
    def large(left):
        return "NETWORK" not in text(tui.render(on_battery(shutdown_in=left), cfg, 31, 35))
    assert large(60) and not large(61)
    cfg["display.countdown"] = 120
    assert large(120) and not large(121)
    assert "Off in 1m 30s" in text(tui.render(on_battery(shutdown_in=90), cfg, 31, 35))
    cfg["display.countdown"] = 0
    assert not large(5) and not large(0)


def test_display_stays_on_for_the_last_seconds(panel, monkeypatch):
    def until(t):
        while panel.now["t"] < t:
            panel.now["t"] += max(panel.tick() or 1, 0.001)
    panel.cfg["display.timeout"] = 20
    monkeypatch.setattr(status, "collect", lambda cpu, net: on_battery(shutdown_in=int(60 - panel.now["t"])))
    panel.event(screen.ALERT)
    until(55)
    assert panel.screen.on
    monkeypatch.setattr(status, "collect", lambda cpu, net: SAMPLE)     # power is back
    until(60)
    assert not panel.screen.on
    monkeypatch.setattr(status, "collect", lambda cpu, net: on_battery(shutdown_in=30))
    panel.wake()
    panel.tick()
    press(panel, POWER)
    assert not panel.screen.on              # the button still works


def maintenance(cfg, **changes):
    info = {"user": "admin", "usb": "172.16.42.1", "error": None, "ssh": True, "remaining": 3500,
            "networks": nets("172.16.42.1", "192.168.8.104"), "fingerprint": "SHA256:" + "x" * 43, **changes}
    lines = tui.maintenance(info, cfg, 31, 35)
    assert len(lines) == 35 and all(tui.plain_len(x) == 31 for x in lines)
    return text(lines)


def test_maintenance_screen(cfg):
    out = maintenance(cfg)
    assert "ssh admin@172.16.42.1" in out and out.count("172.16.42.1") == 1 and "192.168.8.104" in out
    assert out.count("x") == 43 + out.count("Exit")
    assert "No timeout" in maintenance(cfg, remaining=None)
    out = maintenance(cfg, usb=None, error="usb-net: DHCP server failed")
    assert "DHCP server failed" in out and "ssh admin@192.168.8.104" not in out     # eth0 comes first
    assert "ssh admin@172.16.42.1" in out
    out = maintenance(cfg, usb=None, ssh=False)
    assert "SSH failed to start" in out and "ssh admin" not in out and "rescue" in out
    assert "rescue" in maintenance(cfg, usb=None, error="usb-net: no USB device controller", networks=[])


def test_usb_network_that_closes_after_logout(cfg):
    assert "logout" not in text(tui.render(SAMPLE, cfg, 31, 35))
    lines = tui.render({**SAMPLE, "usb_closing": True}, cfg, 31, 35)
    out = text(lines)
    assert "Maintenance off" in out and "Closes after logout" in out and len(lines) == 35
    assert "logout" not in text(tui.render({**SAMPLE, "usb_closing": True}, cfg, 60))


def test_maintenance_never_cuts_what_has_to_be_typed(cfg):
    user = "a-very-long-user-name-of-32-char"
    many = nets(*(f"10.0.0.{i}" for i in range(20)))
    for changes in ({}, {"usb": None, "error": "usb-net: DHCP server failed"}):
        out = maintenance(cfg, user=user, networks=many, **changes)
        flat = re.sub(r"\s", "", out)
        assert f"ssh{user}@" in flat and "x" * 43 in flat and "more" in out and "Hold Power" in out


BOOT = os.path.join(os.path.dirname(__file__), "../../src/overlay/usr/share/phonectl/initramfs/phonectl-screen.sh")


def boot_screen(*args):
    r = subprocess.run(["sh", "-c", '. "$0"; "$@"', BOOT, *args], capture_output=True, text=True, check=True)
    assert not r.stderr
    out = re.sub("\033(%G|\\[[?0-9;]*[A-Za-z])", "", r.stdout)
    assert all(len(x) <= 32 for x in out.split("\n")) and len(out.split("\n")) < 36
    return out


def test_rescue_screen():
    key = "SHA256:" + "k" * 24 + "y" * 19
    out = boot_screen("rescue_screen", "System @a is incomplete.", "SSH key or password", key, "")
    assert all(x in out for x in ("ssh root@172.16.42.1", "SSH key or password", "k" * 24 + "\n", "y" * 19 + "\n",
                                  "reboot-to bootloader", "without a login."))
    out = boot_screen("rescue_screen", "Requested by the system.", "", "", "")
    assert "No stored login" in out and "USB INSTALL" in out and "ssh" not in out and "without" not in out
    out = boot_screen("rescue_screen", "Requested by the system.", "SSH key", key, "usb-net: DHCP server failed")
    assert "DHCP server failed" in out and "ssh" not in out and "FASTBOOT" in out


def test_hardware_check_screen(tmp_path):
    report = tmp_path / "report.txt"
    report.write_text("PHONECTL-VALIDATION 1\ninfo slot: _a\nok   cpu: 8 cores\nok   usb: a800000.usb\nEND\n")
    assert "Read only." in boot_screen("checking_screen")
    assert "All 2 checks passed" in boot_screen("result_screen", str(report), "")
    report.write_text("ok   cpu: 8 cores\nFAIL device: \nFAIL buttons: " + "gpio-keys " * 9 + "\nEND\n")
    out = boot_screen("result_screen", str(report), "usb-net: no USB device controller (is the port in host mode?)")
    assert "2 of 3 checks failed" in out and "gpio-keys" in out and "Check USB and retry" in out


def test_font_is_restored_after_a_console_reset(monkeypatch):
    """An update of console-setup once left a status screen in tiny letters."""
    s, size, setups = screen.Screen.__new__(screen.Screen), [(31, 35)], []
    s.cells = size[0]
    monkeypatch.setattr(s, "size", lambda: size[0])
    monkeypatch.setattr(s, "setup", lambda: (setups.append(1), size.__setitem__(0, (31, 35))))
    s.check()
    assert not setups
    size[0] = (133, 148)
    s.check()
    s.check()
    assert len(setups) == 1


def test_networks_shown(tmp_path, monkeypatch):
    for name in ("lo", "wlan0", "qmapmux0.0", "rmnet_ipa0", "bnep0", "docker0"):
        (tmp_path / "sys/class/net" / name / "statistics").mkdir(parents=True)
        (tmp_path / "sys/class/net" / name / "operstate").write_text("unknown\n")
    monkeypatch.setattr(hw, "ROOT", str(tmp_path))
    monkeypatch.setattr(status, "ipv4", lambda name: "10.0.0.2")
    assert {n["name"] for n in status.networks()} == {"wlan0", "qmapmux0.0", "bnep0"}
