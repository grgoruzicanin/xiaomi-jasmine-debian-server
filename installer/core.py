"""Everything the installer does, without any user interface."""
import hashlib
import json
import os
import re
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import time
import urllib.request
import zipfile
from contextlib import contextmanager

from phonectl import bootimg, device, seed

PHONE = "172.16.42.1"


class InstallError(Exception):
    pass


def find_tool(name):
    exe = name + (".exe" if os.name == "nt" else "")
    here = os.path.dirname(os.path.abspath(sys.argv[0]))
    for d in (here, os.path.join(here, "platform-tools"), r"C:\Android\platform-tools"):
        p = os.path.join(d, exe)
        if os.path.isfile(p):
            return p
    return shutil.which(name)


# --- release archive ---------------------------------------------------------

class Bundle:
    def __init__(self, path):
        try:
            self.path, self.zip = path, zipfile.ZipFile(path)
            self.manifest = json.loads(self.zip.read("manifest.json"))
        except (OSError, KeyError, ValueError, zipfile.BadZipFile) as e:
            raise InstallError(f"{path} is not a release archive: {e}") from None
        if self.manifest.get("format") != 1:
            raise InstallError("this release needs a newer installer")
        if self.manifest.get("device") != device.PRODUCT:
            raise InstallError(f"This release is not for the {device.MODEL} ({device.PRODUCT}).")
        self.version, self.requires = self.manifest["version"], self.manifest.get("requires")

    def extract(self, name, dest, progress=None):
        """Copies a file out of the archive; raises if its checksum is wrong."""
        want, h, done = self.manifest["files"][name], hashlib.sha256(), 0
        with self.zip.open(name) as i, open(dest, "wb") as o:
            while b := i.read(1 << 20):
                h.update(b)
                o.write(b)
                done += len(b)
                if progress:
                    progress(done / want["size"])
        if done != want["size"] or h.hexdigest() != want["sha256"]:
            os.unlink(dest)
            raise InstallError(f"{name} in the release archive is damaged. Download or build it again.")
        return dest


def find_bundle(folder=None):
    """The newest release archive next to the installer or in ./release"""
    here = folder or os.path.dirname(os.path.abspath(sys.argv[0]))
    hits = []
    for d in dict.fromkeys((here, os.path.join(here, "release"), os.getcwd(), os.path.join(os.getcwd(), "release"))):
        if os.path.isdir(d):
            hits += [os.path.join(d, f) for f in os.listdir(d) if re.fullmatch(r"phonectl-server-[\w.+-]+\.zip", f)]
    return max(hits, key=lambda p: [int(x) for x in re.findall(r"\d+", os.path.basename(p))], default=None)


def put_seed(simg, area):
    """Writes the settings into the first chunk of the disk image."""
    if len(area) != seed.AREA:
        raise InstallError("internal error: settings have the wrong size")
    with open(simg, "r+b") as f:
        magic, _, _, fh, ch, block = struct.unpack("<IHHHHI", f.read(16))
        f.seek(fh)
        kind, _, blocks, total = struct.unpack("<HHII", f.read(12))
        if magic != 0xED26FF3A or (fh, ch, block) != (28, 12, 4096) or kind != 0xCAC1 \
                or blocks * block != seed.AREA or total != seed.AREA + 12:
            raise InstallError("the disk image has an unexpected layout")
        f.write(area)


# --- fastboot ----------------------------------------------------------------

class Fastboot:
    def __init__(self, exe=None):
        self.exe = exe or find_tool("fastboot")
        self.serial = None
        if not self.exe:
            raise InstallError("fastboot was not found. Ubuntu/Debian: sudo apt install fastboot. Other systems: put "
                               "Google's platform-tools next to the installer.")

    def _run(self, *args, timeout=60):
        cmd = [self.exe] + (["-s", self.serial] if self.serial else []) + list(args)
        try:
            r = subprocess.run(cmd, capture_output=True, text=True, errors="replace", timeout=timeout, check=False,
                               stdin=subprocess.DEVNULL)
        except subprocess.TimeoutExpired:
            raise InstallError(f"fastboot {args[0]}: no answer from the phone") from None
        return r.returncode, (r.stdout + r.stderr).strip()

    def devices(self):
        """Serial numbers in fastboot mode. Raises on missing permissions."""
        self.serial, keep = None, self.serial
        code, out = self._run("devices", timeout=15)
        self.serial = keep
        if "no permissions" in out:
            raise InstallError("The phone is connected but this user may not access it. Ubuntu/Debian: sudo apt install "
                               "android-sdk-platform-tools-common, then plug the cable in again.")
        return [x.split()[0] for x in out.splitlines() if re.search(r"\sfastboot$", x.strip())]

    def connect(self):
        d = self.devices()
        if not d:
            raise InstallError("No phone in FASTBOOT mode found.")
        if len(d) > 1:
            raise InstallError("More than one device in fastboot mode. Disconnect the others.")
        self.serial = d[0]

    def var(self, name):
        code, out = self._run("getvar", name, timeout=20)
        m = re.search(rf"^{re.escape(name)}:[ \t]*(.*)$", out, re.M)
        return m[1].strip() if m and code == 0 else None

    def do(self, *args, timeout=60):
        code, out = self._run(*args, timeout=timeout)
        if code:
            last = [x for x in out.splitlines() if "FAILED" in x or "error" in x.lower()] or out.splitlines() or ["?"]
            raise InstallError(f"fastboot {' '.join(os.path.basename(a) for a in args)}: {last[-1]}")
        return out


