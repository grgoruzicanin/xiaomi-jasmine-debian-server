"""Off mode while the cable is connected.

After a deliberate shutdown the phone's bootloader starts the kernel again as
soon as external power appears (there is no other way to charge). In that case
the generator boots phonectl-standby.target instead of the server: no network, no
logins, display off, two cores, only battery care. The power button continues
with the normal start.
"""
import os
import signal
import subprocess
import sys
import time

from . import hw, power, state
from .config import Config

FILE = "standby.json"


def log(msg):
    print(msg, flush=True)


def cores(online):
    """Off: all but two slow ones. On: all, because the order is a different one by
    then: the kernel does not tell the speed of cores that are off. Errors do not
    matter here."""
    found = hw.cores_by_speed()
    for p in found if online else found[:-1]:
        try:
            hw.write(p, 1 if online else 0)
        except OSError:
            pass


def leave():
    cores(True)
    state.drop(state.VAR, state.REASON)
    state.drop(state.RUN, FILE)
    log("starting the server")
    subprocess.run(["systemctl", "--no-block", "isolate", "multi-user.target"], check=False)
    # started by its device, not by the target, so nothing else brings it back
    subprocess.run(["systemctl", "--no-block", "start", "bluetooth.target"], check=False)


def wanted():
    """Why the server should stay off, or an empty string."""
    reason = state.get(state.VAR, state.REASON).get("reason")
    if reason in ("overheat", "battery-empty"):
        return reason
    if reason == "user" and Config()["power.standby_after_poweroff"]:
        return reason
    return ""


def ready(why, b, cfg):
    """The reason for a protective shutdown is gone."""
    if why == "overheat":
        return power.cool_enough(hw.temperatures(), cfg["thermal.restart_below"])
    return why == "battery-empty" and power.charged_enough(b, cfg)


def main():
    if "--leave" in sys.argv:
        leave()
        return 0
    if "--remember" in sys.argv:            # phonectl-poweroff.service
        state.put(state.VAR, state.REASON, {"reason": "user"}, sync=True)
        return 0
    if "--wanted" in sys.argv:              # systemd generator, after a start by external power
        print(wanted())
        return 0
    why = state.get(state.RUN, FILE).get("reason")
    cfg = Config()
    log(f"off mode ({why})")
    cores(False)
    signal.pthread_sigmask(signal.SIG_BLOCK, {signal.SIGTERM})
    unplugged = None
    while True:
        b = hw.battery()
        now = time.monotonic()
        if b["external"] is False:
            unplugged = unplugged or now
            if now - unplugged > 10:
                log("cable removed, switching off")
                subprocess.run(["systemctl", "--no-block", "poweroff"], check=False)
                return 0
        elif b["external"]:
            unplugged = None
        if b["external"] and ready(why, b, cfg):
            leave()
            return 0
        if signal.sigtimedwait({signal.SIGTERM}, 15 if unplugged is None else 2):
            return 0


if __name__ == "__main__":
    sys.exit(main())
