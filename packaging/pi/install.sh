#!/bin/bash
# Turns Raspberry Pi OS Lite into the ARMS image. Run by
# scripts/build-pi-image.sh, as root, chrooted into the image.
set -euo pipefail
export DEBIAN_FRONTEND=noninteractive LC_ALL=C.UTF-8
HERE=/tmp/arms-pi

. /etc/os-release
if [ "$VERSION_CODENAME" != trixie ]; then
    # The .deb only runs on the Debian release it was built on.
    echo "error: the base image is Debian $VERSION_CODENAME, but the ARMS package is built for trixie" >&2
    exit 1
fi

# Nothing may start while we're in a chroot.
printf '#!/bin/sh\nexit 101\n' > /usr/sbin/policy-rc.d
chmod 755 /usr/sbin/policy-rc.d

apt-get update -qq
apt-get install -y -qq --no-install-recommends \
    "$HERE/arms-tui.deb" cups cups-filters cups-ipp-utils ipp-usb

# The account ARMS runs as: no password and no shell, but allowed to manage
# printers, since the Printers screen needs that.
useradd --create-home --shell /usr/sbin/nologin --groups lpadmin arms
chmod 700 /home/arms

install -D -m 755 "$HERE/session" /usr/lib/arms-pi/session
install -D -m 755 "$HERE/set-clock" /usr/lib/arms-pi/set-clock
install -D -m 440 "$HERE/sudoers" /etc/sudoers.d/020_arms
visudo -cq
install -D -m 644 "$HERE/getty-tty1.conf" /etc/systemd/system/getty@tty1.service.d/zz-arms.conf
install -D -m 644 "$HERE/userconfig.conf" /etc/systemd/system/userconfig.service.d/arms.conf
systemctl enable getty@tty1.service

# ARMS records local dates, so the timezone matters.
[ -e "/usr/share/zoneinfo/$TIMEZONE" ] || { echo "error: unknown timezone '$TIMEZONE'" >&2; exit 1; }
ln -sf "/usr/share/zoneinfo/$TIMEZONE" /etc/localtime
echo "$TIMEZONE" > /etc/timezone
sed -i "s/^XKBLAYOUT=.*/XKBLAYOUT=\"$KEYBOARD\"/" /etc/default/keyboard

# Kernel messages would otherwise be drawn over ARMS.
sed -i 's/console=tty1/console=tty3 quiet/' /boot/firmware/cmdline.txt
grep -q 'console=tty3' /boot/firmware/cmdline.txt

# Optional maintenance login (Alt+F2). Without it nobody can log in at all.
if [ -n "${PASSWORD:-}" ]; then
    echo "pi:$PASSWORD" | chpasswd
    usermod --shell /bin/bash --append --groups sudo pi
fi

rm /usr/sbin/policy-rc.d
apt-get clean
rm -rf /var/lib/apt/lists/*