def check_device(fb, requires):
    """Refuses everything that is not the unlocked target phone with the expected
    partitions. Returns a list of (name, value) for display."""
    if requires != device.REQUIRES:
        raise InstallError("The release and installer disagree on device requirements. Use the matching installer.")
    facts = []
    product = fb.var("product")
    facts.append(("Device", product))
    if product != device.PRODUCT or product not in requires["product"]:
        raise InstallError(f"This is '{product}', not a {device.MODEL} ({device.PRODUCT}). Nothing was changed.")
    if fb.var("is-userspace") == "yes":
        raise InstallError("The phone is in fastbootd. Choose 'Reboot to bootloader' on its screen.")
    unlocked = fb.var("unlocked")
    facts.append(("Bootloader", "unlocked" if unlocked == "yes" else f"locked ({unlocked})"))
    if unlocked != "yes":
        raise InstallError("The bootloader is locked. Follow the manufacturer's unlocking instructions first.")
    slot = (fb.var("current-slot") or "").strip("_")
    facts.append(("Boot slot", slot))
    if slot not in ("a", "b") or fb.var("slot-count") != "2":
        raise InstallError("The phone does not report the expected A/B layout.")
    for name, want in requires["partitions"].items():
        got = size_of(fb, name)
        if not got or got != want:
            raise InstallError(f"Partition {name} has {got} bytes instead of {want}. This partition layout is not "
                               "supported. Nothing was changed.")
    data = size_of(fb, "userdata")
    facts.append(("Storage", f"{(data or 0) >> 30} GiB for the server"))
    if not data or data < requires["min_userdata"]:
        raise InstallError(f"Partition userdata has an unexpected size ({data}).")
    volt = fb.var("battery-voltage")
    if volt and volt.isdigit():
        mv = int(volt) // (1000 if len(volt) > 5 else 1)
        facts.append(("Battery", f"{mv / 1000:.2f} V"))
        if mv < 3600:
            raise InstallError(f"The battery is too empty ({mv} mV). Charge the phone first.")
    return facts, slot


def size_of(fb, name):
    v = fb.var("partition-size:" + name)
    try:
        return int(v, 16)
    except (TypeError, ValueError):
        return None


def wait_for(what, func, seconds, log, interval=2):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        try:
            r = func()
        except (OSError, InstallError):
            r = None
        if r:
            return r
        time.sleep(interval)
    raise InstallError(f"Waited {seconds} s for {what}.")


def http(path, timeout=4):
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(f"http://{PHONE}{path}", timeout=timeout) as r:
        return r.read().decode("utf-8", "replace")


def rescue_to_fastboot():
    """A phone that shows RESCUE SYSTEM or HARDWARE CHECK restarts into fastboot on request."""
    try:
        return http("/cgi-bin/fastboot", timeout=2).strip() == "ok"
    except (OSError, ValueError):
        return False


def validate_hardware(fb, bundle, tmp, log):
    """Starts a test system from memory. Nothing is written to the phone."""
    img = bundle.extract("validate.img", os.path.join(tmp, "validate.img"))
    log("starting the hardware check from memory (nothing is written)")
    fb.do("boot", img, timeout=120)
    log("waiting for the phone's report over the cable")

    def fetch():
        t = http("/report.txt")
        return t if t.startswith("PHONECTL-VALIDATION") and "\nEND" in t else None
    report = wait_for("the hardware report. The test system did not start or the USB network did not come up. "
                      "Hold Volume down and Power until FASTBOOT shows to go back", fetch, 90, log)
    rescue_to_fastboot()
    lines = report.splitlines()[1:]
    wait_for("the phone to return to fastboot. Hold Volume down and Power until FASTBOOT shows, then try again", lambda: fb.serial in fb.devices(), 60, log)
    failed = [x[5:] for x in lines if x.startswith("FAIL")]
    return lines[:-1], failed


