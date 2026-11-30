# Gate I4: the one CI build and the first GPU boot of iOS

Written 2026-10-30. Goal of I4 (`GPU-IOS-DESIGN.md`): on the phone, DrgGPU's self-test passes, and then the drgles bench
runs as an iOS process through the user client and draws the same pixels as in TWRP.

## What is built where
| Piece | Built | State |
|---|---|---|
| Kernel: series + `patches-drg/0911-drg-gpu.patch` (DrgGPU) | **GitHub CI, `xnu.yml`, one run** | precheck 22/22 with CI flags (`-Werror`); series applies |
| GPU core inside DrgGPU | same source as the shim | G4 PASS on the phone (g4n, g4o) |
| drgles bench for iOS (Mach-O) | **on the PC**: `gpu/drgles/build-ios.sh` (clang-21 + ld64.lld, own .tbd stubs) | links; ad-hoc signed; arm64, iOS 16, ARMv8.0 only |
| KGSL → DrgGPU translation | `kgsl_ios.c` | host test vs. a mock DrgGPU: PASS |
| Nokia's libraries | vendor_b, the set the TWRP bench loads (`/tmp/adreno`) | outside git; copied into the iOS root |

So the CI run is the kernel only. The only queued kernel change is 0911; the last kernel run (0910, CI 40628879866) built
cleanly in 8.5 min.

## Steps
1. **CI (needs your go):** push `drg-port` (17 commits ahead). The push triggers `xnu.yml` (path `xnu/patches-drg/**`), board
   drg, DEVELOPMENT. Pass means:
   - every patch applies (the workflow fails on a skipped one);
   - `check-armv80` passes;
   - no sweet/Xiaomi names are left.
2. **Check the kernel on the PC:**
   - the `DRG GPU:` strings and the `DrgGPU`/`DrgGPUUserClient` classes are present;
   - `_drgpu_submit` and `_ml_io_map` are linked;
   - check-armv80 on the artifact.
3. **Root r11 (PC; flashing needs your OK):** r10 plus:
   - `/usr/local/bin/drgles-bench` (from `build-ios.sh`) and Nokia's GPU libraries in `/usr/local/drgles/adreno`;
   - a one-shot LaunchDaemon `com.drg.gpubench` that runs the bench once at boot and writes stdout/stderr to
     `/private/var/log/drgles.log`.
   - Made the r9/r10 way, then a chunk-diff flash.
4. **Boot #32:** payload with the new kernel and the same ADT and boot-args as #31. The GPU needs no new boot-arg; DrgGPU is
   on by default.
   - Console: `DRG GPU: self-test PASS ... interrupt(s), 266xxx kHz` and `DRG GPU: Adreno 512 up (level 2, DCVS, idle
     collapse 80 ms)`.
   - Then the UI as in #31 (still CPU-drawn until I5).
5. **Pull `/private/var/log/drgles.log` (TWRP, read-only).** I4 passes when it says `RESULT: PASS` with the same pixel
   counts as TWRP: clear 4096 red, triangle 2016/2080, and texture quadrants 1024 each.

## If something fails (no second CI run needed for these)
| Symptom | What it means | Fallback |
|---|---|---|
| Hang or panic at `DRG GPU:` | wrapper bug (IRQ, mapping) | boot with `drggpu=0`: the rest of iOS as in #31; the console text tells where it stopped |
| `self-test FAIL` | the driver stays off by itself, so iOS is unaffected | the log line names the step |
| The bench cannot map RWX pages | the 16 KiB page that holds code and data needs W+X | `host_map` retries with MAP_JIT; else the loader splits protections (PC-side change, no CI) |
| dyld: symbol not found | a .tbd stub named something the iOS libSystem lacks | fix the stub list (PC) |
| KGSL call refused | the log names the selector | fix `kgsl_ios.c` (PC); a kernel-side fix waits for the next batched CI |

## Risks reviewed before the build
- **MMIO:** `ml_io_map`, as drg_ts/drg_emmc/drg_keys (proven). All SMMU accesses are plain `ldr/str`. No SMMU access while
  collapsed.
- **Memory:**
  - Linux arm64 non-coherent model: cleaned pages, write-combined physical-view mappings, never an IOBMD cache mode.
  - The zap region's CPU mapping is dropped after TZ takes it.
- **IRQ:**
  - SPI 332 is routed to the boot CPU (it never goes offline); a handler is on every CPU (sleh_irq passes the INTID).
  - Level source cleared before EOI.
  - Fault bits mask GPU interrupts, so there can be no storm.
- **Matching:** after `IOAllCPUInitialized` (DrgCPU publishes it), so the handler reaches all four CPUs.
- **Isolation:**
  - Per-process GPU page tables (shim-proven).
  - IBs run with CP protection on; the space switch alone runs protection-off, as KGSL does.
