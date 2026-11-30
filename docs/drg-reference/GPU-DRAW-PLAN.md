# Moving iOS drawing to the GPU: plan and state (2026-11-01)

Goal: backboardd's CoreAnimation draws with `CA::OGL::GLESContext` on the Adreno 512 instead of `SWContext` on the CPU.
Facts behind every step: `drg/gpu-research/ca-selection.md` (QuartzCore read), `drg/GPU-IOS-DESIGN.md` (gates I1-I5),
`drg/BOOTLOG.md` (#36-#49). Rules: measured numbers only, few CI builds, few boots.

## Where it stands
| Piece | State |
|---|---|
| GPU up under XNU (power, SMMU, CP, zap, IRQ, per-process spaces) | **done** (boot #36+, self-test PASS every boot) |
| Nokia's GLES driver as an iOS process through DrgGPU | **works for single, spaced draws** (#39: output identical to Linux) |
| Back-to-back / multi-process GPU work | **fails** (CP_OPCODE_ERROR or stale pixels, #40-#44): blocks everything below |
| Gold CPU 1,805 MHz | **done** (#49), makes the CPU side of GL calls affordable |
| IOSurface → GPU (display buffer as render target) | not started (kernel) |
| An ES3 `EAGLContext` in backboardd | not started (userland) |

## The GPU fault (what is known)
- Symptom (#43/#44 kernel diagnostics): the PFP reads opcode 0 at IB1 start while the CPU sees valid commands there;
  no SMMU fault (FSR 0x400, FAR 0). Spaced submissions (capture pauses) pass.
- Ruled out by reading the code (2026-11-01):
  - user mappings of GPU objects are write-combined, and pmap honours the per-mapping mode for RAM pages
    (osfmk/arm/pmap/pmap.c 6104-6107: `flags & VM_WIMG_MASK` wins);
  - every unmap (free, deferred free, context destroy, space destroy) is followed by CB0 TLBIALL + sync;
  - space destroy resets `cur_space` (and TTBR0 from the CPU) when the space is current;
  - the submission framing matches HMD's `adreno_ringbuffer_addcmds`/`submitcmd` (sop/eop writes, IB_PFE, CACHE_FLUSH_TS).
  - The #44 trace line "eop 4224 … retired" is a read race in the trace (memstore read, then the kernel call), not a bug.
- **Divergence fixed (kernel, not built yet):** KGSL's ring holds a reference on its active context, so that id is never
  reused while current; DrgGPU reused the lowest free id, so a new context with the current id got no switch commands
  (memstore current_context, UCHE invalidate). `DrgGPU::ctxCreate` now skips `fG.cur_ctx` (0911 regenerated, commit fe7d275, not built yet). Not shown to cause #44
  (there the next process started on the other id); needed anyway.
- Next for the fault needs the phone: one boot with the bench in a mode that isolates "IB content written just before
  submit" (e.g. a CPU read-back of the IB through a second mapping, and a `CP_WAIT_FOR_IDLE`/`CP_WAIT_MEM_WRITES`
  before each IB) — to be designed so one boot answers it.

## The GPU fault: read 2026-11-02 (code, not measured)
- **User mappings are write-combined after all, including the kernel's alias** (read again in tree-0904 because the
  symptoms looked like CPU-cached IBs): the regular fault path enters pages with flags 0
  (`vm_fault.c` 3423, `PMAP_ENTER_OPTIONS(..., 0, ...)`), so pmap takes `pmap_cache_attributes(pn)`; but the device
  pager inserts its private pages with `vm_page_insert` (`vm_object.c` 5349, `vm_object_populate_with_private`), which
  sets the page attribute to the object's WIMG (`vm_resident.c` 1855, WCOMB from `MAP_MEM_ONLY` in
  `memoryReferenceMap`), and `pmap_set_cache_attributes` rewrites every mapping of the page plus the physical aperture
  (`pmap.c` 10632). So 0911's `ml_phys_read` (physical aperture) does read what is in RAM.
  - Side effect to remember: the attribute is per physical page and is reset to cacheable when any device-pager object
    holding the page is destroyed (`vm_resident.c` 2283). An IOSurface must be imported at most once at a time, and an
    import makes every other mapping of its pages (the app's, the kernel's) write-combined too.
- **A difference from Linux that fits #43/#44 (KGSL, HMD source):** A512 has `ADRENO_PREEMPTION` and `adreno.nopreempt`
  is not set, so Linux runs with preemption on. Every submission then carries `a5xx_preemption_pre_ibsubmit`
  (CP_PREEMPT_ENABLE_GLOBAL 0, or 2 for a fine-grain context; `CP_CONTEXT_SWITCH_SAVE_ADDR` = the ring's 64 KiB
  preemption record; CP_PREEMPT_ENABLE_LOCAL; CP_YIELD_ENABLE 2), after the IBs `a5xx_preemption_yield_enable`
  (CP_SET_RENDER_MODE all zero: "KMD needs to set SRM to NULL to indicate CP that rendering is done by IB",
  CP_YIELD_ENABLE 1) and `a5xx_preemption_post_ibsubmit` (CP_CONTEXT_SWITCH_YIELD); `a5xx_post_start` sends
  `_preemption_init` once after start. DrgGPU sends none of it, so the save address stays 0.
  - `adreno_a5xx.h` (fetched from the same HMD commit): the record's `data` (+8) is "DATA field in SET_RENDER_MODE
    or checkpoint packets, written by CP"; magic 0x27C4BAFC, 0x10000 bytes, counters 16 x 4 bytes.
  - Nokia's second context has flags 0x041088d2 = preemption style 2 (fine-grain), and the IBs start with
    CP_SET_RENDER_MODE (0x70ec0008) and CP_PREEMPT_ENABLE_LOCAL 1. #44's PFP flagged exactly 0x70ec0008 once; #43
    saw a GPU write to unmapped 0x3cc0 (near 0, where a save at base 0 would land).
  - Not proven: it needs the phone. So the next kernel adds it as a **per-process option**, and one boot measures
    plain vs. KGSL framing vs. an idle wait before each IB.

## Result of boot #51 (2026-11-02, BOOTLOG.md)
- All four framings fault on back-to-back work; KGSL's preemption framing is **not** the cure. The IB page is
  right in the SMMU, our table and the CPU, and RAM holds the commands. One fault was a GPU write to a 32-bit
  truncated address (0x0399c000 for objects at 0x1039xxxxx). Next lead: which GPU unit writes with bit 32 lost.
- Ideas to check offline next, cheapest first: (1) put the user objects below 4 GiB in TWRP? no: Linux works above
  4 GiB; instead compare Linux's GPU VA layout (0x7ff... downwards) with DrgGPU's (0x1_0xxx_xxxx upwards) for an
  address-dependent bit, e.g. map iOS objects in the same 35-bit range; (2) the capture of a failing iOS run
  against Linux's, object by object, at the first wrong draw.
- libdrgeagl never got the GPU (verdict none); its log is missing, so its loading in backboardd is unverified.

## Plan for the one boot (2026-11-02)
1. Kernel (one CI): `drgpu_submit_ex` flags DRGPU_SUBMIT_KGSL_PREEMPT (KGSL's framing, record at a new global
   0xf80e9000, `_preemption_init` before the first framed submit after each CP start) and DRGPU_SUBMIT_WFI
   (CP_WAIT_FOR_IDLE + CP_WAIT_FOR_ME before the IBs); user-client selector SET_OPTIONS; plus 0911/0914.
2. Boot job `com.drg.gpuselftest` (bench `-selftest`): each option set in its own process, back-to-back stress
   (many frames, no waits), checked pixels; writes the first passing set to `/private/var/run/drg-gpu-mode`.
3. libdrgeagl.dylib in backboardd (DYLD_INSERT_LIBRARIES): waits for that file; no passing set → nil EAGL context →
   CoreAnimation stays on SWContext. A GPU fault later → marker file + abort → launchd restarts backboardd → SW.

## Drawing path (after the fault)
1. **Kernel (one CI build, batched):** IOSurface import into a client's GPU space (DrgGPU: map the surface's pages at a
   GPU address; the display surfaces are DrgSurface/DrgFramebuffer memory), plus the context fix above.
2. **GL side:** an ES3 context from Nokia's driver whose colour buffer is the IOSurface. Option: a Nokia-driver texture
   whose storage is the imported surface (the driver allocates through our KGSL layer, which can hand back the surface
   object for that allocation). Layout of a render-target texture (linear vs tiled) to be measured in TWRP first.
3. **EAGL in backboardd:** 7 selectors + a 63-entry GL table (ca-selection.md §2.3). Either our own EAGL classes in a
   dylib loaded into backboardd with DYLD_INSERT_LIBRARIES (launchd plist EnvironmentVariables), or a GLEngine
   plug-in behind Apple's EAGL (needs an `IOAcceleratorES` service; Metal must still fail cleanly).
   - Checked 2026-11-01: dyld (iOS 16.7.16, `amfi_check_dyld_policy_self` 0x5cc0c) asks
     `__mac_syscall("AMFI", 0x5a, &{input, *output})`; XNU (security/mac_base.c) only calls a policy named exactly
     "AMFI" with `mpo_policy_syscall`. Ours was "DRG AMFI" without one → ENOPOLICY → flags 0 → dyld skips every
     DYLD_* variable (launchd itself passes them through). **Patch 0914** (commit fe7d275, not built yet) names it
     "AMFI" and answers 0x5a with 0x22 (path variables + non-fatal failed insert).
4. Gate: home screen drawn by the GPU; frame time and CPU use vs SWContext.

## Texture layout, measured in TWRP (2026-11-02, bench `-layout 1125 2436 -capture`, commit 74999ed)
- Capture `research/vendor-adreno/capture/layout-1125x2436.bin` (40 MB, out of git); bench PASS, FBO complete,
  readback of the render target exact (pixel (1124,2435) = 64 04 83 09).
- `gpu/drgles/tools/cap-layout.py`: the **uploaded** RGBA8 texture (obj 41, 0xae0000 bytes, texel (0,0) at +0x14000)
  is **tiled, not linear**: 4-byte-aligned texel offsets (0,0) 0, (1,0) 4, (2,0) 0x10, (4,0) 0x40, (16,0) 0x700,
  (64,0) 0x1000. The rendered target was not found as a linear image in any snapshot either.
- Consequence: an ordinary GL texture can neither sample a linear IOSurface nor render into one. Zero-copy needs the
  route Android uses for display buffers: a gralloc buffer → `eglCreateImageKHR(EGL_NATIVE_BUFFER_ANDROID)` →
  `glEGLImageTargetTexture2DOES`, which the driver treats as a linear (non-UBWC) surface and imports through KGSL
  (GPUOBJ_IMPORT); our iOS KGSL layer would answer that import with DrgGPU `surfaceMap`.
- Next measurement (TWRP, `-nokiagralloc`, Nokia's real gralloc): allocate a 1125x2436 RGBA buffer, make an EGLImage,
  render the position pattern into it; record which gralloc1 functions and private_handle_t fields EGL reads, the
  KGSL import ioctl and its arguments, and the buffer's stride/linearity. That defines what our gralloc and KGSL
  layers must answer on iOS.

## Gralloc buffer as EGLImage render target, measured in TWRP (2026-11-02, bench `-nokiagralloc -gbuf 1125 2436`)
Log: `logs/twrp-gbuf-1125x2436.log`. Nokia's gralloc (gralloc.sdm660.so) installed in TWRP RAM as
`/vendor/lib64/hw/gralloc.qcom.so` (TWRP: ro.hardware=qcom, no platform property) with libgrallocutils, libqdMetaData,
libsync, android.hardware.graphics.common@1.1 in /vendor/lib64.
- **Result: PASS.** `eglCreateImageKHR(EGL_NATIVE_BUFFER_ANDROID)` → EGL_SUCCESS; `glEGLImageTargetTexture2DOES` +
  FBO complete; the GPU-rendered position pattern is **linear in all 2,740,500 texels** at gralloc's stride, GL row 0 =
  memory row 0 (read through a mapping of the buffer's dma-buf; DMA_BUF_IOCTL_SYNC is ENOTTY on this kernel).
- Buffer (RGBA_8888, 1125x2436, producer GPU_RENDER|CPU_READ_OFTEN bits as used, consumer GPU_TEXTURE): **stride
  1152 px (4,608 B), 2,464 rows allocated, size 0xad4000 = 1152 x 2464 x 4**.
- native_handle: version 12, 2 fds (buffer dma-buf, metadata), 24 ints: magic 'gmsm' (0x676d736d), flags 0x00100208,
  1152, 2464 (aligned w/h), 1125, 2436 (unaligned), format 1, buffer_type 0, size 0xad4000, …, CPU base (ints 15-16).
- gralloc1 ids (from GrallocImpl::GetFunction, id-1 jump table + GOT relocations): 2 CreateDescriptor, 3 Destroy,
  4 SetConsumerUsage, 5 SetDimensions, 6 SetFormat, 7 SetProducerUsage, 8 GetBackingStore, 9 GetConsumerUsage,
  10 GetDimensions, 11 GetFormat, 12 GetProducerUsage, 13 GetStride, 14 Allocate, 15 Retain, 16 Release,
  17 GetNumFlexPlanes, 18 Lock, 19 LockFlex, 20 Unlock, 21 SetLayerCount, 22 GetLayerCount, 23 ValidateBufferSize,
  24 GetTransportSize, 25 ImportBuffer, 0x1000 Perform.
- **What EGL itself uses** for an EGLImage: Retain (15), GetConsumerUsage (9), GetLayerCount (22, 3x), Perform op 10
  (`GetRgbDataAddress`: the CPU address) and op 9 (`flags & 0x08000000` = UBWC-aligned, cleared by metadata 0x1000:
  "is it UBWC"), Release (16). (BufferManager::Perform, 16-bit jump table at 0x6018.)
- **KGSL import:** `GPUOBJ_IMPORT` type 3 (dma-buf), priv = {fd 8}, flags in 0x10001200 → id, flags out 0x141280;
  `GPUOBJ_INFO` → gpuaddr 0x500000000, size 0xad4000.
- ANativeWindowBuffer: eglSubDriverAndroid.so 0x54a4 checks '_bfr' at +0, handle at +0x60 (Android's 168-byte layout).
- **Display surface already matches the stride:** boot #49 kernel log: `DRG SURF: backboardd create id 2 1125x2436
  fmt 0x42475241 bpe 4 bpr 4608 … size 11239424` (4608 x 2436 rounded to pages). Rows: gralloc allocates 2,464, the
  surface has 2,436.
- **Padding measured (TWRP 2026-11-02, commit 0401458, log `logs/twrp-gbuf-pad-1125x2436.log`, bench `7713f915…`):**
  every word outside 1125x2436 (rows 2436-2463 and columns 1125-1151; 98,028 words) set to a marker through a
  writable dma-buf mapping (all read back before the draw), then `glClear` (0x33333333) + the pattern draw with the
  last GL row left out (viewport 1125x2435), glFinish.
  - Rows 2436-2463: all 32,256 marker words kept. **The GPU wrote no row past 2435.**
  - The draw: nothing outside the 1125 columns (first run, draw only: all 65,772 column-padding words kept).
  - The clear: also writes **columns 1125-1135 of every row 0-2435** (26,796 words = 11 x 2436, all 33333333):
    the width rounded up to 1136 (a multiple of 16). Columns 1136-1151 kept.
  - Row 2435 (cleared, not drawn): 1125 of 1125 texels 33333333, so the clear went through this buffer; rows
    0-2434: all 2,739,375 texels the pattern.
  - So every GPU write stays inside 2,436 rows of 4,544 bytes, inside the iOS surface (2,436 rows x 4,608 bytes).
    **No GPU-only padding pages are needed after the surface.**
- **For iOS this means:** (1) display IOSurfaces need **4,608 bytes per row** (they have it) and their **2,436 rows
  suffice** (measured above; our gralloc may still report 2,464 aligned rows as Nokia's does; whether the driver
  accepts other pitches is not measured); (2) our gralloc answers 9, 15, 16, 22,
  Perform 9 (0) and 10 (IOSurface base); (3) our iOS KGSL layer answers GPUOBJ_IMPORT type 3 for a token fd that
  names an IOSurface with DrgGPU `surfaceMap`, and GPUOBJ_INFO for it.

## Library (libdrgeagl.dylib) design, to build next (padding measurement done 2026-11-02)
- Loaded into backboardd with DYLD_INSERT_LIBRARIES (0914). Lazy start on the first EAGL call: drg_elf_setup with
  `/usr/local/drgles/adreno` and our bionic layer (as the iOS bench), EGL display + an ES3 context per EAGLContext.
- ObjC (C IMPs through libobjc's runtime API): EAGLContext `initWithAPI:properties:`, `API`, `setParameter:to:`,
  `getMacroContextPrivate` (table: GL context at +0, the 63 functions of ca-selection.md §2.3 at their offsets,
  each makes the context current on the calling thread first), `attachImage:toCoreSurface:invertedRender:` and
  `texImageIOSurface:…` (EGLImage from the IOSurface as a gralloc buffer), `dealloc`.
- APPLE/EXT entry points Nokia lacks: fence → ES3 sync objects, FinishObjectAPPLE → glFinish, labels/markers and
  FramebufferParameteriAPPLE → no-ops; glGetString of an unknown enum (0x8a1e) → "" (never NULL).
- Fallback while the import is not there: render to a normal texture and copy into the IOSurface at flush (correct,
  slow), to bring up everything else first.

## Next kernel CI batch (not pushed yet)
- 0911: context-id fix + fault page diagnostics (ATS1PR translation, table walk, CPU page, first word of each).
  0914: AMFI dyld policy. Precheck 2026-11-02: every patch applies, 0 of 24 files failed. Not pushed.
- IOSurface import needs no new code: `DrgGPUUserClient::surfaceMap` (DRGPU_UC_SURFACE_MAP) has been in 0911 since
  boot #36 (prepare, IncoherentIOFlush, map at the same address in task and GPU). Not exercised on the phone yet.
- Also ruled out 2026-11-02: dirty zero lines from allocation (objAlloc zeroes, then IncoherentIOFlush = clean +
  invalidate to PoC).
