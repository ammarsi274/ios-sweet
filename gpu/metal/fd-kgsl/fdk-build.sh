#!/bin/bash
# Cross-build Mesa freedreno Gallium (with the KGSL backend) for aarch64 Linux, static, for a TWRP test.
# usage: bash fdk-build.sh [configure|build]
set -e
MESA=/root/ext/mesa
B=/root/fdk/build-a64
mkdir -p /root/fdk
cat > /root/fdk/cross-a64.txt <<'EOF'
[binaries]
c = 'aarch64-linux-gnu-gcc'
cpp = 'aarch64-linux-gnu-g++'
ar = 'aarch64-linux-gnu-ar'
strip = 'aarch64-linux-gnu-strip'
pkg-config = '/bin/false'

[built-in options]
c_args = ['-I/mnt/f/Nokia-HackiOs/ios-sweet/gpu/metal/fd-kgsl/drm-standin']
cpp_args = ['-I/mnt/f/Nokia-HackiOs/ios-sweet/gpu/metal/fd-kgsl/drm-standin']
c_link_args = ['-static']
cpp_link_args = ['-static']

[host_machine]
system = 'linux'
cpu_family = 'aarch64'
cpu = 'cortex-a53'
endian = 'little'
EOF

case "${1:-configure}" in
configure)
  rm -rf "$B"
  cd "$MESA"
  meson setup "$B" --cross-file /root/fdk/cross-a64.txt \
    --buildtype=debugoptimized --default-library=static -Db_ndebug=false \
    --force-fallback-for=libdrm \
    -Dgallium-drivers=freedreno -Dvulkan-drivers= -Dfreedreno-kmds=msm,kgsl \
    -Dplatforms= -Dglx=disabled -Degl=disabled -Dgbm=disabled \
    -Dopengl=true -Dgles1=disabled -Dgles2=enabled \
    -Dllvm=disabled -Dvalgrind=disabled -Dlibunwind=disabled -Dlmsensors=disabled \
    -Dzstd=disabled -Dexpat=disabled -Dxmlconfig=disabled -Dperfetto=false \
    -Dgallium-va=disabled -Dgallium-rusticl=false -Dteflon=false \
    -Dbuild-tests=false -Dhtml-docs=disabled -Dspirv-tools=disabled \
    -Dmesa-clc=auto -Dandroid-libbacktrace=disabled 2>&1 | tail -60
  ;;
build)
  ninja -C "$B" "${@:2}" 2>&1 | tail -80
  ;;
esac
