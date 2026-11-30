# XNU bring-up plan — Nokia 6.1 Plus (DRG), option B

**Goal (porting guide step 3):** Apple's XNU, with 16 KB pages, runs on the **four Gold cores** (MPIDR 0x100–0x103).
Its messages scroll on the screen, and it stops at "waiting for root device" (no root filesystem yet).

**Starting point:** ios-sweet `drg-port` @ `99bec6e`. On the device, the shim's console, PSCI CPU_ON for all 8 cores,
GICv3 + virtual timer INTID 19, and SGIs are all verified. ABL enters at EL1 on Silver CPU0 (MPIDR 0x0).

## What has to change, and why

### 1. Kernel: build for ARMv8.0 (needed for any XNU boot)
ios-sweet compiles XNU with `-march=armv8.2-a+crypto` (patch 0004, `MACHINE_FLAGS_ARM64_SWEET`). ARMv8.1+ allows the compiler
to emit **LSE atomics** (`CAS*`, `LDADD*`, `SWP*`…), which Kryo 260 Gold doesn't have (ISAR0.Atomic = 0, measured).
The first such instruction would fault with an undefined-instruction exception.

`pexpert/arm64/SWEET.h` also sets `__ARM_PAN_AVAILABLE__ 1`. PAN is an ARMv8.1 feature, so XNU would execute
`msr PAN` / set SCTLR.SPAN on a core that may not have PAN. **This is unverified for Kryo 260 Gold**, so step 0 below
measures ID_AA64MMFR1 first.

Plan: keep the `SWEET` machine config (dozens of `#if SWEET` blocks depend on it) and add a **DRG overlay series**,
`xnu/patches-drg/`, applied after the main series, for DRG builds only:

| Overlay patch | Change |
|---|---|
| `D001-drg-armv8.0-march` | `MACHINE_FLAGS_ARM64_SWEET`: `-march=armv8-a+crypto` (no LSE, no v8.1/8.2 instructions) |
| `D002-drg-no-pan` | Drop `__ARM_PAN_AVAILABLE__`. **Required: step 0 measured MMFR1.PAN = 0** (MMFR1 = MMFR2 = ISAR1 = 0 on Gold) |
| `D003-drg-framebuffer` | Early fb console (0010, 0012): `0x9c000000` → `0x9d400000`, height 2400 → 2280 (better still: read `boot_args->Video`) |
| `D004-drg-boot-cpu` | 0065 panics with "expected boot MPIDR 0 and logical CPU 0". For DRG, require logical CPU 0 only (its MPIDR will be 0x100). Also check the Aff1-as-core-number assumption in 0065/0078 against DRG's Aff1 = cluster |

**Mechanism (decided):** dxb runs `patches/*.sh` *before* it applies the `.patch` files, so a stage script can't edit what the series creates.
Instead, `xnu/drg-overlay.py` rewrites the **copied** `.patch` files in CI. Each substitution swaps one `+` line for another,
so hunk counts stay valid, and must match exactly once or the build stops. D001–D004 become entries in that script.

**Nokia identity (done in `drg-overlay.py`, `mkadt.py --board drg`):** the DRG ADT carries no sweet/Xiaomi names. The kernel's
match strings are rewritten to match:

| Kernel code | sweet | DRG |
|---|---|---|
| 0016 platform expert `IONameMatch` | `xiaomi,sweet` | `nokia,drg` |
| 0018 boot CPU driver `IONameMatch` | `qcom,kryo470` | `qcom,kryo260` |
| 0046 AppleCLCD `IONameMatch` | `sweet,display` | `nokia,drg-display` |
| 0003 fb console ADT node | `sweet-fbcon` | `drg-fbcon` |
| ADT `/arm-io` device_type | `sweet-io` | `drg-io` (nothing in the kernel matches on it) |

The internal C/Make identifiers (`SWEET` machine config, `SweetPlatformExpert`/`SweetCPU` classes, `sweet*` boot-args,
the `SWEETXNU` payload magic) are the base project's code names and stay as they are. The iPhone X identity (`D22AP`, `iPhone10,3`) also stays, because the iOS userland requires it.

