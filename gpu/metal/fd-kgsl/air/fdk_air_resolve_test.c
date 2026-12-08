/*
 * Nokia DRG (Metal route C): does a multisample render + resolve work on THIS GPU (Adreno 512, freedreno a5xx)?
 *
 * Why: MercuryPosterExtension (the iOS 27 wallpaper) asks -supportsTextureSampleCount: 2 (or 4) and gives up
 * when told no (drg/BOOTLOG.md, boot #27). DrgMetal says no today (drgmetal.m, -supportsSampleCount: returns
 * count == 1). Its resolve is -endEncoding queueing rwa_texture_copy(resolveTexture <- multisample attachment).
 * Before DrgMetal may say yes, every step it would then take is run here, through the same library calls:
 *
 *   rwa_texture_create   MTLTextureType2DMultisample, sampleCount N, the attachment
 *   rwa_render_create    a pipeline with rasterSampleCount N
 *   rwa_render_draw      clear + draw into it
 *   rwa_texture_copy     DrgMetal's resolve, into a one-sample MTLTextureType2D
 *   rwa_texture_read     the resolved texels
 *
 * The draw is fragpos.bc's fragPos (writes position.xy, 0, 1: alpha is 1 wherever it drew) with the library's
 * generated vertex stage, over a 4x4 target cleared to 0:
 *   uniform  4 vertices, the whole quad: every sample of every pixel covered -> resolved == one-sample render
 *   split    3 vertices, the first triangle: pixels on its hypotenuse are partly covered, so a resolve that
 *            AVERAGES gives alpha k/N with 0 < k < N there. A copy of one sample would only ever give 0 or 1.
 * Every resolved pixel must be alpha = k/N (k whole) and rgb = alpha * the one-sample render's rgb.
 *
 *   air_resolve_test FRAGPOS.bc [FORMAT,...]     (MTLPixelFormat; default 125,115,80,70)
 * Prints "resolve: X of Y checks failed" and exits 0 only when X is 0 and a partial pixel was seen for every N.
 */
#include <math.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "air_metal.h"

#define MAXPIX 256   /* the target is TW x TH (RS_W, RS_H; default 4 x 4), at most 256 pixels */
static unsigned TW = 4, TH = 4;
#define WHY 1024

enum { TYPE_2D = 2, TYPE_2D_MS = 4, USAGE_READ = 1, USAGE_RT = 4 };

static float
half_to_float(uint16_t h)
{
   unsigned s = h >> 15, e = (h >> 10) & 31, m = h & 1023;
   float v;
   if (e == 0)
      v = ldexpf((float)m, -24);
   else if (e == 31)
      v = m ? NAN : INFINITY;
   else
      v = ldexpf((float)(m | 1024), (int)e - 25);
   return s ? -v : v;
}

static unsigned
texel_bytes(unsigned f)
{
   return f == 125 ? 16 : f == 115 ? 8 : 4;
}

static const char *
format_name(unsigned f)
{
   switch (f) {
   case 125: return "RGBA32Float";
   case 115: return "RGBA16Float";
   case 80: return "BGRA8Unorm";
   case 70: return "RGBA8Unorm";
   default: return "?";
   }
}

static float
tolerance(unsigned f)
{
   return f == 125 ? 1e-4f : f == 115 ? 4e-3f : 2.5f / 255.0f;
}

static void
decode(unsigned f, const uint8_t *t, float out[4])
{
   if (f == 125) {
      memcpy(out, t, 16);
   } else if (f == 115) {
      uint16_t h[4];
      memcpy(h, t, 8);
      for (int i = 0; i < 4; i++)
         out[i] = half_to_float(h[i]);
   } else if (f == 80) {
      out[0] = t[2] / 255.0f; out[1] = t[1] / 255.0f; out[2] = t[0] / 255.0f; out[3] = t[3] / 255.0f;
   } else {
      for (int i = 0; i < 4; i++)
         out[i] = t[i] / 255.0f;
   }
}

static uint8_t *bitcode;
static size_t bitcode_size;

/* One pass: a target of `samples` (1 = plain 2D) drawn with `verts` vertices; for samples > 1 resolved into a
 * plain 2D texture with rwa_texture_copy. The resolved (or plain) texels decoded into px. 0, or -1 + printed. */
