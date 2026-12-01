#!/bin/bash
# Read the kernel log that patch 0928 writes into userdata (bsd/dev/drg_emmc.c klog_write), with the phone in
# TWRP (RAM boot), from Git Bash. Read-only on the phone.
#   tools/drg-klog-pull.sh [OUT.txt] [MIB]     defaults: logs/klog-<time>.txt, 40960 (boot-arg drgklog)
# Area: userdata + MIB MiB. Sector 0 = {"DRGKLOG1", u64 console total, u32 bytes stored, u32 seq, u64 mach time},
# then the newest <= 1 MiB of the console, oldest first.
set -euo pipefail
OUT=${1:-/f/Nokia-HackiOs/logs/klog-$(date +%Y%m%d-%H%M%S).txt}
MIB=${2:-40960}
RAW=${OUT%.txt}.raw
DEV=$(MSYS_NO_PATHCONV=1 adb shell 'readlink -f /dev/block/bootdevice/by-name/userdata' | tr -d '\r')
MSYS_NO_PATHCONV=1 adb exec-out "dd if=$DEV bs=1048576 skip=$MIB count=2 2>/dev/null" > "$RAW"
python - "$RAW" "$OUT" <<'PY'
import struct, sys
b = open(sys.argv[1], 'rb').read()
if len(b) < 512 or b[:8] != b'DRGKLOG1':
    sys.exit(f'no DRGKLOG1 header ({len(b)} bytes read, starts {b[:8]!r})')
total, n, seq, t = struct.unpack_from('<QIIQ', b, 8)
if 512 + n > len(b):
    sys.exit(f'header says {n} bytes but only {len(b) - 512} were read')
open(sys.argv[2], 'wb').write(b[512:512 + n])
print(f'seq {seq}, console total {total} bytes, stored {n} (from byte {total - n}), mach time {t:#x} -> {sys.argv[2]}')
PY
