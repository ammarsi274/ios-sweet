/*
 * Phase-1 proof for the freedreno KGSL backend: Mesa's freedreno Gallium driver on /dev/kgsl-3d0
 * (TWRP Linux, Nokia 6.1 Plus, Adreno 512). Static aarch64 binary; prints one result line per test.
 *   1. screen + context on KGSL
 *   2. clear a 64x64 RGBA8 render target to a known colour, read it back
 *   3. draw one triangle (TGSI pass-through shaders, per-vertex colour), read back inside/outside
 * usage: fdkgsl_test [/dev/kgsl-3d0]
 * SPDX-License-Identifier: MIT
 */
#include <fcntl.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

#include "pipe/p_context.h"
#include "pipe/p_defines.h"
#include "pipe/p_screen.h"
#include "pipe/p_state.h"
#include "util/os_time.h"
#include "util/u_draw.h"
#include "util/u_inlines.h"
#include "util/u_memory.h"
#include "util/u_simple_shaders.h"
#include "util/xmlconfig.h"
#include "util/driconf.h"
#include "tgsi/tgsi_from_mesa.h"
#include "compiler/glsl_types.h"

#include "freedreno/drm/freedreno_drm_public.h"

static const driOptionDescription fdk_driconf[] = {
#include "pipe-loader/driinfo_gallium.h"
#include "driinfo_freedreno.h"
};

#define W 64
#define H 64

static int failures;

static void
result(const char *name, int ok, const char *fmt, ...)
{
   va_list ap;
   printf("FDKGSL %-10s %s  ", name, ok ? "PASS" : "FAIL");
   va_start(ap, fmt);
   vprintf(fmt, ap);
   va_end(ap);
   printf("\n");
   fflush(stdout);
   if (!ok)
      failures++;
}

static int
finish(struct pipe_screen *screen, struct pipe_context *ctx)
{
   struct pipe_fence_handle *fence = NULL;
   ctx->flush(ctx, &fence, 0);
   if (!fence)
      return 0;
   bool ok = screen->fence_finish(screen, NULL, fence, 5ull * 1000 * 1000 * 1000);
   screen->fence_reference(screen, &fence, NULL);
   return ok;
}

static uint32_t
read_px(struct pipe_context *ctx, struct pipe_resource *rt, unsigned x, unsigned y)
{
   struct pipe_transfer *xfer;
   uint8_t *map = pipe_texture_map(ctx, rt, 0, 0, PIPE_MAP_READ, 0, 0, W, H, &xfer);
   if (!map)
      return 0xdeadbeef;
   uint32_t v;
   memcpy(&v, map + y * xfer->stride + x * 4, 4);
   pipe_texture_unmap(ctx, xfer);
   return v;   /* R8G8B8A8_UNORM: byte0 = R ... byte3 = A, so 0xAABBGGRR */
}

