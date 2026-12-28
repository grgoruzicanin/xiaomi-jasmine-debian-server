import random

import pytest
from phonectl.config import Config
from phonectl.power import (BATTERY, CHARGE, FIRMWARE, HOLD, SETTLE, UNKNOWN, ChargeControl, PowerGuard, ThermalGuard,
                            charge_voltage, cool_enough)
from simphone import Phone, simulate


@pytest.fixture
def cfg(tmp_path):
    c = Config(str(tmp_path / "none.conf"))
    c["power.shutdown_delay"] = 60
    c["battery.charge_start"], c["battery.charge_stop"] = 50, 70
    return c


def test_charges_slowly_from_start_to_stop_then_holds(cfg):
    ph, c = Phone(soc=48), ChargeControl(cfg)
    log = simulate(ph, c, 6)
    assert {ma for _, _, ma, m in log if m == CHARGE} == {500}
    assert c.mode == HOLD and 69 <= ph.soc <= 71
    peak = next(t for t, soc, _, _ in log if soc >= 70)
    assert all(m == HOLD for t, _, _, m in log if t > peak + 60)


def test_between_thresholds_neither_charges_nor_drains(cfg):
    for soc in (52, 60, 69):
        ph, c = Phone(soc=soc), ChargeControl(cfg)
        log = simulate(ph, c, 24)
        assert ph.soc == soc and {m for *_, m in log} == {HOLD}


def test_never_deliberately_discharges_a_full_battery(cfg):
    ph, c = Phone(soc=99), ChargeControl(cfg)
    log = simulate(ph, c, 24)
    assert ph.soc == 99 and all(ma == 0 for _, _, ma, _ in log)


def test_battery_only_helps_out_during_peaks(cfg):
    rnd = random.Random(1)
    ph, c = Phone(soc=60), ChargeControl(cfg)

    def load(p, t):
        if int(t) % 300 == 0:
            p.load_mw = rnd.choice([900, 1500, 3000, 5000, 9000])
    simulate(ph, c, 48, each=load)
    assert 49 <= ph.soc <= 71                   # recharged at the lower threshold


def test_heat_and_cold_pause_charging(cfg):
    for soc in (45, 11):
        ph, c = Phone(soc=soc), ChargeControl(cfg)
        simulate(ph, c, 0.2)
        assert c.mode in (CHARGE, FIRMWARE)
        for temp in (41.0, 0.5):
            ph.temp = temp
            simulate(ph, c, 0.02)
            assert c.mode == HOLD and ph.charge == 0
        ph.temp = 30.0
        simulate(ph, c, 0.02)
        assert c.mode in (CHARGE, FIRMWARE)     # resumes below the upper threshold


def test_cold_battery_is_only_charged_when_nearly_empty(cfg):
    for soc, mode in ((45, HOLD), (11, FIRMWARE)):
        ph, c = Phone(soc=soc), ChargeControl(cfg)
        ph.temp, c.rested = 9.0, SETTLE
        simulate(ph, c, 0.005)
        assert c.mode == mode


def test_charging_begins_only_with_a_rested_battery(cfg):
    ph, c = Phone(soc=45), ChargeControl(cfg)
    log = simulate(ph, c, 1)
    assert next(t for t, *_, m in log if m == CHARGE) == pytest.approx(SETTLE, abs=10)
    ph.external = False
    c.step(ph.reading(), 1)
    ph.external = True
    assert {m for *_, m in simulate(ph, c, 0.1)} == {HOLD}


def test_nearly_empty_charges_faster(cfg):
    ph, c = Phone(soc=11), ChargeControl(cfg)
    assert c.step(ph.reading(), 1) == 1000 and c.mode == FIRMWARE
    simulate(ph, c, 0.3)
    assert ph.soc > 13 and c.mode == CHARGE and ph.charge == 500


def test_unplugged_and_unknown_do_not_touch_the_charger(cfg):
    ph, c = Phone(), ChargeControl(cfg)
    ph.external = False
    assert c.step(ph.reading(), 1) is None and c.mode == BATTERY
    r = ph.reading()
    r["external"] = None
    assert c.step(r, 1) is None and c.mode == UNKNOWN


