#!/bin/bash
# iOS 27 boot image #1 (run in WSL as root): kernel xnu-12377.121.6 DRG (CI run 46380903928, patches-12377),
# ADT = mkadt.py --board drg --ios27 (iPhone 11 / N104AP identity and /product, Nokia nodes unchanged),
# boot-args = #65's (all handled by the ported series), shim = #65's build (hardware tests off).
#   drg-make-boot27.sh KERNEL [N]   (N = build number, default 1; #2 = 256-byte random-seed)
# DRG_SILVER=1: a 4 KB-page kernel (patch 0944) on all 8 cores: ADT --cpus8 (Silver CPU0 first), cpus=8, and the
# shim built with DRG_BOOT_SILVER (XNU starts on Silver CPU0, no Gold handoff). DRG_XARGS: boot-args appended.
set -euo pipefail
REPO=/mnt/f/Nokia-HackiOs/ios-sweet
OUT=$REPO/shim/out-drg
KERNEL=${1:?usage: drg-make-boot27.sh KERNEL}
N=${2:-1}
W=/root/boot27-$N
rm -rf $W && mkdir -p $W
echo "kernel: $(sha256sum "$KERNEL" | cut -c1-64)"
grep -aqF 'xnu-12377.121.6' "$KERNEL" || { echo "error: not an xnu-12377 kernel" >&2; exit 1; }
CMD=$(python3 - $OUT/payload-boot65.bin <<'PY'
import sys
b = open(sys.argv[1], 'rb').read()
print(b[0x48:0x48 + 608].split(b'\0')[0].decode())
PY
)
case "$CMD" in *drgusb=2*) ;; *) echo "error: #65 boot-args without drgusb=2" >&2; exit 1;; esac
SILVER=${DRG_SILVER:-0}
if [ "$SILVER" = 1 ]; then
	case "$CMD" in *cpus=*) CMD=$(printf '%s' "$CMD" | sed -E 's/(^| )cpus=[0-9]+/\1cpus=8/');; *) CMD="$CMD cpus=8";; esac
	ADT_CPUS=--cpus8; SHIM_SILVER=-DDRG_BOOT_SILVER
else
	ADT_CPUS=; SHIM_SILVER=
fi
[ -n "${DRG_XARGS:-}" ] && CMD="$CMD $DRG_XARGS"   # extra boot-args (#21: vm_compression_limit for the 4 KB kernel)
echo "boot-args: $CMD"
python3 $REPO/tools/mkadt.py $W/adt.bin --board drg --ios27 $ADT_CPUS
python3 $REPO/tools/mkadt.py $W/adt-dump.bin --board drg --ios27 --dump | grep -E "^  (compatible|model|target)"
python3 $REPO/tools/mkpayload.py "$KERNEL" $W/adt.bin $OUT/payload-ios27-$N.bin --board drg --cmdline "$CMD"
python3 - $OUT/payload-ios27-$N.bin "$CMD" <<'PY'
import sys
b = open(sys.argv[1], 'rb').read()
assert b[:8] == b'NOKIAXNU' and b[0x48:0x48 + 608].split(b'\0')[0].decode() == sys.argv[2]
print('payload: magic and boot-args OK')
# ABL loads the ramdisk at 0x83400000 (boot log: INITRD lo=83400000); the eMMC DMA window starts at 0x84800000
end = 0x83400000 + len(b)
assert end <= 0x84800000, f'payload ends at {end:#x}, inside the eMMC DMA window (0x84800000)'
print(f'payload ends at {end:#x}, {0x84800000 - end} bytes below the eMMC DMA window')
PY
cd $REPO
SHIM_CFLAGS="$SHIM_SILVER" bash shim/build-drg.sh /mnt/f/Nokia-HackiOs/backup/boot_b.img $OUT/payload-ios27-$N.bin > $W/build.log 2>&1
grep -iE 'warning|error' $W/build.log && { echo "build warnings/errors" >&2; exit 1; } || true
cmp $OUT/payload-ios27-$N.bin $OUT/ramdisk.bin
cp $OUT/shim-drg-boot.img $OUT/shim-drg-boot-ios27-$N.img
ls -la $OUT/shim-drg-boot-ios27-$N.img
sha256sum $OUT/payload-ios27-$N.bin $OUT/shim-drg-boot-ios27-$N.img
