#!/bin/bash
# Phase 3: the AIR Metal layer test for aarch64 Linux (static, for TWRP), its device on freedreno over KGSL
# (fdk_air_screen.c). Uses fdk-build.sh's cross file (/root/fdk/cross-a64.txt). Separate build dir.
set -u
M=/root/ext/mesa
B=/root/fdk/build-air-a64
python3 -I /mnt/f/Nokia-HackiOs/scratch/fdk-air-integrate.py $M /root/ext/OneiOS/userland/metal-amd \
  /mnt/f/Nokia-HackiOs/ios-sweet/gpu/metal/fd-kgsl || exit 1
if [ ! -f $B/build.ninja ]; then
  cd $M
  meson setup $B --cross-file /root/fdk/cross-a64.txt \
    --buildtype=debugoptimized --default-library=static -Db_ndebug=false \
    --force-fallback-for=libdrm \
    -Dgallium-drivers=freedreno,softpipe -Dvulkan-drivers= -Dfreedreno-kmds=msm,kgsl \
    -Dplatforms= -Dglx=disabled -Degl=disabled -Dgbm=disabled \
    -Dopengl=false -Dgles1=disabled -Dgles2=disabled -Dshader-cache=disabled -Dvideo-codecs= -Dtools= \
    -Dllvm=disabled -Dvalgrind=disabled -Dlibunwind=disabled -Dlmsensors=disabled \
    -Dzstd=disabled -Dexpat=disabled -Dxmlconfig=disabled -Dperfetto=false \
    -Dgallium-va=disabled -Dgallium-rusticl=false -Dteflon=false \
    -Dbuild-tests=false -Dhtml-docs=disabled -Dspirv-tools=disabled \
    -Dmesa-clc=auto -Dandroid-libbacktrace=disabled \
    -Dfdk-air=true -Dfdk-air-screen=freedreno > /root/fdk/air-a64-setup.log 2>&1 \
    || { tail -40 /root/fdk/air-a64-setup.log; exit 1; }
fi
date
ninja -k 0 -C $B src/gallium/targets/air-metal/air_metal_test 2>&1 | grep -v '^\[' | tail -80
date
f=$B/src/gallium/targets/air-metal/air_metal_test
ls -la $f && file $f && aarch64-linux-gnu-nm $f | grep -c ' T ' && aarch64-linux-gnu-nm $f | grep -E ' (fdk_air_screen_create|fd_drm_screen_create_renderonly|kgsl_bo_new|rwa_device_open)$'
