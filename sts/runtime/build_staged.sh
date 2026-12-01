#!/usr/bin/env bash
# Compile staged_runner (runtime/staged/*.cpp) against the private QuEST build, running
# build_quest.sh first if libQuEST is missing. QuEST's own source tree is untouched.
#
# Usage: ./build_staged.sh [path/to/QuEST]         (default: ../../QuEST relative to this script)
# Result: build/quest-linux/staged_runner
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
QUEST_SRC="$(cd "${1:-$HERE/../../QuEST}" && pwd)"
BUILD="$HERE/build/quest-linux"

if ! ls "$BUILD"/libQuEST*.so >/dev/null 2>&1; then
    "$HERE/build_quest.sh" "$QUEST_SRC"
fi

LIB_DIR="$(dirname "$(ls "$BUILD"/libQuEST*.so | head -1)")"
g++ -O3 -march=native -std=c++17 -fopenmp -pthread \
    -I "$QUEST_SRC/quest/include" -I "$BUILD/quest/include" -I "$QUEST_SRC" -I "$BUILD" \
    "$HERE/staged/qplan.cpp" "$HERE/staged/chunk_store.cpp" "$HERE/staged/window.cpp" \
    "$HERE/staged/staged_runner.cpp" -o "$BUILD/staged_runner" \
    -L "$LIB_DIR" -lQuEST -Wl,-rpath,"$LIB_DIR"

echo "built $BUILD/staged_runner"
