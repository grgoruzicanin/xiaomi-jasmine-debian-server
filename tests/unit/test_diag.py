import importlib.machinery
import importlib.util
import os

import pytest

PATH = os.path.join(os.path.dirname(__file__), "../../src/overlay/usr/bin/phonectl-diag")
loader = importlib.machinery.SourceFileLoader("phonectl_diag", PATH)
diag = importlib.util.module_from_spec(importlib.util.spec_from_loader("phonectl_diag", loader))
loader.exec_module(diag)

R = diag.Redactor({"home-server": "<hostname>", "alice": "<user>", "My Net": "<wifi name>", "hunter2hunter2": "<psk>",
                   "R58N123": "<serial>"})


@pytest.mark.parametrize("secret, line", [
    ("hunter2hunter2", "key hunter2hunter2 used"),
    ("My Net", "wlp1s0: associated with My Net (5 GHz)"),
    ("alice", "session opened for user alice(uid=1000)"),
    ("alice", "/home/alice/.ssh"),
    ("Tr0ub4dor", "password=Tr0ub4dor"), ("abcdefgh", '"psk": "abcdefgh"'), ("s3cr3t", "token: s3cr3t"),
    ("AAAAC3NzaC1lZDI1NTE5AAAAIGJ3", "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIGJ3bW1hZGV1cGtl me@pc"),
    ("b3BlbnNzaC1r", "-----BEGIN OPENSSH PRIVATE KEY-----\nb3BlbnNzaC1r\nZXkt\n-----END OPENSSH PRIVATE KEY-----"),
    ("rounds", "root:$6$rounds=5000$saltsalt$hashhashhash:19000"), ("yescrypt9", "x:$y$j9T$yescrypt9abcdef$zz:1"),
    ("02:c0:1d:12:00:01", "dev usb0 addr 02:c0:1d:12:00:01"), ("867530912345678", "equipment id: 867530912345678"),
    ("867530912345678", "modem says 867530912345678"), ("8949123456789012345", "iccid 8949123456789012345"),
    ("89.12.34.56", "public 89.12.34.56"), ("2a02:810a", "inet6 2a02:810a:1234:5600::1/64"),
    ("96ff:fe6e", "wlp1s0 UP 192.168.8.127/24 fe80::fe02:96ff:fe6e:16d5/64"), ("ff:fe6e", "from 2a02::a2:96ff:fe6e:16d5"),
    ("someone@example.org", "mail someone@example.org"), ("abc123", "androidboot.serialno=abc123 quiet"),
    ("Other Net", "SSID: 'Other Net' found"), ("u:p", "http://u:p@host/x"), ("dG9rZW50b2tlbg", "Bearer dG9rZW50b2tlbg==")])
def test_secrets_are_removed(secret, line):
    assert secret not in R(line)


@pytest.mark.parametrize("line", [
    "[   12.345678] ath10k_snoc 18800000.wifi: chip_id 0x12", "192.168.8.104/24 via 10.0.0.1", "23:59:58 power lost",
    "kernel 7.3.11-phonectl-server", "limit 500000 uA, 3921000 uV", "Battery 62 %, 41 C", "usb 1-1: new high-speed",
    "pinctrl-sdm660 3100000.pinctrl: ok", "phonectl-powerd: battery: hold (was charge)"])
def test_useful_text_stays(line):
    assert R(line) == line


def test_no_write_access_to_the_system():
    """The tool must stay read-only: its only file opened for writing is the report."""
    src = open(PATH, encoding="utf-8").read()
    assert src.count("O_WRONLY") == 1 and "O_RDWR" not in src
    assert '"w"' in src and src.count('"w"') == 1


def test_saved_crashes(tmp_path):
    live, archive = tmp_path / "live", tmp_path / "archive"
    assert "No saved" in diag.crash_records(live, archive)
    live.mkdir()
    archive.mkdir()
    (live / "dmesg-ramoops-0").write_bytes(b"old" + b"x" * 40000 + b"\nOops: \xff password=hidden")
    (archive / "dmesg-ramoops-1").write_text("first\n" + "line\n" * 160 + "Kernel panic")
    for name in ("pmsg-ramoops-0", "console-ramoops-0", "dmesg-ramoops-0.enc.z"):
        (archive / name).write_text("unrelated")
    result = R(diag.crash_records(live, archive))
    assert "Oops:" in result and "Kernel panic" in result
    assert not any(word in result for word in ("old", "first", "hidden", "unrelated"))
    assert (live / "dmesg-ramoops-0").stat().st_size > 40000


@pytest.mark.parametrize("prefix, start, keep_start", [
    (b"password=", b"hidden\n", False),
    (b"previous line\n", b"Oops: first complete line\n", True),
])
def test_crash_record_byte_boundary(tmp_path, prefix, start, keep_start):
    end = b"\nKernel panic"
    window = start.ljust(32768 - len(end), b"x") + end
    (tmp_path / "dmesg-ramoops-0").write_bytes(prefix + window)
    result = R(diag.crash_records(tmp_path, tmp_path / "archive"))
    assert (start.decode().strip() in result) == keep_start
    assert "Kernel panic" in result


@pytest.mark.parametrize("role, controllers, result", [
    ("host [device]", ["/sys/class/udc/a800000.usb"], True), ("host [device]", [], False),
    ("[host] device", [], None), (None, ["/sys/class/udc/a800000.usb"], True), (None, [], False)])
def test_usb_device_mode_is_not_checked_on_a_dock(role, controllers, result):
    assert diag.usb_device_mode(controllers, {"port0.data_role": role} if role else {}) is result
