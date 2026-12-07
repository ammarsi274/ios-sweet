#!/bin/bash
bash /mnt/f/Nokia-HackiOs/scratch/mk-ios-sysroot.sh || exit 1
R=/root/fdk/ios-sysroot
T="--target=arm64-apple-ios16.0 -isysroot $R"
echo "== C"
clang-21 $T -fsyntax-only -Wno-nullability-completeness \
  /mnt/f/Nokia-HackiOs/scratch/ios-sysroot-probe.c 2>&1 | grep -E "error|fatal|warning" | head -20
echo "== C++"
clang++-21 $T -std=c++17 -nostdinc++ -isystem $R/usr/include/c++/v1 -fsyntax-only -Wno-nullability-completeness \
  /mnt/f/Nokia-HackiOs/scratch/ios-sysroot-probe.cpp 2>&1 | grep -E "error|fatal|warning" | head -20
echo probe-done
