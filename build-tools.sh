#!/usr/bin/env bash
set -euo pipefail

project="$(cd -- "$(dirname -- "$0")" && pwd)"
work="$(mktemp -d)"
trap 'rm -rf -- "$work"' EXIT
sharp="$work/arimaasharp"

echo 'Fetching Sharp2015 source...'
git clone --quiet --depth 1 --branch analysis-cache-2026-11-29 \
    https://github.com/samtcifihi/arimaasharp.git "$sharp"

echo 'Building Sharp2015...'
"${CXX:-g++}" -std=c++11 -O3 -DNDEBUG -pthread \
    "$sharp"/{board,book,core,eval,learning,main,pattern,program,search,setups,test}/*.cpp \
    -o "$work/sharp2015"

echo 'Building the puzzle verifier...'
bash "$project/build-verifier.sh" "$sharp"
mv -- "$work/sharp2015" "$project/sharp2015"
