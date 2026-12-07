#!/bin/bash
# Compile the drgles KGSL-on-iOS layer for the Mesa iOS test exactly as gpu/drgles/build-ios.sh does
# (freestanding; own libSystem prototypes) and list what it needs from outside.
set -euo pipefail
SRC=/mnt/f/Nokia-HackiOs/ios-sweet/gpu/drgles
O=/root/fdk/drgles-ios
rm -rf "$O"; mkdir -p "$O"
CC="clang-21 --target=arm64-apple-ios16.0 -O2 -g -ffreestanding -fno-stack-protector -Wall -Wextra -Werror -Wno-unused-parameter"
for f in ${FILES:-kgsl_ios.c host_darwin.c kgsl_cap.c}; do
	$CC -c "$SRC/$f" -o "$O/$(echo "$f" | tr / _).o"
done
llvm-nm-21 -u "$O"/*.o | grep -v ':$' | awk 'NF{print $NF}' | sort -u > "$O/undef"
llvm-nm-21 -g --defined-only "$O"/*.o | grep -v ':$' | awk 'NF{print $NF}' | sort -u > "$O/def"
comm -23 "$O/undef" "$O/def" > "$O/imports"
L=/root/fdk/ios-sysroot/usr/lib
cat $L/*.tbd.names | sort -u > "$O/os-names"
echo "== imports not exported by libSystem/libc++/libz/IOKit/IOSurface/CF:"
comm -23 "$O/imports" "$O/os-names"
echo "== defined (global):"; tr '\n' ' ' < "$O/def"; echo
