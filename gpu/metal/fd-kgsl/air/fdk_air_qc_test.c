/*
 * air_qc_test: boot #35 follow-up (drg/BOOTLOG.md, 2026-12-12). Run on the Adreno 512 in TWRP, RAM only.
 *
 *   air_qc_test --compile LIB.metallib LIST [FC]
 *       LIST is air2nir --list's output ("name kind size" per line). Every function is built as the window server
 *       builds it, from that function's own bitcode module in the container (as DrgMetal hands it over) -- a
 *       fragment function as a render pipeline (one BGRA8Unorm attachment, this library's generated vertex
 *       stage), a vertex function as a render pipeline with the fragment function VSFRAG (default
 *       path_clear_frag_lpf), a kernel as a compute pipeline -- in a child process of its own, with FD_MESA_DEBUG=shaderdb so freedreno compiles the first
 *       variant at creation and not on its compile thread. An ir3 failure is an assertion in this build: the
 *       child dies of SIGABRT and the next function goes on. FC, when given, is the value of function
 *       constants 0..63 (by index); otherwise none are set. One line per function: ok / refused / SIGNAL n,
 *       and a count at the end. Each child's stderr goes to ERRDIR/<name>.txt (ERRDIR=/tmp/air/qc-err).
 *
 *   air_qc_test --tfb
 *       A texture over a buffer (rwa_texture_from_buffer, fdk-air-integrate.py step 22): 16384-byte buffer,
 *       2D 256x1 RGBA8Unorm over it (the shape backboardd asked for in boot #35), and 2D 40x41 at row 192.
 *       Bytes the CPU wrote through the buffer must come back through the texture, and texels written to
 *       the texture must be in the buffer: one memory.
 *
 *   air_qc_test --surf
 *       Boot #36 (2026-12-12): QuartzCore's surface textures (BGRA8Unorm, the sizes backboardd logged as "Failed to
 *       allocate") with its private usage bits 0x10000 / 0x4000 (fdk-air-integrate.py step 25), and RGBA16Float
 *       textures over buffers at the rows CoreAnimation asked for (256-aligned) and at 1024-aligned rows (the
 *       answer DrgMetal gives from boot #37, scratch/b43-drgmetal.py): which ones this library lays, and that
 *       the laid ones are one memory with their buffer.
 *
 *   air_qc_test --threads LIB.metallib NAME
 *       Boot #38 (2026-12-12): MercuryPosterExtension's VideoToolbox kernel was refused at dispatch ("asks for
 *       512 threads in a threadgroup and the compiled shader takes at most N"). Builds kernel NAME as a compute
 *       pipeline, prints what the pipeline reports (-maxTotalThreadsPerThreadgroup, -threadExecutionWidth), then
 *       dispatches one group of each size 1024..32 (x,1,1) over zeroed 4 MiB buffers and 64x64 textures and
 *       prints which sizes the compiled shader takes.
 *
 * SPDX-License-Identifier: MIT
 */
#include <errno.h>
#include <fcntl.h>
#include <signal.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <sys/types.h>
#include <sys/wait.h>
#include <unistd.h>

#include "air_metal.h"
#include "nir_air.h"

#define WHY 1024
#define MTL_BGRA8 80
#define MTL_RGBA8 70
#define MTL_BGRA8 80
#define MTL_RGBA16F 115
#define MTL_TEX_2D 2

static void *
slurp(const char *path, size_t *size)
{
   FILE *f = fopen(path, "rb");
   if (!f)
      return NULL;
   fseek(f, 0, SEEK_END);
   long n = ftell(f);
   fseek(f, 0, SEEK_SET);
   void *p = malloc(n > 0 ? n : 1);
   if (p && fread(p, 1, n, f) != (size_t)n) {
      free(p);
      p = NULL;
   }
   fclose(f);
   *size = n;
   return p;
}

