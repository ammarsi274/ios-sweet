#!/bin/bash
# Build the FP16 emulation core as a bare AArch64 (Cortex-A53, no FP16) blob and run the Unicorn comparison.
#   bash build.sh [N]
set -euo pipefail
D=$(cd "$(dirname "$0")" && pwd); S=$D/../../xnu/drg-fp16; O=${TMPDIR:-/tmp}/test-drg-fp16; mkdir -p $O
CF="--target=aarch64-none-elf -mcpu=cortex-a53 -O2 -ffreestanding -fno-builtin -nostdlib -fno-stack-protector -DDRG_FP16_TEST"
clang-21 $CF -c $S/drg_fp16_emul.c -o $O/c.o
clang-21 $CF -c -x assembler-with-cpp $S/drg_fp16_emul.s -o $O/s.o
ld.lld-21 --image-base=0x10000 -Ttext=0x10000 -e 0 $O/c.o $O/s.o -o $O/fp16.elf
# the emulator must contain no FP16 instruction itself
# (16-bit loads/stores, fcvt between h and s/d and element moves are ARMv8.0)
if llvm-objdump-21 -d --mattr=+fullfp16 $O/fp16.elf | grep -E '\b(h[0-9]+|\.[48]h)\b' |
   grep -v -E 'fcvt\s+(d|s)[0-9]+, h|fcvt\s+h[0-9]+, (d|s)|\s(ldr|str|ldur|stur|ldp|stp|ld1|st1|mov|dup|ins|umov|smov)\s'; then
	echo "FP16 instruction in the emulator itself"; exit 1
fi
python3 $D/run.py $O/fp16.elf "${1:-3000}"
