"""Installer for the phone home server.

  python3 phonectl-installer.pyz                 opens the installer in the browser
  python3 phonectl-installer.pyz usb  --settings my.json [--skip-check] [--yes]
  python3 phonectl-installer.pyz ssh  user@host [--settings my.json] [--yes]
  python3 phonectl-installer.pyz check           hardware check only, writes nothing
  python3 phonectl-installer.pyz example         prints a settings file to start from
"""
import argparse
import getpass
import html
import http.server
import json
import os
import pkgutil
import secrets
import sys
import threading
import urllib.parse
import webbrowser

import core
import passwd
from phonectl import VERSION, device, seed

EXAMPLE = {
    "hostname": "home-server", "timezone": "Europe/Berlin",
    "user": {"name": "admin", "password": "change me", "sudo_without_password": False},
    "ssh": {"authorized_keys": ["ssh-ed25519 AAAA... me@computer"], "password_login": False},
    "wifi": {"ssid": "My network", "password": "secret password", "country": "DE", "hidden": False},
    "address": None, "cellular": None,
    "settings": {"battery.charge_start": 40, "battery.charge_stop": 55, "battery.charge_current_ma": 500,
                 "power.shutdown_delay": 300},
}


def prepare(s):
    """Form or file input to checked settings; the plain password ends here."""
    s = json.loads(json.dumps(s))
    u = s.get("user") or {}
    pw = u.pop("password", "")
    if pw:
        if len(pw) < 6:
            raise seed.SeedError("Password: at least 6 characters")
        u["password_hash"] = passwd.sha512_crypt(pw)
    s["settings"] = dict(s.get("settings") or {})
    return seed.check(check_settings(s))


def check_settings(s):
    """Device settings get the same check as on the phone."""
    from phonectl import config
    st = s["settings"]
    values = dict({k: v[0] for k, v in config.SPEC.items()})
    for k, v in st.items():
        try:
            values[k] = config.parse(k, config.show(v) if isinstance(v, bool) else v)
        except ValueError as e:
            raise seed.SeedError(str(e)) from None
    if values["battery.charge_start"] + 2 > values["battery.charge_stop"]:
        raise seed.SeedError("Battery: 'stop charging' must be at least 2 above 'start charging'")
    if values["power.emergency_level"] >= values["battery.charge_start"]:
        raise seed.SeedError("Battery: 'start charging' must be above the emergency level "
                             f"({values['power.emergency_level']} %)")
    return s


class Job:
    """One long operation at a time, watched by the page."""

    def __init__(self):
        self.lock = threading.Lock()
        self.clear()

    def clear(self):
        self.log, self.progress, self.done, self.failed, self.result = [], 0, False, None, None

    def start(self, func):
        if not self.lock.acquire(blocking=False):
            raise core.InstallError("Another operation is still running.")
        self.clear()

        def work():
            try:
                self.result = func(self.log.append, lambda x: setattr(self, "progress", x))
                self.done = True
            except Exception as e:      # shown to the user, whatever it is
                self.failed = str(e) or type(e).__name__
            finally:
                self.lock.release()
        threading.Thread(target=work, daemon=True).start()

    def state(self):
        return {"log": self.log, "progress": self.progress, "done": self.done, "failed": self.failed,
                "result": self.result}


class App:
    def __init__(self, bundle_path):
        self.job, self.fb, self.bundle, self.problem = Job(), None, None, None
        try:
            if not bundle_path:
                raise core.InstallError("No release archive (phonectl-server-….zip) next to the installer.")
            self.bundle = core.Bundle(bundle_path)
        except core.InstallError as e:
            self.problem = str(e)

    def need_bundle(self):
        if not self.bundle:
            raise core.InstallError(self.problem)
        return self.bundle

    def handle(self, path, query, body):
        if path == "info":
            r = f"Release {self.bundle.version}" if self.bundle else "No release archive"
            return {"release": f"{r} · installer {VERSION}", "keys": core.local_keys(), "problem": self.problem}
        if path == "check":
            return {"ok": prepare(body)}
        if path == "newkey":
            return {"key": core.create_key()}
        if path == "job":
            return self.job.state()
        if path == "online":
            return {"online": core.reachable(query.get("host", [""])[0], timeout=2)}
        if path == "phone":
            b = self.need_bundle()
            fb = core.Fastboot()
            if not fb.devices():
                if core.rescue_to_fastboot():
                    return {"message": "The phone restarts into fastboot…"}
                return {"message": "Waiting for the phone…"}
            fb.connect()
            facts, _ = core.check_device(fb, b.requires)
            self.fb = fb
            return {"facts": facts}
        if path == "validate":
            def run(log, progress):
                progress(0)
                with core.workdir() as tmp:
                    lines, failed = core.validate_hardware(self.fb, self.need_bundle(), tmp, log)
                return {"lines": lines, "failed": failed}
            self.job.start(run)
            return {}
        if path == "install":
            s = seed.check(body["settings"])

            def run(log, progress):
                with core.workdir() as tmp:
                    core.install_usb(self.fb, self.need_bundle(), s, tmp, log, progress)
            self.job.start(run)
            return {}
        if path == "reinstall":
            s = body["settings"] and seed.check(body["settings"])
            self.job.start(lambda log, progress: core.reinstall_ssh(
                body["host"], body["user"], body.get("sudo_password"), self.need_bundle(), s, log, progress))
            return {}
        raise core.InstallError("unknown request")


