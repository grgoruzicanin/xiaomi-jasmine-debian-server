#!/bin/bash
# Builds everything from source: ./build.sh [WORKDIR]
#
# Works on Debian 13 or newer and Ubuntu 26.04 or newer, on arm64 or x86-64 (cross
# compiler and emulation). Only the last part needs root and asks with sudo.
# Results are in ./release. All inputs are pinned in versions.env.
set -euo pipefail
top=$(cd "$(dirname "$0")" && pwd)
work=${1:-$top/build}
mkdir -p "$work" "$top/release"
work=$(cd "$work" && pwd)

packages="build-essential bc bison flex libssl-dev libelf-dev rsync cpio kmod debhelper python3 python3-pytest
	xz-utils zstd curl openssh-client dropbear-bin mmdebstrap arch-test btrfs-progs debian-archive-keyring fakeroot"
[ "$(uname -m)" = aarch64 ] || packages="$packages gcc-aarch64-linux-gnu libc6-dev-arm64-cross qemu-user-binfmt binfmt-support"
# (dpkg-query fails when it does not know one of them)
missing=$({ dpkg-query -W -f '${Package} ${db:Status-Status}\n' $packages 2>/dev/null || true; } | awk '$2=="installed"{print $1}' |
	sort | comm -13 - <(printf '%s\n' $packages | sort))
# The tests need busybox; busybox-static and busybox both provide it
command -v busybox >/dev/null || missing="$missing busybox-static"
if [ -n "$missing" ]; then
	echo "Please install the build tools first:" >&2
	echo "  sudo apt install" $missing >&2
	exit 1
fi
if [ "$(df --output=avail -k "$work" | tail -n1)" -lt 26214400 ]; then
	echo "Not enough space in $work: 25 GiB are needed" >&2
	exit 1
fi

echo "=== 1/4 tests"
(cd "$top" && python3 -m pytest -q -p no:cacheprovider tests/unit)
sh "$top/tests/integration/select.sh"
echo "=== 2/4 kernel"
"$top/kernel/build.sh" "$work"
sh "$top/tests/kernel-config.sh" "$work"/linux-*/.config
echo "=== 3/4 packages"
"$top/packages/build.sh" "$work"
echo "=== 4/4 system image"
sudo "$top/rootfs/build.sh" "$work"

cp "$work"/release/phonectl-server-*.zip "$work/release/SHA256SUMS" "$top/release/"
python3 "$top/installer/build.py" "$top/release/phonectl-installer.pyz"
(cd "$top/release" && sha256sum phonectl-installer.pyz >>SHA256SUMS && sha256sum -c SHA256SUMS)
python3 "$top/tools/mkdocs.py"
echo "Done: $top/release"
