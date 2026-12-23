#!/usr/bin/env bash
# Apple silicon host. Only the standalone simulation dependencies are needed.
set -euo pipefail
src="$(cd "$(dirname "$0")" && pwd)"
tools="$(cd "$src/../../.dev/rv" && pwd)"
[[ "$(uname -sm)" == "Darwin arm64" && -f /opt/homebrew/opt/gmp/include/gmp.h ]] ||
  { echo "This helper requires Apple silicon and Homebrew GMP."; exit 1; }
mkdir -p "$tools/fs-kit"
cd "$tools/fs-kit"
if [[ ! -d fs/sim ]]; then
  work="$(mktemp -d ./src.XXXXXXXX)"
  gh api repos/firesim/firesim/tarball/e1bdea8bb042b900995436ecc3d7c44100eb9da0 |
    tar xzf - -C "$work" --strip-components=1 '*/sim'
  for row in chipsalliance/rocket-chip:1b9f43352c7fd6e4e81cb244b422f6c605ffd3df \
    ucb-bar/berkeley-hardfloat:26f00d00c3f3f57480065e02bfcfde3d3b41ec51 \
    chipsalliance/cde:2bcaeae2b9914bd25497ce3c6fa62dc5ca80e09f \
    chipsalliance/diplomacy:a042ff6df083624ceba471367d4292c91b43f7e6; do
    repo=${row%:*}
    gh api "repos/$repo/tarball/${row#*:}" | tar xzf - -C "$work/sim/${repo#*/}" --strip-components=1
  done
  mv "$work" fs
fi
if [[ ! -x java17/Contents/Home/bin/java ]]; then
  gh api repos/adoptium/temurin17-binaries/releases/assets/766021290 -H 'Accept: application/octet-stream' > jdk.tar.gz
  echo "2a88ccb044a8fb00957be93245da6357c11b55717511509d147cbcc5d93b2109  jdk.tar.gz" | shasum -a 256 -c -
  mkdir -p java17
  tar xzf jdk.tar.gz -C java17 --strip-components=1
fi
if [[ ! -x fs-tools/bin/make ]]; then
  "$tools/env/bin/python" -m pip install --target fs-tools gnumake==4.4.1
fi
cat > maven <<'EOF'
[repositories]
local
maven-central: https://repo.maven.apache.org/maven2
sbt-plugins: https://scala.jfrog.io/artifactory/api/download/sbt-plugin-releases/, [organization]/[module]/(scala_[scalaVersion]/)(sbt_[sbtVersion]/)[revision]/[type]s/[artifact](-[classifier]).[ext]
EOF

# Full verification also needs this classpath, before any metasimulation.
bash "$src/metasim.sh" --classpath
