/*
 * xf86drm.h stand-in for building freedreno without libdrm (TWRP static test, and iOS where there is
 * no libdrm). Our device is KGSL, reached through kgsl/ (fdk_ioctl), never through these calls:
 * every DRM call here fails with ENODEV, so freedreno's msm/DRM paths report "no device".
 * The DRM types and the first set of no-op calls come from Mesa's own src/util/libdrm.h shim.
 * SPDX-License-Identifier: MIT
 */
#ifndef FDK_XF86DRM_STANDIN_H
#define FDK_XF86DRM_STANDIN_H

#ifdef HAVE_LIBDRM
#error "drm-standin is for builds without libdrm"
#endif

#include <errno.h>
#include <stdint.h>
#include <stdbool.h>
#include <sys/types.h>

#include "util/libdrm.h"
#include "drm-uapi/drm.h"

#define FDK_DRM_FAIL() do { errno = ENODEV; return -ENODEV; } while (0)

static inline int drmIoctl(int fd, unsigned long request, void *arg) { (void)fd; (void)request; (void)arg; errno = ENODEV; return -1; }
static inline int drmCommandWrite(int fd, unsigned long idx, void *data, unsigned long size) { (void)fd; (void)idx; (void)data; (void)size; FDK_DRM_FAIL(); }
static inline int drmCommandWriteRead(int fd, unsigned long idx, void *data, unsigned long size) { (void)fd; (void)idx; (void)data; (void)size; FDK_DRM_FAIL(); }
static inline int drmGetCap(int fd, uint64_t capability, uint64_t *value) { (void)fd; (void)capability; (void)value; FDK_DRM_FAIL(); }
static inline int drmOpenWithType(const char *name, const char *busid, int type) { (void)name; (void)busid; (void)type; errno = ENODEV; return -1; }

static inline int drmPrimeHandleToFD(int fd, uint32_t handle, uint32_t flags, int *prime_fd) { (void)fd; (void)handle; (void)flags; (void)prime_fd; FDK_DRM_FAIL(); }
static inline int drmPrimeFDToHandle(int fd, int prime_fd, uint32_t *handle) { (void)fd; (void)prime_fd; (void)handle; FDK_DRM_FAIL(); }

static inline int drmSyncobjCreate(int fd, uint32_t flags, uint32_t *handle) { (void)fd; (void)flags; (void)handle; FDK_DRM_FAIL(); }
static inline int drmSyncobjDestroy(int fd, uint32_t handle) { (void)fd; (void)handle; FDK_DRM_FAIL(); }
static inline int drmSyncobjHandleToFD(int fd, uint32_t handle, int *obj_fd) { (void)fd; (void)handle; (void)obj_fd; FDK_DRM_FAIL(); }
static inline int drmSyncobjFDToHandle(int fd, int obj_fd, uint32_t *handle) { (void)fd; (void)obj_fd; (void)handle; FDK_DRM_FAIL(); }
static inline int drmSyncobjImportSyncFile(int fd, uint32_t handle, int sync_file_fd) { (void)fd; (void)handle; (void)sync_file_fd; FDK_DRM_FAIL(); }
static inline int drmSyncobjExportSyncFile(int fd, uint32_t handle, int *sync_file_fd) { (void)fd; (void)handle; (void)sync_file_fd; FDK_DRM_FAIL(); }
static inline int drmSyncobjWait(int fd, uint32_t *handles, unsigned num_handles, int64_t timeout_nsec, unsigned flags, uint32_t *first_signaled) { (void)fd; (void)handles; (void)num_handles; (void)timeout_nsec; (void)flags; (void)first_signaled; FDK_DRM_FAIL(); }
static inline int drmSyncobjReset(int fd, const uint32_t *handles, uint32_t handle_count) { (void)fd; (void)handles; (void)handle_count; FDK_DRM_FAIL(); }
static inline int drmSyncobjSignal(int fd, const uint32_t *handles, uint32_t handle_count) { (void)fd; (void)handles; (void)handle_count; FDK_DRM_FAIL(); }
static inline int drmSyncobjTimelineSignal(int fd, const uint32_t *handles, uint64_t *points, uint32_t handle_count) { (void)fd; (void)handles; (void)points; (void)handle_count; FDK_DRM_FAIL(); }
static inline int drmSyncobjTimelineWait(int fd, uint32_t *handles, uint64_t *points, unsigned num_handles, int64_t timeout_nsec, unsigned flags, uint32_t *first_signaled) { (void)fd; (void)handles; (void)points; (void)num_handles; (void)timeout_nsec; (void)flags; (void)first_signaled; FDK_DRM_FAIL(); }
static inline int drmSyncobjQuery2(int fd, uint32_t *handles, uint64_t *points, uint32_t handle_count, uint32_t flags) { (void)fd; (void)handles; (void)points; (void)handle_count; (void)flags; FDK_DRM_FAIL(); }
static inline int drmSyncobjTransfer(int fd, uint32_t dst_handle, uint64_t dst_point, uint32_t src_handle, uint64_t src_point, uint32_t flags) { (void)fd; (void)dst_handle; (void)dst_point; (void)src_handle; (void)src_point; (void)flags; FDK_DRM_FAIL(); }

#endif /* FDK_XF86DRM_STANDIN_H */
