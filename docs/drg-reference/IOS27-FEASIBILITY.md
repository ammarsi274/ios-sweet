# iOS 27 on the Nokia 6.1 Plus (DRG): feasibility (started 2026-11-29)

User: "go for 27, we will apply fixes and patches gradually, otherwise 26.5".

## Facts so far
- iOS 27 devices: iPhone 11 / SE 2nd gen and newer (A13+), same as iOS 26 -> all userland arm64e.
- Image: `ios27/iPhone12,1_27.2.1_24B156_Restore.ipsw` (iPhone 11, 10,977,415,204 B, from updates.cdn-apple.com).
- Kernel: `kernelcache.release.iphone12b` = im4p, LZFSE (bvx2 at 56), 67,796,992 B Mach-O, cputype 0x100000c
  subtype 2 (arm64e), "Darwin Kernel Version 27.2.0 ... xnu-13432.42.3~28/RELEASE_ARM64_T8030".
  Newest public xnu source: xnu-12377.121.6 (macOS 26.5) -> no source for the iOS 27 kernel.
- System images are AEA1 profile 1 (symmetric): 141-08279-223.dmg.aea (7.99 GB), 141-10128-235.dmg.aea (2.42 GB),
  key from wkms-public.apple.com (redirect to fcs-keys-pub-prod.cdn-apple.com), PEM P-256.
- Own decryptor: ios-sweet/tools/ios27/aea_unwrap.py (HPKE base, RFC 9180, GCM tag verified),
  aea_probe.py (key schedule found by MAC), aea_decrypt.py (full archive, every segment MAC + SHA-256 checked;
  LZFSE from Apple's source bundled in apfs-fuse -> /root/ios27/liblzfse.so). Key schedule (verified):
  main = HKDF(key, salt, "AEA_AMK"+profile[4:8]); root hdr "AEA_RHEK" (mac|key|iv); cluster "AEA_CK"+u32,
  cluster hdr "AEA_CHEK" (MAC salt next+segment MACs); segment "AEA_SK"+u32 (MAC salt none);
  MAC = HMAC-SHA256(k, salt||data||u64le(len salt)). 141-10128: raw 6,178,209,792 B, LZFSE segments of 1 MiB.
- System cryptex 141-10128 decrypted (/root/ios27/10128.dmg, 6,178,209,792 B, every segment MAC + SHA-256 OK), APFS;
  shared cache /System/Library/Caches/com.apple.dyld: arm64e only, 82 files, 6.9 GB (copied to /root/dsc27).
- **CoreAnimation's OpenGL ES backend is still present in iOS 27**: same markers as iOS 16's cache (msgSend stubs for
  texImageIOSurface:..., attachImage:toCoreSurface:..., renderbufferStorage:fromDrawable:, create_surface_from_iosurface,
  CA::OGL::GLES). (Owner image of the stubs not yet mapped: confirm they are in QuartzCore.)
- **Instruction census** (tools/ios27/dsc_code_ranges.py + insn_census.c, __text/__stubs/__auth_stubs only):
  iOS 27: 931,236,881 code words, 4,759 images; NOT executable on ARMv8.0: 33,374,136 (3.58 %):
  retaa/retab 6,948,665; braa/blraa 9,251,279; braaz/blraaz 294,915; pac/aut/xpac register form 15,756,689;
  pacga 732; ldraa 22; LSE cas 46,880 / casp 2,667 / ldop+swp 1,042,970; fjcvtzs 1,130; sdot/udot 1,179;
  FP16 scalar 25,584; SHA3/512 1,424; ldapr 0; flagm 0. (+14,309,224 HINT-space pac/aut: NOP on v8.0, fine.)
  iOS 16 (runs today): 375,071,470 words, 2,308 hits total (rare paths/data lookalikes), no non-hint PAC.
- Consequence: PAC (~32M) = same-length static rewrite of the cache (retab->ret, braa->br, blraa->blr, pac/aut/xpac->nop)
  + kernel maps the cache's auth pointers unsigned. LSE (~1.09M) needs a non-same-length rewrite (LL/SC loops via
  per-image stub islands) or trap emulation (too slow at this count). Rare classes: trap-emulate or patch per site.
