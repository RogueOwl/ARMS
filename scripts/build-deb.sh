#!/usr/bin/env bash
# Build a self-contained .deb for ARMS: a private venv (Textual + arms)
# under /usr/lib/arms-tui, with a thin /usr/bin/arms launcher. Built and
# packaged inside a Debian container so dpkg-deb and the venv's copied
# interpreter are ABI-matched to a real Debian system.
#
# Builds for this machine's architecture unless ARMS_DEB_ARCH says otherwise
# (e.g. ARMS_DEB_ARCH=arm64 for a Raspberry Pi). Building for another
# architecture runs the container under emulation, which needs QEMU
# registered with binfmt_misc.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
DIST_DIR="$REPO_ROOT/dist"
BUILD_IMAGE="${ARMS_DEB_BUILD_IMAGE:-debian:stable}"

case "${ARMS_DEB_ARCH:-$(uname -m)}" in
    amd64|x86_64) ARCH=amd64 ;;
    arm64|aarch64) ARCH=arm64 ;;
    *) echo "error: unsupported architecture '${ARMS_DEB_ARCH:-$(uname -m)}' (use amd64 or arm64)" >&2; exit 1 ;;
esac

if command -v docker >/dev/null 2>&1; then
    RUNTIME=docker
elif command -v podman >/dev/null 2>&1; then
    RUNTIME=podman
else
    echo "error: need docker or podman to build the .deb" >&2
    exit 1
fi

VERSION="$(python3 -c "import tomllib; print(tomllib.load(open('pyproject.toml','rb'))['project']['version'])" 2>/dev/null \
    || "$REPO_ROOT/.venv/bin/python" -c "import tomllib; print(tomllib.load(open('pyproject.toml','rb'))['project']['version'])")"

mkdir -p "$DIST_DIR"

# Always pass --platform: a local copy of the image may be for another
# architecture, left over from an earlier cross-build.
"$RUNTIME" run --rm \
    --platform "linux/$ARCH" \
    -v "$REPO_ROOT:/src:ro" \
    -v "$DIST_DIR:/out" \
    -e VERSION="$VERSION" \
    "$BUILD_IMAGE" \
    bash -euc '
        apt-get update -qq
        apt-get install -y -qq --no-install-recommends python3 python3-venv python3-pip >/dev/null

        ARCH="$(dpkg --print-architecture)"
        PKGROOT="/build/pkgroot"
        VENV_DIR="$PKGROOT/usr/lib/arms-tui/venv"

        mkdir -p "$PKGROOT/usr/bin" "$PKGROOT/usr/share/doc/arms-tui" "$PKGROOT/DEBIAN"

        # Copy the source into a writable dir: pip builds in-tree for local
        # paths and needs to write arms_tui.egg-info next to pyproject.toml,
        # but /src is mounted read-only.
        cp -r /src /build/src
        rm -rf /build/src/.git /build/src/.venv /build/src/dist /build/src/build /build/src/*.egg-info

        python3 -m venv --copies "$VENV_DIR"
        "$VENV_DIR/bin/pip" install --no-cache-dir --quiet /build/src

        # Keep the package small: drop bytecode caches and pip itself (not needed at runtime).
        find "$VENV_DIR" -name "__pycache__" -type d -exec rm -rf {} + 2>/dev/null || true
        "$VENV_DIR/bin/pip" uninstall -y --quiet pip setuptools wheel || true

        cat > "$PKGROOT/usr/bin/arms" <<EOF
#!/bin/sh
exec /usr/lib/arms-tui/venv/bin/python -m arms "\$@"
EOF
        chmod 755 "$PKGROOT/usr/bin/arms"

        install -m 755 /src/packaging/arms-dedicated "$PKGROOT/usr/bin/arms-dedicated"
        install -m 755 /src/packaging/postinst /src/packaging/prerm "$PKGROOT/DEBIAN/"
        install -m 644 /src/packaging/copyright "$PKGROOT/usr/share/doc/arms-tui/copyright"

        # 1.0.0rc1 becomes 1.0.0~rc1, which sorts before 1.0.0. Not in the file
        # name, because GitHub changes a ~ in there.
        sed -e "s/__VERSION__/${VERSION/rc/\~rc}/" -e "s/__ARCH__/$ARCH/" \
            /src/packaging/control.in > "$PKGROOT/DEBIAN/control"

        DEB_PATH="/out/arms-tui_${VERSION}_${ARCH}.deb"
        dpkg-deb --build --root-owner-group "$PKGROOT" "$DEB_PATH"
        chown --reference=/out "$DEB_PATH"
        echo "Built: $DEB_PATH"
    '

echo "Done. See $DIST_DIR/"
