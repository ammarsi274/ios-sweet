/*
 * Nokia DRG (Metal route C): the whole celosia wallpaper frame of MercuryPosterExtension, through
 * libDrgAir's own calls, on THIS GPU (Adreno 512, freedreno a5xx). One run, every step DrgMetal
 * takes for Mercury between "texture loaded" and "pixels in the drawable":
 *
 *   1. MIPMAPS (boot #28's crash: MTKTextureLoader asks -generateMipmapsForTexture:, and
 *      rwa_texture_mipmaps jumped through freedreno's NULL pipe->generate_mipmap).
 *      For every format Mercury's loader can hand celosia (EXR -> RGBA16Float / RG16Float /
 *      R16Float, PNG -> RGBA8 / RGBA8 sRGB / BGRA8 / R8), with usage ShaderRead and
 *      ShaderRead|RenderTarget: write a gradient to level 0, rwa_texture_mipmaps, read every
 *      level back and compare with the CPU's 2x2 box average (sRGB averaged in linear).
 *   2. THE FRAME: celosia::vertexShader + celosia::fragmentShader out of Mercury's own
 *      default.metallib, specialised as Mercury does (hasSecondaryTextures 0 and 1, isiPad 0),
 *      into an N-sample colour target + Depth32Float depth (CelosiaRenderer's
 *      mainColorMultisample + mainDepth), 12 mipmapped textures (made by step 1's path), the
 *      shaders' own buffers filled per their struct layouts, an indexed draw queued (deferred,
 *      as DrgMetal queues it), resolved with rwa_texture_copy (DrgMetal's -endEncoding resolve),
 *      read back. Passes when nothing is refused, the resolve replaced every sentinel texel,
 *      the draw covered pixels (not only the clear), and no texel is NaN/Inf.
 *
 *   air_celosia_test DEFAULT.metallib [COLOR_FORMATS] [SAMPLE_COUNTS]   (default 80,115  4,1)
 * Prints "celosia: X of Y checks failed" and exits 0 only when X is 0.
 */
#include <math.h>
#include <stdarg.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "air_metal.h"
#include "nir_air.h"

#define WHY 1024
enum { TYPE_2D = 2, TYPE_2D_MS = 4, USAGE_READ = 1, USAGE_RT = 4 };
enum { MTL_TRIANGLE = 3, MTL_INDEX_U16 = 0, MTL_LESS = 1, MTL_DEPTH32F = 252 };

static unsigned checks, failed;
static void
check(bool ok, const char *fmt, ...)
{
   checks++;
   if (ok)
      return;
   failed++;
   va_list ap;
   va_start(ap, fmt);
   printf("  FAIL ");
   vprintf(fmt, ap);
   printf("\n");
   va_end(ap);
}

/* ---- texel coding --------------------------------------------------------------------- */
static uint16_t
f2h(float f)
{
   union { float f; uint32_t u; } v = { f };
   uint32_t s = (v.u >> 16) & 0x8000, e = (v.u >> 23) & 0xff, m = v.u & 0x7fffff;
   if (e == 0xff)
      return s | 0x7c00 | (m ? 0x200 : 0);
   int ne = (int)e - 127 + 15;
   if (ne >= 31)
      return s | 0x7c00;
   if (ne <= 0) {
      if (ne < -10)
         return s;
      m |= 0x800000;
      return s | (uint16_t)((m >> (14 - ne)) + ((m >> (13 - ne)) & 1));
   }
   uint16_t h = s | (ne << 10) | (m >> 13);
   if (m & 0x1000)
      h++;
   return h;
}
static float
h2f(uint16_t h)
{
   unsigned s = h >> 15, e = (h >> 10) & 31, m = h & 1023;
   float v = e == 0 ? ldexpf((float)m, -24) : e == 31 ? (m ? NAN : INFINITY)
                                                       : ldexpf((float)(m | 1024), (int)e - 25);
   return s ? -v : v;
}
static float srgb_dec(float c) { return c <= 0.04045f ? c / 12.92f : powf((c + 0.055f) / 1.055f, 2.4f); }
static float srgb_enc(float c) { return c <= 0.0031308f ? c * 12.92f : 1.055f * powf(c, 1 / 2.4f) - 0.055f; }

struct fmt {
   unsigned mtl;
   const char *name;
   unsigned bytes, channels;
   bool half, srgb, bgra;
};
static const struct fmt fmts[] = {
   { 115, "RGBA16Float", 8, 4, true, false, false },
   { 65, "RG16Float", 4, 2, true, false, false },
   { 25, "R16Float", 2, 1, true, false, false },
   { 70, "RGBA8Unorm", 4, 4, false, false, false },
   { 71, "RGBA8Unorm_sRGB", 4, 4, false, true, false },
   { 80, "BGRA8Unorm", 4, 4, false, false, true },
   { 10, "R8Unorm", 1, 1, false, false, false },
};
static const struct fmt *
fmt_of(unsigned mtl)
{
   for (unsigned i = 0; i < sizeof(fmts) / sizeof(fmts[0]); i++)
      if (fmts[i].mtl == mtl)
         return &fmts[i];
   return NULL;
}
static void
encode(const struct fmt *f, const float in[4], uint8_t *t)
{
   for (unsigned c = 0; c < f->channels; c++) {
      unsigned dc = f->bgra && c < 3 ? 2 - c : c;
      if (f->half) {
         uint16_t h = f2h(in[c]);
         memcpy(t + dc * 2, &h, 2);
      } else {
         float v = in[c] < 0 ? 0 : in[c] > 1 ? 1 : in[c];
         t[dc] = (uint8_t)lrintf(v * 255.0f);
      }
   }
}
static void
decode(const struct fmt *f, const uint8_t *t, float out[4])
{
   out[0] = out[1] = out[2] = 0;
   out[3] = 1;
   for (unsigned c = 0; c < f->channels; c++) {
      unsigned dc = f->bgra && c < 3 ? 2 - c : c;
      if (f->half) {
         uint16_t h;
         memcpy(&h, t + dc * 2, 2);
         out[c] = h2f(h);
      } else {
         out[c] = t[dc] / 255.0f;
      }
   }
}

/* ---- 1. mipmaps ------------------------------------------------------------------------- */
#define MW 16
#define MLEVELS 5
static void
level0_value(unsigned x, unsigned y, float v[4])
{
   v[0] = x / 15.0f;
   v[1] = y / 15.0f;
   v[2] = ((x + y) & 3) / 3.0f;
   v[3] = 1.0f - x / 30.0f;
}