static int
build_one(const void *lib, size_t size, const char *name, const char *kind, int use_fc, uint64_t fc_value,
          const void *frag, size_t frag_size, const char *frag_name)
{
   char why[WHY] = "";
   struct rwa_device *dev = rwa_device_open(why, sizeof(why));
   if (!dev) {
      printf("no device: %s\n", why);
      return 2;
   }
   static struct rwa_function_constant fc[64];
   for (int i = 0; i < 64; i++) {
      fc[i].index = i;
      fc[i].name = NULL;
      fc[i].bits = fc_value;
   }
   int made = 0;
   if (!strcmp(kind, "kernel")) {
      struct rwa_compute_info info = { 0 };
      struct rwa_compute *c = rwa_compute_create(dev, lib, size, name, &info, why, sizeof(why));
      made = c != NULL;
      if (c)
         rwa_compute_destroy(c);
   } else {
      struct rwa_render_shape shape = { .color_count = 1 };
      shape.color_format[0] = MTL_BGRA8;
      if (use_fc) {
         shape.vertex_constants = fc;
         shape.vertex_constant_count = 64;
         shape.fragment_constants = fc;
         shape.fragment_constant_count = 64;
      }
      struct rwa_render_info info = { 0 };
      struct rwa_render *r = !strcmp(kind, "vertex")
         ? rwa_render_create(dev, lib, size, name, frag, frag_size, frag_name, &shape, &info, why, sizeof(why))
         : rwa_render_create(dev, NULL, 0, NULL, lib, size, name, &shape, &info, why, sizeof(why));
      made = r != NULL;
      if (r)
         rwa_render_destroy(r);
   }
   if (!made) {
      printf("refused: %s\n", why);
      fflush(stdout);
   }
   rwa_device_close(dev);
   return made ? 0 : 1;
}

static int
compile_all(const char *libpath, const char *listpath, const char *fcarg)
{
   size_t size = 0;
   void *data = slurp(libpath, &size);
   if (!data) {
      printf("cannot read %s\n", libpath);
      return 2;
   }
   struct air_metallib ml;
   const char *perr = NULL;
   if (!air_metallib_parse(NULL, data, size, &ml, &perr)) {
      printf("%s: %s\n", libpath, perr ? perr : "not a metallib");
      return 2;
   }
   const char *vsfrag = getenv("VSFRAG") ? getenv("VSFRAG") : "path_clear_frag_lpf";
   const void *frag = NULL;
   size_t frag_size = 0;
   for (unsigned i = 0; i < ml.num_functions; i++)
      if (!strcmp(ml.functions[i].name, vsfrag)) {
         frag = ml.functions[i].bitcode;
         frag_size = ml.functions[i].bitcode_size;
      }
   printf("%s: %u functions; vertex functions drawn with %s (%s)\n", libpath, ml.num_functions, vsfrag,
          frag ? "found" : "NOT FOUND");
   FILE *list = fopen(listpath, "r");
   if (!list) {
      printf("cannot read %s\n", listpath);
      return 2;
   }
   const char *errdir = getenv("ERRDIR") ? getenv("ERRDIR") : "/tmp/air/qc-err";
   mkdir(errdir, 0755);
   setenv("FD_MESA_DEBUG", "shaderdb", 1);
   int use_fc = fcarg != NULL;
   uint64_t fc_value = use_fc ? strtoull(fcarg, NULL, 0) : 0;
   unsigned n_ok = 0, n_refused = 0, n_crash = 0, n_other = 0;
   char line[1024];
   while (fgets(line, sizeof(line), list)) {
      char name[512], kind[64];
      if (sscanf(line, "%511s %63s", name, kind) != 2)
         continue;
      if (strcmp(kind, "vertex") && strcmp(kind, "fragment") && strcmp(kind, "kernel"))
         continue;
      const void *bc = NULL;
      size_t bc_size = 0;
      for (unsigned i = 0; i < ml.num_functions; i++)
         if (!strcmp(ml.functions[i].name, name)) {
            bc = ml.functions[i].bitcode;
            bc_size = ml.functions[i].bitcode_size;
         }
      if (!bc) {
         printf("%-48s %-8s not in the container\n", name, kind);
         n_other++;
         continue;
      }
      fflush(stdout);
      int pipefd[2];
      if (pipe(pipefd))
         return 2;
      pid_t pid = fork();
      if (pid == 0) {
         close(pipefd[0]);
         dup2(pipefd[1], 1);
         char path[1024];
         snprintf(path, sizeof(path), "%s/%s.txt", errdir, name);
         for (char *p = path + strlen(errdir) + 1; *p; p++)
            if (*p == '/')
               *p = '_';
         int e = open(path, O_WRONLY | O_CREAT | O_TRUNC, 0644);
         if (e >= 0)
            dup2(e, 2);
         alarm(120);
         _exit(build_one(bc, bc_size, name, kind, use_fc, fc_value, frag, frag_size, vsfrag));
      }
      close(pipefd[1]);
      char msg[WHY + 64] = "";
      ssize_t got = 0, r;
      while ((r = read(pipefd[0], msg + got, sizeof(msg) - 1 - got)) > 0)
         got += r;
      msg[got > 0 ? got : 0] = 0;
      char *nl = strchr(msg, '\n');
      if (nl)
         *nl = 0;
      close(pipefd[0]);
      int status = 0;
      waitpid(pid, &status, 0);
      if (WIFSIGNALED(status)) {
         printf("%-48s %-8s SIGNAL %d\n", name, kind, WTERMSIG(status));
         n_crash++;
      } else if (WEXITSTATUS(status) == 0) {
         printf("%-48s %-8s ok\n", name, kind);
         n_ok++;
      } else if (WEXITSTATUS(status) == 1) {
         printf("%-48s %-8s %s\n", name, kind, msg);
         n_refused++;
      } else {
         printf("%-48s %-8s exit %d %s\n", name, kind, WEXITSTATUS(status), msg);
         n_other++;
      }
   }
   printf("SUMMARY fc=%s: ok %u, refused %u, crashed %u, other %u\n", fcarg ? fcarg : "none", n_ok,
          n_refused, n_crash, n_other);
   return n_crash || n_other ? 1 : 0;
}

