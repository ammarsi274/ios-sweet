#!/bin/bash
# Link the phase-2 iOS test: meson's own link command for fdkgsl_test (Mesa freedreno + KGSL backend)
# plus the drgles KGSL-on-iOS layer (fdk-drgles-objs.sh) and the IOKit/IOSurface/CF stubs from the
# phone's dyld cache. Undefined symbols fail the link: every import must be a real iOS 27 export.
set -euo pipefail
B=/root/fdk/build-ios
L=/root/fdk/ios-sysroot/usr/lib
OUT=/root/fdk/ios-out
export PATH=/root/fdk/iosbin:$PATH
mkdir -p "$OUT"
cd "$B"
T=src/gallium/drivers/freedreno/fdkgsl_test
cmd=$(ninja -t commands "$T" | tail -1)
case "$cmd" in *" -o $T "*) ;; *) echo "unexpected link command: ${cmd:0:200}" >&2; exit 1;; esac
eval "$cmd /root/fdk/drgles-ios/*.o $L/IOKit.tbd $L/IOSurface.tbd $L/CoreFoundation.tbd -Wl,-adhoc_codesign -Wl,-dead_strip"
cp "$T" "$OUT/fdkgsl_test"
F="$OUT/fdkgsl_test"
llvm-otool-21 -L "$F"
llvm-otool-21 -hv "$F" | grep -q 'ARM64 *ALL' || { echo "error: not plain arm64" >&2; exit 1; }
llvm-otool-21 -l "$F" | grep -q LC_MAIN || { echo "error: no LC_MAIN" >&2; exit 1; }
llvm-otool-21 -l "$F" | grep -q LC_CODE_SIGNATURE || { echo "error: not signed" >&2; exit 1; }
llvm-otool-21 -l "$F" | grep -A4 LC_BUILD_VERSION | grep -q 'minos 16.0' || { echo "error: not iOS 16" >&2; exit 1; }
# no ARMv8.1+ instructions (SDM636: no LSE)
PATH=/usr/lib/llvm-21/bin:$PATH MIN_LINES=1000 bash /mnt/f/Nokia-HackiOs/ios-sweet/tools/check-armv80.sh "$F"
ls -l "$F"; sha256sum "$F"
