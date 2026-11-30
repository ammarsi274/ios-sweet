# DRG efficiency plan: iOS 16 on the Nokia 6.1 Plus, lean and fast

Written 2026-10-27 during boot #17, from boot #16's logs and measurements on this PC.
Rule for every step: **measure on the phone first, change one thing, measure again.** Nokia numbers only.

## Where the time goes today (what is known, what is not)

| Area | Known (measured) | Not known yet |
|---|---|---|
| Boot | ~25 min to the lock screen (boot #16); first-boot setup repeats after the r7 flash | how much of it is CPU, storage or waiting |
| CPU | Only the 4 Gold cores run (16 KB pages; the Silver cores can't). analyticsd: 3.2 s user vs 146.9 s **system** in 120 s. logd_helper: 0.14 s vs 90 s | what the system time is. Gold core clock speed (ABL's leftover setting) |
| Emulated atomics | Shared cache code (`__text` only): **991 LSE/LDAPR sites in 21 libraries**. 70% in libdispatch: 325 in `$VARIANT$armv81` functions + 339 elsewhere. platform 69+12, pthread 68+18, malloc 14+6, ActionKit 74. The kernel only sets commpage `kHasFeatLSE` when ID_AA64ISAR0 says so, and the Kryo 260 says no | how many of the 991 actually execute (the armv81 variants should not be picked), so whether traps cause the system time at all |
| Memory | Linux on this phone: `acd00000-17e4bffff : System RAM`, one contiguous **3.12 GiB**. XNU gets only `0x100000000-0x17e4c0000` = **1.97 GiB** | — |
| Storage | Own driver: one 512-byte sector per command (CMD17/CMD24), busy-wait polling, copied through a 2 MiB bounce buffer | MB/s |
| Display | No usable GPU for iOS (Metal needs Apple's GPU; the Adreno 509 has no Metal driver), so CoreAnimation draws on the CPU. AppleCLCD stand-in copies the frame into the panel (0x9d400000) at vsync ticks with the CPU | ms per frame |
| Logging | Every AKS/AMFI call and every exec is printed and drawn on screen by the kernel (`-enable_kprintf_spam`, text console over the GUI) | its CPU cost |
| Services | Respawn loops fixed in r7 (bluetoothd, fairplayd.H2: 250 starts each) | per-process CPU of the ~500 other jobs |

## Phase 0: measure (kernel instrumentation, no behaviour change)
1. **Per-PC trap counter** in the LSE/LDAPR emulator (0902): count per user PC and process; every 60 s print the top 10 as `DRG LSE: pid name pc count`. This settles whether the atomics cause the CPU burn.
2. **Per-process CPU table**: every 60 s, the top 10 processes by user and system time since the last report.
3. **Gold clock**: count PMU cycles (PMCCNTR_EL0) over a fixed number of CNTVCT ticks on each Gold core. Gives the real MHz ABL left them at.
4. **eMMC**: bytes and time per read/write in the driver (MB/s and IOPS), printed every 60 s.
5. **Frame cost**: time of each panel copy and frames shown per second.
Output goes to the console and to the persistent log, so it can be read from a TWRP copy (like boot #16) without photos.

## Phase 1: quick wins, low risk
- **Quiet logging**: drop `-enable_kprintf_spam`. Log each AKS/AMFI selector once per process instead of every call. Stop drawing the text console once the GUI is up (`drgfb_noconsole=1`; panics still draw).
- **Services**: switch off only jobs Phase 0 shows burning CPU for hardware or features the Nokia lacks (candidates to measure: analyticsd, diagnostics/telemetry, Siri and ML daemons, photo/media analysis, Spotlight indexing), with `tools/drg-root-jobs.py` and the measured reason next to each one.
- **UI work**: iOS's own Reduce Transparency and Reduce Motion settings. They remove the blur and animation passes CoreAnimation does on the CPU.

### Measured removals so far (tools/drg-root-jobs.py)
| What | Evidence | Image |
|---|---|---|
| bluetoothd, fairplayd.H2 jobs | 254 / 252 starts in boot #16, exit(0) | r7 |
| nanotimekitcompaniond job | 89 starts in boot #17, exit(0) | r8 |
| AegirPoster extension | 84 crashes in boot #17, needs a Metal device | r8 |
| Kona/MacinTalk/SiriTTS voices | 59 crashes in boot #17, sandbox container error 2 (kernel gap below) | r8 |
| Reduce Motion + Reduce Transparency on | fewer CPU-drawn passes | r8 |

### Kernel gap found in boot #17 (correctness, not speed)
Our Sandbox policy stand-in answers "not found" (ENOENT) when a process asks for its sandbox container path. PlugInKit
aborts such extensions ("plugin has invalid sandbox or container: error 2"); third-party apps will hit the same.
Fix: implement the container-path operation from what containermanagerd assigns, before any App Store app is tried.

## Phase 2: all the RAM (+1.3 GB)
Give XNU `0xacd00000-0x17e4c0000` (3.12 GiB, Linux's own System RAM range) instead of 1.97 GiB. Everything the shim, ramdisk, eMMC DMA and splash buffer use stays below 0xacd00000. Fewer jetsam kills and a larger file cache, which also helps the slow storage. Change: shim loader memory map + ADT. Check: XNU's memory size line, and no faults in the first 0xacd00000-0x100000000 range.

## Phase 3: CPU clock
If Phase 0 shows the Gold cores below their top speed: own clock driver for the Gold cluster, values from this phone's device tree (CPU clock controller node and its frequency table), capped by the phone's own thermal zones (tsens sensors in the DT). Check: measured MHz, and temperature staying inside the DT's limits.

## Phase 4: atomics (only if Phase 0 shows traps)
- **4a Fast trap path**: handle LSE/LDAPR in the EL0 synchronous exception vector, before the full exception frame and C dispatch. Expected: several times cheaper per instruction.
- **4b Remove the hot sites**: for the few functions Phase 0 names (likely libdispatch/libplatform/pthread), make sure the ARMv8.0 variant is selected; if a function has no such variant, rewrite only that function's atomics to LDXR/STXR in the root image's shared cache. Checks: same results (tools/test-drg-lse), trap counter near zero.

## Phase 5: storage
- Multi-block transfers: CMD18/CMD25 with an ADMA2 descriptor table that points straight at the buffer's physical pages (no bounce copy, no 512-byte loop).
- Interrupt completion (SPI 110 from the DT) instead of busy-waiting, so the CPU sleeps during I/O.
- Keep ABL's HS400 bus settings (already measured: 8-bit bus).
- Later, if needed: the command queue engine (0xc0c5000). Check: MB/s from Phase 0 before and after; the R6 write test pattern for correctness.

## Phase 6: rendering
- **6a Copy less**: copy only the changed rectangles each swap carries, with NEON stores, into a write-combined panel mapping.
- **6b Zero copy**: let the display controller (MDSS, set up by ABL for the splash screen) scan out iOS's surface directly and scale 1125x2436 to 1080x2280 in hardware. First read ABL's MDSS pipe registers in the shim (base address, size, scaler), then flip the pipe's base address on each swap. Removes the 10 MB CPU copy per frame.
- Check: frame time and fps from Phase 0, and SpringBoard scrolling.

## Phase 7: release build
Once stable: DEVELOPMENT kernel → RELEASE config (no debug checks, less logging), with the DRG patches unchanged.

## Not possible on this hardware (honest limits)
- **GPU/Metal**: Apple's Metal stack only drives Apple GPUs. Rendering stays on the CPU; Phases 1, 6 and 7 make it as cheap as possible.
- **Silver cores**: they can't use 16 KB pages, and iOS 16 needs a 16 KB-page kernel on arm64. They stay off (PSCI CPU_OFF), which also saves power.

## Order and success measures
Phase 0 → 1 → 2 → (3, 4, 5 as Phase 0 dictates) → 6 → 7.
Track after each: time to lock screen, idle CPU %, top system-time process, eMMC MB/s, frame time.
