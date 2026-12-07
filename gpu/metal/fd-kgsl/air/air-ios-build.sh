#!/bin/bash
# Phase 3 on iOS: the AIR Metal layer + its test, freedreno on KGSL through drgles kgsl_ios.c (DrgGPU), as an
# iOS arm64 Mach-O. Phase-2 toolchain: /root/fdk/cross-ios.txt (fdk-build-ios.sh), header sysroot and dyld-cache
# link stubs in /root/fdk/ios-sysroot, drgles objects in /root/fdk/drgles-ios (fdk-drgles-objs.sh).
# usage: bash air-ios-build.sh [configure|build|link]   (no argument: all three)
set -u
M=/root/ext/mesa
B=/root/fdk/build-air-ios
R=/root/fdk/ios-sysroot
L=$R/usr/lib
OUT=/root/fdk/ios-out
export PATH=/root/fdk/iosbin:$PATH
T=src/gallium/targets/air-metal/air_metal_test
step=${1:-all}
if [ $step = configure ] || [ $step = all ]; then
  python3 -I /mnt/f/Nokia-HackiOs/scratch/fdk-air-integrate.py $M /root/ext/OneiOS/userland/metal-amd \
    /mnt/f/Nokia-HackiOs/ios-sweet/gpu/metal/fd-kgsl || exit 1
  ls $L/IOKit.tbd >/dev/null || python3 -I /mnt/f/Nokia-HackiOs/scratch/sym/mk-ios-tbd.py $L | cut -c1-120
  ls /root/fdk/drgles-ios/kgsl_ios.c.o >/dev/null || bash /mnt/f/Nokia-HackiOs/scratch/fdk-drgles-objs.sh
  rm -rf $B; cd $M
  meson setup $B --cross-file /root/fdk/cross-ios.txt \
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
    -Dfdk-air=true -Dfdk-air-screen=freedreno > /root/fdk/air-ios-setup.log 2>&1 \
    || { tail -40 /root/fdk/air-ios-setup.log; exit 1; }
  echo configured
fi
if [ $step = build ] || [ $step = all ]; then
  date
  # meson's own final link fails on kgsl_open (drgles provides it at our link); everything before it must build
  ninja -k 0 -C $B $T 2>&1 | grep -v '^\[' | grep -E 'error|FAILED|undefined|Undefined|warning: .*implicit' | head -60
  date
fi
if [ $step = link ] || [ $step = all ]; then
  set -e
  mkdir -p $OUT; cd $B
  cmd=$(ninja -t commands $T | tail -1)
  case "$cmd" in *" -o $T "*) ;; *) echo "unexpected link command: ${cmd:0:200}" >&2; exit 1;; esac
  eval "$cmd /root/fdk/drgles-ios/*.o $L/IOKit.tbd $L/IOSurface.tbd $L/CoreFoundation.tbd -Wl,-adhoc_codesign -Wl,-dead_strip"
  F=$OUT/air_metal_test
  cp $T $F
  llvm-otool-21 -L $F
  llvm-otool-21 -hv $F | grep -q 'ARM64 *ALL' || { echo "error: not plain arm64" >&2; exit 1; }
  llvm-otool-21 -l $F | grep -q LC_MAIN || { echo "error: no LC_MAIN" >&2; exit 1; }
  llvm-otool-21 -l $F | grep -q LC_CODE_SIGNATURE || { echo "error: not signed" >&2; exit 1; }
  llvm-otool-21 -l $F | grep -A4 LC_BUILD_VERSION | grep -q 'minos 16.0' || { echo "error: not iOS 16" >&2; exit 1; }
  PATH=/usr/lib/llvm-21/bin:$PATH MIN_LINES=1000 bash /mnt/f/Nokia-HackiOs/ios-sweet/tools/check-armv80.sh $F
  llvm-nm-21 $F | grep -E ' T _(fdk_air_screen_create|fd_drm_screen_create_renderonly|kgsl_open|kgsl_bo_new|rwa_device_open)$'
  ls -l $F; sha256sum $F
fi
