#!/usr/bin/env python3
"""docs/src/*.html (page bodies) -> docs/*.html with navigation. No network,
no scripts in the result. The settings table is generated from the code."""
import html
import os
import re
import sys

TOP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(TOP, "src"))
from phonectl import VERSION, config, device  # noqa: E402

PAGES = [("index", "Overview"), ("install", "Install"), ("operate", "Everyday use"), ("power", "Battery, power, heat"),
         ("reinstall", "Reinstall and update"), ("recovery", "Emergency recovery"),
         ("diagnostics", "Tests and reports"), ("build", "Build from source"), ("limits", "Known limits")]


def settings():
    """Table of all settings with the comments of the shipped file."""
    rows, sec = [], ""
    with open(os.path.join(TOP, "src/overlay/etc/phonectl/phonectl.conf"), encoding="utf-8") as f:
        for line in f:
            if m := re.match(r"\[(\w+)\]", line):
                sec = m[1]
            elif m := re.match(r"(\w+) = (\S+)\s*(?:#\s*(.*))?$", line):
                spec = config.SPEC[f"{sec}.{m[1]}"]
                rng = "yes, no" if isinstance(spec[0], bool) else ", ".join(spec[1]) if isinstance(spec[0], str) \
                    else f"{spec[1]:g} to {spec[2]:g}" + (f", {spec[3]}" if len(spec) > 3 else "")
                rows.append(f"<tr><td><code>{sec}.{m[1]}</code></td><td>{m[2]}</td><td>{rng}</td>"
                            f"<td>{html.escape(m[3] or '')}</td></tr>")
    return ('<div class="table"><table><tr><th>Setting</th><th>Default</th><th>Allowed</th><th>Meaning</th></tr>'
            + "\n".join(rows) + "</table></div>")


def main():
    model = html.escape(device.MODEL)
    src, out = os.path.join(TOP, "docs", "src"), os.path.join(TOP, "docs")
    bad = 0
    ids = {}
    bodies = {}
    for name, _ in PAGES:
        with open(os.path.join(src, name + ".html"), encoding="utf-8") as f:
            source = f.read()
            # Check the literal heading before substitution: never rebrand a GPT repair.
            if name == "recovery" and not source.startswith(
                    f"<h1>Emergency recovery: {model} ({html.escape(device.PRODUCT)})</h1>"):
                sys.exit("Review docs/src/recovery.html and recovery/ for this phone, then update the literal recovery heading.")
            bodies[name] = source.replace("{{settings}}", settings()).replace("{{version}}", VERSION)
            bodies[name] = bodies[name].replace("{{model}}", model).replace("{{product}}", html.escape(device.PRODUCT))
        ids[name] = set(re.findall(r'id="([^"]+)"', bodies[name]))
    for name, title in PAGES:
        for link in re.findall(r'href="([^"]+)"', bodies[name]):
            page, _, anchor = link.partition("#")
            if link.startswith(("http:", "https:")):
                continue
            page = page.removesuffix(".html") or name
            if page not in bodies or anchor and anchor not in ids[page]:
                print(f"{name}: broken link {link}", file=sys.stderr)
                bad = 1
        nav = "\n".join(f'<a href="{n}.html"{" aria-current=page" if n == name else ""}>{t}</a>' for n, t in PAGES)
        with open(os.path.join(out, name + ".html"), "w", encoding="utf-8", newline="\n") as f:
            f.write(f'<!doctype html>\n<html lang="en"><head><meta charset="utf-8">\n<meta name="viewport" '
                    f'content="width=device-width,initial-scale=1">\n<title>{title} · {model} Home Server</title>\n'
                    f'<link rel="stylesheet" href="style.css"></head>\n<body><nav><b>{model}<br>Home Server</b>\n{nav}'
                    f'</nav>\n<main>\n{bodies[name]}\n</main></body></html>\n')
    return bad


if __name__ == "__main__":
    sys.exit(main())