static int
tfb_case_fmt(struct rwa_device *dev, unsigned fmt, unsigned cpp, size_t bufsize, unsigned w, unsigned h,
             size_t offset, size_t row);

static int
tfb_case(struct rwa_device *dev, unsigned w, unsigned h, size_t offset, size_t row)
{
   return tfb_case_fmt(dev, MTL_RGBA8, 4, 16384, w, h, offset, row);
}

static int
tfb_case_fmt(struct rwa_device *dev, unsigned fmt, unsigned cpp, size_t bufsize, unsigned w, unsigned h,
             size_t offset, size_t row)
{
   char why[WHY] = "";
   struct rwa_buffer *buf = rwa_buffer_create(dev, bufsize, why, sizeof(why));
   if (!buf) {
      printf("tfb %ux%u: buffer: %s\n", w, h, why);
      return 1;
   }
   uint8_t *m = rwa_buffer_map(buf);
   for (size_t i = 0; i < bufsize; i++)
      m[i] = (uint8_t)(i * 7 + 3);
   struct rwa_texture_shape shape = { .pixel_format = fmt, .type = MTL_TEX_2D, .width = w, .height = h,
                                      .depth = 1, .array_length = 1, .mip_levels = 1, .sample_count = 1,
                                      .usage = 1 };
   struct rwa_texture *t = rwa_texture_from_buffer(buf, &shape, offset, row, why, sizeof(why));
   if (!t) {
      printf("tfb %ux%u row %zu: REFUSED: %s\n", w, h, row, why);
      rwa_buffer_destroy(buf);
      return 1;
   }
   int bad = 0;
   uint8_t *px = malloc((size_t)w * h * cpp);
   unsigned origin[3] = { 0, 0, 0 }, size[3] = { w, h, 1 };
   if (rwa_texture_read(t, 0, 0, origin, size, px, (size_t)w * cpp, why, sizeof(why))) {
      printf("tfb %ux%u: read: %s\n", w, h, why);
      bad = 1;
   } else {
      for (unsigned y = 0; y < h && !bad; y++)
         if (memcmp(px + (size_t)y * w * cpp, m + offset + y * row, (size_t)w * cpp)) {
            printf("tfb %ux%u: row %u read through the texture differs from the buffer\n", w, h, y);
            bad = 1;
         }
   }
   for (unsigned i = 0; i < w * h * cpp; i++)
      px[i] = (uint8_t)(255 - i);   /* (16-bit floats: any bit pattern is kept as is) */
   if (!bad && rwa_texture_write(t, 0, 0, origin, size, px, (size_t)w * cpp, why, sizeof(why))) {
      printf("tfb %ux%u: write: %s\n", w, h, why);
      bad = 1;
   }
   m = rwa_buffer_map(buf);
   for (unsigned y = 0; y < h && !bad; y++)
      if (memcmp(px + (size_t)y * w * cpp, m + offset + y * row, (size_t)w * cpp)) {
         printf("tfb %ux%u: row %u written to the texture is not in the buffer\n", w, h, y);
         bad = 1;
      }
   free(px);
   rwa_texture_destroy(t);
   rwa_buffer_destroy(buf);
   printf("tfb %ux%u offset %zu row %zu: %s\n", w, h, offset, row, bad ? "FAIL" : "PASS (one memory)");
   return bad;
}

