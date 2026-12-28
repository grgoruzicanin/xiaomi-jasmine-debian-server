"""Decides after every boot whether this system works, and ends a trial."""
import os
import shutil
import subprocess
import sys
import time

from . import slots, state, update
from .config import Config

LOCK_WAIT = 1800      # an update in progress must not end a trial early
UNITS = ("phonectl-powerd.service", "ssh.service")


def log(msg):
    print(msg, flush=True)


def ssh_works():
    """A running SSH server does not notice settings that would stop its next start."""
    os.makedirs("/run/sshd", mode=0o755, exist_ok=True)     # sshd wants it even for a test
    return subprocess.run(["/usr/sbin/sshd", "-t"], check=False).returncode == 0


def problems(need_net):
    out = [u for u in UNITS if subprocess.run(["systemctl", "-q", "is-active", u], check=False).returncode]
    if not ssh_works():
        out.append("SSH cannot start")
    r = subprocess.run(["systemctl", "is-system-running"], capture_output=True, text=True, check=False).stdout.strip()
    if r not in ("running", "degraded"):
        out.append(f"system is {r}")
    if not state.get(state.VAR, "configured"):
        out.append("not configured")
    if need_net and not update.online():
        out.append("no network")
    return out


def erase_data():
    """Requested in the installer: only once the new system has proven itself."""
    e = state.get(state.VAR, "erase-data")
    if not e:
        return
    for base, keep in (("/srv", None), ("/home", e["user"]), (f"/home/{e['user']}", ".ssh")):
        for name in os.listdir(base):
            if name == keep:
                continue
            p = os.path.join(base, name)
            if os.path.isdir(p) and not os.path.islink(p):
                shutil.rmtree(p, ignore_errors=True)
            else:
                os.remove(p)
    state.drop(state.VAR, "erase-data")
    log("old data in /home and /srv erased")


def main():
    state.drop(state.VAR, state.REASON)     # the server is running: old reasons are settled
    with slots.opened(LOCK_WAIT) as s:
        st, run, root = s.load(), s.running_image(), s.running_root()
        trial = bool(st["trial"]) and run == st["trial_image"] and root == st["trial"]
        slot = s.cur
    state.put(state.RUN, "boot.json", {"slot": slot, "root": root, "image": run, "trial": trial})
    if not run:
        log("temporary boot, nothing to confirm")
        return 0
    need_net = trial and st["trial_net"] == "1"
    cfg = Config()
    start = good = time.monotonic()
    while True:                 # healthy for healthy_after seconds in a row
        now, bad = time.monotonic(), problems(need_net)
        if bad:
            good = now
            if now - start > cfg["boot.deadline"]:
                break
        elif now - good >= (cfg["boot.healthy_after"] if trial else 0):
            break
        time.sleep(3)
    if bad:
        log("not healthy: " + ", ".join(bad))
        if not trial:
            return 1            # an old, confirmed system is never replaced or restarted
        with slots.opened(LOCK_WAIT) as s:
            s.abandon()
        log("going back to the previous system")
        subprocess.run(["systemctl", "--no-block", "reboot"], check=False)
        return 1
    with slots.opened(LOCK_WAIT) as s:
        what = s.confirm()
        failed = s.load()["failed"]
    log(f"healthy{', update ' + what if what else ''}{', failed update: ' + failed if failed else ''}")
    state.put(state.RUN, "boot.json", {"slot": slot, "root": root, "image": run, "trial": False, "failed": failed})
    if root == (st["trial"] or st["active"]):
        erase_data()
    return 0


if __name__ == "__main__":
    sys.exit(main())