Not changed yet (switched off with boot-args): touch/keys/battery (0060–0063 use SM7150 GENI/RPMh/SPMI addresses), USB (0072+), UFS root (0028+).
**An audit is needed:** check that `sweettouch=0 sweetkeys=0 sweetbattery=0` really stop *every* SM7150 MMIO access
(0062 writes RPMh at `0x18220000`, which on SDM636 is a different block or nothing at all).

`.github/workflows/xnu.yml` gets an input `board: sweet|drg`. `drg` applies `xnu/patches-drg/*.patch` after the main series.

**Verification before any boot:** `tools/check-armv80.sh` disassembles the built kernel (`aarch64-linux-gnu-objdump`) and fails
on any LSE / PAN / UAO / `DC CVAP` / ARMv8.2 instruction encoding. This catches hand-written assembly, which `-march` doesn't control.

### 2. ADT: `mkadt.py --board drg`
| Property | sweet | DRG |
|---|---|---|
| `dram-base` / `dram-size` | 0x1_0000_0000 / 0xfcc00000 | **0x1_0000_0000 / 0x7e4c0000** (upper bank, no carve-outs), minus the 1 MB panic log on top |
| GICR | 0x17a60000 | **0x17b00000** (size 0x100000) |
| GICD, timer INTID, timebase | 0x17a00000, 19, 19.2 MHz | same (measured) |
| `/cpus` | 8 nodes, reg = core<<8 | **4 Gold nodes, reg 0x100–0x103**, cpu0 = 0x100 `running`, `compatible` "qcom,kryo260" |
| `sweet-fbcon` | 0x9c000000, 1080x2400 | **0x9d400000** (size 0x2400000), **1080x2280**, stride 4320 |
| `sweet-ufs` | present | **omitted** (eMMC, no driver yet) |
| root `compatible` | … `xiaomi,sweet` `qcom,sm7150` … | keep `xiaomi,sweet` (SweetPlatformExpert matches it), add `nokia,drg` `qcom,sdm636` |

`mkpayload.py` already takes the RAM range from the ADT, so it needs no change.

### 3. Shim: handoff from Silver CPU0 to Gold CPU 0x100
When a SWEETXNU payload is in the ramdisk (`loader.c` already finds it via `/chosen linux,initrd-*`):
1. Silver CPU0: stop the watchdog, print INITRD/PHYS, check that the payload doesn't overlap the kernel range, store `dtb` in a shim global.
2. `PSCI CPU_ON(0x100, secondary_entry, ctx=4)`. Slot 4's stack is already reserved in `shim.ld`.
3. `secondary_main(4)` sees the handoff flag and calls `loader_boot(dtb)` **on Gold**. It copies the kernel and ADT, then jumps with the MMU off and x0 = boot_args.
4. Silver CPU0 waits until Gold reports that it's alive, then calls `PSCI CPU_OFF`. If that fails, it parks in `wfe` with interrupts masked.

The redistributor for 0x100 is found by MPIDR scan, as XNU does. GICD setup is left to XNU.

