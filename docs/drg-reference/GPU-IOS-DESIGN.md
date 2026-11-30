# iOS side of the DRG GPU: design and gates

Written 2026-10-30, after the shim brought the GPU fully up (G2a-G2e, `gpu-research/TWRP-MEASURED.md` §6b-6g).
The GPU is an **Adreno 512** (chip id 0x05010200, `gpu_model` "Adreno512v1"); GPU-PLAN.md's "509" is corrected here.
Rules: Nokia- or Apple-specific code and data, otherwise our own code; measured numbers only; one CI build for the
kernel part; every layer tested on the phone before the next.

## What is already proven
| Piece | Where | Proof |
|---|---|---|
| Power, clocks 160-430 MHz, bus/CX/MX/mem-acc votes | shim `drg_gpu.c` | measured per level |
| GPU SMMU attach (hypervisor-safe MMIO), page table | shim | readback + GPU writes RAM |
| Microcode, zap shader through TZ, secure-mode exit | shim | TRUST_CNTL 1 → 0 |
| Ringbuffer, ME_INIT, CP packets | shim | CP_MEM_WRITE lands at every level |
| Nokia's GLES driver on our own ELF loader + bionic layer | `gpu/drgles` (TWRP bench) | ES3 context, clear/triangle/textured quad exact |
| How CoreAnimation picks GLES; what it calls | `gpu-research/ca-selection.md` | read in QuartzCore |

## Architecture
```
 backboardd (CoreAnimation GLESContext)
   └─ EAGLContext / OpenGLES.framework  ── layer 3: our plug-in (3A GLEngine renderer or 3B EAGL) ──┐
                                                                                                    │
 drgles (Mach-O): our ELF loader + bionic layer + Nokia libGLESv2_adreno/libgsl/llvm-glnext  ◄─────┘
   └─ "KGSL" calls (the measured set) → IOKit user client
 XNU: DrgGPU (IOKit) = thin OS wrapper ── drgpu core (portable C, shared with the shim)
```

### drgpu core (portable C, no OS headers)
One source tree compiled into the shim and into XNU. The shim tests it on the real GPU; XNU only adds the wrapper.
- **power/clock**: G2a/G2d/G2e code (levels, ping-pong PLLs, votes), plus power collapse/restore for idle.
- **smmu**: CB0 attach as arm-smmu does; page tables built from page lists (4 KiB GPU pages); TLB maintenance;
  the hypervisor MMIO rule (plain `ldr/str Wt,[Xn]`, never CB2-4).
- **firmware**: microcode + zap through PAS (once per boot; the CPZ retention feature means no reload after collapse).
- **ringbuffer + submission**: kgsl's per-submit framing (`adreno_ringbuffer.c`), timestamps in the memstore,
  IRQ-driven completion (GPU SPI from the DT), hang detection and recovery (soft reset as `adreno_soft_reset`).
- **objects**: GPU VA allocator with kgsl's layout (global region at 0xf8000000; user range), USE_CPU_MAP so the
  GPU address equals the CPU address in the client (measured: the Nokia driver relies on it).
- **devfreq**: own governor from RBBM busy counters (no TZ DCVS calls), levels from §6g.

### Kernel wrapper (XNU, the one CI build)
- `DrgGPU : IOService` matched from the ADT, owns the core, IRQ via `IOInterruptEventSource`.
- `DrgGPUUserClient`: external methods 1:1 with the measured KGSL ioctls (GETPROPERTY, DRAWCTXT_CREATE/DESTROY,
  GPUOBJ_ALLOC/FREE + map, GPU_COMMAND, SYNCSOURCE_CREATE/DESTROY, memstore map), per-task pagetables later.
- IOSurface import: map an IOSurface's pages into the client's GPU VA (render target = the display surface).
- Self-test at start: clear + blit into memory, checked by the CPU (gate before anything in userland runs).

### Userland
- drgles gets `host_darwin.c` (Mach VM, ulock, pthread, IOKit calls) and is built as Mach-O.
- Code signing: Nokia's code is loaded at runtime. Measured needs for this are part of gate I4.

## How each part is tested before the CI build (gates)
| Gate | Test | Pass |
|---|---|---|
| I1 | Capture real GPU work in TWRP: every GPU object (VA, size, bytes) at each GPU_COMMAND, the IBs, and the render target afterwards (drgles bench, pass-through to real KGSL) | capture files for clear / triangle / textured quad |
| I2 | drgpu core in the shim **replays** I1: same GPU VAs mapped through our page tables, same IBs with kgsl's framing, IRQ or memstore completion | render target **bit-identical** to TWRP's |
| I3 | Kernel wrapper + user client compiled with CI's flags (`tools/drg-precheck.sh`), self-test logic shared with I2 | precheck clean |
| I4 | One CI build; on the phone: self-test, then the drgles bench as an iOS process through the user client | same pixels as TWRP |
| I5 | Layer 3 plug-in; backboardd picks GLESContext | home screen on the GPU; frame time and CPU use vs. SWContext |

