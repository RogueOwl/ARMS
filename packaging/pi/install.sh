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
    "$HERE/arms-tui.deb" cups cups-filters cups-ipp-utils ipp-usb poppler-utils figlet toilet-fonts

# The same setup any other computer can get. Copied from the source tree in
# case the .deb is from before arms-dedicated existed.
install -m 755 "$HERE/arms-dedicated" /usr/bin/arms-dedicated
arms-dedicated enable --yes
# So the maintenance account can run ARMS too, e.g. over SSH.
usermod --append --groups arms pi
install -D -m 644 "$HERE/userconfig.conf" /etc/systemd/system/userconfig.service.d/arms.conf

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
