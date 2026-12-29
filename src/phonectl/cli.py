"""phonectl: status and administration of the server's phone hardware."""
import argparse
import json
import os
import subprocess
import sys
import time

from . import VERSION, device


def fail(msg):
    sys.exit(f"phonectl: {msg}")


def cmd_status(a):
    from . import status

    cpu, net = status.CpuMeter(), status.NetMeter()
    cpu.percent()
    net.measure(status.networks())
    time.sleep(0.5)
    s = status.collect(cpu, net)
    if a.json:
        print(json.dumps(s, indent=2))
        return
    import shutil
    from . import config, state, tui

    # shutil also knows what to do when a terminal reports a width of 0
    width = min(60, shutil.get_terminal_size().columns if sys.stdout.isatty() else 60)
    lines = [x.rstrip() for x in tui.render(s, config.Config(), width)]
    text = "\n".join(lines)
    if not sys.stdout.isatty():
        import re
        text = re.sub("\033\\[[0-9;]*m", "", text)
        text = "\n".join(x.rstrip() for x in text.split("\n"))
    print(text.rstrip())
    st = state.get(state.RUN, "boot.json")
    print(f"\nSystem {st.get('root', '?')}, boot slot {st.get('slot', '?')}, image {st.get('image') or '?'}"
          + ("  (on trial)" if st.get("trial") else ""))


def cmd_config(a):
    from . import config

    cfg = config.Config()
    for k in config.SPEC:
        mark = "" if cfg[k] == config.SPEC[k][0] else f"   (default {config.show(config.SPEC[k][0])})"
        print(f"{k:<32}{config.show(cfg[k])}{mark}")
    for p in cfg.problems:
        print(f"problem: {p}", file=sys.stderr)
    return 1 if cfg.problems else 0


def cmd_set(a):
    from . import config

    values = {}
    if len(a.pairs) == 2 and "=" not in a.pairs[0]:
        a.pairs = ["=".join(a.pairs)]
    for p in a.pairs:
        k, eq, v = p.partition("=")
        if not eq:
            fail("usage: phonectl set NAME VALUE   or   phonectl set NAME=VALUE NAME=VALUE ...")
        values[k] = v
    for k, v in config.save(values).items():
        print(f"{k} = {config.show(v)}")
    reload()


def reload():
    subprocess.run(["systemctl", "reload-or-restart", "phonectl-powerd.service"], check=False)
    subprocess.run(["systemctl", "try-restart", "phonectl-panel.service"], check=False)


def cmd_slots(a):
    from . import slots

    with slots.opened() as s:
        st = s.load()
        for slot in "ab":
            at = s.table.attrs(slot)
            try:
                img = slots.bootimg.image_id(slots.bootimg.parse(s.read_image(slot))["cmdline"]) or "foreign image"
            except slots.SlotError as e:
                img = f"unusable ({e})"
            print(f"boot_{slot}{' (in use)' if slot == s.cur else '':<9} {img}\n"
                  f"    successful {at['successful']}  tries left {at['retry']}  unbootable {at['unbootable']}")
        print(f"system {st['active']} is active, {s.running_root()} is running")
        if st["trial"]:
            print(f"on trial: {st['trial_image']} with {st['trial']}, {st['tries']} tries left")
        if st["failed"]:
            print(f"last failed update: {st['failed']}")


def cmd_reinstall(a):
    from . import seed, update

    s = None
    if a.settings:
        with open(a.settings, encoding="utf-8") as f:
            s = seed.check(json.load(f))
    if not os.path.isfile(a.bundle):
        fail(f"{a.bundle} not found")
    update.install_system(a.bundle, s)
    if a.reboot:
        subprocess.run(["systemctl", "--no-block", "reboot"], check=True)
    else:
        print("start it with: sudo reboot")


def cmd_rollback(a):
    from . import slots

    with slots.opened() as s:
        root, image = s.go_back()
    print(f"going back to {image} with system {root}\ntakes effect with: sudo reboot")


def cmd_maintenance(a):
    subprocess.run(["systemctl", "start" if a.state == "on" else "stop", "phonectl-maintenance.service"], check=True)


def cmd_run_on_battery(a):
    from . import config, state, status

    if not status.counting_down():
        fail("no shutdown countdown is running")
    subprocess.run(status.RUN_ON_BATTERY, check=True)
    for _ in range(50):
        time.sleep(0.1)
        if not status.counting_down():
            break
    p = state.get(state.RUN, "power.json")
    if p.get("stopping"):
        fail("too late, the server is already shutting down")
    if status.counting_down():
        fail("the countdown is still running, see: journalctl -u phonectl-powerd")
    if p.get("battery", {}).get("external"):
        print("external power is back, the countdown has ended")
    else:
        print(f"running on battery, shuts down at {config.Config()['power.emergency_level']} %")


def cmd_fastboot(a):
    print("restarting into the bootloader (fastboot)")
    subprocess.run(["systemctl", "reboot", "--reboot-argument=bootloader"], check=True)


def cmd_boot_image(a):
    from . import update

    update.install_kernel(a.version)


def slot_errors():
    # Exception clauses are evaluated only on failure. Keep boot image and
    # partition tooling off the normal startup path of read-only commands.
    from . import slots
    return slots.SlotError, slots.gpt.GptError


def main():
    p = argparse.ArgumentParser(prog="phonectl", description=f"{device.MODEL} home server {VERSION}")
    p.add_argument("--version", action="version", version=VERSION)
    sub = p.add_subparsers(dest="cmd", metavar="COMMAND", required=True)

    def add(name, func, text, root=True):
        c = sub.add_parser(name, help=text, description=text)
        c.set_defaults(func=func, root=root)
        return c
    add("status", cmd_status, "battery, temperatures, system and network", False) \
        .add_argument("--json", action="store_true")
    add("config", cmd_config, "all settings and problems with them", False)
    add("set", cmd_set, "change settings, e.g. phonectl set battery.charge_stop 80").add_argument("pairs", nargs="+")
    add("reload", lambda a: reload(), "apply edits of /etc/phonectl/phonectl.conf")
    add("slots", cmd_slots, "boot slots and updates on trial")
    c = add("reinstall", cmd_reinstall, "install a release archive next to the running system")
    c.add_argument("bundle")
    c.add_argument("--settings", help="JSON file from the installer; default: keep the current settings")
    c.add_argument("--reboot", action="store_true", help="restart into it right away")
    add("rollback", cmd_rollback, "undo the last kernel update or reinstallation")
    add("maintenance", cmd_maintenance, "USB network and instructions on the display") \
        .add_argument("state", choices=("on", "off"))
    add("run-on-battery", cmd_run_on_battery, "cancel the shutdown countdown until external power returns")
    add("fastboot", cmd_fastboot, "restart into the bootloader for a USB installation")
    add("boot-image", cmd_boot_image, "(used by update-initramfs) install a kernel on trial").add_argument("version")
    a = p.parse_args()
    if a.root and os.geteuid():
        fail(f"'{a.cmd}' needs root: sudo phonectl {a.cmd} ...")
    try:
        return a.func(a)
    except (ValueError, OSError, KeyError) as e:
        fail(e)
    except subprocess.CalledProcessError as e:
        fail(f"{' '.join(map(str, e.cmd))} failed ({e.returncode})")
    except slot_errors() as e:
        fail(e)


if __name__ == "__main__":
    sys.exit(main())
