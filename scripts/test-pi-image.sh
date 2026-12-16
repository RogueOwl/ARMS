#!/usr/bin/env bash
# Boot the image from build-pi-image.sh on an emulated Raspberry Pi 3.
#
#   scripts/test-pi-image.sh [--fresh] [QEMU options...]
#
# Works on a copy, kept between runs so you can test restarts. --fresh (or a
# newer image in dist/) starts over. ARMS_PI_IMAGE picks another .img.xz.
#
# The QEMU window shows the Pi's screen but can't be typed in, because QEMU's
# emulated Pi drops USB keyboard input. Use the serial console in this
# terminal instead, as the instructions printed at startup say.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
VERSION="$(sed -n 's/^version = "\(.*\)"/\1/p' "$REPO_ROOT/pyproject.toml")"
IMAGE="${ARMS_PI_IMAGE:-$REPO_ROOT/dist/arms-pi_${VERSION}.img.xz}"
WORK="${XDG_CACHE_HOME:-$HOME/.cache}/arms-pi-image/test"

for tool in qemu-system-aarch64 mcopy openssl xz; do
    command -v "$tool" >/dev/null || { echo "error: $tool not found (need QEMU for ARM, mtools, openssl and xz)" >&2; exit 1; }
done
if [ ! -f "$IMAGE" ]; then
    echo "error: no image at $IMAGE; build it with scripts/build-pi-image.sh" >&2
    exit 1
fi
IMAGE="$(realpath "$IMAGE")"

FRESH=
if [ "${1:-}" = --fresh ]; then FRESH=1; shift; fi

mkdir -p "$WORK"
cd "$WORK"
# "source" is written last, so an interrupted setup is redone.
if [ -n "$FRESH" ] || [ "$(cat source 2>/dev/null)" != "$IMAGE" ] || [ "$IMAGE" -nt source ]; then
    echo "Making a fresh test copy of $IMAGE..."
    rm -f source
    xz -dkc "$IMAGE" > pi.img
    truncate -s 8G pi.img    # QEMU needs a power of two
    # The boot partition starts 8 MiB in.
    mcopy -o -n -i pi.img@@8M ::kernel8.img ::initramfs8 ::bcm2710-rpi-3-b.dtb .
    echo "pi:$(openssl passwd -6 test)" | mcopy -o -i pi.img@@8M - ::userconf.txt
    echo "$IMAGE" > source
fi

# Serial consoles don't know the terminal's size, so pass this one's along.
read -r ROWS COLS < <(stty size 2>/dev/null || echo 40 120)
mcopy -o -i pi.img@@8M - ::arms-test <<EOF
stty rows $ROWS cols $COLS
export TERM=xterm-256color
# Stop the copy on the Pi's own screen: both would use the same database.
sudo systemctl stop getty@tty1
sudo -Hu arms /usr/bin/arms-dedicated session
EOF

cat <<'EOF'

  The first boot takes about 2 minutes. When "raspberrypi login:" appears:
    1. Press Enter, then log in as  pi  with the password  test
    2. Run  sh /boot/firmware/arms-test  to use ARMS here (password: test)

  Quit QEMU with Ctrl+A, then X. Shutting down from the ARMS menu ends in a
  "Kernel panic"; that's only because QEMU can't emulate the Pi's power-off.

EOF

# initcall_blacklist and the dwc_otg options avoid drivers that hang in QEMU.
# root= uses the device name because the first boot changes the partition IDs.
exec qemu-system-aarch64 -M raspi3b \
    -kernel kernel8.img -initrd initramfs8 -dtb bcm2710-rpi-3-b.dtb \
    -drive file=pi.img,format=raw,if=sd \
    -serial null -serial mon:stdio \
    -append "root=/dev/mmcblk0p2 rootwait resize console=tty3 console=ttyS0,115200 8250.nr_uarts=1 bcm2708_fb.fbwidth=1024 bcm2708_fb.fbheight=768 bcm2708_fb.fbdepth=32 dwc_otg.lpm_enable=0 dwc_otg.fiq_enable=0 dwc_otg.fiq_fsm_enable=0 initcall_blacklist=bcm2835_wdt_driver_init" \
    "$@"
