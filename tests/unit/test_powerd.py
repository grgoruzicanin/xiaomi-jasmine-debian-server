"""The daemon and off mode against a copy of the phone's sysfs files."""
import json
import os
import signal
import time

import pytest
from phonectl import hw, power, powerd, standby, state, status
from phonectl.config import Config
from phonectl.screen import ALERT, CABLE


SETTINGS = {"current_max": 0, "constant_charge_current": 0, "constant_charge_voltage": 0, "charge_behaviour": "auto"}


class Tree:
    def __init__(self, root):
        self.root = root
        self.bat = {"capacity": 60, "status": "Not charging", "current_now": 0, "voltage_now": 3900000, "temp": 300}
        self.usb = {"online": 1, "voltage_now": 5000000, "current_now": 400000, "usb_type": "Unknown SDP [DCP] CDP",
                    **SETTINGS}
        self.cpu, self.pmic = 40000, 38000
        self.save()

    def file(self, path, value=None):
        f = self.root / path
        if value is None:
            return f.read_text()
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(f"{value}\n")

    def save(self):
        for k, v in self.bat.items():
            self.file("sys/class/power_supply/qcom-battery/" + k, v)
        for k, v in self.usb.items():
            if k not in SETTINGS or not \
                    (self.root / "sys/class/power_supply/pm660-charger" / k).exists():
                self.file("sys/class/power_supply/pm660-charger/" + k, v)
        for i, (name, t) in enumerate((("cpu0-thermal", self.cpu), ("cpu7-thermal", self.cpu - 3000),
                                       ("pm660-thermal", self.pmic), ("gpuss-0", 39000))):
            self.file(f"sys/class/thermal/thermal_zone{i}/type", name)
            self.file(f"sys/class/thermal/thermal_zone{i}/temp", t)
        for p, f in (("policy0", "300000 1000000 1800000"), ("policy7", "300000 2000000 3000000")):
            self.file(f"sys/devices/system/cpu/cpufreq/{p}/scaling_available_frequencies", f)
            self.file(f"sys/devices/system/cpu/cpufreq/{p}/affected_cpus", "0 1")
            if not (self.root / f"sys/devices/system/cpu/cpufreq/{p}/scaling_max_freq").exists():
                self.file(f"sys/devices/system/cpu/cpufreq/{p}/scaling_max_freq", f.split()[-1])

    def charger(self, name):
        v = self.file("sys/class/power_supply/pm660-charger/" + name).strip()
        return int(v) // 1000 if v.isdigit() else v

    def max_freq(self):
        return int(self.file("sys/devices/system/cpu/cpufreq/policy7/scaling_max_freq"))


@pytest.fixture
def phone(tmp_path, monkeypatch):
    t = Tree(tmp_path)
    monkeypatch.setattr(hw, "ROOT", str(tmp_path))
    monkeypatch.setattr(hw, "_zones", {})
    monkeypatch.setattr(state, "RUN", str(tmp_path / "run"))
    monkeypatch.setattr(state, "VAR", str(tmp_path / "var"))
    return t


class Runner:
    def __init__(self, phone, cfg):
        self.t, self.reasons, self.phone, self.woken, self.kinds = 0.0, [], phone, [], []
        self.d = powerd.Daemon(cfg, shutdown=self.reasons.append, clock=lambda: self.t, wake=self.wake)

    def wake(self, what):
        self.kinds.append(what)
        self.woken.append(state.get(state.RUN, "power.json"))

    def run(self, seconds):
        end = self.t + seconds
        while self.t < end:
            self.phone.save()
            self.t += self.d.tick()


@pytest.fixture
def r(phone, tmp_path):
    cfg = Config(str(tmp_path / "none"))
    cfg["power.shutdown_delay"] = 60
    return Runner(phone, cfg)


def test_hold_and_backstop(phone, r):
    r.run(60)
    assert r.d.charge.mode == power.HOLD and not r.reasons
    assert phone.charger("charge_behaviour") == "inhibit-charge" and phone.charger("constant_charge_voltage") == 4000


def test_charging(phone, r):
    phone.bat["capacity"] = 35
    r.run(power.SETTLE - 30)
    assert phone.charger("charge_behaviour") == "inhibit-charge"
    r.run(60)
    assert phone.charger("charge_behaviour") == "auto" and phone.charger("constant_charge_current") == 500


