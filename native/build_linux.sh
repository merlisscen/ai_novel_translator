#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SRC="$SCRIPT_DIR/glossary_filter.cpp"

if [[ "$(uname -s)" == "Darwin" ]]; then
    OUT="$SCRIPT_DIR/../glossary_filter.dylib"
else
    OUT="$SCRIPT_DIR/../glossary_filter.so"
fi

echo "Building $OUT..."
g++ -O3 -std=c++17 -Wall -Wextra -fPIC -shared -pthread -o "$OUT" "$SRC"
echo "Successfully built: $OUT"