static void
mip_case(struct rwa_device *dev, const struct fmt *f, unsigned usage)
{
   char why[WHY] = "";
   const struct rwa_texture_shape s = {
      .pixel_format = f->mtl, .type = TYPE_2D, .width = MW, .height = MW, .depth = 1,
      .array_length = 1, .mip_levels = MLEVELS, .sample_count = 1, .usage = usage,
   };
   struct rwa_texture *t = rwa_texture_create(dev, &s, why, sizeof(why));
   check(t != NULL, "mip %s usage %u: rwa_texture_create: %s", f->name, usage, why);
   if (!t)
      return;
   /* the reference, level by level, in the format's own space (linear for sRGB) */
   static float ref[MLEVELS][MW][MW][4];
   uint8_t bytes[MW * MW * 8];
   for (unsigned y = 0; y < MW; y++)
      for (unsigned x = 0; x < MW; x++) {
         float v[4];
         level0_value(x, y, v);
         encode(f, v, bytes + (y * MW + x) * f->bytes);
         decode(f, bytes + (y * MW + x) * f->bytes, ref[0][y][x]); /* what level 0 holds */
         if (f->srgb)
            for (int c = 0; c < 3; c++)
               ref[0][y][x][c] = srgb_dec(ref[0][y][x][c]);
      }
   const unsigned zero[3] = { 0, 0, 0 }, size0[3] = { MW, MW, 1 };
   int rc = rwa_texture_write(t, 0, 0, zero, size0, bytes, 0, why, sizeof(why));
   check(rc == 0, "mip %s usage %u: rwa_texture_write: %s", f->name, usage, why);
   /* a sentinel in every lower level, so a level the blit never wrote is seen */
   for (unsigned l = 1; l < MLEVELS; l++) {
      unsigned w = MW >> l;
      const unsigned sz[3] = { w, w, 1 };
      const float sent[4] = { 0.25f, 0.75f, 0.5f, 0.125f };
      for (unsigned p = 0; p < w * w; p++)
         encode(f, sent, bytes + p * f->bytes);
      rwa_texture_write(t, l, 0, zero, sz, bytes, 0, why, sizeof(why));
      for (unsigned y = 0; y < w; y++)
         for (unsigned x = 0; x < w; x++)
            for (int c = 0; c < 4; c++)
               ref[l][y][x][c] = 0.25f * (ref[l - 1][2 * y][2 * x][c] + ref[l - 1][2 * y][2 * x + 1][c] +
                                          ref[l - 1][2 * y + 1][2 * x][c] + ref[l - 1][2 * y + 1][2 * x + 1][c]);
   }
   rc = rwa_texture_mipmaps(t, why, sizeof(why));
   check(rc == 0, "mip %s usage %u: rwa_texture_mipmaps: %s", f->name, usage, why);
   if (rc != 0) {
      rwa_texture_destroy(t);
      return;
   }
   float tol = f->half ? 3e-3f : f->srgb ? 4.0f / 255.0f : 2.5f / 255.0f;
   float worst = 0;
   unsigned bad = 0;
   for (unsigned l = 0; l < MLEVELS; l++) {
      unsigned w = MW >> l;
      const unsigned sz[3] = { w, w, 1 };
      memset(bytes, 0xcd, sizeof(bytes));
      rc = rwa_texture_read(t, l, 0, zero, sz, bytes, 0, why, sizeof(why));
      check(rc == 0, "mip %s usage %u: rwa_texture_read level %u: %s", f->name, usage, l, why);
      for (unsigned y = 0; y < w && rc == 0; y++)
         for (unsigned x = 0; x < w; x++) {
            float got[4], want[4];
            decode(f, bytes + (y * w + x) * f->bytes, got);
            memcpy(want, ref[l][y][x], sizeof(want));
            if (f->srgb)
               for (int c = 0; c < 3; c++)
                  want[c] = srgb_enc(want[c]);
            for (unsigned c = 0; c < f->channels; c++) {
               float d = fabsf(got[c] - want[c]);
               if (!(d <= tol))
                  bad++;
               if (d > worst || d != d)
                  worst = d;
            }
         }
   }
   check(bad == 0, "mip %s usage %u: %u channel values off (worst %g, tolerance %g)", f->name, usage,
         bad, worst, tol);
   printf("mip %-16s usage %u: %s (worst %g over %u levels)\n", f->name, usage,
          bad == 0 ? "ok" : "WRONG", worst, MLEVELS);
   rwa_texture_destroy(t);
}

/* ---- 2. the celosia frame ------------------------------------------------------------- */
/* frame size; CEL_BENCH=W,H,DRAWS,REPS (boot #33 follow-up) times REPS frames of DRAWS celosia draws at WxH
 * (Mercury: 1125x2436, 6 draws a commit, ~660 ms GPU wait each on the phone) and prints each frame's
 * submit and finish time, so the cost can be split by FD_MESA_DEBUG variants in a TWRP RAM run */
static unsigned TW = 64, TH = 64, bench_draws = 1, bench_reps = 0;
#include <time.h>
static double now_ms(void) { struct timespec t; clock_gettime(CLOCK_MONOTONIC, &t); return t.tv_sec * 1e3 + t.tv_nsec / 1e6; }
#define NV 4

static struct rwa_buffer *
buf(struct rwa_device *dev, const void *data, size_t size)
{
   char why[WHY] = "";
   struct rwa_buffer *b = rwa_buffer_create(dev, size < 16 ? 16 : size, why, sizeof(why));
   check(b != NULL, "rwa_buffer_create %zu: %s", size, why);
   if (b) {
      memset(rwa_buffer_map(b), 0, size < 16 ? 16 : size);
      memcpy(rwa_buffer_map(b), data, size);
   }
   return b;
}
static void
put_h(uint8_t *p, size_t off, float v)
{
   uint16_t h = f2h(v);
   memcpy(p + off, &h, 2);
}