- Still to check: kernel interfaces of xnu-13432 (iOS 27) vs the newest public source xnu-12377.121.6.
- Kernel source: xnu-12377.121.6 (github.com/apple-oss-distributions/xnu tag, 18,026,277 B tar.gz, sha256 3898466e…)
  in WSL /root/xnu12377. syscalls.master: 557 numbers.
- **System calls** (tools/ios27/sysent_compare.py; iOS 27 sysent at kernelcache file offset 0xc310a8, 560 entries):
  10 numbers unused in xnu-12377 have handlers in iOS 27: 148 (2 args), 149 (3), 214 (4), 246 (1), 247 (1), 249 (5),
  352 (3), 372, 558, 559. 19 others differ only because iOS builds disable them (SysV IPC, NFS, sendfile, csrctl).
  Names of the 10: to read from libsystem_kernel's wrappers in the iOS 27 cache (not done yet).
- **iOS 26.5 is arm64e as well** (same A13+ devices): the PAC/LSE work is identical; 26.5 only removes the
  kernel-source gap (its kernel is the xnu-12377 family).
- Not yet compared: Mach traps, MIG subsystems, IOKit user-client ABIs the iOS 27 userland expects from our drivers
  (IOSurface, IOMobileFramebuffer, HID, ...).
- **Milestone 1b (2026-11-29):** tools/ios27/cs_rehash.py parses each cache file's embedded signature (header
  0x28/0x30 -> SuperBlob 0xfade0cc0 -> CodeDirectory 0xfade0c02). Proof on the original: 81 files, 448,721 page
  hashes, 0 mismatched. Patched copy: 227,536 mismatched before, all rewritten, 0 after (3 min). The CodeDirectory
  hashes (cdhash) changed, so Apple's CMS signature no longer verifies: our kernel must accept the cache by its
  page hashes (milestone 3).
- **Milestone 2 step 1, LSE census (tools/ios27/lse_census.c):** 1,092,517 sites in 950 images. ldadd w 359,774 +
  x 507,325 (79 %); cas 46,880 (b 17,382 h 56 w 3,508 x 25,934); swp 7,910; casp 2,667; ldclr 1,268; ldset 1,249;
  ldeor 121; smax/smin/umax/umin 92; st<op> aliases 66. Ordering: none 486,183, release 67,241, acquire 179,989,
  acq+rel 356,437. Top: WebCore 191,168, WebKit 82,866, Recon3D 63,520, libusd_ms 58,439, AppleCV3D 53,778,
  JavaScriptCore 48,072. Hot runtime: libobjc 546, libdispatch 725, libsystem_malloc 519, libsystem_pthread 101,
  libsystem_platform 87, libswiftCore 1,069, CoreFoundation 301, libsystem_kernel 30, libc++ 187, QuartzCore 2,809,
  UIKitCore 88, Foundation 407, dyld 51 (~6,900 in these 13).
  Design: tier 1 = kernel LSE emulation (port of 0902) for every site (correct, slow); tier 2 = stub-island rewrite of
  the hot runtime libraries; kernel counts traps per PC so newly hot sites get rewritten next.
- **Milestone 2 step 2 (tools/ios27/lse_regs.c, text_padding.py):** conservative forward scan at the 6,920 hot
  sites: >=3 dead scratch registers 787, 2: 164, 1: 349, 0: 5,620 (81 %); flags dead 4,452 (64 %). __TEXT padding in
  all 13 hot images: 0 bytes (segments packed). Cache address range 0x180000000-0x2de1d4000: 103 mappings, 79
  executable (4,589,273,088 B), 41 gaps totalling 463 MB (largest 106 MiB). Every hot site is within 62.6 MiB of a
  >= 1 MiB gap (b reaches +-128 MiB): 0 out of range.
  Design: kernel maps island pages into shared-region gaps (fixed offset from the cache, slid with it); site -> b stub;
  stub saves scratch regs below sp (kernel signal red zone raised to 256 B), saves NZCV when live, ldaxr/stlxr loop,
  restores, b back. All other sites: kernel emulation + per-PC trap counters.
