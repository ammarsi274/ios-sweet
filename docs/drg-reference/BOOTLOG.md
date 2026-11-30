# DRG boot log

One entry per boot: what changed, what was sent, and what was seen.

## 2026-11-26 Boot #65 (root r34 + kernel CI 45872328285 with 0923): pixels reach the display; SpringBoard never composited
- CI 45872328285 (208f08b): attempt 1 not acquired (15 min), attempt 2 got a runner 18:15 UTC, green; SHA256SUMS OK,
  check-armv80 OK, log "Applying patch ... 0923-drg-iosurface-row-align". #65 `b8977511…` (only the kernel new).
  r34 flashed 13:30 local (173 MB), verified in TWRP (fastboot boot needed a second try after the flash, known ABL
  quirk); boot_a #65, reboot 13:35:06. logs/live-boot65.txt; TWRP pull logs/pull65 (409 MiB changed in the first
  16 GiB + 8,983 MiB non-zero beyond, all 9,371 full chunks verified; /root/ipsw/phone65.img), files in logs/boot65.
- **0923 works:** display surfaces 6/7 now bpr 4608 (1152 px); GPU read-back 000000ff = CPU view of the surface
  000000ff at every sample (boot #64: CPU view 00000000). The GPU's output reaches the display memory.
- User: "messed up graphics" on screen (was plain black). Not measurable yet: the surface memory is black at all
  samples and the kernel logs only the first 16 swaps. Next build: text thumbnail of the presented frame in drgeagl.log.
- **iOS stays on backboardd's spinner** (3 draws/frame, a 96x96 LUMINANCE_ALPHA texture per frame) for 10,000+
  frames: SpringBoard (pid 216) runs (builds UI at 1281 s, signals widget extensions), texImageIOSurface never called.
- **Cause found in the pulled kernel.log:** at 172.27 s (2.7 s after the GPU restart) `DRG SURF: backboardd sel 6`
  = IOSurfaceClientWrapClientImage, refused by DrgSurface since 0920 (logged once per selector). CoreAnimation's GL
  path wraps client images as IOSurfaces (2026-11-20 analysis); with every wrap refused no client content can become
  a texture. Fix = implement sel 6/7 (wrap the caller's memory as an IOSurface) in DrgSurface (kernel, CI).

## 2026-11-26 Black GPU screen: cause measured in TWRP, fixed by patch 0923 (CI 45872328285) + root r34
- Boot #64 (r33, logs/live-boot64.txt): every frame = full-screen fill (program 3), a 96x96 LUMINANCE_ALPHA texture
  uploaded each frame (the boot spinner, program 5), a draw with program 0. GPU read-back of the frame's framebuffer
  = 000000ff (opaque black) everywhere; the display surface's memory after the CPU sync = 00000000 (alpha 0) at every
  sample, every sampled frame: the GPU's output never reaches the surface the display copies. texImageIOSurface
  never called in that phase.
- TWRP (Nokia's driver, bench -owngbuf 1125 2436 5 -gbufcraft -gbufstride N, logs/twrp-stride-*.txt):
  **N = 1136 px (backboardd's 4544-byte rows): 0 of 2,806,784 words written. N = 1152 px: 2,752,720 written, texels
  exactly in place** ((500,1000) holds x 500 y 1000, BGRA). Nokia's gralloc picks 1152 px for width 1125 itself.
- Cause: our IOSurface (DrgSurface.cpp sel 13) reported 64-byte row alignment -> CoreAnimation made 4544-byte rows.
- Fix: patch 0923 DRG_SURFACE_ROW_ALIGN 256 (-> 4608-byte rows, 1152 px). drg-precheck: every patch applied, 0 of
  29 files failed. Root r34 `ab20345a…` (libdrgeagl 7b6e8890: pixel check with real bytes-per-row, warning for
  pitches not a multiple of 64 px). 208f08b pushed; CI 45872328285 (push).
- User 2026-11-26: "you are just doing the dry boots" -> no more diagnostic-only boots; next boot only with this fix.
- Clutter removed: roots r27-r30, r32, phone55.img, old build dirs (WSL 134 -> 63 GB used, fstrim done).

## 2026-11-26 Boot #63 (root r32 = r31 + pixel check, kernel #62): the black screen, first facts
- User on #60 and #62: black screen after the Apple logo while the log showed GPU drawing at 24/s without errors.
- r32 flashed 12:15 (391 MiB, 73 runs), verified in TWRP (phone = r32.chunks); reboot 12:17:09; logs/live-boot63.txt.
- Self-test PASS (verdict 16), GPU drawing allowed. **Every frame = 3 full-screen DrawElements (6 indices) into
  fbo 1 (surface 6) / fbo 2 (surface 7):** (1) program 3, no texture; (2) program 5, unit 0 texture 4, 5, 6, 7...
  (a new texture every frame, no IOSurface known behind it); (3) **program 0** (nothing drawn).
- In boot #61's whole drgeagl.log only the display surfaces (6, 7, 46, 47) ever got an EGLImage: no content
  IOSurface was ever bound, and surface_image logs every failure -> content binds never reach it.
- Checked and **ruled out** (dyld cache disassembly, -[EAGLContext texImageIOSurface:...plane:invert:] 0x1d3f51efc):
  the stack layout is type 8 bytes at +0 (ldr x26,[x29,#0x10]), plane 4 bytes at +8 (ldr w25,[x29,#0x18]) = what
  m_texImageIOSurface reads. Only one initWithAPI (one context).
- r32's GPU read-back sampled fbo 0 (CoreAnimation unbinds before the frame end) -> no pixel data yet.
- Next: r33 `e564be98…` (libdrgeagl 3faa276e): every texImageIOSurface call logged with arguments/result; on sampled
  frames texture gen/bind/upload (+ non-zero check) and program switches; read-back from the frame's framebuffer.

## 2026-11-26 Boot #62 (root r31 + kernel CI 45854091163 with 0922): backboardd draws with the GPU, stable
- CI 45854091163 (ddfc9ce): 3 attempts not acquired (macOS arm64 capacity, GitHub fails a job after 15 min unacquired),
  attempt 4 got a runner 16:43 UTC, green 16:50; SHA256SUMS OK, check-armv80 OK (2,349,287 lines), log shows
  "Applying patch ... 0922-drg-touch-fingers.patch" and drg_ts.o compiled. #62 `35f92414…` (tools/drg-make-boot62.sh:
  #60's ADT, boot-args and shim; only the kernel new). boot_a flashed, --set-active=a, reboot 11:53:04 local.
- Live log logs/live-boot62.txt: fresh root -> self-test 60 s after SpringBoard: **flushall PASS, verdict 16 (2 s)**,
  backboardd restarted -> "GPU drawing allowed", ES3 context on Adreno 512, swaps on surfaces 6/7 ('b3a8').
- **No backboardd crash, no GL error, no shader failure, no attachImage 0x500** over 6,120 frames (~4 min, watching):
  41.7 ms between frame ends (24/s, 0 empty, 3 draws each), 0.24 ms GPU wait, CPU sync 5.2-5.6 ms per frame
  (boot #61: 12-18 ms); backboardd CPU 26.5 s user + 2.8 s sys per minute (CPU drawing #61: ~76 s): about 2.6x less.
  fb present 10.1 ms per frame.
- Touch: no corner (1079,2279) events (0922). The rectangle-texture filter shader was not used yet in this window.
- Still open: iOS redraws at exactly 24/s with work in every frame (cause not measured).

## 2026-11-26 TWRP (RAM only): ADSP, modem and the sound card running under Nokia's kernel; speaker path played
- Firmware: modem_a (vfat, ro) at /firmware, dsp_a (ext4, ro) at /dsp; adsp.*/modem.*/mba.mbn/wlanmdsp.mbn copied to
  /vendor/firmware (RAM); restart_level RELATED for every subsystem (a DSP crash restarts only that DSP, measured: the
  modem crashed 4x, TWRP stayed up). Script: ios-sweet/tools/drg-twrp-subsys.sh.
- ADSP (`/dev/subsys_adsp` held open): "Brought out of reset", SSCTL up, GLINK lpass up; ADSP opened apr_audio_svc
  but the apps side waited: the sound card needs the **service locator** (cmdline service_locator.enable=1).
- Nokia's helpers from vendor_b (research/vendor-qc, run through TWRP's /sbin/linker64 linked at /system/bin/linker64):
  **pd-mapper** -> sound card `sdm660-snd-card-drg` registered (2550 controls: logs/twrp-mixer-controls.txt), icnss
  found "msm/modem/wlan_pd" (instance 180) and registered for PD notifications. **rmt_storage + tftp_server** -> the
  modem stopped crashing (crash count stayed 4 over 70 s; without them: "Fatal error on the modem", reason unknown,
  every ~40 s). rmt_storage wrote modemst2 as Android does; EFS backed up first-hand after it:
  backup/efs-2026-11-26 (fsg/fsc = 2026-10-26 backup; modemst1/2 differ, the modem's working copies).
- Wi-Fi: stops at the host driver: TWRP's kernel (4.4.78, 2018) has cfg80211 + icnss but no qca_cld WLAN driver;
  vendor_b has no wlan.ko; the boot_a/b backups are a custom-ROM kernel (4.4.302, generic builder) -> not used.
- Speaker: TAS2557 at i2c-7 0x4c (QUP c1b7000, reset GPIO 73) needs TAS2557MSSMono_DRG.bin at its probe; TWRP repacked
  with it in the ramdisk (twrp/twrp-drg-tas-ram.img `dce75842…`, kernel/cmdline identical): "PG2.1 Silicon found", FW
  "DRG_DVT_v05_20180613". Route = mixer_paths_drg.xml "TERT_MI2S_RX Audio Mixer MultiMedia1"=1, pcmC0D0p 48 kHz
  stereo S16: tone-twrp played 96000 frames, drain ok, TAS2557 rate matched, its IRQ at the end (logs/twrp-tone2.txt).
  **Audible output not confirmed** (nobody at the phone). No ACDB calibration loaded (plain path).
- Bluetooth (same day): full download PASS through Linux's UART (bt-twrp).

## 2026-11-26 Ready for boot #62 (not flashed): root r31 built; kernel CI NOT started (permission refused while the user was away)
- **User 2026-11-26: "Yes, flash and boot".** r31 flashed 11:00 local (drg-flash-diff: 510 of 16384 MiB in 90 runs, OKAY) and
  verified in a TWRP RAM boot: phone's first 16384 chunks = ios16-root-r31.chunks exactly (logs/flash/after-r31.chunks).
- Kernel CI 45854091163 (ddfc9ce, workflow_dispatch 15:57 UTC) queued for a macOS arm64 runner; the push-triggered
  run 45847414287 (a3dd0b8) failed after 15 min: "not acquired by Runner ... capacity constraints".
- Root r31 `f17c90a2…` (tools/drg-make-r31.sh, logs/make-r31.txt) = r30 + libdrgeagl -DDRG_EAGL_GPU `52bf966b`
  (gralloc1 Lock/Unlock, per-surface CPU sync, empty-frame skip, rectangle textures, console tee) + drgles-bench
  `6b1b8b8b` (same flags). 6 chunks differ from r30 (0 2481 6888 7683 12097 12098); fsck = r30's; 5 other files r30's
  byte for byte; both new files signed, iOS 16, ARMv8.0 only.
- GPU rectangle-texture rewrite PASS on Nokia's Adreno in TWRP (rect-probe, b8cd79e).
- Bluetooth: full firmware download PASS in TWRP through Linux's UART (bt-twrp, a3dd0b8, logs/bt-twrp-run1..3.txt):
  patch last segment acked 140 ms after it (3 runs), NVM 19/19 acked, BD_ADDR 39:90:21:64:07:00 (as read), HCI 9.
  => boot #57's failure is the shim's UART receive, not the protocol.
- drg-port pushed (a3dd0b8). Kernel CI with 0922 still to start: `gh workflow run xnu -R ammarsi274/ios-sweet --ref drg-port -f board=drg`.
- Report for a regular user: drg/REGULAR-PHONE-GAPS.md.

## 2026-11-26 Boot #61 (same r30/#60 images): charging test; `reboot -p` from TWRP with the cable in restarted into iOS
- 01:50 `adb shell reboot -p` in TWRP (RAM boot), USB in. The phone started iOS, no charging screen; ran ~7 h (24 swaps/s, CPU drawing, 43-45 °C, 92% -> 73-78%).
- Shim log (userdata last 64 MiB, read-only dd in TWRP, logs/boot61/shim-log.txt; only one copy there = this start):
  `pon reason 08-0b 0c-0f 00000003 00000000`, `pon fault c8-cb cc-cf 00801000 00000000`, `pon charger mode seen 2` (bootargs had NO androidboot.mode=charger).
  PON_REASON1 0x03 = bits 0 and 1 (Qualcomm qpnp-power-on.c table: hard reset, SMPL); the USB charger bit (4) is clear. So this start was a reset, not a charger insertion,
  and ABL booted normally. The shim's charger path (drg_charger_mode) was NOT exercised; the test needs: phone off with the cable OUT, then plug the cable in.
- **Retest (09:3x): cable out, TWRP Power Off, cable in -> CHARGING SCREEN WORKS** (user: black background, white and yellow text). First real run of drg_charger_mode.
- Ghost touches seen by the user: live log `DRG HID: touch 2 down at 1079,2279` (corner clamp) = the finger-2+ bug fixed by 0922 (not flashed yet).
- TWRP pull: logs/pull61 (351 MiB in 81 runs vs pull60; applied to /root/ipsw/phone55.img, 350 chunks verified; chunk 49336 lies past the image end). Files in logs/boot61.

## 2026-11-26 Boot #60 (root r30, kernel CI 45762997330): GPU drawing ran ~15 min, then backboardd crashed; touch bug found
- Live log over USB works (drgusb=2, usbipd + WSL keeper): logs/live-boot60.txt. TWRP pull: logs/pull60 (841 MiB changed), files in logs/boot60.
- Self-test: flushall (mode 16) PASS in 3 s, verdict written, backboardd pid 57 restarted. (The live log's first "exec backboardd" line is pid 215, so from the live log alone I first concluded wrongly that no restart happened.)
- backboardd 215 drew with the GPU (drgeagl.log): ES3 context on Adreno 512, frames 41.7 ms apart (24/s, also while idle), 0.28 ms GPU wait, 10.8 ms CPU sync per frame; backboardd ~35 s user CPU per 60 s (boot #59, CPU drawing, idle: 4.7 s). attachImage of IOSurface 6 ('b3a8') failed: glEGLImageTargetTexture2DOES error 0x500.
- At 1072.8 s: "gralloc1 function 18 requested (not provided)", then CRASH backboardd[215] sig 11, pc 0x0 (EGL called gralloc1 Lock through NULL). backboardd 285 stayed on CPU drawing and set the fault mark (as designed).
- Fix (not yet in an image): bionic/gralloc.c provides 17 GetNumFlexPlanes and 19 LockFlex (unsupported), 18 Lock (waits for and closes the acquire fence, returns the IOSurface CPU address), 20 Unlock (release fence -1). libdrgeagl builds (-Werror, ARMv8.0 check OK).
- Touch bug: after the first tap (536,1211), a second contact streamed at 1079,2279 (clamped), ids cycling 2-9. drg_ts.c read finger 2+ from 0x8158; HMD gt9xx.c puts them at 0x8157 (0x814F + 8 i). Fixed in xnu/drg-src/bsd/dev/drg_ts.c (also drops n > 10 like HMD). Needs the next kernel CI.
- Open: why 24 frame ends/s while idle on the GPU path (the interval stayed 41.7 ms while the CPU sync varied 10.6-17.8 ms, so it is paced, not a saturated loop); the 'b3a8' attach error.
- Prepared offline after the pull (nothing built into an image, nothing flashed):
  - gralloc1 18/20 (Lock/Unlock) + 17/19 (unsupported, never NULL): bionic/gralloc.c.
  - libdrgeagl: frames with no draw/upload since the last frame end skip glFinish and the CPU sync; the CPU sync invalidates only surfaces drawn into this frame (framebuffer -> colour texture -> attachImage surface tracking; unknown -> all), kgsl_ios_dirty_tracking/kgsl_ios_surface_dirty (bench self-test unchanged). Per-120-frame log now has empty frames, draws and MiB invalidated, to answer the 24/s question.
  - attachImage: pending GL errors are drained (and logged) before glEGLImageTargetTexture2DOES; the error log names the target and surface (boot #60's 0x500 may have been stale).
  - Builds: libdrgeagl (-DDRG_EAGL_GPU) e4d2da8d..., drgles-bench (iOS) 6667273b..., both -Werror and ARMv8.0-checked. Linux TWRP bench not rebuilt.
  - Kernel: patch 0922-drg-touch-fingers.patch (p0922-make.sh); drg-precheck: series applies, 29 files compile, 0 failed. No CI run yet.
  - drgeagl and the boot self-test now also write every log line to /dev/console (host_log_tee), so the USB live log shows them without a TWRP pull. Builds: libdrgeagl 5a2ef2f0..., drgles-bench 00fbc933...
- 24 swaps/s is not GPU-specific: boot #59 (CPU drawing) also swapped exactly 1000 per 41.67 s from 213 s to ~1020 s, then stopped (fb 574, 63, 1 frames/min), right after a burst of poster and widget extension launches at ~1005 s. Boot #60: 24/s from 214 s to the crash. Something iOS shows animates at 24/s (which screen: not measured); the new per-window counters plus a note of what is on screen will tell.


## 2026-11-20 GPU render target 1,324,512/2,740,500: model, map, TWRP repro, root r26 built (not flashed)
- **Model (offline, `gpu/drgles/tools/rt-model.py`):** of the families tried, only these give exactly
  1,324,512: (a) **GMEM bins drawn as a row-order prefix**, e.g. **288x224 bins (4 x 11 = 44), bins 0-20
  right** = rows 0-1119 complete + x 0-287 of rows 1120-1343 (1,260,000 + 64,512). 288x224 x 4 B = 258,048 B
  fits the A512's GMEM 0x44000 (DEVICE_INFO, as Linux); 1125/4 -> 288 and 278,528/(288*4) -> 224 is the
  freedreno-like choice (guess: the blob's own bin choice is unknown). Other bin sizes in the same family
  give the same rows (1120 = 5 x 224 = 10 x 112). (b) Rectangles with no natural bounds (864x1533, 1008x1314,
  ...). **Rejected:** byte prefixes/suffixes (not cache-line aligned), the 2 MiB VA pieces of the import,
  4K-1M sub-page subsets, R/B swap and other value coincidences.
- **Guess, not evidence:** 21 bins x ~780 B of per-bin commands ~ one 16 KiB IB1 object (the fault dumps show
  0x4000 IB1 objects): the commands after the first IB1 chunk may not run on iOS. Our KGSL layer silently
  skips cmdlist entries without KGSL_CMDLIST_IB ("GPU_COMMAND entry flags 0x0 skipped", logged once per
  process, in every self-test since #53; Linux KGSL would refuse such a command). Every other iOS GPU test
  is a single bin (256x256), so this is the first multi-bin rendering on iOS. TWRP rendered the same buffer
  (crafted handle, BGRA, one draw) with all 2,739,375 texels right (`logs/twrp-craftgbuf-fmt5.log`).
- **Diagnostics (ios-sweet 5bb9364, host test `test/rt_map_test.c` PASS, kgsl_ios/kgsl_flush/verdict tests
  PASS):** the self-test now logs `selftest: render target map: …` (count; wrong texels as zero / clear
  colour / older frame k' / other position / other; 64x64 block map; right column runs per band of rows),
  the surface through the import's own WC mapping (`… through the import's mapping …`), one `submit:` line
  per GPU_COMMAND of the 60 frames (every cmdlist entry's flags, address, size), and at the end `submits: …
  N entries without the IB flag`. The bench imports nothing r25's did not.
- **TWRP repro** (Nokia's KGSL): `tools/drg-twrp-rt-repro.sh` (TWRP RAM boot, adb root) pushes the bench
  `logs/drgles-bench-rt` (`94491206…`), the driver to /tmp/adreno, gralloc + libs to /vendor, runs
  `drgles-bench -owngbuf 1125 2436 5 -gbufcraft -gbufframes 60 /tmp/adreno` (the iOS buffer: BGRA, our
  handle rows = h, our gralloc, the self-test's 60 frames), pulls `logs/twrp-rt-frames-*.log`.
- **Root r26** = r25 + this bench only (`tools/drg-make-r26.sh`, log `/root/ipsw/r26-make.log`):
  `/root/ipsw/ios16-root-r26.img` SHA-256 `38c27d79607be8ef4daf5804cc8899b8ce87d2d5503225538d3bcbfca74585fe`,
  chunk list `ios16-root-r26.chunks`, **6 chunks differ from r25** (0 2481 6888 7683 12097 12098). Bench
  `867e72ec…` (r25: `f3ac7077…`), owner/mode 0:0 755 as r25; libdrgeagl, libdrgposter, backboardd,
  PosterBoard, the job plist and launchd.plist r25's byte for byte; fsck = r25's; verdict dir empty. The new
  bench changes the verdict key, so the first boot of r26 runs the self-test (verdict still "none" unless the
  render target passes). Not a fix.

## 2026-11-20 Shim B2/W2/A1 prepared for the next boot (not built into an image, not booted)
- Order before XNU (shim.c call site only): **B2** (drg_bt.c: B1 + firmware download), **W2** (drg_w1.c: W1 + 30 s
  SMEM watch), **A1** (new drg_a1.c: TAS2557 I2C probe + ADSP PAS 1 boot/shutdown); last line `hw tests log bytes`.
- B2 [F from files]: bluetooth_a is FAT16 with **4096-byte sectors** whose boot sector claims 64 MiB on the 1 MiB
  partition (drg_fat.c now takes 512-4096 byte sectors; oversize allowed, every read bounded by the partition).
  crbtfw21.tlv header: product 0x000a, rom_build 0x0201 = boot #56's EDL answer (NN formula confirmed by the header;
  crbtfw20 = rom 0x0200, crbtfw11 = 0x0101), patch_version 2, byte 14 (upstream download_mode) = 3. crnv21.bin is a
  type-4 container (sub-TLVs 2 and 3), tag 17 = 82 01 11.., tag 27 = 01. HMD btqca.c can never download this chip
  (its size if/else rejects every file; 116552 B > its 100 KiB limit). Download as btqca.c: 243-byte 0xFC00/0x1E
  segments; ack mode measured on segment 0; NVM tag 17 byte 2 -> 0 (115200); HCI reset; Read_BD_ADDR,
  Read_Local_Version, EDL version; in-band sleep bytes handled (FD -> FC, wake before a command after FE).
- W2: same W1 sequence, log packed (~150 lines instead of 259); watch 30 s, each second RMB/wdog pending/SMP2P item
  435 "slave-kernel"/SSR reason 421 first byte/GLINK items 478-480; full SMP2P + reason string + GLINK at the end.
- A1: TAS2557 0x4c on QUP 0xc1b7000 (gpio26/27 mux 3, reset GPIO73 5 ms low), reads regs 0x00/0x7f/0x03/0x25 only.
  ADSP: adsp.mdt + b02-b22 from modem_a (region 0x92a00000+0x1e00000 exactly = the DT pool), proxy votes rwlc
  (pm660l_l9_level) 0x180/100 mA + clk0, PAS init/mem_setup/load/auth, 5 s watch (SMP2P 443, reason 423), PAS
  shutdown, rwlc vote removed.
- Offline results: shim objects compile clean with the shim flags (-Wall -Wextra, 0 ABS64 in C objects), full link
  OK (_end 0x758000). Host sim `shim/test/hwtest_sim` 18 scenarios PASS (base, MSS crash string, every-segment acks,
  NVM nack, TAS absent, ADSP auth fail, and all W1/B1 injections); host sim log for the three tests 12.1 KB
  (+ 8.7 KB before them on #56 = ~21 KB of 32 KiB). fat16_test PASS on modem_a and bluetooth_a.

## 2026-11-19 Root r25 built (not flashed)
- `/root/ipsw/ios16-root-r25.img` SHA-256 `6b8fa1747638558d169639f9e8a868d47ae4b4e252590502ccc2b68381c62e71` = r24
  (`e54d42c2…`) + the changes below; chunk list `ios16-root-r25.chunks` (`e330450d…`), **14 one-MiB chunks differ from
  r24** (0 717 877 878 2481 6882 6886 6888 7682 7683 8209 8210 12097 12098). Script `tools/drg-make-r25.sh`, log
  `/root/ipsw/r25-make.log`. fsck = r24's report. bench `f3ac7077…`, libdrgeagl `694ad250…` (signed, iOS 16, ARMv8.0
  OK, install name `/usr/local/lib/libdrgeagl.dylib`); libdrgposter and PosterBoard = r24's byte for byte.
- **New facts (code reading, not measured):** (a) XNU's `dcache_incoherent_io_flush64` (osfmk/arm/caches.c 153,
  DRG has no `__ARM_COHERENT_IO__`) does a **set/way flush of the calling core only** once the length reaches
  `c_bulksize_op` = the L2 size (cpuid.c 367). So DrgGPU's flush at SURFACE_MAP and its OBJ_SYNC are not a reliable
  clean/invalidate for an 11 MB surface; userland dc civac by VA (broadcast) is used instead. (b) Boot #55's log shows
  Nokia's driver calling **IOCTL_KGSL_GPUOBJ_SYNC 18 times** and getting EINVAL (not implemented).
- (1) Coherency (`gpu/drgles/kgsl_ios.c`): GPUOBJ_SYNC implemented as HMD kgsl.c (1..128 entries, unknown ids skipped,
  CACHE_RANGE), dc civac for every op; every IOSurface import gets one dc civac over its whole range when imported
  (before the GPU writes it); new `kgsl_ios_cpu_sync()`: waits (DrgGPU WAIT) for every context's last submitted
  timestamp, then dc civac over each live import marked GPU-written (`kgsl_ios_surface_gpu_written`), dsb sy.
  Callers: libdrgeagl after every frame's glFinish (surfaces from attachImage:toCoreSurface:, i.e. what the display
  reads); bench -selftest after the render-target frames, before IOSurfaceLock. **flushall is the default flush mode.**
- (2) Self-test: flushall first; mode 4/delay/8 only if flushall fails (diagnosis); verdict = first pass.
- (3) Once per root image: launchd job `com.drg.gpuselftest` = `drgles-bench -selftest-boot
  /private/var/db/drg/gpu-selftest 60`, Nice 10, LowPriorityIO, no POSIXSpawnType Interactive. Keeps a cached verdict
  whose key (FNV-1a 64 of bench + libdrgeagl + `kern.version`, `gpu/drgles/verdict.c`) matches and no fault mark
  (`/private/var/tmp/drgeagl-fault`); otherwise waits for a SpringBoard process (≤600 s) + 60 s at nice 10, runs, writes
  the verdict (tmp + rename, 0644). `/private/var/db/drg` is in the image (root 0755, empty), so the first boot of r25
  runs it.
- (4) backboardd: **LC_LOAD_WEAK_DYLIB `/usr/local/lib/libdrgeagl.dylib` in `/usr/libexec/backboardd`** (generalized
  `drg-root-poster.py --weak`; 552 B header room, ncmds 63→64, all 280 page hashes verify, entitlement blobs unchanged,
  cdhash `12b9021d…`; only pages 0-1 and the signature changed, size unchanged; `7b8c4be7…`). DRG AMFI (patch 0035):
  every signed binary on the root fs is platform, XML entitlements from the signature, no trust cache — same as
  PosterBoard in #55, which loaded. libdrgeagl's constructor (backboardd only) reads the cached verdict **without
  waiting**: unless "mode N" with a matching key, no fault mark and not tried before in this boot
  (`kern.bootsessionuuid`), it replaces nothing (CPU drawing, as before). A GPU fault, or a backboardd restart in a GPU
  boot, writes the fault mark → CPU until the next self-test. Log `/private/var/tmp/drgeagl.log`.
- Host tests PASS: `kgsl_flush_test` (cap1.bin; + GPUOBJ_SYNC, import clean, cpu_sync wait-before-invalidate, only
  marked surfaces, destroyed contexts dropped, default flushall; mutations of each fail it), `kgsl_ios_test`,
  new `verdict_test`. New libSystem imports of the bench (proc_listallpids, proc_name, setpriority, sysctlbyname,
  rename, mkdir, unlink, chmod) all found in r24's dyld shared cache.
- Risks: libdrgeagl now loads into every backboardd (a crash in its constructor = backboardd crash loop = no
  display; constructor only reads 2 files + 2 sysctls); a weak dylib that fails to load (not missing) is assumed
  ignored by dyld (guess, unmeasured); GPU drawing that is wrong but faults nothing would show from the 2nd boot on
  (recovery: reflash r25, which removes the verdict); cpu_sync cost per frame (11 MB dc civac) unmeasured.
- Pass criteria next boot (#56, first boot of r25): lock screen as #55 (CPU drawing); drgeagl.log "loaded into
  backboardd", "no cached verdict … staying on CPU drawing"; drgles-selftest.log "selftest-boot: … SpringBoard
  running", flushall VERDICT PASS incl. "IOSurface render target … 2740500 of 2740500", "CPU sync … 1 surface(s)",
  GPUOBJ_SYNC lines, "verdict 16 … written"; no lag before SpringBoard + 60 s. Boot #57 (no reflash): "kept, self-test
  not run", drgeagl.log "GPU drawing allowed with self-test mode 16", frame lines with CPU sync ms.

## 2026-11-26 #59 results, then CI 45762997330 + r30 + #60 built (not flashed)
- #59 (r29): self-test PASS (verdict 16), backboardd restarted onto the GPU, **no backboardd crash** (0920 works),
  but the render thread got EGL_BAD_ACCESS (0x3002) on every frame → black screen (kernel alive: iOS USB device
  present); also IOCTL_KGSL_TIMESTAMP_EVENT (0x33) refused → `ioctl_kgsl_syncobj_create (5, 3, 0) fail 22`.
- Fixes: ae4f7b4 (GL table calls off the frame thread give the context back), ac667b2 (TIMESTAMP_EVENT fences:
  fd of ours + (ctx, ts) pairs; SYNC_IOC_WAIT/MERGE, poll, dup, close). 0921 (a453cf9): console ring (1 MiB) fed in
  _cnputs before the GUI mute, 0918 un-stubbed → live log UDP to 192.168.7.1:5140; tools/drg-livelog.sh (usbipd-win
  5.3.0 installed by winget, AutoBind policy for 1209:0001 added by the user).
- CI 45762997330 (a453cf9): runner at once, green 10 min; SHA256SUMS OK, check-armv80 OK, drgusblog/drg_log_copy/
  drg_log_position/ud_log_thread present. r30 `41b9315d…`; #60 `f720cb84…`.

## 2026-11-26 TODO for the next kernel CI (user: "with the next CI, enable it")
- Live kernel log over USB: drg_usb.c's drg_log_copy/drg_log_position are stubs on DRG (patch 0918: the ring lived
  in the other phone's drg_ufs.c). Give DRG a log ring the console feeds and stream it as UDP to 192.168.7.1:5140 every
  100 ms (as sweet 0077). PC side: usbipd-win attaches the phone (VID 1209 PID 0001) to WSL (cdc_ether), WSL listens.

## 2026-11-25 #59 + r29 flashed and booted (user: "Yes, flash and boot")
- drg-flash-diff r29 (23:43-23:45, battery 85 %), `fastboot flash boot_a shim-drg-boot-59.img` OKAY,
  `--set-active=a`, reboot 23:45:14 → iOS USB 23:46:26 (72 s).

## 2026-11-25 Kernel CI 45754474135 + root r29 + boot image #59 built (not flashed)
- CI 45754474135 (4b0db16: 0919 power-off constants, 0920 IOSurface sel 1/6/7 refused): runner on the first try,
  green in ~10 min; SHA256SUMS OK, check-armv80 OK, strings present.
- r29 `d8be1e4f…` = r28 + bench `c3260d74…` + libdrgeagl `4aad3a4b…`, both with -DDRG_EAGL_GPU (backboardd GPU on,
  self-test restarts backboardd once); includes c0f470f (context borrow/give back) and 475c745 ('b3a8').
- #59 `b84d7de6…`: kernel 45754474135, ADT + boot-args from #58's payload (drgusb=2 once), shim, hw tests off.
- Cleanup (user): roots r24-r26, old boot images #36-#56 and payloads (payload-boot50.bin was the scripts' source
  of ADT/boot-args: now #58's payload), CI 42167161659; WSL vhdx compacted 113 → 77.7 GB.

## 2026-11-24 Kernel CI for 0919/0920 not run: GitHub macOS arm64 capacity
- drg-port 4b0db16 (0919 power-off constants, 0920 IOSurface sel 1/6/7 refused; precheck: series applies, 28/28
  compile). Runs 45438698318 (16:34) and 45441692544 (16:50 UTC): the build job was never given a runner and was
  cancelled after 15 min. Annotation: "The job was not acquired by Runner of type hosted even after multiple
  attempts" + "Due to capacity constraints, jobs targeting macOS arm64 runners may experience longer queue times."
  Repo public (no minutes limit). Library fixes committed meanwhile: c0f470f (context borrow/give back), 475c745
  ('b3a8' plane 0), build checks without grep -q.

## 2026-11-20 backboardd GPU crash: root cause found (offline, dyld cache from r27 copied to WSL /root/dsc)
- IOSurfaceClientGetBulkAttachments (0x1a3983fb8) copies <=0x70 B from `[client+0x70] + 0x30`; the client
  constructor (0x1a3980bc8) memcpy's the kernel's 0xa68 lock result to client+0x68, so client+0x70 = result+0x08
  (the state page, which DrgSurface fills for create/lookup).
- Selector map of IOSurface.framework (objdump of the cache): **sel 6 = IOSurfaceClientWrapClientImage** (input
  struct 0x20: +0 address, +8 w0/w1, +0x10 pixel format, +0x14 bytes per element, +0x18 w3/w4; output = lock
  result) and sel 7 = WrapClientMemory; both build a client from the result. backboardd made sel 6 **3 times**
  (= the 3 crash reports); DrgSurface "accepts and ignores" it: success with a zero result → client+0x70 NULL →
  SIGSEGV at 0x30 in iosurface_get_edr_factor. CoreAnimation wraps plain images as IOSurfaces only for GL.
- Fix (kernel, DrgSurface): sel 6/7 must fail (or really wrap the caller's memory), never return a zero result.
  Also seen: sel 0/1 = create/CreateChild, 4 lookup, 34 lookup by port, 5 release, 9 SetValue, 27
  SetBulkAttachments, 32 GetGraphicsCommPageAddress.
- Root r28 (backboardd GPU off, no restart) being built as the safety image; not flashed.

## 2026-11-20 #58 results (TWRP; `logs/pull58/`, `logs/boot58/`)
- User: lock screen after a long spinner (first start of r27), lag, clipped wallpaper; later boots: touch stopped,
  a screenshot by itself, download mode.
- **Self-test on iOS PASSES:** flushall, "IOSurface render target: 2740500 of 2740500 texels" OK, verdict mode 16
  (self-test 2-6 s). The stride fix is confirmed on the phone.
- **GPU drawing reached backboardd:** restart → drgeagl "GPU drawing allowed with self-test mode 16", EAGLContext
  ES3 on "Adreno (TM) 512" OpenGL ES 3.2. Then: `eglMakeCurrent failed on thread …: EGL error 3002` (CA renders
  on another thread), `IOSurface 6 1125x2436 'b3a8' bpr 4544 planes 2: not supported`, and **backboardd SIGSEGV x3
  at 0x30**: `_platform_memmove ← IOSurfaceClientGetBulkAttachments ← CA::Render::iosurface_get_edr_factor ←
  CA::WindowServer::IOSurface::wrap_buffer ← GLESContext::retain_image ← bind_image ← render_contents_background`
  (our IOSurface stand-in has no bulk-attachment memory; the CPU path never asks).
- Fault mark set ("backboardd restarted in a boot that used the GPU"); later boots: the self-test reran, cleared the
  mark and restarted backboardd onto the GPU again → the crash repeated each boot (likely the touch/button breakage).
- Needed (userland, no CI): bulk attachments (or interpose IOSurfaceGetBulkAttachments), make-current per thread,
  'b3a8' (2-plane) surfaces, and no automatic GPU retry after a backboardd GPU crash.

## 2026-11-20 #58 + r27 flashed and booted (user: "Boot for GPU now")
- drg-flash-diff r27 (13:32-13:34, battery 84 %), `fastboot flash boot_a shim-drg-boot-58.img` OKAY,
  `--set-active=a`, reboot 13:34:08 → iOS USB 13:35:20 (72 s). Expected: self-test 60 s after SpringBoard,
  verdict mode 16 if it passes, then one backboardd restart onto GPU drawing (drgeagl.log).

## 2026-11-20 Root r27 + boot image #58 built (not flashed)
- r27 `8cfed0df…` = r26 + bench `e1ec816a…` + libdrgeagl `9c65d206…` (both with the 3ac80fe stride fix; bench also
  restarts backboardd once after a passing self-test, so GPU drawing starts in the same boot); fsck = r26's, 5 other
  files byte for byte, both signed/iOS 16/ARMv8.0, install name = backboardd's weak load command; chunks 0 2481
  6888 7683 12097 12098 differ. Host tests: kgsl_ios_test PASS, kgsl_flush_test PASS on cap1.bin and rt1.cap.
- #58 `5f03b4a6…`: #54 payload, shim HEAD with SHIM_CFLAGS= (no hw tests: #57 panicked after them).
- Open: G4R objects 0x37/0x38 (later capture submits 0x6300/0x7380) still differ from Linux.

## 2026-11-20 GPU render-target bug FOUND and FIXED (RAM-only loader tests, no iOS boot, nothing flashed)
- G4R runs from RAM (`fastboot boot`, then TWRP RAM boot; log at LBA 101,040,863), user-approved:
  - 487cd1c (diff dump + VSC regs): 37/44 bins again, deterministic; obj 0x37 ours 0x13… vs Linux 0x17…,
    obj 0x38 ours = its old contents vs Linux a GPU-drawn gradient; VSC pipe regs read 0.
  - 3aa42e2 (KGSL preemption framing, ctx 2 fine grain): identical result → preemption ruled out.
- Offline decode of rt1.cap: the frame's 44 bins of 288x224 are split over submits 0x3181/0x3182 (bin rows 0-7),
  0x4200 (row 8) for pass 1 and 0x4201/0x4202/0x5280 for pass 2; 0x4200 and 0x5280 are the only submits with
  **cmdsize 64, numcmds 2**, and their second command object sits at **+32** (0x7fffb7000 2912 B; 0x7fffbb000
  2420 B, flags IB): the frame's last bins. **HMD kgsl_drawobj.c (fetched) steps every list by sizeof(entry)**
  (add_cmdlist line 1072 `ptr += sizeof(obj)`; memlist, synclist likewise) and copies min(size, sizeof).
  kgsl_ios.c (iOS) and the shim replay stepped by cmdsize: the second IB was the "flags 0 filler" and was skipped.
- Fix 3ac80fe: kgsl_ios.c cmd/obj/sync lists, kgsl_cap.c log, shim replay parsers at sizeof stride.
- **G4R with the fix (13:15-13:18): 2,740,500 / 2,740,500 right, 0 untouched, RESULT PASS.** Objects 0x37/0x38
  (later submits 0x6300/0x7380, single IB) still differ from Linux: open.

## 2026-11-20 G4R: loader-only GPU replay of the iOS self-test frame (user: "Yes, run it"; RAM, no flash, no iOS)
- Capture in TWRP: `research/vendor-adreno/capture/rt1.cap` (`12ebdb57…`, 8.8 MB; 1 frame of the 1125x2436 pattern,
  Linux right 2,740,500/2,740,500, `logs/twrp-rtcap1.log`) and rt60.cap (`9b7c8abc…`, 60 frames). The import is not
  recorded: GPUOBJ_INFO gave GPU address 0x500000000, 0xad4000 B, id 41, stride 1152 px.
- Shim 24eb722 + 511049e: `SHIM_CFLAGS=-DDRG_GPU_RT_REPLAY DRG_GPU_CAPFILE=rt1.cap build-drg.sh` (no payload, no hw
  tests) → `shim-drg-gpurt.img` (`0ffc61a7…`); log in its own scratch place (+0x300 → LBA 101,040,863). The first
  run's log was overwritten: after the test (back in fastboot) the phone started boot_a (#57) and its log took the
  same place. Second run: `--set-active=a`, `fastboot boot` 12:55:07, fastboot 12:57:47, TWRP RAM boot at once.
- **Result: our drgpu core also draws the target incomplete.** 11 submits run, all retired, no fault; 0x22c objects
  compared, 0x229 = Linux (0x37 and 0x38 differ, both in submits after the target frame). Target: **2,332,512
  right, 407,988 untouched (still 0xee), 0 wrong** (`logs/gpurt/gpulog.txt`). Map = 288x224 bins, 4 x 11 = 44:
  bin rows 0-8 complete (rows 0-2015), bin row 9 only its first bin, rows 2240+ untouched → 37 of 44 bins drawn
  (iOS: 21 of 44, by the earlier model). So the bug is in the shared core (or the GPU setup), not in kgsl_ios.
- Start registers (drgpu_start.h, HMD ftrace) include UCHE_GMEM_RANGE 0x100000-0x143fff, VSC/UCHE/RB addr mode 1,
  as Linux. Every object's map length = its alloc size. Cause not found yet.

## 2026-11-20 #57 (r26 + shim 1b12c9d): loader ran, then a panic before iOS userland (user: "I think theres a panic")
- Flash: drg-flash-diff r26 OKAY (battery 12 %), `fastboot flash boot_a` #57 OKAY, reboot 09:27:56; no iOS USB.
  User: panic on screen; then Volume Up → TWRP. Loader log `logs/pull57/cpuprobe.txt` (619 lines, hw tests
  0x45d1 B): all tests completed and the log was written, so the panic came after the loader.
- No kernel.log/selftest/drgeagl files on the volume (r26 flash starts empty): XNU did not reach userland.
  Cause unknown (no photo). Suspect [E]: A1's spare-core RAM probe `a1 ram touch 92a00000 fffffffe` left a
  Gold core stuck, and XNU's CPU_ON of that core fails; #56 (same W1, no A1/B2/W2) booted.
- B2: patch and NVM read and checked (crbtfw21 crc 719bada6, NVM tag17 0x11 → 0), 480 segments of the patch,
  segment-0 mode 1 (only the last acked), **last segment (idx 0x1df) no ack (rc -2)**, end rc -25.
- W2: modem authenticated; `smem probe FAIL addr 861ff000 rc -4` (SMEM not readable that way); watch 30 s, 4 lines.
- A1: QUP I2C probe failed (rc -2, state -4) → TAS2557 not read; ADSP region RAM touch failed at 0x92a00000 →
  STOP step 3 before any PAS call.

## 2026-11-20 TWRP render-target comparison + #57 built (not flashed)
- TWRP RAM boot (no iOS boot): `tools/drg-twrp-rt-repro.sh` (state check fixed for "recovery"), bench
  `94491206…`, Nokia's KGSL + blob + our gralloc handle, same 60 frames into 1125x2436 BGRA (stride 1152 px):
  **2,740,500 / 2,740,500 texels right**, RESULT PASS (`logs/twrp-rt-frames-20261120-092402.log`). So the iOS
  48 % is in our iOS path. Linux also gets cmdlist entries with flags 0x0 (54 of 136; gpuaddr 0x1, size
  512,866,639,872 B: filler) and accepts them, rc 0: skipping them on iOS matches Linux (lead ruled out).
  Linux per frame: 3 submits, IB1 ~5.5-6 KB + ~2-2.5 KB.
- #57 (`f8c40f36…`): #54 payload; shim 1b12c9d (B2 BT firmware download, W2 modem 30 s SMEM watch, A1 TAS2557
  probe + ADSP PAS boot). Root r26 (`38c27d79…`): r25 + render-target map and per-submit log (5bb9364).

## 2026-11-20 #56 results (TWRP RAM boot; `logs/pull56/`, `logs/boot56/`)
- **W1: modem authenticated.** `w1 q6 running? 7 100` (not running), PBL status 1 (0x45 ms), MBA status 1,
  `MBA boot done`, metadata auth status 3, `w1 auth status 4`, **`w1 MODEM AUTHENTICATED`**; then watch +
  shutdown as designed. Nokia's own modem firmware ran under TZ authentication on our loader.
- **B1: full HCI answers.** Breaks at power-up counted; HCI Reset `04 0e 04 01 03 0c 00`; Read_Local_Version
  manufacturer 0x1d (Qualcomm), LMP sub 0x2be; EDL version (17 B): product 0x0a, patch 1, ROM 0x201, SoC
  0x40020140 → rome version 0x01400201, firmware crbtfw21/crnv21 (formula [E]; the files exist in bluetooth_a).
- **GPU self-test (r25, 60 s after SpringBoard, nice 10):** flushall: 200 frames OK, CPU sync 10,976 KiB in
  4.8 ms OK, sampled IOSurface OK, no fault; **render target still exactly 1,324,512 / 2,740,500 texels**, the
  same count as #55 without the invalidate → not stale cache; cause unknown (flipped y, fp16 coords/output,
  truncation all ruled out by simulation). Modes 4/delay fault (EDEADLK on GPU_COMMAND); mode 8 like flushall.
  Verdict cached: `verdict none` (key 21ea2f71…), so the next boots skip the self-test and stay on CPU drawing.
- drgeagl in backboardd: "loaded into backboardd (pid 57)", "no cached verdict … staying on CPU drawing".
- User: lag (likely the self-test's GPU faults/recoveries during use; it will not rerun with this verdict) and
  slower start (W1+B1 add ~1 min); "2-3 boots ago was smoother".
- Storage (user request): deleted roots r15/r20-r23, chunk files, older CI downloads, audio-kc; WSL 131 → 73 GB
  inside; the vhdx (F:) needs an elevated `diskpart /s scratch/compact-wsl-disk.txt` to shrink.

## 2026-11-19 #56 flashed: r25 + shim bb94dc3 (user: "Yes, flash and boot")
- From the Volume-Up TWRP (slot B current): drg-flash-diff r25 (23:14-23:16, OKAY), `fastboot flash boot_a
  shim-drg-boot-56.img` (`6be3e894…`) OKAY. `fastboot reboot`: **stuck on the Android One logo in fastboot**
  (user report): current-slot b, B retry 0, A successful **no** (cleared by the fastboot flashes/RAM boots), so
  ABL had no successful slot to fall back to (HandleActiveSlotUnbootable needs A successful=1,
  research/reports/abl-slots.md). `fastboot --set-active=a` + reboot: brief fastboot pass, iOS USB at 23:22:26.
- Rule from this: after a Volume-Up TWRP visit, flash from fastboot only after `--set-active=a` (or reboot
  normally first); the shim's TWRP-once leaves A at 0x7a (successful) for the plain return trip.

## 2026-11-19 #55 results (TWRP via Volume Up at power-on; `logs/pull55/`, `logs/boot55/`)
- Volume Up: `pon early late 3 3`, `vol-up mode 3 1` (3 readings in a row) → TWRP from B, user confirmed.
  PON reason 08-0b = 0x00000003, fault c8-cb = 0x00801000; charger flag 2 (not charger mode).
- **W1 modem:** `w1 mss restart reg 0` → STOP step 1 ("mss not in reset"): my precondition was wrong (reset
  register reads 0 at boot with the Q6 off). Nothing else ran.
- **B1 Bluetooth: the WCN3990 answers.** RPM votes L5/L9/L6/L19/BOB/rf_clk1 acked; UART up; after the power
  pulses the Qualcomm EDL version command returned a vendor event `04 ff 0e 00 02 0a…` (6 of 17 bytes); HCI
  Reset: 1 byte 0x00; Read_Local_Version: nothing. Receive path truncates/misses bytes (RX FIFO/flow handling).
- **Wallpaper:** drgposter.log "loaded", "_imageForView: replaced"; no PosterBoard crash report this boot.
- **GPU self-test:** mode 4 FAIL (fault, 0/65536 sampled); **flushall: 200 frames OK, sampled IOSurface 65536/65536
  OK, no GPU fault**, only "IOSurface render target" WRONG (1,324,512 of 2,740,500 texels = 48 %); delay: FAIL
  like mode 4. Fault dump's GPU-side view of the IB = valid packet 70ec0008. So: CPU-written objects must be
  cleaned before submit (H1), and GPU-written ones invalidated before the CPU reads them (next fix, userland).
- User: lag after boot; no Wi-Fi/BT/camera in iOS (expected: hardware tests only).

## 2026-11-19 #55 flashed + Volume Up → TWRP path measured (user: "Yes, flash and boot")
- r24 flashed by drg-flash-diff (21:44-21:47, OKAY); `fastboot flash boot_a shim-drg-boot-55.img` (`b911b479…`) OKAY.
- `fastboot boot` TWRP: first try "Finished" but TWRP never came up, then "Command failed" until
  `fastboot reboot-bootloader`; after it the RAM boot worked (each attempt used one of A's tries: 7 → 5).
- TWRP-once tables from gptslot.c (mode 1) on the live table (`backup/gpt-2026-11-19b/`): 6 sectors (14, 15, 1 and
  their backups), read back; both copies = planned. `adb reboot`: ~10 s through ABL, then **TWRP from slot B**
  (`androidboot.slot_suffix=_b`); boot_b 0x07 (its try used), boot_b type GUID = boot.
- `adb reboot` from that TWRP: brief download-mode pass (ABL's fallback), then **iOS** (#55) at 21:54:43
  ("Drg iOS (USB Ethernet)"). So: Volume Up → TWRP once → back to iOS works with firmware on slot A.

## 2026-11-19 #54 results (logs pulled in TWRP; `logs/pull54/`, `logs/boot54/`) and #55 built (not flashed)
- Pull: 1,228 MiB changed since the #53 pull, every chunk = phone's hash; volume rebuilt as `/root/ipsw/phone54.img`
  (truncated to 51,732,525,056 B) and read through `tools/drg-hfs-run.sh` (UML; WSL 6.18.58 has no hfsplus).
- 63 boots with the #54 kernel (71 in kernel.log). Works: **brightness** (CoreBrightness levels 1621/1628/1636,
  956 at each start), WLED ctrl apid 52 owner EE 0, charger MISC apid 13 owner EE 0 (pet on), PON 0x008/0x208
  owner EE 0.
- **55 starts in a row at 0 % (3.2-3.4 V), each ending ~133 s in** (iOS low-battery shutdown on a ~200 mA PC
  port), no charging screen. Log ends before any halt line (drg-kmsg is userland), so power-off vs restart unknown.
- **PS_HOLD_RST_CTL read back as noise** each boot (10/98, 06/05, 62/77, f6/78…; TWRP: 01/80 and 04/00): the
  0919 read-modify-write uses a bad read (guess: drg_keys polls the same PON observer lane). Fix (kernel, next
  CI): write constants (0x5b=0, 500 us, 0x5a=type, 0x5b=0x80) as Linux leaves them, no read.
- Charger: some boots `enable 0 cfg2 0xc3` (CHGR_CFG2 0xc3, CHARGING_ENABLE_CMD 0), others `enable 1 cfg2 0x3`;
  unplugged boots show state 7. Not understood yet.
- **No power-off slider:** boot 68 at 331-337 s: Volume Up (0xe9) held, Power (0x30) down 333.29-336.69 s: the
  events reach iOS, no slider. Hard restarts with Volume Down + Power end boots 67/69/70.
- GPT after these: boot_a 0x37 real GUID, boot_b 0x02 disabled GUID. The #54 shim's early sample read PON 0x02 on
  one start (log `pon early late 00000002`) and took its (wrong, flags-only) TWRP path; TWRP measurement: PON
  RT_STS bit 1 = Volume Up (one 4 s press seen, Volume Down not in PON).
- #55 (`b911b479…`): #54 payload byte for byte; shim 615109d = GUID slot switch (4d60804), 3-reading Volume Up,
  W1 modem + B1 Bluetooth tests (430e9f8), PON reason/charger-flag log. Root r24 (`e54d42c2…`): libdrgposter,
  GPU self-test flushall/delay. Not flashed (needs the user's OK).

## 2026-11-19 Root r24 built (not flashed)
- `/root/ipsw/ios16-root-r24.img` SHA-256 `e54d42c25ad9edbdad6fe487836d2006ccb591f87014fc758731bced5a940bb8`
  = r23 (`18a4d573…`) + the two changes below; chunk list `ios16-root-r24.chunks` (`16db00f7…`), **14 one-MiB
  chunks differ from r23** (0 209 717 720 877 878 2480 2481 6882 6888 7682 7683 12097 12098). Script
  `tools/drg-make-r24.sh`, log `/root/ipsw/r24-make.log`. fsck = r23's report ("Volume header needs minor repair").
- **New fact (boot #53 launchd log, `/private/var/log/com.apple.xpc.launchd/launchd.log` in phone53.img):**
  `(com.apple.backboardd) <Error>: Disallowing environment variable: DYLD_INSERT_LIBRARIES`. iOS 16 launchd
  (0x10001a720) refuses every DYLD_* except a DYLD_PRINT_* list unless a job flag (bit 39) is set, which it sets only
  for labels outside `com.apple.` or after a caller check. **So libdrgeagl was never loaded into backboardd in
  #51/#53** (no drgeagl.log either time); r21-r23's env edit has no effect, and the same edit for PosterBoard
  would have none.
- (A) Wallpaper (research/reports/wallpaper.md): `tools/ios/drgposter.c` → `/usr/local/lib/libdrgposter.dylib`
  (`2984f5bd…`, signed, iOS 16, ARMv8.0 OK). Replaces `-[PBFHomeScreenPreviewImageBuilder _imageForView:]`
  (`@24@0:8@16`); while `MTLCreateSystemDefaultDevice()` is nil (asked at the first call, not in the
  initialiser) it draws with `[CATransaction flush]` + UIGraphicsImageRenderer (layer bounds, contentsScale) +
  `renderInContext:` and returns `[UIImage imageWithCGImage:]` (autoreleased, scale 1: what the original returns,
  0x1c17ccb7c). Log `/private/var/tmp/drgposter.log`. Loaded by an **LC_LOAD_WEAK_DYLIB added to
  `/Applications/PosterBoard.app/PosterBoard`** (`tools/drg-root-poster.py`: in header padding after the last
  dylib command, file size unchanged; the ad-hoc CodeDirectory's page hashes recomputed — 2 header pages,
  entitlement blobs untouched, all 23 page hashes verify; new cdhash `def25825…`; DRG AMFI makes any signed root-FS
  binary platform, no trust cache). The DYLD_INSERT_LIBRARIES env on the PosterBoard LaunchAngel is set too (as
  asked; launchd will drop it and log it).
- (B) GPU self-test (research/reports/gpu-fault-2.md §4A): kgsl_ios.c flush modes (IB1 only = r23; flushall = also
  dc civac over every live non-import object; delay = no dc civac, 2 ms spin), then dsb sy. bench `-selftest` now
  runs **mode 4, flushall (mode 16), delay (mode 32)** each in its own process, then mode 8 only if all three
  failed; drgles-selftest.log lines `selftest: VERDICT …` per mode and `selftest: SUMMARY … points to H1/H2 …;
  verdict mode N`; verdict = first pass in that order, `none` = CPU drawing. libdrgeagl maps the number with
  `kgsl_ios_mode()`. bench `97726453…`, libdrgeagl `7c6b2188…` (both signed, iOS 16, ARMv8.0 OK).
  Host test `gpu/drgles/test/kgsl_flush_test.c` (replays cap1.bin): flushall covers all 110 referenced addresses
  and 6 IB2s of the 5 submits and never touches an import; IB1-only misses all 110 (test has teeth); delay ≥ 2 ms;
  PASS. Old kgsl_ios_test PASS.
  Caveat: GPU drawing in backboardd still cannot start (launchd fact above); the self-test itself runs as our own
  `com.drg.gpuselftest` job, so its verdicts are measured regardless.
- Mounting: WSL moved to kernel 6.18.58.1 (hfsplus.ko is 6.18.54: "disagrees about version of symbol
  module_layout"; /usr/src has only UAPI headers for .58, so no module can be built for it offline; nothing
  force-loaded). `tools/drg-hfs-run.sh` mounts with User-Mode Linux built from the same 6.18.54.1 source
  (`/root/wslk/um/linux`, hostfs root, image as ubd).
- Not verified: everything on the phone. Pass criteria next boot: `drgposter.log` shows "loaded" and "replaced"
  in PosterBoard, no new `PosterBoard-*.ips` after a wallpaper edit; drgles-selftest.log SUMMARY line.

## 2026-10-30 Kernel CI 41155122713 (0911 DrgGPU): green, not booted yet
- drg-port e1e9f1d. All steps passed: the series applies, the build succeeds, CI's ARMv8.0 check passes, and no names of
  the other phone are left.
- Artifact `F:\Nokia-HackiOs\ci-out\41155122713\kernel.development.drg`, SHA-256 `881da0fe…0e320e5c` (17,586,376 B).
- Checked on the PC:
  - 20 `DRG GPU:` strings;
  - the `DrgGPU` personality (IOResources, `IOResourceMatch = IOAllCPUInitialized`);
  - `DrgGPU::interrupt`, `drgpu_submit`, `drgpu_space_create`, `ml_io_map` and `cpu_broadcast_xcall_simple` all linked;
  - check-armv80 OK (2,348,993 lines).
- Next (`GPU-I4-PLAN.md` steps 3-5): root r11 with the bench and its boot job (flash needs the user's OK), then boot #32.

## 2026-10-30 Root r11 built (not flashed): r10 + the GPU bench
- `/root/ipsw/ios16-root-r11.img`, SHA-256 `d7d32691…2b053dfa93f1`. Chunk list `ios16-root-r11.chunks`; 63 one-MiB
  chunks differ from r10. Commit 7f977ec (`tools/drg-make-r11.sh`, `tools/drg-root-gpubench.py`).
- Added:
  - `/usr/local/bin/drgles-bench` (iOS Mach-O, `09150c07…`);
  - Nokia's 17 GPU libraries in `/usr/local/drgles/adreno` (hashes match the phone's);
  - launchd job `com.drg.gpubench`: run once at boot, output to `/private/var/log/drgles.log`.
- fsck report identical to r10's: only "Volume header needs minor repair". Catalog, bitmap and attributes are clean in
  both.
- Loader change: every `host_map` is MAP_JIT. On iOS only JIT memory may become executable without page signatures,
  and W+X outside JIT fails (XNU `vm_map.h` policy). DRG has no AMFI hook that gates MAP_JIT.
- Flash: `tools/drg-flash-diff.sh` from TWRP writes the chunks that differ from the phone. **iOS's own runtime writes
  since boot #31 go back to r10's state as well, as with r10.**
- **Flashed 2026-10-30 22:45** (user approved): 597 MiB differed in 74 runs (r11's additions plus iOS's writes since
  #31). fastboot OKAY, 16.2 s.
- **Verified:** the phone was re-hashed in TWRP afterwards, and all 16,384 chunks equal r11's (0 differ). Log
  `logs/flash/phone-after-r11.chunks`.
- Next: boot #32 (CI 41155122713 kernel, #31's ADT and boot-args), then pull `/private/var/log/drgles.log`.

## 2026-10-30 #32: first boot with DrgGPU (kernel CI 41155122713) on root r11
- Payload `shim/out-drg/payload-boot32.bin` (`eb7f2ba8…`): the CI kernel, `drg.adt` (`fea3c054…`, as #31), and #31's
  boot-args extracted from `payload-boot31.bin`: `debug=0xc serial=3 cpus=4 keepsyms=1 -noprogress rd=emmcroot0
  emmcrw=1 drg_perf=0 drgfb_noconsole=1 ignition_level=1 launchd_unsecure_cache=1 unentitled_ios_sim_launch=1 wdt=-1
  wdt_test=no_user_checkin`.
  - `drgfb_noconsole=1`: the kernel's `DRG GPU:` lines do not show on screen; the bench log tells whether DrgGPU is up.
- Image `shim/out-drg/shim-drg-boot-32.img` (`4d120b6a…`). The shim runs its own GPU test only without a payload.
- `fastboot boot` 22:49:58, "Booting OKAY".
- **Seen (user): the Apple logo for 23+ minutes.** A forced reset landed in fastbootd, so `fastboot reboot
  bootloader` came before TWRP.
- **Pulled (drg-pull-changed.sh, 373 MiB in 16 runs, all chunks verified):** `ios-root/phone-after-boot32.img`.
  - iOS ran fully behind the frozen panel. 3,890 files changed in `/private/var`: SpringBoard and backboardd prefs,
    FrontBoard `applicationState.db`, the wallpaper color cache, keychain, MobileAsset. The OTAUpdate reports are the
    normal "first boot after restore". No panic.
  - `/private/var/log/drgles.log`: the bench ran but failed at `libadreno_utils.so: out of address space`; no
    errno was logged.
- **Diagnosis:** on its first idle collapse (80 ms after the self-test), DrgGPU voted rwmx vlvl 16 / swen 0.
  - That value was not measured. Linux's trace shows only that rwmx is sent, and its rpm-smd-regulator sums every
    consumer, the display included.
  - drgpu is APPS's only RPM client, so the vote withdrew APPS's whole MX request. The display froze on the logo.
  - Fix in the core (commit 0023e99, next kernel batch): idle power-off leaves MX alone.
- **Next, without CI:** boot #33 = the same kernel with `drggpu_idle=0` (no collapse, so no MX vote), to confirm.
  Root r12 = r11 + a bench that logs errno for mmap/mprotect (`344ca130…`, 6 chunks).
  - Image `shim-drg-boot-33.img` (`fa23828e…`).

## 2026-10-30 #33: same DrgGPU kernel, `drggpu_idle=0`, root r12
- r12 flashed 23:48 (user approved): 375 MiB in 18 runs, fastboot OKAY. Re-hashed in TWRP: all 16,384 chunks equal r12.
- `fastboot boot shim-drg-boot-33.img` 23:50:16, "Booting OKAY". Boot-args are #32's plus `drggpu_idle=0`.
- **Seen (user photo): the screen updates.** The kernel's exec lines scroll (cloudpaird … powerd, symptomsd). In #32
  the logo never changed. The idle MX vote froze the panel; that is confirmed.
- On screen:
  - `CODE SIGNING: 89[drgles-bench] vm_map_protect:5983(0x100710000, …, 0x7) can't have both write and exec at the
    same time`;
  - `CRASH drgles-bench sig 9`.
  - So MAP_JIT was refused again, the bench fell back to a plain mapping, and the kernel's W^X killed it.
  - The errno is in `/private/var/log/drgles.log` (to pull).
- Prepared, not used yet:
  - root r13 = r12 + `drg-kmsg` (`598fb2aa…`, 9 chunks), which copies the kernel log to `/private/var/log/kernel.log`;
    commit 4feb234;
  - image `shim-drg-boot-34.img` (`8474f409…`) = #33 + `msgbuf=1048576`.
- **Pulled after #33** (344 MiB in 14 runs, verified) → `ios-root/phone-after-boot33.img`. `drgles.log`:
  - `mmap 98304 bytes prot 3: MAP_JIT errno 22, plain mapping used`, and the same for 1392640;
  - `libEGL_adreno.so` loaded at `0x9e2a5c98000`: its MAP_JIT worked, at a random address.
  - Every iOS map is "alien" (`VM_MAP_IS_ALIEN` is true off macOS): **one JIT region per process**. A second MAP_JIT
    gets EINVAL, and W+X elsewhere is killed.
  - Fix (commit 760e076): one 256 MiB JIT arena per process that every loader mapping comes from.

## 2026-10-31 #34: kernel log on the phone, JIT arena, `drggpu_idle=0`
- Root r13 = r12 + `drg-kmsg` (kernel log to `/private/var/log/kernel.log`) + the arena bench (`edf9fa9a…`).
  Flashed 00:35 (375 MiB less the unchanged chunks; OKAY); re-hashed: all 16,384 chunks equal r13.
- `fastboot boot shim-drg-boot-34.img` 00:37:54, "Booting OKAY". Boot-args are #33's plus `msgbuf=1048576`.
- **Seen (user): the Apple logo**, then a forced reset to fastboot (about 7.5 min).
- **Pulled** (`ios-root/phone-after-boot34.img`). **First kernel log on the phone** (`logs/boot34-kernel.log`, 425 KB,
  from boot start; one "text lost" mark):
  - `DRG GPU: bring-up failed: drgpu: gcc/cxo branch did not start` at 32.4 s, 62.4 s and 62.5 s. **DrgGPU never powered
    on in #32-#34.**
    - No RPM vote was ever sent, so the idle-MX diagnosis of #32 was wrong. The change stays, because that vote value
      was unmeasured.
    - ABL leaves gpu_cfg_ahb and gpu_bimc_gfx running and bimc_gfx off (shim G1). The shim always tested right after
      ABL.
  - The bench now loads its libraries (JIT arena works), then `EXC_RESOURCE ... exceeded mem limit: InactiveHard 6 MB`
    kills it. Daemons without an entry in the D22 jetsam file get 6 MB.
  - **4-minute stall:** `logd_helper` used 90 s of system time from 83 s, and nothing else ran until 323 s.
    - backboardd's UI work started at 330-342 s. SpringBoard exec was at 74.5 s.
    - The log ends at 454 s (the reset). The UI was probably still on its way.
    - The same "logd_helper burning CPU" was on screen in #33.
- **Next:**
  - root r14 = r13 + jetsam limits (bench unlimited as backboardd, drg-kmsg 16 MB as logd); then a boot left for 10+ min;
  - kernel (commit 38f32fe; needs a CI build): per-branch GPU clock diagnostics with CBCR before/after, 20 ms wait.

## 2026-10-31 #37: root r15 (bench waits 240 s and captures), same kernel/image as #36
- r15 (`7e969149…`, commit 92b1804) flashed from TWRP: 398 MiB in 33 runs, OKAY.
- `fastboot boot shim-drg-boot-36.img` 10:41:04, "Booting OKAY". The bench touches the GPU at about 73 + 240 s.
- **Panic (user photo, user away; time unknown):** `phystokv_range: illegal PA: 0x7b648000; phys base 0xae000000, size
  0xd03c0000 @arm_vm_init.c:436`, CPU 2, task drgles-bench (pid 89). Backtrace, symbolised against
  `ci-out\41203418443`: `DrgGPUUserClient::objAlloc` → `objInsert` → `IOMemoryDescriptor::createMappingInTask` → `doMap` →
  `populateDevicePager` → `device_pager_populate_object` → `vm_object_populate_with_private` → `vm_page_insert` →
  (PMAP_SET_CACHE_ATTR) `flush_dcache` → `phystokv_range` → panic.
- Cause (XNU source, osfmk/arm/pmap/pmap.c:6880): `pmap_sync_page_attributes_phys` does
  `(vm_offset_t)(pp << PAGE_SHIFT)` with a 32-bit `ppnum_t`. Page 0x5ed92 (= 0x17b648000, inside XNU RAM up to 0x17e4c0000)
  becomes 0x7b648000. #36 got pages below 4 GB (0xd2…) because the bench ran early. Fix: patch 0912 (widen first), commit 90847cc,
  precheck 23/23. Not built yet.
- The bench was delayed by 240 s, so the panic came after that. Whether the lock screen showed before it is not known
  (nobody watched); the kernel log has to say.


- #37 kernel log (`logs/boot37-kernel.log`, pulled in 2 min 10 s by drg-pull-live.sh): no logd_helper CPU burn (the r15 dsc
  files worked). The bench only logged `delay 240 s`, and the screen path matched #36 anyway: SpringBoard 74 s, backboardd 75 s,
  "display on" 161.6 s, swaps 2/3/6 at 162–174 s, then nothing until the panic (log ends 310.7 s ≈ 75 + 240). So **the bench
  at boot is not what keeps SpringBoard from finishing.** Capture file empty (panic).

## 2026-11-01 #41: completion trace, root r18, kernel image #39
- r18 (`d677b419…`, commit 0721ea8) = r15 + bench `-trace` at boot, plain at +60 s, `-trace` at +120 s (drgles{,2,3}.log).
  Linux reference: `research/vendor-adreno/capture/twrp-trace.txt` (after every glFinish, eop == the last timestamp).
- Flashed from TWRP (OKAY); `fastboot boot shim-drg-boot-39.img`.
- **Result (`logs/boot41-*`):** every run hit CP_OPCODE_ERROR (kernel: 73.8 s, 132.7 s, 192.8 s; INT 0x200, CP int 0x1,
  rptr = wptr) and was recovered. Run 1 failed on its third draw (texture), runs 2 and 3 on their first (clear).
  Recovery writes the lost timestamps as retired, so the blob saw eop = its timestamp while the driver said
  "busy", and read stale pixels; that also explains #40's plain run. Without the capture's pauses the GPU
  fetches invalid commands. Checked: kick() already issues `dsb sy` before WPTR (as KGSL's wmb()); free-on-event
  uses KGSL's wrap-safe compare.

## 2026-11-01 #48: Gold clock 600 → 1,804.8 MHz at boot, voltage unchanged
- Shim commit 147ccda: after the probe and buck scan (log written first), `drg_gold_speedup`:
  Gold RCG (CMD 0x17811050 / CFG 0x17811054, device tree qcom,apcs-*-rcgr) to GPLL0 (GPLL_SEL 0x400, CMD 0x3, wait
  update bit), PLL MODE 0 → L 0x5e → MODE 2, 10 µs → 6, 75 µs → 7 (clk_osm_setup_cluster_pll; USER_CTL/CONFIG left as
  ABL's: Linux writes them only with qcom,osm-pll-setup, absent here), RCG back to the original CFG.
  Guards (skip if any fails): PLL MODE 7 / L 0x20, RCG source 0x300 or 0x500, no update pending, PM660 S2 and S3 on
  with ≥ 840 mV, clock on GPLL0 100-700 MHz. A PLL that never runs leaves the core on GPLL0 (the glitch-free switch
  does not complete: timeout logged). Lines "speed …" in the probe log; console "CPU SPEED kHz=".
- Payload = #46's (kernel CI 41315901073, drgfb_hz=30 kept, so only the clock changes). Image
  `shim-drg-boot-48.img` (`3f16f97e…`). `-Wall -Wextra` clean.
- `fastboot flash boot_a shim-drg-boot-48.img` OKAY, `--set-active=a` (retry-count:a 7), `fastboot reboot` 23:16:23
  (user approved).
- **Result (user: lock screen; `logs/boot48-cpuprobe.txt`):** skipped by the guard, nothing written. The RCG reads
  CMD 0x2, **CFG 0x401: source 4 = GPLL0** (divider bits 1). So ABL runs the Gold cores on GPLL0 and the PLL
  (MODE 7, L 0x20 = 614.4 MHz) is idle: the 600.1 MHz measured since boot #18 is GPLL0. Fixed in #49.

## 2026-11-01 #49: Gold speed-up starting from GPLL0
- Shim commit 7f33117: accepts source GPLL0 (skips step 1), reprograms the idle PLL (L 0x5e), then
  RCG → PLL early (0x500), clock must measure 1.6-1.95 GHz, then → PLL main (0x300), as HMD's OSM sequencer; any
  failure → back to GPLL0 (CFG 0x401). Same payload as #46. Image `shim-drg-boot-49.img` (`7c13828e…`), build clean.
- `fastboot flash boot_a shim-drg-boot-49.img` OKAY, `--set-active=a` (retry-count:a 7), `fastboot reboot` 23:23:12
  (user approved).
- **Result (user: lock screen; `logs/boot49-cpuprobe.txt`): Gold at 1,805.1 MHz.** Every step passed: start CFG 0x401
  (GPLL0), S2/S3 868 mV, 600.2 MHz on GPLL0; PLL MODE 7, L 0x5e; → early (0x501) **1,805,110 kHz**; → main: final
  **1,805,138 kHz**, CFG 0x301. 3.0× the clock iOS had. iOS reached the lock screen at this speed.
- Kernel log (`logs/boot49-kernel-only.log`; kernel.log appends, one file holds #46-#49): XNU reports
  `cpu3 mpidr 0x103 1804 MHz`; panel refresh (`DRG PERF: fb`) **8,591-9,774 µs each, max 11,396 µs** (was ~27 ms at
  600 MHz, #39/#44); SpringBoard exec 68.1 s, display on 114.4 s (#46: 117.8 s: startup is storage-bound). No panic.

## 2026-11-19 TWRP-once test: switching all 24 A/B pairs is not enough (user: "Yes, test it")
- #54's first start (2026-11-08): current-slot b, B's one try unused, ABL in download mode; `fastboot boot` of
  TWRP then failed ("Command failed"); later the phone showed B unbootable, retry 0, slot a. Latest shim log:
  PON early/late 0/0, 10 samples, vol-up 0 (normal), was a 0x7f b 0x82. boot_b = TWRP byte for byte
  (`ea0f0429…`), vbmeta_a = vbmeta_b.
- `fastboot --set-active` flips the active bit (byte 6 bit 2) on all 24 _a/_b pairs (11-03 dumps). gptslot.c now
  does the same (shim 4817079); PC test on the phone's table (`backup/gpt-2026-11-19/`) matches set-active=b's
  bits exactly; normal restores them.
- On the phone (from TWRP, 34 sectors, each read back; both copies then hashed = planned `8bb14e72…` /
  `c1590e9f…`), `adb reboot`: **download mode within 7 s**, current-slot b, B retry 1 unused, as on #54.
  `fastboot boot` TWRP: "Command failed". A few minutes later the phone was in iOS on its own (Windows: "Drg iOS
  (USB Ethernet)"), so ABL fell back to A.
- So `--set-active` does more than the GPT attribute bits. ABL strings: "SysteminfoSlot = %s", "Boot lun: %x
  and BootableSlot: %s do not match", "CmdSetActive : set skuflag". Next: compare systeminfo_a/b and misc
  before/after a `fastboot --set-active` (TWRP, read-only).

## 2026-11-08 #54 built (not flashed): power off/restart, backlight off with the display, charger screen
- Kernel CI 42447376310 (drg-port 60683f9): green, SHA256SUMS OK, check-armv80 OK, strings present.
  0919: `PE_halt_restart` in DrgPlatformExpert (restart = IMEM 0 + PSCI SYSTEM_RESET + PS_HOLD, as the shim;
  power off = PON PS_HOLD type 4 on PM660/PM660L + PSCI SYSTEM_OFF + PS_HOLD, HMD msm-poweroff.c /
  qpnp-power-on.c); DrgFramebuffer display off/on switches the WLED module (0xd846 bit 7). 0917: level
  changes and display on/off logged. 0916: charger watchdog pet (0x1643) when 0x1651 arms it; charger
  enable/watchdog registers logged; charger state changes logged.
- Shim c6fc017: PON RT_STS sampled at shim start (Silver) and for 1 s in drg_slots with "hold Volume Up now
  for TWRP" on screen, raw values logged; `androidboot.mode=charger` → charging screen (percentage, backlight
  off after 20 s, Power held 2 s = iOS, charger out 3 s = power off).
- Image `shim-drg-boot-54.img` (`eeb62ee4…`, 31,694,848 B), payload-boot54 (`40488fb8…`): #53's ADT and
  boot-args. Root unchanged (r23 on the phone). Needs: `fastboot flash boot_a` only.

## 2026-11-06 #53: one boot with slots, battery, brightness, GPU IB fix, USB networking (user approved)
- Kernel CI 42167161659 (drg-port 2632bcd, started by hand: the push came while Actions were disabled),
  `ci-out/42167161659` (`ffca25da…`), SHA256SUMS OK, check-armv80 OK; contains 0915 (vsync after copy),
  0916 battery (research/reports/battery.md), 0917 AppleARMBacklight (backlight.md), 0918 USB device + ECM
  (wifi-bt.md §5), 0911 GPU: all-core drain + IB visibility gate + FSR clear (gpu-fault.md).
- Shim f18b37d: boot slots (gptslot.c, PC-tested on the phone's GPT): A kept active/successful/7 tries,
  Volume Up at power-on = TWRP once.
- Root r23 (`18a4d573…` = r20 + bench/library with dc civac before submits), fsck = r20's; flashed from TWRP:
  630 MiB in 103 runs, OKAY. Saved read-only first: `backup/firmware-2026-11-06/` modem_a, bluetooth_a, dsp_a
  (hashes equal the phone's).
- Boot image #53 (`9c4343fd…`): new shim + payload (new kernel, #50 ADT, #50 boot-args + drgusb=2; 60 Hz).
  `fastboot flash boot_a` OKAY, no set-active; before reboot: slot a retry 7, **successful no** (cleared by
  the TWRP RAM boot), unbootable no. `fastboot reboot` 00:53:31.
- Build note: WSL ran at ~7-12 MB/s hashing because Edge + Explorer held the 2-core i5 at 100 %.
- **Results (logs pulled 2026-11-07 in a TWRP RAM boot; `logs/boot53/`, `logs/pull53/`):**
  - User report: no TWRP with Volume Up (several tries), a panic once after the Apple logo (photo), wallpaper
    wrong, no Wi-Fi/BT/camera, no charging animation when off, fast battery drain.
  - Pull: phone hashed whole userdata (49,399 MiB, ~200 MB/s); 848 MiB differed from r23 (first 16 GiB) or
    from the 2026-11-02 list (beyond); copied, every chunk hash = phone's. Rebuilt as `/root/ipsw/phone53.img`
    (r23 + chunks), mounted read-only with `/root/wslk/src/fs/hfsplus/hfsplus.ko` (WSL 6.18.54 has none).
  - **7 iOS boots** in kernel.log. Boot 1 ran 5,200 s; boots 2-6 ended within 140-260 s of uptime.
  - **Slots work:** fastboot after: a successful **yes** (was no), retry 7; b unbootable, retry 0 (0x82, prio 2:
    not the shim's 0x0f pattern, origin unknown). Shim log (LBA 101,040,351, last shim boot): `vol-up 0`,
    rc 0, was a 0x7f b 0x82.
  - **Volume Up not seen** at the single read in drg_cpu_probe. TWRP's Linux: Volume Up = qpnp_pon (codes
    115/116 = resin/kpdpwr), vol_down = gpio-keys; PON RT_STS 0x810 = 0 with no key. So the register is right;
    timing (one read seconds after power-on) is the suspect.
  - **Battery driver works:** SOC formula, temperature, plug-in checked against Linux in TWRP at the same time
    (raw 0x25 → 15 % = Linux 15 %; 34.9 vs 35.0 °C). Logged current is raw (+ = discharging).
    Boot 1: charger state **7 (disabled)** all along on a PC port, 400-930 mA drawn, 56 % → 3 % in 87 min,
    35 → 43 °C. Boots 2-7 (cold starts after the battery died): state 3 (full-on), net -170 mA (charging).
    Linux leaves WD_CFG 0x1651 = 0x42 (watchdog on at plug-in), 0x1653 = 0x0b; boot 1 followed a TWRP session.
  - **Panic photo = shutdown timeout:** "Halt/Restart Timed Out" (IOPlatformExpert.cpp:884, 30 s timer from
    PEHaltRestart): `PE_halt_restart` is NULL in our kernel, so no shutdown/restart ever completes. Boots 2-6
    started at 0 % (3.32-3.43 V); 6 LowBatteryLog reports: iOS shut down for the empty battery. Not saved to
    disk (Panics/ and DumpPanic/ empty).
  - **Backlight:** WLED sink apid 6, owner EE 0, control on, level 2047. backboardd matched AppleARMBacklight;
    no level change logged (0917 logged only failures). `IODeviceTree:/backlight -> none` is MobileGestalt's.
  - **Display off = backlight on:** DrgFramebuffer's off only paints black (comment assumed AMOLED; the panel
    is an LCD). Boot 1 display off 22 % of the time.
  - **GPU: the IB-tail fix did not help.** Every boot faults ~35 s after start, same signature (int 0x200,
    cp int 0x1, FSR 0x400 or 0x80000402); no "tail reached RAM" line, so the IBs were already visible.
    `drg-gpu-mode` = none (CPU drawing).
  - **USB:** device works, ue0 192.168.7.2/24 up, enumerated by Windows (no ECM driver there).
  - **Wallpaper:** 5 PosterBoard crashes: NSDictionary with a nil object in
    `-[PBFHomeScreenPreviewImageBuilder _imageForView:]` (home-screen snapshot image is nil; no GPU).
    Also 1 SpringBoard SIGBUS, MobileSlideShow and PhotosFileProvider crashes (`logs/boot53/crash/`).

## 2026-11-03 Slots: both ran out of boot tries; plan for normal buttons (not done yet)
- Phone stuck in download mode whatever the buttons. fastboot: `slot-unbootable:a/b yes`, `slot-retry-count:a/b 0`,
  `slot-successful:a/b no`. Cause: nothing marks a boot successful (iOS can't; TWRP's `bootctl` fails here:
  "Error getting bootctrl module"), so every start uses a try. `--set-active=b` reset B to 7 tries; TWRP came up.
- User wants: Power → iOS, Volume Up → TWRP, Volume Down → download mode. Facts so far:
  - Volume Up, "Recovery mode" and Power all start the **active** slot (A/B phone, no recovery partition).
  - boot_a is 64 MiB (`backup/boot_a.img` 67,108,864 B). #51 = 31.7 MB (shim kernel 14.7 + payload 16.9). TWRP
    3.7.0 = 42.4 MB (kernel Image.gz+DTBs 23.4 + ramdisk 19.0). Both as they are: 74 MB, **does not fit**.
  - Stock cmdline has `skip_initramfs` (device-info/cmdline.txt), so ABL marks normal boots; whether it leaves it
    out on a Volume Up boot is not measured.
  - The shim's UFS driver has no SCSI WRITE (read-only), so the shim can't change slot flags itself today.
- Plan: (1) in TWRP, read-only dumps of abl_a and the GPT (backup of the partition table, none exists yet), read
  from ABL how slot flags sit in the GPT attributes and what changes on a Volume Up boot; (2) our own TWRP tool that
  sets A active + successful (both GPT copies, CRCs), so A never runs out; same tool as "go to iOS" from TWRP;
  (3) Volume Up → TWRP: either the shim starts TWRP's kernel + ramdisk from inside boot_a (needs the DTBs shared
  and ≤64 MiB, tight) or the shim makes B a one-try slot and resets. Choose after (1).
- (1) done 2026-11-03 in TWRP, read-only: `backup/gpt-2026-11-03/` (abl_a = abl_b `4f805955…`; eMMC mmcblk0,
  122,142,720 sectors, primary GPT LBA 1-33 `6a57c17c…`, backup GPT last 33 sectors `e716f159…`; both CRCs OK,
  88 entries). Storage is **eMMC, not UFS**. ABL's FV (LZMA at 0x3078, 790,728 B) in `research/abl/`.
  - Slot flags measured (GPT attr bits, matched to fastboot getvar for both slots): 48-49 priority, 50 active,
    51-53 retry count, 54 successful, 55 unbootable. boot_b 0x37 = prio 3, active, retry 6; boot_a 0x82 = prio 2,
    unbootable, retry 0. ABL strings confirm: "Slot %s is unbootable, trying alternate slot", "Booting Into
    Recovery Mode", `androidboot.abupdate_unsuccessful=`.
  - **No recovery hint reaches the kernel:** `fastboot reboot recovery` and a plain `adb reboot` gave the same
    cmdline (`skip_initramfs` present in both, `androidboot.cause=0x11` in both; stock cold power-on 0x200). misc
    held only "bootonce-bootloader". So the shim can't tell a Volume Up start from the cmdline: (3) would need the
    shim to read the Volume Up key itself (PMIC/GPIO), not measured yet.
  - Slot B: retry count used down to 4 by these starts.
- (2) done 2026-11-03 (user: "ok, then do it"): `fastboot --set-active=a` (ABL's own switch), `fastboot boot` of
  the TWRP image (sha ea0f0429… matches; RAM boot still took one try from A: 7 → 6), fresh GPT copy
  `backup/gpt-2026-11-03/before-write/`. `scratch/gptmark.py` set only boot_a's attr byte 6 0x37 → **0x7f**
  (prio 3, active, retry 7, successful; the pattern of the other healthy partitions); per copy 1 byte + header and
  entries CRC = LBA 14 + 1 (primary), 122142699 + 122142719 (backup). `scratch/gpt-write.sh` checks each sector
  is still the old one, writes, reads back (TWRP's dd has no `conv=`). Primary first, re-read whole and compared,
  then backup; `after-write/` equals the planned tables byte for byte. fastboot: **slot A active, successful yes,
  unbootable no, retry 7**; slot B retry 4, bootable.
  - `--set-active` resets "successful" (measured on B), so after any slot switch, rerun this (sectors must be
    rebuilt from a fresh copy: the old-sector check refuses stale ones).

## 2026-11-02 Paused before boot #52 (user: "stop for now")
- Built, not flashed: root r22 (`280f2987…` = r20 + bench/library with CPU read-back modes; selftest runs mode 4
  = read-back of the submit's objects, mode 8 = all objects; library logs its first line to /dev/console too).
- Kernel: patch 0915 (vsync notification after the panel copy: the 60 Hz wallpaper break-up), commit before
  d343113, precheck clean. CI 41487415217 never got a macOS arm64 runner (attempts 1-2 "not acquired by Runner
  of type hosted"), then cancelled. Resume: `gh run rerun 41487415217 -R ammarsi274/ios-sweet`, download
  xnu-kernel-drg to ci-out/41487415217, `tools/drg-make-boot52.sh KERNEL` (60 Hz kept, user's requirement),
  flash r22 with drg-flash-diff.sh, boot_a = #52, one boot (user's OK first).

## 2026-11-02 #51: kernel CI 41472134026 (framing options), root r21, image #51 (60 Hz panel, first boot of it)
- r21 flashed from TWRP (567 MiB in 88 runs, OKAY); re-hashed in TWRP: all 16,384 chunks equal r21's. boot_a =
  `shim-drg-boot-51.img` (`0c00b2be…`), `--set-active=a`, reboot 11:08:30 local (user approved).
- User: home screen reached; "smoother", but the wallpaper breaks up (lines, full white, clipped), worst when
  swiping between home pages; the user rebooted to fastboot. Logs pulled from TWRP (1,051 MiB changed, verified):
  `logs/boot51/`.
- **Self-test: every framing failed, verdict `none`, so backboardd stayed on SWContext: the GPU drew nothing in
  this boot.** Mode 0 (old): clear and triangle OK, textured quad WRONG, then GPU fault at 70.2 s. Mode 1 (KGSL
  preemption framing): triangle WRONG, fault at 71.0 s. Mode 3 (KGSL + WFI): fault on the second draw at 71.6 s.
  Mode 2 (WFI): fault on the second draw. **KGSL's framing does not cure the fault, nor does an idle wait.**
- 0911's fault detail (all four): CP_OPCODE_ERROR, PFP read opcode 0 at IB1, IB1/IB2 0 dwords left. For the IB1
  position the SMMU's own translation (ATS1PR), our table and the CPU's page agree, and that physical page holds
  the valid header 70ec0008: **not a stale TLB, not a wrong page table, not CPU caching.**
- New: mode 3's fault came with an SMMU translation fault, FSR 0x402, **FAR 0x0399c000, FSYNR0 0x11 (write)**, while
  that process's objects were at 0x1039xxxxx: the address with bit 32 missing (#43's write to 0x3cc0 may be the
  same kind). Linux's objects are above 4 GiB too (0x7ffffc000 down, no FORCE_32BIT in any of its 37 allocations),
  and all twelve *_ADDR_MODE_CNTL registers are written 1 at start, so the source is not found yet.
- No `/private/var/tmp/drgeagl.log`: whether dyld inserted the library in backboardd is not known (its
  constructor logs first thing; open, proc_name or the insertion itself may have failed).
- The wallpaper fault is not GPU drawing (none happened). Differences from #49: panel refresh 60 Hz (this image's
  one change, booted for the first time), the new kernel, root r21 (r20 state), the self-test's GPU work at boot.
  Cause not measured.

## 2026-11-02 Prepared for one boot (#51): kernel framing options, libdrgeagl, self-test, root r21
- Kernel (a0eaf32, 0911 regenerated): per-connection DrgGPU options (SET_OPTIONS, ABI 2): KGSL's preemption
  framing (save record, SET_RENDER_MODE null after IBs, yields; Linux runs the A512 with preemption on) and/or
  WFI before IBs; default unchanged. Precheck: every patch applies, 0 of 24 files failed; core and shim drg_gpu.c
  clean with the shim's flags. Pushed with the userland commits; CI 41472134026: attempt 1 never got a runner
  ("not acquired by Runner of type hosted", macOS arm64 capacity), re-run as attempt 2.
- TWRP, all PASS (no iOS boot): our gralloc module + our private_handle_t (metadata fd -1, CPU base 0: Nokia's
  module answers Perform 10 with 0, a real address made the driver draw nothing) for 1125x2436 RGBA and BGRA:
  render target linear, CPU-written texels sampled exactly, nothing past row 2435; `-frames`: 200 frames back to
  back with uploads on Linux KGSL (213 commands).
- iOS layer: kgsl_ios IOSurface import/info/wait/framing/fault flag (host test PASS); libdrgeagl.dylib (eagl.c,
  EAGLContext's 7 methods, 63-function table, IOSurface EGLImages); bench `-selftest` (4 framings, each in its own
  process: stage tests, 200 frames, 1125x2436 IOSurface render target over 60 frames, sampled IOSurface).
  Every import checked against the 20H392 cache; argument layouts read in OpenGLES.
- Root r21 (`eecf52de…`) = r20 + bench + library + job com.drg.gpuselftest + DYLD_INSERT_LIBRARIES for
  backboardd (whose job runs as mobile, no jetsam limit); from r20 because the phone's volume has 3 MB of
  unreplayed journal. 14 chunks from r20; fsck = r20's. Flashing it puts the first 16 GiB back to r21;
  growfs regrows.
- Boot plan: r21 (drg-flash-diff, 16384 chunks), boot_a = #51 (#50 with the new kernel only). Logs to read:
  /private/var/log/drgles-selftest.log, /private/var/run/drg-gpu-mode, /private/var/tmp/drgeagl.log, kernel log.

## 2026-11-02 TWRP (no iOS boot): GPU writes stay inside a 1125x2436 render target's rows
- Bench commit 0401458, TWRP build `7713f915…` (WSL, `build-bench.sh`, -Wall -Wextra -Werror; the iOS build also
  compiles, check-armv80 OK). Run `./drgles-bench -nokiagralloc -gbuf 1125 2436` with Nokia's gralloc and driver in
  TWRP RAM (files from the earlier run still there). Log `logs/twrp-gbuf-pad-1125x2436.log`. RESULT: PASS.
- Nokia's gralloc buffer: 1152 px stride, 2,464 rows. Marker in every word outside 1125x2436, then glClear + the
  pattern draw (last row left out), glFinish:
  - rows 2436-2463: untouched (32,256 of 32,256 words);
  - columns 1125-1135 of every row: written by the clear (width rounded up to 1136); the draw alone writes none;
  - columns 1136-1151: untouched.
- For iOS: every GPU write fits in the display surface (2,436 rows x 4,608 bytes); no padding pages after it.
  Details in `GPU-DRAW-PLAN.md`.
- Next: libdrgeagl.dylib (GPU-DRAW-PLAN.md), then one boot with kernel CI 41394827521 and the library.

## 2026-11-02 Kernel CI 41394827521 (drg-port 5164611): green, not booted yet
- Batch for GPU drawing (drg/GPU-DRAW-PLAN.md): 0914 (AMFI answers dyld's policy query 0x5a: DYLD_INSERT_LIBRARIES
  allowed), 0911 (ctxCreate skips the ring's current context id; fault dump logs the SMMU's ATS1PR translation, our
  table's entry, the CPU's page and the word at each for IB1/IB2). Also pushed: shim commits 49e621e..7f33117.
- Precheck before the push: every patch applies, 0 of 24 files failed.
- Green 05:42 UTC (~8 min). Artifact `ci-out\41394827521\kernel.development.drg` (`c91eae31…`, 17,553,064 B,
  SHA256SUMS OK). Contains the policy name `AMFI` and "fault ib%u page"; check-armv80 OK (1,869 exclusives).
- Next: the EAGL library for backboardd (userland, no CI), then one boot with this kernel for both.

## 2026-11-01 Image #50 built: panel at 60 Hz
- Max refresh cost 11.4 ms < 16.7 ms frame, so `drgfb_hz=30` → `60`. Payload `payload-boot50.bin` = #46's with that
  one byte changed (cmp: 1 byte); shim unchanged (7f33117, Gold 1,805 MHz). Image `shim-drg-boot-50.img`
  (`729ca041…`), build clean.

## 2026-11-01 #47: read-only PMIC buck scan (image #47)
- Shim commit af656d9: after the #46 CPU probe, scan PM660 (SID 1) and PM660L
  (SID 3) peripherals 0x10-0x3f for bucks (TYPE 0x1C FTS*, 0x03 HF, 0x22 ULT_HF; HMD spm-regulator.c) via the
  observer channel (as the keys/LDO probes). Per buck: TYPE/SUBTYPE, owner EE (cnfg + 0x700 + 4·apid), STATUS1 0x08,
  0x40-0x43 (FTS426: setpoint and valid voltage in mV), MODE 0x45, EN_CTL 0x46, ULS 0x68/0x69. Nothing written.
  Log buffer 16 KiB (log area 32 KiB). `-Wall -Wextra` clean with the build flags.
- Payload = #46's (`payload-boot46.bin`, `1838d6b9…`: kernel CI 41315901073, same boot-args). Image
  `shim-drg-boot-47.img` (`7d065fa6…`).
- Goal: find the Gold rail (an FTS426 buck not among the RPM's s4/s5/s6) and its current mV, then plan voltage first,
  clock second.
- **Boot #47:** `fastboot flash boot_a shim-drg-boot-47.img` OKAY, `--set-active=a` (retry-count:a 7), `fastboot reboot`
  23:07:00 (user approved).
- **Result (user: lock screen; `logs/boot47-cpuprobe.txt`, TWRP):** every SPMI read ok; Gold 600.1 MHz again.
  PM660 (SID 1) bucks, voltage registers in mV (checked against the RPM rails: S4 1,840 in 1,805-2,040; S5 1,296 in
  1,224-1,350):
  | periph | type/sub | owner EE | EN | set → valid |
  |---|---|---|---|---|
  | 0x14 S1 | 1c/0a FTS426 | 0 | **off** | 872 → 0 |
  | 0x17 S2 | 1c/0a FTS426 | 0 | on (status 0x84) | **868 → 868** |
  | 0x1a S3 | 1c/0a FTS426 | 0 | on (status 0x84) | **868 → 868** |
  | 0x1d S4 | 03/0a HF | 4 (RPM) | on | 1,840 |
  | 0x20 S5 | 03/0a HF | 4 (RPM) | on | 1,296 |
  | 0x23 S6 | 03/0a HF | 2 | off | 872 |
  (0x15/0x18/0x1b = 1c/07 and 0x1e/0x21/0x24 = HF companions mirror the setpoints.) The device tree gives the RPM
  smpa4/5/6 and PM660L smpb1/2, rwcx (s3), rwmx (s5); PM660 S1-S3 are the only bucks no one else manages: the CPU
  rails. Every one switched on is at **868 mV**; Gold 1,804.8 MHz needs at most 824 mV (corner 5 ceiling, this chip).
  PM660L (SID 3, all RPM-owned): 0x14 1,128 mV, 0x17 1,016, 0x1a/0x1d 764, 0x20 852 mV.

## 2026-11-01 #46: grow / to the whole userdata partition (root r20, shim scratch moved to the partition end)
- Shim commit 49e621e: the 64 MiB scratch area (CPU probe log, write test, MB test) moved from userdata + 0x3000000 to
  the last 64 MiB of userdata (`last + 1 - 0x20000`; log at +0x100), so the grown volume never overlaps it. CPU probe
  now reads SAW4 / Gold PLL directly from the boot core. Image `shim-drg-boot-46.img` (`3ab185e6…`).
- Root r20 (`4fbfe613…`) = r15 + `/usr/local/bin/drg-growfs` (`06b0a71b…`) + job `com.drg.growfs` (root, once per boot,
  `/private/var/log/growfs.log`); the com.drg.gpubench* jobs removed. fsck report = r15's. Flashed from TWRP 22:18:42
  (OKAY).
- drg-growfs: HFSIOC_RESIZE_VOLUME on / to (partition − 64 MiB) rounded to 4 KiB blocks: 49,399 MiB userdata →
  ~49,335 MiB volume (was 16 GiB).
- PC copy `ios-root/phone-live.img`: list extended once (`drg-pull-live.sh --extend`) from 16,384 to 49,399 chunks
  before this boot; 642 MiB of r20 changes pulled and verified 22:24:47.
- `fastboot flash boot_a shim-drg-boot-46.img` OKAY, `--set-active=a` (retry-count:a 7), `fastboot reboot` 22:25:07.
- To check: Settings → General → About capacity, growfs.log, kernel log, CPU probe at the new scratch LBA.
- **Result (user: lock screen; `logs/boot46-kernel.log`, `logs/boot46-growfs.log`, pulled 22:57, 532 MiB in 231 runs):**
  - growfs: `/dev/remmcroot0: 101171167 sectors`, grown 17,179,869,184 → **51,732,525,056 bytes**, 38,856,040,448 free.
    Kernel: `hfs_extendfs: extended "iOSRoot" to 12630011 blocks (was 4194304 blocks)` at 80.7–81.1 s. The volume
    header on the phone agrees (12,630,011 blocks of 4 KiB). No panic.
  - Timing: SpringBoard exec 70.1 s, "display on" 117.8 s (#37: 161.6 s).
  - CPU probe (`logs/boot46-cpuprobe.txt`, LBA 101,040,351): Gold 600.1 MHz; SAW4 VCTL/AVS/PMIC_STS all 0 (nothing
    has driven the Gold rail via the SAW). Details in drg/CPU-SPEED.md.
  - ABL: slot-retry-count:a 6 after this boot (counts down, as expected).
  - Linux note: the grown volume mounts on the PC only with the loop device limited to the volume
    (`losetup -r --sizelimit 51732525056`), since hfsplus looks for the alternate header at the device end.

## 2026-11-01 Boot slots: iOS installed in slot A (active), TWRP in slot B (user's request)
- The phone has no recovery partition (A/B: Power + Volume Up starts the active boot image's recovery, which was Pixel
  Experience's). Backups first, taken from TWRP and hash-checked against the phone: `backup/2026-11-01/boot_a.img`
  (`7b8b0101…`), `boot_b.img` (`d2dd23ea…`), 64 MiB each; the active slot was b.
- `fastboot flash boot_a shim-drg-boot-45.img` (31,666,176 B: kernel CI 41315901073, drgfb_hz=30, CPU probe) OKAY;
  `fastboot flash boot_b twrp-3.7.0_9-0-DRG_sprout.img` (42,373,120 B) OKAY; `fastboot --set-active=a` OKAY.
  system/vendor (Nokia's GPU/Wi-Fi/BT firmware in vendor) kept.
- ABL slot state after set-active: a: successful no, retry-count 7, unbootable no. iOS never marks the slot successful,
  so each power-on should count down; at 0 ABL falls back to slot b (TWRP). Until the shim marks success,
  `fastboot --set-active=a` resets the count. To check after the next boots: `fastboot getvar slot-retry-count:a`.
- `fastboot reboot` (first boot from flash, no USB image).

## 2026-11-01 #45: CPU voltage/clock probe in the shim + panel at 30 Hz (kernel CI 41315901073, root r19)
- Shim commit fbd4413: read-only probe on every boot (SAW4 gold-l2, CPRh status, Gold PLL, apcs_common via a spare
  core; Gold clock from PMCCNTR over 10 ms), written to the userdata log area (LBA userdata + 0x3000100).
- Boot-args = #44's + `drgfb_hz=30` (panel refresh 10 → 30 Hz; the panel itself is 60 Hz, but at 614 MHz each refresh
  costs ~27 ms of CPU, more than a 16.7 ms frame). Image `shim-drg-boot-45.img` (`317dd4d1…`), `fastboot boot` 21:32:37.

## 2026-11-01 Kernel CI 41315901073: first build on macos-15 (commit 26696c7, by the CI-move session)
- macos-14 is retired on 2026-11-02. macos-15's oldest Xcode is 16.0, whose iig emits IORPC.kernelContent (absent in
  xnu-8796). iig's output depends only on iokit/DriverKit/*.iig (no patch touches them), so `xnu/iig-xcode15` keeps
  Xcode 15.0.1's output (from run 40579543439, input sha256 checked), and `tools/iig-pinned.sh` is set as IIG; the build
  compares every generated DriverKit source with the pinned one. Green, 9 min 15 s; same source as 41311100704.
- Checked: Image macos-15-arm64, Xcode 16.0; CI check-armv80 OK (no LSE/PAC/etc., 1,869 exclusives); artifact
  `ci-out\41315901073\kernel.development.drg` (`faa369e1…`). Disassembly, as for the Xcode 15 kernels: GPU register stores
  134 × `str wN,[xN]` + 4 × `str xN,[xN]`; the only zero-register stores are the same 3 RAM writes in drgpu_cp_start;
  no cntpct/cntfrq; pmap 0912 fix present (`ubfiz x0, x0, #14, #32`).
- Not booted yet: the compiler changed (Xcode 16 clang), so it needs one boot before more is built on it.
- #44: image `shim-drg-boot-44.img` (`f9a20e1a…`) = this kernel with #39's boot-args; `fastboot boot` 09:38:18 local, root r19 as left.
- **Result (`logs/b44.log`, user: lock screen):** the macOS 15 kernel boots like the macOS 14 ones: GPU self-test PASS
  (17 µs, 266,274 kHz) at 30.76 s, display on 113.8 s, eMMC 10.9–55.8 MB/s, fb 27 ms/frame, no panic, no eMMC errors.
  **The CI move is confirmed on the phone.**
- GPU runs failed as in #43 (CP_OPCODE_ERROR at 68.0, 127.2, 187.1 s), but **the SMMU shows no fault: FSR 0x400 (format
  only), FAR 0** in all three. So #43's TF at 0x3cc0 (identical in both #43 records) was a sticky earlier fault, **not the
  cause**; the preemption explanation built on it is withdrawn (Nokia's IBs do carry preemption packets, but that is
  correlation only).
- New fact: at 68.0 s and 187.1 s the PFP read **opcode 0x00000000** at IB1 start while the CPU sees valid commands there
  (`70ec0008 00000001 …`); at 127.2 s the PFP flagged the valid header 0x70ec0008 itself. So the GPU read memory that did
  not (yet, or any more) hold what the CPU wrote: a visibility/coherency or stale-GPU-cache problem, timing-dependent.


## 2026-11-01 Kernel CI 41311100704 (drg-port 26e78fc: GPU fault diagnostics): green, image #43 built
- Pushed 13:24 UTC, green 13:33 UTC (the last macOS 14 window closed at 14:00 UTC). Artifact `ci-out\41311100704\kernel.development.drg` (`eab20932…`), with the new "fault detail" and "fault ib%u words" messages.
- Image `shim-drg-boot-43.img` (`c1b63a0e…`), #39's boot-args (drg_perf=60). The phone still has r19 (plain / -dsb /
  -deferfree runs), so booting it gives the fault details for each failing run.
- #43: `fastboot boot shim-drg-boot-43.img` 08:36:13 local (from TWRP via the bootloader), root r19 as left by #42.
- **Result (`logs/boot43-*`):** runs 2 and 3 hit CP_OPCODE_ERROR again, now with details:
  - 127.33 s: pfp opcode 0x480e9185, ib1 0x10428c314 (0 left), ib2 0x1043a4000, ctx 2 ts 0x2100;
    **SMMU: FSR 0x80000402 (TF + MULTI; 0x400 = format), FAR 0x3cc0, FSYNR0 0x11 (WNR = write, level 1)**.
  - 187.56 s: pfp opcode 0x00000000, ib1 0x105308000, ib2 0x1052dc068; the same SMMU state.
  - The words around the IB positions contain `70ec0008` (CP_SET_RENDER_MODE, 8 dw) and `70ea0001 00000001`
    (**CP_PREEMPT_ENABLE_LOCAL 1**).
- So the GPU **writes** to GPU address 0x3cc0, which is unmapped. HMD adreno-gpulist.h: the A512 has
  `ADRENO_PREEMPTION | ADRENO_64BIT | ADRENO_CONTENT_PROTECTION | ADRENO_CPZ_RETENTION`, and KGSL adds per submission
  `a5xx_preemption_pre_ibsubmit` (22 dw: CP_SET_PSEUDO_REGISTER context-save addresses, CP_PREEMPT_ENABLE_GLOBAL,
  CP_SET_RENDER_MODE, CP_YIELD_ENABLE) and `preemption_yield_enable` (CP_CONTEXT_SWITCH_YIELD). DrgGPU sets none of it.
  Working hypothesis: Nokia's driver enables local preemption in its IBs. With work queued behind it, the CP saves
  context to save areas the kernel never set (0 + offsets) → the 0x3cc0 write. Capture's pauses leave nothing queued,
  hence no save.
- Not done in the last macOS 14 window (13:44 UTC, 16 min left): a proper preemption setup can't be written and verified
  in time. Next: prove it in the shim. The shim's G4 replays cap1 through the same drgpu core: back to back (expect the
  fault), then with KGSL's a5xx preemption setup (expect none). Then the kernel build after the CI move off macOS 14.


## 2026-11-01 #42: isolation runs, root r19 (`b22fb318…`, commit 9bd51b7), kernel image #39
- Plain + trace at boot (control); `-dsb` (full barrier before each submit) at +60 s; `-deferfree` (free-on-event
  frees done in userland once the memstore shows the timestamp retired) at +120 s; all traced.
- Flashed from TWRP; `fastboot boot shim-drg-boot-39.img` 07:54:31.
- Deadline: GitHub's last macOS 14 window ends 14:00 UTC today (10:00 local); runners are retired on 2026-11-02.
- **Result (`logs/boot42-*`):** run 1 (plain): third draw (texture) read the previous frame, no kernel fault logged
  (as #40 run 1). Run 2 (`-dsb`): CP_OPCODE_ERROR on the first draw (127.8 s). Run 3 (`-deferfree`): CP_OPCODE_ERROR on
  the first draw (187.8 s). **Neither a CPU barrier before submits nor userland-deferred frees helps.**
- Pattern #40–#42 (no capture): the first test process of a boot fails on its 3rd draw (stale pixels, sometimes a CP
  fault); the 2nd and 3rd processes fail on their first draw with CP_OPCODE_ERROR. Also checked: space teardown idles the
  GPU, restores the kernel TTBR0, frees tables, then TLBIALL; KGSL's CTX_SWITCH flag only forces preamble IBs (one IB
  here). Cause still unknown → kernel fault diagnostics (commit 26e78fc, CI 41311100704).
- Generator note: p0911-make.sh restores its tree from /root/drgxnu/p0911-orig. Deleting that folder in the 2026-10-31
  cleanup made the next run diff against a tree that already had 0911 (the patch lost 3,622 lines; caught by the precheck's
  "FAILED 0911", not pushed). tree-0904 was rebuilt from pristine xnu + the series up to 0910 via test-apply-series; the
  regenerated 0911 equals the CI-proven one plus the diagnostics hunk.


## 2026-11-01 #40: GPU race test, root r17 (bench three times), kernel image #39
- r17 (`a9d086d6…`, commit 7cafdf2) = r15 + com.drg.gpubench (plain, at boot, as #36), gpubench2 (+60 s, capture without
  waiting, `drgles-cap2.bin`), gpubench3 (+120 s, capture as #39, `drgles-cap3.bin`); logs drgles{,2,3}.log. The no-wait
  capture was checked in TWRP first (Linux bench: PASS, identical to cap1). Flashed from TWRP, OKAY.
- `fastboot boot shim-drg-boot-39.img` (same kernel and boot-args as #39).
- **Result (`logs/boot40-*`, pull 2 min 40 s):** run 1 (plain, as #36): clear OK, triangle OK, **texture WRONG**: it read
  `0 red 2016 green 2080 blue`, i.e. the previous (triangle) frame; no GPU fault and no kernel GPU message. Run 2 (capture
  without waiting): **PASS**. Run 3 (capture, waits): **PASS**.
- Flags (cap1 and boot40-cap3, the same): contexts 0x001088d2 / 0x041088d2 (USER_GENERATED_TS, PER_CONTEXT_TS, no SYNC);
  submits 0–2 flags 0x8 (CTX_SWITCH) with one IB; submits 3–4 flags 0x2 (KGSL_CMDBATCH_MARKER). The blob issues no
  wait ioctl (same ioctl set as Linux), so it learns completion from the memstore. Memstore offsets match
  kgsl_devmemstore (sop 0, eop 8, entry 40).
- So the GPU work is right (identical to Linux), but in the plain run the blob read the pixels before the texture draw's
  result was in memory. Cause not known yet. Next: `-trace` logs memstore sop/eop and the driver's retire state at each
  submit and after each glReadPixels, on Linux (TWRP) and iOS.


## 2026-11-01 Kernel CI 41218190054 (drg-port 20eb6f2: patches 0912 + 0913): green, image #39 built
- First try (2026-10-31 16:08 UTC) was refused by GitHub's scheduled macOS 14 brownout (14:00–24:00 UTC, retirement
  2026-11-02); rerun 2026-11-01 04:05 UTC, 7 min 18 s.
- Artifact `ci-out\41218190054\kernel.development.drg` (`2bbe37bf…`). Checked in the binary:
  - 0912: `pmap_sync_page_attributes_phys` is `ubfiz x0, x0, #14, #32` (was `lsl w0, w0, #14`);
  - 0913: the multi-block error message is present.
- Image `shim-drg-boot-39.img` (`9a82222e…`) = #36's boot-args with `drg_perf=60` (the per-minute report that measured eMMC
  speed in #18).
- #39: r16 (`73d99c57…`) flashed from TWRP (396 MiB, OKAY); `fastboot boot shim-drg-boot-39.img` 2026-11-01 00:24:01
  local, "Booting OKAY".
- **Result (user + logs, pulled with drg-pull-live.sh in 2 min 53 s; `logs/boot39-*`):** lock screen ≈2 min after boot
  ("display on" 114.4 s, frames 3–7 at 114.7–115.7 s; #38: lock screen at ~1550 s). User: "much better than before, but still
  much laggy"; the wallpaper/background is the worst.
- eMMC (DRG PERF, per minute, while busy): reads 8.9 / 18.7 / 33.7 / 74.8 / 21.3 MB/s, writes 22.6 / 39.0 / 17.3 / 27.7 /
  20.6 MB/s. The first minute read 1.2 GB in 12,769 ops and wrote 298 MB (#18: 0.07–0.15 MB/s). No DRG EMMC errors.
- **CPU: Gold cores at 600 MHz** (DRG PERF cpu0/cpu1). With CPU drawing, this is the next big cause of lag.
- **GPU bench on iOS: RESULT PASS** (clear, triangle 2016 green/2080 blue, texture quadrants: as on Linux). Capture
  `logs/boot39-cap.bin` vs `cap1.bin` (TWRP) with cap-diff.py: all 5 submits identical except 3 tagged GPU addresses in
  object 29 (submits 2–3: 0x0002…_7ffea4000 vs 0x0002…_106354000, the same object's address with a flag in bits 48+).
- Not explained yet: #36 (same DrgGPU code, no capture) hit CP_OPCODE_ERROR on the first draw. Neither #36 nor #39 mapped
  a page above 4 GB (115 / 113 "managed page" reports, all below), so 0912 is not the reason. Difference: capture waits for
  every submit and reads every object between submits. To test: bench without capture, then with, in one boot (userland only).


## 2026-10-31 Shim eMMC multi-block test (no payload, `SHIM_CFLAGS=-DDRG_EMMC_MB_TEST`, `shim-drg-emmcmb.img` `682b2d9c…`)
- Facts used: HMD sdhci.c/sdhci.h/sdhci-msm.c (reference, research/hmd-ref): 12-byte 64-bit ADMA2 descriptors, END on the
  last data descriptor (NO_ENDATTR_IN_NOPDESC), Auto-CMD23 with the count in ARGUMENT2, max 64 KiB per descriptor.
  Measured #10: SDHCI 3.00 (0x6B02), Host Control 2 0x0003 (HS200, no v4), clock word 0x0007 (200 MHz base, divider 0),
  CQE off.
- Region: userdata + 0x3001000 (LBA 0x4401000), 2 MiB, past the iOS image and the R6/log blocks. Results read from the
  userdata log in TWRP:
  - single-block read of 2 MiB (backup): **753 ms**;
  - multi-block write of 2 MiB: **14 ms**, R1 0x900, no Auto-CMD or ADMA errors;
  - multi-block read: **13 ms**, 0 bad words;
  - 11 spot sectors through CMD17: 0 bad; odd 100-sector write / 300-sector read: 0 bad;
  - restore: 0 bad (multi read and CMD17 spots).
- → patch 0913 (drg_emmc.c multi-block, CMD12 + per-sector fallback), commit 20eb6f2, with 0912; precheck 23/23; CI pushed.

## 2026-10-31 #38: same kernel and root, boot-arg `drggpu=0` (DrgGPU returns at the start of start())
- Image `shim-drg-boot-38.img` (`1df6e419…`) = #36's boot-args + `drggpu=0`. `fastboot boot` 11:06:05.
- Question: does the lock screen come back without DrgGPU? Yes → its start's effects; no → shim or another change since #31.
- **Result (log pulled with drg-pull-live.sh, 2 min 26 s; `logs/b38.log`):** the lock screen came at about 1551 s (25 min), with
  no key press: iOS turned the display off at 1497 s and on at 1541 s by itself, then drew frames 7–13. Until then #38 matched
  #36/#37: "display on" 155 s, frames 2–4 at 155–162 s (backboardd's boot logo), then nothing. **So DrgGPU is not the
  cause**: #36 was force-reset at 14 min and #37 panicked at 5 min, both before 25 min.
- What SpringBoard waited for: activity stops after ~280 s. installd starts at 1475 s, MobileInstallationHelper at 1477 s,
  lsd past its thread watermark at 1495 s, and SpringBoard proceeds at 1496 s. analyticsd was caught at 278 s with
  92.1 s sys / 1.7 s user (CrashReporter `analyticsd.cpu_resource…ips`: SQLite → one libsystem_kernel syscall).
- Root cause of the slowness (source + measurement): `drg_emmc.c` moves **one 512-byte sector per CMD17/CMD24**, polled.
  #18 measured eMMC reads at 69–154 KiB/s. The card's 1 MiB write cache is also off (EXT_CSD cache ctrl 0x00; Linux turns
  it on). Fix to do: multi-block CMD18/CMD25 up to the 2 MiB DMA window, proven in the shim first.


## 2026-10-31 Kernel CI 41203418443 (drg-port 36ec3f4): green, image #36 built, not booted
- Changes, each checked before the push (no guessing, user rule 2026-10-31):
  - core clock under XNU = `mach_absolute_time` at the kernel timebase. Facts: fdt.dts timer clock-frequency 0x124f800
    = ADT timebase 19,200,000; kernel stamps match wall time over 30 min (reset 07:51:42 + 1802 s = 08:21:44).
  - `drgpu_us_ticks` = freq * us / 1e6 (the old freq / 1e6 * us made every wait 1% short, found by the phone test).
  - `gpu/drgpu/test/clock_test.c`: the core built with -DKERNEL, run on the phone's CPUs in TWRP: 10/10 PASS
    (20 ms timeout fails at 20.002–20.006 ms; udelay(2000) = 2000 us; 300 ms poll = 300014–300017 us; RPM budget 500000 us;
    the #35 cfg_ahb/bimc_gfx register cases pass).
  - Zap image + metadata from the low-bank window 0x84a00000 (2 MiB), which XNU never maps. HMD's arm64 dma-mapping.c clears the
    linear-map PTEs for both, and shim G2c loaded the zap from this bank (0x80100000 / 0x801b8000).
- Paths #36 reaches for the first time, checked: RPM acks are polled (no IRQ); DrgGPU is the only kernel RPM user; SMC
  works under XNU (PSCI); SPI 332 setup matches shim `drg_gic_spi`; `sleh_irq` passes SPIs by INTID (the same path as the timer
  and IPIs); ADT cpu reg = real MPIDR.
- Kernel binary `ci-out\41203418443\kernel.development.drg` (`3103616870d331a5…`): no cntpct/cntfrq in GPU code; all 137
  `drgpu_wr` and 4 `drgpu_wr64` stores are `str wN/xN, [xN]` (the 3 `str wzr` are RAM: smmu_info, ring).
- Image `shim-drg-boot-36.img` (`596da6ab…`), #35's boot-args. Payload 16,958,384 B ends at 0x8442C4B0.
- Root: no reflash. The phone keeps its post-#35 state, so this boot skips the first-boot work. Pull base next time:
  `ios-root/phone-after-boot35.img`.
- `fastboot boot shim-drg-boot-36.img` 09:09:30, "Booting OKAY" (via `adb reboot bootloader` from TWRP).
- Read back: `ios-root/phone-after-boot36.img` (102 MiB changed, verified). Logs appended after #35's:
  `logs/boot36-kernel.log`, `logs/boot36-drgles.log`.
- **GPU (observed): DrgGPU up under XNU for the first time.**
  - 30.186 s: `clock 19200000 Hz (kernel timebase); cntfrq_el0 reads 19200000`. CNTFRQ was right, so #35's ~0 timeouts came
    from the raw `cntpct_el0` read under XNU (not measured further; the core no longer reads it).
  - 30.191 s: zap shader loaded by TZ at 0x84b00000 (the new low-bank window).
  - 30.213 s: self-test PASS, marker retired in 17 µs, 1 interrupt, 266,258 kHz. 30.214 s: "Adreno 512 up (level 2, DCVS)".
- **Bench:** EGL 1.5, GL "Adreno (TM) 512", "OpenGL ES 3.2 V@415.0"; 16 texture units; **clear: 4096 red OK**.
  - Triangle: 0 green / 0 blue, WRONG. At 84.399 s DrgGPU saw INT 0x200 (CP_HW_ERROR) with CP_INTERRUPT_STATUS 0x1 =
    A5XX_CP_OPCODE_ERROR. RBBM 0x800001c1, rptr = wptr 0x7e. Recovered; the context was invalidated, and the 2 later
    GPU_COMMANDs got 35 (Linux EDEADLK, as KGSL does).
  - Checked, not the cause: IB units (bytes, %4, dwords in CP_INDIRECT_BUFFER_PFE), KGSL cmdlist fields, no preamble skipped,
    objects page-aligned with the same CPU and GPU address. Unknown: which IB word the CP rejected.
- 213 × "IOMemoryDescriptor physical with managed page" with backtraces (XNU DEVELOPMENT report) for the physical-view mappings.
- drg-kmsg appended the start of the buffer twice (lines 1116+ repeat 170+).
- Boot speed: no first-boot work. SpringBoard 73 s, backboardd at DRG FB 110 s (#35: 735 s). Screen still on the Apple logo
  (as in every boot since #32). driverkitd jetsam-killed at 6 MB again.


## 2026-10-31 #35: GPU clock diagnostics (kernel CI 41198435233), root r14
- Kernel: drg-port 38f32fe, CI 41198435233 green (7m29s). Artifact `ci-out\41198435233\kernel.development.drg`,
  SHA-256 `6f99a57e…49133db2`. Each GPU clock branch that does not start is logged by name with its CBCR before
  the enable and after a 20 ms wait.
- Root r14 (`d0bb4e94…`) flashed from TWRP with drg-flash-diff (408 MiB in 27 runs). It adds jetsam limits:
  com.drg.gpubench unlimited, com.drg.kmsg 16 MB.
- Image `shim-drg-boot-35.img` (`6230fcf0…`): #34's boot-args with the new kernel. `fastboot boot` 07:58:28, "Booting OKAY".

- Read back from TWRP: `ios-root/phone-after-boot35.img`, verified equal to the phone (387 MiB changed in 30 runs).
  r14's jetsam entries are on the phone. Logs: `logs/boot35-kernel.log` (220 KB, kernel time 426–1802 s), `logs/boot35-drgles.log`.
- **GPU (observed):** bring-up failed again, now with numbers:
  - `gcc_gpu_cfg_ahb`: CBCR 0x20008001 before and after (CLK_OFF = 0, so it was running), yet reported as failed;
  - `gcc_bimc_gfx`: 0x80000000 before (off), **0x1 after (running)**. The "20 ms" wait gave up within 13 µs (log stamps
    426.272661 → .272674);
  - `gcc_gpu_bimc_gfx` and `gpucc_cxo` passed. Retries at 456 s: only cfg_ahb "failed".
  - So the clocks work; the core's timing does not. Under XNU, `drgpu_freq()/drgpu_ticks()` (raw `cntfrq_el0`/`cntpct_el0`)
    made every timeout about 0, and `drgpu_poll`'s `(int)` cast of a success can come out negative (that explains cfg_ahb,
    if `cntfrq_el0` reads a small value; to be confirmed by the new log line).
  - Fix (not built yet): under `KERNEL` the core takes `mach_absolute_time` and the kernel timebase
    (`drgpu_os_ticks/freq` in DrgGPU.cpp), `drgpu_poll` never returns a negative success, and DrgGPU logs the raw
    `cntfrq_el0` once. Precheck 22/22; shim side builds with -Wall -Wextra and does not use the new hooks.
- **Bench:** Nokia's libraries loaded, Adreno GLES initialised, then "no DrgGPU service", eglInitialize 3003, RESULT FAIL
  stage 2. That is expected with the driver down; r14's jetsam limit worked (no kill).
- **Slow boot (observed):** `logd_helper` 478–716 s, 90.2 s sys / 0.15 s user. It wrote
  `/private/var/db/uuidtext/dsc/8F97…` (101,685,978 B), which r14 does not have. Every root image starts from the clean base,
  so every boot is a first boot (1,299 files created under /private). The eMMC driver busy-waits for completion
  (`drg_emmc.c` wait_int), so that I/O counts as kernel CPU in the caller. backboardd reached DRG FB at 735 s.
- `driverkitd` was killed at 720 s for exceeding the 6 MB jetsam default (no D22 entry).

## 2026-10-30 GPU I3: XNU driver DrgGPU written, precheck clean (not built or booted yet)
- Patch `xnu/patches-drg/0911-drg-gpu.patch`, generated by `xnu/drg-src/p0911-make.sh`. It contains:
  - the portable core, copied byte for byte from `gpu/drgpu` into `bsd/dev/drgpu`;
  - `iokit/Kernel/arm/DrgGPU.cpp`;
  - the ABI in `gpu/drgpu/drgpu_uc.h`.
- `tools/drg-precheck.sh`: the series applies, and 22/22 files compile with CI's flags (`-Werror`). Nothing is linked
  or run yet. **The kernel CI build is still unspent.**
- What it does:
  - firmware from the shim blob (`drgpufw`);
  - SPI 332 routed to the boot CPU, with the handler installed on every CPU;
  - a self-test at start: a marker retired through the IRQ;
  - idle collapse after 80 ms, plus DCVS;
  - fault recovery by power cycling the GPU;
  - per-process GPU address spaces, objects mapped at the same address in the task and on the GPU (USE_CPU_MAP);
  - IOSurface import.
- Memory follows Linux's arm64 non-coherent `dma_alloc`: ordinary pages, cleaned once, then used only through a
  write-combined mapping of their physical pages. The buffer's own VM object is never re-attributed.
- Core change in the same commit:
  - memstore is now alone in a 16 KiB page;
  - no SMMU register access while collapsed; `drgpu_cp_start` flushes the TLB anyway.
- Retested with the shim, passing on the first run: `shim-drg-boot-g4o.img` (8d30701a…), log
  `research/vendor-adreno/trace/g4-run15.txt`. G4 PASS: replay 144/144, 5/5 IRQs, collapse x3 identical, spaces
  isolated.
- User side, commit 93ddb2f: `gpu/drgles/host_darwin.c` (libSystem, Linux values above) and `gpu/drgles/kgsl_ios.c`
  (Nokia's KGSL calls onto DrgGPU).
  - `test/kgsl_ios_test.c` runs the measured call sequence against a mock DrgGPU: PASS.
  - Both files compile warning-free for arm64-apple-ios16.
  - In the same commit, DrgGPU's `GPUREADONLY` now limits only the GPU mapping. Patch 0911 was regenerated; precheck
    is still 22/22.
- The iOS bench now builds on the PC (commit e1e9f1d, `gpu/drgles/build-ios.sh`: clang-21 + ld64.lld with our own .tbd
  stubs, ad hoc signed, ARMv8.0 only). The one CI run is the kernel alone. Plan: `drg/GPU-I4-PLAN.md`.

## 2026-10-30 GPU I3 part 2 PASS (shim): per-process GPU address spaces
- Image `shim-drg-boot-g4n.img` (7e7e6759…); log `research/vendor-adreno/trace/g4-run14.txt`; commit 8456d03.
- Replay in process space A: 144/144 comparable objects identical to Linux. Collapse/resume x3 gives identical
  redraws. Spaces A and B are isolated.
- Details are in `GPU-IOS-DESIGN.md` (I3 part 2).

## 2026-10-30 GPU G3r PASS (shim): Nokia's GPU work replayed, identical to Linux
- Capture (TWRP, drgles bench `-capture`): 40 objects, 5 commands, `research/vendor-adreno/capture/cap1.bin`.
- Shim `shim-drg-boot-g3r1.img` (af46869b…): every object at its own GPU address through the portable page-table code
  (`gpu/drgpu/drgpu_pt.c`). The IBs ran with KGSL's framing and a CACHE_FLUSH_TS fence.
- Each draw finished in about 20-26 µs; no faults.
- **146/146 object snapshots match Linux bit for bit**, including the render target after clear, triangle and textured quad.
- Design and gates: `drg/GPU-IOS-DESIGN.md`.

## 2026-10-30 Silver cores: cluster off, never powered on again (shim, s1-run1)
- Image `shim-drg-boot-s1.img` (a7a024c0…); log `research/vendor-adreno/trace/s1-run1.txt`.
- PSCI AFFINITY_INFO after the Silver→Gold handoff: Silver 0-3 and Gold 1-3 **off** (1), only Gold 0 on.
- A CPU_ON of Silver 1 then: rc 0, but the core stays **ON_PENDING (2)** for over 1 s. The new start.S entry marker
  (`sec_entered`, the first store in `secondary_entry`) shows it **never executes**.
  - With Silver CPU0 still alive, all 7 secondaries started (boot #3); the failure is CPU_ON after the whole Silver
    cluster has collapsed.
- **Decision:** Silver is never powered on again. It cannot run XNU (no 16 KB granule, TGran16 0, boot #3), and a
  CPU_ON leaves a core stuck half-on.
  - XNU uses the four Gold cores (`cpus=4`, boot #7).
  - The shim's spare-core probes use Gold 1-3 only, and every run logs the core states (read only).

## 2026-10-30 GPU G2e PASS (shim): all GPU levels and the bus vote
- `shim-drg-boot-g2e1.img` (33ad92dc…).
- Measured 160.09 / 266.22 / 370.29 / 430.34 / 266.22 MHz, with the PLL0/PLL1 ping-pong as Linux does it.
- CX vote 192 and mem-acc corner 2 at 430 MHz; the GPU bus vote (RPM bslv 0 `bw`) sent at every level.
- All RPM requests acknowledged without error. A CP write at every level, no faults.
- Details are in `gpu-research/TWRP-MEASURED.md` §6g.

## 2026-10-30 GPU G2d PASS (shim): GPU at 266 MHz, measured
- `shim-drg-boot-g2d2.img` (6f10c312…).
- SECVID_TRUST_CNTL read 1 before and 0 after the secure-mode exit (gap from G2c closed).
- Counter check at XO: 19.21 MHz. PLL0 locked in 25 µs (registers identical to Linux's), gfx3d → PLL0/2.
- **Measured 266.2 MHz.** CP_MEM_WRITE at 266 MHz OK, no faults.
- Rails already at the levels TWRP showed at 266 MHz (CX 764 mV, MX 852 mV): no RPM vote needed.
- g2d-run1: with clock gating on, the counter counted ~0 when idle, and the self-check stopped before the PLL was touched.
- Reading PLL1 registers in TWRP crashed TWRP.
- Details are in `gpu-research/TWRP-MEASURED.md` §6f.

## 2026-10-30 GPU G2c PASS (shim): zap shader through TZ, GPU out of secure mode
- `shim-drg-boot-g2c1.img` (4ade8be9…); returned to the bootloader on its own after 96 s.
- PAS INIT_IMAGE, MEM_SETUP and AUTH_AND_RESET for pas 0xd all returned 0 on the first try, without the scm_pas bus vote.
- CP_SET_SECURE_MODE 0 was consumed, the GPU went idle, and SECVID_TRUST_CNTL reads 0. CP_MEM_WRITE still lands afterwards.
- Details are in `gpu-research/TWRP-MEASURED.md` §6e.

## 2026-10-30 GPU G2b PASS (shim): GPU command processor runs Nokia's microcode, GPU writes RAM
- Runs 3-9; every risky SMMU access was made on a spare Gold core, so no run needed a forced restart.
- Cause of the run 1 hang: the hypervisor traps the GPU SMMU's global registers, and an access with base writeback
  or a store of the zero register never completes. Reading context bank 2 (the secure bank) never completes either.
  Fix: MMIO only as plain `ldr/str Wt,[Xn]` (drg_gpu.c rd/wr).
- Cause of the run 2 reset: ABL leaves the SMMU on with every stream set to fault.
  Fix: attach stream 0 to CB0 exactly as HMD's arm-smmu.c does (readback identical), with an identity 2 MiB page table.
- Run 9 (`shim-drg-boot-g2b9.img`, f35f473f…):
  - ME_INIT consumed (RPTR 9), and the GPU wrote its RPTR shadow and CP_MEM_WRITE 0xc0ffee01.
  - No SMMU or CP faults. The zap shader was not needed for this.
- Details are in `gpu-research/TWRP-MEASURED.md` §6d.

## 2026-10-30 GPU G2b (shim) runs 1-2: CP start resets the phone; SMMU global space hangs
- Run 1 `shim-drg-boot-g2b.img` (3f5b78f4…): G2a PASS, then a permanent hang on the first GPU SMMU register read (0x5040000).
  The user forced a restart.
- Run 2 `shim-drg-boot-g2b2.img` (721e4dc5…): start sequence (159 writes) OK, microcode and ring set up.
  The CP start (CP_ME_CNTL = 0) reset the phone within seconds.
- The log was read via TWRP both times (`research/vendor-adreno/trace/g2b-run1/2.txt`). Details are in `gpu-research/TWRP-MEASURED.md` §6d.
- Next candidate: load the zap shader through TZ before the CP start, as the kernel does.

## 2026-10-30 GPU G1+G2a (shim, no payload): GPU powered, registers answer
- Image: `ios-sweet/shim/out-drg/shim-drg-boot-g2a.img`, SHA-256 `a52353e2…1d9ef1`, `fastboot boot` from RAM.
- The log was read via TWRP from userdata + 0x3000100 (all zeros before the run). The image reset to the bootloader by itself after about 90 s.
- G1: ABL leaves the GPU fully off (CX/GX GDSC collapsed, gfx3d clock off).
- G2a: CX GDSC on, BHS status 0x3, gfx3d on XO, GX GDSC on, gfx3d/rbbmtimer/rbcpr on.
  Registers: VBIF_VERSION 0x20110000, CP_ME_CNTL 0x303 (halted), RBBM_STATUS 0x1; the write/readback test passed.
- Result: **G2a PASS.** Details are in `gpu-research/TWRP-MEASURED.md` §6c. Next: G2b (SMMU, microcode, zap, CP NOP).

## 2026-10-29 GPU G1 (TWRP, no iOS boot): Nokia's Adreno driver runs outside Android and renders correctly
- Phone came up in fastbootd (`is-userspace: yes`, "Unrecognized command boot"); `fastboot reboot bootloader` then `fastboot boot` TWRP (RAM only). Later `adb reboot bootloader` + TWRP again for a cold GPU start; no USB drop that time
- vendor_b is a retrofit dynamic partition (LP metadata on system_b); read-only extent copy → WSL `/root/vendor-drg/vendor_b.img`; Adreno driver + firmware in `research/vendor-adreno/files/` (out of git)
- GPU measured: **Adreno512v1**, chip ID 0x05010200, 430/370/266/160 MHz, zap `a512_zap` (PAS 0xd, phys 0xf6b00000)
- `ios-sweet/gpu/twrp-probe/gles-probe` (commit bb9b7a8): **PASS** ×3 (clear 4096/4096, triangle 2016/2080 exact). KGSL use = 9 ioctls; GPU objects are shared virtual memory (GPU VA = CPU mmap VA)
- ftrace of the kernel's cold start and wake-up (GDSC/clock/RPM/TrustZone PIL/175–248 GPU register writes): the shim's G2 recipe
- Details and evidence: `drg/gpu-research/TWRP-MEASURED.md`

## 2026-10-28 #31: full-screen scaling (0910) + root r10 (Reduce Transparency off)
- Kernel CI 40628879866 (0910: every panel pixel samples the presented 1125x2436 pixel at its centre; DrgHID maps panel fractions)
- r10 flashed by chunk diff (TWRP chunkhash, 359 MiB second piece, 22.9 s OKAY); boot at 00:03:15
- **User: scaling perfect** (whole frame visible). **No frosted glass** even with Reduce Transparency off (no GPU: iOS draws no blur at all). **Still laggy** (614 MHz, CPU drawing, 10 Hz panel refresh)

## 2026-10-27 #30: TOUCH WORKS: home screen, App Library, Settings, app switcher
- Kernel CI 40626140697 (0909 drg_ts.c Goodix GT915L polling, DrgHID OTM1911A 1080x2280 63x134 mm) + shim RPM/touch bring-up; root r9
- **User (photos + video `logs/boot30-video.mp4`, frames `logs/boot30-frames/`): swipe-up unlock, home screen with dock (Phone, Safari, Messages),
  App Library, Settings (About: iOS 16.7.16, iPhone X, capacity 17 GB, available 3.8 GB), app switcher card**
- Graphics issues seen: (1) the 1125x2436 iPhone X frame is cropped, not scaled, to 1080x2280 (status-bar clock half cut, home indicator gone);
  (2) flat grey dock/widget/folder-label/search backgrounds (no GPU blur; Reduce Transparency set by r8); (3) choppy at 614 MHz with CPU blending;
  (4) dark smudged halos behind App Library labels (blend/vibrancy, to check)

## 2026-10-27 #29: touch chip answers (shim drg_ts.c)
- QUP4 I2C clock from XO: CBCR 0x00000001 (on). gpio14/15 blsp_i2c4. Goodix reset (INT low → 0x5d): after it RST io=3, INT io=1
- QUP v2 FIFO transfer write 0x8140, read 6: OPERATIONAL 0xF60 (max input done), I2C_STATUS 0x0C110000, ERROR_FLAGS 0
- Data after the 2-byte input tag (87 06): **39 31 35 4C = "915L"**, then 41 20 → **Goodix GT915L** at 0x5d answers

## 2026-10-27 #24–#28: touch power (LDOs, ownership, own RPM client)
- #24 printed no LDO (my filter used TYPE 0x21); #25: PM660/PM660L regulators are **TYPE 0x04** (qpnp-regulator.c), LDO n = peripheral 0x3f + n
  (PM660 SID 1 0x40–0x52 without 0x43, PM660L SID 3 0x40–0x49)
- #26: **pm660_l11 (touch I2C) on, 1800 mV**; **pm660l_l6 (touch analog) off**, set to 3312 mV (COMMON2 mV in 0x40/0x41)
- #27: L6's SPMI owner is **EE 4 (RPM)**; nothing written
- #28 (shim drg_rpm.c, own polled GLINK + rpm-smd v0 client): TOC tx 0x200/0x6f8, rx 0x900/0x6f8, indices 0; VERSION/OPEN "rpm_requests"/remote OPEN all done;
  request ldob 6 swen=1 uv=3300000 → RPM ack ('req', 'msg#', 4); **L6 EN 0x80, STATUS 0x84 (VREG_READY): on**

## 2026-10-27 #18–#23: measurements, Nokia buttons, blended layers, Nokia-only kernel
- #18 (kernel 0906, RAM 0xae000000+3.25 GiB, root r8): `DRG PERF` every 60 s: **Gold cores 599–600 MHz**, **LSE emulations 0**, eMMC read 69–154 KiB/s,
  kernel time per minute: analyticsd 36–55 s, launchd 29–44 s, mediaserverd 11–13 s, duetexpertd 32 s. Lock screen reached; black background, red clock.
  Log (fast changed-chunk copy, 804 MiB): mediaserverd 3.1 M "Connection invalid" + 404,055 failed lookups of com.apple.BTAudioHALPlugin.xpc;
  vmd 402,419 failed lookups of com.apple.commcenter.coretelephony.xpc → root r9 disables BTAudioHALPlugin.driver and removes vmd
- #19 (shim OSM readout): `OSM SIL/GOLD en=0 want=0`, Gold table rows all 0, `PLL L sil=0x48 gold=0x20` (32 × 19.2 = 614.4 MHz): OSM off, table empty (Linux programs it)
- #20 (root r9, drgfb_noconsole=1): lock screen came; then the display turned off (fade from the top); no button or touch reaction
- #21/#22 (shim key watch): SPMI arbiter ver 0x30000000; **power = PM660 PON 0x810 bit 0, vol+ = bit 1 (apid 4), vol- = PM660L GPIO 7 RT_STS bit 0 (apid 0xA7)**, all confirmed by presses.
  Touch as ABL leaves it: GCC blsp1_ahb on (0x2000C220), **blsp1_qup4_i2c off (0x80000000)**, TS reset GPIO 66 and irq GPIO 67 `ctl=1 io=0` (input, pull-down)
- Audit: the kernel still built the other phone's UFS/touch/RPMh/SPMI-v5/USB drivers and a battery PMIC path (none reached on the Nokia) → patch 0908 removes them
- #23 (kernel CI 40619688311 = 0907 Nokia keys + layer blending/w30r, 0908 Nokia-only; root r9): **lock screen with the blue wallpaper, white clock**;
  **volume buttons work (iOS volume HUD)**, **power button turns the screen on and off**. Touch does not work (no Nokia touch driver yet).

## 2026-10-27 #17: AMFI IOService (0905) + r7 root (bluetoothd, fairplayd.H2 removed)
- userdata: 493 MiB diff `ios16-r7-from-boot16.simg` (SHA-256 d288841d…), checked first: boot-16 copy + diff = r7 (0138ef4a…). `fastboot flash userdata` 11.5 s OKAY
- Kernel: CI 40579543439 (0905), check-armv80 OK, 0 sweet/xiaomi. Image `shim-drg-boot-ios3.img` (432d527c…), boot-args as #16
- First `fastboot boot` right after the flash stayed on the Android One logo (ABL, not our code). After Power+Vol-down to Download mode, the same image booted at 17:14:56
- Seen (user photos): no more fairplayd.H2/bluetoothd; extensions now load (the AMFI fix works); then a loop of `CRASH AegirPoster … sig 6` and `exec nanotimekitcompaniond`
- **Read back (TWRP copy 18:11–18:25, phone and copy SHA-256 4fe848b3…, crash reports in `logs/boot17-crash/`, launchd's log):**
  - nanotimekitcompaniond: 89 starts, each exit(0) (Apple Watch faces)
  - AegirPoster: 84 starts, `NSInvalidArgumentException: -[__NSArrayM insertObject:atIndex:]: object cannot be nil` in
    `-[NUNIAegirRenderer getOrCreateUniformBufferforFrameBufferIndex:]` (Metal renderer via ClockKitUI `CLKUIMetalQuadView`): no Metal device.
    Only AegirPoster uses NanoUniverse/ClockKitUI among the 10 poster extensions (dependency walk in the shared cache)
  - KonaSynthesizer 21, MacinTalkAUSP 19, SiriTTSSynthesizerAU 19 starts: `NSInternalInconsistencyException: plugin has invalid sandbox or container: error 2 path ?`
    in PlugInKit before extension code. Error 2 = ENOENT from our Sandbox policy stand-in's container-path op. **Kernel gap: needs a real container lookup.**
  - once each: `assetsd requires TCCPhotosService access` (×2), locationd SIGBUS jumping into `OBJC_CLASS_$_NSURLSessionConfiguration` from CFNetwork
  - the phone's last userdata block now holds the HFS+ alternate header (written by the r7 diff)
- Next (r8 root + 0906 kernel): remove nanotimekitcompaniond; disable AegirPoster and the three speech-voice extensions; Reduce Motion + Reduce Transparency;
  0906 adds the Phase 0 `DRG PERF:` report every 60 s and logs each AKS selector twice.

## 2026-10-27 #16: iOS boot with eMMC writes (emmcrw=1): root mounts, launchd runs, Apple logo
- Kernel: CI run 40564956106 (drg-port e920107, patch 0904), check-armv80 OK (2,346,267 lines), 0 sweet/xiaomi names
- Image `shim-drg-boot-ios2.img` (SHA-256 04d2b0b4…7a3beae2), payload 16,907,504 B, ADT 9676 B. Boot-args = #14 + `emmcrw=1`
- "Booting OKAY" at 15:16:55. **Seen (user, 9 photos + a 25 s video from about 15:23, frames in `logs/boot16-frames/`):**
  - shim: Gold handoff, xnu loaded (INITRD hi=8441FCF0, ENTRY FFFFFE000749C488), 15 s pause, XNU: 4/4 Gold CPUs, SGI1 verified, AKS, WDT, HID, battery fallback,
    `DRG FB: AppleCLCD 1080x2280 stride 4320 at 0x9d400000 … presented as 1125x2436`
  - **No mount loop any more: HFS+ root mounts, launchd starts** and execs about 100 daemons (keybagd, usermanagerd, notifyd, fseventsd, logd, lockdownd, backboardd,
    configd, powerd, runningboardd, securityd, sharingd, cryptexd, symptomsd, triald, …). Many `DRG AKS: <daemon> sel N … -> 0x0` calls succeed
  - **The Apple logo is on the screen** (video), with the console over it
  - Respawn loop: `exec xpcproxy` / `exec fairplayd.H2` / `exec bluetoothd` repeating for minutes (these daemons exit and launchd starts them again)
  - `logd_helper[92]` and `analyticsd[96]` "caught burning CPU": >50% over 180 s, **almost all system time** (89.96 s sys vs 0.14 s user; 157.2 s sys vs 2.9 s user)
  - `DRG AKS: securityd sel 10 … -> 0xe00002c7` (kIOReturnUnsupported from our AKS stub), `DRG Sandbox: identityservicesd privilege 12001 denied`
  - The `DRG EMMC: EXT_CSD …` / `ready, read-write` lines scrolled past before the photos and are **not seen yet**. The root mounting at all shows the journal header write worked.
- Result: **R6 reached: writable eMMC root, iOS userland is running.** No panic up to the photos (about 7 min in).
- **Later (user photo + 3 videos 15:44–15:45, about 28 min in; frames in `logs/boot16-frames2..4/`):**
  - **SpringBoard runs and draws the iOS lock screen**: red "Wednesday, December 31", big clock "4:55", camera button bottom right (video 3 frame 8).
    The date is the epoch in local time (`[SpringBoard] 1969-12-31 16:…`): there is no RTC time source yet.
  - `DRG SURF: SpringBoard create id 4 272x104 fmt 0x42475241 bpe 4 …`, ids 5/6 (fmt 0x4c413038, bpe 2), `SpringBoard trap 0`, `sel 35`, `sel 41`: our IOSurface path works
  - `[SpringBoard] trying to set state of all layer…`, `#ConfigurationUpdateManager longPressBehavior: 0`
  - **`CRASH PosterBoard[403]`: `pc 0x2137a4268` = `lr`, `reason ns 2 code 0x5`** (OS_REASON_SIGNAL, 5 = SIGTRAP: a deliberate trap, e.g. a Swift runtime check), launchd starts it again
  - More daemons: maild, datamigrator, diagnosticextensionsd, remotemanagementd, ndoagent, nanoregistryd, callservicesd, duetexpertd, ContextService, financed, …
  - `DRG AKS: profiled sel 31 … out 0/32768 -> 0xe00002c7`, `securityd sel 10 -> 0xe00002c7` (unsupported in our AKS stub);
    sandbox denials: triald 1002, dasd 1002, cloudd 10001
  - fairplayd.H2 / bluetoothd keep respawning
- **Milestone: the iOS 16.7.16 lock screen on the Nokia 6.1 Plus.**

## 2026-10-27 #15: R6 shim write test (one block, 8 GiB past the iOS image)
- Image `shim-drg-boot-wtest.img` (SHA-256 934dd146ac1d…f697c), no payload: the eMMC probe runs on Gold after the handoff, then `write_test()`
- Target: LBA 0x4400000 = userdata first (0x1400000) + 0x3000000. The image ends at 0x3400000; the shim refuses anything below 0x3500000 (+512 MiB margin) or past userdata's last LBA
- Steps: read the original → CMD24 a pattern (0x4e4f4b41 ^ i*0x01010101) → read back and compare → CMD24 the original → read back and compare
- "Booting OKAY" (5.1 s). **Seen (user photo):** probe lines as in #12 (host ctl 0x38 in HOSTCTL=0x00000B38, CQE cfg 0, GPT ok, USERDATA part 0x55 first 0x1400000 last 0x747BFDE), then
  `WTEST lba 0x4400000`, `WRITE rc=0 r1=0x900`, `VERIFY bad=0 w0=4E4F4B41`, `RESTORE rc=0 r1=0x900`, `check bad=0`, **`WTEST PASS: write, readback, restore`**, `DONE`
- Result: **CMD24 with one 64-bit ADMA2 descriptor writes the eMMC** in ABL's controller state; R1 0x900 = READY_FOR_DATA, state tran, no error bits. The block is back to its original contents.
- Next: patch 0904 (driver writes, opt-in `emmcrw=1`, EXT_CSD read at start for the cache and partition access state). The series applies (tools/test-apply-series.sh, 90 patches).

## 2026-10-27 #14: first iOS boot (root = iOS 16.7.16 on userdata, read-only)
- Image `shim-drg-boot-ios1.img` (SHA-256 5206960200d7…734a292): kernel CI 40465164795 (0903), ADT 9676 B with /product, payload 16,907,472 B
- Boot-args: `debug=0xc serial=3 cpus=4 keepsyms=1 -enable_kprintf_spam -noprogress rd=emmcroot0 ignition_level=1 launchd_unsecure_cache=1 unentitled_ios_sim_launch=1 wdt=-1 wdt_test=no_user_checkin`
- "Booting OKAY"; no reset within 195 s
- **Seen (user photos + 2 videos):** 4/4 Gold CPUs and services as before, then `BSD root: emmcroot0`, and now **HFS+ accepts the volume** (no "unknown Volume Signature").
  It stops on the journal, repeated in a mount loop (mount(5) … mount(9) failed):
  `hfs: Initializing the journal (joffset 0x82000 sz 0x800000)...`, `jnl: b(1, 0): do_jnl_io: strategy err 0x1e`,
  `write_journal_header: error writing the journal header`, `journal_create: failed to write journal header`,
  `hfs_late_journal_init returned (22)`, `hfs_mountfs returned error=22`, `cannot mount root, errno = 19`
- **Diagnosis:** 0x1e = 30 = EROFS from **our read-only driver** (correct behaviour). HFS+ has to write the journal header (8 MiB journal at 0x82000, as mkfs.hfsplus -J made it)
  before mounting a journaled volume, even as a read-only root. → **R6 (eMMC writes) is the next step.** iOS needs it for /private/var right after anyway.

## 2026-10-27 R5: iOS root written to userdata (user approved; the phone had no user data, only the Pixel Experience ROM)
- fastboot before: unlocked yes, slot b, `partition-type:userdata: ext4`, **`partition-size:userdata: 0xC0F7FBE00` = 101,171,167 sectors** (= GPT, = our driver)
- `fastboot -S 512M flash userdata F:\Nokia-HackiOs\ios-root\ios16-root.simg` (SHA-256 0836f4f3…, verified after copying): 24 sparse pieces, `Finished. Total time: 381.348s`, exit 0.
  Every "Writing" step took 0.004–0.005 s (this ABL writes while receiving). Log: `F:\Nokia-HackiOs\logs\r5-flash.log`
- After the flash the ABL stopped answering (`fastboot boot` hung, then "no link" in Download mode); after the user re-entered Download mode / replugged, it worked again
- **Read back from the phone (TWRP from RAM, read-only dd), identical to the image** (`/root/ipsw/ios16-root.img`, SHA-256 2ad0cc2c…):
  - userdata+1024: `48 58 00 05 80 00 21 00 48 2b 4c 78 00 00 00 81` (**"HX", case-sensitive HFS+ v5**; it was ext4's `00 40` before)
  - SHA-256 of the first 64 MiB: `534b9efb…e58e214c` on both; of 64 MiB at 8 GiB: `0d35f0d6…c54d8f49` on both
- Untouched: boot/system/vendor/modem/persist/bootloader. Android's data partition is gone (to get Android back: "Format data" in recovery or `fastboot -w`)

## 2026-10-27 #13: R3b, XNU read-only eMMC driver (rd=emmcroot0), prepared
- Kernel: CI run 40465164795 (drg-port 24d4af6), all green. Checked locally: check-armv80 OK (2,345,981 lines), 0 sweet names,
  driver present (`_drg_emmc_rootdev`, 12 `DRG EMMC:` strings, the `rd=emmcroot0` hook)
- ADT 6992 bytes with `/drg-emmc` (reg 0xc0c4000/0xc0c5000, dma 0x84800000+0x200000). Payload 16,904,784 bytes
- Boot-args: `debug=0xc serial=3 cpus=4 keepsyms=1 -enable_kprintf_spam -noprogress wdt=-1 rd=emmcroot0`
- Image `shim/out-drg/shim-drg-boot-emmcroot.img`, SHA-256 `2153a169…b5b4ec8c`
- Expected: `DRG EMMC: "userdata" is GPT partition 85 of 88 …`, `emmcroot0 ready, read-only`, then an HFS mount failure / panic (userdata holds Android data)
- Booted: "Booting OKAY", no reset within 146 s
- **Seen (user photos): THE XNU eMMC DRIVER WORKS.** Loader screen: `INITRD lo=83400000 hi=8441F250` (inside the 34 MiB window), JUMP 0x10149C488;
  then 4/4 Gold CPUs as before. The `DRG EMMC:` init lines scrolled away, but this line only appears after a successful init:
  **`BSD root: emmcroot0, major 1, minor 0`**
  - then, repeated (mount(18) … mount(25)): `hfs_ValidateHFSPlusVolumeHeader: unknown Volume Signature : 40`, `hfs_mountfs returned error=22`,
    `cannot mount root, errno = 19`: XNU's HFS+ reads userdata's volume header (offset 1024) **through the driver** and gets real, stable data.
    It isn't HFS+, as expected: Android's file system is there. XNU retries the root mount (no panic).
  - **no `DRG EMMC: read … failed` line**: every read in all retries succeeded
- Result: **R3b reached its goal**: XNU reads the eMMC with our own driver (ADMA2, read-only), finds userdata and uses it as the root device.
- **Cross-check (TWRP from RAM, read-only `dd`, same day): VERIFIED.** userdata bytes 1024..: `00 40 30 00 fb f7 c0 00 …`. Read as
  a big-endian 16-bit value, that's **0x0040, exactly the `Volume Signature : 40` XNU read through our driver**. The same block has the ext4 magic
  `53 ef` at 1080 (s_inodes_count 0x00304000), and `blkid`: TYPE="ext4", UUID 0cd5a15b-f710-49ff-9e31-d41731a3e826.
  So the driver reads the right partition at the right offset with the right bytes. Phone restarted into Android afterwards.

## 2026-10-27 #12: R3a eMMC probe v3, ADMA2 reads WORK (read-only)
- Image `shim-drg-boot-emmcprobe3.img`: CMD17 with one 64-bit ADMA2 descriptor (attr 0x23, len 512) into a RAM buffer pre-filled with 0x5A5A5A5A
- **LBA 0: `adma=0`, `w0=00000000 w127=AA550000`, `sig=AA55 type=EE` (protective MBR), R1 0x900 (state 4 = tran)**
- **LBA 1: `w0=20494645` ("EFI "), GPT ok, 0x58 = 88 entries at LBA 2, entry size 0x80, last usable LBA 0x747BFDE**
- **userdata = partition 0x55 = 85 of 88** (Android called it mmcblk0p85), first LBA 0x1400000, last 0x747BFDE (= the disk's last usable LBA),
  **0x607BFDF = 101,171,167 sectors**. Android's /proc/partitions: 50,585,583 KiB = 101,171,166 sectors. That's 1 sector less, because /proc/partitions
  counts whole KiB and the partition has an odd sector count (101,171,167 × 512 B = 50,585,583.5 KiB). **Match.**
- Result: **R3a done.** The XNU driver can use ABL's controller state as it is: CQE off, 64-bit ADMA2, card in tran state, sector addressing, CMD17 works.

## 2026-10-27 #11: R3a eMMC probe v2 (read-only)
- Block register read back **0x00010200 (count 1, size 512): the write took effect**
- Draining the buffer port: **8192 words (the cap), all zero**, BUFFER READ ENABLE never cleared; a real MBR would end in 0xAA55
- **Conclusion: PIO through the buffer data port does not work in the state ABL leaves.** HOSTCTL byte 0x38 = DMA select 11 (64-bit ADMA2) + 8-bit bus:
  ABL runs the controller with ADMA2. Next (probe v3): CMD17 with one 64-bit ADMA2 descriptor into a RAM buffer.

## 2026-10-27 #10: R3a eMMC probe v1 (read-only)
- Image `shim-drg-boot-emmcprobe.img` (no payload; `INITRD lo=83400000 hi=83400061`, `no NOKIAXNU payload`). Back in fastboot after ~98 s (normal end)
- Measured, controller as ABL leaves it: version 0x6B02 (SDHCI spec 3.00, vendor 0x6B), CQE version 0x0510, **CQE cfg = 0 (off)**,
  CAPS 0x742DC8B2 / 0x0000808F (base clock 0xC8 = 200 MHz, ADMA2, 64-bit bus, 1.8 V, embedded slot),
  PRESENT 0x01F800F0, INT_STATUS 0, HOSTCTL 0x00000B38, HOST_CTRL2 word 0x00030000, CLOCK word 0x000F0007, INT_ENABLE 0x07FF003F
- CMD17 LBA 0: **command accepted, R1 = 0x00000900 (state 4 = tran, ready-for-data)**. Failed at step 4: after 128 buffer-port words were read,
  TRANSFER COMPLETE never came. Then PRESENT = 0x01F80AF6 (read transfer active, buffer read enable still set) → more data was waiting than 512 bytes.
- Next (probe v2): read back the block register after writing it, drain the buffer counting words while BUFFER READ ENABLE is set, print the first bytes.

## 2026-10-27 #9: kernel with user LSE/LDAPR emulation (patch 0902)
- Kernel: CI run 40460232907 (drg-port ba39ff8), all steps green. Checked again locally: check-armv80 OK (2,345,252 lines), 0 sweet names,
  all 13 emulation symbols present (`_drg_emulate_user_lse`, `_drg_lse_decode`, `_drg_lse_run`, rmw8/16/32/64, casp32/64, ldar8/16/32/64)
- Payload `payload-0902.bin` (16,903,376 bytes, cpus=4), boot image `shim-drg-boot-0902.img` SHA-256 `d7313dca…2514fcccb`
- Booted: "Booting OKAY", no reset within 130 s
- Note: no user program runs yet (no root), so this boot can only show that the kernel still starts with 0902 built in; the emulation itself is not exercised
- Seen (user report): `DRG CPU: 4/4 CPUs initialized, SGI1 verified`, Skywalk tests PASSED, ending at `Waiting on <dict … Apple_HFS …>`, the same as #7.
- Result: the kernel boots unchanged with 0902 built in. The emulation is still to be exercised by a user program (R2/R5).

## 2026-10-27 #8: R0, where ABL puts the ramdisk (measured)
- Shim change (DRG only, own code): loader holds its screen 15 s before the jump (CNTPCT/CNTFRQ). Payload = #7's (cpus=4).
  Image `shim/out-drg/shim-drg-boot-r0.img`, SHA-256 `37b5d23f…bade64ec8`
- Screen (user photo), con_hex2 shows the low 32 bits:
  - `DTB at=83200000 magic=D00DFEED`
  - **`INITRD lo=83400000 hi=8441E8C0`**: size 0x101E8C0 = 16,902,336 bytes = exactly `payload-cpus4.bin`
  - `PHYS base=(0x1_)00000000 size=7E3C0000`, `VIRT FFFFFE0006000000`, `ENTRY FFFFFE000749B488`
  - `SEGS n=0A end=(0x1_)02510000`, `BOOTARG pa=(0x1_)02514000 top=(0x1_)02518000`, `JUMP 000000010149B488`
- Against this phone's own FDT reserved-memory (device-info/fdt.dts, 11 fixed regions below 4G): **no reserved region below the initrd start**,
  the next one above is `wlan_msa_guard@85600000`. So the ramdisk window is **34.0 MiB from 0x83400000**, with 17.9 MiB free above the current payload.
  (Whether ABL also places a *larger* ramdisk at 0x83400000 is not measured yet.)
- Afterwards XNU booted as in #7: all 4 Gold cores (`cpu=1 mpidr=0x101 came alive; SGI1 OK` visible this time), ending at `Waiting on <dict>…Apple_HFS…`.

## 2026-10-27 #7: XNU with cpus=4 (all Gold cores)
- Same kernel/ADT as #6, boot-args `debug=0xc serial=3 cpus=4 keepsyms=1 -enable_kprintf_spam -noprogress wdt=-1`
- Boot image `shim/out-drg/shim-drg-boot-cpus4.img`, SHA-256 `29d56883…62647e1f615`
- Booted: "Booting OKAY"; no reset within 134 s
- **Seen (user photo): ALL FOUR GOLD CORES RUN XNU.**
  - `arm_cpu_init(): cpu 2 online`, `DRG CPU: cpu=2 entered initCPU mpidr=0x102 EL1`, `cpu=2 mpidr=0x102 came alive; SGI1 OK`
  - `DRG CPU: cpu=3 CPU_ON target=0x103 entry_pa=0x10149d000 context=3`, `cpu=3 PSCI CPU_ON rc=0`, `arm_cpu_init(): cpu 3 online`,
    `cpu=3 entered initCPU mpidr=0x103 EL1`, `cpu=3 mpidr=0x103 came alive; SGI1 OK`
  - (cpu 1 / 0x101 scrolled off the screen; the summary line covers it) **`DRG CPU: 4/4 CPUs initialized, SGI1 verified`**
  - `ncache: 4 CPU(s)`, then the same BSD/Skywalk path as #6 (all self-tests PASSED), ending at
    `Waiting on <dict>…IOMedia…Apple_HFS…</dict>` / `Failed to write boot-picker-bringup-reason to NVRAM.`
- Result: **plan step 6 done.** SMP on the Gold cluster via PSCI CPU_ON with IPIs (SGI 1) between cores.

## 2026-10-27 #6: XNU with GIC ARE_NS-first fix, prepared
- Kernel: CI run 40454469114 (drg-port 413a680), first fully green run incl. the DRG check. Checked again locally: check-armv80 OK
  (2,344,324 lines, 8 more than before = the added ARE_NS code), 0 sweet/xiaomi/redmi/sm7150, xnu-8796.141.3
- Payload NOKIAXNU 16.9 MB, same boot-args as #5. Boot image `shim/out-drg/shim-drg-boot.img` SHA-256 `983e5b04…1dd372c1`
- Booted: "Sending 'boot.img' (30812 KB) OKAY", "Booting OKAY"; no reset within 133 s
- **Seen (user photos + video): XNU REACHES "WAITING FOR ROOT DEVICE"** (porting guide step 3 done). After the #5 lines:
  - `DRG CPU: cpu=0 mpidr=0x100 came alive; SGI1 OK`: **timer and SGI interrupts work in XNU** (the 0901 fix)
  - BSD copyright banner, MAC Framework, 2537 buffer headers, `DRG CPU: 1/1 CPUs initialized, SGI1 verified`
  - DRG AMFI and Sandbox policies registered, `DRG HFS: hfs-627.100.6 registered`, ncache, `binit: done [64 MB total pool size]`
  - netagent, dlil threads, `SK[0]: skmem_region_init`, **Skywalk self-tests all PASSED** (sk_copy*, sk_zero*, memcmp mask)
  - `bsd_autoconf: calling kminit`, ifnet_attach lo0 / gif0 / stf0
  - **`Waiting on <dict ID="0"><key>IOProviderClass</key><string>IOMedia</string><key>Content</key><string>Apple_HFS</string></dict>`**
  - `Failed to write boot-picker-bringup-reason to NVRAM.` (expected: no NVRAM)
  - The kernel stays there waiting for a root volume (none given: no rd=, no storage driver)
- Result: XNU boots on Gold 0x100 through BSD init to root mounting. Next: cpus=4, then a root (RAM disk or an eMMC driver).

## 2026-10-27 #5: first XNU boot (plan step 5), prepared, not booted yet
- Kernel: CI run 40452293236 `kernel.development.drg` (source = drg-port d914334). check-armv80 OK (0 beyond ARMv8.0 in 2,344,316 lines),
  0 sweet/xiaomi/redmi/sm7150 strings, Nokia names present
- ADT `shim/out-drg/drg.adt` (6720 bytes, no /product). Payload `shim/out-drg/payload.bin` NOKIAXNU, 16.9 MB,
  virt_base 0xfffffe0006000000 → phys 0x100000000, entry 0xfffffe000749b488, kernel_end ≈ phys 0x102510000
- Boot-args: `debug=0xc serial=3 cpus=1 keepsyms=1 -enable_kprintf_spam -noprogress wdt=-1`
- Shim drg-port 2a9bb10: Silver→Gold handoff, then `loader_boot()` on Gold 0x100
- Boot image `shim/out-drg/shim-drg-boot.img`, 31.5 MB, SHA-256 `de1591d4…1bef27db6b`
- Booted 2026-10-27: max-download-size 0x20000000; "Sending 'boot.img' (30812 KB) OKAY", "Booting OKAY"
- **No reset within 133 s** (neither fastboot nor Android came back). Every shim failure path (`LOADER` error, panic screen) resets after ~40–60 s,
  so control most likely passed to XNU (running, or hung after the jump)
- **Seen (user photo + video): XNU RUNS ON THE NOKIA.** Its framebuffer console shows (fbcon wraps; the newest line sits above the blank gap):
  - zone_init / kmem ranges, Mach scheduler (clutch), IPC, firehose/os_log, `iBoot version: drg-shim`
  - DRG PRNG (HMAC-SHA256), libpthread-514.100.2, AMFI built-in, vnguard, `DRG: trust caches unavailable`
  - `DRG: starting device-tree platform expert` / `platform expert registered` (matched `nokia,drg`)
  - DRG AKS, WDT, SURF (IOCoreSurfaceRoot), HID buttons + touch registered, BATTERY static fallback
  - `DRG FB: AppleCLCD 1080x2280 stride 4320 at 0x9d400000, default surface 1, presented as 1125x2436`
  - `DRG CPU: requested=1 selected=1 (limit=4)`, `cpu_start() cpu: 0`
  - **last line: `DRG CPU: cpu=0 entered initCPU mpidr=0x100 EL1 IRQs=1`, then it hangs** (no panic, no reset)
- Diagnosis: `pe_init_fiq()` enabled timer PPI 19 / SGI 1 in GICR_ISENABLER0 *before* setting GICD_CTLR.ARE_NS. The Nokia ABL leaves
  GICD_CTLR = 0 (boot #3), and with affinity routing off those writes are ignored, so the timer never fires and the first IOSleep never returns.
  Fix: `xnu/patches-drg/0901-drg-gic-are-before-gicr.patch` (drg-port 413a680), CI run 40454469114.

## 2026-10-26 #4: Silver→Gold handoff (XNU plan step 0)
- Source: `drg-port` (uncommitted when booted). `drg_main()`: CPU_ON(0x100, secondary_entry, 4). `secondary_main(4)` with `handoff_req` set runs `drg_gold_main()`.
  Silver waits for `gold_alive`, sets `silver_done`, then PSCI CPU_OFF. Gold waits for that plus 100 ms, then prints its ID registers.
- Image `shim/out-drg/shim-drg-boot.img`, SHA-256 `a1b35cd7…df3b16d3`. Back in fastboot after ~67 s: the success path (Gold's 20 s + 40 s)
- Screen (user photos):
  - `CPU_ON ret=0 mpidr=100`. `HANDOFF Gold alive; Silver CPU_OFF`
  - **Gold: EL1, MPIDR 0x80000100, MIDR 51AF8002, tg16=1**
  - **`CPU0 aff_info=1`: PSCI reports Silver CPU0 OFF**, so the handoff is clean
  - **MMFR1 = 0, MMFR2 = 0, ISAR1 = 0.** PFR0 = 0x1002222, the same as Silver.
    Decoded: **PAN 0, VHE 0, HAFDBS 0, LOR 0, UAO 0, CnP 0, DPB 0, LRCPC 0, RAS 0**, GIC sysreg 1
  - Cosmetic: the CPU0 line prints a stray `00000000` after "(1=off)" (con_hex2 with a non-NULL second label)
- Result: **step 0 done.** The Gold core can take over the boot. Kryo 260 Gold is plain ARMv8.0, so the kernel must not use PAN, UAO, `DC CVAP`, LRCPC,
  hardware access-flag/dirty-bit management, or LSE atomics. Overlay patch D002 (drop `__ARM_PAN_AVAILABLE__`) is required.

## 2026-10-26 #3: shim SMP + GIC (milestone 3)
- Source: `drg-port`. `test_smp_drg()` (CPU_ON for MPIDR 0x1–0x3 and 0x100–0x103; each core records MIDR/MMFR0/ISAR0), then ios-sweet's `test_gic()` with GICR_BASE 0x17b00000
- Image `shim/out-drg/shim-drg-boot.img`, SHA-256 `f9659b66…0f2d3b00`
- Back in fastboot after ~69 s (tests + 20 s + 40 s): the run completed
- Screen (user photos):
  - **All 7 secondaries started.** CPU0–3: MIDR `51AF8014` (Silver 0x801), MMFR0 `00001122`. CPU4–7: MIDR `51AF8002` (Gold 0x800, r10p2), MMFR0 `00101122`
  - **GOLD tg16=1 (16 KB pages supported), SILVER tg16=0 (not supported).** Atomics = 0 on both: **no LSE atomics anywhere (ARMv8.0)**
  - `GICR1 grp=0 ok=1`: CPU1 found its redistributor. Its IGROUPR0 write read back 0, but that ran before the boot core set GICD.ARE_NS, so it isn't a fault.
  - `GICD was=0 now=12`: ARE_NS + EnableGrp1A set (bit 0 is not writable from non-secure, as expected)
  - `GICR base=17B00000 waker=0`: the boot core's redistributor was found and is awake
  - `ENABLE now=000C0002`: INTIDs 1, 18, 19 enabled
  - `ICC ctlr=440 grpen1=1`
  - **VTIMER: irqs=0x1E (30 in ~300 ms at 10 ms = exactly as expected), other=0, hppi=0x13: virtual timer = INTID 19 confirmed**
  - **SGI1: irqs=0xA (10 of 10 delivered), other=0**
- Result: **milestone 3 reached.** SMP via PSCI, GICv3 distributor and redistributors, the arch timer interrupt and SGIs all work at EL1.

## 2026-10-26 #2: ios-sweet shim, DRG build (milestone 2)
- Source: `ios-sweet` branch `drg-port`. `shim/board.h` (BOARD_DRG constants), `drg_main()` in `shim/shim.c`, `text_offset 0x80000` in `start.S`
- Built in WSL: `bash shim/build-drg.sh /mnt/f/Nokia-HackiOs/backup/boot_b.img` gives `shim/out-drg/shim-drg-boot.img`, SHA-256 `a925bcdc…32e805fb`
  (header v0, Image.gz plus the 43 stock DTBs, empty cpio ramdisk)
- Code: WDT0_EN=0, console clear, print EL/MPIDR/MIDR/MMFR0/PFR0/ISAR0/CNTFRQ/image/DTB/WDT, PSCI and SMCCC version, PSCI_FEATURES(CPU_ON, SYSTEM_RESET2),
  wait 20 s, then `reset(40)`: IMEM restart_reason 0x146bf65c = 0x77665500, PSCI SYSTEM_RESET, PS_HOLD 0x10ac000
- `fastboot boot`: sent OK, "Booting OKAY"
- **Observed on the PC: the phone came back in fastboot by itself about 62 s later.** That's the shim's 20 s + 40 s plus reboot time.
  So the code ran to the end: the counter/delay works, nothing faulted (a fault would also reset, but only after the 40 s panic screen, at a different time),
  and the restart-reason reset to the bootloader works on DRG.
- Seen on screen (rerun, user photo): the full console, yellow and white on blue, all lines readable:
  - `EL cur=1 cpu=80000000`: entered at EL1 on MPIDR 0x0, the first **Silver (small, A53-class)** core
  - `MIDR 51AF8014`: Qualcomm (0x51), part 0x801 Kryo 260 Silver, r10p4
  - `MMFR0 1122`: PARange 40-bit, 16-bit ASIDs. **TGran16 = 0: this core can't use 16 KB pages.** (TGran4 = 0 and TGran64 = 0 mean "supported" for those fields.)
    The GRANULE line prints the raw fields, so `tg4=0` there means 4 KB pages ARE supported.
  - `PFR0 1002222`: EL0–EL3 can run AArch64 and AArch32. GIC field = 1, so the GICv3 system-register interface is available.
  - `ISAR0 11120`: AES+PMULL, SHA1, SHA2, CRC32. **Atomic field = 0: no LSE atomics (ARMv8.0).**
  - `CNTFRQ 0124F800` = 19.2 MHz
  - `IMAGE at=80081910`: ABL loaded the image at 0x80080000 (0x80000000 + text_offset)
  - `DTB at=83200000 magic=D00DFEED`
  - `WDT en=0`: EL1 may stop the watchdog
  - `PSCI ver=00010000` (1.0). `smccc=FFFFFFFF`: SMCCC_VERSION isn't supported, so this is SMCCC 1.0.
  - `CPU_ON feat=0`: supported. `SYSRST2 feat=FFFFFFFF`: not supported (use SYSTEM_RESET + IMEM reason, as now).
- Result: **milestone 2 reached.** The text console works, and so do the timer, PSCI and the self-reset to fastboot.

## 2026-10-26 #1: fbtest (milestone 1)
- Image: `drg/out/fbtest-boot.img`, SHA-256 `8aa7d76e…60055401`, built with `python -I drg/mkfbtest.py backup/boot_b.img drg/out/fbtest-boot.img`
- Layout: boot header v0, Image.gz (text_offset 0x80000, flags 0xa) + the 43 DTBs from stock `boot_b`, empty gzip cpio ramdisk
- Code: mask interrupts, paint 0x9d400000 in three a8r8g8b8 bands (red/green/blue, 1080x2280x4 bytes), `dsb sy`, write 0 to WDT0_EN (0x17817008), park in `wfe`
- `fastboot boot`: sent OK, "Booting OKAY" (so ABL accepted the image)
- Seen on screen (user report): three clean bands, red on top, green in the middle, blue at the bottom. No reset was reported.
- Result: **milestone 1 reached.** The splash buffer at 0x9d400000 is scanned out live, and the format is 4 bytes per pixel with a8r8g8b8/x8r8g8b8 channel order.
  Clean horizontal bands also mean the line stride is consistent with 1080*4 bytes. An exact stride check (for example a 1-pixel diagonal) is still to do.