/* a 64x64 mipmapped texture, as MTKTextureLoader leaves one: written, then mipmapped */
static struct rwa_texture *
loaded_texture(struct rwa_device *dev, const struct fmt *f, unsigned seed)
{
   char why[WHY] = "";
   const unsigned W = 64, L = 7;
   const struct rwa_texture_shape s = {
      .pixel_format = f->mtl, .type = TYPE_2D, .width = W, .height = W, .depth = 1,
      .array_length = 1, .mip_levels = L, .sample_count = 1, .usage = USAGE_READ,
   };
   struct rwa_texture *t = rwa_texture_create(dev, &s, why, sizeof(why));
   check(t != NULL, "frame texture %s: rwa_texture_create: %s", f->name, why);
   if (!t)
      return NULL;
   static uint8_t px[64 * 64 * 8];
   for (unsigned y = 0; y < W; y++)
      for (unsigned x = 0; x < W; x++) {
         const float v[4] = { (x + seed) % 64 / 63.0f, y / 63.0f, (seed * 37 % 100) / 100.0f, 1.0f };
         encode(f, v, px + (y * W + x) * f->bytes);
      }
   const unsigned zero[3] = { 0, 0, 0 }, sz[3] = { W, W, 1 };
   check(rwa_texture_write(t, 0, 0, zero, sz, px, 0, why, sizeof(why)) == 0,
         "frame texture %s: rwa_texture_write: %s", f->name, why);
   check(rwa_texture_mipmaps(t, why, sizeof(why)) == 0, "frame texture %s: rwa_texture_mipmaps: %s",
         f->name, why);
   return t;
}

/* returns an FNV-1a hash of the read-back drawable (0 when the frame failed) */
static uint64_t
frame(struct rwa_device *dev, const void *vbc, size_t vsize, const void *fbc, size_t fsize,
      const struct fmt *cf, unsigned samples, unsigned secondary, unsigned by_index,
      struct rwa_texture *const tex[12])
{
   char why[WHY] = "";
   char tag[96];
   /* by_index: as DrgMetal passes Metal's indexed storage (MercuryPosterExtension sets its
    * constants with -setConstantValue:type:atIndex:): the index only, no name */
   snprintf(tag, sizeof(tag), "frame %s x%u secondary %u by %s", cf->name, samples, secondary,
            by_index ? "index" : "name");
   const struct rwa_function_constant fc[2] = {
      { 0, by_index ? NULL : "hasSecondaryTextures", secondary }, { 1, by_index ? NULL : "isiPad", 0 },
   };
   struct rwa_render_shape shape = {
      .color_count = 1, .depth_format = MTL_DEPTH32F, .sample_count = samples,
      .vertex_constants = fc, .vertex_constant_count = 2,
      .fragment_constants = fc, .fragment_constant_count = 2,
   };
   shape.color_format[0] = cf->mtl;
   struct rwa_render_info info = { 0 };
   struct rwa_render *r = rwa_render_create(dev, vbc, vsize, "celosia::vertexShader", fbc, fsize,
                                            "celosia::fragmentShader", &shape, &info, why, sizeof(why));
   check(r != NULL, "%s: rwa_render_create: %s", tag, why);
   if (!r)
      return 0;
   printf("%s: pipeline made (vertex buffers %u, fragment buffers %u, fragment textures %u, "
          "generated vertex stage %u)\n", tag, info.vertex_buffers, info.fragment_buffers,
          info.fragment_textures, info.generated_vertex_stage);

   /* the vertex stage's buffers, by the shader's own declarations (celosia-vs.ll) */
   const float pos[NV][3] = { { -0.9f, -0.9f, 0.5f }, { 0.9f, -0.9f, 0.5f }, { -0.9f, 0.9f, 0.5f }, { 0.9f, 0.9f, 0.5f } };
   const float nrm[NV][3] = { { 0, 0, 1 }, { 0, 0, 1 }, { 0, 0, 1 }, { 0, 0, 1 } };
   const float uv[NV][2] = { { 0, 1 }, { 1, 1 }, { 0, 0 }, { 1, 0 } };
   const float zero3[NV][3] = { { 0 } };
   uint8_t uniforms[16] = { 0 };                 /* CelosiaUniforms */
   const float one = 1.0f;
   memcpy(uniforms, &one, 4);                    /* perspectiveDepth */
   put_h(uniforms, 6, 1.0f);                     /* unlockProgress */
   put_h(uniforms, 8, 1.0f);                     /* wakeProgress */
   uint8_t vert[144] = { 0 };                    /* CelosiaVertUniforms */
   const float ident[16] = { 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1 };
   memcpy(vert, ident, 64);                      /* geomMatrix */
   const float s3[3] = { 1, 1, 1 };
   memcpy(vert + 80, s3, 12);                    /* flowerScale2 */
   put_h(vert, 134, 1.0f);                       /* adaptMultiplier */
   put_h(vert, 136, 1.0f);                       /* noiseScale */
   uint8_t vconst[16] = { 0 };                   /* CelosiaVertConstants: flowerScale */
   memcpy(vconst, s3, 12);
   /* the fragment stage's */
   uint8_t fragu[6] = { 0 };                     /* CelosiaFragUniforms */
   put_h(fragu, 0, 1.0f);                        /* alphaOut */
   put_h(fragu, 2, 1.0f);                        /* multiply */
   uint8_t consts[28] = { 0 };                   /* CelosiaConstants: every amount/power 1 */
   for (unsigned o = 0; o < 22; o += 2)
      put_h(consts, o, 1.0f);
   uint8_t scene[88] = { 0 };                    /* CelosiaSceneData: colours 0.5 */
   for (unsigned o = 0; o < 80; o += 2)
      put_h(scene, o, 0.5f);

   struct rwa_buffer *vb[10] = { 0 }, *fb[10] = { 0 };
   vb[0] = buf(dev, pos, sizeof(pos));
   vb[1] = buf(dev, nrm, sizeof(nrm));
   vb[2] = buf(dev, uv, sizeof(uv));
   vb[3] = buf(dev, uniforms, sizeof(uniforms));
   vb[4] = buf(dev, vert, sizeof(vert));
   vb[8] = buf(dev, zero3, sizeof(zero3));
   vb[9] = buf(dev, vconst, sizeof(vconst));
   fb[3] = vb[3];
   fb[5] = buf(dev, fragu, sizeof(fragu));
   fb[6] = buf(dev, consts, sizeof(consts));
   fb[7] = buf(dev, scene, sizeof(scene));
   struct rwa_buffer_bind vt[10], ft[10];
   for (unsigned i = 0; i < 10; i++) {
      vt[i] = (struct rwa_buffer_bind){ vb[i], 0 };
      ft[i] = (struct rwa_buffer_bind){ fb[i], 0 };
   }
   const uint16_t idx[6] = { 0, 1, 2, 2, 1, 3 };
   struct rwa_buffer *ib = buf(dev, idx, sizeof(idx));

