/*
 * freedreno KGSL backend: buffer objects are KGSL GPU objects (see kgsl_priv.h).
 * The handle is the KGSL object id; the mmap offset is id << 12, as KGSL defines it.
 * SPDX-License-Identifier: MIT
 */
#include "kgsl_priv.h"

static int
kgsl_bo_offset(struct fd_bo *bo, uint64_t *offset)
{
   *offset = (uint64_t)bo->handle << 12;
   return 0;
}

static size_t
kgsl_bo_map_size(struct fd_bo *bo)
{
   struct kgsl_bo *kb = to_kgsl_bo(bo);
   return kb->mmapsize ? kb->mmapsize : bo->size;
}

static void *
kgsl_bo_map(struct fd_bo *bo)
{
   /* MAP_FAILED, not NULL, on failure: freedreno's __fd_bo_map logs "mmap failed" only for MAP_FAILED and
    * takes a NULL as a mapping (boot #35: a shader upload memcpy'd into NULL with nothing in the log) */
   void *p = fdk_mmap(kgsl_bo_map_size(bo), bo->dev->fd, (uint64_t)bo->handle << 12);
   return p ? p : (void *)-1;
}

static int
kgsl_bo_cpu_prep(struct fd_bo *bo, struct fd_pipe *pipe, uint32_t op)
{
   /* Only shared buffers reach here: freedreno_bo.c has already waited on its own fences.
    * Nothing is shared between processes on this path yet, and buffers are write-combined.
    */
   return 0;
}

static int
kgsl_bo_madvise(struct fd_bo *bo, int willneed)
{
   return willneed;
}

static uint64_t
kgsl_bo_iova(struct fd_bo *bo)
{
   return to_kgsl_bo(bo)->gpuaddr;
}

static void
kgsl_bo_set_name(struct fd_bo *bo, const char *fmt, va_list ap)
{
}

static int
kgsl_bo_dmabuf(struct fd_bo *bo)
{
   /* no dma-buf export on this path (IOSurface sharing on iOS is phase 5) */
   return -ENOSYS;
}

static void
kgsl_obj_free(int fd, uint32_t id)
{
   struct kgsl_gpuobj_free req = { .id = id };
   fdk_ioctl(fd, IOCTL_KGSL_GPUOBJ_FREE, &req);
}

/* fd_device_funcs.bo_close_handle: fd_bo_fini_common() calls it, under table_lock, to drop the
 * kernel object (msm: GEM_CLOSE). */
static int
kgsl_ts_wait(int fd, uint32_t ctx, uint32_t ts)
{
   struct kgsl_device_waittimestamp_ctxtid req = { .context_id = ctx, .timestamp = ts, .timeout = 2000 };
   return fdk_ioctl(fd, IOCTL_KGSL_DEVICE_WAITTIMESTAMP_CTXTID, &req);
}

/*
 * Boot #38 (2026-12-12): 6 GPU translation faults (fsr 0x80000402) after FLUSH_MAPPED had removed the stale-cache
 * ones. freedreno drops a buffer when its last CPU reference goes, which can be while a submitted command buffer
 * still reads it, and GPUOBJ_FREE without an event takes its GPU address away at once. A busy object is now freed
 * on its last timestamp (KGSL_GPUOBJ_FREE_ON_EVENT), which Linux KGSL and kgsl_ios both take; if that is refused,
 * the timestamp is waited for first.
 */
void
kgsl_bo_close_handle(struct fd_bo *bo)
{
   struct kgsl_bo *kb = to_kgsl_bo(bo);
   if (kb->free_on_event) {
      struct kgsl_gpu_event_timestamp ev = { .context_id = kb->free_ctx, .timestamp = kb->free_ts };
      struct kgsl_gpuobj_free req = {
         .flags = KGSL_GPUOBJ_FREE_ON_EVENT,
         .priv = (uint64_t)(uintptr_t)&ev,
         .id = bo->handle,
         .type = KGSL_GPU_EVENT_TIMESTAMP,
         .len = sizeof(ev),
      };
      if (!fdk_ioctl(bo->dev->fd, IOCTL_KGSL_GPUOBJ_FREE, &req)) {
         kgsl_stats.deferred_frees++;
         return;
      }
      kgsl_ts_wait(bo->dev->fd, kb->free_ctx, kb->free_ts);
   }
   kgsl_obj_free(bo->dev->fd, bo->handle);
}

/* Which timestamp the object must outlive, from freedreno's own fences on it (cleanup_fences' test). Called
 * before fd_bo_fini_common drops them. Every submit that used the object held a reference to it until it reached
 * the kernel, so each fence's kfence is set by now. Busy on two contexts: the older one is waited for here. */
