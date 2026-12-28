import json
import os
import shutil
import socket
import struct
import subprocess
import sys
import threading
import zipfile

import pytest

TOP = os.path.join(os.path.dirname(__file__), "..", "..")
sys.path.insert(0, os.path.join(TOP, "installer"))
sys.path.insert(0, os.path.join(TOP, "tools"))
import core  # noqa: E402
import mkbundle  # noqa: E402
import mkdocs  # noqa: E402
import mksparse  # noqa: E402
import passwd  # noqa: E402
import test_boot  # noqa: E402
import test_seed  # noqa: E402
from phonectl import bootimg, device, seed, update  # noqa: E402


def test_sha512_crypt():
    # expected value from: openssl passwd -6 -salt saltstring 'Hello world!'
    assert passwd.sha512_crypt("Hello world!", "saltstring", 5000) == \
        "$6$saltstring$svn8UoSVapNtMuq1ukKS4tPQd8iKwSMHWjl/O817G3uBnIFNjnQJuesI68u4OTLiBFdcbYEdFCoEOfaS35inz1"
    assert seed.check(test_seed.with_("user.password_hash", passwd.sha512_crypt("pässword")))


@pytest.mark.skipif(os.name == "nt" or not shutil.which("openssl"), reason="needs openssl on Linux")
@pytest.mark.parametrize("pw", ["x", "pässword 😀", "a" * 63, "b" * 64, "c" * 65, "d" * 130])
def test_sha512_crypt_against_openssl(pw):
    r = subprocess.run(["openssl", "passwd", "-6", "-salt", "abcdefgh12345678", "-stdin"], input=pw + "\n",
                       capture_output=True, text=True, check=True)
    assert passwd.sha512_crypt(pw, "abcdefgh12345678", 5000) == r.stdout.strip()


SIZES = device.REQUIRES["partitions"]


class Phone(core.Fastboot):
    """A phone in fastboot mode; records what is written."""

    def __init__(self, **over):
        self.exe, self.serial, self.log, self.flashed = "fake", None, [], {}
        self.vars = {"product": device.PRODUCT, "unlocked": "yes", "current-slot": "a", "slot-count": "2",
                     "is-userspace": "no", "battery-voltage": "3900",
                     "partition-size:userdata": hex(222 << 30),
                     **{"partition-size:" + k: hex(v) for k, v in SIZES.items()}, **over}
        self.fail = None

    def _run(self, *args, timeout=0):
        self.log.append(args)
        if args[0] == "devices":
            return 0, "abc123\t fastboot"
        if args[0] == "getvar":
            v = self.vars.get(args[1])
            return (0, f"{args[1]}: {v}\nFinished") if v is not None else (1, "getvar:x FAILED (remote: 'unknown')")
        if args[0] == self.fail:
            return 1, "FAILED (remote: 'not allowed')"
        if args[0] == "flash":
            with open(args[2], "rb") as f:
                self.flashed[args[1]] = f.read()
        return 0, "OKAY"

    @property
    def writes(self):
        return [a for a in self.log if a[0] not in ("getvar", "devices")]


@pytest.fixture
def release(tmp_path):
    import gzip
    d = tmp_path / "rel"
    d.mkdir()
    img = bootimg.build(gzip.compress(b"k" * 9999), b"rd", test_boot.DTB, "phonectl.image=1.0.abc")
    (d / "boot.img").write_bytes(img)
    (d / "validate.img").write_bytes(img)
    (d / "vbmeta.img").write_bytes(b"AVB0".ljust(4096, b"\0"))
    (d / "rootfs.tar.zst").write_bytes(b"x" * 1000)
    raw = bytearray(4096 * 1000)
    raw[65536:65536 + 9000] = os.urandom(9000)
    raw[4096 * 500:4096 * 500 + 10] = b"0123456789"
    (d / "raw").write_bytes(raw)
    mksparse.convert(str(d / "raw"), str(d / "userdata.simg"))
    sys.argv = ["mkbundle", str(d), "1.0.0", "12345"]
    mkbundle.main()
    return str(d / "phonectl-server-1.0.0.zip"), bytes(raw)


