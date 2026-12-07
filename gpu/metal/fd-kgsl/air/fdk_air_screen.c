/* fdk_air_screen_create: the Adreno 512's freedreno screen on KGSL for the AIR Metal layer, made the way
 * fdkgsl_test makes it (phase 1, PASS on the phone in TWRP). SPDX-License-Identifier: MIT */
#include <errno.h>
#include <fcntl.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

#include "pipe/p_screen.h"
#include "util/u_debug.h"
#include "util/xmlconfig.h"
#include "util/driconf.h"
#include "freedreno/drm/freedreno_drm_public.h"
#include "fdk_air_screen.h"

static const driOptionDescription fdk_air_driconf[] = {
#include "pipe-loader/driinfo_gallium.h"
#include "driinfo_freedreno.h"
};

static void
why_say(char *why, size_t why_size, const char *fmt, ...)
{
   if (!why || !why_size)
      return;
   va_list ap;
   va_start(ap, fmt);
   vsnprintf(why, why_size, fmt, ap);
   va_end(ap);
}

struct pipe_screen *
fdk_air_screen_create(char *why, size_t why_size)
{
#ifdef __APPLE__
   extern int kgsl_open(int flags);
   int fd = kgsl_open(O_CLOEXEC);
   if (fd < 0) {
      why_say(why, why_size, "kgsl_open (DrgGPU) failed: %d", fd);
      return NULL;
   }
#else
   const char *path = debug_get_option("FDK_KGSL_PATH", "/dev/kgsl-3d0");
   int fd = open(path, O_RDWR | O_CLOEXEC);
   if (fd < 0) {
      why_say(why, why_size, "%s: %s", path, strerror(errno));
      return NULL;
   }
#endif
   /* the screen keeps pointers to its config's option cache: one per process, never freed (the Metal
    * layer makes one device per process) */
   static driOptionCache info, options;
   driParseOptionInfo(&info, fdk_air_driconf, ARRAY_SIZE(fdk_air_driconf));
   static struct pipe_screen_config config;
   config.options = &options;
   config.options_info = &info;

   struct pipe_screen *screen = fd_drm_screen_create_renderonly(fd, NULL, &config);
   if (!screen) {
      why_say(why, why_size, "freedreno declined the KGSL device (fd_screen_create failed)");
      return NULL;
   }
   return screen;
}