def serve(app, port=0, browser=True):
    token = secrets.token_urlsafe(24)
    page = pkgutil.get_data("__main__", "ui.html") or b""
    page = page.replace(b"{{model}}", html.escape(device.MODEL).encode())

    class Handler(http.server.BaseHTTPRequestHandler):
        def reply(self, code, data, kind="application/json"):
            self.send_response(code)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Security-Policy", "default-src 'none'; style-src 'unsafe-inline'; "
                             "script-src 'unsafe-inline'; connect-src 'self'; form-action 'none'; "
                             "frame-ancestors 'none'; base-uri 'none'")
            self.end_headers()
            self.wfile.write(data)

        def api(self, body):
            u = urllib.parse.urlsplit(self.path)
            # The host check stops other web pages from reaching us by DNS tricks
            if self.headers.get("Host") != f"127.0.0.1:{self.server.server_port}" \
                    or not secrets.compare_digest(self.headers.get("X-Token", ""), token):
                return self.reply(403, b'{"error":"Open the address that the installer printed."}')
            try:
                r = app.handle(u.path[5:], urllib.parse.parse_qs(u.query), body)
            except (core.InstallError, seed.SeedError, OSError, KeyError, ValueError) as e:
                r = {"error": str(e)}
            return self.reply(200, json.dumps(r).encode())

        def do_GET(self):
            if self.path.startswith("/api/"):
                return self.api(None)
            return self.reply(200, page, "text/html; charset=utf-8") if self.path == "/" else self.reply(404, b"{}")

        def do_POST(self):
            n = int(self.headers.get("Content-Length") or 0)
            if not self.path.startswith("/api/") or n > 200000:
                return self.reply(404, b"{}")
            try:
                body = json.loads(self.rfile.read(n) or b"{}")
            except ValueError:
                return self.reply(400, b'{"error":"bad request"}')
            return self.api(body)

        def log_message(self, *args):
            pass

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", port), Handler)
    url = f"http://127.0.0.1:{srv.server_port}/#{token}"
    print(f"Installer: {url}\nClose it with Ctrl+C.", flush=True)
    if browser:
        webbrowser.open(url)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print()


def confirm(text, yes, word="ERASE"):
    print(text)
    if not yes and input(f"Type {word} to continue: ") != word:
        raise core.InstallError("cancelled")


def load_settings(path):
    with open(path, encoding="utf-8") as f:
        return prepare(json.load(f))


def main():
    p = argparse.ArgumentParser(prog="phonectl-installer", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("mode", nargs="?", choices=("ui", "usb", "ssh", "check", "example"), default="ui")
    p.add_argument("target", nargs="?", help="user@host for ssh")
    p.add_argument("--bundle", help="release archive; default: the newest next to the installer")
    p.add_argument("--settings", help="JSON file, see 'example'")
    p.add_argument("--skip-check", action="store_true", help="install without the hardware check")
    p.add_argument("--yes", action="store_true", help="do not ask before erasing")
    p.add_argument("--port", type=int, default=0, help="port of the browser interface")
    p.add_argument("--no-browser", action="store_true")
    a = p.parse_args()
    if a.mode == "example":
        print(json.dumps(EXAMPLE, indent=2))
        return 0
    path = a.bundle or core.find_bundle()
    if a.mode == "ui":
        serve(App(path), a.port, not a.no_browser)
        return 0

    def progress(x, last=[-1]):
        if int(x * 20) > last[0]:
            last[0] = int(x * 20)
            print(f"  {int(x * 100)} %", flush=True)
    try:
        if not path:
            raise core.InstallError("no release archive found; use --bundle")
        bundle = core.Bundle(path)
        settings = load_settings(a.settings) if a.settings else None
        if a.mode == "ssh":
            user, at, host = (a.target or "").partition("@")
            if not at:
                raise core.InstallError("usage: ssh user@host")
            confirm("The new system replaces the current one if it works; otherwise the phone returns to it.", a.yes,
                    "ERASE" if settings and settings.get("erase_data") else "INSTALL")
            pw = os.environ.get("PHONECTL_SUDO_PASSWORD", "")
            if not pw and core.needs_password(host, user):
                if not sys.stdin.isatty():
                    raise core.InstallError("the phone needs a password: set PHONECTL_SUDO_PASSWORD")
                pw = getpass.getpass(f"Password of {user} on the phone: ")
            core.reinstall_ssh(host, user, pw, bundle, settings, print, progress, terminal=True)
            print("The phone restarts now. Afterwards 'sudo phonectl slots' shows which system is active.")
            return 0
        if a.mode == "usb" and settings is None:
            raise core.InstallError("--settings is required; see 'example'")
        fb = core.Fastboot()
        if not fb.devices() and core.rescue_to_fastboot():
            core.wait_for("the phone to start fastboot", fb.devices, 60, print)
        fb.connect()
        for k, v in core.check_device(fb, bundle.requires)[0]:
            print(f"{k}: {v}")
        with core.workdir() as tmp:
            if a.mode == "check" or not a.skip_check:
                lines, failed = core.validate_hardware(fb, bundle, tmp, print)
                print("\n".join(lines))
                if failed:
                    raise core.InstallError("the hardware check failed: " + "; ".join(failed))
            if a.mode == "usb":
                confirm("This erases everything on the phone.", a.yes)
                core.install_usb(fb, bundle, settings, tmp, print, progress)
                print(f"Installed. The first start takes about two minutes; then: ssh {settings['user']['name']}@"
                      f"{settings['hostname']}.local")
        return 0
    except (core.InstallError, seed.SeedError, OSError, ValueError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
