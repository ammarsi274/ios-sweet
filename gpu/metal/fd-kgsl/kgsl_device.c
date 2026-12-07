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

static struct fd_bo *
kgsl_bo_from_handle(struct fd_device *dev, uint32_t size, uint32_t handle)
{
   /* KGSL has no GEM handles to import (dma-buf import is not used on this path) */
   return NULL;
}

static const struct fd_device_funcs funcs = {
   .bo_new = kgsl_bo_new,
   .bo_from_handle = kgsl_bo_from_handle,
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
