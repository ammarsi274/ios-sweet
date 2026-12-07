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

Build (WSL): `bash fdk-build.sh configure && bash fdk-build.sh build src/gallium/drivers/freedreno/fdkgsl_test`
after `python3 -I fdk-integrate.py /root/ext/mesa <this dir>`.
