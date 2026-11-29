#!/usr/bin/env bash
set -euo pipefail

project="$(cd -- "$(dirname -- "$0")" && pwd)"
work="$(mktemp -d)"
trap 'rm -rf -- "$work"' EXIT
sharp="$work/arimaasharp"

echo 'Fetching Sharp2015 source...'
git clone --quiet https://github.com/lightvector/arimaasharp.git "$sharp"
git -C "$sharp" checkout --quiet --detach 5f336a7d5e1e9ed289d73e06d514aaea31ebdb07
# Apply modern GCC fixes in the temporary checkout.
git -C "$sharp" apply "$project/sharp-build.patch"

echo 'Building Sharp2015...'
"${CXX:-g++}" -std=c++11 -O3 -DNDEBUG -pthread \
    "$sharp"/{board,book,core,eval,learning,main,pattern,program,search,setups,test}/*.cpp \
    -o "$work/sharp2015"

echo 'Building the puzzle verifier...'
bash "$project/build-verifier.sh" "$sharp"
mv -- "$work/sharp2015" "$project/sharp2015"
