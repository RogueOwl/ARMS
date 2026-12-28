#!/usr/bin/env bash
# Build a self-contained Arch package for ARMS: a private venv (Textual +
# arms) under /usr/lib/arms-tui, with a thin /usr/bin/arms launcher - the
# same vendored-dependency approach as scripts/build-deb.sh.
#
# If makepkg is already on PATH (i.e. this is an Arch machine), builds
# directly on the host - Arch is rolling-release, so there's no fixed
# version to cross-build against; the locally installed toolchain is the
# right one to use. Otherwise (e.g. CI running on ubuntu-latest), falls
# back to building inside an archlinux:base-devel container,
# the same way scripts/build-deb.sh uses a debian:stable container.
#
# Builds for this machine's architecture unless ARMS_ARCH_ARCH says otherwise
# (x86_64 or aarch64). Building for another architecture always uses the
# container, under emulation, which needs QEMU registered with binfmt_misc.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
DIST_DIR="$REPO_ROOT/dist"
PACKAGING_DIR="$REPO_ROOT/packaging"

case "$(uname -m)" in
    arm64|aarch64) HOST_ARCH=aarch64 ;;
    *) HOST_ARCH="$(uname -m)" ;;
esac
case "${ARMS_ARCH_ARCH:-$HOST_ARCH}" in
    amd64|x86_64) ARCH=x86_64 PLATFORM=linux/amd64 DEFAULT_IMAGE=archlinux:base-devel ;;
    # Arch itself is x86_64 only. ARM is a separate project, Arch Linux ARM,
    # which has no official container image; this one is rebuilt daily.
    arm64|aarch64) ARCH=aarch64 PLATFORM=linux/arm64 DEFAULT_IMAGE=menci/archlinuxarm:base-devel ;;
    *) echo "error: unsupported architecture '${ARMS_ARCH_ARCH:-$HOST_ARCH}' (use x86_64 or aarch64)" >&2; exit 1 ;;
esac
BUILD_IMAGE="${ARMS_ARCH_BUILD_IMAGE:-$DEFAULT_IMAGE}"

# Arch Linux ARM's makepkg makes .pkg.tar.xz by default, but arms-dedicated
# only looks for .pkg.tar.zst when updating ARMS.
export PKGEXT=.pkg.tar.zst

mkdir -p "$DIST_DIR"

if [[ -z "${ARMS_ARCH_FORCE_CONTAINER:-}" && "$ARCH" == "$HOST_ARCH" ]] && command -v makepkg >/dev/null 2>&1; then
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

# Always pass --platform: a local copy of the image may be for another
# architecture, left over from an earlier cross-build.
"$RUNTIME" run --rm \
    --platform "$PLATFORM" \
    -v "$REPO_ROOT:/src:ro" \
    -v "$DIST_DIR:/out" \
    -e VERSION="$VERSION" \
    -e PKGEXT="$PKGEXT" \
    "$BUILD_IMAGE" \
    bash -euc '
        # Docker can block the sandbox that pacman downloads in (seen with the
        # ARM image). Signatures are still checked.
        pacman -Sy --disable-sandbox --noconfirm --needed python >/dev/null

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