- **Milestone 2 tier 2 done (2026-11-29):** tools/ios27/lse_stub.h (stub emitter), lse_stub_test.c (phone test),
  lse_island.c + dsc_layout.py (patcher). Phone test in TWRP (Cortex-A73/A53, no `atomics` feature): 300,000 random
  cases (every op/size/ordering/register mix, all other registers and NZCV checked) 0 failures; 8 threads x 200,000
  ldaddal + 200,000 casal increments: counter 3,200,000 exact. Patched /root/dsc27p: 6,920 hot sites -> 5,932 b stub,
  988 left to kernel emulation (casp/min/max), 0 out of range; 315,888 B of stubs in 6 islands
  (/root/ios27/lse.islands: 0x1800c0000, 0x188168000, 0x1900ec000, 0x19813c000, 0x1b0150000, 0x240128000).
  Checks: 5,932/5,932 site -> stub -> site+4 round trips; diff vs original 36,083,718 words, 0 outside code + signature
  regions; signatures rehashed, 0 mismatched.
- **Milestone 3, kernel series on xnu-12377.121.6 (2026-11-30):** replay of the 8796 series (84 base + 24 DRG,
  overlay applied) onto pristine 12377: 607 hunks, 54 failed, in 32 patches; most were knock-ons from four files
  (iokit/conf/files.arm64, serial_console.c, MakeInc.def, start.s). Ported patch by patch in a git tree
  (/root/port12377/git): 3 dropped as upstream (0001 clang flag, 0002 UIO_STACKBUF, 0005 pmap reserved field),
  14 ported by hand (PORTING.md lists each change), 88 unchanged, new 0081 (MASTER.arm64.drg rebuilt from 12377's
  MacOSX config, PPL-less nos_arm_* path, no CPU counters; no closed KDK SoC library for DRG) and new 0924. Fuzz
  review: 9 patches applied only with fuzz; every fuzzed hunk checked in place; one misplacement found and fixed
  (0015 query guard had landed in load_legacy_trust_cache). Export (xnu/patches-12377) re-applied with git apply
  to pristine 12377 = the ported tree, byte for byte; dxb's 26.0 patches apply on top except link_kdk and
  remove_applefeatures_include, which also fail on pristine 12377 (already upstream).
  Build route: dxb MACOS_VERSION=26.5 (macos-265 release: xnu-12377.121.6, hfs-715.120.4, libpthread-539.100.4),
  KDK 26.5 25F71 (in dortania's manifest), runner macos-26 with Xcode 26.5 (iig native, no pin).
- **Kernel facts read in xnu-12377 (no guesses):** (a) the built-in DRG AMFI (0025/0035/0036) never checks the
  CMS; cache files are accepted by their CodeDirectory + page hashes; the shared-region trust-cache check falls
  back to the root-owner path (query_trust_cache returns KERN_NOT_FOUND before touching amfi). (b) ml_grade_binary
  returns 0 for arm64e slices on an ARM64_V8 host: every iOS 27 binary would fail exec -> 0924 grades them 8.
  (c) slide info v3/v5 write authenticated rebases only under ptrauth_calls: on our non-PAC kernel those words
  kept their raw chain values -> 0924 stores the slid pointer unsigned. (d) signal red zone was 128 B; the stubs
  use sp-160..sp-136 -> 256 B. (e) nosys sends SIGSYS; the iOS 27 numbers now use enosys (logged once per number).
  (f) cache sub-file headers have no room for another mapping entry (24 free bytes, 32 needed), but every island
  starts exactly where its host file's only r-x mapping ends: tools/ios27/dsc_island_merge.py extends that
  mapping, inserts the island, moves and regrows the signature (6 files, 23 new page slots); islands read back
  byte-identical through the new mappings; 448,744 page hashes, 0 mismatched. No kernel mapping code needed.
  (g) the 22 ldraa/ldrab: 21 in libc++abi (exception unwinding) -> ldr pre-index / ldur (tools/ios27/ldra_fix.c);
  1 left in libsystem_m (ldrab x22, [x29, #-3640], offset out of ldur range).
