#!/bin/sh
set -eu
root=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
cd "$root"
git submodule update --init --recursive
export PATH="$HOME/.cargo/bin:$PATH"
export CARGO_HOME="${CARGO_HOME:-$HOME/.cargo}"
export CARGO_BUILD_JOBS="${CARGO_BUILD_JOBS:-4}"
cd source
sh scripts/build-lava89lib.sh
mkdir -p "$root/dist"
npm pack ./lib/dist --pack-destination "$root/dist"
