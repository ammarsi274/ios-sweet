# R4 — Build the iOS root image for the Nokia 6.1 Plus (DRG)

**Goal:** one case-sensitive, journaled **HFS+** image with the iPhone X iOS 16.7.16 system on it, which our eMMC driver
(`rd=emmcroot0`) can mount as root. R4 only builds and checks the image. **Nothing touches the phone until R5**,
and R5 (writing it to `userdata`, which erases Android's data partition) needs your explicit go-ahead.

## Facts this plan is built on

| Fact | Value | Source |
|---|---|---|
| Firmware | `iPhone10,3,iPhone10,6_16.7.16_20H392_Restore.ipsw`, **5.75 GiB**, iOS 16.7.16 (20H392), board D22AP | ipsw.me index → `updates.cdn-apple.com` (Apple's CDN), read 2026-10-27 |
| Firmware SHA-256 | `ece1194f7e233e9109c5790a8d23a4564a10a254e15ec5b09978a343265568fb` | same index; checked after download |
| Root layout XNU expects | OS volume + SystemOS/AppOS cryptexes in one volume, shared cache linked where dyld looks at `ignition_level=1`, logd dirs, plain system keybag | ios-sweet `tools/mkiosroot.sh` (the base project's builder), read 2026-10-27 |
| Image size | 16 GiB (ios-sweet's size) | `userdata` is **48.2 GiB** (101,171,167 sectors, measured R3a) |
| WSL (laptop) | `apfs-fuse` not packaged; **kernel has no HFS+ module** (`modprobe hfsplus`: not found) | checked in WSL 2026-10-27 |
| Mac | macOS 26 (hackintosh), Homebrew + Xcode 15 already set up (it built the first kernel) | your setup |

→ **The image is built on the Mac.** macOS reads APFS and creates/mounts case-sensitive journaled HFS+ natively, so it doesn't need
`apfs-fuse` or a custom WSL kernel. The laptop then checks it, converts it for `fastboot` and keeps it (164 GB free).

## Update 2026-10-27: HFS+ now works in WSL
Built from Microsoft's source at tag `linux-msft-wsl-6.18.54.1` with the running kernel's own config, GCC 13, `CONFIG_HFSPLUS_FS=m` (full build 80 min).
`/root/wslk/src/fs/hfsplus/hfsplus.ko`, vermagic `6.18.54.1-microsoft-standard-WSL2 SMP preempt mod_unload modversions`.
**Load after every WSL restart:** `insmod /root/wslk/src/fs/hfsplus/hfsplus.ko` (as root in WSL). No Windows setting was changed.
Tested: a case-sensitive journaled volume (`mkfs.hfsplus -s -J`), mounted read-write: case sensitivity, hard links, symlinks, owners and modes all OK,
and it remounts with the same data. `fsck.hfsplus`: catalog, multi-linked files, hierarchy, attributes and bitmap all pass. Only "Volume header needs
minor repair" stays after Linux wrote to the volume, even after `-y`. XNU mounting it is the real test.
**So the image can be built in WSL with ios-sweet's own builder**; the Mac is no longer required.

**apfs-fuse** built from source in WSL (commit 66b86bd + lzfse e634ca5; CMake `-DCMAKE_POLICY_VERSION_MINIMUM=3.5`, `CXXFLAGS=-include cstdint`),
installed to /usr/local/bin. `img2simg` from Ubuntu's android-sdk-libsparse-utils.

**The IPSW, measured** (index read remotely; BuildManifest.plist downloaded): ProductVersion 16.7.16, ProductBuildVersion 20H392. D22AP Erase identity:
| Role | Image | Size |
|---|---|---|
| OS | `087-86698-044.dmg` | 4,730,814,044 B |
| Cryptex1,SystemOS | `087-86593-047.dmg` | 2,743,074,816 B |
| Cryptex1,AppOS | `087-86715-047.dmg` | 10,485,760 B |
| (RestoreRamDisk, not needed) | `087-86719-047.dmg` | 106,954,779 B |
Plus `Firmware/all_flash/DeviceTree.d22ap.im4p` (33,719 B).

**apfs-fuse test on the real AppOS cryptex:** raw APFS (`NXSB` at offset 32), mounts read-only, `root/` has `System` and `usr`, 884 files, 164 dirs,
binaries decompress readably (e.g. `usr/libexec/com.apple.Safari.History`: Mach-O universal, arm64 slices). All files are root:root in this cryptex.
The test files are in WSL `/root/ipsw-test` (Apple files, never in git).

**Storage (2026-10-27): everything for this project is on F:.** The WSL Ubuntu disk was moved with `wsl --manage Ubuntu --move` to
`F:\Nokia-HackiOs\wsl\Ubuntu\ext4.vhdx` (33.8 GB; nothing left at the old C: location), and the logs are in `F:\Nokia-HackiOs\logs\`. Inside WSL:
`/root/wslk` (kernel tree + hfsplus.ko, 9.3 G), `/root/apfs` (apfs-fuse), `/root/ipsw` (IPSW, extracted images in `x/`,
`ios16-root.INCOMPLETE.img` from the stopped build, 20 G), `/root/drgxnu` (xnu/dxb apply-test trees). The first build of the root image was
stopped on request; restart it with a new output name (mkiosroot.sh refuses to overwrite).

**R4.4 done (2026-10-27)** (logs `F:\Nokia-HackiOs\logs\r44-*.log`):
- **Sparse image** `/root/ipsw/ios16-root.simg` (WSL, on F:), 12,145,307,932 bytes, from the R4.3 image (input checksum verified first).
  Header: magic 0xED26FF3A v1.0, 4 KiB blocks × 4,194,304 = 17,179,869,184 bytes expanded, 27,810 chunks. **SHA-256 `0836f4f39308c2931cb5b9cfa0e386316ee2acba1e2cf2a4c93be9d3b6acc75a`** (also in `ios16-root.simg.sha256`).
- **iPhone X device tree**: `Firmware/all_flash/DeviceTree.d22ap.im4p` (33,719 B) from the verified IPSW, an IM4P of type `dtre` with an LZFSE (`bvx2`) payload of
  33,650 B, decoded with Apple's open-source lzfse (bundled with apfs-fuse) to **186,084 B**, SHA-256 `9e670987…ac175dbf1`, saved as
  `ios-sweet/research/ipsw-x/d22ap.adt` (**git-ignored**: `research/` in .gitignore).
- `mkadt.py --board drg` now includes **`/product`** from it (product-name 'iPhone X', artwork-device-idiom 'phone', artwork-scale-factor 3, …).
  `shim/out-drg/drg.adt` is now 9,676 bytes. The Nokia nodes are unchanged (Gold cores 0x100–0x103, drg-emmc, drg-fbcon, nokia,drg/qcom,sdm636), with 0 sweet/xiaomi strings.
- **R4 complete.** Next is R5, which writes `ios16-root.simg` to `userdata` and **erases Android's data partition**: it needs the user's explicit go-ahead.

**R4.3 done (2026-10-27): iOS bring-up settings, each checked against the image first (logs `F:\Nokia-HackiOs\logs\r43-inspect.log`, `r43-apply.log`).**
Image now **SHA-256 `2ad0cc2c203ca0c10fd234ff288617f0b6d472710bb5411f5616f866ad4425f5`**. Applied with ios-sweet's `sweet-root-tweaks.py`, all iOS-side:
| # | Setting | Before | After | Why on the Nokia |
|---|---|---|---|---|
| 1 | `_PanicOnCrash` | 7 jobs (containermanagerd, remoted, trustd, …) | 0 | daemons will crash at first; a panic hides the rest |
| 2 | CommCenter | 2 `com.apple.CommCenter` jobs (532 total) | removed (530 total) | no modem driver |
| 3 | `/private/var/containers/{Bundle,Data/System,Shared/SystemGroup,Temp}` | missing | created | one volume, no data volume |
| 4 | mobileactivationd data ark | no container yet | **skipped** (made on first boot) | ADT security-status already gives "Activated" |
| 5 | VirtualAudio HAL plug-in | active | moved to `HAL.disabled` | no audio driver |
| 6 | MediaToolbox StartRecorderServer (D22, D221, Default) | unset | False | no GPU driver (camera warm-up needs GL) |
| 7 | prefs: migration (20H392), SpringBoard watchdogs off, Setup skipped, cloud-config off | none | created, 501:501 0600 | slow CPU-only drawing, no network or activation |
fsck after: "appears to be OK" on the repair pass; the verify pass again shows only "Volume header needs minor repair".

**R4.2 done (2026-10-27): `/root/ipsw/ios16-root.img`, 16 GiB, SHA-256 `83694795954fffa40eda31691e5e9dd948b6b5163bd25c90f16632735d509a8b`.**
- ios-sweet's `mkiosroot.sh` (unchanged) ran in WSL in 6 min: 16 GB case-sensitive HFS+ with an 8 MB journal, 3 copies (OS root, SystemOS → `/private/preboot/Cryptexes/OS`,
  AppOS → `.../App`), 44 shared-cache files linked into `/System/Library/Caches/com.apple.dyld`, **19 cryptex-only files linked** (the number ios-sweet's notes record).
- It then stopped at `install -d -o 272`: Ubuntu 26.04's `install` rejects a numeric uid with no name (`invalid user: '272'`). The remaining steps were done by hand,
  exactly as the script intends (log `F:\Nokia-HackiOs\logs\r42-finish.log`): logd stores `/private/var/db/{diagnostics (0751), uuidtext, diagnostics/timesync}` owned
  272:272 with `.migrated` markers, plus `/private/var/keybags/systembag.kb` (0600 root) with the **Nokia placeholder key `Tk9LSUE=` ("NOKIA")** instead of "SWEET".
- 12 GB used, 4.4 GB free. Top level: Applications Developer Library System bin cores dev etc private sbin tmp usr var.
- fsck: the repair pass reports "repaired successfully" (non-ASCII names). The verify pass leaves only "Volume header needs minor repair", the same as the 64 MB test volume; every structural check passes.
- `ios16-root.INCOMPLETE.img` (from the stopped first run) is still in `/root/ipsw`, not deleted.
- Next: R4.3 iOS bring-up settings (each one reviewed for the Nokia), R4.4 sparse image + `/product` from DeviceTree.d22ap.im4p.

**R4.1 done (2026-10-27):** full IPSW in WSL at `/root/ipsw/iPhone10,3,iPhone10,6_16.7.16_20H392_Restore.ipsw`, 6,171,035,648 bytes,
downloaded from updates.cdn-apple.com in 10 min. **SHA-256 `ece1194f…265568fb`: MATCH.**

## Steps

### R4.1 — Get the firmware (Mac, your download)
- Download the IPSW above **from Apple's CDN** (5.75 GiB), and verify the SHA-256 against the value above.
- It's Apple's software, for your own phone only: never put in git and never shared.
- From the IPSW's `BuildManifest.plist`, the **D22AP "Erase"** build identity names the three disk images we need:
  the **OS** image (root file system), the **SystemOS** cryptex and the **AppOS** cryptex. The script reads the names from the manifest, so nothing is hard-coded.

### R4.2 — Build the HFS+ root (Mac, one script I write)
`xnu/drg-build-root-mac.sh`, own code, following the layout the kernel side expects:
1. Attach the three APFS images read-only (`hdiutil attach -readonly -nobrowse`).
2. Create a **16 GiB case-sensitive journaled HFS+** image (`hdiutil create -fs "Case-sensitive Journaled HFS+"`), attach it, and **enable ownership** on it
   (otherwise macOS ignores file owners on disk images, and iOS needs root/mobile/_logd owners).
3. Copy as root with owners, modes, symlinks and **hard links** preserved: the OS root to `/`, SystemOS to `/private/preboot/Cryptexes/OS`, AppOS to `/private/preboot/Cryptexes/App`.
4. Hard-link the shared cache into `/System/Library/Caches/com.apple.dyld` (where dyld looks at `ignition_level=1`), and link cryptex-only files to their root paths.
5. Create logd's stores (`/private/var/db/{diagnostics,uuidtext}`, owner 272, `.migrated` markers) and the plain system keybag.
   The keybag's placeholder key is Nokia-named, not "SWEET".
6. Detach, run `fsck_hfs -fn`, and write SHA-256s.

### R4.3 — Bring-up settings for iOS (Mac, own script, each one justified for the Nokia)
`xnu/drg-root-tweaks.py`, own code. These are changes to **iOS's own configuration files**. Each one stays only if it applies to the Nokia:

| Change | Why on the Nokia |
|---|---|
| launchd: crashing daemons must not panic the kernel (`_PanicOnCrash` off) | first boots *will* have crashing daemons, and a panic would hide everything else |
| launchd: CommCenter jobs off | no baseband driver on the Nokia (modem not supported) |
| `/private/var/containers/{Bundle,Data/System,Shared/SystemGroup,Temp}` | on an iPhone these live on the data volume, which we don't have |
| DataMigration `LastSystemVersion` = 20H392 | otherwise a data migration runs on every boot |
| Setup skipped, activation state seeded | no Apple ID / activation servers; the device tree already carries the security-status properties |
| audio plug-in and camera recorder off | no audio or camera driver on the Nokia (those daemons crash-loop) |
| SpringBoard watchdogs off | 4 cores at 1.8 GHz with CPU-only drawing are slow |

The script records every file it changes in a log next to the image.

### R4.4 — Check and prepare on the laptop
- Copy the image to `F:\Nokia-HackiOs\ios-root\` (compressed for the transfer, since the image is mostly empty).
- Check the SHA-256 against the Mac's.
- Convert to an Android **sparse** image (`img2simg`, from `android-sdk-libsparse-utils` in WSL), which `fastboot` flashes in chunks.
- Extract the iPhone X device tree's `/product` node for `mkadt.py` (MobileGestalt identity), from `Firmware/all_flash/DeviceTree.d22ap.im4p`.

### Not in R4 (decisions for R5/R6)
- **R5:** `fastboot flash userdata` **erases Android's data partition**. Your go-ahead is needed then.
  Backups of the unique partitions are already in `F:\Nokia-HackiOs\backup` (they don't include userdata).
- **The root starts read-only** (our driver can't write yet). iOS writes to `/private/var` early, so the first R5 boot is expected to reach
  launchd and a few daemons, then hit write errors. Writes come in R6, with the same measure-first approach.

## What you'd do on the Mac

1. Download the IPSW (I'll give the exact link and the checksum command).
2. Run one command, which pulls the scripts from your fork and builds and checks the image (needs your Mac password for `sudo`).
3. Copy the result to this laptop.
