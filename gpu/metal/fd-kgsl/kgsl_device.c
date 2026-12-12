/*
 * freedreno KGSL backend: the device (see kgsl_priv.h).
 * SPDX-License-Identifier: MIT
 */
#include "kgsl_priv.h"

static void
kgsl_device_destroy(struct fd_device *dev)
{
   /* nothing: fd_device_del() frees the device itself after this (as msm_device_destroy) */
}

/* An object that exists already (an import): its size and GPU address from GPUOBJ_INFO. Reached through
 * fd_bo_from_handle() when the handle table does not have it yet. */
static struct fd_bo *
kgsl_bo_from_handle(struct fd_device *dev, uint32_t size, uint32_t handle)
{
   return kgsl_bo_wrap(dev, handle);
}

/*
 * dma-buf import, which is how an IOSurface becomes a texture in place (DrgMetal -> rwa_texture_from_surface ->
 * freedreno resource_from_handle(WINSYS_HANDLE_TYPE_FD) -> here). Linux (TWRP): `fd` is a dma-buf descriptor.
 * iOS: the AIR layer puts the IOSurface ID where Linux puts the descriptor (air_metal.h), and kgsl_ios.c's
 * GPUOBJ_IMPORT takes a token for that surface (kgsl_ios_surface_fd), mapping it through DrgGPU's SURFACE_MAP.
 * kgsl_ios.c shares one object per surface and counts imports, so an import of a surface this device already
 * holds gives the same id: then the bo in freedreno's table is reused and the extra count is dropped again.
 */
static struct fd_bo *
kgsl_bo_from_dmabuf(struct fd_device *dev, int fd)
{
#ifdef __APPLE__
   int kfd = kgsl_ios_surface_fd((uint32_t)fd);
   if (kfd < 0) {
      ERROR_MSG("IOSurface %d: no import token (%d)", fd, kfd);
      return NULL;
   }
#else
   int kfd = fd;
#endif
   struct kgsl_gpuobj_import_dma_buf buf = { .fd = kfd };
   struct kgsl_gpuobj_import req = {
      .priv = (uintptr_t)&buf, .priv_len = sizeof(buf),
      .flags = (uint64_t)KGSL_MEMTYPE_GL << KGSL_MEMTYPE_SHIFT,
      .type = KGSL_USER_MEM_TYPE_DMABUF,
   };
   if (fdk_ioctl(dev->fd, IOCTL_KGSL_GPUOBJ_IMPORT, &req)) {
      ERROR_MSG("GPUOBJ_IMPORT of %d failed: %s", fd, strerror(errno));
      return NULL;
   }
   struct kgsl_gpuobj_info info = { .id = req.id };
   if (fdk_ioctl(dev->fd, IOCTL_KGSL_GPUOBJ_INFO, &info)) {
      ERROR_MSG("GPUOBJ_INFO of imported object %u failed: %s", req.id, strerror(errno));
      struct kgsl_gpuobj_free fr = { .id = req.id };
      fdk_ioctl(dev->fd, IOCTL_KGSL_GPUOBJ_FREE, &fr);
      return NULL;
   }
   kgsl_wrap_made = 0;
   struct fd_bo *bo = fd_bo_from_handle(dev, req.id, (uint32_t)info.size);
   if (bo && !kgsl_wrap_made) {
      /* freedreno already had this object (a second import of the same surface): one count back */
      struct kgsl_gpuobj_free fr = { .id = req.id };
      fdk_ioctl(dev->fd, IOCTL_KGSL_GPUOBJ_FREE, &fr);
   }
   return bo;
}

static const struct fd_device_funcs funcs = {
   .bo_new = kgsl_bo_new,
   .bo_from_handle = kgsl_bo_from_handle,
   .bo_from_dmabuf = kgsl_bo_from_dmabuf,
   .bo_close_handle = kgsl_bo_close_handle,
   .pipe_new = kgsl_pipe_new,
   .destroy = kgsl_device_destroy,
};

/* Is fd a KGSL device? DEVICE_GETPROPERTY(DEVICE_INFO) answers only there. */
bool
kgsl_device_probe(int fd, struct kgsl_devinfo *info)
{
   struct kgsl_device_getproperty req = {
      .type = KGSL_PROP_DEVICE_INFO,
      .value = info,
      .sizebytes = sizeof(*info),
   };
   memset(info, 0, sizeof(*info));
   return fdk_ioctl(fd, IOCTL_KGSL_DEVICE_GETPROPERTY, &req) == 0 && info->chip_id != 0;
}

struct fd_device *
kgsl_device_new(int fd)
{
   struct kgsl_device *kdev = calloc(1, sizeof(*kdev));
   if (!kdev)
      return NULL;
   if (!kgsl_device_probe(fd, &kdev->info)) {
      free(kdev);
      return NULL;
   }

   /* GMEM's GPU address. On this phone DEVICE_INFO.gmem_gpubaseaddr reads 0 and property 0x13
    * answers 0x100000 (drg/gpu-research/TWRP-MEASURED.md); Turnip reads the same property. */
   struct kgsl_device_getproperty gp = {
      .type = KGSL_PROP_UCHE_GMEM_VADDR,
      .value = &kdev->gmem_base,
      .sizebytes = sizeof(kdev->gmem_base),
   };
   if (fdk_ioctl(fd, IOCTL_KGSL_DEVICE_GETPROPERTY, &gp))
      kdev->gmem_base = kdev->info.gmem_gpubaseaddr;

   struct fd_device *dev = &kdev->base;
   dev->funcs = &funcs;
   /* Softpin: every buffer has a fixed GPU address from GPUOBJ_ALLOC, submits name only
    * command-buffer addresses (the "sp" ringbuffers), as msm >= FD_VERSION_SOFTPIN.
    */
   dev->version = FD_VERSION_SOFTPIN;
   dev->has_cached_coherent = false;
   dev->bo_size = sizeof(struct kgsl_bo);

   INFO_MSG("KGSL device: chip_id 0x%08x gpu_id %u gmem base 0x%lx",
            kdev->info.chip_id, kdev->info.gpu_id, (unsigned long)kdev->gmem_base);
   return dev;
}
