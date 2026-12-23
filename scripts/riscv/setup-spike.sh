#!/usr/bin/env bash
# Build standalone Spike locally. The reference uses no boot ROM, debugger or host devices.
set -euo pipefail
root="$(cd "$(dirname "$0")/../.." && pwd)/.dev/rv/spike"
mkdir -p "$root"
cd "$root"
work="$(mktemp -d "$root/build.XXXXXXXX")"
trap 'rm -rf "$work"' EXIT
jobs="${JOBS:-6}"
revision=df96bd60098cdc0a14413e07d33ea15ed4fd2b9a

source_archive() {
  local name="$1" repo="$2" ref="$3" sha="$4" dest="$5"
  if [[ ! -f "$name.tar.gz" ]]; then
    gh api --hostname github.com "repos/$repo/tarball/$ref" > "$work/$name.tar.gz"
    echo "$sha  $work/$name.tar.gz" | shasum -a 256 -c -
    mv "$work/$name.tar.gz" "$name.tar.gz"
  else
    echo "$sha  $name.tar.gz" | shasum -a 256 -c -
  fi
  mkdir -p "$work/$dest"
  tar xf "$name.tar.gz" --strip-components=1 -C "$work/$dest"
}

source_archive spike riscv-software-src/riscv-isa-sim "$revision" \
  244b193bae9ed18b7c2be30d11be036bc85cfecc21ea5bdee2b9c55d36f3eb4c src
# Use the SoftFloat gitlink from that Spike commit.
source_archive softfloat ucb-bar/berkeley-softfloat-3 afdc157e71f0d97508301ac0965defead49c679b \
  02b322d0990bccf8c63d1aeabf9d32f43edcdd3f5142139d0bec3804e3d33406 src/berkeley-softfloat-3
# Spike's configure requires dtc even for --disable-dtb.
source_archive dtc dgibson/dtc 2d10aa2afe35527728db30b35ec491ecb6959e5c \
  5714a50807870d7af53ec55d67405df3134f1da2fc2c169abc7e374e10fbbe5b dtc

build_id() {
  printf '%s %s\n' "$revision" "$(shasum -a 256 spike | cut -d' ' -f1)"
}

# Reuse the local build only while its source revision and executable still match.
if [[ -x spike && -f build.txt && "$(cat build.txt)" == "$(build_id)" ]]; then
  ./spike --help > "$work/help.txt" 2>&1
  head -1 "$work/help.txt"
  exit 0
fi

cd "$work"
make -C dtc -j"$jobs" NO_YAML=1 NO_VALGRIND=1 NO_PYTHON=1 localver_scm= \
  EXTRA_CFLAGS=-Wno-unknown-warning-option dtc
mkdir build
cd build
PATH="$work/dtc:$PATH" CFLAGS="-O1 -g0 -Wno-error" CXXFLAGS="-O1 -g0 -Wno-error" \
  ../src/configure --prefix="$root" --without-boost --without-boost-asio --without-boost-regex
make -s -j"$jobs" spike
./spike --help > help.txt 2>&1
head -1 help.txt
build_id > build.txt
mv spike "$root/spike"
mv build.txt "$root/build.txt"
