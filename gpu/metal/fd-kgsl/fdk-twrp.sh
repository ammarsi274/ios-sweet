#!/bin/bash
# Phase-1 proof run in TWRP (RAM-booted, nothing written to the phone's storage):
# push the static fdkgsl_test to /tmp, run it on /dev/kgsl-3d0, pull its output, the PPM and
# the kernel log tail. Run from Git Bash on the PC with the phone in TWRP:
#   bash scratch/fdk-twrp.sh
set -u
OUT=/f/Nokia-HackiOs/scratch/fdk/twrp-run-$(date +%Y%m%d-%H%M%S)
mkdir -p "$OUT"
adb push /f/Nokia-HackiOs/scratch/fdk/fdkgsl_test /tmp/fdkgsl_test >/dev/null || exit 1
adb shell 'chmod 755 /tmp/fdkgsl_test; dmesg -c >/dev/null 2>&1;
  HOME=/tmp MESA_SHADER_CACHE_DISABLE=true FD_MESA_DEBUG=msgs \
  /tmp/fdkgsl_test /dev/kgsl-3d0 > /tmp/fdkgsl.out 2>&1; echo "exit=$?" >> /tmp/fdkgsl.out'
adb pull /tmp/fdkgsl.out "$OUT/" >/dev/null
adb pull /tmp/fdkgsl.ppm "$OUT/" >/dev/null 2>&1
adb shell 'dmesg | grep -i -E "kgsl|adreno|gpu" | tail -60' > "$OUT/dmesg-kgsl.txt"
cat "$OUT/fdkgsl.out"
echo "saved in $OUT"