   /* CelosiaRenderer's TargetTextures: mainColorMultisample + mainDepth, and the drawable */
   const struct rwa_texture_shape cs = {
      .pixel_format = cf->mtl, .type = samples > 1 ? TYPE_2D_MS : TYPE_2D, .width = TW, .height = TH,
      .depth = 1, .array_length = 1, .mip_levels = 1, .sample_count = samples,
      .usage = samples > 1 ? USAGE_RT : (USAGE_RT | USAGE_READ),
   };
   const struct rwa_texture_shape ds = {
      .pixel_format = MTL_DEPTH32F, .type = samples > 1 ? TYPE_2D_MS : TYPE_2D, .width = TW,
      .height = TH, .depth = 1, .array_length = 1, .mip_levels = 1, .sample_count = samples,
      .usage = USAGE_RT,
   };
   struct rwa_texture *color = rwa_texture_create(dev, &cs, why, sizeof(why));
   check(color != NULL, "%s: colour target: %s", tag, why);
   struct rwa_texture *depth = rwa_texture_create(dev, &ds, why, sizeof(why));
   check(depth != NULL, "%s: depth target: %s", tag, why);
   const struct rwa_depth_stencil_state dss = {
      .depth_compare_function = MTL_LESS, .depth_write_enabled = 1,
      .front = { .compare_function = 7, .read_mask = 0xff, .write_mask = 0xff },
      .back = { .compare_function = 7, .read_mask = 0xff, .write_mask = 0xff },
   };
   struct rwa_depth_stencil *dst = rwa_depth_stencil_create(dev, &dss, why, sizeof(why));
   check(dst != NULL, "%s: rwa_depth_stencil_create: %s", tag, why);
   if (!color || !depth || !dst)
      return 0;

   const float clear[4] = { 0, 0, 1, 0 };
   const float clear_depth = 1.0f;
   struct rwa_texture *colors[1] = { color };
   const struct rwa_draw d = {
      .color = colors, .color_count = 1, .clear_color = clear, .clear_color_mask = 1,
      .clear_colors = clear, .depth = depth, .clear_depth = &clear_depth, .depth_stencil = dst,
      .vertex = { .buffers = vb, .buffer_count = 10 },
      .fragment = { .buffers = fb, .buffer_count = 10, .textures = tex, .texture_count = 12 },
      .primitive = MTL_TRIANGLE, .vertex_start = 0, .vertex_count = 6,
      .index_buffer = ib, .index_type = MTL_INDEX_U16, .instance_count = 1,
      .vertex_buffer_table = vt, .vertex_buffer_table_count = 10,
      .fragment_buffer_table = ft, .fragment_buffer_table_count = 10,
      .deferred = 1,
   };
   int rc = rwa_render_draw(r, &d, why, sizeof(why));
   check(rc == 0, "%s: rwa_render_draw: %s", tag, why);
   if (rc != 0)
      return 0;
   if (bench_reps) {
      struct rwa_texture_shape bs = cs;
      bs.type = TYPE_2D; bs.sample_count = 1; bs.usage = USAGE_READ | USAGE_RT;
      struct rwa_texture *bout = rwa_texture_create(dev, &bs, why, sizeof(why));
      const unsigned z3[3] = { 0, 0, 0 }, sz3[3] = { TW, TH, 1 };
      struct rwa_draw dn = d;
      dn.clear_color = NULL; dn.clear_colors = NULL; dn.clear_color_mask = 0; dn.clear_depth = NULL;
      struct rwa_depth_stencil_state dsa = dss;
      dsa.depth_compare_function = 7;           /* Always: draws 2..N shade every pixel, as the first */
      struct rwa_depth_stencil *dst2 = rwa_depth_stencil_create(dev, &dsa, why, sizeof(why));
      if (dst2) dn.depth_stencil = dst2;
      check(rwa_finish(dev, why, sizeof(why)) == 0, "%s: warm-up finish: %s", tag, why);
      double tot_s = 0, tot_f = 0;
      for (unsigned k = 0; k < bench_reps && bout; k++) {
         double t0 = now_ms();
         for (unsigned i = 0; i < bench_draws; i++) {
            rc = rwa_render_draw(r, i ? &dn : &d, why, sizeof(why));
            check(rc == 0, "%s: bench draw: %s", tag, why);
         }
         rc = rwa_texture_copy(bout, 0, 0, z3, color, 0, 0, z3, sz3, why, sizeof(why));
         check(rc == 0, "%s: bench resolve: %s", tag, why);
         double t1 = now_ms();
         check(rwa_finish(dev, why, sizeof(why)) == 0, "%s: bench finish: %s", tag, why);
         double t2 = now_ms();
         printf("BENCH %s %ux%u draws %u: frame %u submit %.1f ms finish %.1f ms\n", tag, TW, TH, bench_draws, k, t1 - t0, t2 - t1);
         if (k) { tot_s += t1 - t0; tot_f += t2 - t1; }
      }
      if (bench_reps > 1)
         printf("BENCH %s %ux%u draws %u: average of %u (first excluded): submit %.1f ms, finish %.1f ms\n", tag, TW, TH,
                bench_draws, bench_reps - 1, tot_s / (bench_reps - 1), tot_f / (bench_reps - 1));
      if (bout) rwa_texture_destroy(bout);
      if (dst2) rwa_depth_stencil_destroy(dst2);
   }