def unsparse(data):
    """What the partition holds afterwards; it was full of old data before."""
    _, _, _, fh, ch, bs, total, chunks, _ = struct.unpack("<IHHHHIIII", data[:28])
    off, out = fh, bytearray()
    for _ in range(chunks):
        kind, _, n, size = struct.unpack_from("<HHII", data, off)
        out += {0xCAC1: lambda: data[off + ch:off + size], 0xCAC2: lambda: data[off + ch:off + size] * (n * bs // 4),
                0xCAC3: lambda: b"\xaa" * (n * bs)}[kind]()
        off += size
    assert off == len(data) and len(out) == total * bs
    return bytes(out)


def test_unallocated_end_is_skipped(tmp_path):
    raw = os.urandom(100 << 10) + bytes(28 << 10) + bytes(1 << 20)
    (tmp_path / "raw").write_bytes(raw)
    mksparse.convert(str(tmp_path / "raw"), str(tmp_path / "s"), 128 << 10)
    disk = unsparse((tmp_path / "s").read_bytes())
    assert disk[:128 << 10] == raw[:128 << 10] and disk[128 << 10:] == b"\xaa" * (1 << 20)
    (tmp_path / "raw").write_bytes(raw[:-(1 << 20)] + b"x" + raw[-(1 << 20) + 1:])
    with pytest.raises(SystemExit, match="behind"):
        mksparse.convert(str(tmp_path / "raw"), str(tmp_path / "s"), 128 << 10)


def test_wrong_target_release_is_refused(release, monkeypatch):
    monkeypatch.setattr(device, "PRODUCT", "another-phone")
    with pytest.raises(core.InstallError, match="not for"):
        core.Bundle(release[0])
    with pytest.raises(ValueError, match="not for"):
        update.Bundle(release[0])


@pytest.mark.parametrize("field", ["MODEL", "PRODUCT"])
def test_recovery_guide_cannot_be_rebranded(monkeypatch, field):
    monkeypatch.setattr(device, field, "another-phone")
    with pytest.raises(SystemExit, match="recovery.html"):
        mkdocs.main()


def test_release_cannot_weaken_partition_checks(release, tmp_path):
    fb = Phone()
    bundle = core.Bundle(release[0])
    del bundle.requires["partitions"]["boot_a"]
    with pytest.raises(core.InstallError, match="requirements"):
        core.install_usb(fb, bundle, test_seed.GOOD, str(tmp_path), lambda x: None)
    assert fb.writes == []


def test_flash_steps_must_match_declared_layout(release, tmp_path, monkeypatch):
    fb = Phone()
    bundle = core.Bundle(release[0])
    # Simulate a fork that changed both the installer and release requirements.
    del bundle.requires["partitions"]["vbmeta_b"]
    monkeypatch.setattr(device, "REQUIRES", bundle.requires)
    with pytest.raises(core.InstallError, match="flash steps"):
        core.install_usb(fb, bundle, test_seed.GOOD, str(tmp_path), lambda x: None)
    assert fb.writes == []


def test_install(release, tmp_path):
    zip_path, raw = release
    fb = Phone()
    fb.connect()
    core.install_usb(fb, core.Bundle(zip_path), test_seed.GOOD, str(tmp_path), lambda x: None)
    disk = unsparse(fb.flashed["userdata"])
    assert json.loads(seed.unpack(disk[:seed.AREA])["seed.json"])["hostname"] == "home-server"
    assert disk[seed.AREA:] == raw[seed.AREA:]
    assert fb.flashed["boot_a"] == fb.flashed["boot_b"] and bootimg.parse(fb.flashed["boot_a"])["ok"]
    # only these partitions may ever be written
    assert set(fb.flashed) == {f"{p}_{s}" for p in ("boot", "vbmeta") for s in "ab"} | {"userdata"}
    assert [w for w in fb.writes if w[0] != "flash"] == [("set_active", "a"), ("reboot",)]
    assert [w[1] for w in fb.writes if w[0] == "flash"][-1] == "boot_a"


@pytest.mark.parametrize("over", [
    {"product": "wrong-phone"}, {"product": None}, {"unlocked": "no"}, {"unlocked": None}, {"current-slot": ""},
    {"slot-count": "1"}, {"is-userspace": "yes"}, {"battery-voltage": "3400"}, {"battery-voltage": "3400000"},
    {"partition-size:boot_a": "0x6000000"}, {"partition-size:boot_b": None},
    {"partition-size:vbmeta_a": None}, {"partition-size:vbmeta_b": "0x1000"},
    {"partition-size:userdata": hex(10 << 30)}])
def test_wrong_devices_are_refused_before_any_write(release, tmp_path, over):
    fb = Phone(**over)
    with pytest.raises(core.InstallError):
        core.install_usb(fb, core.Bundle(release[0]), test_seed.GOOD, str(tmp_path), lambda x: None)
    assert fb.writes == []


def test_damaged_archive_is_refused_before_any_write(release, tmp_path):
    data = bytearray(open(release[0], "rb").read())
    at = data.rindex(b"0123456789")         # inside userdata.simg
    data[at] ^= 1
    bad = tmp_path / "bad.zip"
    bad.write_bytes(data)
    fb = Phone()
    with pytest.raises((core.InstallError, zipfile.BadZipFile)):
        core.install_usb(fb, core.Bundle(str(bad)), test_seed.GOOD, str(tmp_path), lambda x: None)
    assert fb.writes == []


def test_failed_write_stops(release, tmp_path):
    fb = Phone()
    fb.fail = "flash"
    with pytest.raises(core.InstallError, match="not allowed"):
        core.install_usb(fb, core.Bundle(release[0]), test_seed.GOOD, str(tmp_path), lambda x: None)
    assert len(fb.writes) == 1


def test_ssh_arguments_cannot_be_injected():
    for host, user in (("-oProxyCommand=x", "a"), ("h;reboot", "a"), ("h", "a b"), ("h", "-x")):
        with pytest.raises(core.InstallError):
            core.ssh_command(host, user)


@pytest.mark.skipif(os.name == "nt", reason="runs on the phone")
def test_interrupted_upload_leaves_nothing_behind(tmp_path):
    folder = tmp_path / ".cache" / "phonectl"

    def upload(data, size):
        r = subprocess.run(["sh", "-c", core.upload_command(size)], input=data, cwd=tmp_path, capture_output=True, check=False)
        return r.returncode, {p.name: p.read_bytes() for p in folder.iterdir()}
    assert upload(b"x" * 100, 100) == (0, {"release.zip": b"x" * 100})
    assert upload(b"y" * 60, 100) == (1, {})
    (folder / "upload.1").write_bytes(b"left over from a power cut")
    assert upload(b"z" * 100, 100) == (0, {"release.zip": b"z" * 100})


def test_ssh_password_login():
    """One password for all connections; it is given to ssh, never written."""
    secret = "p%ä !&\"x"
    with core.ssh_login(secret) as env:
        ask = env["SSH_ASKPASS"]
        r = subprocess.run([ask, "me@host's password: "], env=env, capture_output=True, check=True)
        assert r.stdout.decode().rstrip("\r\n") == secret
        assert subprocess.run([ask, "Enter passphrase for key: "], env=env, capture_output=True).returncode == 1
        for name in os.listdir(os.path.dirname(ask)):
            with open(os.path.join(os.path.dirname(ask), name), encoding="utf-8") as f:
                assert secret not in f.read()
    assert not os.path.exists(ask)
    with core.ssh_login("") as env:
        assert env is None
    assert "BatchMode=yes" in core.ssh_command("h", "me") and "BatchMode=yes" not in core.ssh_command("h", "me", True)


@pytest.mark.parametrize("greeting, ready", [(b"SSH-2.0-OpenSSH\r\n", True), (b"", False)])
def test_ready_means_that_ssh_answers(greeting, ready):
    """A port that opens and closes again is not a server one can log in to."""
    with socket.create_server(("127.0.0.1", 0)) as s:
        def answer():
            c = s.accept()[0]
            c.sendall(greeting)
            c.close()
        t = threading.Thread(target=answer)
        t.start()
        assert core.reachable("127.0.0.1", s.getsockname()[1]) is ready
        t.join()
