#!/usr/bin/env bash
set -euo pipefail

if [[ $# != 1 ]]; then
    echo "Usage: bash build-verifier.sh PATH_TO_ARIMAASHARP" >&2
    exit 2
fi

project="$(cd -- "$(dirname -- "$0")" && pwd)"
sharp="$(cd -- "$1" && pwd)"
"${CXX:-g++}" -std=c++11 -O3 -DNDEBUG -ffunction-sections -fdata-sections \
    -I "$sharp" "$project/verify.cpp" "$sharp"/board/*.cpp "$sharp"/core/*.cpp \
    -Wl,--gc-sections -o "$project/arimaa-verify"
