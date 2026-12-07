#!/bin/bash
export MSYS_NO_PATHCONV=1
# Phase-1 proof run in TWRP (RAM-booted, nothing written to the phone's storage):
# push the static fdkgsl_test to /tmp, run it on /dev/kgsl-3d0, pull its output, the PPM and
# the kernel log tail. Run from Git Bash on the PC with the phone in TWRP:
#   bash scratch/fdk-twrp.sh
set -u
OUT=F:/Nokia-HackiOs/scratch/fdk/twrp-run-$(date +%Y%m%d-%H%M%S)
mkdir -p "$OUT"
# TWRP mounts no vendor: put Nokia's GPU firmware (research/vendor-adreno, out of git) in TWRP's RAM /vendor/firmware
adb shell 'mkdir -p /vendor/firmware'
for f in a530_pm4.fw a530_pfp.fw a512_zap.mdt a512_zap.b00 a512_zap.b01 a512_zap.b02; do
  adb push F:/Nokia-HackiOs/research/vendor-adreno/files/firmware/$f /vendor/firmware/ >/dev/null || exit 1
done
adb push F:/Nokia-HackiOs/scratch/fdk/fdkgsl_test /tmp/fdkgsl_test >/dev/null || exit 1
adb shell 'chmod 755 /tmp/fdkgsl_test; dmesg -c >/dev/null 2>&1;
  HOME=/tmp MESA_SHADER_CACHE_DISABLE=true FD_MESA_DEBUG=msgs \
  /tmp/fdkgsl_test /dev/kgsl-3d0 > /tmp/fdkgsl.out 2>&1; echo "exit=$?" >> /tmp/fdkgsl.out'
adb pull /tmp/fdkgsl.out "$OUT/" >/dev/null
adb pull /tmp/fdkgsl.ppm "$OUT/" >/dev/null 2>&1
adb shell 'dmesg | grep -i -E "kgsl|adreno|gpu" | tail -60' > "$OUT/dmesg-kgsl.txt"
cat "$OUT/fdkgsl.out"
echo "saved in $OUT"
