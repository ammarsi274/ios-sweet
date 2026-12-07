# fd-kgsl: Mesa freedreno on KGSL (Metal route C, phase 1)

Mesa's freedreno Gallium driver has no KGSL backend upstream. This adds one, so the a5xx driver
(Adreno 512) can run on `/dev/kgsl-3d0`: on Linux in TWRP, and later on iOS through DrgGPU
(`gpu/drgles/kgsl_ios.c` keeps the same ioctls). Plan: `drg/GPU-METAL-ROUTES.md`.

| File | What |
|---|---|
| `kgsl_priv.h` | structs, `fdk_ioctl/fdk_mmap` (iOS: `kgsl_ioctl/kgsl_mmap`) |
| `kgsl_device.c` | probe (DEVICE_INFO), GMEM base (prop 0x13), device funcs |
| `kgsl_pipe.c` | pipe = KGSL draw context; params; fence wait = WAITTIMESTAMP_CTXTID |
| `kgsl_bo.c` | bo = GPUOBJ_ALLOC + GPUOBJ_INFO; mmap off `id << 12`; free in `bo_close_handle` |
| `kgsl_ringbuffer_sp.c` | submit = GPU_COMMAND, one KGSL_CMDLIST_IB per ring; fence = returned timestamp |
| `drm-standin/xf86drm.h` | builds without libdrm (all DRM calls fail ENODEV; Mesa's `util/libdrm.h` underneath) |
| `fdk_renderonly_stub.c` | link stand-ins for renderonly (only reached with a renderonly screen; aborts) |
| `fdkgsl_test.c` | proof: screen, context, clear 64x64, triangle, readback, `/tmp/fdkgsl.ppm` |
| `mesa-5c23a0ad-integration.patch` | the Mesa tree diff (device probe, meson) |
| `fdk-integrate.py`, `fdk-build.sh`, `fdk-twrp.sh` | copy into Mesa, aarch64 static build, TWRP run |

Facts used (with sources):
- Ioctl numbers, flags and struct sizes: Mesa's `msm_kgsl.h` and Nokia's kernel header
  (`research/hmd-drg-kernel/msm_kgsl.h`) give identical values (scratch/fdk-abi.c, 2026-12-06).
- Context flags: Nokia's GLES driver on this phone used 0x001088d2 (`drg/gpu-research/TWRP-MEASURED.md`);
  here minus USER_GENERATED_TS, so the kernel assigns timestamps (KGSL; DrgGPU::submit does the same).
- chip_id 0x05010200 -> gpu_id 512 (Turnip's formula); GMEM 0x44000 at 0x100000 (prop 0x13).

iOS build (phase 2, `ios/`; WSL, no SDK). Steps:
1. `bash ios/ios-probe.sh` builds the header sysroot `/root/fdk/ios-sysroot` from Apple open-source releases plus
   `ios/sysroot-extra` (`mk-ios-sysroot.sh`), then compiles the C/C++ probes.
2. `bash ios/fdk-build-ios.sh configure` makes the link stubs from the phone's iOS 27 dyld cache (`mk-ios-tbd.py`)
   and configures Mesa for darwin/ios.
3. `ninja -C /root/fdk/build-ios src/gallium/drivers/freedreno/fdkgsl_test` builds Mesa. Its own final link fails
   on `kgsl_open`/`kgsl_close`; that is expected.
4. `bash ios/fdk-drgles-objs.sh && bash ios/fdk-link-ios.sh` links with gpu/drgles/kgsl_ios.c and checks the result.
   The output is `/root/fdk/ios-out/fdkgsl_test`.

`ios-standin/linux/` holds the Linux UAPI type/ioctl headers that the iOS build needs.

The scripts use the working paths `/mnt/f/Nokia-HackiOs/scratch/...` and `/root/...`. Details are in
drg/GPU-METAL-ROUTES.md, "Phase 2 build".

Metal layer (phase 3, `air/`). OneiOS's `userland/metal-amd/air` (MIT, from Jesvi-iOS) has three parts: an AIR
bitcode→NIR frontend, `air_metal.c` (Metal on Gallium) and its test. Here its radeonsi screen is replaced by
freedreno on KGSL:
- `fdk_air_screen.c/.h`: `fdk_air_screen_create()` opens `/dev/kgsl-3d0` (`FDK_KGSL_PATH`), or `kgsl_open()` on iOS,
  then builds the screen the way `fdkgsl_test` does.
- `fdk-air-integrate.py` copies the layer into Mesa and adds the options `-Dfdk-air` and `-Dfdk-air-screen=none|freedreno`
  (both off by default). It also adds the `FDK_AIR_FREEDRENO` branch to `rwa_device_open` and ports two changes
  from OneiOS's Mesa cecc0e9 to 5c23a0ad:
  - `nir_split_var_copies` is removed. `nir_copy_deref` splits copies as it builds them, and `nir_validate`
    allows only vector/scalar copies.
  - The `.mode` init on `nir_parameter` is dropped. The type is now `nir_parameter_mode`, the old value already
    truncated to 0, and vtn leaves it at 0 too.
- `air-metal.meson.build` is the target: a static `fdkair` library plus `air_metal_test`.
- Host proof (x86_64, softpipe): `bash air/air-host-build.sh && bash air/air-host-check.sh`. It runs OneiOS's
  seven host checks (one has two parts), with the same commands and expected strings; their script is not run.
  2026-12-07: 8/8 PASS (frontend, compute ×2, render, argbufs ×2 with draw-argbuf "0 of 20 checks failed", surface, no-gpu).
- iOS build: `bash air/air-ios-build.sh` (phase-2 toolchain, then the drgles link). Output `/root/fdk/ios-out/air_metal_test`: arm64, signed, minos 16.0, ARMv8.0 only, links only against iOS 27 exports. Not run yet.
- aarch64 TWRP build: `bash air/air-a64-build.sh` (freedreno and softpipe, `-Dfdk-air-screen=freedreno`). It links
  phase 1's `fdk_renderonly_stub.c`. Built 2026-12-07 (static, 10.2 MB stripped). Run it with `bash air/air-twrp.sh`
  in TWRP. 2026-12-07 on the real Adreno 512 ("FD512"): compute, render and draw-argbuf (0 of 20 failed) all PASS. One fix was needed: on a5xx the freedreno build passes slot 0 without the Panfrost user_buffer, because freedreno ignores buffer_offset on a user_buffer constbuf.

Build (WSL): `bash fdk-build.sh configure && bash fdk-build.sh build src/gallium/drivers/freedreno/fdkgsl_test`
after `python3 -I fdk-integrate.py /root/ext/mesa <this dir>`.
