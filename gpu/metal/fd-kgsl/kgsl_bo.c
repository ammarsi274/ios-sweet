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
void
kgsl_bo_close_handle(struct fd_bo *bo)
{
   kgsl_obj_free(bo->dev->fd, bo->handle);
}

static void
kgsl_bo_destroy(struct fd_bo *bo)
{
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
