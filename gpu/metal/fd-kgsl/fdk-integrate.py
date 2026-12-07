#!/usr/bin/env python3
# Patch the freedreno KGSL backend (ios-sweet/gpu/metal/fd-kgsl) into a Mesa tree. Idempotent.
# usage: python3 -I fdk-integrate.py <mesa-root> <fd-kgsl-dir>
import os, shutil, sys

mesa, src = sys.argv[1], sys.argv[2]
drm = os.path.join(mesa, "src/freedreno/drm")
kdir = os.path.join(drm, "kgsl")
os.makedirs(kdir, exist_ok=True)
for f in ("kgsl_priv.h", "kgsl_device.c", "kgsl_pipe.c", "kgsl_bo.c", "kgsl_ringbuffer_sp.c"):
    shutil.copy(os.path.join(src, f), kdir)

def patch(path, old, new, marker):
    s = open(path).read()
    if marker in s:
        return
    if old not in s:
        sys.exit(f"anchor not found in {path}: {old[:60]!r}")
    open(path, "w").write(s.replace(old, new, 1))

# drm/meson.build: the kgsl files when freedreno-kmds has kgsl
patch(os.path.join(drm, "meson.build"),
      "libfreedreno_drm = static_library(",
      """libfreedreno_drm_kgsl_files = files(
  'kgsl/kgsl_bo.c',
  'kgsl/kgsl_device.c',
  'kgsl/kgsl_pipe.c',
  'kgsl/kgsl_priv.h',
  'kgsl/kgsl_ringbuffer_sp.c',
)
if freedreno_kmds.contains('kgsl')
  libfreedreno_drm_files += libfreedreno_drm_kgsl_files
  libfreedreno_drm_flags += '-DHAVE_FREEDRENO_KGSL=1'
endif

libfreedreno_drm = static_library(""",
      "libfreedreno_drm_kgsl_files")

# freedreno_device.c: try KGSL first (/dev/kgsl-3d0 is not a DRM node, drmGetVersion fails there)
dev = os.path.join(drm, "freedreno_device.c")
patch(dev,
      "struct fd_device *msm_device_new(int fd, drmVersionPtr version);",
      """struct fd_device *msm_device_new(int fd, drmVersionPtr version);
#if HAVE_FREEDRENO_KGSL
struct fd_device *kgsl_device_new(int fd);
#endif""",
      "struct fd_device *kgsl_device_new(int fd);")
patch(dev,
      """   /* figure out if we are kgsl or msm drm driver: */
   version = drmGetVersion(fd);""",
      """#if HAVE_FREEDRENO_KGSL
   /* KGSL (Qualcomm's /dev/kgsl-3d0) answers DEVICE_GETPROPERTY; it is not a DRM device. */
   dev = kgsl_device_new(fd);
   if (dev) {
      version = NULL;
      goto out;
   }
#endif

   /* figure out if we are kgsl or msm drm driver: */
   version = drmGetVersion(fd);""",
      "dev = kgsl_device_new(fd);\n   if (dev) {")
patch(dev,
      """out:
   drmFreeVersion(version);""",
      """out:
   if (version)
      drmFreeVersion(version);""",
      "   if (version)\n      drmFreeVersion(version);")
# iOS: kgsl_ios.c knows its device by the exact fd kgsl_open() returned (gpu/drgles/kgsl_ios.c
# dev_of), so a dup() is an unknown fd there. Use the caller's fd as is; it stays the caller's to close.
patch(dev,
      """   int dup_fd = os_dupfd_cloexec(fd);""",
      """#if HAVE_FREEDRENO_KGSL && defined(__APPLE__)
   if (kgsl_is_fd(fd))
      return fd_device_new(fd);   /* closefd stays 0 */
#endif
   int dup_fd = os_dupfd_cloexec(fd);""",
      "if (kgsl_is_fd(fd))")
