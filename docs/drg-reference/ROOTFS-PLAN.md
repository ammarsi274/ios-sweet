# Root filesystem plan — Nokia 6.1 Plus (DRG)

**Where we are (boot #7, 2026-10-27):** XNU runs on the four Gold cores (16K pages, ARMv8.0-clean kernel) and stops at
`Waiting on <dict>…IOMedia…Apple_HFS…</dict>`: it wants an HFS+ volume with an iOS system on it.
**Goal of this stage:** `launchd` from the iPhone X userland starts (Apple logo), then backboardd/SpringBoard (lock screen).

## The facts that decide it

| Fact | Value on DRG | Consequence |
|---|---|---|
| RAM XNU manages | **1.97 GiB** (upper bank `0x1_00000000`; the low bank is full of Qualcomm carve-outs) | The full iOS root can't live in RAM. The shared cache alone is ~2.5 GiB (3.1 with `.symbols`). |
| Storage | **eMMC 64 GB**, Hynix HCG8a4, `sdhci-msm-v5` at `0xc0c4000`, HS400 | ios-sweet and ios-topaz both have **UFS** drivers only. An eMMC driver is new work. |
| userdata | `mmcblk0p85`, **48.2 GiB** | Room for the 16 GB HFS+ root ios-sweet uses |
| microSD | slot exists (2nd SDHCI at `0xc084000`); **no card detected** in TWRP | An option that keeps Android, but the SD controller starts cold (clocks, card power), so it's more work than the eMMC ABL already brought up |
| CPU | Kryo 260 = ARMv8.0: no LSE, no `ldapr` | The **iPhone X userland contains LSE and `ldapr`** (ios-topaz found the same). The kernel must emulate them, or the first atomic op in a user program crashes it. |
| Ramdisk path | ABL (boot header v0) puts the ramdisk at **0x83400000** (measured, boot #8). The next reserved region in this phone's FDT is `wlan_msa_guard@85600000` | **34.0 MiB window**; today's 16.9 MB payload leaves 17.9 MiB. Enough for a small test RAM disk. Not tested: whether a larger ramdisk still lands at 0x83400000. |

## RAM disk first, or eMMC first?

| | RAM disk | eMMC driver |
|---|---|---|
| Can it hold real iOS? | **No.** 1.97 GiB RAM < ~2.5 GiB shared cache + root | **Yes.** It's where the real root goes. |
| What it proves | exec, EL0, syscalls, devfs, console, **user LSE emulation**: all without touching the flash | storage reads/writes, the root mount, then real launchd |
| Work | small: ios-sweet already has mockfs (0021–0024), `mkpayload --ramdisk`, `rd=md0`, and a static PID 1 (`sweet-init.S` + `mkinit.py`) | large: a new XNU block driver for sdhci-msm-v5 (sweet_ufs.c is the model) |
| Risk to the phone | none (RAM only) | writes to flash. Strict bounds: only inside the chosen partition, read-only first. |

**Recommendation: both, in that order.** A tiny RAM disk is a cheap, risk-free proof that user space and the LSE emulation work.
That way, when the real root is mounted later, a crash can't be blamed on those basics. Then the eMMC driver, which the real iOS needs anyway.

## Phases

### R0 — Measure where ABL puts the ramdisk ✅ (boot #8)
`INITRD lo=0x83400000 hi=0x8441E8C0` (exactly the payload size). The window up to `wlan_msa_guard@85600000` (this phone's FDT) is 34.0 MiB.

### R1 — User-space LSE/LDAPR emulation (kernel patch, CI build) — built and boots (boot #9), not yet exercised
Status 2026-10-27: own code in `xnu/drg-src/osfmk/arm64/drg_lse_emul.{c,h,s}`, `patches-drg/0902` (drg-port ba39ff8), CI run 40460232907 green.
The kernel boots to "waiting for root device" with it built in. The first user program (R2) will exercise it; watch for `DRG LSE: emulated …` lines.

**Own code** (the rule for this port: Nokia-specific, Apple's source, or written here, never copied from other ports).
Design, following the Arm ARM encodings: in XNU's undefined-instruction path for EL0, decode the faulting user instruction.
CAS/CASP/LDADD/LDCLR/LDEOR/LDSET/LD{S,U}{MAX,MIN}/SWP (all sizes and orderings) and LDAPR become an exclusive load/store loop on the
user address with XNU's own copyio fault recovery. Then write the result register(s) and advance the PC. Anything not recognised stays SIGILL.
→ `xnu/patches-drg/0902-drg-emulate-user-lse.patch`. **Kernel code stays LSE-free** (check-armv80 keeps proving that).
Done when: a test program runs every LSE form in user space and its results match the reference.

### R2 — Tiny RAM-disk userland (1–2 boots)
`tools/mkinit.py` + `sweet-init.S` (→ DRG names) as PID 1, plus a small LSE test binary, in a few-MB HFS image.
Boot with `mkpayload --ramdisk … rd=md0`.
Done when: PID 1 prints from user space, and the LSE test passes on the phone (on the screen).

### R3a — Measure the eMMC controller as ABL leaves it (shim probe, own code)
`shim/emmc.c`: read-only. No reset, clock, power or host-control writes. It only clears and enables interrupt status bits, then issues
CMD17 single-block reads, polled, through the buffer port. If the command queue engine is enabled it sends nothing.
It reports: controller version and capabilities, present state, host and clock control, CQE config, the R1 card status (current state),
the MBR signature and type at LBA 0, the GPT header at LBA 1, and the `userdata` entry (first, last, sectors), compared with Android's
measured `mmcblk0p85` (50,585,583 KiB = 101,171,166 sectors). Image: `shim/out-drg/shim-drg-boot-emmcprobe.img` (no payload).

**R3a result (boots #10–#12, commit 8d8a08d):** CQE off; Host Control 1 = 0x38 (64-bit ADMA2, 8-bit bus); PIO doesn't work, while **ADMA2 single-block reads do**.
Protective MBR, GPT at LBA 1 (88 entries at LBA 2), **userdata = partition 85, LBA 0x1400000–0x747BFDE (101,171,167 sectors)**, matching Android.

### R3 — eMMC driver, read-only ✅ (boot #13, 2026-10-27)
`patches-drg/0903` (drg-port 24d4af6): XNU roots on `emmcroot0` (userdata), HFS+ reads its volume header through the driver over and over
with no read errors. It fails to mount only because userdata holds Android's file system (ext4).
**Byte-verified against TWRP:** userdata+1024 = `00 40 30 00 …` in both. The XNU value 0x0040 matches.

Design from the R3a measurements: keep ABL's controller state (no re-init), ADMA2 with 64-bit descriptors, CMD17 first and CMD18 + multi-block later.
Unlike the shim, XNU runs with MMU and caches on: the buffers need physical addresses (from the kernel's own allocator)
and cache maintenance around each DMA (clean the descriptor before, invalidate the data buffer after).
`bsd/dev/drg_emmc.c`, modelled on sweet_ufs.c (the `ufsroot` → `emmcroot` boot-arg, block + char devsw):
- ADT node `drg-emmc` with `reg = <0xc0c4000 0x1000>` (`hc_mem`). `cmdq_mem` at `0xc0c5000` stays unused.
- ABL leaves the card initialised and selected. Probe the current state (present state, host control, bus width, clock). Don't re-init at first.
- Reads: CMD18/CMD17 with ADMA2 64-bit descriptors (DMA above 4 GiB, as ios-sweet's 0034 did for UFS), polled completion, PIO as a fallback.
- Parse the GPT, find `userdata` by name, and expose it as the root device. **Every request is bounds-checked against that partition.**
Done when: XNU reads the GPT and logs the userdata partition. A read-only HFS test image in userdata mounts.

### R4 — Build the iOS root image (laptop, WSL)
- **From Apple:** the iPhone X (**iPhone10,3**) **iOS 16.7.16 (20H392)** IPSW, ~6 GB, from Apple's CDN (`updates.cdn-apple.com`). It's the same firmware
  ios-sweet and ios-topaz run. It's Apple's software, used only on your own phone, and never put in git or shared.
- **Taken from it:** the OS disk image, the SystemOS and AppOS cryptex images (names from `BuildManifest.plist`, D22AP Erase identity), and
  `Firmware/all_flash/DeviceTree.d22ap.im4p`, which gives `/product` for `mkadt.py` (MobileGestalt identity).
- **Tools in WSL:** apfs-fuse (build from sgan81/apfs-fuse), hfsprogs, android-sdk-libsparse-utils (`img2simg`), `ipsw` (for the im4p).
- `mkiosroot.sh … ios16-root.img 16G` → `sweet-root-tweaks.py` (rename for DRG, review each tweak for the Nokia) → `img2simg`.
- Disk: ~6 GB IPSW + 16 GB image + sparse copy. F: has 164 GB free.

### R5 — Root on the phone and first launchd
- **Choose where it lives (your decision):**
  - **userdata (recommended):** 48 GB and already initialised by ABL. **It erases Android's data partition** (the Pixel Experience ROM stays
    installed but resets to first boot). Partition backups are in `F:\Nokia-HackiOs\backup` (they don't include userdata).
  - **microSD card:** keeps Android untouched, but the SD controller needs a cold init (more driver work), and you'd need a card.
- `fastboot -S 512M flash userdata ios16-root.simg`, then boot with `rd=emmcroot0`. Read-only at first, `rw` later.
Done when: launchd starts and the Apple logo appears.

### R6 — Writes and persistent log
eMMC writes (CMD25), the root mounted read/write, and the persistent kernel log ring at the end of userdata (patch 0047 with eMMC instead of UFS).
That ring is how logs get off the phone without filming (read from TWRP).

## Risks
- **1.97 GiB RAM** is below what iOS 16 expects (the iPhone X has 3 GB). The Pixel (2016) port reaches stock apps on 2 GB, so it should work, but memory
  pressure (jetsam) will be tight. Later: also give XNU part of the low bank (needs carve-out-aware memory ranges).
- **iPhone X userland on 16K pages + 4 Gold cores** is exactly what ios-topaz runs, so this is a known-good combination.
- **eMMC writes are the only step that can damage data.** Read-only until the driver is proven, strict partition bounds, and never the boot or modem partitions.

## Reference
ios-topaz (Redmi Note 12 4G, Kryo 260 Gold, iPhone X 16.7.16 userland), README read 2026-10-27: https://github.com/MakrSas/ios-topaz
