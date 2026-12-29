"""Boot slots, trial boots and rollback.

Terms: `cur` is the slot the bootloader is using, `alt` the other one.

  boot_<cur>  image being used, or on trial
  boot_<alt>  copy of the last image that is known to work

A new image is always written to boot_<cur>, after the working one was copied
to boot_<alt>. Until the new image is confirmed three independent mechanisms
bring the old one back:

  1. The kernel never starts: the bootloader's retry counter runs out and it
     changes to boot_<alt> by itself.
  2. The kernel starts but the system does not: the initramfs counts tries in
     the boot state file and puts the old image and root back.
  3. The system starts but is not healthy: phonectl-health gives up the trial.

The boot state is a small key=value file in the top level of the Btrfs volume,
because the initramfs reads it with a shell. Root subvolumes are @a and @b.
"""
import contextlib
import hashlib
import os
import subprocess
import time

from . import bootimg, device, gpt, hw, state

TOP = "/run/phonectl/top"
STATE = "boot-state"
TRIES = 3
KEYS = ("active", "previous", "image", "good_len", "good_sha", "trial", "trial_image", "trial_net", "tries", "failed")


class SlotError(Exception):
    pass


def parse_state(text):
    out = dict.fromkeys(KEYS, "")
    for line in text.split("\n"):
        k, eq, v = line.strip().partition("=")
        if eq and k in out:
            out[k] = v
    return out


def format_state(s):
    for k, v in s.items():
        if k not in KEYS or not all(c.isalnum() or c in "@._+-~:" for c in str(v)):
            raise SlotError(f"invalid boot state value {k}={v!r}")
    return "".join(f"{k}={s.get(k, '')}\n" for k in KEYS)


