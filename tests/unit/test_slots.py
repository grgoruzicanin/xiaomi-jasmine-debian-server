"""Updates and rollback, with a model of the bootloader and the initramfs."""
import contextlib
import gzip
import hashlib
import os
import threading
import types

import pytest
import test_boot
from phonectl import bootimg, gpt, slots


def image(name):
    return bootimg.build(gzip.compress(name.encode() * 5000), b"initrd " + name.encode(), test_boot.DTB,
                         f"phonectl.image={name} quiet")


class Phone:
    """Boots like the bootloader: retry counter, then the other slot."""

    def __init__(self, tmp, monkeypatch):
        self.tmp, self.mp = tmp, monkeypatch
        self.disk = test_boot.make(tmp / "mmcblk0")
        for s in "ab":
            (tmp / f"boot_{s}").write_bytes(image("1.0.v1").ljust(300000, b"\xff"))
        (tmp / "boot-state").write_text("active=@a\nimage=1.0.v1\n")
        self.broken, self.unhealthy = set(), set()
        self.running = self.root = None
        self.switched = False

    def slots(self):
        mounts = self.tmp / "mountinfo"
        mounts.write_text(f"1 0 0:1 /{self.root} / rw - btrfs /dev/mmcblk0p72 rw\n")
        self.mp.setenv("PHONECTL_MOUNTS", str(mounts))
        return slots.Slots(str(self.tmp), self.disk, str(self.tmp / "boot_{}"), f"x phonectl.image={self.running}")

    def raw_attrs(self, slot, **kw):
        """what the bootloader itself may do, including the slot switch"""
        t = gpt.Table(self.disk)
        t.update({slot: kw})

    def switch(self):
        """The bootloader's own switch, modelled by exchanging images and
        success flags: code under test only sees names of cur and alt."""
        a, b = self.tmp / "boot_a", self.tmp / "boot_b"
        x = a.read_bytes()
        a.write_bytes(b.read_bytes())
        b.write_bytes(x)
        self.raw_attrs("a", successful=1, unbootable=0, retry=7)
        self.raw_attrs("b", successful=0, unbootable=1, retry=0)
        self.switched = True

    def boot(self, limit=30):
        """Power on until a system stays up; returns the number of attempts."""
        for n in range(1, limit):
            at = gpt.Table(self.disk).attrs("a")
            if not at["successful"]:
                if at["retry"] == 0:
                    b = gpt.Table(self.disk).attrs("b")
                    assert b["successful"] and not b["unbootable"], "phone would stay in fastboot"
                    self.switch()
                    continue
                self.raw_attrs("a", retry=at["retry"] - 1)
            # The bootloader stops in fastboot on a damaged image, it does not retry
            p = bootimg.parse((self.tmp / "boot_a").read_bytes())
            assert p["ok"], "phone would stay in fastboot"
            self.running = bootimg.image_id(p["cmdline"])
            if self.running in self.broken:
                continue                                    # early crash, reset
            if not self.initramfs():
                continue
            if self.running in self.unhealthy and self.root == "@b":
                s = self.slots()
                if s.load()["trial"]:
                    s.abandon()
                continue
            return n
        raise AssertionError("never came up")

    def initramfs(self):
        """Same rules as src/initramfs/scripts/phonectl"""
        f = self.tmp / "boot-state"
        s = slots.parse_state(f.read_text())
        self.root = s["active"]
        if s["trial"] and s["trial_image"] == self.running:
            if int(s["tries"]) > 0:
                s["tries"] = str(int(s["tries"]) - 1)
                f.write_text(slots.format_state(s))
                self.root = s["trial"]
            else:
                good = (self.tmp / "boot_b").read_bytes()[:int(s["good_len"])]
                assert hashlib.sha256(good).hexdigest() == s["good_sha"]
                (self.tmp / "boot_a").write_bytes(good.ljust(300000, b"\xff"))
                s.update(failed=s["trial_image"], trial="", trial_image="", tries="")
                f.write_text(slots.format_state(s))
                return False
        return True


