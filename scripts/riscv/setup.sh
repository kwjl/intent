#!/usr/bin/env bash
# Optional host-specific provisioning. Everything here lives under .dev/rv.
set -euo pipefail
[[ "$(uname -sm)" == "Darwin arm64" ]] || { echo "This helper targets Apple silicon"; exit 1; }
for tool in gh java python3 zstd shasum curl c++ make z3; do command -v "$tool" >/dev/null; done
root="$(cd "$(dirname "$0")/../.." && pwd)/.dev/rv"
mkdir -p "$root"
cd "$root"

verify() {
  echo "$1  $2" | shasum -a 256 -c -
}

lean="lean-4.29.0-darwin_aarch64"
if [[ ! -f "$lean.tar.zst" ]]; then
  gh release download v4.29.0 -R github.com/leanprover/lean4 -p "$lean.tar.zst"
fi
verify 74309b8f2312f0e8608e0281fd47b08d213bcd53f3c2099fcd10ce3a1a46f0c8 "$lean.tar.zst"
if [[ ! -x "$lean/bin/lean" ]]; then zstd -dc "$lean.tar.zst" | tar xf -; fi
sail="sail-riscv-Mac-arm64"
if [[ ! -f "$sail.tar.gz" ]]; then
  gh release download 0.17.1 -R github.com/riscv/sail-riscv -p "$sail.tar.gz"
fi
verify d4cb62003cac4e4b6771ea60477dc8d68ba0844e0afacb12ba1466bb9d801f3b "$sail.tar.gz"
if [[ ! -x "$sail/bin/sail_riscv_sim" ]]; then tar xf "$sail.tar.gz" "$sail/bin"; fi

model_source() {
  local dir="$1" repo="$2" ref="$3" sha="$4"
  if [[ ! -f "$dir.tar.gz" ]]; then
    gh api --hostname github.com "repos/$repo/tarball/$ref" > "$dir.tar.gz"
  fi
  verify "$sha" "$dir.tar.gz"
  if [[ ! -d "$dir" ]]; then
    mkdir "$dir"
    tar xf "$dir.tar.gz" --strip-components=1 -C "$dir"
  fi
}
model_source model opencompl/sail-riscv-lean 51c635c460125ac87955d061fcd902ce03b8011f 14714e339b6c39aa0e0d1e63ceef4cc810a47d7988ce91f9a1ae1966acdf01c5
model_source saillean rems-project/lean-sail 079463134b9c50450b8393e1566a09fc492a34d9 c61fb0a273d930151cf921e415be80b9f58246013f2c19fce55dc7033012154b
# Resolve the same pinned Lean runtime locally. Leave the generated sources intact.
if ! grep -q '^path = "../saillean"' model/lakefile.toml; then
  sed -i.bak -e '/^git =/c\
path = "../saillean"
' -e '/^rev =/d' model/lakefile.toml
fi
export PATH="$root/$lean/bin:$PATH"
(cd model && lake update)
if [[ ! -f scala-cli.jar ]]; then
  curl -fsSL https://repo.maven.apache.org/maven2/org/virtuslab/scala-cli/cliBootstrapped/1.9.1/cliBootstrapped-1.9.1.jar -o scala-cli.jar
fi
verify 0e0e175648d4a1c879b2debccb1566930f42259de64b5103f7961e21fcde43a0 scala-cli.jar
if [[ ! -x env/bin/python ]]; then python3 -m venv env; fi
env/bin/python -m pip install --disable-pip-version-check --cache-dir "$root/pip-cache" \
  verilator==5.54.0 systemc==3.0.2.1 yowasp-yosys==0.72.0.0.post1310 yowasp-runtime==1.96 wasmtime==47.0.1
