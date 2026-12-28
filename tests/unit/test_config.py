import pytest
from phonectl import config
from phonectl.config import SPEC, Config, save


def conf(tmp_path, text):
    p = tmp_path / "phonectl.conf"
    p.write_text(text)
    return Config(str(p))


def test_defaults_match_the_requirements(tmp_path):
    c = Config(str(tmp_path / "x"))
    assert (c["battery.charge_start"], c["battery.charge_stop"]) == (50, 70)
    assert c["power.shutdown_delay"] == 300 and c["power.emergency_level"] == 10
    assert c["display.timeout"] == 60 and not c.problems


def test_shipped_file_lists_every_setting_with_its_default():
    import os
    c = os.path.join(os.path.dirname(__file__), "..", "..", "src", "overlay", "etc", "phonectl", "phonectl.conf")
    text = open(c, encoding="utf-8").read()
    import configparser
    cp = configparser.ConfigParser(inline_comment_prefixes=("#",))
    cp.read_string(text)
    names = {f"{s}.{k}": v for s in cp.sections() for k, v in cp.items(s)}
    assert set(names) == set(SPEC)
    for n, raw in names.items():
        assert config.parse(n, raw) == SPEC[n][0], n


def test_values_and_comments(tmp_path):
    c = conf(tmp_path, "[battery]\ncharge_stop = 80  # percent\n[power]\nstandby_after_poweroff = no\n")
    assert c["battery.charge_stop"] == 80 and c["power.standby_after_poweroff"] is False and not c.problems


@pytest.mark.parametrize("line", ["charge_stop = lots", "charge_stop = 300", "charge_stop = nan", "chrage_stop = 70"])
def test_bad_values_fall_back(tmp_path, line):
    c = conf(tmp_path, f"[battery]\n{line}\n")
    assert c["battery.charge_stop"] == 70 and len(c.problems) == 1


def test_a_word_instead_of_a_number(tmp_path):
    p = str(tmp_path / "c.conf")
    save({"power.shutdown_delay": "Never"}, p)
    assert Config(p)["power.shutdown_delay"] == "never" and not Config(p).problems
    with pytest.raises(ValueError, match="not a number or never"):
        config.parse("power.shutdown_delay", "always")
    with pytest.raises(ValueError):
        config.parse("display.timeout", "never")


def test_contradictions_fall_back_together(tmp_path):
    c = conf(tmp_path, "[battery]\ncharge_start = 80\ncharge_stop = 60\n")
    assert (c["battery.charge_start"], c["battery.charge_stop"]) == (50, 70) and c.problems
    c = conf(tmp_path, "[thermal]\ncpu_throttle = 95\ncpu_shutdown = 90\n")
    assert c["thermal.cpu_throttle"] == 80 and c["thermal.cpu_shutdown"] == 102


def test_garbage_file_keeps_protections(tmp_path):
    c = conf(tmp_path, "this is not\nan ini file")
    assert c["power.emergency_level"] == 10 and c.problems


def test_drop_in_overrides(tmp_path):
    p = tmp_path / "phonectl.conf"
    p.write_text("[display]\ntimeout = 30\n")
    (tmp_path / "phonectl.conf.d").mkdir()
    (tmp_path / "phonectl.conf.d" / "50-x.conf").write_text("[display]\ntimeout = 90\n")
    assert Config(str(p))["display.timeout"] == 90


def test_save_checks_value_and_combination(tmp_path):
    p = str(tmp_path / "phonectl.conf")
    save({"battery.charge_stop": "80"}, p)
    assert Config(p)["battery.charge_stop"] == 80
    with pytest.raises(ValueError):
        save({"battery.charge_stop": "200"}, p)
    with pytest.raises(ValueError):
        save({"battery.charge_start": "90"}, p)
    c = Config(p)
    assert (c["battery.charge_start"], c["battery.charge_stop"]) == (50, 80) and not c.problems
    save({"power.standby_after_poweroff": "off"}, p)
    assert Config(p)["power.standby_after_poweroff"] is False


def test_save_sets_belonging_values_together(tmp_path):
    p = str(tmp_path / "c.conf")
    save({"battery.charge_start": 80, "battery.charge_stop": 90, "power.standby_after_poweroff": False}, p)
    c = Config(p)
    assert not c.problems
    assert c.changed() == {"battery.charge_start": 80, "battery.charge_stop": 90,
                           "power.standby_after_poweroff": False}
