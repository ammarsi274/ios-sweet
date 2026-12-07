#!/bin/bash
# Phase 3: integrate the AIR Metal layer into /root/ext/mesa and build the softpipe host test (x86_64).
set -u
M=/root/ext/mesa
A=/root/ext/OneiOS/userland/metal-amd
F=/mnt/f/Nokia-HackiOs/ios-sweet/gpu/metal/fd-kgsl
B=/root/fdk/build-air-host




python3 -I /mnt/f/Nokia-HackiOs/scratch/fdk-air-integrate.py $M $A $F || exit 1
if [ ! -f $B/build.ninja ]; then
  meson setup $B $M --buildtype=debugoptimized -Dplatforms= -Dvulkan-drivers= -Dglx=disabled -Degl=disabled \
    -Dgbm=disabled -Dllvm=disabled -Dopengl=false -Dgles1=disabled -Dgles2=disabled -Dzstd=disabled \
    -Dexpat=disabled -Dvalgrind=disabled -Dlibunwind=disabled -Dvideo-codecs= -Dtools= -Dshader-cache=disabled \
    -Dgallium-drivers=softpipe -Dfdk-air=true -Dfdk-air-screen=none 2>&1 | tail -30 || exit 1
fi
ninja -k 0 -C $B src/gallium/targets/air-metal/air_metal_test src/compiler/air/air2nir 2>&1 | grep -v '^\[' | tail -60
ls -la $B/src/gallium/targets/air-metal/air_metal_test $B/src/compiler/air/air2nir
