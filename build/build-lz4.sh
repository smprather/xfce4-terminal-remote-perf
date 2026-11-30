#!/bin/sh
# Static, position-independent lz4 1.10.0 for VTE: EL8 ships 1.8.3 and VTE 0.84 needs >= 1.9. It is
# linked into the private libvte, so nothing at run time depends on it.
#   build/container build/build-lz4.sh
# Output: build-out/el8/deps/{include/lz4*.h,lib/liblz4.a,lib/pkgconfig/liblz4.pc}
set -eu

root=$(cd "$(dirname "$0")/.." && pwd -P)
out="$root/build-out/el8"
src="$out/src/lz4-1.10.0"
deps="$out/deps"

rm -rf "$src"
mkdir -p "$out/src" "$deps"
tar -xzf "$root/build/cache/lz4-1.10.0.tar.gz" -C "$out/src"

make -C "$src/lib" -j"$(nproc)" liblz4.a CFLAGS='-O2 -fPIC'
make -C "$src/lib" install PREFIX="$deps" LIBDIR="$deps/lib" BUILD_SHARED=no CFLAGS='-O2 -fPIC'

echo "liblz4 $(PKG_CONFIG_PATH="$deps/lib/pkgconfig" pkg-config --modversion liblz4) static in $deps"
