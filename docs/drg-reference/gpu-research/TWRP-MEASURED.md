# Adreno on the Nokia 6.1 Plus: measured under TWRP (2026-10-29)

Method: TWRP 3.7.0_9 for DRG booted from RAM (`fastboot boot`, nothing written to storage) runs HMD's Linux 4.4.78 kernel with
the real KGSL driver. Our own program `ios-sweet/gpu/twrp-probe/gles-probe` (no NDK, own start-up, own `libsync.so`) loads the
phone's **own** vendor_b Adreno driver from RAM, draws, checks the pixels, and records every KGSL ioctl/mmap plus the buffers
behind them. Kernel tracepoints (ftrace) recorded the kernel side. All files below are in `F:\Nokia-HackiOs\research\vendor-adreno\`
(kept out of git).

Every number here is **measured** on this phone unless marked otherwise.

## 1. Vendor partition (Nokia's own Adreno stack)
- vendor_b is a **dynamic (retrofit) partition**: the `vendor_b` block device (mmcblk0p84) is mostly empty at its start. The LP metadata
  on system_b (geometry magic 0x616c4467 at system_b+4096) maps logical `vendor_b` to two extents:
  system_b sectors 6614192..+725840, then vendor_b sectors 2048..+111984 (409 MiB, ext4). Parsed by our own `lp.py` (scratch).
- Fingerprint `Nokia/Dragon_00WW/DRG_sprout:10/QKQ1.190828.002/00WW_4_150`, `ro.board.platform=sdm660`, `ro.hardware.egl=adreno`.
- Image: WSL `/root/vendor-drg/vendor_b.img` (SHA-256 dc401db1…8c806c). Copied files (35 + gralloc 3) with SHA-256: `files/`, `SHA256SUMS`.
- Driver: `lib64/egl/libEGL_adreno.so`, `libGLESv2_adreno.so` (3.5 MB), `eglSubDriverAndroid.so`; `lib64/libgsl.so` (KGSL client),
  `libllvm-glnext.so` (shader compiler), `libadreno_utils.so`. Build "QUALCOMM build f2ab992, I401605978b", 09/28/19, compiler EV031.27.05.01.
- Firmware: `a530_pm4.fw` (19652 B), `a530_pfp.fw` (16820 B), `a512_zap.mdt/.b00/.b01/.b02` (+ a508/a530/a540 files not used by this GPU).

## 2. The GPU
| Item | Value | Source |
|---|---|---|
| Model (kernel) | **Adreno512v1** | `/sys/class/kgsl/kgsl-3d0/gpu_model` |
| GL renderer | `Adreno (TM) 512`, `OpenGL ES 3.2 V@415.0` | glGetString |
| Chip ID | **0x05010200** | KGSL_PROP_DEVICE_INFO; fdt.dts:7108 |
| Frequencies | 430 / 370 / **266** (default, pwrlevel 2) / 160 MHz | sysfs `gpu_available_frequencies`, `default_pwrlevel` |
| Zap shader | `a512_zap`, PAS id 0xd, loaded at phys **0xf6b00000..0xf6b02000** | dmesg, scm trace; fdt.dts:7084 |
| CP firmware versions | PFP 0x005ff112, ME 0x005ff066 | KGSL_PROP_UCODE_VERSION, driver log |

"Adreno 509" is the marketing name for SDM636's bin; the hardware and Nokia's own kernel call it **A512**.

## 3. Nokia's driver outside Android: works
`gles-probe` result (run 3 times, warm and cold GPU): **PASS**.
- EGL 1.5 "Qualcomm Inc." on a 64×64 pbuffer, ES2 context.
- Clear to red: 4096/4096 pixels exact.
- Triangle with a GLSL ES 1.00 shader compiled by Nokia's compiler: 2016 green + 2080 blue, 0 other (exact).
- Needed from Android, outside the driver: bionic (TWRP's), `libsync` (2 functions, ours), gralloc (Nokia's `gralloc.sdm660.so` +
  `libqdMetaData` + `libgrallocutils`; EGL init fails with EGL_BAD_ALLOC 0x3003 without it, "Failed to get Gralloc module"),
  one `libcutils` function (`atrace_get_enabled_tags`, ours, returns 0) and an empty stand-in for `android.hardware.graphics.common@1.1.so`
  (NEEDED but no symbol used). The full list of C library functions the driver imports is in section 7.

## 4. The KGSL interface the driver uses (what the iOS side must emulate)
Trace: `trace/kgsl-trace-2.bin` (decoded `kgsl-trace-2.txt`, `kgsl-trace-1-bytes.txt`; decoder `ios-sweet/gpu/twrp-probe/kgsl-trace.py`).
Only these calls, for EGL init + 2 contexts + clear + compiled draw + readback + teardown:

| Ioctl (HMD msm_kgsl.h) | Count | Notes |
|---|---|---|
| open `/dev/kgsl-3d0` | 1 | flags O_RDWR\|O_CLOEXEC |
| SYNCSOURCE_CREATE / DESTROY (0x40/0x41) | 1/1 | returns id 1 |
| DEVICE_GETPROPERTY (0x02) | 11 | answers below; 0x21, 0x24, 0x23 → EINVAL |
| DRAWCTXT_CREATE / DESTROY (0x13/0x14) | 2/2 | flags 0x001088d2 in, id 1, 2 out |
| GPUOBJ_ALLOC (0x45) | 36 | flags 0x100c1000 etc. (**USE_CPU_MAP**), then `mmap(fd, off = id << 12)` |
| GPUOBJ_FREE (0x46) | 36 | |
| GPU_COMMAND (0x4a) | 4 | one IB each: 0x314, 0x548, 0x1a8, 8 bytes |

- **No** timestamp-wait ioctl: completion is read from the memstore page mapped at `mmap(off 0xf8001000, 0x2000, PROT_READ)`.
- **Shared virtual memory**: with USE_CPU_MAP the GPU address of an object **is** its CPU mmap address (e.g. 0x7ffffc000; IB gpuaddr
  0x7fffbb000 = the mmap of object 24). The emulation must map every object at the same CPU and GPU virtual address.
- Property answers (raw bytes in `kgsl-trace-2.txt`):
  - 0x01 DEVICE_INFO: device_id 1, chip_id 0x05010200, mmu_enabled field 0x100, gmem_gpubaseaddr 0, gmem_sizebytes 0x44000;
  - 0x02 DEVICE_SHADOW: gpuaddr 0xf8001000, size 0x2000, flags 0x204;
  - 0x13 UCHE_GMEM_VADDR 0x100000; 0x15 UCODE_VERSION {0x5ff112, 0x5ff066}; 0x17 HIGHEST_BANK_BIT 14; 0x18 DEVICE_BITNESS 48;
  - 0x19 QDSS_STM and 0x20 QTIMER: 16 zero bytes each.
- Each GPU_COMMAND record carries the cmdlist and the IB bytes, and a snapshot of **every mapped GPU object** at submit time
  (3.1 MB): known-good command streams from Nokia's driver, usable for replay tests in G2/G3.

## 5. Kernel side: how Linux powers and starts the GPU (recipe for the shim, G2)
Traces: `trace/ftrace-cold.txt` (first GPU use after boot: firmware + zap), `trace/ftrace-wake.txt` (wake from sleep).
Plus `clk-summary.txt`, `regulator-summary.txt`, `kgsl-sysfs.txt`, `dmesg-cold.txt`.
- Order (wake, ftrace-wake.txt lines 16..139): `gdsc_gpu_cx` on (regmap 0x5066004 ← 0x222000) → `gfx_corner`, `gfx_stub_corner`,
  `msm_gfx_ldo` on, `pm660l_s3_level` (VDD_GFX, RPM level 128..384) → `gdsc_gpu_gx` on (0x5066094) → gfx3d RCG (0x5065000+0x1070/0x1074)
  → rbcpr, rbbmtimer clocks → `gcc_gpu_bimc_gfx_clk` (0x100000+0x71010) → RPM `rwmx` (MX rail) ×2 → GPU PLL0 (0x5065000+0x0: 2, 6,
  0x80000007) → gfx3d at 266 MHz → RPM `bslv` (bus) → 175 GPU register writes (clock gating 0x4a..0xb9, then CP setup) → ACTIVE.
- Cold start adds: firmware upload into GPU global memory (CP_RB_BASE 0x800 = 0xf8017000, memstore 0xf8001000, globals at 0xf8000000),
  and TrustZone:
  - `0x42000c16` (args 0x1117, …) once before the zap;
  - PIL for `a512_zap`: **`0x42000201` PAS_INIT_IMAGE (pas 0xd)**, **`0x42000202` MEM_SETUP (0xd)**, **`0x42000205` AUTH_AND_RESET (0xd)**;
    pil_event before_init_image → before_mem_setup → before_load_seg → before_auth_reset → reset_done (30.2607..30.2785 s).
- `0x42000904` (args 6, 2/3, …) appears ~70 times in both traces: not decoded yet.
- Interrupt on completion: `CP_CACHE_FLUSH_TS` (kgsl_a5xx_irq_status).
- What the tracepoints do **not** show: RPM key/values (only resource type/id), TrustZone argument buffers, register reads.

## 6. What this changes in the plan
- 2A is proven on this phone: Nokia's driver runs on a foreign start-up/libc layer and renders correctly. The iOS side needs:
  our ELF loader + bionic-compatible layer (section 7 list), our gralloc/EGL window layer (or Nokia's gralloc on our ion emulation),
  and a KGSL emulation with exactly the calls of section 4.
- The shim's G2 has a measured, ordered recipe (section 5) instead of guesses.

## 6b. Our own stack on the bench (2026-10-30): PASS
`ios-sweet/gpu/drgles` (commits c9ce3a9, a1ed33c), built in WSL, run under TWRP.
- **Stage 1** (our ELF loader `elf.c`, system imports forwarded to TWRP and counted): PASS. ES3 context, 16 texture
  units, clear/triangle exact, CoreAnimation-style textured quad (GLSL ES 1.00 `texture2D`) exact. 4837 `mrs Xt, TPIDR_EL0`
  rewritten to `adrp` of a read-only canary page (needed on iOS: XNU keeps the CPU number in TPIDR_EL0); all at +0x28.
  82 system functions called (strcmp 16644, new/delete ~5k each, mutex 2956, getspecific 2503, ...); C++ use = new/delete,
  8 std::string members, guards; **no iostreams**.
- **Stage 2** (our bionic layer `bionic/`, gralloc, ion placeholder): PASS with **0** calls forwarded. KGSL use:
  SYNCSOURCE_CREATE/DESTROY 1/1, GETPROPERTY 11, DRAWCTXT_CREATE/DESTROY 2/2, GPUOBJ_ALLOC/FREE 42/42, GPU_COMMAND 5.
- Measured on the way:
  - files read: `/sys/devices/system/cpu/present` "0-7", cpu0-3 `cpuinfo_max_freq` 1612800, cpu4-7 1804800,
    `/sys/class/kgsl/kgsl-3d0/gpu_model` "Adreno512v1"; optional `esx_config*`/`adreno_config`/`yamato_panel` (absent);
  - properties `vendor.debug.prerotation.disable` (0), `ro.vendor.graphics.memory` ("high"), both defaults; env vars
    AS_SECURE_LOG_FILE, YAMATO_FORCE_GMEM_SHL, LLVM_VERIFY_MACHINEINSTRS, GSL_POLL_DELAY unset;
  - libgsl requires `open("/dev/ion")` to succeed (else EGL_BAD_ALLOC) but makes no ion ioctl;
  - EGL needs a gralloc module (Nokia's: tag HWMT, API 1.0, "Graphics Memory Module", device HWDT v0x100, gralloc1
    capabilities 1, 2, 3) but requests **no gralloc1 function** for pbuffer contexts.
- `libllvm-glnext`'s inline std::string code fixes the libc++ layout (byte 0 bit 0 = long; short size<<1, data at +1;
  long cap|1 at +0, size +8, data +16); our std::string follows it.
- Known iOS-side risks, not yet tested: unsigned code in backboardd (`cs_enforcement_disable=1` on our DEVELOPMENT kernel,
  needs the debugger check to pass); 16 KiB pages (text/data share pages → RWX pages); Darwin variadic ABI (handled by
  `bionic/vararg.S`, bench-tested since AAPCS64 is the same).

## 6c. Shim G1 + G2a on the phone (2026-10-30): PASS
`shim-drg-boot-g2a.img` (SHA-256 a52353e2…1d9ef1), no payload, `fastboot boot` from RAM; log read back from
userdata (mmcblk0p85) + 0x3000100 via TWRP (`research/vendor-adreno/trace/g2a-run1.{bin,txt}`). The area was all zeros before the run.
It reset to the bootloader by itself after about 90 s, with no freeze.
- **G1, as ABL leaves it:** gpu_cfg_ahb on (0x20008001), bimc_gfx off (0x80000000), gpu_bimc_gfx on.
  - The GPU is fully off: CX and GX GDSC collapsed (0x00222001), gfx3d CBCR off (0x80008620), rbbmtimer/rbcpr off.
  - BHS ctrl 0x80000038, status 0. GX domain 0x5065130 = 0x1.
  - PLL0 not configured (L=0x3d raw, mode 0). gfx3d RCG cfg 0, root off.
- **G2a steps:** each finished within the first 1 µs poll.
  - CX GDSC → 0xa0222000 (bit31 power on). CX HW-control register went 0x5ff4 → 0x80001fe0.
  - gfx3d RCG to XO: cfg 0x1, cmd 0x2 during the update, later 0x0.
  - GX: domain 0x1 → 0x0. GDSC → 0xa0222000. BHS status → **0x3 (switch on)**.
    - BHS ctrl stayed 0x80000038: ABL already left it in BHS mode, so no write was needed.
    - LDO +0x24 0xd → 0x20d. GX domain after the clocks came on: 0x003c0000.
  - Clocks: gfx3d 0x20008621, rbbmtimer, rbcpr and bimc_gfx all on (bit31 clear).
- **GPU registers (GPU running at 19.2 MHz from XO):**
  - RBBM_STATUS 0x1, STATUS3 0, INT0 0.
  - **CP_ME_CNTL 0x303** (ME and PFP halted, as expected before the microcode is loaded). CP_RB_RPTR 0.
  - **VBIF_VERSION 0x20110000.**
  - CP_RB_RPTR_ADDR_LO write/readback: 0x12345000 read back correctly.
- Result: the section 5 recipe (CX → BHS → RCG → GX → branches) powers the Adreno 512 from the shim. **Next is G2b:**
  SMMU, CP microcode, zap shader (PIL/SCM), CP init, ringbuffer NOP. 266+ MHz (PLL0 plus the CX corner vote) can come after that.

## 6d. Shim G2b: command processor running Nokia's microcode (2026-10-30): PASS
Final image `shim-drg-boot-g2b9.img` (SHA-256 f35f473f…). Logs from all runs: `research/vendor-adreno/trace/g2b-run1..9.txt`.

**Result (run 9):**
- SMMU attach read back exactly as written.
- CP started: ME_INIT consumed in 2 µs (RPTR = WPTR = 9).
- The GPU wrote its RPTR shadow (9, then 0xe) and a **CP_MEM_WRITE of 0xc0ffee01** into RAM through the SMMU.
- No SMMU global fault (sGFSR 0) and no CP_HW_FAULT. CB0 FSR 0x400 is only the FORMAT field, already set before the CP ran.
- The zap shader is **not** needed for this; it is only needed to leave secure mode (next step).

**GPU SMMU (arm,smmu-kgsl@5040000), measured:**

| Register | Value | Meaning |
|---|---|---|
| IDR0 | 0x48016603 | stream matching, 3 SMRs |
| IDR1 | 0x20008005 | 4 KiB pages, context banks at +0x8000, 5 banks |
| IDR2 | 0x7511 | IAS 36, OAS 36, UBS 49 |
| IDR7 | 0 | |

- As ABL leaves it:
  - sCR0 0x00200626: enabled, CLIENTPD = 0, USFCFG = 1.
  - SMR0-2 invalid; S2CR0-2 0x000200ff (type fault).
  - CB0/CB1 all zero.
  - MICRO_MMU_CTRL 0x2378: the DT's first attach-impl-def value, already programmed.
- With every stream set to fault, the CP's first fetch was fatal: **the phone reset in run 2**.

**The hypervisor traps the SMMU's global registers (EL1 accesses are emulated). Two access forms never complete; the core just stops:**
- **Loads/stores with base writeback.**
  - Run 1: a register loop compiled to post-index form.
  - Run 7: `str w3, [x2], #36` to sGFSR, stalled at access step 10.
