#!/bin/sh
# VTE 0.84.2 (vte/) for xfce4-terminal: GTK3 only, installed as a private library under
# build-out/el8/root/lib64/xfce4-terminal, where only the terminal's RUNPATH reaches it. Offline: the
# wrap tarballs come from build/cache (build/fetch-sources), lz4 from build-lz4.sh.
#   build/container build/build-vte.sh [--configure-only]
set -eu

root=$(cd "$(dirname "$0")/.." && pwd -P)
out="$root/build-out/el8"
build="$out/vte"
configure_only=0
if [ "${1:-}" = "--configure-only" ]; then
    configure_only=1
fi

# VTE needs g++ >= 12 (gnu++23). The enable script reads unset variables, hence set +u around it.
set +u
. /opt/rh/gcc-toolset-14/enable
set -u

mkdir -p "$root/vte/subprojects/packagecache"
for f in fast_float-8.1.0.tar.gz fmt-12.1.0.tar.gz simdutf-8.2.0.tar.gz; do
    cp -p "$root/build/cache/$f" "$root/vte/subprojects/packagecache/$f"
done

export PKG_CONFIG_PATH="$out/deps/lib/pkgconfig"

reconfigure=""
if [ -f "$build/meson-private/coredata.dat" ]; then
    reconfigure="--reconfigure"
fi
# shellcheck disable=SC2086
meson setup $reconfigure "$build" "$root/vte" \
    --prefix="$out/root" --libdir=lib64/xfce4-terminal --buildtype=release --wrap-mode=nodownload \
    -Dgtk3=true -Dgtk4=false -Dgir=false -Dvapi=false -Dglade=false -Ddocs=false -Dapp=false -D_systemd=false \
    -Da11y=true -Dfribidi=true -Dgnutls=true -Dicu=true
if [ "$configure_only" = 1 ]; then
    exit 0
fi

ninja -C "$build"
ninja -C "$build" install