int
main(int argc, char **argv)
{
   const char *path = argc > 1 ? argv[1] : "/dev/kgsl-3d0";
   setvbuf(stdout, NULL, _IOLBF, 0);

   int fd = open(path, O_RDWR | O_CLOEXEC);
   if (fd < 0) {
      perror(path);
      return 2;
   }

   /* the type cache the shader compiler uses; Mesa's API frontends take this reference */
   glsl_type_singleton_init_or_ref();

   driOptionCache info = {0}, options = {0};
   driParseOptionInfo(&info, fdk_driconf, ARRAY_SIZE(fdk_driconf));
   struct pipe_screen_config config = { .options = &options, .options_info = &info };

   struct pipe_screen *screen = fd_drm_screen_create_renderonly(fd, NULL, &config);
   result("screen", screen != NULL, "%s", screen ? screen->get_name(screen) : "fd_screen_create failed");
   if (!screen)
      return 1;

   struct pipe_context *ctx = screen->context_create(screen, NULL, 0);
   result("context", ctx != NULL, "");
   if (!ctx)
      return 1;

   /* render target */
   struct pipe_resource tmpl = {
      .target = PIPE_TEXTURE_2D,
      .format = PIPE_FORMAT_R8G8B8A8_UNORM,
      .width0 = W, .height0 = H, .depth0 = 1, .array_size = 1,
      .bind = PIPE_BIND_RENDER_TARGET | PIPE_BIND_SAMPLER_VIEW,
      .usage = PIPE_USAGE_DEFAULT,
   };
   struct pipe_resource *rt = screen->resource_create(screen, &tmpl);
   result("resource", rt != NULL, "%ux%u RGBA8", W, H);
   if (!rt)
      return 1;

   struct pipe_framebuffer_state fb = { .width = W, .height = H, .layers = 1, .nr_cbufs = 1 };
   pipe_surface_init(ctx, &fb.cbufs[0], rt, 0, 0);
   ctx->set_framebuffer_state(ctx, &fb);

   /* 1. clear to blue */
   union pipe_color_union blue = { .f = { 0.0f, 0.0f, 1.0f, 1.0f } };
   ctx->clear(ctx, PIPE_CLEAR_COLOR0, 0xf, 0, NULL, &blue, 0.0, 0);
   int done = finish(screen, ctx);
   uint32_t c0 = read_px(ctx, rt, 0, 0), c1 = read_px(ctx, rt, W - 1, H - 1);
   result("clear", done && c0 == 0xffff0000 && c1 == 0xffff0000,
          "fence %s, px(0,0)=0x%08x px(63,63)=0x%08x (want 0xffff0000)", done ? "ok" : "TIMEOUT", c0, c1);

   /* 2. one green triangle over the blue: lower-left half of the target */
   struct pipe_blend_state blend = {0};
   blend.rt[0].colormask = PIPE_MASK_RGBA;
   void *blend_cso = ctx->create_blend_state(ctx, &blend);
   ctx->bind_blend_state(ctx, blend_cso);

   struct pipe_rasterizer_state rast = {0};
   rast.cull_face = PIPE_FACE_NONE;
   rast.half_pixel_center = 1;
   rast.bottom_edge_rule = 1;
   rast.depth_clip_near = rast.depth_clip_far = 1;
   void *rast_cso = ctx->create_rasterizer_state(ctx, &rast);
   ctx->bind_rasterizer_state(ctx, rast_cso);

   struct pipe_depth_stencil_alpha_state dsa = {0};
   void *dsa_cso = ctx->create_depth_stencil_alpha_state(ctx, &dsa);
   ctx->bind_depth_stencil_alpha_state(ctx, dsa_cso);

   struct pipe_viewport_state vp = {
      .scale = { W / 2.0f, H / 2.0f, 0.5f },
      .translate = { W / 2.0f, H / 2.0f, 0.5f },
      .swizzle_x = PIPE_VIEWPORT_SWIZZLE_POSITIVE_X,
      .swizzle_y = PIPE_VIEWPORT_SWIZZLE_POSITIVE_Y,
      .swizzle_z = PIPE_VIEWPORT_SWIZZLE_POSITIVE_Z,
      .swizzle_w = PIPE_VIEWPORT_SWIZZLE_POSITIVE_W,
   };
   ctx->set_viewport_states(ctx, 0, 1, &vp);
   ctx->set_sample_mask(ctx, ~0u);

   const enum tgsi_semantic sem[2] = { TGSI_SEMANTIC_POSITION, TGSI_SEMANTIC_COLOR };
   const unsigned sem_idx[2] = { 0, 0 };
   void *vs = util_make_vertex_passthrough_shader(ctx, 2, sem, sem_idx, false);
   void *fs = util_make_fragment_passthrough_shader(ctx, TGSI_SEMANTIC_COLOR,
                                                    TGSI_INTERPOLATE_PERSPECTIVE, true);
   result("shaders", vs && fs, "vs %p fs %p", vs, fs);
   if (!vs || !fs)
      return 1;
   ctx->bind_vs_state(ctx, vs);
   ctx->bind_fs_state(ctx, fs);

   /* clip space: (-1,-1) (1,-1) (-1,1); colour green */
   static const float verts[3][8] = {
      { -1, -1, 0, 1,   0, 1, 0, 1 },
      {  1, -1, 0, 1,   0, 1, 0, 1 },
      { -1,  1, 0, 1,   0, 1, 0, 1 },
   };
   struct pipe_resource *vbuf =
      pipe_buffer_create_with_data(ctx, PIPE_BIND_VERTEX_BUFFER, PIPE_USAGE_DEFAULT,
                                   sizeof(verts), verts);
   struct pipe_vertex_element ve[2] = {
      { .src_offset = 0,  .src_format = PIPE_FORMAT_R32G32B32A32_FLOAT, .src_stride = 32 },
      { .src_offset = 16, .src_format = PIPE_FORMAT_R32G32B32A32_FLOAT, .src_stride = 32 },
   };
   void *ve_cso = ctx->create_vertex_elements_state(ctx, 2, ve);
   ctx->bind_vertex_elements_state(ctx, ve_cso);
   struct pipe_vertex_buffer vb = { .buffer.resource = vbuf };
   ctx->set_vertex_buffers(ctx, 1, &vb);

   util_draw_arrays(ctx, MESA_PRIM_TRIANGLES, 0, 3);
   done = finish(screen, ctx);
   /* The triangle covers x + y < 64 in window space (either y orientation keeps one corner in
    * and the opposite corner out; check both diagonal pairs). */
   uint32_t a = read_px(ctx, rt, 4, 4), b = read_px(ctx, rt, 59, 59);
   uint32_t c = read_px(ctx, rt, 4, 59), d = read_px(ctx, rt, 59, 4);
   const uint32_t green = 0xff00ff00, bl = 0xffff0000;
   int tri_ok = (a == green && b == bl) || (c == green && d == bl);
   result("triangle", done && tri_ok,
          "fence %s, (4,4)=0x%08x (59,59)=0x%08x (4,59)=0x%08x (59,4)=0x%08x (green 0xff00ff00)",
          done ? "ok" : "TIMEOUT", a, b, c, d);

   /* write the whole target as a PPM for a picture of the result */
   struct pipe_transfer *xfer;
   uint8_t *map = pipe_texture_map(ctx, rt, 0, 0, PIPE_MAP_READ, 0, 0, W, H, &xfer);
   if (map) {
      FILE *f = fopen("/tmp/fdkgsl.ppm", "wb");
      if (f) {
         fprintf(f, "P6\n%d %d\n255\n", W, H);
         for (unsigned y = 0; y < H; y++)
            for (unsigned x = 0; x < W; x++)
               fwrite(map + y * xfer->stride + x * 4, 1, 3, f);
         fclose(f);
      }
      pipe_texture_unmap(ctx, xfer);
   }

   ctx->delete_vertex_elements_state(ctx, ve_cso);
   pipe_resource_reference(&vbuf, NULL);
   ctx->delete_vs_state(ctx, vs);
   ctx->delete_fs_state(ctx, fs);
   ctx->delete_blend_state(ctx, blend_cso);
   ctx->delete_rasterizer_state(ctx, rast_cso);
   ctx->delete_depth_stencil_alpha_state(ctx, dsa_cso);
   pipe_resource_reference(&fb.cbufs[0].texture, NULL);
   pipe_resource_reference(&rt, NULL);
   ctx->destroy(ctx);
   screen->destroy(screen);
   close(fd);

   printf("FDKGSL done: %s (%d failures)\n", failures ? "FAIL" : "PASS", failures);
   return failures ? 1 : 0;
}