@pytest.fixture
def phone(tmp_path, monkeypatch):
    p = Phone(tmp_path, monkeypatch)
    assert p.boot() == 1 and p.running == "1.0.v1"
    p.slots().confirm()
    return p


def test_good_update(phone):
    assert phone.slots().start_trial(image("1.0.v2"), "@b")
    assert phone.boot() == 1 and (phone.running, phone.root) == ("1.0.v2", "@b")
    assert phone.slots().confirm() == "confirmed"
    for _ in range(12):             # the retry counter no longer matters
        assert phone.boot() == 1 and (phone.running, phone.root) == ("1.0.v2", "@b")
    assert phone.slots().confirm() is None
    # and the next one
    assert phone.slots().start_trial(image("1.0.v3"), "@a")
    phone.boot()
    assert phone.slots().confirm() == "confirmed" and phone.root == "@a"


def test_kernel_that_never_starts(phone):
    phone.broken.add("1.0.v2")
    phone.slots().start_trial(image("1.0.v2"), "@b")
    phone.boot()
    assert (phone.running, phone.root) == ("1.0.v1", "@a")
    assert phone.slots().confirm() == "rolled back"
    assert phone.slots().load()["failed"] == "1.0.v2"
    assert phone.slots().start_trial(image("1.0.v3"), "@b") and phone.boot() and phone.running == "1.0.v3"


def test_unhealthy_system(phone):
    phone.unhealthy.add("1.0.v2")
    phone.slots().start_trial(image("1.0.v2"), "@b")
    phone.boot()
    assert (phone.running, phone.root) == ("1.0.v1", "@a")
    assert phone.slots().load()["failed"] == "1.0.v2"


def test_system_that_crashes_before_the_health_check(phone):
    phone.slots().start_trial(image("1.0.v2"), "@b")
    for _ in range(slots.TRIES):
        phone.boot()
        assert phone.running == "1.0.v2"
    phone.boot()
    assert (phone.running, phone.root) == ("1.0.v1", "@a")
    assert phone.slots().confirm() is None      # the initramfs already recorded the failure
    assert not phone.switched                   # and it did not need the bootloader's fallback


def test_power_cut_at_every_step(phone, monkeypatch):
    """Every write of an update may be the last one."""
    import os
    import shutil
    real, base = os.write, phone.tmp
    save = base / "save"
    save.mkdir()
    (base / "boot_b").write_bytes(image("1.0.v0").ljust(300000, b"\xff"))      # so that it has to be replaced
    files = ("mmcblk0", "boot_a", "boot_b", "boot-state")
    for f in files:
        shutil.copy(base / f, save / f)
    cut, finished = 0, False
    while not finished:
        for f in files:
            shutil.copy(save / f, base / f)
        phone.running, phone.root = "1.0.v1", "@a"
        n = [0]

        def write(fd, data):
            if n[0] == cut:
                raise KeyboardInterrupt
            n[0] += 1
            return real(fd, data)
        s = phone.slots()
        monkeypatch.setattr(os, "write", write)
        try:
            s.start_trial(image("1.0.v2"), "@b")
            finished = True
        except KeyboardInterrupt:
            pass
        monkeypatch.setattr(os, "write", real)
        try:
            gpt.Table(phone.disk)
        except gpt.GptError:
            # The bootloader uses and repairs from the valid copy; do the same
            repair(phone.disk)
        phone.boot()
        assert (phone.running, phone.root) in (("1.0.v1", "@a"), ("1.0.v2", "@b")), cut
        phone.slots().confirm()
        assert phone.boot() == 1
        cut += 1
    assert cut > 20


