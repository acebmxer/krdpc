#!/bin/sh
# Runs inside the Debian container (see scripts/build_package.sh).
set -eu
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq
apt-get install -y -qq dpkg-dev git patch meson ninja-build gcc libwayland-dev wayland-protocols \
    libcairo2-dev libpango1.0-dev libdbus-1-dev libxkbcommon-dev libdecor-0-0 >/dev/null
# The WSL window frame (issue #28), built for the libdecor this image ships.
sh /packaging/libdecor/build-plugin.sh \
    "$(dpkg-query -W -f='${source:Upstream-Version}' libdecor-0-0)" /work/plugin
useradd -m builder
runuser -u builder -- env VERSION="$VERSION" BETA="$BETA" sh /packaging/deb/as-builder.sh
cp /home/builder/krdpc_*.deb /out/
chmod a+r /out/krdpc_*