static int
pass(struct rwa_device *dev, unsigned fmt, unsigned samples, unsigned ms_usage, unsigned verts,
     float px[MAXPIX][4])
{
   char why[WHY] = "";
   struct rwa_render_shape shape = { .color_count = 1, .sample_count = samples };
   shape.color_format[0] = fmt;
   struct rwa_render_info info = { 0 };
   struct rwa_render *r = rwa_render_create(dev, NULL, 0, NULL, bitcode, bitcode_size, "fragPos", &shape,
                                            &info, why, sizeof(why));
   if (!r) {
      printf("  rwa_render_create (%u samples): %s\n", samples, why);
      return -1;
   }
   struct rwa_buffer *bufs[16] = { 0 };
   unsigned nbuf = info.fragment_buffers < 16 ? info.fragment_buffers : 16;
   for (unsigned i = 0; i < nbuf; i++) {
      bufs[i] = rwa_buffer_create(dev, 48, why, sizeof(why));
      if (!bufs[i]) {
         printf("  rwa_buffer_create: %s\n", why);
         return -1;
      }
      memset(rwa_buffer_map(bufs[i]), 0, 48);
   }
   const struct rwa_texture_shape ats = {
      .pixel_format = fmt, .type = samples > 1 ? TYPE_2D_MS : TYPE_2D,
      .width = TW, .height = TH, .depth = 1, .array_length = 1, .mip_levels = 1,
      .sample_count = samples, .usage = samples > 1 ? ms_usage : (USAGE_READ | USAGE_RT),
   };
   struct rwa_texture *att = rwa_texture_create(dev, &ats, why, sizeof(why));
   if (!att) {
      printf("  rwa_texture_create (%u-sample attachment, usage %u): %s\n", samples, ats.usage, why);
      return -1;
   }
   struct rwa_texture *color[1] = { att };
   /* blue with alpha 0: a pixel the pass cleared and did not draw reads (0, 0, 1, 0), so a pass that never
    * happened (recycled memory) cannot pass for one that did */
   const float clear[4] = { 0, 0, 1, 0 };
   /* RS_EXP (multisample passes only): clearonly = rwa_render_clear and no draw; noclear = draw with no clear;
    * finish = rwa_finish between the pass and the resolve */
   const char *exp = getenv("RS_EXP");
   bool ms = samples > 1 && exp;
   const struct rwa_draw d = {
      .color = color, .color_count = 1,
      .clear_color = ms && !strcmp(exp, "noclear") ? NULL : clear,
      .fragment = { .buffers = bufs, .buffer_count = nbuf },
      .primitive = 4 /* MTLPrimitiveTypeTriangleStrip */, .vertex_start = 0, .vertex_count = verts,
   };
   if (ms && !strcmp(exp, "clearonly")) {
      if (rwa_render_clear(dev, &d, why, sizeof(why)) != 0) {
         printf("  rwa_render_clear (%u samples): %s\n", samples, why);
         return -1;
      }
   } else if (rwa_render_draw(r, &d, why, sizeof(why)) != 0) {
      printf("  rwa_render_draw (%u samples, %u vertices): %s\n", samples, verts, why);
      return -1;
   }
   if (ms && !strcmp(exp, "finish") && rwa_finish(dev, why, sizeof(why)) != 0) {
      printf("  rwa_finish after the pass: %s\n", why);
      return -1;
   }
   struct rwa_texture *out = att;
   /* ms_usage == 99 with one sample: the control, a one-sample -> one-sample rwa_texture_copy */
   if (samples > 1 || ms_usage == 99) {
      const struct rwa_texture_shape rts = {
         .pixel_format = fmt, .type = TYPE_2D, .width = TW, .height = TH, .depth = 1,
         .array_length = 1, .mip_levels = 1, .sample_count = 1, .usage = USAGE_READ | USAGE_RT,
      };
      out = rwa_texture_create(dev, &rts, why, sizeof(why));
      if (!out) {
         printf("  rwa_texture_create (resolve texture): %s\n", why);
         return -1;
      }
      const unsigned zero[3] = { 0, 0, 0 }, size[3] = { TW, TH, 1 };
      /* The sentinel: the destination is filled with (0.25, 0.5, 0.75, 0.375) first, so a copy that writes
       * nothing is seen as such and not mistaken for whatever recycled memory the texture was given. */
      uint8_t fill[MAXPIX * 16];
      for (unsigned p = 0; p < TW * TH; p++) {
         uint8_t *t = fill + p * texel_bytes(fmt);
         if (fmt == 125) {
            const float v[4] = { 0.25f, 0.5f, 0.75f, 0.375f };
            memcpy(t, v, 16);
         } else if (fmt == 115) {
            const uint16_t v[4] = { 0x3400, 0x3800, 0x3a00, 0x3600 };
            memcpy(t, v, 8);
         } else if (fmt == 80) {
            t[0] = 191; t[1] = 128; t[2] = 64; t[3] = 96;
         } else {
            t[0] = 64; t[1] = 128; t[2] = 191; t[3] = 96;
         }
      }
      if (rwa_texture_write(out, 0, 0, zero, size, fill, 0, why, sizeof(why)) != 0) {
         printf("  rwa_texture_write (the sentinel): %s\n", why);
         return -1;
      }
      if (rwa_texture_copy(out, 0, 0, zero, att, 0, 0, zero, size, why, sizeof(why)) != 0) {
         printf("  rwa_texture_copy (the resolve, %u samples -> 1): %s\n", samples, why);
         return -1;
      }
   }
   if (rwa_finish(dev, why, sizeof(why)) != 0) {
      printf("  rwa_finish: %s\n", why);
      return -1;
   }
   uint8_t raw[MAXPIX * 16];
   const unsigned zero[3] = { 0, 0, 0 }, size[3] = { TW, TH, 1 };
   if (rwa_texture_read(out, 0, 0, zero, size, raw, 0, why, sizeof(why)) != 0) {
      printf("  rwa_texture_read: %s\n", why);
      return -1;
   }
   unsigned sentinel = 0;
   for (unsigned p = 0; p < TW * TH; p++) {
      decode(fmt, raw + p * texel_bytes(fmt), px[p]);
      if (out != att && fabsf(px[p][3] - 0.375f) <= tolerance(fmt) && fabsf(px[p][2] - 0.75f) <= tolerance(fmt))
         sentinel++;
   }
   if (out != att)
      printf("  after the copy %u of %u pixels still hold the sentinel%s\n", sentinel, TW * TH,
             sentinel == TW * TH ? ": THE COPY WROTE NOTHING" : "");
   if (out != att)
      rwa_texture_destroy(out);
   rwa_texture_destroy(att);
   for (unsigned i = 0; i < nbuf; i++)
      rwa_buffer_destroy(bufs[i]);
   rwa_render_destroy(r);
   return 0;
}