static int
tfb(void)
{
   char why[WHY] = "";
   struct rwa_device *dev = rwa_device_open(why, sizeof(why));
   if (!dev) {
      printf("no device: %s\n", why);
      return 2;
   }
   int bad = tfb_case(dev, 256, 1, 0, 1024);
   bad |= tfb_case(dev, 40, 41, 0, 192);
   bad |= tfb_case(dev, 16, 4, 4096, 64);
   rwa_device_close(dev);
   printf("SUMMARY tfb: %s\n", bad ? "FAIL" : "PASS");
   return bad;
}

static int
surf(void)
{
   char why[WHY] = "";
   struct rwa_device *dev = rwa_device_open(why, sizeof(why));
   if (!dev) {
      printf("no device: %s\n", why);
      return 2;
   }
   static const unsigned sizes[][2] = { { 128, 64 }, { 128, 320 }, { 256, 320 }, { 576, 256 }, { 1152, 2496 } };
   static const unsigned usages[] = { 0x5, 0x10005, 0x14005, 0x10001, 0x10000 };
   int bad = 0;
   for (unsigned i = 0; i < sizeof(sizes) / sizeof(sizes[0]); i++)
      for (unsigned u = 0; u < sizeof(usages) / sizeof(usages[0]); u++) {
         struct rwa_texture_shape shape = { .pixel_format = MTL_BGRA8, .type = MTL_TEX_2D,
                                            .width = sizes[i][0], .height = sizes[i][1], .depth = 1,
                                            .array_length = 1, .mip_levels = 1, .sample_count = 1,
                                            .usage = usages[u] };
         why[0] = 0;
         struct rwa_texture *t = rwa_texture_create(dev, &shape, why, sizeof(why));
         printf("surf %ux%u BGRA8Unorm usage %#x: %s%s\n", sizes[i][0], sizes[i][1], usages[u],
                t ? "made" : "REFUSED: ", t ? "" : why);
         bad |= !t;
         if (t)
            rwa_texture_destroy(t);
      }
   /* RGBA16Float over a buffer: the rows CoreAnimation asked for in boot #36 (expected refused before boot #37's
    * DrgMetal), then the same textures at rows of 1024-byte multiples (must be laid and be one memory) */
   int ca = 0;
   ca |= tfb_case_fmt(dev, MTL_RGBA16F, 8, 8601600, 975, 1083, 0, 7936);
   ca |= tfb_case_fmt(dev, MTL_RGBA16F, 8, 425984, 96, 543, 0, 768);
   printf("(the two above: CoreAnimation's boot #36 rows, %s)\n", ca ? "refused or failed" : "laid");
   bad |= tfb_case_fmt(dev, MTL_RGBA16F, 8, 8192 * 1083, 975, 1083, 0, 8192);
   bad |= tfb_case_fmt(dev, MTL_RGBA16F, 8, 1024 * 543, 96, 543, 0, 1024);
   bad |= tfb_case_fmt(dev, MTL_RGBA16F, 8, 8192 * 1083, 909, 1083, 0, 8192);
   rwa_device_close(dev);
   printf("SUMMARY surf: %s\n", bad ? "FAIL" : "PASS");
   return bad;
}