def repair(path):
    t = gpt.Table.__new__(gpt.Table)
    n = test_boot.BLOCKS
    with open(path, "r+b") as f:
        for lba, other in ((1, n - 1), (n - 1, 1)):
            try:
                raw, ents, at = t._load(f, lba)
            except gpt.GptError:
                continue
            f.seek(other * test_boot.B)
            h = bytearray(f.read(test_boot.B))
            h[88:92] = raw[88:92]
            h[16:20] = bytes(4)
            import struct
            import zlib
            struct.pack_into("<I", h, 16, zlib.crc32(h[:92]))
            f.seek(other * test_boot.B)
            f.write(h)
            f.seek((2 if other == 1 else test_boot.BACKUP) * test_boot.B)
            f.write(ents)
            return


def test_refusals(phone):
    s = phone.slots()
    with pytest.raises(slots.SlotError):
        s.start_trial(bootimg.build(gzip.compress(b"x"), b"", test_boot.DTB, "foreign"), "@b")
    with pytest.raises(slots.SlotError):
        s.abandon()
    assert s.start_trial(image("1.0.v2"), "@b")
    with pytest.raises(slots.SlotError):        # another system is already waiting
        phone.slots().start_trial(image("1.0.v3"), "@a")


def test_kernel_that_cannot_be_unpacked(phone):
    good = gzip.compress(os.urandom(200000))
    assert bootimg.unpacks(good) and bootimg.unpacks(good + test_boot.DTB)
    middle = good[:90000] + bytes(4096) + good[94096:]
    files = [p for p in sorted(phone.tmp.iterdir()) if p.name != "mountinfo"]
    before = [p.read_bytes() for p in files]
    for bad in (middle, good[:-9], good[:2] + b"no kernel"):
        assert not bootimg.unpacks(bad)
        img = bootimg.build(bad, b"initrd", test_boot.DTB, "phonectl.image=1.0.v2")
        with pytest.raises(slots.SlotError, match="damaged"):
            phone.slots().start_trial(img, "@b")
    assert before == [p.read_bytes() for p in files]


def test_image_rebuilt_before_the_first_boot(phone):
    """apt may rebuild the initramfs several times in one upgrade"""
    for v in ("1.0.v2", "1.0.v3", "1.0.v4"):
        assert phone.slots().start_trial(image(v), "@a")
    phone.broken.add("1.0.v4")
    phone.boot()
    assert phone.running == "1.0.v1" and phone.slots().confirm() == "rolled back"


def test_manual_rollback(phone):
    phone.slots().start_trial(image("1.0.v2"), "@b")
    phone.boot()
    phone.slots().confirm()
    with pytest.raises(slots.SlotError):        # its modules are gone
        phone.slots().go_back()
    (phone.tmp / "@a/usr/lib/modules/1.0").mkdir(parents=True)
    assert phone.slots().go_back() == ("@a", "1.0.v1")
    phone.boot()
    assert (phone.running, phone.root) == ("1.0.v1", "@a") and phone.slots().confirm() == "confirmed"


@pytest.mark.skipif(os.name == "nt", reason="needs Unix file locks")
def test_lock_waits_for_a_status_command(tmp_path, monkeypatch):
    """`phonectl slots` in the wrong second once made the health check fail."""
    import fcntl
    monkeypatch.setattr(slots.hw, "machine_matches", lambda: True)
    monkeypatch.setattr(slots.state, "RUN", str(tmp_path))
    monkeypatch.setattr(slots, "top_level", contextlib.nullcontext)
    monkeypatch.setattr(slots, "Slots", lambda: types.SimpleNamespace(table=types.SimpleNamespace(path=tmp_path / "sde")))
    (tmp_path / "sde").touch()
    other = open(tmp_path / "slots.lock", "w")
    fcntl.flock(other, fcntl.LOCK_EX)
    with pytest.raises(slots.SlotError, match="another update"), slots.opened(0.2):
        pass
    threading.Timer(0.3, other.close).start()
    with slots.opened(5), open(tmp_path / "sde", "rb") as udev, pytest.raises(BlockingIOError):
        fcntl.flock(udev, fcntl.LOCK_SH | fcntl.LOCK_NB)    # keeps udev from reading the partition table again