   /* the drawable: a one-sample texture of the same format, a sentinel first, then the resolve
    * (or, one sample, the copy -endEncoding makes into it) */
   const struct rwa_texture_shape rs = {
      .pixel_format = cf->mtl, .type = TYPE_2D, .width = TW, .height = TH, .depth = 1,
      .array_length = 1, .mip_levels = 1, .sample_count = 1, .usage = USAGE_READ | USAGE_RT,
   };
   struct rwa_texture *out = rwa_texture_create(dev, &rs, why, sizeof(why));
   check(out != NULL, "%s: drawable: %s", tag, why);
   if (!out)
      return 0;
   uint8_t *px = calloc((size_t)TW * TH, 8);
   if (!px) return 0;
   const float sent[4] = { 0.25f, 0.5f, 0.75f, 0.375f };
   for (unsigned p = 0; p < TW * TH; p++)
      encode(cf, sent, px + p * cf->bytes);
   const unsigned zero[3] = { 0, 0, 0 }, size[3] = { TW, TH, 1 };
   check(rwa_texture_write(out, 0, 0, zero, size, px, 0, why, sizeof(why)) == 0,
         "%s: sentinel write: %s", tag, why);
   rc = rwa_texture_copy(out, 0, 0, zero, color, 0, 0, zero, size, why, sizeof(why));
   check(rc == 0, "%s: resolve (rwa_texture_copy): %s", tag, why);
   check(rwa_finish(dev, why, sizeof(why)) == 0, "%s: rwa_finish: %s", tag, why);
   memset(px, 0, (size_t)TW * TH * 8);
   rc = rwa_texture_read(out, 0, 0, zero, size, px, 0, why, sizeof(why));
   check(rc == 0, "%s: read back: %s", tag, why);
   unsigned sentinel = 0, cleared = 0, drawn = 0, nonfinite = 0;
   float sum[4] = { 0 };
   for (unsigned p = 0; p < TW * TH; p++) {
      float v[4];
      decode(cf, px + p * cf->bytes, v);
      if (!isfinite(v[0]) || !isfinite(v[1]) || !isfinite(v[2]) || !isfinite(v[3])) {
         nonfinite++;
         continue;
      }
      float ds_ = 0, dc = 0;
      for (int c = 0; c < 4; c++) {
         ds_ += fabsf(v[c] - sent[c]);
         dc += fabsf(v[c] - clear[c]);
         sum[c] += v[c];
      }
      if (ds_ < 0.02f)
         sentinel++;
      else if (dc < 0.02f)
         cleared++;
      else
         drawn++;
   }
   printf("%s: %u drawn, %u cleared only, %u sentinel left, %u NaN/Inf; mean %.3f %.3f %.3f %.3f\n",
          tag, drawn, cleared, sentinel, nonfinite, sum[0] / (TW * TH), sum[1] / (TW * TH),
          sum[2] / (TW * TH), sum[3] / (TW * TH));
   check(sentinel == 0, "%s: %u texels of the drawable never written (resolve did not land)", tag, sentinel);
   check(drawn > 0, "%s: the draw covered nothing (only the clear)", tag);
   check(nonfinite == 0, "%s: %u NaN/Inf texels", tag, nonfinite);
   rwa_texture_destroy(out);
   rwa_texture_destroy(color);
   rwa_texture_destroy(depth);
   rwa_depth_stencil_destroy(dst);
   uint64_t h = 1469598103934665603ull;
   for (unsigned i = 0; i < TW * TH * cf->bytes; i++)
      h = (h ^ px[i]) * 1099511628211ull;
   printf("%s: drawable hash %016llx\n", tag, (unsigned long long)h);
   free(px);
   rwa_render_destroy(r);
   return h;
}

/* CEL_FILL=W,H,LAYERS,REPS with argv[1] = fragpos.bc: what CoreAnimation's compositor needs from the GPU, measured
 * without CoreAnimation. LAYERS full-screen quads of a trivial shader (fragPos) into one BGRA8 target, blended
 * One / OneMinusSourceAlpha (CA's "sov", its usual layer blend) and then unblended, and LAYERS full-screen
 * texture copies; each frame finished and timed. */
static int
fill_bench(const char *path, unsigned W, unsigned H, unsigned layers, unsigned reps)
{
   char why[WHY] = "";
   FILE *fp = fopen(path, "rb");
   if (!fp) { perror(path); return 1; }
   fseek(fp, 0, SEEK_END); long n = ftell(fp); fseek(fp, 0, SEEK_SET);
   void *bc = malloc(n);
   if (!bc || fread(bc, 1, n, fp) != (size_t)n) { fclose(fp); return 1; }
   fclose(fp);
   struct rwa_device *dev = rwa_device_open(why, sizeof(why));
   if (!dev) { printf("rwa_device_open: %s\n", why); return 1; }
   printf("fill: device is \"%s\"\n", rwa_device_name(dev));
   const struct rwa_texture_shape ts = {
      .pixel_format = 80, .type = TYPE_2D, .width = W, .height = H, .depth = 1, .array_length = 1,
      .mip_levels = 1, .sample_count = 1, .usage = USAGE_READ | USAGE_RT,
   };
   struct rwa_texture *t = rwa_texture_create(dev, &ts, why, sizeof(why));
   struct rwa_texture *src = rwa_texture_create(dev, &ts, why, sizeof(why));
   if (!t || !src) { printf("targets: %s\n", why); return 1; }
   const float clear[4] = { 0, 0, 0, 1 };
   for (int blend = 1; blend >= 0; blend--) {
      struct rwa_render_shape shape = { .color_count = 1, .sample_count = 1 };
      shape.color_format[0] = 80;
      if (blend) {
         shape.color_blend[0] = (struct rwa_color_blend){ .blending_enabled = 1,
            .source_rgb_blend_factor = 1, .destination_rgb_blend_factor = 5,
            .source_alpha_blend_factor = 1, .destination_alpha_blend_factor = 5, .write_mask = 0xf };
         shape.color_blend_count = 1;
      }
      struct rwa_render_info info = { 0 };
      struct rwa_render *r = rwa_render_create(dev, NULL, 0, NULL, bc, n, "fragPos", &shape, &info, why, sizeof(why));
      if (!r) { printf("fill: rwa_render_create: %s\n", why); return 1; }
      struct rwa_buffer *fb[16] = { 0 };
      for (unsigned i = 0; i < info.fragment_buffers && i < 16; i++) {
         fb[i] = rwa_buffer_create(dev, 48, why, sizeof(why));
         if (fb[i]) memset(rwa_buffer_map(fb[i]), 0x40, 48);
      }
      struct rwa_texture *colors[1] = { t };
      struct rwa_draw d = {
         .color = colors, .color_count = 1, .clear_color = clear,
         .fragment = { .buffers = fb, .buffer_count = info.fragment_buffers < 16 ? info.fragment_buffers : 16 },
         .primitive = 4, .vertex_start = 0, .vertex_count = 4, .instance_count = 1, .deferred = 1,
      };
      double tot = 0;
      for (unsigned k = 0; k <= reps; k++) {
         double t0 = now_ms();
         for (unsigned i = 0; i < layers; i++) {
            d.clear_color = i ? NULL : clear;
            if (rwa_render_draw(r, &d, why, sizeof(why)) != 0) { printf("fill draw: %s\n", why); return 1; }
         }
         if (rwa_finish(dev, why, sizeof(why)) != 0) { printf("fill finish: %s\n", why); return 1; }
         double ms = now_ms() - t0;
         if (k) tot += ms;
      }
      printf("FILL %ux%u %u layers %s: %.1f ms a frame (average of %u)\n", W, H, layers,
             blend ? "blended One/OneMinusSrcAlpha" : "opaque", tot / reps, reps);
      rwa_render_destroy(r);
   }
   const unsigned z3[3] = { 0, 0, 0 }, sz3[3] = { W, H, 1 };
   double tot = 0;
   for (unsigned k = 0; k <= reps; k++) {
      double t0 = now_ms();
      for (unsigned i = 0; i < layers; i++)
         if (rwa_texture_copy(t, 0, 0, z3, src, 0, 0, z3, sz3, why, sizeof(why)) != 0) { printf("copy: %s\n", why); return 1; }
      if (rwa_finish(dev, why, sizeof(why)) != 0) { printf("copy finish: %s\n", why); return 1; }
      if (k) tot += now_ms() - t0;
   }
   printf("FILL %ux%u %u full-screen texture copies: %.1f ms a frame (average of %u)\n", W, H, layers, tot / reps, reps);
   /* the check that the quads drew: the last opaque frame's centre pixel is not the clear */
   uint8_t px[4] = { 0 };
   const unsigned c3[3] = { W / 2, H / 2, 0 }, one[3] = { 1, 1, 1 };
   if (rwa_texture_read(t, 0, 0, c3, one, px, 0, why, sizeof(why)) == 0)
      printf("FILL centre pixel after the copies: %02x %02x %02x %02x\n", px[0], px[1], px[2], px[3]);
   rwa_texture_destroy(t);
   rwa_texture_destroy(src);
   rwa_device_close(dev);
   return 0;
}