def install_usb(fb, bundle, settings, tmp, log, progress=lambda x: None):
    """Replaces the system on the phone. The caller has asked for confirmation."""
    settings = seed.check(settings)
    _, slot = check_device(fb, bundle.requires)
    log(f"checking release {bundle.version}")
    files = {}
    names = ("boot.img", "vbmeta.img", "userdata.simg")
    for i, n in enumerate(names):       # everything is verified before the first write
        files[n] = bundle.extract(n, os.path.join(tmp, n), lambda x, i=i: progress((i + x) / 3 * 0.2))
    with open(files["boot.img"], "rb") as f:
        if not bootimg.parse(f.read())["ok"]:
            raise InstallError("boot.img is damaged")
    put_seed(files["userdata.simg"], seed.pack_seed(settings))
    steps = [(f"vbmeta_{s}", files["vbmeta.img"]) for s in "ab"]
    # The system first: without it the new boot image has nothing to start
    steps += [("userdata", files["userdata.simg"]), ("boot_" + ("b" if slot == "a" else "a"), files["boot.img"]),
              ("boot_" + slot, files["boot.img"])]
    # userdata has a minimum size; every other target must have passed an exact size check.
    checked = set(bundle.requires["partitions"]) | {"userdata"}
    if {part for part, _ in steps} != checked or len(steps) != len(checked):
        raise InstallError("The flash steps do not match the checked partition layout. Nothing was changed.")
    for i, (part, path) in enumerate(steps):
        log(f"writing {part}")
        progress(0.2 + 0.75 * (i / len(steps)))
        fb.do("flash", part, path, timeout=1800)
    fb.do("set_active", slot)           # same slot; resets its try counter
    log("restarting the phone")
    fb.do("reboot")
    progress(1)


# --- SSH ---------------------------------------------------------------------

# ssh takes a password only from a terminal or from a program of this kind.
# The password itself stays in the environment and never reaches the disk.
ASKPASS = r"""import getpass, os, sys
prompt = " ".join(sys.argv[1:])
if "password" in prompt.lower():
    sys.stdout.buffer.write(os.environ["PHONECTL_PASSWORD"].encode() + b"\n")
elif os.environ.get("PHONECTL_TERMINAL"):
    print(getpass.getpass(prompt))
else:
    sys.exit(1)
"""


@contextmanager
def ssh_login(password, terminal=False):
    """Environment for ssh: SSH keys are tried first, then the password."""
    if not password:
        yield None
        return
    with workdir() as tmp:
        script = os.path.join(tmp, "askpass.py")
        ask = os.path.join(tmp, "askpass.cmd" if os.name == "nt" else "askpass")
        with open(script, "w") as f:
            f.write(ASKPASS)
        with open(ask, "w") as f:
            f.write(f'@"{sys.executable}" "{script}" %*\n' if os.name == "nt"
                    else f"#!/bin/sh\nexec '{sys.executable}' '{script}' \"$@\"\n")
        os.chmod(ask, 0o700)
        yield {**os.environ, "SSH_ASKPASS": ask.replace("\\", "/"), "SSH_ASKPASS_REQUIRE": "force",
               "DISPLAY": os.environ.get("DISPLAY") or "none", "PHONECTL_PASSWORD": password,
               **({"PHONECTL_TERMINAL": "1"} if terminal else {})}


def ssh_command(host, user, password=False):
    if not re.fullmatch(r"[A-Za-z0-9.:_-]+", host) or not re.fullmatch(r"[a-z_][a-z0-9_-]*", user) or host[0] == "-":
        raise InstallError("invalid host or user name")
    exe = shutil.which("ssh")
    if not exe:
        raise InstallError("The program ssh was not found.")
    return [exe, "-o", "ConnectTimeout=10", "-o", "ServerAliveInterval=15", "-o", "StrictHostKeyChecking=accept-new",
            "-o", "NumberOfPasswordPrompts=1" if password else "BatchMode=yes", f"{user}@{host}"]


def needs_password(host, user):
    """For the login, for sudo or for both."""
    cmd = [*ssh_command(host, user), "sudo -k -n true"]
    return subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, check=False).returncode != 0


def reinstall_ssh(host, user, password, bundle, settings, log, progress=lambda x: None, terminal=False):
    """Uploads the release and starts it next to the running system."""
    with ssh_login(password, terminal) as env:
        return _reinstall_ssh(host, user, password, bundle, settings, log, progress, env)


