#!/usr/bin/env bash
# Build an SD card image for a 64-bit Raspberry Pi that boots straight into
# ARMS: the official Raspberry Pi OS Lite image plus the arm64 .deb and CUPS,
# set up by packaging/pi/ and packaging/arms-dedicated. See "Raspberry Pi
# image" in the README.
#
#   ARMS_PI_PASSWORD   password for the "pi" maintenance account (default: no login)
#   ARMS_PI_TIMEZONE   default: this machine's timezone
#   ARMS_PI_KEYBOARD   keyboard layout, default: us
#   ARMS_PI_DEB        arm64 .deb to install, default: the one in dist/
#   ARMS_PI_BASE_URL   base .img.xz, default: the latest Raspberry Pi OS Lite
#
# Needs Docker, or Podman as root, because it mounts the image through a loop
# device. On a PC the Pi's programs run under QEMU, which is registered only
# inside a throwaway user namespace (Linux 6.7+), not on this machine.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
DIST_DIR="$REPO_ROOT/dist"
CACHE_DIR="${XDG_CACHE_HOME:-$HOME/.cache}/arms-pi-image"
BASE_URL="${ARMS_PI_BASE_URL:-https://downloads.raspberrypi.com/raspios_lite_arm64_latest}"

if command -v docker >/dev/null 2>&1; then
    RUNTIME=docker
elif command -v podman >/dev/null 2>&1; then
    RUNTIME=podman
    if [ "$(id -u)" -ne 0 ]; then
        echo "error: podman has to run as root to mount the image; use sudo" >&2
        exit 1
    fi
else
    echo "error: need docker or podman to build the image" >&2
    exit 1
fi

VERSION="$(sed -n 's/^version = "\(.*\)"/\1/p' "$REPO_ROOT/pyproject.toml")"
TIMEZONE="${ARMS_PI_TIMEZONE:-$(readlink -f /etc/localtime | sed -n 's|.*/zoneinfo/||p')}"
mkdir -p "$DIST_DIR" "$CACHE_DIR"

DEB="${ARMS_PI_DEB:-$DIST_DIR/arms-tui_${VERSION}_arm64.deb}"
if [ ! -f "$DEB" ] && [ -z "${ARMS_PI_DEB:-}" ]; then
    echo "No $DEB yet, building it..."
    ARMS_DEB_ARCH=arm64 "$REPO_ROOT/scripts/build-deb.sh" || true
fi
if [ ! -f "$DEB" ]; then
    echo "error: no arm64 package at $DEB. Download it from a release or CI run," >&2
    echo "or install QEMU emulation so scripts/build-deb.sh can build it." >&2
    exit 1
fi
DEB="$(realpath "$DEB")"
echo "Using $DEB"

# "latest" redirects to a dated file, which is what gets cached and verified.
URL="$(curl -fsSIL -o /dev/null -w '%{url_effective}' "$BASE_URL")"
BASE="$CACHE_DIR/$(basename "$URL")"
SUM="$(curl -fsSL "$URL.sha256" | cut -d' ' -f1)"
if ! echo "$SUM  $BASE" | sha256sum --check --status 2>/dev/null; then
    echo "Downloading $URL"
    curl -fL -o "$BASE.part" "$URL"
    echo "$SUM  $BASE.part" | sha256sum --check --quiet
    mv "$BASE.part" "$BASE"
fi

OUT="arms-pi_${VERSION}.img.xz"
ARMS_PI_PASSWORD="${ARMS_PI_PASSWORD:-}" "$RUNTIME" run --rm --privileged \
    -v /dev:/dev \
    -v "$REPO_ROOT/packaging/pi:/pi:ro" \
    -v "$REPO_ROOT/packaging/arms-dedicated:/arms-dedicated:ro" \
    -v "$DEB:/arms-tui.deb:ro" \
    -v "$BASE:/base.img.xz:ro" \
    -v "$DIST_DIR:/out" \
    -e OUT="$OUT" -e TIMEZONE="$TIMEZONE" -e KEYBOARD="${ARMS_PI_KEYBOARD:-us}" \
    -e ARMS_PI_PASSWORD \
    "${ARMS_DEB_BUILD_IMAGE:-debian:stable}" \
    bash -euo pipefail -c '
        apt-get update -qq
        apt-get install -y -qq --no-install-recommends fdisk xz-utils qemu-user-static >/dev/null 2>&1

        echo "Unpacking the base image..."
        xz -dc /base.img.xz > /image
        read -r BOOT_START BOOT_SIZE ROOT_START ROOT_SIZE < <(
            sfdisk -d /image | sed -n "s/.*start= *\([0-9]*\), size= *\([0-9]*\).*/\1 \2/p" | xargs)

        # mount -o loop frees the loop device by itself on unmount.
        ROOT=/mnt
        trap "umount -R $ROOT 2>/dev/null || true" EXIT
        mount -o "loop,offset=$((ROOT_START * 512)),sizelimit=$((ROOT_SIZE * 512))" /image $ROOT
        mount -o "loop,offset=$((BOOT_START * 512)),sizelimit=$((BOOT_SIZE * 512))" /image $ROOT/boot/firmware
        mount --bind /dev $ROOT/dev
        mount -t proc proc $ROOT/proc
        mount -t sysfs -o ro sysfs $ROOT/sys
        mount -t tmpfs tmpfs $ROOT/tmp
        mount -t tmpfs tmpfs $ROOT/run
        mkdir $ROOT/tmp/arms-pi
        cp /pi/* /arms-dedicated /arms-tui.deb $ROOT/tmp/arms-pi/
        # A bind mount, so that the image keeps its own resolv.conf.
        mount --bind /etc/resolv.conf "$(realpath -m "$ROOT/etc/resolv.conf")"

        export PASSWORD="$ARMS_PI_PASSWORD" PATH=/usr/sbin:/usr/bin:/sbin:/bin
        if [ "$(uname -m)" = aarch64 ]; then
            chroot $ROOT bash /tmp/arms-pi/install.sh
        else
            # binfmt_misc is separate per user namespace, so this does not
            # change how the host runs programs. F keeps QEMU open, so it
            # need not exist inside the image; C and O keep sudo etc. working.
            unshare --user --map-users=all --map-groups=all --mount bash -euc "
                mount -t binfmt_misc none /proc/sys/fs/binfmt_misc
                printf %s \":arm64:M::\\x7fELF\\x02\\x01\\x01\\x00\\x00\\x00\\x00\\x00\\x00\\x00\\x00\\x00\\x02\\x00\\xb7\\x00:\\xff\\xff\\xff\\xff\\xff\\xff\\xff\\x00\\xff\\xff\\xff\\xff\\xff\\xff\\xff\\xff\\xfe\\xff\\xff\\xff:/usr/bin/qemu-aarch64-static:FOC\" > /proc/sys/fs/binfmt_misc/register
                chroot $ROOT bash /tmp/arms-pi/install.sh"
        fi

        df -h $ROOT | tail -1
        fstrim $ROOT || true   # so deleted files compress away
        umount -R $ROOT
        trap - EXIT

        echo "Compressing..."
        xz -T0 -6 -c /image > "/out/$OUT.part"
        chown --reference=/out "/out/$OUT.part"
        mv "/out/$OUT.part" "/out/$OUT"
    '

echo "Built: $DIST_DIR/$OUT"