/*
 * Boot #34 plan step 1, the TWRP stand-in for an IOSurface imported in place: an ION buffer (a dma-buf,
 * uncached) is what rwa_texture_from_surface is handed where iOS hands it an IOSurface ID, through freedreno's
 * dma-buf import and fd-kgsl's GPUOBJ_IMPORT. Checks that the GPU reads the buffer's own pages and that what it
 * draws lands in them (byte for byte the same frame as an ordinary texture), and times a blended full-screen
 * layer into the import against the old copy-in + write-back. CEL_IMPORT=W,H,REPS, argv[1] = fragpos.bc.
 */
#include <errno.h>
#include <fcntl.h>
#include <sys/ioctl.h>
#include <sys/mman.h>
#include <unistd.h>

static int
ion_buffer(size_t len, int *out_fd)
{
   int ion = open("/dev/ion", O_RDONLY | O_CLOEXEC);
   if (ion < 0) { perror("/dev/ion"); return -1; }
   /* legacy ION (msm 4.4/4.9): ALLOC gives a handle, SHARE a dma-buf fd. System heap, id 25 on msm. */
   struct { size_t len, align; unsigned heap_id_mask, flags; int handle; } a = {
      .len = len, .align = 4096, .heap_id_mask = 1u << 25, .flags = 0 };
   struct { int handle, fd; } sh = { 0, -1 };
   unsigned long alloc_req = _IOWR('I', 0, a), share_req = _IOWR('I', 4, sh);
   if (ioctl(ion, alloc_req, &a) == 0) {
      sh.handle = a.handle;
      if (ioctl(ion, share_req, &sh) != 0) { perror("ION_IOC_SHARE"); close(ion); return -1; }
      printf("IMPORT ion (legacy): handle %d -> dma-buf fd %d, %zu bytes\n", a.handle, sh.fd, len);
      *out_fd = sh.fd;
      return ion;
   }
   int e = errno;
   /* ION since 4.12: ALLOC gives the fd directly */
   struct { uint64_t len; unsigned heap_id_mask, flags, fd, unused; } n = {
      .len = len, .heap_id_mask = 1u << 25, .flags = 0 };
   if (ioctl(ion, _IOWR('I', 0, n), &n) == 0) {
      printf("IMPORT ion (4.12+): dma-buf fd %u, %zu bytes\n", n.fd, len);
      *out_fd = (int)n.fd;
      return ion;
   }
   printf("IMPORT ion alloc failed: legacy %s, new %s\n", strerror(e), strerror(errno));
   close(ion);
   return -1;
}

static uint64_t
fnv(const uint8_t *p, unsigned W, unsigned H, size_t pitch)
{
   uint64_t h = 1469598103934665603ull;
   for (unsigned y = 0; y < H; y++)
      for (unsigned x = 0; x < W * 4; x++)
         h = (h ^ p[y * pitch + x]) * 1099511628211ull;
   return h;
}