def upload_command(size):
    """Runs on the phone, which also has to clean up when the connection is lost:
    only a complete upload gets its final name."""
    return ("umask 077; mkdir -p .cache/phonectl && cd .cache/phonectl && rm -f release.zip upload.* && "
            f'f=upload.$$ && cat > $f; [ "$(stat -c %s $f)" = {size} ] && mv $f release.zip || {{ rm -f $f; exit 1; }}')


def _reinstall_ssh(host, user, password, bundle, settings, log, progress, env):
    ssh = ssh_command(host, user, bool(password))

    def remote(cmd, data=None, stdin=None):
        r = subprocess.run([*ssh, cmd], input=data, stdin=stdin, capture_output=True, check=False, env=env)
        text = (r.stdout + r.stderr).decode("utf-8", "replace").strip()
        if r.returncode:
            raise InstallError(f"{host}: {text.splitlines()[-1] if text else 'connection failed'}")
        return text
    log(f"connecting to {user}@{host}")
    if device.COMPATIBLE not in remote("tr '\\0' '\\n' </proc/device-tree/compatible").splitlines():
        raise InstallError(f"This computer is not a {device.MODEL}.")
    if not re.search(r"^phonectl ?\d|^\d", remote("phonectl --version")):
        raise InstallError("The phone does not run this server system. Install it over USB.")
    pw = (password or "").encode() + b"\n"
    remote("sudo -k; sudo -S -p '' true", pw)
    size = os.path.getsize(bundle.path)
    h = hashlib.sha256()
    log(f"uploading {size >> 20} MiB")
    p = subprocess.Popen([*ssh, upload_command(size)], stdin=subprocess.PIPE, stderr=subprocess.PIPE, env=env)
    done = 0
    try:
        with open(bundle.path, "rb") as f:
            while b := f.read(1 << 20):
                h.update(b)
                p.stdin.write(b)
                done += len(b)
                progress(done / size * 0.8)
        p.stdin.close()
    except OSError:
        pass
    if p.wait():
        raise InstallError("upload failed: " + (p.stderr.read().decode("utf-8", "replace").strip() or "connection lost"))
    if remote("sha256sum < .cache/phonectl/release.zip").split()[0] != h.hexdigest():
        raise InstallError("the upload arrived damaged")
    opt = ""
    if settings is not None:
        remote("umask 077; cat > .cache/phonectl/settings.json", json.dumps(seed.check(settings)).encode())
        opt = " --settings .cache/phonectl/settings.json"
    log("installing next to the running system (a few minutes)")
    try:
        out = remote("sudo -S -p '' phonectl reinstall .cache/phonectl/release.zip" + opt, pw)
    finally:
        remote("rm -f .cache/phonectl/release.zip .cache/phonectl/settings.json")
    for line in out.splitlines():
        log("phone: " + line)
    progress(0.95)
    boot = remote("cat /proc/sys/kernel/random/boot_id")
    log("restarting the phone")
    try:
        remote("sudo -S -p '' systemctl reboot", pw)
    except InstallError:
        pass                    # the connection ends with the restart
    progress(1)
    return boot


def reachable(host, port=22, timeout=3):
    """True when SSH answers; an open port alone says little."""
    try:
        with socket.create_connection((host, port), timeout=timeout) as c:
            return c.recv(4) == b"SSH-"
    except OSError:
        return False


# --- SSH keys ----------------------------------------------------------------

def local_keys():
    d = os.path.expanduser("~/.ssh")
    out = []
    if os.path.isdir(d):
        for f in sorted(os.listdir(d)):
            if f.endswith(".pub"):
                try:
                    with open(os.path.join(d, f), encoding="utf-8") as h:
                        k = " ".join(h.read().split())
                except (OSError, UnicodeDecodeError):
                    continue
                if k.split(" ")[0] in seed.KEY_TYPES:
                    out.append(k)
    return out


def create_key():
    path = os.path.expanduser("~/.ssh/id_ed25519")
    if os.path.exists(path):
        raise InstallError(f"{path} exists already")
    exe = shutil.which("ssh-keygen")
    if not exe:
        raise InstallError("The program ssh-keygen was not found.")
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    subprocess.run([exe, "-q", "-t", "ed25519", "-N", "", "-f", path], check=True)
    with open(path + ".pub", encoding="utf-8") as f:
        return " ".join(f.read().split())


def workdir():
    return tempfile.TemporaryDirectory(prefix="phonectl-installer-")
