#!/usr/bin/env bash
# A standalone Golden Gate build in the local FireSim tool tree. No manager or cloud.
set -euo pipefail
tools="$(cd "$(dirname "$0")/../../.dev/rv" && pwd -P)"
kit="$tools/fs-kit"
[[ -f "$kit/fs/sim/Makefile" ]] || { echo 'Run bash scripts/riscv/setup-firesim.sh first'; exit 1; }
export JAVA_HOME="$kit/java17/Contents/Home"
export PATH="$JAVA_HOME/bin:$kit/fs-tools/bin:$tools/env/bin:$PATH"
export FIRESIM_ENV_SOURCED=1 COURSIER_CACHE="$kit/fs-cache" COURSIER_REPOSITORIES=https://repo.maven.apache.org/maven2
export JAVA_TOOL_OPTIONS="-Xmx6G -Xss8M -XX:ActiveProcessorCount=6 -Dsbt.override.build.repos=true -Dsbt.repository.config=$kit/maven -Dsbt.supershell=false -Dsbt.color=false"
export CPLUS_INCLUDE_PATH="/opt/homebrew/opt/gmp/include${CPLUS_INCLUDE_PATH:+:$CPLUS_INCLUDE_PATH}"
export LIBRARY_PATH="/opt/homebrew/opt/gmp/lib${LIBRARY_PATH:+:$LIBRARY_PATH}"
export VERILATOR="verilator-cli --main --timing --cc --exe"
if [[ "${1:-}" == --classpath ]]; then
  cd "$kit/fs/sim"
  make TARGET_PROJECT=examples DESIGN=SimpleCounter TARGET_CONFIG=NoConfig PLATFORM=f2 PLATFORM_CONFIG=F2Config firesim-main-classpath
else
  exec python3 -Bu "${1:?Supply the design bundle directory}/firesim.py" run-verilator --checkout "$kit/fs"
fi