static int
import_test(const char *path, unsigned W, unsigned H, unsigned reps)
{
   char why[WHY] = "";
   FILE *fp = fopen(path, "rb");
   if (!fp) { perror(path); return 1; }
   fseek(fp, 0, SEEK_END); long n = ftell(fp); fseek(fp, 0, SEEK_SET);
   void *bc = malloc(n);
   if (!bc || fread(bc, 1, n, fp) != (size_t)n) { fclose(fp); return 1; }
   fclose(fp);
   size_t pitch = ((size_t)W * 4 + 255) & ~(size_t)255;   /* a5xx: 64 texels (the phone's surfaces: 4608 at 1125) */
   size_t len = (pitch * H + 4095) & ~(size_t)4095;
   int fd = -1, ion = ion_buffer(len, &fd);
   if (ion < 0) return 1;
   uint8_t *cpu = mmap(NULL, len, PROT_READ | PROT_WRITE, MAP_SHARED, fd, 0);
   if (cpu == MAP_FAILED) { perror("mmap dma-buf"); return 1; }
   for (size_t i = 0; i < len; i += 4) { cpu[i] = 0xc0; cpu[i + 1] = 0x40; cpu[i + 2] = 0x20; cpu[i + 3] = 0xff; }

   struct rwa_device *dev = rwa_device_open(why, sizeof(why));
   if (!dev) { printf("rwa_device_open: %s\n", why); return 1; }
   printf("IMPORT device \"%s\", %ux%u, %zu bytes a row\n", rwa_device_name(dev), W, H, pitch);
   const struct rwa_texture_shape ts = {
      .pixel_format = 80, .type = TYPE_2D, .width = W, .height = H, .depth = 1, .array_length = 1,
      .mip_levels = 1, .sample_count = 1, .usage = USAGE_READ | USAGE_RT,
   };
   double t0 = now_ms();
   struct rwa_texture *imp = rwa_texture_from_surface(dev, &ts, fd, 0, (unsigned)pitch, why, sizeof(why));
   if (!imp) { printf("IMPORT FAIL rwa_texture_from_surface: %s\n", why); return 1; }
   printf("IMPORT texture made in %.2f ms\n", now_ms() - t0);
   struct rwa_texture *own = rwa_texture_create(dev, &ts, why, sizeof(why));
   if (!own) { printf("own: %s\n", why); return 1; }
   uint8_t *host = malloc((size_t)W * H * 4);
   const unsigned z3[3] = { 0, 0, 0 }, sz3[3] = { W, H, 1 };

   /* 1. the GPU reads the buffer's pages: import -> own (a GPU copy), own read back */
   if (rwa_texture_copy(own, 0, 0, z3, imp, 0, 0, z3, sz3, why, sizeof(why)) != 0 ||
       rwa_finish(dev, why, sizeof(why)) != 0 ||
       rwa_texture_read(own, 0, 0, z3, sz3, host, 0, why, sizeof(why)) != 0) {
      printf("IMPORT FAIL read path: %s\n", why); return 1;
   }
   unsigned bad = 0;
   for (size_t i = 0; i < (size_t)W * H; i++)
      bad += !(host[4 * i] == 0xc0 && host[4 * i + 1] == 0x40 && host[4 * i + 2] == 0x20 && host[4 * i + 3] == 0xff);
   printf("IMPORT %s GPU read of the buffer: %u of %u pixels differ from what the CPU wrote\n",
          bad ? "FAIL" : "PASS", bad, W * H);
   int fails = bad != 0;

   /* 2. the GPU writes the buffer's pages: the same opaque fragPos frame into both, compared byte for byte */
   struct rwa_render_shape shape = { .color_count = 1, .sample_count = 1 };
   shape.color_format[0] = 80;
   struct rwa_render_info info = { 0 };
   struct rwa_render *r = rwa_render_create(dev, NULL, 0, NULL, bc, n, "fragPos", &shape, &info, why, sizeof(why));
   if (!r) { printf("rwa_render_create: %s\n", why); return 1; }
   struct rwa_buffer *fb[16] = { 0 };
   for (unsigned i = 0; i < info.fragment_buffers && i < 16; i++) {
      fb[i] = rwa_buffer_create(dev, 48, why, sizeof(why));
      if (fb[i]) memset(rwa_buffer_map(fb[i]), 0x40, 48);
   }
   const float clear[4] = { 0, 0, 0, 1 };
   struct rwa_texture *colors[1] = { imp };
   struct rwa_draw d = {
      .color = colors, .color_count = 1, .clear_color = clear,
      .fragment = { .buffers = fb, .buffer_count = info.fragment_buffers < 16 ? info.fragment_buffers : 16 },
      .primitive = 4, .vertex_start = 0, .vertex_count = 4, .instance_count = 1, .deferred = 1,
   };
   for (int k = 0; k < 2; k++) {
      colors[0] = k ? own : imp;
      if (rwa_render_draw(r, &d, why, sizeof(why)) != 0 || rwa_finish(dev, why, sizeof(why)) != 0) {
         printf("IMPORT FAIL draw: %s\n", why); return 1;
      }
   }
   if (rwa_texture_read(own, 0, 0, z3, sz3, host, 0, why, sizeof(why)) != 0) { printf("read: %s\n", why); return 1; }
   uint64_t h_own = fnv(host, W, H, (size_t)W * 4), h_imp = fnv(cpu, W, H, pitch);
   bool unchanged = cpu[(H / 2) * pitch + (W / 2) * 4] == 0xc0 && cpu[(H / 2) * pitch + (W / 2) * 4 + 1] == 0x40;
   printf("IMPORT %s GPU write into the buffer: frame %016llx in the buffer's pages, %016llx in an ordinary texture"
          "%s; centre %02x %02x %02x %02x\n", h_own == h_imp && !unchanged ? "PASS" : "FAIL",
          (unsigned long long)h_imp, (unsigned long long)h_own, unchanged ? " (buffer unchanged)" : "",
          cpu[(H / 2) * pitch + (W / 2) * 4], cpu[(H / 2) * pitch + (W / 2) * 4 + 1],
          cpu[(H / 2) * pitch + (W / 2) * 4 + 2], cpu[(H / 2) * pitch + (W / 2) * 4 + 3]);
   fails += !(h_own == h_imp && !unchanged);
   rwa_render_destroy(r);

   /* 3. cost: one blended full-screen layer into each, and the old copy-in + write-back of a whole surface */
   shape.color_blend[0] = (struct rwa_color_blend){ .blending_enabled = 1, .source_rgb_blend_factor = 1,
      .destination_rgb_blend_factor = 5, .source_alpha_blend_factor = 1, .destination_alpha_blend_factor = 5,
      .write_mask = 0xf };
   shape.color_blend_count = 1;
   r = rwa_render_create(dev, NULL, 0, NULL, bc, n, "fragPos", &shape, &info, why, sizeof(why));
   if (!r) { printf("rwa_render_create: %s\n", why); return 1; }
   d.clear_color = NULL;
   for (int k = 0; k < 2; k++) {
      colors[0] = k ? own : imp;
      double tot = 0;
      for (unsigned i = 0; i <= reps; i++) {
         double a = now_ms();
         if (rwa_render_draw(r, &d, why, sizeof(why)) != 0 || rwa_finish(dev, why, sizeof(why)) != 0) {
            printf("blend draw: %s\n", why); return 1;
         }
         if (i) tot += now_ms() - a;
      }
      printf("IMPORT blended full-screen layer into %s: %.2f ms (average of %u)\n",
             k ? "an ordinary texture" : "the imported buffer", tot / reps, reps);
   }
   rwa_render_destroy(r);
   double tin = 0, tout = 0;
   for (unsigned i = 0; i <= reps; i++) {
      double a = now_ms();
      if (rwa_texture_write(own, 0, 0, z3, sz3, cpu, (unsigned)pitch, why, sizeof(why)) != 0 ||
          rwa_finish(dev, why, sizeof(why)) != 0) { printf("write: %s\n", why); return 1; }
      double b = now_ms();
      if (rwa_texture_read(own, 0, 0, z3, sz3, host, 0, why, sizeof(why)) != 0) { printf("read: %s\n", why); return 1; }
      double c = now_ms();
      if (i) { tin += b - a; tout += c - b; }
   }
   printf("IMPORT old copy path for the same surface: copy-in %.2f ms + write-back %.2f ms (average of %u)\n",
          tin / reps, tout / reps, reps);
   rwa_texture_destroy(imp);
   rwa_texture_destroy(own);
   rwa_device_close(dev);
   munmap(cpu, len);
   close(fd);
   close(ion);
   printf("IMPORT RESULT %s\n", fails ? "FAIL" : "PASS");
   return fails ? 1 : 0;
}

