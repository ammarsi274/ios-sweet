# CORE PLAN: iOS 27 on the Nokia 6.1 Plus (DRG)

The master plan for the whole port. Keep this file in the project folder and update it at every milestone.
Last update: 2026-11-30 (milestone 4: iOS 27 root r1 + boot image built and verified offline; first boot needs the user's go-ahead).

```
 Goal:  iOS 27 (iPhone 11 userland, build 24B156) running smoothly on the Nokia 6.1 Plus:
        all 8 CPU cores, GPU-drawn UI (Adreno 512), touch, display, charging, then radios/audio/camera.
 Fallback: iOS 26.5 (same CPU work; only the kernel-source gap disappears).
```

## 0. How every step is reported (required)

Every milestone, and the result of every prompt that does real work, is shown **visually**, so it is clear what
was achieved and what is next. Each report has:

1. **A status board**: the milestone map below with the changed item highlighted (done / in progress / blocked).
2. **A picture of the result**: chart, diagram, before/after table, or the screen thumbnail from the phone log.
3. **Numbers, measured**: counts, timings, sizes, with the source (log, tool, file). No guesses presented as facts.
4. **What is next**: the next step, and what it needs from the user (approval, a button press, a boot).

In the chat this is an inline visual (chart/diagram widget); for a milestone it is also written into this file.

## 1. Status board

| # | Milestone | Status | Result / proof |
|---|---|---|---|
| F | Feasibility of iOS 27 | **done** 2026-11-29 | GL path still in CoreAnimation; 35.4 M v8.0-illegal instructions; 10 new syscalls |
| 1 | Pointer-authentication rewrite of the shared cache | **done** (offline) | 34,253,401 words rewritten; census 0; 0 words changed outside code |
| 1b | Code-signature page hashes of the rewritten cache | **done** 2026-11-29 | parser proven on the original (448,721 hashes, 0 mismatched); 227,536 rewritten in the copy, 0 mismatched after; Apple's CMS no longer matches -> kernel (3) accepts the cache by its page hashes |
| 2 | Newer atomics (LSE, 1.09 M sites) and rare classes | **hot tier done** 2026-11-29 | stubs proven on the phone (300,000 cases 0 fail; 8-thread counters exact); 5,932 hot sites patched into 6 islands, 0 out of range; 988 hot casp/min/max + all cold sites -> kernel emulation. 2026-11-30: islands merged INTO the cache (each extends its host sub-file's r-x mapping, signature regrown; 448,744 page hashes, 0 mismatched) -> dyld maps them, no kernel code; 21 of 22 ldraa -> ldr/ldur |
| 3 | Kernel: DRG series from xnu-8796 to xnu-12377 + iOS 27 deltas | **built** 2026-11-30 (boot = milestone 4) | `xnu/patches-12377`: 104 patches (88 unchanged, 14 ported, 3 new, 3 dropped as upstream); 0924 = arm64e exec, unsigned auth rebases, 256 B red zone, iOS 27 syscalls -> ENOSYS+log, LSE trap counters; CI 46380903928: kernel.development.drg 22,075,800 B, arm64 (not arm64e), ARMv8.0 check passed, sha256 709bf76a... (5 CI runs: 6 compile errors, 1 missing closed source, 2 undefined symbols, 30 exports) |
| 4 | Root image for iOS 27 (patched cache, our libraries) | **root r1 + boot image built and verified offline** 2026-11-30; boot pending ("Yes, flash and boot") | OS image decrypted (9.27 GB, every MAC/SHA-256 OK); 3,796 Mach-Os outside the cache rewritten + re-signed (11,355,131 PAC words, 16,816 ldapr -> ldar); read back from the image: 0 to change, 475,415 page hashes 0 wrong; cache in image = patched copy (164/164 byte-identical); 32 GiB HFS+ r1, fsck OK (usual volume-header note); boot image shim-drg-boot-ios27-1.img (iPhone 11 ADT, payload trimmed below the eMMC DMA window); Apple's launchd.plist kept (launchd.plist.sig) |
| 5 | Display + touch + charging on iOS 27 | planned | lock screen visible (screen thumbnail in log) |
| 6 | GPU drawing (Adreno, CoreAnimation GL path) | planned | lock/home screen drawn by the GPU |
| 7 | All 8 CPU cores (4 Gold A73 + 4 Silver A53) | planned (research) | 8 cores online in the scheduler |
| 8 | Smoothness | planned | 60 Hz UI, measured frame times |
| 9 | Bluetooth, audio | planned | firmware load + playback proven in TWRP already |
| 10 | Wi-Fi, camera, sensors, cellular | planned | see section 6 |

## 2. Map

```mermaid
flowchart LR
  F[Feasibility done] --> M1[1 PAC rewrite done]
  M1 --> M1b[1b code signature done]
  M1b --> M2[2 atomics hot tier done]
  M2 --> M4[4 iOS 27 root]
  K[3 kernel xnu-12377 built] --> M4
  M4 --> M5[5 display touch charging]
  M5 --> M6[6 GPU drawing]
  M6 --> M8[8 smooth 60 Hz]
  K --> M7[7 all 8 cores]
  M7 --> M8
  M5 --> M9[9 BT audio]
  M9 --> M10[10 Wi-Fi camera sensors cellular]
```

## 3. Facts the plan rests on (measured)

- **iOS 27 devices**: iPhone 11 / SE 2nd gen and newer (A13+) -> all userland is arm64e (ARMv8.3+ PAC, v8.1 LSE).
  Image: `ios27/iPhone12,1_27.2.1_24B156_Restore.ipsw` (from updates.cdn-apple.com).
- **Decryption**: system images are AEA1 profile 1; key from Apple's key server; our decryptor
  (`ios-sweet/tools/ios27/aea_*.py`) verifies every segment (MAC + SHA-256).
- **Kernel**: iOS 27 = xnu-13432.42.3 (T8030, arm64e). Newest public source: xnu-12377.121.6 (in WSL
  `/root/xnu12377`). System calls: 10 numbers new in iOS 27 (148, 149, 214, 246, 247, 249, 352, 372, 558, 559).
- **Graphics**: iOS 27's cache still has CoreAnimation's OpenGL ES path (texImageIOSurface, attachImage,
  create_surface_from_iosurface, CA::OGL::GLES), so the iOS 16 GPU work (libdrgeagl on Nokia's Adreno driver) carries over.
- **CPU**: 931 M code words; 35.4 M not executable on ARMv8.0 (PAC 33.0 M, LSE 1.09 M, FP16 25.6 k, others ~4 k).
  iOS 16 had 2,308. Details: `drg/IOS27-FEASIBILITY.md`.
- **Hardware** (Nokia 6.1 Plus, SDM636): 4x Cortex-A73 (Gold, up to 1.8 GHz measured) + 4x Cortex-A53 (Silver),
  Adreno 512, 4 GB RAM, 1080x2280 LCD, Goodix GT915L touch, eMMC.

## 4. CPU: recode for the Nokia processor, all 8 cores

- **Today (iOS 16 port)**: only the 4 Gold cores run XNU. Measured: Silver cores never execute after CPU_ON, and
  the Cortex-A53 has no 16 KB translation granule; XNU on arm64 uses 16 KB pages.
- **Plan**: run the kernel with **4 KB pages**, which both A73 and A53 support, so one set of page tables works on all
  8 cores. XNU still carries arm64 4 KB-page support (older SoCs, Rosetta pmap attributes). Steps:
  1. Research in xnu-12377: pmap with a 4 KB `pt_attr` as the kernel's native page size; what assumes 16 KB.
  2. iOS 27 userland is 16 KB-aligned (works on 4 KB pages); check what reads `vm_page_size` / assumes 16 KB.
  3. Bring up Silver cores (PSCI CPU_ON with the right entry, per-cluster setup), then asymmetric scheduling
     (Gold = performance, Silver = efficiency, as Apple's P/E clusters).
- **Instruction work** (milestones 1-2): ARMv8.0 has no PAC/LSE/FP16 arithmetic/dot product; rewrite in the cache,
  emulate the rare rest in the kernel (patch 0902 already emulates LSE).

## 5. GPU and smoothness

- Draw with Nokia's Adreno driver through CoreAnimation's GL path (libdrgeagl), as proven on iOS 16:
  - fixed on iOS 16: gralloc Lock, rectangle textures, IOSurface rows 256-byte aligned (patch 0923: the Adreno
    renders nothing into a 1136 px pitch);
  - next: IOSurface **WrapClientImage/WrapClientMemory** (sel 6/7) so client content (SpringBoard) can be drawn.
- Smoothness targets: 60 Hz panel, frame time < 16.7 ms, no CPU per-frame copies where the display can scan the
  GPU buffer directly, CPU at full Gold clock, idle redraw (24/s seen on iOS 16) explained and removed.
- Screen thumbnail in drgeagl.log (text art of the presented frame) so results are visible from logs.

## 6. Hardware features

| Feature | State (from iOS 16 work) | iOS 27 plan |
|---|---|---|
| Display, touch, buttons, battery, charger screen | working (touch multi-finger fix in 0922) | port drivers to xnu-12377 |
| Bluetooth (WCN3990) | firmware download PASS in TWRP via Linux UART | fix shim UART RX, then an HCI transport for bluetoothd |
| Audio (TAS2557, ADSP) | ADSP + sound card + speaker route ran in TWRP | ADSP boot + APR in our kernel, IOAudio driver |
| Wi-Fi (via modem) | modem runs with Nokia's rmt_storage/tftp_server/pd-mapper in TWRP | needs WLAN host protocol; large |
| Camera | sensors decoded: S5K3P9SX x2 (0x10), S5K5E9 (0x2d), DT power/clock data | sensor bring-up, simple capture first |
| Cellular, GPS, sensors | modem authenticated (#56) | after Wi-Fi |
| Apple ID, Touch/Face ID, Metal | not possible (Apple-only hardware/services) | none |

## 7. Rules (from the user, standing)

- Facts and measurements only; no guesses presented as facts.
- Limited CI builds and boots; no diagnostic-only boots: a boot carries a fix already proven in TWRP or offline.
  CI: wait up to 30 min for a runner, re-run when GitHub drops the job.
- Confirm flashes ("Yes, flash and boot"), downloads (name, source, size), destructive steps.
- Nothing of the project on C:; Apple artifacts, device dumps and serial numbers out of git.
- Keep bootloaders, recovery, modem, persist and all backups (`backup/`) intact.
- Nokia- or Apple-specific parts allowed; otherwise our own code; no untrusted downloads; no custom-ROM parts.
- Update this file, `drg/BOOTLOG.md` and the reference docs after each milestone.

## 8. Where things are

- Repository (GitHub `ammarsi274/ios-sweet`, branch `drg-port`): shim, kernel patches (`xnu/patches-drg`),
  drivers (`xnu/drg-src`), GPU library (`gpu/drgles`), tools (`tools/`, `tools/ios27/`), and the iOS 16 reference
  docs (`docs/drg-reference/`: boot log, GPU research, plans).
- Project folder `F:\Nokia-HackiOs`: `CORE-PLAN.md` (this), `drg/` (boot log, feasibility, gaps report),
  `ios27/` (IPSW, key), `backup/`, `twrp/`, `logs/`, `research/` (Nokia vendor files, Bluetooth firmware).
- WSL: `/root/dsc27` (iOS 27 cache), `/root/dsc27p` (PAC-rewritten copy), `/root/ios27` (decrypted cryptex,
  kernel, tools), `/root/xnu12377` (kernel source), `/root/drgxnu` (iOS 16 patch trees), `/root/vendor-drg`.