- **Stores of the zero register.**
  - Run 8: `str wzr, [x0]` to TLBIALLH, stalled at access step 20.
  - In run 6 the same write from w1 completed.
- The rule, as in Linux 4.4's `__raw_readl/writel`: MMIO only as `ldr/str Wt, [Xn]` from a real register.
  `drg_gpu.c` `rd`/`wr`/`wr64` are inline asm with the `"r"` constraint. **The XNU GPU driver must do the same.**
- **Context bank 2 (0x504a000, gfx3d_secure) cannot be read at all** (run 4); CB2-4 must never be touched.
- Diagnostic method: every risky access ran on a spare Gold core (PSCI CPU_ON per access, `drg_probe_read`/`drg_probe_call`
  in shim.c). A stalled access costs that core only, and the main core logs it.
  - Silver cores 1-3 accept CPU_ON (rc 0) but never run, even with 500 ms.

**Attach, as HMD's arm-smmu.c and io-pgtable-arm.c do it on kgsl's first attach (stream 0, CB0):**
1. device_reset: clear sGFSR, TLBIALLH, TLBIALLNSNH, sync (OK).
   sCR0 0x00200626 → **0x00201e36** (|GFRE GFIE GCFGFRE GCFGFIE VMIDPNE PTM USFCFG, &~CLIENTPD FB BSU).
