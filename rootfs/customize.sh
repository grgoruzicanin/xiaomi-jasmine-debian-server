#!/bin/bash
# Final touches inside the new system: customize.sh ROOT KERNEL_RELEASE
set -euo pipefail
root=${1:?}
krel=${2:?}
top=$(cd "$(dirname "$0")/.." && pwd)
. "$top/versions.env"

cp "$top/rootfs/fstab" "$root/etc/fstab"
echo home-server >"$root/etc/hostname"
printf '127.0.0.1 localhost\n127.0.1.1 home-server\n' >"$root/etc/hosts"
echo "LANG=C.UTF-8" >"$root/etc/default/locale"
ln -sf ../run/systemd/resolve/stub-resolv.conf "$root/etc/resolv.conf"
cat >"$root/etc/apt/sources.list.d/debian.sources" <<EOF
Types: deb
URIs: http://deb.debian.org/debian
Suites: $DEBIAN_SUITE $DEBIAN_SUITE-updates
Components: main non-free-firmware
Signed-By: /usr/share/keyrings/debian-archive-keyring.gpg

Types: deb
URIs: http://deb.debian.org/debian-security
Suites: $DEBIAN_SUITE-security
Components: main non-free-firmware
Signed-By: /usr/share/keyrings/debian-archive-keyring.gpg
EOF
rm -f "$root/etc/apt/sources.list" "$root"/etc/apt/sources.list.d/0000*
# security updates install themselves
printf 'APT::Periodic::Update-Package-Lists "1";\nAPT::Periodic::Unattended-Upgrade "1";\n' \
	>"$root/etc/apt/apt.conf.d/20auto-upgrades"

# suspending would end USB, Wi-Fi and the battery supervision
chroot "$root" systemctl mask -q sleep.target suspend.target hibernate.target hybrid-sleep.target
chroot "$root" systemctl set-default -q multi-user.target
# remote control for music players, fails without audio
chroot "$root" systemctl --global mask -q mpris-proxy.service
# wait-online would delay the boot by minutes when there is no network
chroot "$root" systemctl disable -q NetworkManager-wait-online.service 2>/dev/null || true
# Our kernel trusts only the signature of the upstream Wi-Fi country rules
chroot "$root" update-alternatives --set regulatory.db /lib/firmware/regulatory.db-upstream
# nobody looks at the text consoles
chroot "$root" systemctl disable -q getty@tty1.service 2>/dev/null || true

chroot "$root" depmod "$krel"
chroot "$root" update-initramfs -c -k "$krel"

# The whole start sequence: systemd resolves a loop by leaving out a service
loops=$(chroot "$root" systemd-analyze verify --man=no multi-user.target phonectl-standby.target 2>&1 | grep -i "ordering cycle" || true)
[ -z "$loops" ] || { echo "$loops" >&2; exit 1; }

# nothing that has to be unique, nothing from the build machine
rm -f "$root"/etc/ssh/ssh_host_* "$root/var/lib/dbus/machine-id" "$root/var/lib/systemd/random-seed"
# empty: every phone creates its own; mmdebstrap would empty it anyway
: >"$root/etc/machine-id"
rm -f "$root"/var/cache/apt/*.bin "$root"/var/log/*.log "$root"/var/log/apt/* "$root"/var/cache/ldconfig/aux-cache
find "$root/var/cache/apt/archives" "$root/var/lib/apt/lists" -type f -delete
PYTHONPATH=$top/src python3 -c 'from phonectl import VERSION, device; print(device.MODEL, "Home Server", VERSION)' \
	>"$root/etc/phonectl/release"
