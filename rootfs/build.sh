#!/bin/bash
# Builds the system from Ubuntu packages and packs the release.
# usage: sudo rootfs/build.sh WORKDIR   (needs WORKDIR/debs from the kernel and
# package builds; an arm64 machine, or x86 with qemu-user-binfmt)
set -euo pipefail
[ "$(id -u)" = 0 ] || { echo "run as root" >&2; exit 1; }
top=$(cd "$(dirname "$0")/.." && pwd)
work=$(cd "$1" && pwd)
. "$top/versions.env"
SOURCE_DATE_EPOCH=$(date -u -d "${UBUNTU_SNAPSHOT:0:8}" +%s)
export SOURCE_DATE_EPOCH
export PYTHONPATH=$top/src PYTHONDONTWRITEBYTECODE=1 LC_ALL=C.UTF-8
version=$(python3 -c 'import phonectl; print(phonectl.VERSION)')
krel=$KERNEL_VERSION-$KERNEL_PKGREV-phonectl-server
mirror=https://snapshot.ubuntu.com/ubuntu/$UBUNTU_SNAPSHOT
tmp=$(mktemp -d "${work:?}/image.XXXXXX")
trap 'rm -r --one-file-system -- "${tmp:?}"' EXIT
root=$tmp/top/@a
out=$work/release
mkdir -p "$tmp/top/@home" "$tmp/top/@srv" "$out"

packages=$(grep -v '^#' "$top/rootfs/packages.list" | grep . | paste -sd,)
debs=()
for p in "linux-image-${krel}_" phonectl-server_; do
	f=$(ls "$work"/debs/"$p"*.deb)
	[ "$(wc -l <<<"$f")" = 1 ] || { echo "need exactly one $p*.deb" >&2; exit 1; }
	debs+=("$f")
done

echo "== packages from $mirror"
mkdir -p "$work/apt-cache" "$tmp/debs"
cp "${debs[@]}" "$tmp/debs/"
mmdebstrap --mode=root --variant=essential --architectures=arm64 --components=main,universe \
	--aptopt='APT::Install-Recommends "false"' --aptopt='Acquire::Check-Valid-Until "false"' \
	--dpkgopt='path-exclude=/usr/share/doc/*' --dpkgopt='path-include=/usr/share/doc/*/copyright' \
	--dpkgopt='path-exclude=/usr/share/locale/*' --dpkgopt='path-exclude=/usr/share/man/*' \
	--dpkgopt='path-exclude=/usr/share/info/*' \
	--skip=download/empty --skip=essential/unlink \
	--setup-hook='mkdir -p "$1/var/cache/apt/archives"; cp --update=none '"$work"'/apt-cache/*.deb "$1/var/cache/apt/archives/" 2>/dev/null || true' \
	--include="$packages" \
	--customize-hook='mkdir -p "$1/tmp/debs" && cp '"$tmp"'/debs/*.deb "$1/tmp/debs/"' \
	--customize-hook='chroot "$1" sh -c "apt-get install -y --no-install-recommends /tmp/debs/*.deb && rm -r /tmp/debs"' \
	--customize-hook='cp --update=none "$1"/var/cache/apt/archives/*.deb '"$work"'/apt-cache/ || true' \
	--customize-hook="$top/rootfs/customize.sh \"\$1\" $krel" \
	"$UBUNTU_SUITE" "$root" \
	"deb $mirror $UBUNTU_SUITE main universe" \
	"deb $mirror $UBUNTU_SUITE-updates main universe" \
	"deb $mirror $UBUNTU_SUITE-security main universe"

echo "== boot images"
python3 - "$root" "$krel" "$out" <<'PY'
import sys
from phonectl import bootimg, update
root, krel, out = sys.argv[1:]
img = update.make_image(krel, root)
open(out + "/boot.img", "wb").write(img)
p = bootimg.parse(img)
print("boot.img", len(img) >> 20, "MiB:", p["cmdline"])
# The same kernel and initramfs, but it only checks the hardware
val = bootimg.build(p["kernel"], p["ramdisk"], p["dtb"], p["cmdline"].replace("phonectl.image=", "phonectl.validate phonectl.image=check."))
open(out + "/validate.img", "wb").write(val)
with open(root + "/../boot-state", "w") as f:
    f.write(f"active=@a\nimage={bootimg.image_id(p['cmdline'])}\n")
PY
python3 "$top/tools/mkvbmeta.py" "$out/vbmeta.img"

echo "== system archive"
unpacked=$(du -sb "$root" | cut -f1)
tar --numeric-owner --xattrs --xattrs-include='*' --sort=name -C "$root" -cf - . | zstd -q -T0 -15 -f -o "$out/rootfs.tar.zst"

echo "== disk image"
# Not --shrink: without unallocated space Btrfs may refuse even small files with
# "no space left" before the first start has enlarged it.
rm -f "$tmp/userdata.img"
truncate -s 6G "$tmp/userdata.img"
mkfs.btrfs -q -L phonectl -U 6375706d-6964-4a32-8660-000000000001 --rootdir "$tmp/top" \
	--subvol rw:@a --subvol rw:@home --subvol rw:@srv --compress zstd:9 -m single -d single "$tmp/userdata.img"
btrfs check --readonly "$tmp/userdata.img" >/dev/null
# the end of the last area that Btrfs has given to data or metadata
used=$(btrfs inspect-internal dump-tree -t dev "$tmp/userdata.img" |
	awk '/ DEV_EXTENT /{gsub(/[()]/, ""); at = $6} / length /{if (at + $NF > end) end = at + $NF} END{printf "%d", end}')
[ "$used" -gt 100000000 ] || { echo "cannot tell which part of the image is used" >&2; exit 1; }
python3 "$top/tools/mksparse.py" "$tmp/userdata.img" "$out/userdata.simg" "$used"

python3 "$top/tools/mkbundle.py" "$out" "$version" "$unpacked"
ls -l "$out"
