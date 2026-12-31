#!/bin/sh
# Builds krdpc's window-frame plugin: libdecor's own "cairo" frame with the drop shadow
# painted almost invisible, which also maximizes the window titled as KRDPC_MAXIMIZE
# says (no-shadow.patch). Under WSL, WSLg leaves a stale copy of the shadow on screen after the
# SDL client's window is maximized or resized (issue #28), and the client cannot open a
# window maximized (#37). It also keeps the title bar as wide as the window, and gives the
# window the size in KRDPC_RESTORE when it is un-maximized (#38).
#
#   build-plugin.sh <libdecor version> <out-dir>
#
# Runs inside each package build container (see packaging/<format>/build.sh), which has
# installed git, patch, meson, ninja, a C compiler and libdecor's build libraries. The
# version is the one the distro ships, so the plugin matches the libdecor it will be
# loaded by. The result is <out-dir>/libdecor-cairo.so.
set -eu
version=$1
out=$2
here=$(cd "$(dirname "$0")" && pwd)
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
git clone -q --depth 1 --branch "$version" https://gitlab.freedesktop.org/libdecor/libdecor.git "$work/src"
cd "$work/src"
patch -p1 <"$here/no-shadow.patch"
meson setup build -Dgtk=disabled -Ddemo=false -Dbuildtype=release >/dev/null
# Installed into a scratch folder: the file in the build folder has a search path into it.
meson install -C build --destdir "$work/dest" >/dev/null
mkdir -p "$out"
install -m 0755 "$(find "$work/dest" -name libdecor-cairo.so | head -1)" "$out/libdecor-cairo.so"