2. impl_def_programming: halt (IDLE after 15 µs), the 12 attach-impl-defs, resume.
3. CB0:
   - CBA2R 1, CBAR **0x0001f302** (S1, S2 bypass, BPSHCFG NSH, MEMATTR WB, VMID 2).
   - TTBR0 = table | ASID 1 << 48; TTBR1 ASID 1.
   - TCR **0x00802019**, TCR2 **0x00038001** (ias 39 = min(UBS, 39), oas 36, 4 KiB, SH OS, NC walks, EPD1, SEP upstream).
   - MAIR0 **0x0004ff44**, ACTLR 0x70000000.
   - SCTLR **0x1167** (M TRE AFE CFRE CFIE HUPCF ASIDPNE; kgsl ft_pagefault_policy 0 from TWRP sysfs).
4. SMR0 0x80000000 (stream 0), S2CR0 0 (translate, CB0). CB0 TLBIALL and sync (OK).
- Page table: one 2 MiB block VA = PA over the shim image (L1[2] → L2[0] = 0x80000e41: nG AP_RW AF SH_OS, attr 0 NC).
  So GPU addresses equal physical addresses for the shim's buffers.

**CP start (a5xx_rb_start order):**
- The 159 trace writes.
- RPTR_ADDR = shadow, RB_CNTL 0x20c, RB_BASE = ring.
- PM4/PFP_INSTR_BASE = Nokia's microcode (v0x5ff066 / v0x5ff112, file minus its first dword).
- ME_CNTL 0.
- Ring: ME_INIT (0x70c80008: 0x2f, 3, 0x20000000, 0…), then CP_MEM_WRITE (0x703d8003).
- GPU clock in this test: 19.2 MHz (XO). No bus vote yet.

