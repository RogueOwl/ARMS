#!/usr/bin/env bash
# Build a self-contained Arch package for ARMS: a private venv (Textual +
# arms) under /usr/lib/arms-tui, with a thin /usr/bin/arms launcher - the
# same vendored-dependency approach as scripts/build-deb.sh.
#
# If makepkg is already on PATH (i.e. this is an Arch machine), builds
# directly on the host - Arch is rolling-release, so there's no fixed
# version to cross-build against; the locally installed toolchain is the
# right one to use. Otherwise (e.g. CI running on ubuntu-latest), falls
# back to building inside an archlinux/archlinux:base-devel container,
# the same way scripts/build-deb.sh uses a debian:stable container.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
DIST_DIR="$REPO_ROOT/dist"
PACKAGING_DIR="$REPO_ROOT/packaging"
BUILD_IMAGE="${ARMS_ARCH_BUILD_IMAGE:-archlinux:base-devel}"

mkdir -p "$DIST_DIR"

if [[ -z "${ARMS_ARCH_FORCE_CONTAINER:-}" ]] && command -v makepkg >/dev/null 2>&1; then
    if [[ "$(id -u)" -eq 0 ]]; then
        echo "error: do not run this as root - makepkg refuses to run as root" >&2
        exit 1
    fi

    for tool in fakeroot python; do
        command -v "$tool" >/dev/null 2>&1 || {
            echo "error: $tool not found (install the 'base-devel' group)" >&2
            exit 1
        }
    done

    VERSION="$(python3 -c "import tomllib; print(tomllib.load(open('$REPO_ROOT/pyproject.toml','rb'))['project']['version'])")"

    sed "s/__VERSION__/$VERSION/" "$PACKAGING_DIR/PKGBUILD.in" > "$PACKAGING_DIR/PKGBUILD"

    # The PKGBUILD pip-installs straight from the repo, and setuptools will
    # reuse a stale build/lib from an earlier build instead of the current
    # source - packaging old code. It's only a gitignored build cache.
    rm -rf "$REPO_ROOT/build"

    (cd "$PACKAGING_DIR" && makepkg -f --noconfirm)

    mv "$PACKAGING_DIR"/arms-tui-*.pkg.tar.* "$DIST_DIR/"
    rm -rf "$PACKAGING_DIR/src" "$PACKAGING_DIR/pkg" "$PACKAGING_DIR/PKGBUILD"
    echo "Done. See $DIST_DIR/"
    exit 0
fi

if command -v docker >/dev/null 2>&1; then
    RUNTIME=docker
elif command -v podman >/dev/null 2>&1; then
    RUNTIME=podman
else
    echo "error: no makepkg on PATH, and no docker/podman to build in a container" >&2
    exit 1
fi

VERSION="$(python3 -c "import tomllib; print(tomllib.load(open('pyproject.toml','rb'))['project']['version'])" 2>/dev/null \
    || "$REPO_ROOT/.venv/bin/python" -c "import tomllib; print(tomllib.load(open('pyproject.toml','rb'))['project']['version'])")"

"$RUNTIME" run --rm \
    -v "$REPO_ROOT:/src:ro" \
    -v "$DIST_DIR:/out" \
    -e VERSION="$VERSION" \
    "$BUILD_IMAGE" \
    bash -euc '
        pacman -Sy --noconfirm --needed python >/dev/null

        # makepkg refuses to run as root, so build as an unprivileged user.
        useradd -m builder
        cp -r /src /build-src
        rm -rf /build-src/.git /build-src/.venv /build-src/dist /build-src/build /build-src/*.egg-info
        sed "s/__VERSION__/$VERSION/" /build-src/packaging/PKGBUILD.in > /build-src/packaging/PKGBUILD
        chown -R builder:builder /build-src

        su builder -c "cd /build-src/packaging && makepkg -f --noconfirm"

        mv /build-src/packaging/arms-tui-*.pkg.tar.* /out/
        chown --reference=/out /out/arms-tui-*.pkg.tar.*
        echo "Built: $(ls /out/arms-tui-*.pkg.tar.*)"
    '

echo "Done. See $DIST_DIR/"