## Results
- **I1 PASS (2026-10-30).** `drgles-bench -capture` in TWRP produced `research/vendor-adreno/capture/cap1.bin`
  (SHA-256 29480850…, out of git).
  - Contents: 40 GPU objects (all CPU-mapped, all captured) and 5 GPU_COMMANDs: 3 with work, 2 MARKERs.
  - Every GPU address in the IBs resolves to a captured object (`gpu/drgles/tools/cap-decode.py`). None points into
    kernel-global memory.
  - Gotchas: TWRP needs Nokia's firmware in `/vendor/firmware` (else kgsl open fails with EAGAIN).
    Git Bash rewrites `/tmp/...` adb paths unless `MSYS_NO_PATHCONV=1`.
- **I2 PASS (2026-10-30).** Shim image `shim-drg-boot-g3r1.img` (af46869b…), log `research/vendor-adreno/trace/g3r-run1.txt`.
  - The capture was replayed with our page tables (`gpu/drgpu/drgpu_pt.c`, unit test `gpu/drgpu/test/pt_test.c`) and
    KGSL's IB framing, at 266 MHz.
  - Each draw: fence in 20-26 µs, no CP, IRQ or SMMU fault.
  - **146 of 146 object snapshots are identical to Linux's**, including the render target after clear, triangle and
    textured quad.

- **I3 part 1 PASS (2026-10-30): the portable core on the phone** (`gpu/drgpu/drgpu.c`, `drgpu_rpm.c`; shim G4,
  `shim-drg-boot-g4d.img` d63b6031…, log `research/vendor-adreno/trace/g4-run4.txt`):
  - **Bring-up** through the core's API: RPM attach to the shim's open channel, power, SMMU, CP, zap.
  - **Levels:** 160.2 / 266.2 / 370.3 / 430.3 / 266.2 MHz. mem-acc corner 1 below 430 MHz and 2 at 430, as Linux.
  - **Replay:** cap1 through `drgpu_map`/`drgpu_submit`/`drgpu_wait`, 146/146 objects identical to Linux.
  - **GPU interrupt:** INTID 332 to Gold 0, 5/5 delivered, 45 µs average latency. The SPI's GICD_IGROUPR bit reads 0
    before and after the write, yet the IRQ arrives as Group 1 NS (most likely the hypervisor emulates GICD;
    observation only).
  - **Idle collapse/restore x3:** off 0.34 ms (GX GDSC off, gfx3d clock off); resume to 266 MHz in about 9 ms with no
    zap reload (CPZ retention confirmed); Nokia's last draw re-run identical to Linux each time.
- **I3 part 2 PASS (2026-10-30): per-process GPU address spaces** (shim G4 3-6, `shim-drg-boot-g4n.img`
  7e7e6759…, log `research/vendor-adreno/trace/g4-run14.txt`):
  - The CP switches spaces from the ring as KGSL does for a5xx (`adreno_iommu.c`): APRIV, NOP-IB prefetch stall,
    `CP_SMMU_TABLE_UPDATE` (TTBR0 with the space's ASID), pagetable-info `CP_MEM_WRITE`, draw-state invalidate.
  - Three things Linux does that the first try lacked, each found on the phone:
    1. The switch must be wrapped in `CP_SET_PROTECTED_MODE 0/1` (`KGSL_CMD_FLAGS_PMODE`). Without it,
       `CP_CNTL` (0x831, protected range 0x800-0x83f) raises a register-protection error
       (`CP_PROTECT_STATUS` 0x050020c4).
    2. `CP_CONTEXT_SWITCH_SMMU_INFO` (0x840/0x841) points at the global smmu_info page 0xf80e8000
       (magic 0x3618CDA3, default TTBR0), as the cold-start trace writes it.
    3. Every CP start puts the kernel's pagetable back from the CPU (`kgsl_iommu_start`: TTBR0, CONTEXTIDR,
       TLBIALL plus sync) and forgets the active context.
  - Power off now parks gfx3d on XO while its PLL still runs. Switching the RCG away from a PLL that is already
    off failed intermittently at resume ("gfx3d rcg update").
  - Results:
    - Replay in process space A (ASID 2): 144/144 comparable objects identical to Linux. The 2 objects Linux
      rewrote after the last draw are excluded, because the replay keeps that draw's memory for the redraw.
    - Collapse/restore x3: redraw in space A identical each time.
    - Spaces A and B map the same GPU VA to different pages; each sees only its own. Destroying the current
      space falls back to the kernel's (ASID 1).
  - The earlier kernel-space G4 5 pass relied on stale SMMU TLB entries for freed buffers. That is fixed by the
    start-time TLBIALL and by the replay rule above.
- **Shim → XNU handoff (decided):**
  - Nokia firmware (pm4, pfp, zap mdt, b02) goes into a blob the shim places below `topOfKernelData`, passed as
    boot-arg `drgpufw=<pa>`. No Nokia file in git or CI.
  - XNU's RPM client attaches to the channel the shim opened for the touch supply.
  - The GPU IRQ goes through `ml_install_interrupt_handler` on the CPU that SPI 332 is routed to (`sleh_irq` EOIs).

## Efficiency built in from the start
- IRQ-driven waits (no polling), GPU power collapse when idle (GX off, CX kept for the SMMU), DCVS from busy counters.
- Zero-copy display: the GPU renders straight into the IOMobileFramebuffer IOSurface.
- Bus vote follows the GPU level (exact Linux aggregate, §6g).
