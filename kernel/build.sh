#!/bin/bash
# Build the phone's kernel packages.
#
#   kernel/build.sh [WORKDIR]      (default: ./build)
#
# Runs on arm64 natively or on x86-64 with gcc-aarch64-linux-gnu.
# Result: WORKDIR/debs/linux-image-*.deb, linux-headers-*.deb
set -euo pipefail
cd "$(dirname "$(readlink -f "$0")")/.."
. ./versions.env
TOP=$PWD
WORK=$(readlink -m "${1:-build}")
JOBS=${JOBS:-$(nproc)}
SRC=$WORK/linux-$KERNEL_VERSION
mkdir -p "$WORK/dl" "$WORK/debs"

export ARCH=arm64
[ "$(uname -m)" = aarch64 ] || export CROSS_COMPILE=${CROSS_COMPILE:-aarch64-linux-gnu-}
# Fixed identity and time: the same inputs give the same kernel
export KBUILD_BUILD_USER=phonectl KBUILD_BUILD_HOST=phonectl-server
SOURCE_DATE_EPOCH=$(date -u -d "${DEBIAN_SNAPSHOT:0:8}" +%s)
export SOURCE_DATE_EPOCH
KBUILD_BUILD_TIMESTAMP=$(date -u -d "@$SOURCE_DATE_EPOCH")
export KBUILD_BUILD_TIMESTAMP KBUILD_BUILD_VERSION=$KERNEL_PKGREV

tar=$WORK/dl/linux-$KERNEL_VERSION.tar.xz
[ -f "$tar" ] || curl -fL --retry 3 -o "$tar" "$KERNEL_URL"
echo "$KERNEL_SHA256  $tar" | sha256sum -c --quiet

# The tree is rebuilt from scratch when the version or a patch changed
stamp=$( (cat kernel/patches/*.patch; grep '^KERNEL_[VS]' versions.env) | sha256sum | cut -d' ' -f1)
if [ "$(cat "$SRC/.phonectl-stamp" 2>/dev/null)" != "$stamp" ]; then
	echo "==> unpacking and patching linux-$KERNEL_VERSION"
	rm -rf -- "${WORK:?}/linux-${KERNEL_VERSION:?}"
	tar -C "$WORK" -xf "$tar"
	for p in kernel/patches/*.patch; do
		echo "    $(basename "$p")"
		patch -d "$SRC" -p1 -s -N --no-backup-if-mismatch < "$p"
	done
	echo "$stamp" > "$SRC/.phonectl-stamp"
fi
# Build only the device tree that phonectl will put in the boot image.
dtb=$(PYTHONPATH=$TOP/src python3 -c 'from phonectl.device import DTB; print(DTB)')
dts=${dtb%.dtb}.dts
trees=$SRC/arch/arm64/boot/dts
printf 'dtb-y := %s\n' "${dtb##*/}" >"$trees/${dtb%/*}/Makefile"
cmp -s "kernel/dts/${dts##*/}" "$trees/$dts" || cp "kernel/dts/${dts##*/}" "$trees/$dts"

cd "$SRC"
echo "==> configuration"
./scripts/kconfig/merge_config.sh -m "$TOP/kernel/config/base.config" "$TOP/kernel/config/phonectl-server.config" > "$WORK/merge.log"
# The revision is part of the name: two revisions can be installed side by side,
# and going back finds its own modules
./scripts/config --set-str LOCALVERSION "-$KERNEL_PKGREV-phonectl-server"
make -s olddefconfig
# Every option the fragment asks for must have survived Kconfig
bad=0
while IFS= read -r want; do
	case $want in
	CONFIG_*=n) opt=${want%=n}; grep -q "^$opt=" .config && { echo "still enabled: $opt"; bad=1; } ;;
	CONFIG_*) grep -qxF "$want" .config || { echo "not honoured: $want (have: $(grep -E "^(# )?${want%%=*}[ =]" .config || echo nothing))"; bad=1; } ;;
	"# CONFIG_"*" is not set") opt=${want#\# }; opt=${opt%% *}; grep -q "^$opt=" .config && { echo "still enabled: $opt"; bad=1; } ;;
	esac
done < "$TOP/kernel/config/phonectl-server.config"
[ $bad = 0 ] || { [ "${CONFIG_LENIENT:-0}" = 1 ] || exit 1; }

[ "${CONFIG_ONLY:-0}" = 0 ] || exit 0
echo "==> building with $JOBS jobs"
make -j"$JOBS"
# One job: parallel ones get in each other's way when they create the folders
make -j1 KDEB_PKGVERSION="$KERNEL_VERSION-$KERNEL_PKGREV" KDEB_COMPRESS=zstd \
	DPKG_FLAGS=-d bindeb-pkg
mv ../linux-image-*_"$KERNEL_VERSION-$KERNEL_PKGREV"_arm64.deb ../linux-headers-*_"$KERNEL_VERSION-$KERNEL_PKGREV"_arm64.deb "$WORK/debs/"
rm -f ../linux-libc-dev_* ../linux-upstream_*
(cd "$WORK/debs" && sha256sum linux-*.deb | tee linux.sha256)
