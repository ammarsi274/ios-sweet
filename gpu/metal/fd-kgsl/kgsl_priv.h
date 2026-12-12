/*
 * freedreno drm backend for KGSL (Qualcomm's /dev/kgsl-3d0), for the Nokia 6.1 Plus (Adreno 512):
 * Linux KGSL in TWRP, and on iOS our DrgGPU through gpu/drgles/kgsl_ios.c (same ioctl numbers and
 * structs). Mesa's freedreno Gallium driver has no KGSL backend upstream (meson.options: "the
 * freedreno gallium driver doesn't support KGSL"); this is one, modelled on drm/msm (Rob Clark, MIT).
 *
 * Only the KGSL calls the drgles bench measured on this phone's kernel are used (gpu/drgles/kgsl.h):
 * DEVICE_GETPROPERTY, DRAWCTXT_CREATE/DESTROY, GPUOBJ_ALLOC/FREE + mmap(off = id << 12),
 * GPU_COMMAND, DEVICE_WAITTIMESTAMP_CTXTID, CMDSTREAM_READTIMESTAMP_CTXTID.
 *
 * SPDX-License-Identifier: MIT
 */
#ifndef KGSL_PRIV_H_
#define KGSL_PRIV_H_

#include "freedreno_priv.h"
#ifndef __user
#define __user	/* as tu_knl_kgsl.cc and decode/replay.c do */
#endif
#include "vulkan/msm_kgsl.h"	/* src/freedreno/vulkan, via inc_freedreno */

/* Every KGSL access goes through these, so that the iOS build can route them to kgsl_ios.c. */
#ifdef __APPLE__
long kgsl_ioctl(int fd, unsigned long req, void *arg);	/* result or -errno */
void *kgsl_mmap(void *addr, size_t len, int prot, int flags, int fd, long off, int *err);
int kgsl_munmap(void *addr, size_t len);
static inline int fdk_ioctl(int fd, unsigned long req, void *arg)
{
   long r = kgsl_ioctl(fd, req, arg);
   if (r < 0) { errno = (int)-r; return -1; }
   return (int)r;
}
static inline void *fdk_mmap(size_t len, int fd, uint64_t off)
{
   int err = 0;
   void *p = kgsl_mmap(NULL, len, 3 /* PROT_READ|PROT_WRITE */, 1 /* MAP_SHARED */, fd, (long)off, &err);
   if (!p || err) { errno = err ? err : ENOMEM; return NULL; }
   return p;
}
static inline void fdk_munmap(void *p, size_t len) { kgsl_munmap(p, len); }
#else
#include <sys/ioctl.h>
#include <sys/mman.h>
static inline int fdk_ioctl(int fd, unsigned long req, void *arg)
{
   int r;
   do {
      r = ioctl(fd, req, arg);
   } while (r == -1 && (errno == EINTR || errno == EAGAIN));
   return r;
}
static inline void *fdk_mmap(size_t len, int fd, uint64_t off)
{
   void *p = mmap(NULL, len, PROT_READ | PROT_WRITE, MAP_SHARED, fd, (off_t)off);
   return p == MAP_FAILED ? NULL : p;
}
static inline void fdk_munmap(void *p, size_t len) { munmap(p, len); }
#endif

struct kgsl_device {
   struct fd_device base;
   struct kgsl_devinfo info;
   uint64_t gmem_base;	/* KGSL_PROP_UCHE_GMEM_VADDR (0x100000 measured; devinfo's field reads 0) */
};
FD_DEFINE_CAST(fd_device, kgsl_device);

bool kgsl_device_probe(int fd, struct kgsl_devinfo *info);
struct fd_device *kgsl_device_new(int fd);

struct kgsl_pipe {
   struct fd_pipe base;
   uint32_t context_id;
   uint32_t gpu_id;
   uint64_t chip_id;
   uint32_t gmem;
   uint64_t gmem_base;
};
FD_DEFINE_CAST(fd_pipe, kgsl_pipe);

struct fd_pipe *kgsl_pipe_new(struct fd_device *dev, enum fd_pipe_id id, uint32_t prio);
struct fd_submit *kgsl_submit_sp_new(struct fd_pipe *pipe);
unsigned kgsl_max_ibs(void);
/* submit counters, printed at pipe teardown when FDK_STATS=1 (single-threaded test use) */
struct kgsl_submit_stats {
   uint64_t submits, ibs, commands;
   unsigned max_ibs;
   uint64_t deferred_frees;   /* objects freed on a timestamp (kgsl_bo_close_handle) */
};
extern struct kgsl_submit_stats kgsl_stats;

struct kgsl_bo {
   struct fd_bo base;
   uint64_t gpuaddr;
   uint64_t mmapsize;
   /* set by kgsl_bo_destroy when the GPU may still use the object: free it on this timestamp */
   bool free_on_event;
   uint32_t free_ctx, free_ts;
};
FD_DEFINE_CAST(fd_bo, kgsl_bo);

struct fd_bo *kgsl_bo_new(struct fd_device *dev, uint32_t size, uint32_t flags);
void kgsl_bo_close_handle(struct fd_bo *bo);
/* an existing KGSL object (an import) as a bo: GPUOBJ_INFO for its size and address; sets kgsl_wrap_made */
struct fd_bo *kgsl_bo_wrap(struct fd_device *dev, uint32_t id);
extern __thread int kgsl_wrap_made;
#ifdef __APPLE__
int kgsl_ios_surface_fd(uint32_t surface);	/* gpu/drgles/kgsl_ios.c */
#endif

#endif /* KGSL_PRIV_H_ */
