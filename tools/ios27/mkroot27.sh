#!/bin/bash
# Milestone 4: build the iOS 27 root image for the Nokia 6.1 Plus (DRG). Run in WSL as root.
#   mkroot27.sh stage|image|verify
# stage:  copy the decrypted IPSW volumes (OS 141-08279, SystemOS cryptex 141-10128, AppOS cryptex 141-08824)
#         into $S on ext4 (owners, modes, hard links kept: rsync -aH --numeric-ids), lay them out the way
#         tools/mkiosroot.sh does for iOS 16 (cryptexes under /private/preboot/Cryptexes, shared cache and
#         cryptex-only files hard-linked into the OS root, logd stores, plain system keybag), put the patched
#         shared cache (/root/dsc27p: PAC rewritten, LSE islands merged, rehashed) in place of Apple's,
#         rewrite + re-sign every Mach-O (macho_rewrite -w) and apply drg-root-jobs.py.
# image:  32 GiB case-sensitive journaled HFS+ image $IMG filled from $S (through drg-hfs-run.sh: WSL's kernel
#         has no HFS+, User-Mode Linux has), then fsck.
# verify: read the image back: every Mach-O dry-run (expect 0 to change, 0 page hashes wrong), cache = dsc27p.
set -euo pipefail
R=/mnt/f/Nokia-HackiOs/ios-sweet
X=/root/ios27
S=/root/r27/stage
IMG=/root/ipsw/ios27-root-r1.img
MNT=/mnt/r27
OS=$X/08279.dmg SYSOS=$X/10128.dmg APPOS=$X/08824.dmg
DSC=private/preboot/Cryptexes/OS/System/Library/Caches/com.apple.dyld

stage() {
	[ ! -e $S ] || { echo "refusing: $S exists" >&2; exit 1; }
	mkdir -p $S /mnt/os27 /mnt/c27 /mnt/app27
	for m in os27:$OS c27:$SYSOS app27:$APPOS; do
		mountpoint -q /mnt/${m%%:*} || apfs-fuse "${m#*:}" /mnt/${m%%:*}
	done
	echo "copy OS"; rsync -aH --numeric-ids /mnt/os27/root/ $S/
	mkdir -p $S/private/preboot/Cryptexes/OS $S/private/preboot/Cryptexes/App
	echo "copy SystemOS cryptex"; rsync -aH --numeric-ids /mnt/c27/root/ $S/private/preboot/Cryptexes/OS/
	echo "copy AppOS cryptex"; rsync -aH --numeric-ids /mnt/app27/root/ $S/private/preboot/Cryptexes/App/
	umount /mnt/os27 /mnt/c27 /mnt/app27

	# patched shared cache in place of Apple's (same names; cat keeps inode, owner, mode)
	diff <(ls $S/$DSC) <(ls /root/dsc27p) || { echo "error: cache file lists differ" >&2; exit 1; }
	for f in /root/dsc27p/*; do cat "$f" > "$S/$DSC/${f##*/}"; cmp "$f" "$S/$DSC/${f##*/}"; done
	echo "cache: $(ls /root/dsc27p | wc -l) files replaced by the patched copy"

	mkdir -p $S/System/Library/Caches/com.apple.dyld
	for f in $S/$DSC/*; do ln "$f" "$S/System/Library/Caches/com.apple.dyld/${f##*/}"; done
	n=0
	for c in OS App; do
		while IFS= read -r -d '' f; do
			f=${f#./}
			if [ ! -e "$S/$f" ] && [ ! -L "$S/$f" ]; then
				mkdir -p "$S/$(dirname "$f")"
				src="$S/private/preboot/Cryptexes/$c/$f"
				if [ -L "$src" ]; then cp -P "$src" "$S/$f"; else ln "$src" "$S/$f"; fi
				n=$((n + 1))
			fi
		done < <(cd $S/private/preboot/Cryptexes/$c && find . ! -type d ! -path './System/Library/Caches/com.apple.dyld/*' -print0)
	done
	echo "cryptex-only files linked into the OS root: $n"

	db=$S/private/var/db
	install -d -o 272 -g 272 -m 0751 $db/diagnostics
	install -d -o 272 -g 272 -m 0755 $db/uuidtext $db/diagnostics/timesync
	for d in diagnostics uuidtext diagnostics/timesync; do install -o 272 -g 272 -m 0644 /dev/null $db/$d/.migrated; done
	install -d -m 0700 -o 0 -g 0 $S/private/var/keybags
	printf '%s\n' '<?xml version="1.0" encoding="UTF-8"?>' \
		'<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">' \
		'<plist version="1.0"><dict><key>KeyBagKeys</key><data>U1dFRVQ=</data></dict></plist>' |
		install -m 0600 -o 0 -g 0 /dev/stdin $S/private/var/keybags/systembag.kb

	# every regular file once (hard links share an inode), cache files excluded (already done)
	find $S -type f -size +0 ! -path "*/com.apple.dyld/*" -printf '%i\t%p\n' | sort -t$'\t' -k1,1n -u | cut -f2- > $X/r27-files.txt
	echo "files to scan: $(wc -l < $X/r27-files.txt)"
	$X/macho_rewrite -w < $X/r27-files.txt > $X/r27-rewrite.txt
	grep -E '^(TOTAL|REWRITES)' $X/r27-rewrite.txt
	python3 $R/tools/drg-root-jobs.py $S
	# iOS 27 ships launchd.plist.sig and its launchd has no launchd_unsecure_cache boot-arg (iOS 16 needed it for
	# the edited plist): until the check is understood, keep Apple's launchd.plist (job removals only saved CPU).
	mountpoint -q /mnt/os27 || apfs-fuse "$OS" /mnt/os27
	cat /mnt/os27/root/System/Library/xpc/launchd.plist > $S/System/Library/xpc/launchd.plist
	cmp /mnt/os27/root/System/Library/xpc/launchd.plist $S/System/Library/xpc/launchd.plist
	umount /mnt/os27
	echo "launchd.plist: Apple's, unchanged"
	du -s --apparent-size --block-size=1M $S
}

