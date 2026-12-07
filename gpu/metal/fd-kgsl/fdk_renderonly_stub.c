/*
 * Link stand-ins for gallium/auxiliary/renderonly (compiled by Mesa only with libdrm). The KGSL
 * screen is created with ro == NULL, and freedreno reaches these only through screen->ro, so they
 * are never called; if one is, that is a bug, so it aborts loudly.
 * SPDX-License-Identifier: MIT
 */
#include <stdio.h>
#include <stdlib.h>

#include "renderonly/renderonly.h"

static void
fdk_ro_unreachable(const char *fn)
{
   fprintf(stderr, "fd-kgsl: %s called without renderonly support\n", fn);
   abort();
}

void
renderonly_scanout_destroy(struct renderonly_scanout *scanout, struct renderonly *ro)
{
   fdk_ro_unreachable(__func__);
}

struct renderonly_scanout *
renderonly_create_kms_dumb_buffer_for_resource(struct pipe_resource *rsc, struct renderonly *ro,
                                               struct winsys_handle *out_handle)
{
   fdk_ro_unreachable(__func__);
   return NULL;
}

struct renderonly_scanout *
renderonly_create_gpu_import_for_resource(struct pipe_resource *rsc, struct renderonly *ro,
                                          struct winsys_handle *out_handle)
{
   fdk_ro_unreachable(__func__);
   return NULL;
}
