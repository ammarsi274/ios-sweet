#!/bin/bash
# An iOS arm64 header sysroot from Apple's open-source releases (no SDK on this PC), for building
# Mesa freedreno for iOS with clang-21 + ld64.lld. Headers are copied as data (no Apple scripts run);
# later sources win over earlier ones only where noted. Output: /root/fdk/ios-sysroot (out of git).
set -euo pipefail
A=/root/ext/apple-oss
X=/root/xnu12377/xnu-xnu-12377.121.6
R=/root/fdk/ios-sysroot
S=$R/usr/include
rm -rf "$R"
mkdir -p "$S"

cpdir() {	# cpdir SRC DST: copy *.h (recursively) from SRC into DST, keeping existing files
	(cd "$1" && find . -name '*.h' -print0) | while IFS= read -r -d '' f; do
		mkdir -p "$2/$(dirname "$f")"
		[ -e "$2/$f" ] || cp "$1/$f" "$2/$f"
	done
}

# 1. Libc user headers (stdio.h, stdlib.h, sys/..., _types/...) first: they win
cpdir "$A/Libc/include" "$S"
# Libc's sys/cdefs.h is its build-internal wrapper (#include_next <sys/cdefs.h>); the SDK's is xnu's
rm -f "$S/sys/cdefs.h"
# Libc's install deletes //Begin-Libc .. //End-Libc blocks (xcodescripts/strip-header.ed); same here.
# Its unifdef pass only touches UNIFDEF_DRIVERKIT/LEGACY_UTMP/POSIX_ILP32 (all off for iOS arm64:
# left to the preprocessor, which gives the same result).
# Libc headers installed at the top level from other source dirs (xcodescripts/headers.sh INSTHDRS)
for h in include/FreeBSD/nl_types.h include/NetBSD/utmpx.h stdtime/FreeBSD/tzfile.h gen/execinfo.h gen/get_compat.h; do
	cp "$A/Libc/$h" "$S/"
done
grep -rl '^//Begin-Libc$' "$S" | while read -r f; do
	sed -i '/^\/\/Begin-Libc$/,/^\/\/End-Libc$/d' "$f"
done
# 2. pthread (SDK layout: pthread.h, sched.h, ... at top level and in pthread/)
cpdir "$A/libpthread/include" "$S"
for h in pthread.h pthread_impl.h pthread_spis.h sched.h qos.h spawn.h; do
	[ -e "$S/$h" ] || cp "$A/libpthread/include/pthread/$h" "$S/$h"
done
# 3. libmalloc, libplatform (os/lock.h, setjmp.h, ucontext.h, libkern/OSAtomic*)
cpdir "$A/libmalloc/include" "$S"
cpdir "$A/libplatform/include" "$S"
# 4. xnu: BSD and Mach user headers, libkern, and the processed Availability headers
find "$S" -name '*.h' | sort > "$R/.pre-xnu"
cpdir "$X/bsd/sys" "$S/sys"
cpdir "$X/bsd/arm" "$S/arm"
for h in arch.h cpu_capabilities_public.h; do cp "$X/osfmk/arm/$h" "$S/arm/"; done	# osfmk/arm INSTALL_MD_LIST
cpdir "$X/bsd/machine" "$S/machine"
cpdir "$X/bsd/net" "$S/net"
cpdir "$X/bsd/netinet" "$S/netinet"
cpdir "$X/bsd/uuid" "$S/uuid"
cpdir "$X/bsd/bsm" "$S/bsm"
cpdir "$X/bsd/netinet6" "$S/netinet6"
cpdir "$X/osfmk/mach" "$S/mach"
cpdir "$X/libsyscall/mach/mach" "$S/mach"
cpdir "$X/osfmk/mach_debug" "$S/mach_debug"
cpdir "$X/libkern/libkern" "$S/libkern"
for h in atomic.h base.h overflow.h; do cp "$X/libkern/os/$h" "$S/os/"; done	# libkern/os DATAFILES
cpdir "$X/EXTERNAL_HEADERS/mach-o" "$S/mach-o"
# dyld's public header (dyld-1378 include/dlfcn.h, fetched alone)
cp "$A/dyld-1378/include/dlfcn.h" "$S/"
cp "$A/dyld-1378/include/mach-o/dyld.h" "$S/mach-o/"
# Libinfo's pwd.h (Libinfo-600 lookup.subproj/pwd.h, fetched alone)
cp "$A/Libinfo-600/lookup.subproj/pwd.h" "$S/"
# xnu EXTERNAL_HEADERS/architecture (byte_order.h, used by mach-o/loader.h)
cpdir "$X/EXTERNAL_HEADERS/architecture" "$S/architecture"
# libsyscall's public headers
for h in wrappers/gethostuuid.h wrappers/spawn/spawn.h wrappers/libproc/libproc.h; do
	[ -e "$S/$(basename "$h")" ] || cp "$X/libsyscall/$h" "$S/"
