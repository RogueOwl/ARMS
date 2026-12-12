#!/usr/bin/env bash
# Build a self-contained Arch package for ARMS: a private venv (Textual +
# arms) under /usr/lib/arms-tui, with a thin /usr/bin/arms launcher - the
# same vendored-dependency approach as scripts/build-deb.sh, built with
# makepkg directly on this host instead of in a container (Arch is rolling,
# so there's no "release" to ABI-match against; building on the target
# machine's own toolchain is the normal thing to do here).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
DIST_DIR="$REPO_ROOT/dist"
PACKAGING_DIR="$REPO_ROOT/packaging"

if [[ "$(id -u)" -eq 0 ]]; then
    echo "error: do not run this as root - makepkg refuses to run as root" >&2
    exit 1
fi

for tool in makepkg fakeroot python; do
    command -v "$tool" >/dev/null 2>&1 || {
        echo "error: $tool not found (install the 'base-devel' group)" >&2
        exit 1
    }
done

VERSION="$(python3 -c "import tomllib; print(tomllib.load(open('$REPO_ROOT/pyproject.toml','rb'))['project']['version'])")"

sed "s/__VERSION__/$VERSION/" "$PACKAGING_DIR/PKGBUILD.in" > "$PACKAGING_DIR/PKGBUILD"

mkdir -p "$DIST_DIR"

(cd "$PACKAGING_DIR" && makepkg -f --noconfirm)

mv "$PACKAGING_DIR"/arms-tui-*.pkg.tar.* "$DIST_DIR/"
rm -rf "$PACKAGING_DIR/src" "$PACKAGING_DIR/pkg" "$PACKAGING_DIR/PKGBUILD"

echo "Done. See $DIST_DIR/"
