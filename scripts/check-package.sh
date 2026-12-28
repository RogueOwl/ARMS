#!/usr/bin/env bash
# Check that a built Fedora or Arch package really works: install it in a
# clean container, then start the installed ARMS, create the first account
# and get to the Dashboard. A package can build fine and still not run.
#
#   scripts/check-package.sh dist/arms-tui-<version>-<rel>.<arch>.rpm
#
# ARMS_CHECK_IMAGE overrides the container image. A package for another
# architecture needs QEMU registered with binfmt_misc.
set -euo pipefail

[[ $# -eq 1 && -f "$1" ]] || { echo "usage: $0 PACKAGE (one .rpm or .pkg.tar.zst file)" >&2; exit 2; }
PACKAGE="$(realpath "$1")"
NAME="$(basename "$PACKAGE")"

case "$NAME" in
    *x86_64*) PLATFORM=linux/amd64 ARCH_IMAGE=archlinux:base ;;
    *aarch64*) PLATFORM=linux/arm64 ARCH_IMAGE=menci/archlinuxarm:base ;;
    *) echo "error: can't tell the architecture of $NAME" >&2; exit 2 ;;
esac
case "$NAME" in
    *.rpm) IMAGE=fedora:latest INSTALL='dnf install -y -q "$PACKAGE" >/dev/null' ;;
    # Everything is updated first, as on a real Arch system. See build-arch.sh
    # about the sandbox.
    *.pkg.tar.zst) IMAGE="$ARCH_IMAGE" INSTALL='
        pacman -Syu --disable-sandbox --noconfirm >/dev/null
        pacman -U --disable-sandbox --noconfirm "$PACKAGE" >/dev/null' ;;
    *) echo "error: $NAME is not a .rpm or .pkg.tar.zst" >&2; exit 2 ;;
esac
IMAGE="${ARMS_CHECK_IMAGE:-$IMAGE}"

if command -v docker >/dev/null 2>&1; then
    RUNTIME=docker
elif command -v podman >/dev/null 2>&1; then
    RUNTIME=podman
else
    echo "error: need docker or podman to check the package" >&2
    exit 1
fi

# Only the package is mounted, so nothing can come from the source tree.
"$RUNTIME" run --rm -i \
    --platform "$PLATFORM" \
    -v "$PACKAGE:/package/$NAME:ro" \
    -e PACKAGE="/package/$NAME" \
    -e INSTALL="$INSTALL" \
    "$IMAGE" \
    bash -euo pipefail -c '
        eval "$INSTALL"
        cd /
        arms --help >/dev/null
        test "$(stat -c "%a %G" /opt/arms)" = "2770 arms"
        /usr/lib/arms-tui/venv/bin/python -I -
    ' <<'PY'
import asyncio
import platform

import arms.app
from arms.screens.dashboard import DashboardScreen

assert arms.app.__file__.startswith("/usr/lib/arms-tui/"), arms.app.__file__


async def main():
    app = arms.app.ArmsApp()  # with the default database, in /opt/arms
    async with app.run_test(size=(100, 50)) as pilot:
        await pilot.pause()
        for field, text in (("username", "check"), ("password", "check-12345"), ("confirm", "check-12345")):
            app.screen.query_one(f"#{field}").value = text
        app.screen.query_one("#create").press()
        for _ in range(100):
            if any(isinstance(screen, DashboardScreen) for screen in app.screen_stack):
                return
            await pilot.pause(0.1)
        raise SystemExit(f"error: ARMS didn't get to the Dashboard, but stayed at {app.screen}")


asyncio.run(main())
print(f"ARMS runs on {platform.machine()} with Python {platform.python_version()}")
PY

echo "OK: $NAME"
