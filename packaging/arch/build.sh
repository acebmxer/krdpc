#!/bin/sh
# Runs inside the Arch Linux container (see scripts/build_package.sh).
set -eu
pacman -Syu --noconfirm --needed base-devel python-build python-installer python-setuptools \
    python-wheel git patch meson gcc pkgconf wayland wayland-protocols cairo pango dbus libxkbcommon \
    libdecor >/dev/null
# The WSL window frame (issue #28), built for the libdecor this image ships.
sh /packaging/libdecor/build-plugin.sh "$(pacman -Q libdecor | cut -d' ' -f2 | cut -d- -f1)" /work/plugin
useradd -m builder
runuser -u builder -- env VERSION="$VERSION" BETA="$BETA" sh /packaging/arch/as-builder.sh
cp /home/builder/pkg/krdpc-*.pkg.tar.zst /out/
chmod a+r /out/krdpc-*
