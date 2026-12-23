#!/usr/bin/env bash
# Synthesis only. No system packages, vendor kits or changes to the proof environment.
set -euo pipefail
root="$(cd "$(dirname "$0")/../.." && pwd)/.dev/rv/physical"
mkdir -p "$root/nangate45/lib"
cd "$root"

if [[ ! -x env/bin/python ]]; then python3 -m venv env; fi
env/bin/python -m pip install --disable-pip-version-check --no-cache-dir --only-binary=:all: \
  hammer-vlsi==1.2.0 numpy==1.26.4 pydantic==1.10.27 PyYAML==6.0.5 \
  ruamel.yaml==0.17.40 ruamel.yaml.clib==0.2.15 typing-extensions==4.16.0 \
  yowasp-yosys==0.72.0.0.post1310 yowasp-runtime==1.96 wasmtime==47.0.1 \
  click==8.5.1 platformdirs==4.16.0

ref=df44b09f7fa26c05714b9670d860253315c9145d
platform=repos/The-OpenROAD-Project/OpenROAD-flow-scripts/contents/flow/platforms
fetch_view() {
  local file="$1" sha="$2"
  if [[ -f "$file" ]]; then
    echo "$sha  $file" | shasum -a 256 -c -
    return
  fi
  gh api --hostname github.com -H 'Accept: application/vnd.github.raw+json' \
    "$platform/$file?ref=$ref" > "$file.part"
  echo "$sha  $file.part" | shasum -a 256 -c -
  mv "$file.part" "$file"
}
fetch_view nangate45/LICENSE 0d542e0c8804e39aa7f37eb00da5a762149dc682d7829451287e11b938e94594
fetch_view nangate45/lib/NangateOpenCellLibrary_typical.lib 8d540a4d4cf6d09d27c87ad067857a9c0c2eeb023ab7a56e058cd3113db4e9b1
YOWASP_CACHE_DIR="$root/cache" YOWASP_MOUNT="/lib=$root/nangate45/lib" env/bin/yowasp-yosys -V
