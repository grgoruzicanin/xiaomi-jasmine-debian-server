import pytest

from phonectl import hw, usb_reconnect as usb


@pytest.fixture
def port(monkeypatch):
    files = {
        usb.BIND: usb.UDC, usb.STATE: "not attached", usb.ROLE: "device",
        "/sys/class/typec/port0/data_role": "host [device]",
        "/sys/class/typec/port0/orientation": "reverse",
        hw.USB + "online": "1", usb.CONTROL: "on", usb.DELAY: "3200",
        usb.POWER + "runtime_status": "suspended",
    }
    writes = []

    def write(path, value):
        writes.append((path, value))
        files[path] = str(value).strip()

    monkeypatch.setattr(hw, "read", files.get)
    monkeypatch.setattr(hw, "write", write)
    monkeypatch.setattr(usb.time, "sleep", lambda delay: None)
    return files, writes


@pytest.mark.parametrize("path,value", [
    (usb.ROLE, "host"), ("/sys/class/typec/port0/data_role", "[host] device"),
    (usb.BIND, ""), (usb.BIND, "other"), (usb.STATE, "configured"),
    (usb.STATE, "addressed"), (hw.USB + "online", "0"),
    ("/sys/class/typec/port0/orientation", "unknown"), (usb.DELAY, None),
])
def test_leave_other_connections_alone(port, path, value):
    files, writes = port
    files[path] = value
    usb.recover()
    assert not writes


def test_restore_controller_before_rebinding(port):
    files, writes = port
    original = files.copy()
    usb.recover()
    assert writes == [(usb.BIND, "\n"), (usb.DELAY, 0), (usb.CONTROL, "auto"),
                      (usb.CONTROL, "on"), (usb.DELAY, 3200), (usb.BIND, usb.UDC)]
    assert files == original


@pytest.fixture
def dock(port, monkeypatch, tmp_path):
    files, writes = port
    files.pop(usb.BIND)
    files.update({usb.ROLE: "host", usb.PORT + "data_role": "[host] device",
                  usb.PORT + "power_role": "source [sink]",
                  f"/sys/class/udc/{usb.UDC}/function": ""})
    monkeypatch.setattr(hw, "ROOT", str(tmp_path))
    controller = tmp_path / "sys/bus/platform/devices/a800000.usb/xhci-hcd.1.auto"
    for n in (1, 2):
        state = controller / f"usb{n}/{n}-0:1.0/usb{n}-port1/state"
        state.parent.mkdir(parents=True)
        state.touch()
        files["/" + str(state.relative_to(tmp_path))] = "not attached"

    write = hw.write

    def switch(path, value):
        write(path, value)
        if path == usb.ROLE and value == "none":
            files[path] = "device"  # DWC3 default role

    monkeypatch.setattr(hw, "write", switch)
    return files, writes, controller


def test_empty_powered_dock(dock):
    files, writes, _ = dock
    original = files.copy()
    usb.recover()
    assert writes == [(usb.ROLE, "none"), (usb.DELAY, 0), (usb.CONTROL, "auto"),
                      (usb.CONTROL, "on"), (usb.DELAY, 3200), (usb.ROLE, "host")]
    assert files == original


@pytest.mark.parametrize("state", ["configured", "addressed", "powered", "suspended", None])
def test_never_reset_occupied_or_unreadable_port(dock, state):
    files, writes, _ = dock
    files[next(p for p in files if p.endswith("usb2-port1/state"))] = state
    usb.recover()
    assert not writes


def test_hub_arrives_during_grace_period(dock, monkeypatch):
    _, writes, controller = dock

    def plug_in(seconds):
        if seconds == 2:
            (controller / "usb1/1-1").mkdir()

    monkeypatch.setattr(usb.time, "sleep", plug_in)
    usb.recover()
    assert not writes


def test_skip_source_mode(dock):
    files, writes, _ = dock
    files[usb.PORT + "power_role"] = "[source] sink"
    usb.recover()
    assert not writes


def test_unplug_while_switching(dock, monkeypatch):
    files, writes, _ = dock

    def unplug(seconds):
        if writes:
            files[usb.PORT + "orientation"] = "unknown"

    monkeypatch.setattr(usb.time, "sleep", unplug)
    usb.recover()
    assert writes == [(usb.ROLE, "none")]


@pytest.mark.parametrize("fixture", ["port", "dock"])
def test_restore_after_failed_suspend(request, fixture, monkeypatch):
    files, writes = request.getfixturevalue(fixture)[:2]
    original = files.copy()
    write = hw.write

    def fail_suspend(path, value):
        if path == usb.CONTROL and value == "auto":
            raise OSError("suspend failed")
        write(path, value)

    monkeypatch.setattr(hw, "write", fail_suspend)
    with pytest.raises(OSError):
        usb.recover()
    assert writes[-1] == ((usb.ROLE, "host") if fixture == "dock" else (usb.BIND, usb.UDC))
    assert files == original
