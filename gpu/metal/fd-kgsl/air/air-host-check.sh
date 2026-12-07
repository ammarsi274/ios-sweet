#!/bin/bash
# Phase 3 host proof: the seven checks of OneiOS air/host-test.sh (same commands, same expected strings), run
# by this script on our build (Mesa 5c23a0ad + fdk-air, softpipe, x86_64). OneiOS's script itself is not run.
B=${1:-/root/fdk/build-air-host}
T=/root/ext/OneiOS/userland/metal-amd/air/tests
W=/root/fdk/air-host-work; rm -rf $W; mkdir -p $W
TEST=$B/src/gallium/targets/air-metal/air_metal_test
AIR2NIR=$B/src/compiler/air/air2nir
for m in phiconst tid_store fragpos argbuf_set argbuf_direct; do
  llvm-as -o $W/$m.bc $T/$m.ll || { echo "llvm-as $m FAIL"; exit 1; }
done
fails=0
check() { if [ "$2" = 0 ]; then echo "PASS  $1: $3"; else echo "FAIL  $1: $3"; fails=$((fails+1)); fi; }
has() { grep -qE "$2" "$1"; echo $?; }
RWA_SOFTWARE=1 $AIR2NIR $W/phiconst.bc > $W/phiconst.out 2>&1
check frontend "$(has $W/phiconst.out 'phi b1: %[0-9]+, b2: %[0-9]+ \(0xffff\)')" "phiconst edge constant is 0xffff"
RWA_SOFTWARE=1 $TEST $W/tid_store.bc > $W/tid.out 2>&1
check compute "$(has $W/tid.out 'buffer 0 was written; first six words 00000005 00000008 0000000b 0000000e 00000011 00000014')" "tid_store writes 5 8 11 14 17 20"
check compute "$(has $W/tid.out 'execution width 32')" "threadExecutionWidth 32"
RWA_SOFTWARE=1 $TEST --draw $W/fragpos.bc fragPos 125 > $W/fragpos.out 2>&1
check render "$(grep -A4 'pixel at (0, 0) of attachment 0' $W/fragpos.out | tr -s ' \n' ' ' | grep -q 'came back as: 0.5 0.5 0 1'; echo $?)" "fragPos pixel (0,0) = 0.5 0.5 0 1"
RWA_SOFTWARE=1 $TEST --argbufs $W/argbuf_set.bc > $W/argbufs.out 2>&1
check argbufs "$(has $W/argbufs.out 'encodedLength 40 +alignment 8 +5 members')" "argbuf_set: 5 members, 40 bytes"
RWA_SOFTWARE=1 $TEST --draw-argbuf $W/argbuf_set.bc $W/argbuf_direct.bc > $W/drawargbuf.out 2>&1; rc=$?
check argbufs "$( [ $rc = 0 ] && has $W/drawargbuf.out '^draw-argbuf: 0 of [0-9]+ checks failed' || echo 1)" "$(grep -E 'checks failed' $W/drawargbuf.out | sed 's/^draw-argbuf: //')"
RWA_SOFTWARE=1 $TEST --surface > $W/surface.out 2>&1
check surface "$(has $W/surface.out 'surface sweep: 0 answers wrong')" "every IOSurface refusal named"
RWA_SOFTWARE=0 $TEST $W/tid_store.bc > $W/nogpu.out 2>&1
check no-gpu "$(has $W/nogpu.out 'has no GPU screen in it')" "no screen built in: device open fails with its sentence"
echo "fails=$fails"
for f in $W/*.out; do echo "---- $(basename $f) (last 6)"; tail -6 $f; done