patch(dev,
      """#if HAVE_FREEDRENO_KGSL
struct fd_device *kgsl_device_new(int fd);
#endif""",
      """#if HAVE_FREEDRENO_KGSL
struct fd_device *kgsl_device_new(int fd);
#ifdef __APPLE__
int kgsl_is_fd(int fd);   /* gpu/drgles/kgsl_ios.c */
#endif
#endif""",
      "int kgsl_is_fd(int fd);")
# the old by-name kgsl branch would now be a second, unreachable call path; drop it
patch(dev,
      """#if HAVE_FREEDRENO_KGSL
   } else if (!strcmp(version->name, "kgsl")) {
      DEBUG_MSG("kgsl DRM device");
      dev = kgsl_device_new(fd);
#endif
""", "", "@@no-marker@@") if 'version->name, "kgsl"' in open(dev).read() else None
# the phase-1 test (fdkgsl_test.c), linked like gmemtool plus the winsys
gal = os.path.join(mesa, "src/gallium/drivers/freedreno")
for f in ("fdkgsl_test.c", "fdk_renderonly_stub.c"):
    shutil.copy(os.path.join(src, f), gal)
gm = os.path.join(gal, "meson.build")
gms = open(gm).read()
if "fdkgsl_test = executable(" in gms and "fdk_renderonly_stub.c" not in gms:
    gms = gms.replace("['fdkgsl_test.c', freedreno_tracepoints[1]", "['fdkgsl_test.c', 'fdk_renderonly_stub.c', freedreno_tracepoints[1]")
    open(gm, "w").write(gms)
if "fdkgsl_test" not in open(gm).read():
    open(gm, "a").write("""
fdkgsl_test = executable(
  'fdkgsl_test',
  ['fdkgsl_test.c', 'fdk_renderonly_stub.c', freedreno_tracepoints[1], freedreno_xml_header_files],
  include_directories : [freedreno_includes, include_directories('../../winsys')],
  dependencies : [idep_nir, idep_mesautil, idep_u_tracepoints, idep_xmlconfig],
  link_with : [
    libfreedrenowinsys,
    libfreedreno,
    libfreedreno_drm,
    libfreedreno_ir2,
    libfreedreno_ir3,
    libfreedreno_layout,
    libgallium,
    libfreedreno_perfcntrs,
  ],
  build_by_default : false,
  install : false,
)
""")
# freedreno_util.h DBG(): Darwin has no SYS_gettid (nor a public sys/syscall.h); print the Mach
# thread port there instead
patch(os.path.join(gal, "freedreno_util.h"),
      """#include <sys/syscall.h>

#define DBG(fmt, ...)                                                          \\
   do {                                                                        \\
      if (FD_DBG(MSGS))                                                        \\
         mesa_logd("%5d: %s:%d: " fmt, ((pid_t)syscall(SYS_gettid)),           \\""",
      """#ifdef __APPLE__
#include <pthread.h>
#define FD_DBG_TID() ((pid_t)pthread_mach_thread_np(pthread_self()))
#else
#include <sys/syscall.h>
#define FD_DBG_TID() ((pid_t)syscall(SYS_gettid))
#endif

#define DBG(fmt, ...)                                                          \\
   do {                                                                        \\
      if (FD_DBG(MSGS))                                                        \\
         mesa_logd("%5d: %s:%d: " fmt, FD_DBG_TID(),                           \\""",
      "FD_DBG_TID()")
# src/freedreno/meson.build: drm/ (fd_device, and the kgsl backend in it) is built only on KMS/DRM
# systems; with the kgsl KMD it is needed on Darwin (iOS) too, which has no DRM
patch(os.path.join(mesa, "src/freedreno/meson.build"),
      "if system_has_kms_drm\n  subdir('drm')",
      "if system_has_kms_drm or freedreno_kmds.contains('kgsl')\n  subdir('drm')",
      "or freedreno_kmds.contains('kgsl')\n  subdir('drm')")
s = open(dev).read()
if 'version->name, "kgsl"' in s:
    sys.exit("by-name kgsl branch still present")
print("integrated into", mesa)
