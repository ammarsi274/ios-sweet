/*
 * freedreno KGSL backend: a pipe is one KGSL draw context (see kgsl_priv.h).
 * SPDX-License-Identifier: MIT
 */
#include <inttypes.h>

#include "freedreno_ringbuffer_sp.h"
#include "kgsl_priv.h"

static int
kgsl_pipe_get_param(struct fd_pipe *pipe, enum fd_param_id param, uint64_t *value)
{
   struct kgsl_pipe *kp = to_kgsl_pipe(pipe);
   switch (param) {
   case FD_DEVICE_ID:
   case FD_GPU_ID:
      *value = kp->gpu_id;
      return 0;
   case FD_GMEM_SIZE:
      *value = kp->gmem;
      return 0;
   case FD_GMEM_BASE:
      *value = kp->gmem_base;
      return 0;
   case FD_CHIP_ID:
      *value = kp->chip_id;
      return 0;
   case FD_MAX_FREQ:
      *value = 0;
      return 0;
   case FD_TIMESTAMP:
      /* KGSL does not expose the GPU's always-on counter; refuse so callers fall back. */
      return -1;
   case FD_NR_PRIORITIES:
      *value = 1;
      return 0;
   case FD_CTX_FAULTS:
   case FD_GLOBAL_FAULTS:
   case FD_SUSPEND_COUNT:
      *value = 0;
      return 0;
   case FD_UCHE_TRAP_BASE:
   case FD_HIGHEST_BANK_BIT:
   case FD_VA_SIZE:
      return -1;   /* optional: freedreno falls back to its device table */
   default:
      ERROR_MSG("invalid param id: %d", param);
      return -1;
   }
}

static int
kgsl_pipe_set_param(struct fd_pipe *pipe, enum fd_param_id param, uint64_t value)
{
   ERROR_MSG("invalid param id: %d", param);
   return -1;
}

static int
kgsl_pipe_wait(struct fd_pipe *pipe, const struct fd_fence *fence, uint64_t timeout)
{
   struct kgsl_device_waittimestamp_ctxtid req = {
      .context_id = to_kgsl_pipe(pipe)->context_id,
      .timestamp = fence->kfence,
   };
   /* timeout is in ns; KGSL takes ms */
   if (timeout == OS_TIMEOUT_INFINITE)
      req.timeout = ~0u;
   else
      req.timeout = (uint32_t)MIN2(timeout / 1000000, 0xfffffffeull);

   int ret = fdk_ioctl(pipe->dev->fd, IOCTL_KGSL_DEVICE_WAITTIMESTAMP_CTXTID, &req);
   if (ret) {
      ret = -errno;
      if (ret != -ETIMEDOUT)
         ERROR_MSG("wait-timestamp %u failed! %d (%s)", fence->kfence, ret, strerror(-ret));
   }
   return ret;
}

static void
kgsl_pipe_destroy(struct fd_pipe *pipe)
{
   struct kgsl_pipe *kp = to_kgsl_pipe(pipe);
   if (debug_get_bool_option("FDK_STATS", false))
      mesa_logi("fd-kgsl: %" PRIu64 " submits, %" PRIu64 " IBs, %" PRIu64 " GPU_COMMANDs, "
                "largest IB list %u, cap %u, %" PRIu64 " freed on a timestamp", kgsl_stats.submits, kgsl_stats.ibs,
                kgsl_stats.commands, kgsl_stats.max_ibs, kgsl_max_ibs(), kgsl_stats.deferred_frees);
   if (kp->context_id) {
      struct kgsl_drawctxt_destroy req = { .drawctxt_id = kp->context_id };
      fdk_ioctl(pipe->dev->fd, IOCTL_KGSL_DRAWCTXT_DESTROY, &req);
   }
   fd_pipe_sp_ringpool_fini(pipe);
   free(kp);
}

static const struct fd_pipe_funcs sp_funcs = {
   .ringbuffer_new_object = fd_ringbuffer_sp_new_object,
   .submit_new = kgsl_submit_sp_new,
   .flush = fd_pipe_sp_flush,
   .get_param = kgsl_pipe_get_param,
   .set_param = kgsl_pipe_set_param,
   .wait = kgsl_pipe_wait,
   .destroy = kgsl_pipe_destroy,
};

struct fd_pipe *
kgsl_pipe_new(struct fd_device *dev, enum fd_pipe_id id, uint32_t prio)
{
   struct kgsl_device *kdev = to_kgsl_device(dev);
   struct kgsl_pipe *kp;

   if (id != FD_PIPE_3D)
      return NULL;

   kp = calloc(1, sizeof(*kp));
   if (!kp) {
      ERROR_MSG("allocation failed");
      return NULL;
   }

   struct fd_pipe *pipe = &kp->base;
   pipe->funcs = &sp_funcs;
   pipe->dev = dev;

   /* As Turnip on KGSL (tu_knl_kgsl.cc): gpu_id from chip_id (core.major.minor -> 512),
    * which is what freedreno_devices.py's GPUId(512) entry matches on. */
   kp->chip_id = kdev->info.chip_id;
   kp->gpu_id = ((kdev->info.chip_id >> 24) & 0xff) * 100 +
                ((kdev->info.chip_id >> 16) & 0xff) * 10 +
                ((kdev->info.chip_id >> 8) & 0xff);
   kp->gmem = (uint32_t)kdev->info.gmem_sizebytes;
   kp->gmem_base = kdev->gmem_base;

   /* The flags Nokia's own GLES driver used on this phone (drg/gpu-research/TWRP-MEASURED.md:
    * 0x001088d2 = NO_GMEM_ALLOC | PREAMBLE | PER_CONTEXT_TS | USER_GENERATED_TS | PWR_CONSTRAINT |
    * priority 8 | TYPE_GL), minus USER_GENERATED_TS: here the kernel assigns each submit's
    * timestamp (KGSL, and DrgGPU::submit when that flag is absent), as Turnip relies on.
    */
   struct kgsl_drawctxt_create req = {
      .flags = 0x001088d2u & ~(uint32_t)KGSL_CONTEXT_USER_GENERATED_TS,
   };
   if (fdk_ioctl(dev->fd, IOCTL_KGSL_DRAWCTXT_CREATE, &req)) {
      ERROR_MSG("could not create a KGSL context: %s", strerror(errno));
      free(kp);
      return NULL;
   }
   kp->context_id = req.drawctxt_id;

   INFO_MSG("Pipe Info (KGSL):");
   INFO_MSG(" GPU-id:          %d", kp->gpu_id);
   INFO_MSG(" Chip-id:         0x%016" PRIx64, kp->chip_id);
   INFO_MSG(" GMEM size:       0x%08x", kp->gmem);
   INFO_MSG(" context:         %u", kp->context_id);

   fd_pipe_sp_ringpool_init(pipe);
   return pipe;
}
