#!/bin/bash
# Phase 6 (route C): build the DrgMetal plug-in executable on a macOS runner (Xcode 26.5, iPhoneOS SDK), from
# gpu/metal/plugin/src (made by drgmetal-adapt.py). Run by .github/workflows/xnu.yml's drgmetal job.
# usage: bash build-drgmetal-ci.sh OUTDIR
# Output: OUTDIR/DrgMetal (plain arm64, unsigned, chained fixups), DrgMetal.o, logs. Not done here (WSL, after
# the run): check-armv80.sh, macho-adhoc-sign.py, macho-tag-arm64e.py, ios27-imports.py against the phone's iOS 27 cache.
set -euxo pipefail
OUT=$1
S=$(cd "$(dirname "$0")/src" && pwd)
mkdir -p "$OUT"
SDK=$(xcrun --sdk iphoneos --show-sdk-path)
xcrun --sdk iphoneos clang --version
echo "SDK $SDK"
INC=()
# the iPhoneOS SDK's IOKit.framework may have no headers: then the macOS SDK's (the same IOKitLib.h API)
if [ ! -f "$SDK/System/Library/Frameworks/IOKit.framework/Headers/IOKitLib.h" ]; then
  MSDK=$(xcrun --sdk macosx --show-sdk-path)
  mkdir -p "$OUT/inc"
  cp -R "$MSDK/System/Library/Frameworks/IOKit.framework/Headers" "$OUT/inc/IOKit"
  INC=(-I"$OUT/inc")
  echo "IOKit headers: macOS SDK ($MSDK)"
fi
ls "$SDK/System/Library/Frameworks/IOKit.framework/" || true
CF=(-target arm64-apple-ios16.0 -mcpu=apple-a7 -O2 -g -fno-objc-arc -Wall -Wno-unused-function
    -Wno-deprecated-declarations -Wno-unguarded-availability-new)
xcrun --sdk iphoneos clang "${CF[@]}" ${INC[@]+"${INC[@]}"} -c "$S/drgmetal.m" -o "$OUT/DrgMetal.o" 2>&1 | tee "$OUT/compile.log"
# Metal's private classes (_MTLDevice and the others it subclasses) are not in the SDK's Metal.tbd: let ld leave
# each such import undefined (-U, looked up at load); ios27-imports.py then checks each against iOS 27's Metal
nm -u "$OUT/DrgMetal.o" | tee "$OUT/undefined.txt"
U=()
for s in $(grep -E '^_OBJC_(METACLASS|CLASS)_\$__MTL' "$OUT/undefined.txt" || true); do U+=(-Wl,-U,"$s"); done
echo "private Metal classes left undefined: ${#U[@]}"
IOK=(-framework IOKit)
# an SDK without IOKit's link stub: IOKit's functions looked up at load too (every Metal client has IOKit loaded:
# Metal links it); ios27-imports.py checks them against iOS 27's IOKit
if ! ls "$SDK/System/Library/Frameworks/IOKit.framework/IOKit.tbd" >/dev/null 2>&1; then
  IOK=()
  for s in $(grep -E '^_IO[A-Z]' "$OUT/undefined.txt" || true); do U+=(-Wl,-U,"$s"); done
  echo "no IOKit.tbd in the SDK: IOKit functions left undefined"
fi
LF=(-target arm64-apple-ios16.0 -bundle -Wl,-fixup_chains -framework Foundation ${IOK[@]+"${IOK[@]}"} -framework Metal
    -framework IOSurface -lobjc)
xcrun --sdk iphoneos clang "${LF[@]}" ${U[@]+"${U[@]}"} -o "$OUT/DrgMetal" "$OUT/DrgMetal.o" 2>&1 | tee "$OUT/link.log"
otool -hv "$OUT/DrgMetal" | tee "$OUT/facts.txt"
otool -L "$OUT/DrgMetal" | tee -a "$OUT/facts.txt"
otool -l "$OUT/DrgMetal" | grep -E -A4 'LC_BUILD_VERSION|LC_DYLD_CHAINED_FIXUPS|LC_DYLD_INFO|LC_CODE_SIGNATURE|__mod_term' \
  | tee -a "$OUT/facts.txt"
# Apple's ld signs ad-hoc by default only for macOS arm64: for this iOS target DrgMetal comes out unsigned (run
# 47819144755). It is signed in WSL by macho-adhoc-sign.py (ld64.lld's exact format, proven byte for byte).
{ codesign -dvvv "$OUT/DrgMetal" 2>&1 || echo "unsigned: sign with macho-adhoc-sign.py"; } | tee -a "$OUT/facts.txt"
nm -m -u "$OUT/DrgMetal" > "$OUT/imports.txt"
wc -l "$OUT/imports.txt"
otool -hv "$OUT/DrgMetal" | grep -q 'ARM64 *ALL' || { echo "::error::DrgMetal is not plain arm64"; exit 1; }
otool -l "$OUT/DrgMetal" | grep -q LC_DYLD_CHAINED_FIXUPS || { echo "::error::no chained fixups"; exit 1; }
cp "$S/Info.plist" "$OUT/Info.plist"
shasum -a 256 "$OUT/DrgMetal" "$OUT/DrgMetal.o" "$OUT/Info.plist" | tee "$OUT/SHA256SUMS"