def test_request_is_sent_once_and_repeated_after_refresh_and_reconnect(cfg):
    ph, c = Phone(), ChargeControl(cfg)
    assert [c.step(ph.reading(), 1) for _ in range(3)] == [0, None, None]
    c.refresh()
    assert c.step(ph.reading(), 1) == 0
    ph.external = False
    c.step(ph.reading(), 1)
    ph.external = True
    assert c.step(ph.reading(), 1) == 0


def test_current_is_a_step_the_charger_knows(cfg):
    cfg["battery.charge_current_ma"] = 510
    c = ChargeControl(cfg)
    c.rested = SETTLE
    assert c.step(Phone(soc=40).reading(), 1) == 500


def test_voltage_backstop(cfg):
    for stop, mv in ((55, 4000), (60, 4000), (61, 4150), (80, 4150)):
        cfg["battery.charge_stop"] = stop
        assert charge_voltage(cfg) == mv
    cfg["battery.charge_stop"] = 81
    assert charge_voltage(cfg) == 4400
    cfg["battery.charge_stop"] = 70
    cfg["battery.firmware_backstop"] = False
    assert charge_voltage(cfg) == 4400


def reading(**kw):
    r = Phone(soc=60).reading()
    r.update(kw)
    return r


def test_shutdown_after_delay_and_cancel(cfg):
    g = PowerGuard(cfg)
    off = reading(external=False, current_ma=-400)
    assert g.step(reading(), 0) is None
    assert g.step(off, 100) is None and g.remaining(130) == 30
    assert g.step(off, 159.9) is None
    assert g.step(reading(), 159.95) is None and g.remaining(160) is None      # power came back
    assert g.step(off, 200) is None and g.step(off, 259) is None
    assert g.step(off, 260) == "power-loss"


def test_delay_zero_is_immediate(cfg):
    cfg["power.shutdown_delay"] = 0
    g = PowerGuard(cfg)
    off = reading(external=False, current_ma=-400)
    assert g.step(off, 0) is None
    assert g.step(reading(), 2) is None
    assert g.step(off, 5) == "power-loss"


def test_run_on_battery_lasts_until_power_returns(cfg):
    g = PowerGuard(cfg)
    off = reading(external=False, current_ma=-400)
    assert not g.run_on_battery()               # no countdown to cancel
    g.step(reading(), 0)
    g.step(off, 10)
    assert g.run_on_battery() and g.remaining(20) is None
    assert g.step(off, 10000) is None
    assert g.step(reading(external=None), 10010) is None
    low = reading(external=False, soc=10, current_ma=-400)
    assert [g.step(low, t) for t in (10020, 10022, 10024)][-1] == "battery-empty"
    g.step(reading(), 10030)
    assert g.step(off, 10040) is None and g.remaining(10040) == 60
    assert g.step(off, 10100) == "power-loss"


def test_never_shuts_down_only_on_an_empty_battery(cfg):
    cfg["power.shutdown_delay"] = "never"
    g = PowerGuard(cfg)
    off = reading(external=False, current_ma=-400)
    g.step(reading(), 0)
    assert g.step(off, 10) is None and g.step(off, 1e6) is None and g.remaining(1e6) is None
    cfg["power.shutdown_delay"] = 60            # counts from now, not from the power failure
    assert g.step(off, 1e6 + 1) is None and g.remaining(1e6 + 1) == 60
    cfg["power.shutdown_delay"] = "never"
    low = reading(external=False, soc=10, current_ma=-400)
    assert [g.step(low, 1e6 + t) for t in (2, 4, 6)][-1] == "battery-empty"


def test_empty_battery_beats_the_timer(cfg):
    cfg["power.shutdown_delay"] = 86400
    g = PowerGuard(cfg)
    low = reading(external=False, soc=10, current_ma=-400)
    assert [g.step(low, t) for t in (0, 2, 4)] == [None, None, "battery-empty"]


def test_voltage_collapse_counts_as_empty(cfg):
    g = PowerGuard(cfg)
    low = reading(external=False, soc=35, voltage_mv=3250, current_ma=-900)
    assert [g.step(low, t) for t in (0, 2, 4)][-1] == "battery-empty"


def test_low_but_charging_stays_up_and_weak_supply_does_not(cfg):
    g = PowerGuard(cfg)
    assert all(g.step(reading(soc=5, current_ma=300), t) is None for t in range(0, 60, 2))
    weak = [g.step(reading(soc=5, current_ma=-300), t) for t in range(60, 70, 2)]
    assert "battery-empty" in weak


