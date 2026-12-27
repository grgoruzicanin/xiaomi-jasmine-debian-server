"""Recover a stalled USB gadget or empty powered dock on attachment."""
import time
from contextlib import ExitStack

from . import hw

UDC = "a800000.usb"
BIND = "/sys/kernel/config/usb_gadget/phonectl/UDC"
STATE = f"/sys/class/udc/{UDC}/state"
ROLE = f"/sys/class/usb_role/{UDC}-role-switch/role"
POWER = f"/sys/bus/platform/devices/{UDC}/power/"
DELAY = POWER + "autosuspend_delay_ms"
CONTROL = POWER + "control"
PORT = "/sys/class/typec/port0/"
BUSES = f"/sys/bus/platform/devices/{UDC}/xhci-hcd.*/usb*"


def connected():
    return (hw.read(PORT + "orientation") in ("normal", "reverse")
            and hw.read_int(hw.USB + "online") == 1)


def powered_host():
    # Type-C tracks the partner even while we temporarily release xHCI.
    return (connected() and "[host]" in hw.read(PORT + "data_role", "")
            and "[sink]" in hw.read(PORT + "power_role", ""))


def empty_host():
    if hw.read(ROLE) != "host" or not powered_host():
        return False
    # Check every root port, including devices still being addressed. Never
    # cycle the controller just because a particular peripheral is missing.
    buses = hw.paths(BUSES)
    if not buses:
        return False
    for bus in buses:
        ports = hw.paths(bus + "/*-0:1.0/usb*-port*/state")
        if not ports or any(hw.read(p) != "not attached" for p in ports):
            return False
        if hw.paths(bus + "/*-[1-9]*"):
            return False
    return True


def rebind():
    if hw.read(BIND) == "" and hw.read(ROLE) == "device":
        hw.write(BIND, UDC)


def suspend_cycle(delay, control):
    # Runtime suspend/resume reinitializes the PHY without removing the
    # Type-C role switch. Restore power policy before restoring the role.
    with ExitStack() as restore:
        hw.write(DELAY, 0)
        restore.callback(hw.write, DELAY, delay)
        hw.write(CONTROL, "auto")
        restore.callback(hw.write, CONTROL, control)
        for _ in range(25):
            if hw.read(POWER + "runtime_status") == "suspended":
                break
            time.sleep(0.02)


def recover_host(delay, control):
    # Give slow hubs time to enumerate and check again just before the switch.
    time.sleep(2)
    if not empty_host():
        return
    # Host-mode runtime suspend alone does not reinitialize the USB2 PHY.
    # "none" releases xHCI and defaults to an unbound peripheral on this board.
    hw.write(ROLE, "none")
    try:
        time.sleep(1)
        if (powered_host() and hw.read(ROLE) == "device"
                and hw.read(f"/sys/class/udc/{UDC}/function") == ""):
            suspend_cycle(delay, control)
    finally:
        if powered_host():
            hw.write(ROLE, "host")


def recover():
    # Wait for the initial PD data-role swap even when no gadget is bound.
    time.sleep(1)
    delay = hw.read_int(DELAY)
    control = hw.read(CONTROL)
    if delay is None or control not in ("on", "auto"):
        return
    if empty_host():
        recover_host(delay, control)
    elif (hw.read(BIND) == UDC and hw.read(STATE) == "not attached"
          and hw.read(ROLE) == "device" and connected()
          and "[device]" in hw.read(PORT + "data_role", "")):
        hw.write(BIND, "\n")
        try:
            suspend_cycle(delay, control)
        finally:
            rebind()


if __name__ == "__main__":
    recover()
