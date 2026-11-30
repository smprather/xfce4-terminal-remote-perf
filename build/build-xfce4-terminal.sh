#!/bin/sh
# xfce4-terminal 1.0.4 (the xfce4-terminal-1.0.4/ tree) against the private VTE: a VPATH build in
# build-out/el8/xfce4-terminal with EL8's own gcc, installed into build-out/el8/root. The binary
# finds libvte-2.91.so.0 through RUNPATH=$ORIGIN/../lib64/xfce4-terminal, never the system's.
#   build/container build/build-xfce4-terminal.sh
set -eu

root=$(cd "$(dirname "$0")/.." && pwd -P)
out="$root/build-out/el8"
build="$out/xfce4-terminal"
prefix="$out/root"
runpath='$ORIGIN/../lib64/xfce4-terminal'

# Our VTE, not EL8's vte291-devel (0.52).
export PKG_CONFIG_PATH="$prefix/lib64/xfce4-terminal/pkgconfig:$out/deps/lib/pkgconfig"
echo "building against vte-2.91 $(pkg-config --modversion vte-2.91)"

mkdir -p "$build"
cd "$build"
if [ ! -f Makefile ]; then
    # \$$ORIGIN: make turns $$ into $, and the backslash keeps the recipe's shell from expanding it.
    "$root/xfce4-terminal-1.0.4/configure" --prefix="$prefix" --libdir="$prefix/lib64" \
        LDFLAGS='-Wl,-rpath,\$$ORIGIN/../lib64/xfce4-terminal -Wl,--enable-new-dtags'
fi
make -j"$(nproc)"
make install

got=$(readelf -d "$prefix/bin/xfce4-terminal" | sed -n 's/.*(RUNPATH).*\[\(.*\)\]/\1/p')
if [ "$got" != "$runpath" ]; then
    echo "build-xfce4-terminal: RUNPATH is '$got', wanted '$runpath'" >&2
    exit 1
fi
echo "xfce4-terminal installed in $prefix (RUNPATH $got)"
