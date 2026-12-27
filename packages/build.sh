#!/bin/bash
# Builds phonectl-server_*.deb
# usage: packages/build.sh WORKDIR
set -euo pipefail
top=$(cd "$(dirname "$0")/.." && pwd)
work=$(mkdir -p "$1" && cd "$1" && pwd)
. "$top/versions.env"
SOURCE_DATE_EPOCH=$(date -u -d "${UBUNTU_SNAPSHOT:0:8}" +%s)
export SOURCE_DATE_EPOCH
version=$(sed -n 's/^VERSION = "\(.*\)"/\1/p' "$top/src/phonectl/__init__.py")
out=${work:?}/debs
mkdir -p "$out"

# Every package tree is assembled in a fresh temporary directory
tmp=$(mktemp -d "$work/pkg.XXXXXX")
trap 'rm -r -- "${tmp:?}"' EXIT

pack() { # tree
	find "$1" -type d -exec chmod 755 {} +
	(cd "$1" && find . -path ./DEBIAN -prune -o -type f -printf '%P\n' | LC_ALL=C sort | tr '\n' '\0' | xargs -0r md5sum >DEBIAN/md5sums)
	find "$1" -exec touch -h -d "@$SOURCE_DATE_EPOCH" {} +
	dpkg-deb --root-owner-group -Zxz -b "$1" "$out/"
}

# --- software ---------------------------------------------------------------
t=$tmp/server
mkdir -p "$t/DEBIAN" "$t/usr/lib/python3/dist-packages/phonectl"
cp -r "$top/src/overlay/." "$t/"
find "$t" -type d -name __pycache__ -prune -exec rm -r -- {} +
cp "$top"/src/phonectl/*.py "$t/usr/lib/python3/dist-packages/phonectl/"
find "$t" -type f -exec chmod 644 {} +
chmod 755 "$t"/usr/bin/* "$t"/usr/lib/phonectl/* "$t"/usr/lib/systemd/system-{generators,shutdown}/* \
	"$t"/usr/share/initramfs-tools/hooks/* "$t"/etc/initramfs/post-update.d/* \
	"$t"/usr/share/phonectl/initramfs/phonectl-mount
chmod 600 "$t"/etc/netplan/*
sed "s/@VERSION@/$version/" "$top/packages/server.control" >"$t/DEBIAN/control"
(cd "$t" && find etc -type f | LC_ALL=C sort | sed 's|^|/|') >"$t/DEBIAN/conffiles"
for s in postinst prerm postrm; do install -m755 "$top/packages/server.$s" "$t/DEBIAN/$s"; done
pack "$t"

ls -l "$out"