done
for h in Availability.h AvailabilityInternal.h AvailabilityMacros.h AssertMacros.h ptrauth.h ptrcheck.h; do
	cp "$X/EXTERNAL_HEADERS/$h" "$S/$h"
done
# 4a. xnu installs its user headers through unifdef with DATA_UNIFDEF (makedefs/MakeInc.def) for the
# target platform; the same flags here for iPhoneOS (SUPPORTED_PLATFORMS from makedefs/MakeInc.cmd),
# with Ubuntu's unifdef 2.12, on the headers added in step 4. Without it the iOS-only branches (e.g.
# sys/cdefs.h __DARWIN_ONLY_UNIX_CONFORMANCE 1, no $UNIX2003 suffixes on arm64) are never selected.
UF="-DXNU_PLATFORM_iPhoneOS"
for p in MacOSX DriverKit ExclaveKit ExclaveCore iPhoneSimulator iPhoneNanoSimulator tvSimulator \
	AppleTVSimulator WatchSimulator XRSimulator iPhoneOSNano tvOS AppleTVOS WatchOS XROS BridgeOS; do
	UF="$UF -UXNU_PLATFORM_$p"
done
UF="$UF -UMACH_KERNEL_PRIVATE -UBSD_KERNEL_PRIVATE -UIOKIT_KERNEL_PRIVATE -ULIBKERN_KERNEL_PRIVATE"
UF="$UF -ULIBSA_KERNEL_PRIVATE -UPEXPERT_KERNEL_PRIVATE -UXNU_KERNEL_PRIVATE"
UF="$UF -DMODULES_SUPPORTED -UPRIVATE -D_OPEN_SOURCE_ -D__OPEN_SOURCE__ -USCHED_TEST_HARNESS"
find "$S" -name '*.h' | sort | comm -13 "$R/.pre-xnu" - | while read -r f; do
	rc=0; unifdef -B $UF -o "$f" "$f" || rc=$?
	[ $rc -le 1 ] || { echo "unifdef failed on $f" >&2; exit 1; }
