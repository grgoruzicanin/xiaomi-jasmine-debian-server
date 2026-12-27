"""The end of maintenance mode: a login over USB is never cut off."""
import signal

import pytest
from phonectl import maintenance, state


@pytest.fixture
def usb(tmp_path, monkeypatch):
    """What was run; `sessions` says for each look whether somebody is logged in."""
    monkeypatch.setattr(state, "RUN", str(tmp_path))
    ran, sessions, cfg = [], [], {"maintenance.usb_network": "maintenance"}
    monkeypatch.setattr(maintenance, "Config", lambda: cfg)
    monkeypatch.setattr(maintenance, "usbnet", lambda what: ran.append("usb-net " + what))
    monkeypatch.setattr(maintenance.subprocess, "run", lambda cmd, **k: ran.append(" ".join(cmd)))
    monkeypatch.setattr(maintenance, "session_over_usb", lambda: sessions.pop(0))
    monkeypatch.setattr(maintenance.signal, "signal", lambda *a: None)
    monkeypatch.setattr(maintenance.time, "sleep", lambda s: ran.append("wait"))
    return ran, sessions, cfg


def closing():
    return bool(state.get(state.RUN, maintenance.CLOSING))


def test_without_a_login_it_ends_at_once(usb):
    usb[1][:] = [False]
    maintenance.end_usb()
    assert usb[0] == ["usb-net stop"] and not closing()


def test_a_login_is_left_to_the_other_service(usb):
    usb[1][:] = [True]
    maintenance.end_usb()
    assert usb[0] == ["systemctl --no-block start phonectl-usb-close.service"] and closing()
    usb[0].clear()
    usb[1][:] = [True, True, False]
    maintenance.close()
    assert usb[0] == ["wait", "wait", "usb-net stop"] and not closing()


def test_maintenance_again_keeps_the_network(usb, monkeypatch):
    state.put(state.RUN, maintenance.CLOSING, {"since": 0})
    usb[1][:] = [True]
    handlers = {}
    monkeypatch.setattr(maintenance.signal, "signal", handlers.__setitem__)
    monkeypatch.setattr(maintenance.time, "sleep", lambda s: handlers[signal.SIGTERM](signal.SIGTERM, None))
    with pytest.raises(SystemExit):
        maintenance.close()
    assert usb[0] == [] and not closing()


def test_permanent_usb_network_stays(usb):
    usb[2]["maintenance.usb_network"] = "always"
    maintenance.end_usb()
    usb[1][:] = [False]
    maintenance.close()
    assert usb[0] == []
