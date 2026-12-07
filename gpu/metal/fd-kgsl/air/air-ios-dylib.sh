#!/bin/bash
# Phase 6: the AIR Metal layer as the DrgMetal plug-in's compiler library, libDrgAir.dylib (OneiOS calls it
# libOneiOSRadeonAir.dylib). The plug-in dlopens it from beside its own executable and dlsyms rwa_*.
# Same objects as air-ios-build.sh's air_metal_test link (meson's command), minus the test's own object, linked
# -dynamiclib with only _rwa_* exported. Needs air-ios-build.sh configure+build done first.
# usage: bash air-ios-dylib.sh [PLUGIN_SOURCE]   (PLUGIN_SOURCE: redwoodmetal.m, for the dlsym name check)
set -euo pipefail
B=/root/fdk/build-air-ios
L=/root/fdk/ios-sysroot/usr/lib
OUT=/root/fdk/ios-out
P=${1:-/root/ext/OneiOS/userland/metal-amd/plugin/redwoodmetal.m}
NAME=libDrgAir.dylib
INSTALL=/System/Library/Extensions/DrgMetal.bundle/$NAME
export PATH=/root/fdk/iosbin:$PATH
mkdir -p "$OUT"; cd "$B"
T=src/gallium/targets/air-metal/air_metal_test
ninja -C "$B" src/gallium/targets/air-metal/libfdkair.a >/dev/null
cmd=$(ninja -t commands "$T" | tail -1)
case "$cmd" in *" -o $T "*) ;; *) echo "unexpected link command: ${cmd:0:200}" >&2; exit 1;; esac
testobj=src/gallium/targets/air-metal/air_metal_test.p/.._.._.._compiler_air_air_metal_test.c.o
case "$cmd" in *" $testobj "*) ;; *) echo "test object not in link command" >&2; exit 1;; esac
F=$OUT/$NAME
cmd=${cmd/" -o $T "/" -o $F "}
# an export list does not load archive members (and -force_load of libfdkair.a gave an empty dylib with
# ld64.lld, 2026-12-07): link the layer's own objects (air_metal.c, screen, renderonly stub) directly.
# find, not a glob: meson's object names start with '.'
objs=$(find src/gallium/targets/air-metal/libfdkair.a.p -name '*.o' | sort | tr '\n' ' ')
[ $(echo $objs | wc -w) -eq 3 ] || { echo "error: expected 3 layer objects: $objs" >&2; exit 1; }
cmd=${cmd/" $testobj "/" $objs "}
eval "$cmd -dynamiclib -install_name $INSTALL -Wl,-exported_symbol,'_rwa_*' \
  /root/fdk/drgles-ios/*.o $L/IOKit.tbd $L/IOSurface.tbd $L/CoreFoundation.tbd -Wl,-adhoc_codesign -Wl,-dead_strip"
llvm-otool-21 -L "$F"
llvm-otool-21 -hv "$F" | grep -q 'ARM64 *ALL *0x00 *DYLIB' || { echo "error: not a plain arm64 dylib" >&2; exit 1; }
llvm-otool-21 -l "$F" | grep -q LC_CODE_SIGNATURE || { echo "error: not signed" >&2; exit 1; }
llvm-otool-21 -l "$F" | grep -A4 LC_BUILD_VERSION | grep -q 'minos 16.0' || { echo "error: not iOS 16" >&2; exit 1; }
PATH=/usr/lib/llvm-21/bin:$PATH MIN_LINES=1000 bash /mnt/f/Nokia-HackiOs/ios-sweet/tools/check-armv80.sh "$F"
# every name the plug-in dlsyms from this library must be exported
llvm-nm-21 -gU "$F" | awk '{print $3}' | sed 's/^_//' | sort -u > "$OUT/$NAME.exports"
tr '\n\t' '  ' < "$P" | grep -o 'dlsym(mesa\.handle, *"rwa_[a-z0-9_]*"' | grep -o 'rwa_[a-z0-9_]*' | sort -u > "$OUT/$NAME.wanted"
grep -c . "$OUT/$NAME.wanted" >/dev/null || { echo "error: no rwa_ names read from $P" >&2; exit 1; }
miss=$(comm -23 "$OUT/$NAME.wanted" "$OUT/$NAME.exports")
[ -z "$miss" ] || { echo "error: plug-in wants unexported: $miss" >&2; exit 1; }
echo "exports: $(grep -c . "$OUT/$NAME.exports") rwa_ (plug-in wants $(grep -c . "$OUT/$NAME.wanted"), all present)"
grep -v '^rwa_' "$OUT/$NAME.exports" && { echo "error: non-rwa export" >&2; exit 1; } || true
ls -l "$F"; sha256sum "$F"