def test_single_bad_reading_is_ignored(cfg):
    g = PowerGuard(cfg)
    assert g.step(reading(external=False, soc=0, current_ma=-300), 0) is None
    assert all(g.step(reading(external=False, soc=60, current_ma=-300), t) is None for t in range(1, 20))


def test_quick_readings_from_a_loose_cable_are_not_an_empty_battery(cfg):
    g = PowerGuard(cfg)
    dip = {"soc": 50, "voltage_mv": 3200, "current_ma": -900}
    assert [g.step(reading(external=i % 2 == 1, **dip), i * 0.05) for i in range(20)] == [None] * 20
    assert g.step(reading(external=False, **dip), 3.9) is None
    assert g.step(reading(external=False, **dip), 4) == "battery-empty"     # it lasts


def test_two_slow_readings_are_not_enough(cfg):
    g = PowerGuard(cfg)
    low = reading(external=False, soc=5, current_ma=-900)
    assert [g.step(low, t) for t in (0, 5, 10)] == [None, None, "battery-empty"]


def test_silent_firmware_keeps_the_timer(cfg):
    g = PowerGuard(cfg)
    g.step(reading(), 0)
    g.step(reading(external=False, current_ma=-300), 0)
    gone = dict.fromkeys(reading(), None)
    assert g.step(gone, 30) is None
    assert g.step(gone, 61) == "power-loss"
    assert PowerGuard(cfg).step(gone, 1000) is None     # but never starts one


def test_throttles_then_recovers(cfg):
    g = ThermalGuard(cfg)
    for t in range(0, 60, 2):
        assert g.step({"cpu": 90.0, "pmic": 50.0, "battery": 35.0}, t) is None
    assert g.level == 1.0
    for t in range(60, 200, 2):
        g.step({"cpu": 60.0, "pmic": 50.0, "battery": 35.0}, t)
    assert g.level == 0.0


@pytest.mark.parametrize("part,temp", [("battery", 53), ("cpu", 104), ("pmic", 107)])
def test_lasting_heat_shuts_down(cfg, part, temp):
    g = ThermalGuard(cfg)
    temps = {"cpu": 50.0, "pmic": 50.0, "battery": 30.0, part: float(temp)}
    assert g.step(temps, 0) is None and g.step(temps, 19) is None
    assert g.step(temps, 20) == "overheat"


def test_short_peak_does_not_shut_down(cfg):
    g = ThermalGuard(cfg)
    hot, ok = {"cpu": 104.0}, {"cpu": 70.0}
    assert all(g.step(hot if t % 20 else ok, t) is None for t in range(0, 300, 2))


def test_restart_after_overheat():
    assert cool_enough({"cpu": 35.0, "pmic": 36.0, "battery": 33.0}, 40)
    assert not cool_enough({"cpu": 35.0, "pmic": 36.0, "battery": 41.0}, 40)
    assert not cool_enough({"cpu": None, "pmic": None, "battery": None}, 40)


def test_throttling_settles_near_the_limit(cfg):
    """Full load in a simple model of the phone: chip heats up in seconds, the
    battery in minutes. Once a battery just under its limit kept the CPU slow for ever."""
    g, cpu, batt, trace = ThermalGuard(cfg), 45.0, 38.0, []
    for i in range(3600):               # two hours in steps of 2 s
        g.step({"cpu": cpu, "pmic": 40.0, "battery": batt}, i * 2)
        watts = 1.5 + 8.5 * (1 - 0.85 * g.level) ** 1.5
        cpu += (batt + 6 * watts - cpu) * 0.25
        batt += (25 + 3.2 * watts - batt) / 300
        trace.append((g.level, cpu, batt))
    end = trace[1800:]
    assert max(c for _, c, _ in trace) < 95
    assert max(b for _, _, b in end) < 42 and max(c for _, c, _ in end) < 84
    # it uses what the limits allow, and does not swing between the extremes
    assert max(b for _, _, b in end) > 39 or max(c for _, c, _ in end) > 78
    levels = [x for x, _, _ in end]
    assert max(levels) - min(levels) < 0.35


def test_throttling_ends_when_only_the_battery_is_warm(cfg):
    g = ThermalGuard(cfg)
    g.level = 0.89
    for i in range(300):
        g.step({"cpu": 60.0, "pmic": 37.0, "battery": 38.0}, i * 2)
    assert g.level == 0
