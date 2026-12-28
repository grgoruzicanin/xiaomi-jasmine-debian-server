"""Applies the installer's settings when a new system starts for the first time."""
import base64
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import uuid

from . import config, hw, seed, state

DEVICE = "/dev/disk/by-partlabel/userdata"
SEED = "seed.json"              # in /var/lib/phonectl; kept for reinstallations, root only


def log(msg):
    print(msg, flush=True)


def write(root, path, data, mode=0o644):
    path = os.path.join(root, path.lstrip("/"))
    os.makedirs(os.path.dirname(path), exist_ok=True)
    fd = os.open(path + ".phonectl", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
    with os.fdopen(fd, "w", newline="\n") as f:
        f.write(data)
    os.chmod(path + ".phonectl", mode)
    os.replace(path + ".phonectl", path)


def run(*cmd, **kw):
    return subprocess.run(cmd, check=True, text=True, **kw)


def ini(v):
    """A value for a NetworkManager key file."""
    v = v.replace("\\", "\\\\")
    return "\\s" + v[1:] if v.startswith(" ") else v


def keyfile(sections):
    return "\n".join(f"[{name}]\n" + "".join(f"{k}={v}\n" for k, v in items.items() if v is not None)
                     for name, items in sections)


def con_id(name):
    return str(uuid.uuid5(uuid.NAMESPACE_DNS, name + ".phonectl-server"))


def ip_section(addr):
    if not addr:
        return {"method": "auto"}
    v4 = [x for x in addr["dns"] if ":" not in x]
    return {"method": "manual", "address1": f"{addr['ip']},{addr['gateway']}", "dns": ";".join(v4) + ";" if v4 else None}


def network_files(s):
    out = {}
    w = s["wifi"]
    if w:
        # SSIDs with special characters are written as a byte list
        ssid = w["ssid"]
        if not all(33 <= ord(c) < 127 and c not in ";\\" for c in ssid):
            ssid = ";".join(str(b) for b in ssid.encode()) + ";"
        sec = [("connection", {"id": "wifi", "uuid": con_id("wifi"), "type": "wifi", "autoconnect": "true",
                               "autoconnect-retries": 0}),
               ("wifi", {"mode": "infrastructure", "ssid": ssid, "hidden": "true" if w["hidden"] else None,
                         "powersave": 2, "cloned-mac-address": "preserve"})]
        if w["password"]:
            sec.append(("wifi-security", {"key-mgmt": "wpa-psk", "psk": ini(w["password"])}))
        sec += [("ipv4", ip_section(s["address"])), ("ipv6", {"method": "auto", "addr-gen-mode": "eui64"})]
        out["wifi"] = keyfile(sec)
    c = s["cellular"]
    if c:
        gsm = {"apn": ini(c["apn"]) or None, "username": ini(c["username"]) or None,
               "password": ini(c["password"]) or None, "pin": c["pin"] or None,
               "home-only": None if c["roaming"] else "true", "auto-config": None if c["apn"] else "true"}
        out["cellular"] = keyfile([
            ("connection", {"id": "cellular", "uuid": con_id("cellular"), "type": "gsm", "autoconnect": "true",
                            "autoconnect-retries": 0}),
            ("gsm", gsm), ("ipv4", {"method": "auto", "route-metric": 700}),
            ("ipv6", {"method": "auto", "route-metric": 700})])
    return out


def apply(s, root="/", commands=run):
    """Everything here can run again after an interruption."""
    s = seed.check(s)
    name, u = s["hostname"], s["user"]
    write(root, "etc/hostname", name + "\n")
    write(root, "etc/hosts", f"127.0.0.1 localhost\n127.0.1.1 {name}\n\n::1 localhost ip6-localhost ip6-loopback\n"
                             "ff02::1 ip6-allnodes\nff02::2 ip6-allrouters\n")
    zone = os.path.join(root, "usr/share/zoneinfo", s["timezone"])
    if os.path.isfile(zone):
        link = os.path.join(root, "etc/localtime")
        if os.path.lexists(link):
            os.remove(link)
        os.symlink("/usr/share/zoneinfo/" + s["timezone"], link)
        write(root, "etc/timezone", s["timezone"] + "\n")
    else:
        log(f"unknown time zone {s['timezone']}, using UTC")

    with open(os.path.join(root, "etc/passwd")) as f:
        exists = any(x.startswith(u["name"] + ":") for x in f)
    if not exists:
        commands("useradd", "--create-home", "--uid", "1000", "--user-group", "--shell", "/bin/bash", "--groups",
                 "adm,sudo,systemd-journal", u["name"])
    if u["password_hash"]:
        commands("chpasswd", "-e", input=f"{u['name']}:{u['password_hash']}\n")
    rule = os.path.join(root, "etc/sudoers.d/90-phonectl-user")
    if u["sudo_without_password"]:
        write(root, "etc/sudoers.d/90-phonectl-user", f"{u['name']} ALL=(ALL:ALL) NOPASSWD: ALL\n", 0o440)
    elif os.path.exists(rule):
        os.remove(rule)

    # /home survives a reinstallation, so keep keys that are already there
    ssh_dir = os.path.join(root, "home", u["name"], ".ssh")
    path = os.path.join(ssh_dir, "authorized_keys")
    old = []
    if os.path.exists(path):
        with open(path) as f:
            old = f.read().splitlines()
    keys = old + [k for k in s["ssh"]["authorized_keys"] if k not in old]
    write(root, os.path.relpath(path, root), "".join(k + "\n" for k in keys), 0o600)
    os.chmod(ssh_dir, 0o700)
    commands("chown", "-R", f"{u['name']}:{u['name']}", os.path.join(root, "home", u["name"], ".ssh"))
    commands("chown", f"{u['name']}:{u['name']}", os.path.join(root, "home", u["name"]))
    write(root, "etc/ssh/sshd_config.d/10-phonectl.conf",
          "# Written by the installer\n"
          f"PasswordAuthentication {'yes' if s['ssh']['password_login'] else 'no'}\n"
          "KbdInteractiveAuthentication no\nPermitRootLogin no\n")

    folder = "etc/NetworkManager/system-connections/"
    files = network_files(s)
    for n in ("wifi", "cellular"):
        path = os.path.join(root, folder, n + ".nmconnection")
        if n in files:
            write(root, folder + n + ".nmconnection", files[n], 0o600)
        elif os.path.exists(path):
            os.remove(path)
    if s["wifi"]:
        write(root, "etc/modprobe.d/phonectl-wifi-country.conf",
              f"options cfg80211 ieee80211_regdom={s['wifi']['country']}\n")
    if s["settings"]:
        try:
            config.save(s["settings"], os.path.join(root, "etc/phonectl/phonectl.conf"))
        except ValueError as e:     # never let a setting keep the server off the network
            log(f"settings ignored: {e}")


def password_hash(name):
    """The current one, also after 'passwd'; None without a usable password."""
    for line in (hw.read("/etc/shadow", "") or "").split("\n"):
        f = line.split(":")
        if f[0] == name and f[1].startswith("$"):
            return f[1]
    return None


def current_seed():
    """The settings of this system for a reinstallation that brings no new ones."""
    s = state.get(state.VAR, SEED)
    if not s:
        raise seed.SeedError("this system was installed without settings; give them in the installer")
    s["hostname"] = (hw.read("/etc/hostname") or s["hostname"]).split(".")[0]
    zone = os.path.realpath(hw.ROOT + "/etc/localtime").replace("\\", "/")
    if "/zoneinfo/" in zone:
        s["timezone"] = zone.split("/zoneinfo/", 1)[1]
    s["user"]["password_hash"] = password_hash(s["user"]["name"]) or s["user"]["password_hash"]
    s["settings"] = config.Config().changed()
    s["erase_data"] = False
    return seed.check(s)


def rescue_host_key(source="/etc/ssh/ssh_host_ed25519_key", spare="/var/lib/phonectl/rescue_host_key"):
    """The server's own host key in the format of dropbear. Both systems answer at
    the same address, and SSH refuses to connect when the key there changes."""
    quiet = {"stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL}
    try:
        with tempfile.TemporaryDirectory(dir="/run") as tmp:    # in memory, root only
            key = os.path.join(tmp, "key")
            run("dropbearconvert", "openssh", "dropbear", source, key, **quiet)
            with open(key, "rb") as f:
                return f.read()
    except (OSError, subprocess.CalledProcessError) as e:
        # Another key only causes a warning, no key would mean no rescue login
        log(f"rescue system gets its own host key: {e}")
    if not os.path.exists(spare):
        run("dropbearkey", "-t", "ed25519", "-f", spare, **quiet)
    with open(spare, "rb") as f:
        return f.read()


def fingerprint(key):
    """What SSH shows for an ED25519 host key in the format of dropbear, which is
    the key type, then the private and the public key, 32 bytes each."""
    kind, public = key[:15], b"\0\0\0\x20" + key[-32:]
    return "SHA256:" + base64.b64encode(hashlib.sha256(kind + public).digest()).decode().rstrip("=")


def rescue_record(name, password_login=False):
    """Login data for the rescue system. They live outside the file system so that
    rescue access works even when the file system is destroyed."""
    files = {"hostname": (hw.read("/etc/hostname", "home-server") + "\n").encode()}
    with open(f"/home/{name}/.ssh/authorized_keys", "rb") as f:
        files["authorized_keys"] = f.read()
    pw = password_hash(name) if password_login else None
    if pw:                      # the rescue system knows only root
        files["shadow"] = f"root:{pw}:1:0:99999:7:::\n".encode()
    files["host_key"] = rescue_host_key()
    files["fingerprint"] = (fingerprint(files["host_key"]) + "\n").encode()     # for the display
    return seed.pack(files)


def sync_rescue(device=DEVICE):
    s = state.get(state.VAR, SEED)
    if not s:
        return
    area = rescue_record(s["user"]["name"], s["ssh"]["password_login"])
    with open(device, "r+b", buffering=0) as f:
        if f.read(seed.AREA) != area:
            f.seek(0)
            f.write(area)
            os.fsync(f.fileno())
            log("rescue login updated")


def host_keys(folder="/etc/ssh"):
    """SSH does not start without them. Debian's sshd-keygen.service creates
    them only on what systemd calls a first boot, so do not depend on it."""
    if not os.path.exists(os.path.join(folder, "ssh_host_ed25519_key")):
        run("ssh-keygen", "-A", stdout=subprocess.DEVNULL)
        log("SSH host keys created")


def main():
    host_keys()
    if state.get(state.VAR, "configured"):
        sync_rescue()
        return 0
    s = state.get(state.VAR, SEED)
    if not s:
        with open(DEVICE, "rb") as f:
            files = seed.unpack(f.read(seed.AREA)) or {}
        if "seed.json" not in files:
            log("no settings found: use maintenance mode or install again")
            return 1
        s = json.loads(files["seed.json"])
        state.put(state.VAR, SEED, s)
    log(f"configuring {s['hostname']}")
    apply(s)
    subprocess.run(["btrfs", "filesystem", "resize", "max", "/"], check=False, stdout=subprocess.DEVNULL)
    # Whatever was on the phone before is given back to the flash memory
    subprocess.run(["fstrim", "/"], check=False, stdout=subprocess.DEVNULL)
    run("hostname", s["hostname"])
    state.put(state.VAR, "configured", {"by": "installer"})
    if s.get("erase_data"):
        state.put(state.VAR, "erase-data", {"user": s["user"]["name"]})
    os.sync()
    sync_rescue()               # also overwrites the seed, which holds the Wi-Fi password
    return 0


if __name__ == "__main__":
    sys.exit(main())
