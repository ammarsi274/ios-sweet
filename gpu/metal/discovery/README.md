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

## Phase 5: what CoreAnimation's compositor asks of the device (QuartzCore 0x1842d4000)

All addresses are iOS 27 cache addresses. Read with `selcalls.py`, `blcallers.py`, `fieldscan.py` and `dis3.py`.

**Capabilities come from one plug-in method.** `CA::OGL::new_metal_context` (0x18447ae44) asks the device the following
and stores each answer as a bit in the context (`+0xe2c`, `+0x10f8`):
- `supportsFamily:` for 1001, 1002, 1003, 1004, 1005, 1007 and 1009 (Apple1 to Apple9);
- `supportsTileShaders` (bit 0x20000), `supportsSIMDGroup`, `supportsSIMDShuffleAndFill`, `supportsSIMDReduction`,
  `supportsNativeHardwareFP16`, `supportsRasterOrderGroups`;
- `supportsYCBCRFormats12`, `supportsYCBCRPackedFormats12`, `supportsCorrectTextureUsageBits`, `supportsDestination:`
  and `supportsMemorylessRenderTargets`.

The plug-in defines none of these, so Metal's base `_MTLDevice` answers:
- `-supportsFamily:` searches the family array at `+0x250`. `-initGPUFamilySupport` fills that array with
  `getSupportedFamilies([self featureProfile])` (Metal 0x1a5b40b30).
- `-supportsX` is `[self->+0x270 familySupportsX]`. That object is `_MTLDeviceFeatureQueries`, built by
  `-initFeatureQueries` from `featureProfile` too. Each `familySupportsX` is one `supportsFamily:` call.

The plug-in's `featureProfile` is 1. `getSupportedFamilies` is a jump table over profiles 0 to 13 whose cases
fall through, so a higher profile adds families:

| profile | adds | so the device has |
|---|---|---|
| 0 | 1001, 3001 | Apple1, Common1 |
| **1** | **1002** | **Apple1, Apple2, Common1 (the plug-in's answer)** |
| 4 | 1003, 3002 | adds Apple3 and Common2 |
| 5 | 1004 | adds Apple4 |
| 6 | 1005, 3003 | adds Apple5 and Common3 |
| 7 | 1006, then 5001 for new-SDK programs | adds Apple6 and Metal3 |

`_MTLDeviceFeatureQueries` tests these families, so on profile 1 CA reads:

| query | family tested | answer |
|---|---|---|
| `familySupportsMemorylessRenderTargets` | Apple1 | **YES** |
| `familySupportsTileShaders` | Apple4 | NO |
| `familySupportsNativeHardwareFP16` | Apple4 | NO |
| `familySupportsRasterOrderGroups` | Apple4 | NO |
| `familySupportsSIMDGroup` | Apple6 | NO |
| `familySupportsYCBCRFormats12` | Apple6 | NO |
| `familySupportsSIMDReduction` | Apple7 | NO |
| `familySupportsYCBCRPackedFormats12` | Apple7 | NO |
| `familySupportsSIMDShuffleAndFill` | Apple8 | NO |

**Tile shading.** `tile_simd_blur_surface`, `tile_downsample_surface` and the tile luma paths are virtual. The base
`CA::OGL::Context` versions return 0 (0x184560a34), and `MetalContext` overrides them. `load_pipeline` and
`load_pipeline_state` check each pipeline's family against the same `supportsFamily:` before building it. Proven: the
device answers NO to tile shaders, and CA stores that as bit 17 (0x20000) of `+0xe2c`. Nothing reads bit 17 back:
- 56 places load `+0xe2c` (`fieldscan.py ... 0xe2c w`), and `bitwin.py` reads the next 12 instructions of each.
- They test bits 0, 1, 2, 4, 6, 7, 8, 19 and 20. Bit 17 appears only in `and #0xfffdffff`, which is
  `new_metal_context` clearing it before storing the answer.
- The 11 64-bit loads of `+0xe28` are in CAProcessMonitor and CAFlipBook code, not MetalContext.

So the tile paths are not gated by this answer. They gate on surface flags, which come from the caller, not from the
GPU's answers:
- **Flags:** `create_surface_with_properties` (0x1843e9d54) sets a surface's flag word `+0x64` to the requested
  features AND a fixed mask. The mask is 0x06bfdedf, or 0x04bfdedf without Apple7. Bit 13 is replaced by the
  memoryless setting.
- **The tile bits are always allowed:** bit 14 (`+0x65` bit 6, the downsample gate) and bit 3 pass the mask
  whatever the GPU answered.

**`tile_downsample_surface` (0x1844360dc) is safe on our device:**
- It needs an open render encoder, then those two flags. Then it calls `get_tile_pipeline`.
- Next it asks the encoder for `tileWidth` × `tileHeight`. When that is 0 it returns false (0x1844361f4), and
  `create_blur_surface_internal` downsamples the ordinary way.
- The plug-in answers `tileWidth` and `tileHeight` with 0 (`redwoodmetal.m` 8506).

**`get_tile_pipeline` (0x184436334) cannot crash:**
- It calls `newRenderPipelineStateWithTileDescriptor:options:reflection:error:`. The plug-in does not define it.
- Metal's base `_MTLDevice` version (0x1a5c3c580) returns nil with an NSError and does not throw.
- CA checks for nil (0x184436530).

**`tile_simd_blur_surface` (0x1844bd064) has no tile-size check:**
- It passes the pipeline, which can be nil, to `setRenderPipelineState:`, then calls `setTileTexture:`,
  `setTileBytes:` and the tile dispatch.
- On the plug-in that means a nil pipeline is stored and every tile binding and dispatch is dropped, with one
  warning (`redwoodNoTileShading`). That is not a crash, but the blur pass would not run, so the blur would look
  wrong.
- **It is reached, through a vtable** (`ptrscan.py`, `vcalls.py`, `slotsym.py`):
  - `BlurState::tile_simd_blur` is slot 11 (vptr offset 0x48) of `BlurState`'s vtable. `BlurStateCompute` puts
    its compute-pass version in the same slot.
  - `create_blur_surface_internal` calls slot 11 twice in its SIMD blur loop (0x1843e02ec and 0x1843e031c),
    once horizontally and once vertically.
- **The class:** `create_blur_surface_internal` gives the new blur state `BlurStateCompute`'s vtable
  (0x1843deec4) only when all three hold:
  - `MetalContext::get(43)` is true; that is `+0xe2c` bit 22, a SIMD-group answer;
  - `MetalContext::get(41)` is true; that is `+0xe2c` bit 3, `supportsFamily(Apple4)`;
  - the global byte at 0x1edeca6d9 is clear.

  On profile 1 both answers are NO, so the state stays a plain `BlurState`, and slot 11 is the tile blur.
- **When the loop runs:** the SIMD loop runs when `w28` is 0. That happens when the blur parameters have flag bit 3
  set (`[x19+0x58]`), or when the source surface's flags have bits 0x30 set (0x1843deba0). Otherwise CA sets `w28`
  to 1 (0x1843ded78) and takes a path that skips the loop.
- **So, on our device:** a blur with either of those conditions runs a tile pass that the plug-in drops. That blur
  would look wrong, with no crash. Which lock-screen blurs meet the conditions is not known.
- **Options, none chosen:**
  1. The plug-in claims Apple4 and SIMD-group so CA picks compute blur, while still answering
     `supportsTileShaders` NO itself. But Apple4 also turns on CA's Apple4 pipelines, and the compute blur needs
     SIMD-group operations in our AIR→NIR layer on the a5xx, which is not tested.
  2. The plug-in runs the dropped tile pass as an ordinary render pass, which needs knowledge of CA's tile blur
     function.
  3. Accept the wrong-looking blur for the first boot and look at it on screen.

  **Chosen (2026-12-07, user):** option 3. The first boot keeps profile 1 and the plug-in as it is. On screen, look for
  wrong blurs, and in the log look for the `redwoodNoTileShading` warning. It is printed once, so it shows whether the
  tile blur ran at all.

**Memoryless is on.** CA turns memoryless attachments on when the device says YES, unless the environment has
`CA_ENABLE_MEMORYLESS=0` (0x18447b434). The plug-in ignores the storage mode and gives every texture real memory,
which reports Shared. This works, at a cost in memory. `CA_ENABLE_MEMORYLESS=0` in backboardd's environment is the
switch if it does not.

**IOSurface textures.** CA's `newTextureWithDescriptor:iosurface:plane:` calls are in `get_surface`, `copy_surface`,
`update_surface`, `alloc_destination_texture` (the display target) and `create_surface_from_iosurface`.
- **Today:** the plug-in copies the surface into a texture of its own and writes it back after drawing
  (`redwoodmetal.m` `force_copy`).
- **In-place import exists in the AIR layer:** the surface ID goes where Linux passes a dma-buf fd, through
  `resource_from_handle` (`WINSYS_HANDLE_TYPE_FD`) to `fd_bo_from_dmabuf`.
- **Our KGSL backend has no `bo_from_dmabuf`** (`fd-kgsl/kgsl_device.c`). `fd_bo_from_dmabuf` would call a NULL
  pointer, which is a crash if anything takes that path. The hook to add calls GPUOBJ_IMPORT with the token
  `kgsl_ios_surface_fd(id)`, and `kgsl_ios.c` already serves that token through DrgGPU's surface map. Then the
  plug-in would choose import over copy. Until both exist, copy stays.

**Selectors whose plug-in answer is wrong or empty:**

| selector | CA function | plug-in | consequence |
|---|---|---|---|
| `encodeSignalEvent:value:`, `encodeWaitForEvent:value:` | `SharedEvent::encode_all`, `shared_event_submit` | no-op | CA's cross-queue ordering is not enforced |
| `newSharedEventWithMachPort:` | `discover_shared_event` | base `_MTLDevice` only | nil |
| `newHeapWithDescriptor:` | `update_surface_heap` | returns nil | CA allocates without a heap |
| `newResourceGroupFromResources:count:`, `encodeCacheHint*` | `mark_cache_drop_hints` | nil or not implemented | hints only |
| `setTileBytes:`, `dispatchThreadsPerTile:` | tile paths | refused | not reached (tile shaders NO) |

**The poster stack** (PosterBoard, PosterKit, PosterUIFoundation, PosterLegibilityKit, WallpaperKit, CoverSheet, and the
clock, emoji, gradient and photos posters; `selcalls.py` then `selgap.py` per image) calls little Metal of its own:
- `newCommandQueue`: Metal's base class forwards it to `newCommandQueueWithDescriptor:`, which the plug-in defines;
- `commandBuffer`, `commit`, `waitUntilCompleted` and `addCompletedHandler:`;
- `newTextureWithDescriptor:iosurface:plane:` (PosterUIFoundation);
- `replaceRegion:...` (ClockPoster);
- `familyName` and `vendorName`.

Everything else it draws goes through CoreAnimation, so it adds no gap beyond those above.

## Open, for phases 5 and 6

- Sandbox: may PosterBoard and apps open `DrgGPUUserClient`? OneiOS names its classes `AGXAccelerator` /
  `AGXDeviceUserClient` because Apple's profiles grant those names (both strings are in CoreFoundation).
- Code signing and library validation of the bundle in our root image.
- OpenGLES `eagl_init` with an accelerator that has no `IOGLESBundleName`: not read yet.
