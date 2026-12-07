# Metal device discovery on iOS 27 (Metal route C, phase 4)

Everything here was read in the Nokia's own iOS 27 dyld shared cache (WSL `/root/dsc27r`, out of git). The symbol index
is `/root/dsc27r-syms.pkl`. Addresses are unslid. Tools in this folder:
- `dis3.py`: disassembly, with C strings, CFStrings and selrefs named.
- `symgrep.py`: symbols of one image.
- `strimg.py`: which images hold a string.
- `xref.py`: adrp+add references to an address.

They run with `python3 -I`.

## What `MTLCreateSystemDefaultDevice` does (Metal 0x1a5afe000)

1. `-[MTLIOAccelServiceGlobalContext init]` (0x1a5b3d440) calls `IOServiceMatching("IOAcceleratorES")`, then
   `IOServiceGetMatchingServices`. It handles every service returned.
2. For each service, `getMetalPluginClassForService` (0x1a5b3d750):
   - reads `MetalPluginName`, which must be a CFString;
   - builds `"%s/%s.bundle"` with `/System/Library/Extensions` and checks it with `stat` and
     `_dyld_shared_cache_contains_path`;
   - loads it with `+[NSBundle bundleWithPath:]`;
   - reads `MetalPluginClassName`, then calls `-classNamed:` (falling back to `-principalClass`);
   - requires `isSubclassOfClass:` `_MTLDevice`.

   `MTL_INTERNAL_BUNDLE` (an "%sInternal" name) is honoured on internal builds only.
3. `-[MTLIOAccelServiceDescriptor initWithAcceleratorPort:deviceClass:]` goes into the array.
4. `processPendingCreateIOAccelServiceRequests` (0x1a5b3e4e4) runs `objc_alloc(deviceClass)`, then
   `-initWithAcceleratorPort:` (`-[_MTLDevice initWithAcceleratorPort:]` 0x1a5c383c0). If the result is nil it
   is skipped (`cbz` at Metal+0x40540); otherwise `_MTLAddDevice` takes it.

This agrees with OneiOS's docs for 24A446 and 20F66 and with Jesvi-iOS's plug-in (`redwoodmetal.m`,
`metal_plugin.plist` with `NSPrincipalClass` for the `principalClass` road).

## Who else looks at `IOAcceleratorES` (strimg.py over the whole cache)

| Image | Use |
|---|---|
| Metal | discovery above |
| QuartzCore | `__CAMetalContextCreate_block_invoke` (0x1846ba5b4, dispatch_once): up to 300 tries of `IOServiceGetMatchingServices("IOAcceleratorES")` with a `usleep` between them, then `MTLCreateSystemDefaultDevice`. On our boots this was the ~30 s wait ending in CPU composition (0 found, ca-selection.md). |
| OpenGLES | `eagl_init` (+0x1b4), `EAGLMemoryNotificationRecycling`. `IOGLESBundleName` is read in libGFXShared. |
| IOAccelMemoryInfo, SceneKit, SpriteKit, VFX | apps' own use |
| DVTInstrumentsFoundation, GPUTools*, GPURawCounter, ConditionInducer | developer tools |

Other strings: `MetalPluginName` is also in IOGPU, AGXGPURawCounter* and GPU tools; `MetalPluginClassName` only in
IOGPU and Metal. `AGXAccelerator` is in QuartzCore, HangTracer, PerformanceControlKit, MetalTools, MPSGraph and others.

## Our kernel today

DrgGPU (patch 0911) is a plain `IOService` with `DrgGPUUserClient` (type 0, Nokia's KGSL calls). There is no
`IOAcceleratorES` class: backboardd found none on every boot, 302 lookups (ca-selection.md). Apple's IOGPUFamily
is not in our kernel.

## Design (built with phase 6's single kernel batch; nothing written yet)

- **Kernel**, as Jesvi-iOS's kernel did beside its `RedwoodGPU`:
  - a class named `IOAcceleratorES : IOService`, a name only (Metal matches by class name);
  - `DrgMetalAccelerator : IOAcceleratorES`, published as DrgGPU's child, with `MetalPluginName` =
    `DrgMetal` and `MetalPluginClassName` = `DrgMetalDevice`;
  - no user client of its own: `newUserClient` refuses. Jesvi measured that Apple's type 1 open of IOGPU is
    unsupported, and the device talks to DrgGPU directly;
  - boot-arg `drgmetal=0` does not publish it.
- **Userland**: `/System/Library/Extensions/DrgMetal.bundle`. Its `Info.plist` has `CFBundleExecutable` `DrgMetal` and
  `NSPrincipalClass` `DrgMetalDevice`. The executable is Jesvi's plug-in (OneiOS `redwoodmetal.m`) on our AIR layer
  (phase 3, `fd-kgsl/air`, built for iOS) and kgsl_ios.c to DrgGPU.
- **Safety:** `-initWithAcceleratorPort:` returns nil in processes not yet proven, backboardd first. Metal skips a nil
  device, and CoreAnimation then composites on the CPU as now, minus the 30 s wait. This stays until phase 5
  proves what `CA::OGL::MetalContext` needs. (Jesvi's render server crashed on its Metal at start, cause unknown;
  OneiOS keeps backboardd off its Metal by default.)

## Open, for phases 5 and 6

- Sandbox: may PosterBoard and apps open `DrgGPUUserClient`? OneiOS names its classes `AGXAccelerator` /
  `AGXDeviceUserClient` because Apple's profiles grant those names (both strings are in CoreFoundation).
- Code signing and library validation of the bundle in our root image.
- OpenGLES `eagl_init` with an accelerator that has no `IOGLESBundleName`: not read yet.