image() {
	[ ! -e $IMG ] || { echo "refusing: $IMG exists" >&2; exit 1; }
	truncate -s 32G $IMG
	mkfs.hfsplus -s -J -v iOSRoot $IMG
	cat > /root/r27/fill.sh <<EOF
set -euo pipefail
rsync -aH --numeric-ids $S/ $MNT/
df -m $MNT
EOF
	bash $R/tools/drg-hfs-run.sh $IMG rw $MNT /root/r27/fill.sh
	# Linux hfsplus decomposes some non-ASCII names differently from Apple's tables: fsck_hfs rewrites them
	fsck.hfsplus -f -y $IMG | grep -v 'Illegal name' || true
	fsck.hfsplus -f -n $IMG
}

verify() {
	cat > /root/r27/verify.sh <<EOF
set -euo pipefail
find $MNT -type f -size +0 ! -path "*/com.apple.dyld/*" -printf '%i\t%p\n' | sort -t\$'\t' -k1,1n -u | cut -f2- > $X/r27-img-files.txt
$X/macho_rewrite < $X/r27-img-files.txt > $X/r27-img-check.txt
grep -E '^TOTAL' $X/r27-img-check.txt
for f in /root/dsc27p/*; do cmp "\$f" "$MNT/$DSC/\${f##*/}"; cmp "\$f" "$MNT/System/Library/Caches/com.apple.dyld/\${f##*/}"; done
echo "cache in image = dsc27p: \$(ls /root/dsc27p | wc -l) files, both paths"
EOF
	bash $R/tools/drg-hfs-run.sh $IMG ro $MNT /root/r27/verify.sh
	sha256sum $IMG
}

"${1:?usage: mkroot27.sh stage|image|verify}"