static int
threads(const char *libpath, const char *name)
{
   size_t size = 0;
   void *data = slurp(libpath, &size);
   struct air_metallib ml;
   const char *perr = NULL;
   if (!data || !air_metallib_parse(NULL, data, size, &ml, &perr)) {
      printf("%s: %s\n", libpath, perr ? perr : "cannot read");
      return 2;
   }
   const void *bc = NULL;
   size_t bc_size = 0;
   for (unsigned i = 0; i < ml.num_functions; i++)
      if (!strcmp(ml.functions[i].name, name)) {
         bc = ml.functions[i].bitcode;
         bc_size = ml.functions[i].bitcode_size;
      }
   if (!bc) {
      printf("%s: not in the container\n", name);
      return 2;
   }
   char why[WHY] = "";
   struct rwa_device *dev = rwa_device_open(why, sizeof(why));
   if (!dev) {
      printf("no device: %s\n", why);
      return 2;
   }
   struct rwa_compute_info info = { 0 };
   struct rwa_compute *c = rwa_compute_create(dev, bc, bc_size, name, &info, why, sizeof(why));
   if (!c) {
      printf("refused: %s\n", why);
      return 1;
   }
   printf("%s: reports max threads %u, execution width %u, %u buffers, %u textures, %u samplers, %u shared bytes\n",
          name, info.max_threads_per_group, info.thread_execution_width, info.buffers, info.textures,
          info.samplers, info.static_shared_bytes);
   struct rwa_buffer *bufs[32] = { 0 };
   struct rwa_texture *texs[32] = { 0 };
   unsigned nb = info.buffers < 32 ? info.buffers : 32, nt = info.textures < 32 ? info.textures : 32;
   for (unsigned i = 0; i < nb; i++) {
      bufs[i] = rwa_buffer_create(dev, 4u << 20, why, sizeof(why));
      if (bufs[i])
         memset(rwa_buffer_map(bufs[i]), 0, 4u << 20);
   }
   for (unsigned i = 0; i < nt; i++) {
      struct rwa_texture_shape shape = { .pixel_format = MTL_BGRA8, .type = MTL_TEX_2D, .width = 64, .height = 64,
                                         .depth = 1, .mip_levels = 1, .array_length = 1, .sample_count = 1,
                                         .usage = 0x3 };
      texs[i] = rwa_texture_create(dev, &shape, why, sizeof(why));
   }
   struct rwa_bindings b = { .buffers = bufs, .buffer_count = nb, .textures = texs, .texture_count = nt };
   int best = 0;
   static const unsigned sizes[] = { 1024, 512, 384, 256, 192, 128, 64, 32 };
   for (unsigned k = 0; k < sizeof(sizes) / sizeof(sizes[0]); k++) {
      const unsigned groups[3] = { 1, 1, 1 }, block[3] = { sizes[k], 1, 1 };
      why[0] = 0;
      int rc = rwa_dispatch(c, &b, groups, block, why, sizeof(why));
      printf("group %4u: %s%s\n", sizes[k], rc ? "refused: " : "ok", rc ? why : "");
      if (!rc && !best)
         best = (int)sizes[k];
   }
   printf("RESULT %s: largest group taken %d (pipeline reported %u)\n", name, best, info.max_threads_per_group);
   /* what an application then asks for: width x (reported / width), as VideoToolbox does */
   {
      unsigned w = info.thread_execution_width ? info.thread_execution_width : 1;
      const unsigned groups[3] = { 4, 4, 1 }, block[3] = { w, info.max_threads_per_group / w, 1 };
      why[0] = 0;
      int rc = rwa_dispatch(c, &b, groups, block, why, sizeof(why));
      printf("APP SHAPE %ux%u: %s%s\n", block[0], block[1], rc ? "refused: " : "ok", rc ? why : "");
   }
   rwa_compute_destroy(c);
   rwa_device_close(dev);
   return 0;
}

int
main(int argc, char **argv)
{
   setvbuf(stdout, NULL, _IOLBF, 0);
   if (argc >= 4 && !strcmp(argv[1], "--compile"))
      return compile_all(argv[2], argv[3], argc >= 5 ? argv[4] : NULL);
   if (argc >= 2 && !strcmp(argv[1], "--tfb"))
      return tfb();
   if (argc >= 2 && !strcmp(argv[1], "--surf"))
      return surf();
   if (argc >= 4 && !strcmp(argv[1], "--threads"))
      return threads(argv[2], argv[3]);
   fprintf(stderr, "usage: air_qc_test --compile LIB.metallib LIST [FC] | --tfb | --surf | --threads LIB.metallib NAME\n");
   return 2;
}