### 4. Boot-args for the first kernel boot
```
debug=0xc serial=3 cpus=1 keepsyms=1 -enable_kprintf_spam -noprogress wdt=-1
```
(After the rename the board's own boot-args are `drg*`. Touch, keys and USB default to off in the DRG kernel, and battery and the persistent log already are, so none of them needs a boot-arg.)
No `rd=`, so XNU should end at "waiting for root device". `cpus=1` = Gold 0x100 only. `cpus=4` comes after the first boot works.

### 5. Kernel CI (needs your GitHub account)
ios-sweet builds XNU on GitHub's macOS runners (`macos-14`, blacktop/darwin-xnu-build, xnu-8796, about 5 min per run). That needs:
- a fork of `dipa-studio/ios-sweet` under your account (public, so macOS minutes are free)
- `drg-port` pushed to that fork, then `gh workflow run xnu.yml -f board=drg`, then `gh run download … -n xnu-kernel`

`gh` is installed here. **Forking and pushing publish the branch, so I'll ask before doing either.**

## Order of work (each step is one boot or one build)

| # | Step | Done when |
|---|---|---|
| 0 | ✅ **Shim:** handoff test without a kernel. Gold 0x100 takes over, prints its MMFR1 (PAN/VHE/HAFDBS), ISAR1 (DPB/LRCPC), MMFR2 and PFR0, then resets | **Done (boot #4):** Gold took over, Silver is off, and every ARMv8.1+ feature field = 0 |
| 1 | ✅ `mkadt.py --board drg` + unit check (`--dump`) | **Done:** `shim/out-drg/drg.adt` (6736 bytes). dram 0x100000000 + 0x7e3c0000 (1.97 GiB, 16K-aligned), pram 1 MB right above it, ending at the bank end 0x17e4c0000. GIC 0x17a00000/0x17b00000, vtimer 19. fbcon 0x9d400000 1080x2280 stride 4320. cpu0–3 = 0x100–0x103, cpu0 running. No sweet-ufs. The sweet and QEMU trees are byte-identical to before. **No `/product` yet:** it needs the iPhone X `d22ap.adt` from Apple's IPSW. That only matters for userland, not for the first kernel boot. |
| 2 | ✅ DRG overlay patches + workflow `board` input | **Done:** `xnu/drg-overlay.py` turns the series into a Nokia series. It makes 29 counted changes, renames sweet→drg in 84 files, and fails on any sweet/Xiaomi/Redmi/SM7150 text left. `tools/test-apply-series.sh` applies it to pristine xnu-8796.141.3 the way dxb does, but strictly: **all 81 patches apply** (the same 85 total as the sweet baseline). The patched tree has the `DRG` machine config, `-march=armv8-a+crypto`, no PAN, `MASTER.arm64.drg`, Gold-cluster SMP checks (boot 0x100, max 4), framebuffer 0x9d400000/2280, and touch/keys/USB off by default. Workflow: `board` input, overlay step, artifact `xnu-kernel-drg`, and the build now **fails if any of our patches was skipped**. Payload tag `NOKIAXNU` (`mkpayload.py --board drg`, shim `PAYLOAD_MAGIC`). |
| 3 | Fork, push, CI build (with your OK) | Fork `ammarsi274/ios-sweet`, branch `drg-port`. Hosted macOS runs got cancelled for lack of capacity, so the kernel is built on the user's Mac (macOS 26 hackintosh, Xcode 15) with `xnu/build-on-mac.sh` |
| 4 | `check-armv80.sh` on the kernel | **First kernel (2026-10-27, SHA-256 `2b6e8031…`) FAILED: 875 LSE + 209 LDAPR.** Cause: clang's `-target-cpu apple-m1` default for macOS targets. Fixed with `-mcpu=cortex-a73`. The scan now runs automatically in both builds. Rebuild pending. |
| 5 | ✅ `mkpayload.py` + `build-drg.sh payload.bin`, then `fastboot boot` | **Done (boot #6, 2026-10-27):** XNU text on screen through BSD init, ending at `Waiting on <dict>…IOMedia…Apple_HFS…</dict>`. Boot #5 hung after `entered initCPU` because the timer PPI was enabled before GICD.ARE_NS; fixed by `patches-drg/0901`. |
| 6 | ✅ `cpus=4` | **Done (boot #7):** `DRG CPU: 4/4 CPUs initialized, SGI1 verified`, MPIDR 0x100–0x103, then the same wait for the root device |

## Known risks
- **Ramdisk placement:** the payload (kernel + ADT) is tens of MB. ABL puts the ramdisk in the low bank, and the gap below the
  first carve-out (`0x85600000`) is small. The loader prints `INITRD lo/hi`. If it collides, either compress the payload or let the
  shim copy it to the high bank first.
- **Hand-written LSE/PAN in XNU assembly or in the sweet patches:** caught by step 4, fixed in an overlay patch.
- **Persistent log (0047)** expects UFS. With `sweetlog` unset and no UFS node it should stay off. Confirm that in the audit.
- **No log off the phone yet:** only the screen. If XNU dies before its console comes up, the next tool is a RAM log buffer read back by the shim on the next boot.
- **Later, not now:** the iOS 16 userland uses LSE atomics, so the kernel will need to emulate them (the Redmi Note 12 port's approach). Same for eMMC root storage.