int
main(int argc, char **argv)
{
   const char *ie = getenv("CEL_IMPORT");
   if (ie && argc > 1) {
      unsigned W, H, R;
      if (sscanf(ie, "%u,%u,%u", &W, &H, &R) != 3) { fprintf(stderr, "CEL_IMPORT=W,H,REPS\n"); return 2; }
      return import_test(argv[1], W, H, R);
   }
   const char *fe = getenv("CEL_FILL");
   if (fe && argc > 1) {
      unsigned W, H, L, R;
      if (sscanf(fe, "%u,%u,%u,%u", &W, &H, &L, &R) != 4) { fprintf(stderr, "CEL_FILL=W,H,LAYERS,REPS\n"); return 2; }
      setenv("RWA_SOFTWARE", "1", 0);
      return fill_bench(argv[1], W, H, L, R);
   }
   if (argc < 2) {
      fprintf(stderr, "usage: %s DEFAULT.metallib [COLOR_FORMATS] [SAMPLE_COUNTS]\n", argv[0]);
      return 2;
   }
   FILE *fp = fopen(argv[1], "rb");
   if (!fp) {
      perror(argv[1]);
      return 2;
   }
   fseek(fp, 0, SEEK_END);
   size_t size = (size_t)ftell(fp);
   fseek(fp, 0, SEEK_SET);
   uint8_t *lib_bytes = malloc(size);
   if (!lib_bytes || fread(lib_bytes, 1, size, fp) != size) {
      fprintf(stderr, "reading %s failed\n", argv[1]);
      return 2;
   }
   fclose(fp);
   struct air_metallib lib;
   const char *err = NULL;
   if (!air_metallib_parse(NULL, lib_bytes, size, &lib, &err)) {
      fprintf(stderr, "%s: %s\n", argv[1], err ? err : "not a metallib");
      return 2;
   }
   const void *vbc = NULL, *fbc = NULL;
   size_t vsize = 0, fsize = 0;
   for (unsigned i = 0; i < lib.num_functions; i++) {
      if (!strcmp(lib.functions[i].name, "celosia::vertexShader")) {
         vbc = lib.functions[i].bitcode;
         vsize = lib.functions[i].bitcode_size;
      } else if (!strcmp(lib.functions[i].name, "celosia::fragmentShader")) {
         fbc = lib.functions[i].bitcode;
         fsize = lib.functions[i].bitcode_size;
      }
   }
   if (!vbc || !fbc) {
      fprintf(stderr, "%s: no celosia::vertexShader / celosia::fragmentShader among %u functions\n",
              argv[1], lib.num_functions);
      return 2;
   }

   /* The modules' own constant tables (air.function_constants), as apply_function_constants
    * matches them: a constant given by index only (DrgMetal from Metal's indexed storage, as
    * MercuryPosterExtension sets them) matches the entry with that index. */
   for (unsigned m = 0; m < 2; m++) {
      struct air_constant_value *cv = NULL;
      unsigned n = air_module_function_constants(NULL, m ? fbc : vbc, m ? fsize : vsize, &cv);
      printf("constants of celosia::%s: %u\n", m ? "fragmentShader" : "vertexShader", n);
      for (unsigned i = 0; i < n; i++) {
         printf("  index %u name %s\n", cv[i].index, cv[i].name ? cv[i].name : "(none)");
         if (cv[i].name && !strcmp(cv[i].name, "hasSecondaryTextures"))
            check(cv[i].index == 0, "hasSecondaryTextures is index %u, not 0", cv[i].index);
         if (cv[i].name && !strcmp(cv[i].name, "isiPad"))
            check(cv[i].index == 1, "isiPad is index %u, not 1", cv[i].index);
      }
      if (m == 1)
         check(n == 2, "celosia::fragmentShader has %u constants, not 2", n);
   }

   unsigned cfs[8], ncf = 0, sams[4], nsam = 0;
   for (const char *a = argc > 2 ? argv[2] : "80,115"; a && *a && ncf < 8; a = strchr(a, ',') ? strchr(a, ',') + 1 : NULL)
      cfs[ncf++] = (unsigned)strtoul(a, NULL, 0);
   for (const char *a = argc > 3 ? argv[3] : "4,1"; a && *a && nsam < 4; a = strchr(a, ',') ? strchr(a, ',') + 1 : NULL)
      sams[nsam++] = (unsigned)strtoul(a, NULL, 0);

   const char *be = getenv("CEL_BENCH");
   if (be && sscanf(be, "%u,%u,%u,%u", &TW, &TH, &bench_draws, &bench_reps) != 4) {
      fprintf(stderr, "CEL_BENCH=W,H,DRAWS,REPS\n");
      return 2;
   }
   setenv("RWA_SOFTWARE", "1", 0);
   char why[WHY] = "";
   struct rwa_device *dev = rwa_device_open(why, sizeof(why));
   if (!dev) {
      printf("rwa_device_open: %s\n", why);
      return 1;
   }
   printf("celosia: device is \"%s\"\n", rwa_device_name(dev));

   for (unsigned i = 0; i < sizeof(fmts) / sizeof(fmts[0]); i++) {
      mip_case(dev, &fmts[i], USAGE_READ);
      mip_case(dev, &fmts[i], USAGE_READ | USAGE_RT);
   }

   /* the 12 textures: EXR-like half float for the even slots, PNG-like RGBA8 for the odd */
   struct rwa_texture *tex[12];
   for (unsigned i = 0; i < 12; i++)
      tex[i] = loaded_texture(dev, fmt_of(i & 1 ? 70 : 115), i);
   bool have = true;
   for (unsigned i = 0; i < 12; i++)
      have = have && tex[i];
   for (unsigned c = 0; c < ncf && have; c++) {
      const struct fmt *cf = fmt_of(cfs[c]);
      if (!cf) {
         printf("colour format %u is not in this test's table\n", cfs[c]);
         failed++;
         continue;
      }
      for (unsigned s = 0; s < nsam; s++) {
         uint64_t h[2][2];
         if (bench_reps) {
            frame(dev, vbc, vsize, fbc, fsize, cf, sams[s], 0, 1, tex);
            continue;
         }
         for (unsigned sec = 0; sec < 2; sec++)
            for (unsigned bi = 0; bi < 2; bi++)
               h[sec][bi] = frame(dev, vbc, vsize, fbc, fsize, cf, sams[s], sec, bi, tex);
         for (unsigned sec = 0; sec < 2; sec++)
            check(h[sec][0] != 0 && h[sec][0] == h[sec][1],
                  "frame %s x%u secondary %u: constants by index drew %016llx, by name %016llx",
                  cf->name, sams[s], sec, (unsigned long long)h[sec][1], (unsigned long long)h[sec][0]);
         printf("frame %s x%u: secondary 0 vs 1 %s (by name %016llx / %016llx)\n", cf->name, sams[s],
                h[0][0] != h[1][0] ? "DIFFER (the constant takes effect)" : "are the same",
                (unsigned long long)h[0][0], (unsigned long long)h[1][0]);
      }
   }
   printf("celosia: %u of %u checks failed\n", failed, checks);
   rwa_device_close(dev);
   return failed == 0 ? 0 : 1;
}
