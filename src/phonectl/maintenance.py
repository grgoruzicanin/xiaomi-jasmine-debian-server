"""Emergency maintenance mode: network over the USB cable and instructions.

Starts when both volume buttons are held, with `phonectl maintenance`, or by
itself when the phone has had no network for a while after boot. It adds a way
in and never stops anything else.

With --close, as phonectl-usb-close.service: ends the USB network as soon as
nobody is logged in over it. Starting maintenance mode again stops that service.
"""
import signal
import subprocess
import sys
import time

from . import hw, state
from .config import Config
from .screen import ALERT, wake

ADDRESS = "172.16.42.1"
FILE, CLOSING = "maintenance.json", "usb-closing.json"
CLOSE = "phonectl-usb-close.service"


def log(msg):
    print(msg, flush=True)


def usbnet(what):
    return subprocess.run(["/usr/lib/phonectl/usb-net", what], capture_output=True, text=True, check=False)


def fingerprint():
    r = subprocess.run(["ssh-keygen", "-lf", "/etc/ssh/ssh_host_ed25519_key.pub"], capture_output=True, text=True,
                       check=False)
    w = r.stdout.split()
    return w[1] if len(w) > 1 else "not available"


def ensure_ssh():
    """This is the last way in, so do not rely on the normal start of SSH."""
    subprocess.run(["ssh-keygen", "-A"], check=False, stdout=subprocess.DEVNULL)
    r = subprocess.run(["systemctl", "start", "ssh.service"], capture_output=True, text=True, check=False)
    return None if r.returncode == 0 else "SSH does not start"


def main():
    cfg = Config()
    state.drop(state.RUN, CLOSING)
    r = usbnet("start")
    error = None if r.returncode == 0 else (r.stderr.strip().split("\n")[-1] or "USB network failed")
    ssh_error = ensure_ssh()        # without USB there may still be a network
    for e in (error, ssh_error):
        if e:
            log(e)
    limit = cfg["maintenance.timeout"]
    user = state.get(state.VAR, "seed.json").get("user", {}).get("name", "USER")
    state.put(state.RUN, FILE, {
        "user": user, "usb": None if error or ssh_error else ADDRESS, "fingerprint": fingerprint(),
        "error": error, "ssh": not ssh_error,
        "until": time.time() + limit if limit else None})
    wake(ALERT)
    log("maintenance mode on")
    try:
        signal.pthread_sigmask(signal.SIG_BLOCK, {signal.SIGTERM, signal.SIGINT})
        signal.sigtimedwait({signal.SIGTERM, signal.SIGINT}, limit or 10 ** 8)
    finally:
        state.drop(state.RUN, FILE)
        end_usb()
        wake(ALERT)
        log("maintenance mode off")
    return 0


def end_usb():
    if Config()["maintenance.usb_network"] == "always":
        return
    if session_over_usb():          # it would be cut off: another service waits for its end
        state.put(state.RUN, CLOSING, {"since": time.time()})
        subprocess.run(["systemctl", "--no-block", "start", CLOSE], check=False)
    else:
        usbnet("stop")


def close():
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))       # maintenance mode again, or a shutdown
    try:
        while session_over_usb():
            time.sleep(5)
        if Config()["maintenance.usb_network"] != "always":     # may have been changed meanwhile
            usbnet("stop")
        log("USB network off")
    finally:
        state.drop(state.RUN, CLOSING)
        wake(ALERT)
    return 0


def session_over_usb():
    r = subprocess.run(["ss", "-Htn", "state", "established", "src", ADDRESS], capture_output=True, text=True,
                       check=False)
    return bool(r.stdout.strip()) and hw.read("/sys/class/net/usb0/carrier") == "1"


if __name__ == "__main__":
    sys.exit(close() if "--close" in sys.argv else main())
