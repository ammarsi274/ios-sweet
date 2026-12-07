#!/bin/bash
export MSYS_NO_PATHCONV=1
# Phase-3 proof run in TWRP (RAM only, nothing written to the phone's storage): the AIR Metal layer's test on the
# Adreno 512 (freedreno over KGSL), the same modules as the host checks, without RWA_SOFTWARE.
# Before it runs: WSL `bash air/air-a64-build.sh`, then copy air_metal_test and the five .bc files (from
# /root/fdk/air-host-work) into F:/Nokia-HackiOs/scratch/fdk/air/. From Git Bash with the phone in TWRP:
#   bash air/air-twrp.sh
set -u
IN=F:/Nokia-HackiOs/scratch/fdk/air
OUT=F:/Nokia-HackiOs/scratch/fdk/air-twrp-run-$(date +%Y%m%d-%H%M%S)
mkdir -p "$OUT"
adb shell 'mkdir -p /vendor/firmware /tmp/air'
for f in a530_pm4.fw a530_pfp.fw a512_zap.mdt a512_zap.b00 a512_zap.b01 a512_zap.b02; do
  adb push F:/Nokia-HackiOs/research/vendor-adreno/files/firmware/$f /vendor/firmware/ >/dev/null || exit 1
done
for f in air_metal_test phiconst.bc tid_store.bc fragpos.bc argbuf_set.bc argbuf_direct.bc; do
  adb push "$IN/$f" /tmp/air/ >/dev/null || exit 1
done
adb shell 'cd /tmp/air; chmod 755 air_metal_test; dmesg -c >/dev/null 2>&1
  export HOME=/tmp MESA_SHADER_CACHE_DISABLE=true
  # air_metal_test sets RWA_SOFTWARE=1 itself unless the environment has it (setenv overwrite 0): 0 = the GPU
  export RWA_SOFTWARE=0
  run() { n=$1; shift; ./air_metal_test "$@" > $n.out 2>&1; echo "exit=$?" >> $n.out; }
  run gpu-tid tid_store.bc
  run gpu-fragpos --draw fragpos.bc fragPos 125
  run gpu-drawargbuf --draw-argbuf argbuf_set.bc argbuf_direct.bc
  RWA_SOFTWARE=1 ./air_metal_test tid_store.bc > sw-tid.out 2>&1; echo "exit=$?" >> sw-tid.out'
for f in gpu-tid gpu-fragpos gpu-drawargbuf sw-tid; do adb pull /tmp/air/$f.out "$OUT/" >/dev/null; done
adb shell 'dmesg | grep -i -E "kgsl|adreno|gpu" | tail -60' > "$OUT/dmesg-kgsl.txt"
has() { grep -qE "$2" "$OUT/$1" && echo "PASS  $3" || echo "FAIL  $3"; }
has gpu-tid.out 'device is "FD512"' "GPU device opened: FD512 (phase 1's screen name), not softpipe"
has gpu-tid.out 'first six words 00000005 00000008 0000000b 0000000e 00000011 00000014' "compute on the Adreno: tid_store"
grep -A4 'pixel at (0, 0) of attachment 0' "$OUT/gpu-fragpos.out" | tr -s ' \n' ' ' | grep -q 'came back as: 0.5 0.5 0 1' \
  && echo "PASS  render on the Adreno: fragPos (0,0)" || echo "FAIL  render on the Adreno: fragPos (0,0)"
has gpu-drawargbuf.out '^draw-argbuf: 0 of [0-9]+ checks failed' "argument buffers on the Adreno"
has sw-tid.out 'first six words 00000005' "softpipe on the phone (control)"
for f in "$OUT"/*.out; do echo "---- $(basename "$f")"; tail -8 "$f"; done
echo "saved in $OUT"
