#!/usr/bin/env bash
# Build the QuEST API recorder (build/libquest_recorder.a) and the example build/qft.
# Needs the configured QuEST header build/quest-linux/quest/include/config.h, made by
# ../build_quest.sh (so the recorder sees the same FLOAT_PRECISION as the runner).
#
# Record any QuEST program by linking it against the recorder instead of libQuEST:
#   cc prog.c $(./build_recorder.sh --cflags) build/libquest_recorder.a -lstdc++ -lm -o prog
#   QOPS_OUT=prog.qops ./prog
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
QUEST_SRC="$(cd "$HERE/../../../QuEST" && pwd)"
QUEST_BUILD="$HERE/../build/quest-linux"
BUILD="$HERE/build"
CFLAGS="-I$QUEST_SRC -I$QUEST_SRC/quest/include -I$QUEST_BUILD -I$QUEST_BUILD/quest/include"

if [ "${1:-}" = "--cflags" ]; then echo "$CFLAGS"; exit 0; fi
if [ ! -f "$QUEST_BUILD/quest/include/config.h" ]; then
    echo "missing $QUEST_BUILD/quest/include/config.h: run ../build_quest.sh first" >&2
    exit 1
fi

mkdir -p "$BUILD"
g++ -O2 -std=c++17 -Wall -Wextra -Wmissing-declarations $CFLAGS -c "$HERE/recorder.cpp" -o "$BUILD/recorder.o"
ar rcs "$BUILD/libquest_recorder.a" "$BUILD/recorder.o"
cc -O2 -Wall $CFLAGS "$HERE/examples/qft.c" "$BUILD/libquest_recorder.a" -lstdc++ -lm -o "$BUILD/qft"
echo "built $BUILD/libquest_recorder.a and $BUILD/qft"
