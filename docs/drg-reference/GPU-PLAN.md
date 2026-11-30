# DRG GPU plan: iOS 16 drawing on the Nokia's Adreno 512 (measured; "509" in this first draft was wrong)

Written 2026-10-28 after boot #31 (touch, full-screen scaling working; no blur, laggy: everything is drawn by the CPU at 614 MHz).
Goal: iOS's UI (CoreAnimation in backboardd and apps) renders on the **Adreno 509** instead of the CPU.
Rules as always: Nokia-specific or Apple-specific code and data, otherwise our own code; measured numbers only; each step tested before the next.

## 1. What iOS 16 has (measured in the r10 image's shared cache, 2026-10-28)

CoreAnimation (`QuartzCore`) has one renderer (`CA::OGL`, 1,605 symbols) with four back-ends:

| Back-end | Symbols | Used for |
|---|---|---|
| `CA::OGL::MetalContext` | 329 | iPhones: Apple GPU through Metal |
| **`CA::OGL::GLESContext`** | 64 | **OpenGL ES**: still compiled into iOS 16 |
| `CA::OGL::GLContext` | 63 | desktop OpenGL variant |
| `CA::OGL::SWContext` | 41 | software, what the Nokia uses today |

Related strings in QuartzCore: `CA_ENABLE_OGL`, `com.apple.coreanimation.CARenderOGL`, `CA::OGL::GLESImage`, `com.apple.coreanimation.EAGLServer`.

The OpenGL ES stack is in the image too: `OpenGLES.framework`, `GLEngine`, `libGLImage`, `libGLProgrammability`, `libGFXShared`,
`libCoreVMClient`/`libCVMSPluginSupport` (shader JIT), plus the renderer plug-in `System/Library/Extensions/AppleMetalGLRenderer.bundle`
(OpenGL on top of Metal on iPhones). Apple's own GPU driver is `AGXMetalA11.bundle` + `AGXCompilerCore` (Apple GPU only).
Kernel interfaces the stack expects: `IOAccelerator` (917 symbols) / `IOGPU` (1,174), `IOSurface`, `IOSurfaceAccelerator`.

**Consequence:** we do not need Metal. If iOS gets a working **OpenGL ES** that drives the Adreno, CoreAnimation can render with
`GLESContext`. Writing a Metal driver for a non-Apple GPU is out of scope.

## 2. The three layers to build

### Layer 1: Adreno 509 kernel driver in XNU (Nokia hardware, Qualcomm's KGSL as reference)
Reference: HMD's DRG kernel `drivers/gpu/msm/` (KGSL: adreno.c, adreno_a5xx.c, kgsl_iommu.c, adreno_ringbuffer.c, ...),
values from this phone's device tree (`qcom,kgsl-3d0`, GPU clock controller, GPU SMMU, power levels).
- **Power**: GPU rails (RPM resources: our RPM client from the touch work extends to them), GDSCs (GPU CX / GX), clocks (GPU clock controller,
  `gfx3d` frequency table from the device tree).
- **Firmware**: the Adreno microcode (`a530_pm4.fw`, `a530_pfp.fw`, GPMU) and the **zap shader** that takes the GPU out of secure mode,
  loaded through TrustZone (SCM calls) on a5xx. Files come from this phone's own vendor partition (read with TWRP, kept out of git).
- **GPU MMU** (ARM SMMU for the GPU), **ringbuffer** and CP init, **interrupts** (GIC SPI from the device tree), fences.
- **User interface**: an IOKit user client exposing what KGSL exposes to its userland (allocate GPU memory, map, submit command
  streams, wait on timestamps), plus import/export of **IOSurfaces** so the GPU can draw into the surfaces backboardd presents.
- Gate: a kernel self-test that clears and blits into an IOSurface with the GPU, verified pixel by pixel.

### Layer 2: OpenGL ES driver in userland (two candidates, decision needed)
- **2A (Nokia's own driver, fits the rules):** the phone's Android vendor partition ships Qualcomm's Adreno OpenGL ES driver
  (`libGLESv2_adreno.so`, `libgsl.so`, ...). It is an Android ELF built against bionic. To run it under iOS: our own ELF loader +
  a bionic compatibility layer + a `/dev/kgsl-3d0` ioctl shim onto Layer 1. All glue is our code; the GPU driver is Nokia's.
  Hard parts: ELF/TLS/linker emulation on Darwin, pthread/bionic ABI differences, Qualcomm's ioctl set.
- **2B (Mesa freedreno):** open-source Adreno 5xx OpenGL ES 3.x driver, rebuilt as Mach-O for iOS with a winsys onto Layer 1.
  Cleaner to build, but **third-party code: needs your explicit OK** under the project rules.
- Gate: an offscreen GLES test program on the phone draws a triangle and a textured quad into an IOSurface, checked against the CPU.

### Layer 3: plugging it into iOS
- **3A**: implement the `GLEngine` renderer plug-in interface (the slot `AppleMetalGLRenderer.bundle` fills) on top of Layer 2, so Apple's
  own `OpenGLES.framework`/`EAGL` drive the Adreno. Needs the plug-in ABI reverse-engineered from the shared cache (exports and
  how GLEngine loads and calls it).
- **3B**: provide the `EAGLContext`/`CAEAGLLayer` side that `CA::OGL::GLESContext` needs directly, backed by Layer 2.
- Then make backboardd choose `GLESContext` (measure what `CA_ENABLE_OGL` and the context selection code do; a defaults/env setting
  in the root image if possible, a kernel-side capability report otherwise).
- Gate: the home screen renders through `GLESContext`: CPU use per frame and frame rate measured against today's software path.

## 3. Order, gates and what each costs

| Step | Work | Where | CI | Gate (measured) |
|---|---|---|---|---|
| G0 | Offline: how CoreAnimation picks GLESContext; GLEngine plug-in ABI; which IOKit classes/selectors OpenGLES.framework opens | PC, shared cache | no | written findings |
| G1 | Read-only GPU probe in the shim: GPU clocks/GDSCs/rails state, chip ID register | shim | no | Adreno 509 ID read |
| G2 | Power the GPU (RPM rails, GDSCs, clocks), load microcode + zap shader, CP init, a ringbuffer NOP | shim first | no | CP runs a NOP, ring idles |
| G3 | XNU GPU driver + user client + IOSurface import | kernel | 1 build | self-test blit verified |
| G4 | Userland GLES driver (2A or 2B) | userland | maybe 1 (iOS build) | GLES test image verified |
| G5 | Plug into OpenGLES/EAGL (3A or 3B), switch CoreAnimation | userland + root image | no/1 | home screen on the GPU |
| G6 | Tune: frequency scaling, blur/filters, memory | all | batched | fps, CPU %, temperature |

Expect weeks of work, with the hardest unknowns early (zap shader through TrustZone in G2, the plug-in ABI in G0/G5), so a dead end shows up
before large code is written.

## 4. Decisions needed from you
1. Layer 2: **2A** (Nokia's own Adreno driver through our own loader) or **2B** (Mesa freedreno, third-party). My suggestion: start G0–G3,
   which both share, and decide 2A/2B with G0's findings in hand.
2. CI budget for G3 (one kernel build) and possibly one iOS userland build in G4.

## 5. Until the GPU works (in parallel, already planned)
- CPU clock: OSM + CPRh port in the shim (614 MHz → Gold cluster top speed, ~3x faster CPU drawing).
- Display controller (MDP) composition and scaling: removes the per-frame CPU blend/scale; also useful later as the GPU's scan-out.
- Panel refresh `drgfb_hz` above 10 once the CPU is faster (boot argument, no CI).
