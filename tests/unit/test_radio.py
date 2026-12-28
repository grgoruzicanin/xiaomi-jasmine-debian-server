"""Wi-Fi and Bluetooth: addresses and the firmware taken from the phone."""
import os
import struct

from phonectl import bluetooth, offline, state, wifi


def test_factory_address():
    good = bytes.fromhex("fc0296aabbcc")
    assert wifi.factory_address("wlan0=fc0296aabbcc") == good
    assert wifi.factory_address("Intf0MacAddress=FC0296AABBCC\nIntf1MacAddress=FC0296AABBCD\nEND\n") == good
    for bad in (None, "", "wlan0=", "wlan0=000000000000", "wlan0=01aabbccddee", "wlan0=ffffffffffff", "wlan0=fc0296aabb"):
        assert wifi.factory_address(bad) is None
    assert "MACAddress=fc:02:96:aa:bb:cc\n" in wifi.link_file(good)


def test_derived_addresses_are_stable_local_and_different():
    a, b = wifi.fallback_address("123"), bluetooth.address("123")
    assert a == wifi.fallback_address("123") and a != b and a != wifi.fallback_address("124")
    assert all(x[0] & 3 == 2 and len(x) == 6 for x in (a, b))


def test_factory_bluetooth_address(tmp_path, monkeypatch):
    raw = bytes.fromhex("010106" "ccbbaa9602fc")
    assert wifi.factory_bluetooth_address(raw) == bytes.fromhex("fc0296aabbcc")
    for bad in (None, b"", raw[:8], b"\2" + raw[1:], raw[:3] + bytes(6), raw[:3] + b"\xff" * 6):
        assert wifi.factory_bluetooth_address(bad) is None
    monkeypatch.setattr(state, "VAR", str(tmp_path))
    assert bluetooth.factory() is None
    state.put(state.VAR, "bluetooth.json", {"address": "fc0296aabbcc"})
    assert bluetooth.factory() == bytes.fromhex("fc0296aabbcc")


def test_firmware_from_the_modem_partition(tmp_path):
    d = tmp_path / "modem" / "image"
    os.makedirs(d / "modem_pr" / "mcfg")
    names = ("mba.mbn", "modem.mdt", "modem.b00", "modem.b28", "wlanmdsp.mbn", "venus.mdt", "modemr.jsn",
             "modem_pr/mcfg/x.mbn", "widevine.mdt", "adsp.mdt")
    for n in names:
        (d / n).write_bytes(n.encode())
    dest, board = str(tmp_path / "fw" / "jasmine"), str(tmp_path / "fw" / "ath10k")
    assert not wifi.collect(str(tmp_path / "modem"), dest, board) and not os.path.exists(dest)   # no board data
    for n in ("bin", "b04", "102", "b0a", "txt"):
        (d / ("bdwlan." + n)).write_bytes(b"board " + n.encode())
    for _ in range(2):                                  # also over an earlier copy
        assert wifi.collect(str(tmp_path / "modem"), dest, board)
    assert set(os.listdir(dest)) == {n.split("/")[0] for n in names[:8]}
    assert (tmp_path / "fw/jasmine/modem_pr/mcfg/x.mbn").read_bytes() == b"modem_pr/mcfg/x.mbn"
    data = (tmp_path / "fw/ath10k/board-2.bin").read_bytes()
    assert wifi.boards(str(d)).keys() == {0x04, 0x0A, 0xFF, 0x102}
    for i, n in ((4, b"b04"), (10, b"b0a"), (255, b"bin"), (258, b"102")):
        assert data.index(b"qmi-board-id=%x" % i) < data.index(b"board " + n)


def test_wifi_features():
    assert wifi.features() == bytes.fromhex("5143412d41544831304b0077" "02000000" "03000000" "40011d77"
                                            "05000000" "04000000" "04000000" "06000000" "04000000" "03000000")


def test_firmware_of_the_gpu_and_bluetooth(tmp_path):
    for n in ("vendor/firmware/a512_zap.mdt", "vendor/firmware/a512_zap.b02", "vendor/firmware/a508_zap.mdt",
              "bt/image/crbtfw21.tlv"):
        (tmp_path / n).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / n).write_bytes(b"x")
    (tmp_path / "fw").mkdir()
    assert wifi.collect_gpu(str(tmp_path / "vendor"), str(tmp_path / "fw"))
    assert set(os.listdir(tmp_path / "fw")) == {"a512_zap.mdt", "a512_zap.b02"}
    assert not wifi.collect_bluetooth(str(tmp_path / "bt"), str(tmp_path / "qca"))
    (tmp_path / "bt/image/crnv21.bin").write_bytes(b"x")
    assert wifi.collect_bluetooth(str(tmp_path / "bt"), str(tmp_path / "qca"))


def test_bluetooth_messages():
    r = bluetooth.request(0, bytes.fromhex("020304050607"))
    assert r == bytes.fromhex("3900" "0000" "0600" "070605040302")
    done = struct.pack("<HHHHB", 1, 0, 3, 0x39, 0)
    assert bluetooth.answer(done, 0) == 0 and bluetooth.answer(done, 1) is None
    assert bluetooth.answer(struct.pack("<HHHHB", 2, 0, 3, 0x39, 0x11), 0) == 0x11
    assert bluetooth.answer(struct.pack("<HHH", 6, 0, 0), 0) is None


def test_wifi_that_gave_up_is_tried_again(monkeypatch):
    calls = []
    devices = "wlp1s0:wifi:disconnected\nlo:loopback:connected (externally)\np2p-dev-wlp1s0:wifi-p2p:disconnected\n"
    saved = "u1:802-11-wireless:yes:0\nu2:802-11-wireless:no:5\nu3:gsm:yes:0\nu4:802-11-wireless:yes:10\n"
    auto = ["yes"]

    def nmcli(*a):
        if a[-1] == "device":
            return devices
        if a[-1] == "connection":
            return saved
        if a[0] == "-g":
            return auto[0] + "\n"
        calls.append(a[4])
        return "done" if a[4] == "u1" else ""
    monkeypatch.setattr(offline, "nmcli", nmcli)
    offline.retry()
    assert calls == ["u4", "u1"]
    auto[0] = "no"                  # disconnected on purpose
    offline.retry()
    devices = devices.replace("wifi:disconnected", "wifi:connected")
    auto[0] = "yes"
    offline.retry()
    assert calls == ["u4", "u1"]


def test_country_is_known_before_the_first_start_is_configured(tmp_path, monkeypatch):
    """The Wi-Fi driver reads it only once, when it is loaded."""
    disk = tmp_path / "userdata"
    monkeypatch.setattr(wifi.state, "VAR", str(tmp_path))
    disk.write_bytes(wifi.seed.pack({"hostname": b"server"}))       # login of the rescue system, no settings
    assert wifi.seed_country(disk) is None
    disk.write_bytes(wifi.seed.pack({"seed.json": b'{"wifi": {"country": "DE"}}'}))
    assert wifi.seed_country(disk) == "DE"                          # installed over USB
    (tmp_path / "seed.json").write_text('{"wifi": {"country": "HR"}}')
    assert wifi.seed_country(disk) == "HR"                          # reinstalled over SSH
    (tmp_path / "seed.json").write_text('{"wifi": null}')
    assert wifi.seed_country(disk) is None