## 6e. Shim G2c: zap shader through TZ, GPU leaves secure mode (2026-10-30): PASS
`shim-drg-boot-g2c1.img` (SHA-256 4ade8be9…), log `research/vendor-adreno/trace/g2c-run1.txt`.
Done in the kernel's order: microcode INSTR_BASE writes, then zap, then ME_CNTL 0, then ME_INIT, then CP_SET_SECURE_MODE 0.
- `.mdt` program headers, as HMD PIL reads them:
  - 0: ELF header (flags 0x07000000);
  - 1: hash (flags 0x02200000, pa 0x7000);
  - 2: the only loadable segment (PT_LOAD, pa 0x5000, 0x1334 bytes, flags 0x08000007 relocatable, align 1 MiB).
  - Region: 1 MiB-aligned PA 0x80100000, size 0x2000 (Android used 0xf6b00000..0xf6b02000).
- SMC64 from a spare Gold core (HMD scm.c convention):

  | Call | Arguments | x0 / x1 | Time | Android trace |
  |---|---|---|---|---|
  | 0x42000201 INIT_IMAGE | arginfo 0x82, 0xd, metadata PA 0x801b8000 | 0 / 0 | 14.6 ms | 10.4 ms |
  | 0x42000202 MEM_SETUP | arginfo 0x3, 0xd, 0x80100000, 0x2000 | 0 / 0 | 0.5 ms | |
  | 0x42000205 AUTH_AND_RESET | arginfo 0x1, 0xd | 0 / 0 | 2.7 ms | 1.9 ms |

  All returned in one round: no INTERRUPTED, no EBUSY. **No scm_pas bus vote was needed.**