static void
kgsl_bo_note_busy(struct fd_bo *bo)
{
   struct kgsl_bo *kb = to_kgsl_bo(bo);
   kb->free_on_event = false;
   if (bo->alloc_flags & _FD_BO_NOSYNC)
      return;
   for (int i = 0; i < bo->nr_fences; i++) {
      struct fd_fence *f = bo->fences[i];
      if (!f || !f->pipe || !fd_fence_before(f->pipe->control->fence, f->ufence))
         continue;   /* retired */
      if (!util_queue_fence_is_signalled(&f->ready))
         continue;   /* not submitted: no timestamp to wait on (and the GPU cannot be using it) */
      uint32_t ctx = to_kgsl_pipe(f->pipe)->context_id;
      if (kb->free_on_event && kb->free_ctx != ctx)
         kgsl_ts_wait(bo->dev->fd, kb->free_ctx, kb->free_ts);
      else if (kb->free_on_event && fd_fence_after(kb->free_ts, f->kfence))
         continue;
      kb->free_on_event = true;
      kb->free_ctx = ctx;
      kb->free_ts = f->kfence;
   }
}

static void
kgsl_bo_destroy(struct fd_bo *bo)
{
   kgsl_bo_note_busy(bo);
   /* unmap here with the KGSL mapping size (fd_bo_fini_common would os_munmap bo->size) */
   if (bo->map) {
      fdk_munmap(bo->map, kgsl_bo_map_size(bo));
      bo->map = NULL;
   }
   fd_bo_fini_common(bo);   /* -> kgsl_bo_close_handle, then frees the kgsl_bo */
}

static const struct fd_bo_funcs funcs = {
   .offset = kgsl_bo_offset,
   .map = kgsl_bo_map,
   .cpu_prep = kgsl_bo_cpu_prep,
   .madvise = kgsl_bo_madvise,
   .iova = kgsl_bo_iova,
   .set_name = kgsl_bo_set_name,
   .dmabuf = kgsl_bo_dmabuf,
   .destroy = kgsl_bo_destroy,
};

struct fd_bo *
kgsl_bo_new(struct fd_device *dev, uint32_t size, uint32_t flags)
{
   bool ro = flags & FD_BO_GPUREADONLY;
   struct kgsl_gpuobj_alloc req = {
      .size = size,
      .flags = ((uint64_t)KGSL_CACHEMODE_WRITECOMBINE << KGSL_CACHEMODE_SHIFT) |
               ((uint64_t)(ro ? KGSL_MEMTYPE_COMMAND : KGSL_MEMTYPE_GL) << KGSL_MEMTYPE_SHIFT) |
               (ro ? KGSL_MEMFLAGS_GPUREADONLY : 0),
   };

   if (fdk_ioctl(dev->fd, IOCTL_KGSL_GPUOBJ_ALLOC, &req)) {
      ERROR_MSG("GPUOBJ_ALLOC of %u bytes failed: %s", size, strerror(errno));
      return NULL;
   }

   /* the object's GPU address */
   struct kgsl_gpuobj_info info = { .id = req.id };
   if (fdk_ioctl(dev->fd, IOCTL_KGSL_GPUOBJ_INFO, &info)) {
      ERROR_MSG("GPUOBJ_INFO of object %u failed: %s", req.id, strerror(errno));
      kgsl_obj_free(dev->fd, req.id);
      return NULL;
   }

   struct kgsl_bo *kb = calloc(1, sizeof(*kb));
   if (!kb) {
      kgsl_obj_free(dev->fd, req.id);
      return NULL;
   }
   kb->gpuaddr = info.gpuaddr;
   kb->mmapsize = req.mmapsize;

   struct fd_bo *bo = &kb->base;
   bo->size = size;
   bo->handle = req.id;
   bo->funcs = &funcs;
   fd_bo_init_common(bo, dev);
   return bo;
}

__thread int kgsl_wrap_made;

/* An object made elsewhere (GPUOBJ_IMPORT): wrapped, and freed through bo_close_handle like any other. */
struct fd_bo *
kgsl_bo_wrap(struct fd_device *dev, uint32_t id)
{
   struct kgsl_gpuobj_info info = { .id = id };
   if (fdk_ioctl(dev->fd, IOCTL_KGSL_GPUOBJ_INFO, &info)) {
      ERROR_MSG("GPUOBJ_INFO of object %u failed: %s", id, strerror(errno));
      return NULL;
   }
   struct kgsl_bo *kb = calloc(1, sizeof(*kb));
   if (!kb)
      return NULL;
   kb->gpuaddr = info.gpuaddr;
   kb->mmapsize = info.va_len ? info.va_len : info.size;
   struct fd_bo *bo = &kb->base;
   bo->size = (uint32_t)info.size;
   bo->handle = id;
   bo->funcs = &funcs;
   fd_bo_init_common(bo, dev);
   kgsl_wrap_made = 1;
   return bo;
}
