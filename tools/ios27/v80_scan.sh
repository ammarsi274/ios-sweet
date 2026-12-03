#!/bin/bash
# v80_scan.sh: list instructions an ARMv8.0 core (Cortex-A53/A73) cannot execute, in launchd's startup closure:
# launchd, dyld (rewritten root) and the patched cache images matching $PAT (ranges27p.txt: file off len image).
# Method: code bytes -> ELF (llvm-objcopy -I binary) -> llvm-objdump --mcpu=cortex-a53; "<unknown>" and generic
# msr/mrs/sys S<op> forms (unallocated system registers/ops, e.g. SB, DIT) are flagged, then decoded with +all.
set -eu   # no pipefail: awk exits early on llvm-otool output
W=/root/v80scan; rm -rf $W; mkdir -p $W
PAT=${PAT:-'^/usr/lib/(system/|libSystem|libobjc|libc\+\+|libsandbox|swift/libswift(Core|Darwin|Dispatch|ObjectiveC|_Builtin_float|_DarwinFoundation)|libdyld)'}
scan() {  # name file off len
	local n=$1 f=$2 off=$3 len=$4 b=$W/blob
	[ "$len" -gt 0 ] || return 0
	dd if="$f" of=$b.bin bs=4096 iflag=skip_bytes,count_bytes skip=$off count=$len status=none
	llvm-objcopy-21 -I binary -O elf64-littleaarch64 $b.bin $b.o
	llvm-objdump-21 -D -j .data --mcpu=cortex-a53 $b.o | awk -v n="$n" -v f="$f" -v off=$off '
		/^ *[0-9a-f]+:/ { a=strtonum("0x" substr($1,1,length($1)-1));
		  if ($0 ~ /<unknown>/ || $0 ~ /\t(msr|mrs|sys|sysl)\tS[0-9]/ || $0 ~ /\t(msr|mrs|sys|sysl)\t[^\t]*, S[0-9]/) printf "%s %s 0x%x %s\n", n, f, off+a, $2 }' >> $W/hits.txt
}
for f in /root/r27/stage/sbin/launchd /root/r27/stage/usr/lib/dyld; do
	llvm-objdump-21 --macho --section-headers "$f" | awk '$2=="__text"||$2=="__stubs"||$2=="__auth_stubs"{print $2, $3}' | while read s sz; do
		off=$(llvm-otool-21 -l "$f" 2>/dev/null | awk -v s=$s '$1=="sectname"&&$2==s{f=1} f&&$1=="offset"{print $2; exit}')
		scan "$f:$s" "$f" "$off" "$((0x$sz))"
	done
done
awk -v p="$PAT" '$4 ~ p' /root/ios27/ranges27p.txt > $W/ranges.txt
echo "cache ranges: $(wc -l < $W/ranges.txt), images: $(awk '{print $4}' $W/ranges.txt | sort -u | wc -l)"
while read f off len img; do scan "$img" "$f" "$off" "$len"; done < $W/ranges.txt
echo "hits: $(wc -l < $W/hits.txt)"