done
rm -f "$R/.pre-xnu"
# 4b. sys/_symbol_aliasing.h and sys/_posix_availability.h are generated in xnu's build
# (bsd/sys/make_*.sh, not run here). Same output form, written by us, for the names the headers use.
{
	echo '#ifndef _CDEFS_H_'
	echo '# error "Never use <sys/_symbol_aliasing.h> directly.  Use <sys/cdefs.h> instead."'
	echo '#endif'
	# uses look like __DARWIN_ALIAS_STARTING(__MAC_10_6, __IPHONE_3_2, x): cdefs.h pastes the version
	# name onto __DARWIN_ALIAS_STARTING_IPHONE_ / _MAC_
	{ grep -rhoE '__DARWIN_ALIAS_STARTING\(__MAC_[0-9_]+, *__IPHONE_[0-9_]+' "$S" || true; } |
	sed -E 's/.*\((__MAC_[0-9_]+), *(__IPHONE_[0-9_]+)/__DARWIN_ALIAS_STARTING_MAC_\1\n__DARWIN_ALIAS_STARTING_IPHONE_\2/' |
	sed -E 's/_+$//' | sort -u |
	while read -r m; do
		case "$m" in
		*IPHONE___IPHONE_*)
			v=${m#*__IPHONE_}; IFS=_ read -r a b c <<<"$v"
			val=$(printf '%d%02d00' "$a" "$b"); env=__ENVIRONMENT_IPHONE_OS_VERSION_MIN_REQUIRED__ ;;
		*)
			v=${m#*__MAC_}; IFS=_ read -r a b c <<<"$v"; c=${c:-0}
			if [ "$a" -lt 10 ] || { [ "$a" -eq 10 ] && [ "$b" -lt 10 ]; }; then val=$(printf '%d%d0' "$a" "$b")
			else val=$(printf '%d%02d%02d' "$a" "$b" "$c"); fi
			env=__ENVIRONMENT_MAC_OS_X_VERSION_MIN_REQUIRED__ ;;
		esac
		printf '#if defined(%s) && %s >= %s\n#define %s(x) x\n#else\n#define %s(x)\n#endif\n\n' "$env" "$env" "$val" "$m" "$m"
	done
} > "$S/sys/_symbol_aliasing.h"
{
	echo '#ifndef _CDEFS_H_'
	echo '# error "Never use <sys/_posix_availability.h> directly.  Use <sys/cdefs.h> instead."'
	echo '#endif'
	for v in 198808L 199009L 199209L 199309L 199506L 200112L 200809L; do
		printf '#if !defined(_DARWIN_C_SOURCE) && defined(_POSIX_C_SOURCE) && _POSIX_C_SOURCE >= %s\n#define ___POSIX_C_DEPRECATED_STARTING_%s __deprecated\n#else\n#define ___POSIX_C_DEPRECATED_STARTING_%s\n#endif\n\n' "$v" "$v" "$v"
	done
} > "$S/sys/_posix_availability.h"
echo "symbol aliasing macros: $(grep -c '^#define' "$S/sys/_symbol_aliasing.h")"
# 5. ours: TargetConditionals.h for an iOS device (arm64), written here
cp "$(dirname "$0")/ios-sysroot-extra/TargetConditionals.h" "$S/"
[ -d "$(dirname "$0")/ios-sysroot-extra/include" ] && cp -r "$(dirname "$0")/ios-sysroot-extra/include/." "$S/"
# 6. AvailabilityVersions.h (generated here): version constants in the SDK encoding (iOS-style
# major*10000+minor*100; macOS < 10.10 as 10*100+minor*10) and, for our Availability.h's legacy
# macros, __AV_LEG_<value> (empty; 99999 = __IPHONE_NA = unavailable).
{
	echo '/* AvailabilityVersions.h for the Nokia iOS header sysroot: generated by mk-ios-sysroot.sh */'
	echo '#ifndef __AVAILABILITY_VERSIONS__'
	echo '#define __AVAILABILITY_VERSIONS__'
	gen() {	# gen PREFIX MAJORS...
		local p=$1; shift
		for M in "$@"; do for m in 0 1 2 3 4 5 6 7 8 9; do
			if [ "$p" = MAC ] && [ "$M" -eq 10 ]; then
				printf '#define __MAC_10_%d %d\n' "$m" $((1000 + m * 10))
				if [ $m -eq 0 ]; then for n in 10 11 12 13 14 15; do printf '#define __MAC_10_%d %d\n' $n $((100000 + n * 100)); done; fi
			else
				printf '#define __%s_%d_%d %d\n' "$p" "$M" "$m" $((M * 10000 + m * 100))
			fi
			if [ "$p" = IPHONE ]; then printf '#define __AV_LEG_%d\n' $((M * 10000 + m * 100)); fi
		done; done
	}
	gen MAC 10 11 12 13 14 15 26 27
	gen IPHONE 2 3 4 5 6 7 8 9 10 11 12 13 14 15 16 17 18 26 27
	gen TVOS 9 10 11 12 13 14 15 16 17 18 26 27
	gen WATCHOS 1 2 3 4 5 6 7 8 9 10 11 26 27
	gen VISIONOS 1 2 26 27
	echo '#define __MAC_NA 9999'
	echo '#define __IPHONE_NA 99999'
	echo '#define __AV_LEG_99999 __attribute__((availability(ios, unavailable)))'
	echo '#endif'
} > "$S/AvailabilityVersions.h"
printf '/* AvailabilityInternal.h: everything is in our Availability.h */\n#include <Availability.h>\n' > "$S/AvailabilityInternal.h"
# 7. libc++-21 headers (LLVM, Ubuntu's libc++-21-dev) with an Apple __config_site (written here).
# Compile C++ with -nostdinc++ -isystem $S/c++/v1: clang otherwise takes the toolchain's Linux one.
mkdir -p "$S/c++"
cp -r /usr/lib/llvm-21/include/c++/v1 "$S/c++/"
cp "$(dirname "$0")/ios-sysroot-extra/libcxx-config-site.h" "$S/c++/v1/__config_site"
echo "sysroot: $(find "$S" -name '*.h' | wc -l) .h files in $S"