def test_backstop_is_off_when_charging_beyond_it(phone, r):
    r.d.cfg["battery.charge_stop"] = 90
    r.run(5)
    assert phone.charger("constant_charge_voltage") == 4400


def test_input_limit_follows_the_port(phone, r):
    r.run(5)
    assert phone.charger("current_max") == 1500
    phone.usb["usb_type"] = "Unknown [SDP] DCP CDP"
    r.run(10)
    assert phone.charger("current_max") == 500
    pd = "sys/class/power_supply/tcpm-source-psy-c440000.spmi:pmic@0:typec@1700/"
    for k, v in {"online": 1, "current_max": 3000000, "usb_type": "C [PD] PD_PPS"}.items():
        phone.file(pd + k, v)
    r.run(10)
    assert phone.charger("current_max") == 2000 and hw.supply() == ("PD", 3000)     # our own maximum
    phone.file(pd + "online", 0)
    r.run(10)
    assert phone.charger("current_max") == 500


def test_settings_are_repeated(phone, r):
    r.run(10)
    phone.file("sys/class/power_supply/pm660-charger/charge_behaviour", "auto")     # the charger was reset
    phone.file("sys/class/power_supply/pm660-charger/current_max", 500000)
    r.run(70)
    assert phone.charger("charge_behaviour") == "inhibit-charge" and phone.charger("current_max") == 1500


def test_battery_boot_then_power_loss(phone, r):
    phone.usb["online"] = 0
    phone.save()
    assert r.d.firmware_ready()
    r.run(90)
    assert state.get(state.RUN, "power.json")["shutdown_in"] is None
    assert not r.reasons
    phone.usb["online"] = 1
    r.run(10)
    phone.usb["online"] = 0
    r.run(30)
    r.d = powerd.Daemon(r.d.cfg, shutdown=r.reasons.append, clock=lambda: r.t)
    r.run(36)
    assert r.reasons == ["power-loss"]


def test_power_loss_after_firmware_ready_before_first_tick(phone, r):
    assert r.d.firmware_ready()
    phone.usb["online"] = 0
    r.run(66)
    assert r.reasons == ["power-loss"]


def test_reconnect_during_firmware_wait_resets_countdown(phone, r):
    r.run(10)
    phone.usb["online"] = 0
    r.run(30)
    r.d = powerd.Daemon(r.d.cfg, shutdown=r.reasons.append, clock=lambda: r.t)
    phone.usb["online"] = 1
    phone.save()
    assert r.d.firmware_ready()
    phone.usb["online"] = 0
    r.run(1)
    assert state.get(state.RUN, "power.json")["shutdown_in"] == 60


def test_power_loss_before_first_tick_after_restart(phone, r):
    r.run(10)
    r.d = powerd.Daemon(r.d.cfg, shutdown=r.reasons.append, clock=lambda: r.t)
    phone.usb["online"] = 0
    r.run(1)
    assert state.get(state.RUN, "power.json")["shutdown_in"] == 60
    assert not r.reasons
    r.run(66)
    assert r.reasons == ["power-loss"]


def test_power_loss_and_return(phone, r):
    r.run(10)
    phone.usb["online"] = 0
    phone.bat["current_now"] = -500000
    r.run(30)
    s = json.loads((phone.root / "run/power.json").read_text())
    assert s["mode"] == "battery" and 25 <= s["shutdown_in"] <= 32 and not r.reasons
    phone.usb["online"] = 1
    r.run(100)
    assert not r.reasons
    phone.usb["online"] = 0
    r.run(66)
    assert r.reasons == ["power-loss"]
    r.run(30)
    assert r.reasons == ["power-loss"]      # asked once


def test_run_on_battery(phone, r):
    r.run(10)
    phone.usb["online"] = 0
    r.run(30)
    r.d.run_on_battery()
    r.run(5)
    assert not status.counting_down()
    r.d = powerd.Daemon(r.d.cfg, shutdown=r.reasons.append, clock=lambda: r.t, wake=r.wake)
    r.run(600)                              # also after a restart of the daemon
    assert not r.reasons
    phone.usb["online"] = 1
    r.run(10)
    phone.usb["online"] = 0
    r.run(5)
    assert status.counting_down()
    r.run(61)
    assert r.reasons == ["power-loss"]
    r.d.run_on_battery()                    # too late
    r.run(5)
    assert not status.counting_down() and state.get(state.RUN, "power.json")["stopping"] == "power-loss"