- Ring: ME_INIT (WPTR 9), then CP_SET_SECURE_MODE (0x66) 0 (WPTR 0xb, the same as the kernel's trace).
  - Consumed in 3 µs; GPU idle (RBBM_STATUS & 0xfffffffe = 0) after 363 µs.
  - RBBM_SECVID_TRUST_CNTL (0xf400), read on a spare core: **0**.
    Read before the switch in the G2d runs: **1 before, 0 after**.
- Then CP_MEM_WRITE 0xc0ffee01 landed. No CP_HW_FAULT, sGFSR 0, CB0 FSR only FORMAT.
- After AUTH_AND_RESET, TZ owns the zap region. The CPU must not touch it again (the shim does not).

## 6f. Shim G2d: GPU clock 19.2 MHz -> 266 MHz (2026-10-30): PASS
`shim-drg-boot-g2d2.img` (SHA-256 6f10c312…), log `research/vendor-adreno/trace/g2d-run2.txt`.

**Reference values measured in TWRP** (kgsl forced to pwrlevel 2 = 266 MHz with force_rail/clk/no_nap; clk debugfs
gpu_pll0 532 MHz, gfx3d 266 MHz):
- PLL0 (GPUCC +0x0): MODE 0x80000007, L 0x1b, ALPHA 0x55555600, ALPHA_U 0xb5, **USER_CTL 0x01200001**
  (VCO 2 = 500-1000 MHz), USER_CTL_U 4, CONFIG_CTL 0x4001055b.
- Rails: PM660L SID 3 buck CTRL peripherals (type 0x1c, subtype 0x0a) at 0x1400/0x1700/0x1a00/0x1d00/0x2000.
  VOLTAGE_CTL 0x40/0x41 is little-endian mV.
  - **S3 = CX 764 mV**, S4 follows S3, **S5 = MX 852 mV**.
  - Identical with the GPU off: Android's 266 MHz needs no rail change (its CX vote sent nothing; its MX vote 192 changed nothing).
- **Reading GPUCC 0x40+ (PLL1) through the 5065000.gfx regmap crashed TWRP.** The phone reset to fastboot. Do not read PLL1.

**Shim (in HMD's order: clk_alpha_pll_configure and _enable, clk_gfx3d_src ping-pong XO → PLL0, update_config):**
- GPU clock measured with RBBM perf counter 1, countable 0, against the CPU timer.
  - With hardware clock gating on, an idle GPU counted only 90 cycles in 2 ms (run g2d-run1).
  - So the measurement turns HWCG off as a5xx_hwcg_set(false) does, and back on with the trace's values.
- At XO: 38117 cycles / 1984 µs = **19.21 MHz** (validates the counter).
- Rails read over SPMI: CX 764 mV, MX 852 mV, both enabled. That is ≥ the TWRP levels, so **no RPM vote was sent**.
  The code votes rwcx vlvl 128 / rwmx vlvl 192 only if a rail reads lower, so a vote can never lower one.
- PLL0 before: MODE 0, USER_CTL 0x01000001 (VCO 0, from ABL).
  - Set VCO 2, L/ALPHA/ALPHA_U, BYPASSNL, 5 µs, RESET_N: **locked in 25 µs**; then OUTCTRL.
  - After: MODE 0x80000007, USER_CTL 0x01200001, the same as Linux.
- gfx3d RCG CFG 0x1 → **0x103**, UPDATE done in 1 µs. CBCR 0x20008621.
- After: 527893 cycles / 1983 µs = **266.2 MHz**.
- CP_MEM_WRITE 0xc0ffee02 at 266 MHz landed. No CP_HW_FAULT, sGFSR 0.

The bus vote and the other levels, left open here, are done in §6g.

## 6g. Shim G2e: all GPU levels 160/266/370/430 MHz and the bus vote (2026-10-30): PASS
`shim-drg-boot-g2e1.img` (SHA-256 33ad92dc…), log `research/vendor-adreno/trace/g2e-run1.txt`.
Reference: TWRP ftrace of kgsl stepping 3 → 2 → 1 → 0 → 2 (`research/vendor-adreno/trace/levels-trace.txt`).

**Per level, as Linux does it:**

| Level | GPU | PLL | L | ALPHA / ALPHA_U | Bus `bw` (bslv 0) | CX vlvl | mem-acc |
|---|---|---|---|---|---|---|---|
| 3 | 160 MHz | 640 /2 (post-div 1) | 0x21 | 0x55555600 / 0x55 | 439229440 | 128 | 1 |
| 2 | 266 MHz | 532 | 0x1b | 0x55555600 / 0xb5 | 439229440 | 128 | 1 |
| 1 | 370 MHz | 740 | 0x26 | 0xaaaaab00 / 0x8a | 1007557632 | 128 | 1 |
| 0 | 430 MHz | 860 | 0x2c | 0xaaaaab00 / 0xca | 1592663040 | **192** | **2** |

- **PLL ping-pong:** each change uses the PLL that is off; 430 → 266 ran 532 MHz on PLL1.
  - RCG CFG = source << 8 | 3 (PLL0 source 1, PLL1 source 3).
  - The old PLL is then turned off: MODE 0x80000006, then 0x80000000.
- **Bus:** msm_bus send_rpm_msg sends `bslv` (0x766c7362) id 0, key `bw` (0x7762), 8 bytes = the APPS sum_ab.
  - That value includes the display's share: the GPU's ab + 240 MB/s from the other APPS clients.
  - Sending exactly Linux's value matches what Linux runs with the display on.
- **CX:** CPR4 (gfx_corner) has closed loop and LDO mode off for all corners (DT), so it writes no hardware.
  It only votes CX (system-voltage) and mem-acc (mem-acc-voltage <1 1 1 2 2 2 2>).
- **mem-acc:** TCSR 0x1fcf004 bit 0, read-modify-write, one corner at a time; corner 1 → 1, corner 2 → 0.
- **MX:** rwmx swen 1, vlvl 192 while a GPU PLL runs.
- **Rails:** PM660L CX 764 mV and MX 852 mV at every level in TWRP and in the shim. The RPM keeps them there; the votes
  record the demand.

**Shim result:** every RPM request was acknowledged with no error (reply = only the `msg#` KVP). No CP or SMMU fault.

| Level | Measured | PLL used, lock time | Mode / USER_CTL |
|---|---|---|---|
| 160 | **160.09 MHz** | PLL1, 23 µs | 0x80000007 / 0x01200101 |
| 266 | **266.22 MHz** | PLL0, 24 µs | |
| 370 | **370.29 MHz** | PLL1, 24 µs | |
| 430 | **430.34 MHz** | PLL0, 22 µs | CX 192 sent, mem-acc 2 |
| back to 266 | **266.22 MHz** | PLL1 | CX 128 and the bus vote sent back |

A CP_MEM_WRITE landed at each level.

- **Ordering:** the shim raises bus, CX and mem-acc *before* a clock goes up and lowers them *after* it comes down.
  (Linux's clock framework sent the CX vote just after reaching 430 MHz.)
- **Found on the way:** ABL leaves mem-acc at corner 2 (bit 0 = 0) and PLL1 USER_CTL at 0x01200101.
- **RBBM_AHB_ERROR_STATUS = 0x13d0** decodes (adreno_a5xx.c) to "read of 0x4f4", the register itself. The kernel only
  looks at it on an AHB-error interrupt, and INT0 was 0 in every run: no AHB error.

## 7. C library functions the driver imports (from llvm-nm, vendor_b copies)
`libEGL_adreno`, `libGLESv2_adreno`, `eglSubDriverAndroid`, `libgsl`, `libllvm-glnext`, `libadreno_utils` import, besides libc++ (std::__1
strings/streams, used by `libllvm-glnext`): pthread (mutex, cond, rwlock, keys, create/join/detach, mutexattr incl. setpshared), sem_*
(incl. `sem_timedwait_monotonic_np`), stdio (fopen/fread/fwrite/fprintf/vfprintf/open_memstream/fseeko/ftello), fortify `__*_chk`,
dl (dlopen/dlsym/dladdr/dlerror/dlclose), mmap/mmap64/munmap/msync, open/`__open_2`/close/read/write/ioctl/poll/fcntl/dup/stat/fstat,
math (sin/cos/pow/exp2f/…), zlib compress/uncompress, `__android_log_print/assert`, `property_get/set`, `atrace_*`, `sync_wait/merge`,
`hw_get_module`, setjmp/longjmp, `__errno`, `__progname`, getenv, sysconf, sched_setaffinity, prctl, gettid, clock_gettime.
Full per-library list: rerun the `comm` check in `/root/gpuprobe` (WSL).
