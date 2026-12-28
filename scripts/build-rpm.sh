#!/usr/bin/env bash
# Build a self-contained Fedora RPM for ARMS: a private venv (Textual +
# arms) under /usr/lib/arms-tui, with a thin /usr/bin/arms launcher - the
# same vendored-dependency approach as scripts/build-deb.sh and
# scripts/build-arch.sh.
#
# Always builds inside a Fedora container (like build-deb.sh), so the
# venv's copied interpreter is ABI-matched to the Fedora release it
# targets. Override the release with ARMS_RPM_BUILD_IMAGE
# (e.g. fedora:41); the default is fedora:latest.
#
# Builds for this machine's architecture unless ARMS_RPM_ARCH says otherwise
# (x86_64 or aarch64). Building for another architecture runs the container
# under emulation, which needs QEMU registered with binfmt_misc.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
DIST_DIR="$REPO_ROOT/dist"
BUILD_IMAGE="${ARMS_RPM_BUILD_IMAGE:-fedora:latest}"

case "${ARMS_RPM_ARCH:-$(uname -m)}" in
    amd64|x86_64) PLATFORM=linux/amd64 ;;
    arm64|aarch64) PLATFORM=linux/arm64 ;;
    *) echo "error: unsupported architecture '${ARMS_RPM_ARCH:-$(uname -m)}' (use x86_64 or aarch64)" >&2; exit 1 ;;
esac

if command -v docker >/dev/null 2>&1; then
    RUNTIME=docker
elif command -v podman >/dev/null 2>&1; then
    RUNTIME=podman
else
    echo "error: need docker or podman to build the RPM" >&2
    exit 1
fi

VERSION="$(python3 -c "import tomllib; print(tomllib.load(open('$REPO_ROOT/pyproject.toml','rb'))['project']['version'])" 2>/dev/null \
    || "$REPO_ROOT/.venv/bin/python" -c "import tomllib; print(tomllib.load(open('$REPO_ROOT/pyproject.toml','rb'))['project']['version'])")"

mkdir -p "$DIST_DIR"

# Always pass --platform: a local copy of the image may be for another
# architecture, left over from an earlier cross-build.
"$RUNTIME" run --rm \
    --platform "$PLATFORM" \
    -v "$REPO_ROOT:/src:ro" \
    -v "$DIST_DIR:/out" \
    -e VERSION="$VERSION" \
    "$BUILD_IMAGE" \
    bash -euc '
        dnf install -y -q rpm-build python3 >/dev/null

        # Writable copy: pip builds in-tree for local paths and needs to
        # write arms_tui.egg-info next to pyproject.toml, but /src is read-only.
        cp -r /src /build-src
        rm -rf /build-src/.git /build-src/.venv /build-src/dist /build-src/build /build-src/*.egg-info
        export ARMS_SRC=/build-src
        export PIP_DISABLE_PIP_VERSION_CHECK=1

        # 1.0.0rc1 becomes 1.0.0~rc1, which sorts before 1.0.0.
        sed "s/__VERSION__/${VERSION/rc/\~rc}/" /build-src/packaging/arms-tui.spec.in > /build-src/packaging/arms-tui.spec

        rpmbuild -bb --quiet \
            --define "_topdir /rpmbuild" \
            /build-src/packaging/arms-tui.spec

        # Not in the file name, because GitHub changes a ~ in there.
        for rpm in /rpmbuild/RPMS/*/arms-tui-*.rpm; do
            name="$(basename "$rpm")"
            mv "$rpm" "/out/${name/\~/}"
        done
        chown --reference=/out /out/arms-tui-*.rpm
        echo "Built: $(ls /out/arms-tui-*.rpm)"
    '

echo "Done. See $DIST_DIR/"