def test_heat_shuts_down_when_running_on_battery(phone, r):
    r.run(10)
    phone.usb["online"] = 0
    r.run(10)
    r.d.run_on_battery()
    phone.cpu = 103000
    r.run(40)
    assert r.reasons == ["overheat"]


def test_last_seconds_wake_the_display_again(phone, r):
    r.d.cfg["power.shutdown_delay"] = 300
    phone.bat["current_now"] = -300000
    r.run(10)
    phone.usb["online"] = 0
    r.run(320)
    assert r.kinds == [CABLE, ALERT, ALERT, ALERT] and r.reasons == ["power-loss"]
    assert 58 <= r.woken[2]["shutdown_in"] <= 60 and r.woken[3]["stopping"]


def test_last_seconds_can_be_turned_off(phone, r):
    r.d.cfg["power.shutdown_delay"], r.d.cfg["display.countdown"] = 300, 0
    r.run(10)
    phone.usb["online"] = 0
    r.run(320)
    assert r.kinds == [CABLE, ALERT, ALERT] and r.reasons == ["power-loss"]


def test_never_causes_no_countdown_alert(phone, r):
    r.d.cfg["power.shutdown_delay"] = "never"
    r.run(10)
    phone.usb["online"] = 0
    r.run(600)
    assert r.kinds == [CABLE] and not r.reasons


def test_cable_changes_wake_the_display(phone, r):
    r.run(30)
    assert not r.woken
    phone.usb["online"] = 0
    phone.save()
    assert r.d.replugged()
    r.run(30)
    assert [w["shutdown_in"] for w in r.woken] == [60, 50]      # the countdown is there already
    assert r.kinds == [CABLE, ALERT]
    phone.usb["online"] = 1
    r.run(30)
    assert len(r.woken) == 3 and r.woken[2]["shutdown_in"] is None
    phone.file("sys/class/typec/port0-partner/uevent", "")  # a device without power of its own
    r.run(30)
    assert len(r.woken) == 4
    phone.usb["online"] = 0
    r.run(70)
    assert r.woken[-1]["stopping"] == "power-loss"
    assert r.kinds == [CABLE, ALERT, CABLE, CABLE, CABLE, ALERT, ALERT]


def test_loose_cable_causes_no_alerts(phone, r):
    phone.bat["capacity"] = 14              # nearly empty too
    r.run(10)
    for _ in range(50):
        for online in (0, 1):
            phone.usb["online"] = online
            r.run(4)
    assert set(r.kinds) == {CABLE} and not r.reasons
    phone.usb["online"] = 0
    r.run(30)
    assert r.kinds.count(ALERT) == 1        # this time it lasts


def test_low_battery_wakes_the_display_once(phone, r):
    phone.usb["online"] = 0
    phone.bat["capacity"] = 16
    r.run(20)
    assert not r.woken
    phone.bat["capacity"] = 15
    r.run(60)
    assert r.kinds == [ALERT] and not r.reasons


def test_silent_firmware_is_not_a_cable_change(phone, r):
    r.run(10)
    f = phone.root / "sys/class/power_supply/pm660-charger/online"
    f.unlink()
    assert not r.d.replugged()
    r.d.tick()
    phone.save()
    r.run(10)
    assert not r.woken


@pytest.mark.skipif(not hasattr(signal, "SIGIO"), reason="Linux only")
def test_pause_ends_only_when_the_cable_changed(phone, r):
    class Events:
        def relevant(self):
            return True

    r.run(5)
    old = signal.pthread_sigmask(signal.SIG_BLOCK, {signal.SIGIO})
    try:
        os.kill(os.getpid(), signal.SIGIO)
        t = time.monotonic()
        assert powerd.pause(r.d, Events(), {signal.SIGHUP}, 0.2) is None and time.monotonic() - t >= 0.2
        phone.usb["online"] = 0
        phone.save()
        os.kill(os.getpid(), signal.SIGIO)
        t = time.monotonic()
        assert powerd.pause(r.d, Events(), {signal.SIGHUP}, 5) is None and time.monotonic() - t < 1
    finally:
        signal.pthread_sigmask(signal.SIG_SETMASK, old)