static void
print_px(const char *what, float px[MAXPIX][4])
{
   printf("  %s alpha(blue):", what);
   for (unsigned p = 0; p < TW * TH; p++)
      printf("%s%.2f(%.2f)", p % TW ? " " : " | ", px[p][3], px[p][2]);
   printf("\n");
}

int
main(int argc, char **argv)
{
   if (argc < 2) {
      fprintf(stderr, "usage: %s FRAGPOS.bc [FORMAT,...]\n", argv[0]);
      return 2;
   }
   FILE *fp = fopen(argv[1], "rb");
   if (!fp) {
      perror(argv[1]);
      return 2;
   }
   fseek(fp, 0, SEEK_END);
   bitcode_size = (size_t)ftell(fp);
   fseek(fp, 0, SEEK_SET);
   bitcode = malloc(bitcode_size);
   if (!bitcode || fread(bitcode, 1, bitcode_size, fp) != bitcode_size) {
      fprintf(stderr, "reading %s failed\n", argv[1]);
      return 2;
   }
   fclose(fp);

   unsigned formats[8], nfmt = 0;
   const char *arg = argc > 2 ? argv[2] : "125,115,80,70";
   while (arg && *arg && nfmt < 8) {
      formats[nfmt++] = (unsigned)strtoul(arg, NULL, 0);
      arg = strchr(arg, ',');
      if (arg)
         arg++;
   }

   /* a target that is not square tilts the triangle's edge off the 45 degrees on which both of a
    * 2-sample pixel's samples can sit, so that some pixel is cut between its two samples */
   if (getenv("RS_W"))
      TW = (unsigned)atoi(getenv("RS_W"));
   if (getenv("RS_H"))
      TH = (unsigned)atoi(getenv("RS_H"));
   if (!TW || !TH || TW * TH > MAXPIX) {
      fprintf(stderr, "RS_W x RS_H must be 1..%u pixels\n", MAXPIX);
      return 2;
   }
   printf("resolve: target %u x %u\n", TW, TH);
   setenv("RWA_SOFTWARE", "1", 0);
   char why[WHY] = "";
   struct rwa_device *dev = rwa_device_open(why, sizeof(why));
   if (!dev) {
      printf("rwa_device_open: %s\n", why);
      return 1;
   }
   printf("resolve: device is \"%s\"\n", rwa_device_name(dev));

   static const unsigned sample_counts[] = { 2, 4 };
   static const unsigned usages[] = { USAGE_RT, USAGE_RT | USAGE_READ };
   unsigned checks = 0, failed = 0;
   bool partial_seen[2] = { false, false };

   for (unsigned fi = 0; fi < nfmt; fi++) {
      unsigned fmt = formats[fi];
      float ref[MAXPIX][4];
      printf("resolve: --- %s (%u)\n", format_name(fmt), fmt);
      checks++;
      if (pass(dev, fmt, 1, 0, 4, ref) != 0) {
         printf("FAIL  %s: the one-sample reference render\n", format_name(fmt));
         failed++;
         continue;
      }
      printf("  one-sample reference pixel (0,0) = %.4f %.4f %.4f %.4f\n", ref[0][0], ref[0][1], ref[0][2],
             ref[0][3]);
      print_px("one-sample uniform", ref);
      /* controls: the triangle at one sample (which pixels it covers), and a one-sample copy */
      float ctl[MAXPIX][4];
      checks++;
      if (pass(dev, fmt, 1, 0, 3, ctl) != 0) {
         printf("FAIL  %s: the one-sample split render\n", format_name(fmt));
         failed++;
      } else {
         print_px("one-sample split", ctl);
      }
      checks++;
      if (pass(dev, fmt, 1, 99, 4, ctl) != 0) {
         printf("FAIL  %s: the one-sample copy control\n", format_name(fmt));
         failed++;
      } else {
         bool same = true;
         for (unsigned p = 0; p < TW * TH; p++)
            for (int c = 0; c < 4; c++)
               same = same && fabsf(ctl[p][c] - ref[p][c]) <= tolerance(fmt);
         print_px("one-sample copied", ctl);
         printf("%s  %s one-sample rwa_texture_copy control\n", same ? "PASS" : "FAIL", format_name(fmt));
         if (!same)
            failed++;
      }
      for (unsigned si = 0; si < 2; si++) {
         unsigned n = sample_counts[si];
         for (unsigned ui = 0; ui < 2; ui++) {
            for (unsigned verts = 4; verts >= 3; verts--) {
               const char *cfg = verts == 4 ? "uniform" : "split";
               float px[MAXPIX][4];
               checks++;
               printf("  [%u samples, attachment usage %u, %s]\n", n, usages[ui], cfg);
               if (pass(dev, fmt, n, usages[ui], verts, px) != 0) {
                  printf("FAIL  %s %ux usage %u %s: refused or failed (above)\n", format_name(fmt), n,
                         usages[ui], cfg);
                  failed++;
                  continue;
               }
               print_px("resolved", px);
               float tol = tolerance(fmt);
               unsigned bad = 0, partial = 0;
               for (unsigned p = 0; p < TW * TH; p++) {
                  float a = px[p][3];
                  float k = roundf(a * (float)n);
                  bool whole = fabsf(a - k / (float)n) <= tol && k >= 0 && k <= n;
                  bool rgb = true;
                  for (int c = 0; c < 3; c++)
                     rgb = rgb && fabsf(px[p][c] - (a * ref[p][c] + (1.0f - a) * (c == 2 ? 1.0f : 0.0f))) <=
                                     tol * 2;
                  if (verts == 4 && fabsf(a - 1.0f) > tol)
                     whole = false;
                  if (!whole || !rgb) {
                     if (bad < 4)
                        printf("  pixel (%u,%u) = %.4f %.4f %.4f %.4f, wanted alpha k/%u and rgb = alpha * "
                               "%.4f %.4f %.4f\n", p % TW, p / TW, px[p][0], px[p][1], px[p][2], a, n,
                               ref[p][0], ref[p][1], ref[p][2]);
                     bad++;
                  }
                  if (whole && k > 0 && k < n)
                     partial++;
               }
               if (bad) {
                  printf("FAIL  %s %ux usage %u %s: %u pixels wrong\n", format_name(fmt), n, usages[ui], cfg,
                         bad);
                  failed++;
               } else {
                  printf("PASS  %s %ux usage %u %s%s\n", format_name(fmt), n, usages[ui], cfg,
                         verts == 3 ? (partial ? " (partly covered pixels averaged)" : " (no partly covered pixel)")
                                    : "");
                  if (verts == 3 && partial)
                     partial_seen[si] = true;
               }
            }
         }
      }
   }
   printf("resolve: averaging seen at 2 samples: %s, at 4 samples: %s\n", partial_seen[0] ? "yes" : "NO",
          partial_seen[1] ? "yes" : "NO");
   printf("resolve: %u of %u checks failed\n", failed, checks);
   rwa_device_close(dev);
   return failed == 0 && partial_seen[0] && partial_seen[1] ? 0 : 1;
}
