/* The one call the AIR Metal layer (air_metal.c, from OneiOS/Jesvi-iOS, MIT) makes of the Nokia 6.1 Plus GPU:
 * the freedreno screen of the Adreno 512 on KGSL, in place of OneiOS's oneios_radeonsi_screen_create.
 * SPDX-License-Identifier: MIT */
#ifndef FDK_AIR_SCREEN_H
#define FDK_AIR_SCREEN_H

#include <stddef.h>

#ifdef __cplusplus
extern "C" {
#endif

struct pipe_screen;

/* The freedreno screen on KGSL: Linux /dev/kgsl-3d0 (FDK_KGSL_PATH overrides), iOS kgsl_open() (DrgGPU through
 * gpu/drgles/kgsl_ios.c). NULL when there is none, with the reason in `why` (NUL-terminated, at most why_size). */
struct pipe_screen *fdk_air_screen_create(char *why, size_t why_size);

#ifdef __cplusplus
}
#endif

#endif