def test_throttle_and_overheat(phone, r):
    r.run(5)
    phone.cpu = 90000
    r.run(20)
    assert phone.max_freq() < 3000000 and not r.reasons
    phone.cpu = 45000
    r.run(200)
    assert phone.max_freq() == 3000000
    phone.cpu = 103000
    r.run(40)
    assert r.reasons == ["overheat"]


def test_throttling_without_clock_control(phone, tmp_path):
    for n in range(8):
        phone.file(f"sys/devices/system/cpu/cpu{n}/online", 1)
        phone.file(f"sys/devices/system/cpu/cpu{n}/cpu_capacity", 1024 if n < 4 else 600)

    def running():
        return [n for n in range(8) if int(phone.file(f"sys/devices/system/cpu/cpu{n}/online"))]
    hw.cap_cpus(0.3, {})
    assert running() == [0, 1, 4, 5, 6, 7]      # fast ones first, never the first core
    hw.cap_cpus(1.0, {})
    assert running() == [0, 4, 5, 6]
    hw.cap_cpus(0.0, {})
    assert running() == list(range(8))
    standby.cores(False)
    assert running() == [0, 4]
    for p in hw.paths("/sys/devices/system/cpu/cpu[0-9]*/online"):
        if hw.read_int(p) == 0:     # the kernel removes it together with the core
            os.unlink(hw.ROOT + p.replace("/online", "/cpu_capacity"))
    standby.cores(True)
    assert running() == list(range(8))


def test_charger_files_missing(phone, r):
    """An older kernel or a firmware that does not answer must not stop the daemon."""
    (phone.root / "sys/class/power_supply/pm660-charger/charge_behaviour").unlink()
    phone.usb.pop("charge_behaviour")
    r.run(20)
    phone.usb["online"] = 0
    r.run(70)
    assert r.reasons == ["power-loss"]


def test_release(phone, r):
    phone.cpu = 95000
    r.run(20)
    r.d.release()
    assert phone.max_freq() == 3000000
    assert phone.charger("charge_behaviour") == "inhibit-charge"        # a restart does not charge the battery


def test_release_keeps_charging_a_nearly_empty_battery(phone, r):
    phone.bat["capacity"] = 11
    r.run(10)
    r.d.release()
    assert phone.charger("charge_behaviour") == "auto"


def test_off_mode_reasons(phone, tmp_path, monkeypatch):
    conf = tmp_path / "c.conf"
    monkeypatch.setattr("phonectl.config.CONF", str(conf))
    for reason, want in ((None, ""), ("power-loss", ""), ("user", "user"), ("overheat", "overheat"),
                         ("battery-empty", "battery-empty")):
        state.drop(state.VAR, state.REASON)
        if reason:
            state.put(state.VAR, state.REASON, {"reason": reason})
        assert standby.wanted() == want
    state.put(state.VAR, state.REASON, {"reason": "user"})
    conf.write_text("[power]\nstandby_after_poweroff = no\n")
    assert standby.wanted() == ""


def test_off_mode_ends(phone, tmp_path):
    cfg = Config(str(tmp_path / "none"))
    b = {"soc": 12}
    assert not standby.ready("battery-empty", b, cfg) and standby.ready("battery-empty", {"soc": 15}, cfg)
    assert standby.ready("overheat", b, cfg) == (max(phone.cpu, phone.pmic) < 40000)
    assert not standby.ready("user", {"soc": 100}, cfg)


def test_sleeping_core_groups_are_not_capped(tmp_path, monkeypatch):
    monkeypatch.setattr(hw, "ROOT", str(tmp_path))
    awake, empty, unreadable = "/awake", "/empty", "/unreadable"
    for p in (awake, empty, unreadable):
        (tmp_path / p[1:]).mkdir()
        (tmp_path / p[1:] / "scaling_max_freq").write_text("300")
    (tmp_path / "awake/affected_cpus").write_text("0 1\n")
    (tmp_path / "empty/affected_cpus").write_text("\n")
    hw.cap_cpus(1.0, {p: [100, 200, 300] for p in (awake, empty, unreadable)})
    assert (tmp_path / "awake/scaling_max_freq").read_text() != "300"
    assert (tmp_path / "empty/scaling_max_freq").read_text() == "300"
    assert (tmp_path / "unreadable/scaling_max_freq").read_text() == "300"
