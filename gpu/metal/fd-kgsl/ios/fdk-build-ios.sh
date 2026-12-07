#!/bin/bash
# Cross-build Mesa freedreno Gallium (with the KGSL backend) for iOS arm64 (Nokia 6.1 Plus, iOS 27):
# clang-21 + ld64.lld against the header sysroot from mk-ios-sysroot.sh and link stubs from the
# phone's dyld cache (sym/mk-ios-tbd.py). Same Mesa options as the phase-1 aarch64 Linux build.
# usage: bash fdk-build-ios.sh [configure|build [targets...]]
set -e
MESA=/root/ext/mesa
B=/root/fdk/build-ios
R=/root/fdk/ios-sysroot
STANDIN=/mnt/f/Nokia-HackiOs/ios-sweet/gpu/metal/fd-kgsl/drm-standin
IOSSTANDIN=/mnt/f/Nokia-HackiOs/ios-sweet/gpu/metal/fd-kgsl/ios-standin
# clang -fuse-ld=lld on a Darwin target runs "ld64.lld"
mkdir -p /root/fdk/iosbin
ln -sf /usr/bin/ld64.lld-21 /root/fdk/iosbin/ld64.lld
export PATH=/root/fdk/iosbin:$PATH
cat > /root/fdk/cross-ios.txt <<EOF
[binaries]
c = ['clang-21', '--target=arm64-apple-ios16.0', '-isysroot', '$R']
cpp = ['clang++-21', '--target=arm64-apple-ios16.0', '-isysroot', '$R', '-nostdinc++', '-isystem', '$R/usr/include/c++/v1']
objc = ['clang-21', '--target=arm64-apple-ios16.0', '-isysroot', '$R']
ar = 'llvm-ar-21'
strip = 'llvm-strip-21'
ranlib = 'llvm-ranlib-21'
pkg-config = '/bin/false'

[built-in options]
c_args = ['-I$STANDIN', '-I$IOSSTANDIN', '-Wno-nullability-completeness', '-Wno-availability']
cpp_args = ['-I$STANDIN', '-I$IOSSTANDIN', '-Wno-nullability-completeness', '-Wno-availability']
c_link_args = ['-fuse-ld=lld']
cpp_link_args = ['-fuse-ld=lld']
objc_args = ['-I$STANDIN', '-I$IOSSTANDIN', '-Wno-nullability-completeness', '-Wno-availability']
objc_link_args = ['-fuse-ld=lld']

[host_machine]
system = 'darwin'
subsystem = 'ios'
kernel = 'xnu'
cpu_family = 'aarch64'
cpu = 'arm64'
endian = 'little'
EOF

case "${1:-configure}" in
configure)
  # link stubs from the phone's dyld cache (mk-ios-sysroot.sh recreates the sysroot without them)
  python3 -I /mnt/f/Nokia-HackiOs/scratch/sym/mk-ios-tbd.py "$R/usr/lib" | cut -c1-120
  rm -rf "$B"
  cd "$MESA"
  meson setup "$B" --cross-file /root/fdk/cross-ios.txt \
    --buildtype=debugoptimized --default-library=static -Db_ndebug=false \
    --force-fallback-for=libdrm \
    -Dgallium-drivers=freedreno -Dvulkan-drivers= -Dfreedreno-kmds=msm,kgsl \
    -Dplatforms= -Dglx=disabled -Degl=disabled -Dgbm=disabled \
    -Dopengl=true -Dgles1=disabled -Dgles2=enabled \
    -Dllvm=disabled -Dvalgrind=disabled -Dlibunwind=disabled -Dlmsensors=disabled \
    -Dzstd=disabled -Dexpat=disabled -Dxmlconfig=disabled -Dperfetto=false \
    -Dgallium-va=disabled -Dgallium-rusticl=false -Dteflon=false \
    -Dbuild-tests=false -Dhtml-docs=disabled -Dspirv-tools=disabled \
    -Dmesa-clc=auto -Dandroid-libbacktrace=disabled 2>&1 | tail -70
  ;;
build)
  ninja -C "$B" "${@:2}" 2>&1 | tail -80
  ;;
esac