class Slots:
    """All persistent boot changes. Paths can be replaced for tests."""

    def __init__(self, top=TOP, disk=None, part="/dev/disk/by-partlabel/boot_{}", cmdline=None):
        self.top, self.part = top, part
        self.table = gpt.Table(disk or gpt.boot_disk())
        self.cur = self.table.active()
        self.alt = "b" if self.cur == "a" else "a"
        self.cmdline = cmdline if cmdline is not None else hw.read("/proc/cmdline", "")

    # --- state file ----------------------------------------------------------
    def load(self):
        try:
            with open(os.path.join(self.top, STATE)) as f:
                s = parse_state(f.read())
        except FileNotFoundError:
            s = parse_state("")
        s["active"] = s["active"] or "@a"
        return s

    def store(self, s):
        path = os.path.join(self.top, STATE)
        with open(path + ".new", "w", newline="\n") as f:
            f.write(format_state(s))
            f.flush()
            os.fsync(f.fileno())
        os.replace(path + ".new", path)
        if hasattr(os, "O_DIRECTORY"):
            fd = os.open(self.top, os.O_RDONLY | os.O_DIRECTORY)
            os.fsync(fd)
            os.close(fd)

    # --- images --------------------------------------------------------------
    def read_image(self, slot):
        """The image in a slot without the unused rest of the partition."""
        with open(self.part.format(slot), "rb") as f:
            head = f.read(bootimg.PAGE)
            try:
                size = bootimg.parse(head)["size"]
            except ValueError as e:
                raise SlotError(f"boot_{slot}: {e}") from None
            if size > bootimg.SIZE_LIMIT:
                raise SlotError(f"boot_{slot}: damaged header")
            data = head + f.read(size - len(head))
        if not bootimg.parse(data)["ok"]:
            raise SlotError(f"boot_{slot}: checksum mismatch")
        return data

    def write_image(self, slot, data):
        if not bootimg.parse(data)["ok"]:
            raise SlotError("refusing to write a damaged boot image")
        path = self.part.format(slot)
        fd = os.open(path, os.O_RDWR | getattr(os, "O_BINARY", 0))
        try:
            if os.lseek(fd, 0, 2) < len(data):
                raise SlotError(f"boot image does not fit in boot_{slot}")
            # Header last: an interrupted write leaves an image the bootloader rejects
            os.lseek(fd, 0, 0)
            os.write(fd, b"\0" * bootimg.PAGE)
            os.fsync(fd)
            for off in range(bootimg.PAGE, len(data), 1 << 20):
                os.lseek(fd, off, 0)
                os.write(fd, data[off:off + (1 << 20)])
            os.fsync(fd)
            os.lseek(fd, 0, 0)
            os.write(fd, data[:bootimg.PAGE])
            os.fsync(fd)
            with contextlib.suppress(OSError, AttributeError):
                os.posix_fadvise(fd, 0, 0, os.POSIX_FADV_DONTNEED)
        finally:
            os.close(fd)
        if self.read_image(slot) != data:
            raise SlotError(f"boot_{slot} did not read back as written")

    # --- operations ------------------------------------------------------------
    def running_image(self):
        return bootimg.image_id(self.cmdline)

    def start_trial(self, image, root, need_net=False):
        """Install `image` for the next boot, with `root` ("@a"/"@b") as system.
        With need_net the trial only succeeds if the network comes up."""
        s, run = self.load(), self.running_image()
        waiting = bool(s["trial"])
        if waiting and (run != s["image"] or run == s["trial_image"] or root != s["trial"]):
            raise SlotError("another update is on trial; reboot or run 'phonectl rollback' first")
        new = bootimg.parse(image)
        new_id = bootimg.image_id(new["cmdline"])
        if not new["ok"] or not new_id:
            raise SlotError("not a boot image of this project")
        if not bootimg.unpacks(new["kernel"]):
            raise SlotError("the kernel in this boot image is damaged")
        if waiting:                     # not booted yet: only the new image changes
            good = self.read_image(self.alt)
            if hashlib.sha256(good).hexdigest() != s["good_sha"]:
                raise SlotError("the saved boot image is damaged")
        else:
            good = self.read_image(self.cur)
            if bootimg.image_id(bootimg.parse(good)["cmdline"]) != run:
                raise SlotError("the running system was not started from the current boot slot; reboot first")
            if new_id == run and root == s["active"]:
                return False
            try:
                same = self.read_image(self.alt) == good
            except SlotError:
                same = False
            if not same:
                self.table.update({self.alt: {"successful": 0, "unbootable": 1}})
                self.write_image(self.alt, good)
        self.table.update({self.alt: {"priority": 2, "retry": 7, "successful": 1, "unbootable": 0}})
        s.update(image=run, previous=s["active"], good_len=str(len(good)), good_sha=hashlib.sha256(good).hexdigest(), trial=root,
                 trial_image=new_id, trial_net="1" if need_net else "", tries=str(TRIES), failed="")
        self.store(s)
        # Two more than TRIES: the initramfs undoes the update before the bootloader has to
        self.replace_current(image, retry=TRIES + 2, successful=0)
        return True

    def replace_current(self, image, **after):
        """Write boot_<cur>. Meanwhile it has no tries left, so that after a power
        cut the bootloader goes to boot_<alt>; a half-written image would make
        it stop in fastboot."""
        self.table.update({self.cur: {"priority": 3, "retry": 0, "successful": 0, "unbootable": 0}})
        self.write_image(self.cur, image)
        self.table.update({self.cur: after})

    def confirm(self):
        """The running system is healthy. Returns what happened or None."""
        s, run = self.load(), self.running_image()
        out = None
        if s["trial"]:
            if run == s["trial_image"] and self.running_root() == s["trial"]:
                s.update(active=s["trial"], image=run, trial="", trial_image="", trial_net="", tries="", failed="")
                out = "confirmed"
            else:                   # the bootloader or initramfs went back to the old image
                s.update(failed=s["trial_image"], trial="", trial_image="", trial_net="", tries="")
                out = "rolled back"
        self.table.update({self.cur: {"priority": 3, "successful": 1, "unbootable": 0}})
        if out or s["image"] != run:
            s["image"] = run or ""
            self.store(s)
        return out

    def running_root(self):
        with open(os.environ.get("PHONECTL_MOUNTS", "/proc/self/mountinfo")) as f:
            for line in f:
                w = line.split()
                if w[4] == "/":
                    return w[3].strip("/").split("/")[0]
        return ""

    def abandon(self):
        """Give up the trial: the old image goes back to boot_<cur>. The caller reboots."""
        s = self.load()
        if not s["trial"]:
            raise SlotError("no update is on trial")
        good = self.read_image(self.alt)
        if hashlib.sha256(good).hexdigest() != s["good_sha"]:
            raise SlotError("the saved boot image is damaged")
        self.replace_current(good, retry=7, successful=1)
        s.update(failed=s["trial_image"], trial="", trial_image="", trial_net="", tries="")
        self.store(s)

    def go_back(self):
        """Return to the previous image and its system after a confirmed update."""
        s = self.load()
        if s["trial"]:
            self.abandon()
            return s["active"], s["image"]
        old = self.read_image(self.alt)
        old_id = bootimg.image_id(bootimg.parse(old)["cmdline"]) or ""
        root = s["previous"]
        modules = os.path.join(self.top, root, "usr/lib/modules", old_id.rpartition(".")[0])
        if not root or not old_id or old_id == self.running_image() or not os.path.isdir(modules):
            raise SlotError("there is no previous system to go back to")
        self.start_trial(old, root)
        return root, old_id


@contextlib.contextmanager
def top_level():
    """Mounts the top level of the root volume while in use."""
    dev = subprocess.run(["findmnt", "-nvo", "SOURCE", "/"], check=True, capture_output=True, text=True).stdout.strip()
    os.makedirs(TOP, mode=0o700, exist_ok=True)
    mine = not os.path.ismount(TOP)
    if mine:
        subprocess.run(["mount", "-t", "btrfs", "-o", "subvolid=5,noatime", dev, TOP], check=True)
    try:
        yield TOP
    finally:
        if mine:
            subprocess.run(["umount", TOP], check=False)


@contextlib.contextmanager
def opened(wait=20):
    """Exclusive access to slots of the running phone, after waiting for others."""
    import fcntl
    if not hw.machine_matches():
        raise SlotError(f"expected a {device.MODEL}")
    os.makedirs(state.RUN, exist_ok=True)
    with open(os.path.join(state.RUN, "slots.lock"), "w") as lock:
        end = time.monotonic() + wait
        while True:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= end:
                    raise SlotError("another update is running") from None
                time.sleep(0.1)
        # After the last change udev reads the partition table again, and the boot
        # partitions are gone for a moment. Wait until they are back.
        subprocess.run(["udevadm", "settle", "--timeout=10"], check=False)
        with top_level():
            s = Slots()
            with open(s.table.path, "rb") as disk:
                # While the disk is locked, udev does not read its partition table again
                # after each change. That would remove the boot partitions for a moment.
                fcntl.flock(disk, fcntl.LOCK_EX)
                yield s
