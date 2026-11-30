#!/bin/sh
# The whole candidate build, in order: static lz4, the private VTE 0.84.2, xfce4-terminal 1.0.4.
# Run build/fetch-sources once first (on the host, with network); then:
#   build/container build/build-all.sh
set -eu

here=$(cd "$(dirname "$0")" && pwd -P)
"$here/build-lz4.sh"
"$here/build-vte.sh"
"$here/build-xfce4-terminal.sh"
