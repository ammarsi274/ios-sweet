#!/usr/bin/env python3
# Metal route C, phase 3: put the AIR Metal layer (OneiOS userland/metal-amd/air, MIT, from Jesvi-iOS) into
# our Mesa tree (5c23a0ad), with a freedreno KGSL screen in place of OneiOS's radeonsi one. Idempotent.
# OneiOS's own patches (5001/5002) sit on its 0001 (a radeonsi meson option) and are not applied; this
# does the same with options of our own, all off by default, so the other builds of this tree are unchanged:
#   -Dfdk-air=true                build src/compiler/air and src/gallium/targets/air-metal
#                                 (and count as a graphics/compute build, as OneiOS's -Doneios-air does)
#   -Dfdk-air-screen=freedreno    rwa_device_open opens freedreno on KGSL (fdk_air_screen.c);
#                                 none: only RWA_SOFTWARE=1 softpipe (the host test)
# usage: python3 -I fdk-air-integrate.py <mesa-root> <oneios-metal-amd-dir> <fd-kgsl-dir>
import os, shutil, sys, glob

mesa, amd, fdk = sys.argv[1], sys.argv[2], sys.argv[3]

def patch(path, old, new, marker):
    s = open(path).read()
    if marker in s:
        return
    if old not in s:
        sys.exit(f"anchor not found in {path}: {old[:70]!r}")
    open(path, "w").write(s.replace(old, new, 1))

# 1. the frontend and the library, as files (OneiOS air/*.c *.h meson.build)
air = os.path.join(mesa, "src/compiler/air")
os.makedirs(air, exist_ok=True)
for f in glob.glob(os.path.join(amd, "air", "*.[ch]")) + [os.path.join(amd, "air", "meson.build")]:
    shutil.copy(f, air)
shutil.copy(os.path.join(fdk, "air", "fdk_air_screen.c"), air)
shutil.copy(os.path.join(fdk, "air", "fdk_air_screen.h"), air)
# ours: the multisample resolve test (DrgMetal sampleCount 2/4 for MercuryPosterExtension, BOOTLOG boot #27)
shutil.copy(os.path.join(fdk, "air", "fdk_air_resolve_test.c"), air)
# ours: the whole celosia frame (boot #28 follow-up)
shutil.copy(os.path.join(fdk, "air", "fdk_air_celosia_test.c"), air)

# 2. options
patch(os.path.join(mesa, "meson.options"), "option(\n  'freedreno-kmds',",
      """option(
  'fdk-air',
  type : 'boolean',
  value : false,
  description : 'Nokia DRG: build the AIR Metal layer (src/compiler/air, src/gallium/targets/air-metal)',
)
option(
  'fdk-air-screen',
  type : 'combo',
  value : 'none',
  choices : ['none', 'freedreno'],
  description : 'Nokia DRG: the AIR Metal layer screen: none (RWA_SOFTWARE=1 softpipe only) or freedreno (KGSL)',
)
option(
  'freedreno-kmds',""", "'fdk-air-screen',")
patch(os.path.join(mesa, "meson.build"),
      "  with_gallium_mediafoundation and with_video_encode,\n].contains(true)",
      "  with_gallium_mediafoundation and with_video_encode,\n  get_option('fdk-air'),   # the AIR Metal layer compiles shaders (NIR, Gallium compilers)\n].contains(true)",
      "get_option('fdk-air'),")
patch(os.path.join(mesa, "src/compiler/meson.build"),
      "subdir('spirv')\n",
      "subdir('spirv')\n\nif get_option('fdk-air')\n  subdir('air')\nendif\n",
      "if get_option('fdk-air')\n  subdir('air')")
s = open(os.path.join(mesa, "src/gallium/meson.build")).read()
if "targets/air-metal" not in s:
    open(os.path.join(mesa, "src/gallium/meson.build"), "a").write(
        "\n# Nokia DRG: the AIR Metal layer, read after every driver (needs libgallium and the drivers)\n"
        "if get_option('fdk-air')\n  subdir('targets/air-metal')\nendif\n")

# 3. the target (ours; OneiOS 5002's shape with freedreno in place of radeonsi)
t = os.path.join(mesa, "src/gallium/targets/air-metal")
os.makedirs(t, exist_ok=True)
shutil.copy(os.path.join(fdk, "air", "air-metal.meson.build"), os.path.join(t, "meson.build"))

# 4. air_metal.c: the freedreno branch of rwa_device_open, beside OneiOS's radeonsi one
am = os.path.join(air, "air_metal.c")
patch(am, "#ifdef ONEIOS_AIR_RADEONSI\n   if (!software) {",
      """#if defined(FDK_AIR_FREEDRENO)
   if (!software) {
      /* Nokia 6.1 Plus: the Adreno 512 through freedreno on KGSL (fd-kgsl backend; on iOS
       * kgsl_ios.c and DrgGPU). A NULL comes with its sentence. */
      char reason[256] = { 0 };
      device->screen = fdk_air_screen_create(reason, sizeof(reason));
      if (!device->screen) {
         say(why, why_size, "%s", reason[0] ? reason : "no freedreno screen");
         goto fail;
      }
   }
#elif defined(ONEIOS_AIR_RADEONSI)
   if (!software) {""", "#if defined(FDK_AIR_FREEDRENO)")
# (its own #ifdef: OneiOS's include sits inside #ifdef ONEIOS_AIR_RADEONSI; an earlier run put ours there too)
s = open(am).read().replace('#include "oneios_radeonsi_screen.h"\n#include "fdk_air_screen.h"\n',
                            '#include "oneios_radeonsi_screen.h"\n')
open(am, "w").write(s)
patch(am, '#include "oneios_radeonsi_screen.h"\n#endif\n',
      '#include "oneios_radeonsi_screen.h"\n#endif\n#ifdef FDK_AIR_FREEDRENO\n#include "fdk_air_screen.h"\n#endif\n',
      '#ifdef FDK_AIR_FREEDRENO\n#include "fdk_air_screen.h"')
# 5. port from OneiOS's Mesa (cecc0e9) to ours (5c23a0ad), each with its proven cause:
a2n = os.path.join(air, "air_to_nir.c")
#  a) nir_split_var_copies is gone: nir_copy_deref_with_access (nir_builder.c) splits struct copies as it
#     builds them and nir_validate asserts every copy_deref is vector/scalar, so the pass had nothing to do
s = open(a2n).read()
if "nir_split_var_copies" in s:
    open(a2n, "w").write(s.replace("      NIR_PASS(_, c.nir, nir_split_var_copies);\n", "", 1))
#  b) nir_parameter.mode is nir_parameter_mode now (in = 0): nir_var_function_temp truncated to 0 already
#     (gcc -Woverflow); vtn_cfg.c leaves is_return params at 0 too, so drop the initialiser, same bits
s = open(a2n).read()
if "            .mode = nir_var_function_temp,\n" in s or "         .mode = nir_var_function_temp,\n" in s:
    s = s.replace("            .is_return = true,\n            .mode = nir_var_function_temp,\n",
                  "            .is_return = true,\n")
    s = s.replace("         .is_return = true,\n         .mode = nir_var_function_temp,\n",
                  "         .is_return = true,\n")
    open(a2n, "w").write(s)
#  c) slot 0 at an aligned offset: the layer passes the resource (with buffer_offset) AND user_buffer = the
#     mapping at offset 0, for Panfrost, which reads user_buffer + buffer_offset. freedreno a5xx keeps
#     user_buffer (fd_set_constant_buffer uploads it only for gen >= 6) and then loses the offset both ways:
#     ir3_emit_user_consts reads user_buffer + range.start, ir3_upload_user_constbuf re-uploads the mapping
#     from 0 and overwrites buffer_offset. Its resource path uses buffer_offset + range.start. Seen on the
#     Adreno 512 in TWRP 2026-12-07: a member at offset 64 read 7.5 (offset 0) where 9.25 is the answer.
s = open(am).read()
old = "            cb.buffer = b->res;\n            if (r->index == 0)\n               cb.user_buffer = b->map;\n"
new = ("            cb.buffer = b->res;\n#if !defined(FDK_AIR_FREEDRENO)\n            if (r->index == 0)\n"
       "               cb.user_buffer = b->map;\n#endif\n")
if new not in s:
    if old not in s:
        sys.exit("anchor not found: slot-0 user_buffer in air_metal.c")
    open(am, "w").write(s.replace(old, new, 1))
# 6. A multisample texture's storage sample count. The template set nr_samples only, leaving
#    nr_storage_samples 0; fd5_screen_is_format_supported refuses MAX2(1, samples) !=
#    MAX2(1, storage), and every later check of the resource asks with both (rwa_texture_copy's
#    blit test, u_blitter's is_blit_generic_supported, freedreno's is_renderable). Measured on the
#    Adreno 512 (drg/BOOTLOG.md, boot #27 follow-up): no multisample resolve ever reached the GPU.
patch(am, ".last_level = mips - 1, .nr_samples = query_samples,",
      ".last_level = mips - 1, .nr_samples = query_samples,\n      .nr_storage_samples = query_samples,",
      ".nr_storage_samples = query_samples,")
# 7. An inline sampler's state as two 64-bit words. iOS 27's compiler emits `[2 x i64] [i64 W, i64 0]`
#    for __air_sampler_state; plan_globals read only a single i64 and refused all 150 inline samplers in
#    MercuryPosterExtension's libraries (logs/merc-shaders/samplers-all.txt: 11 distinct words, every
#    one [2 x i64], word 1 zero in all 150). Word 0 keeps the single-word layout: decoded by the
#    existing table, all 11 come out with lod [0, 65504] in the two separate halves, compare 8 (the
#    header's default never), anisotropy 1, border 0 -- the same check nir_air.h records for the
#    old corpus. Word 1 is not decoded, so a non-zero word 1 is refused, not dropped.
patch(a2n, "         uint64_t word = 0;\n         if (g->init && !air_const_uint(g->init, &word)) {\n",
      "         uint64_t word = 0;\n         bool word_ok = !g->init || air_const_uint(g->init, &word);\n"
      "         const struct air_type *wt = g->value_type;\n"
      "         const struct air_constant *wk =\n"
      "            wt && wt->kind == AIR_TYPE_ARRAY && wt->count == 2 && wt->elem &&\n"
      "            wt->elem->kind == AIR_TYPE_INT && wt->elem->bits == 64\n"
      "               ? air_value_as_constant(g->init) : NULL;\n"
      "         if (!word_ok && wk && wk->ckind == AIR_CONST_DATA && wk->num_elems == 2) {\n"
      "            if (wk->data[1] != 0) {\n"
      "               air_error(c, \"interface: an inline sampler whose second state word is not zero\");\n"
      "               return;\n"
      "            }\n"
      "            word = wk->data[0];\n"
      "            word_ok = true;\n"
      "         } else if (!word_ok && wk && wk->ckind == AIR_CONST_AGGREGATE && wk->num_elems == 2) {\n"
      "            uint64_t hi = 1;\n"
      "            if (air_const_uint(wk->elems[1], &hi) && hi != 0) {\n"
      "               air_error(c, \"interface: an inline sampler whose second state word is not zero\");\n"
      "               return;\n"
      "            }\n"
      "            word_ok = hi == 0 && air_const_uint(wk->elems[0], &word);\n"
      "         }\n"
      "         if (!word_ok) {\n",
      "bool word_ok = !g->init || air_const_uint(g->init, &word);")
# 8. air.sincos / air.fast_sincos: `T air.[fast_]sincos.<t>(T x, ptr cosval)`. The translator had no case
#    for it; math_op read the pointer as a number and stopped celosia::vertexShader (the poster on the
#    phone) and 4 more of Mercury's vertex shaders at "a pointer where a number belongs". Meaning, from
#    the device's own header (GPUCompiler.framework .../include/metal/metal_math:242):
#    `float sincos(float x, thread float &cosval) { return __metal_sincos(x, &cosval, ...); }`, so the
#    cosine goes through the pointer and the sine is the result. Fast math, as math_op does for sin/cos.
ai = os.path.join(air, "air_intrinsics.c")
patch(ai, "/* -- the dispatcher ----------------------------------------------------- */\n",
      "/* air.[fast_]sincos(x, ptr cosval): the sine is the result, the cosine goes\n"
      " * through the pointer (metal_math: sincos(float x, thread float &cosval)).\n"
      " * Here, before math_op, because its second argument is a POINTER.\n"
      " */\n"
      "static bool\n"
      "sincos_op(struct air_ctx *c, const struct air_inst *in)\n"
      "{\n"
      "   if (in->num_operands != 3)\n"
      "      return air_error(c, \"intrinsic: air.sincos of %u arguments\", in->num_operands - 1);\n"
      "   nir_def *x = air_get_ssa(c, in->operands[1]);\n"
      "   if (!x)\n"
      "      return false;\n"
      "   struct air_val *p = air_get(c, in->operands[2]);\n"
      "   if (!p)\n"
      "      return false;\n"
      "   if (p->kind != AIR_VAL_PTR)\n"
      "      return air_error(c, \"intrinsic: air.sincos whose cosine goes to something that \"\n"
      "                          \"is not a pointer\");\n"
      "   uint32_t was_exact = c->b.fp_math_ctrl;\n"
      "   c->b.fp_math_ctrl = nir_fp_fast_math;\n"
      "   nir_def *s = nir_fsin(&c->b, x);\n"
      "   nir_def *co = nir_fcos(&c->b, x);\n"
      "   c->b.fp_math_ctrl = was_exact;\n"
      "   if (!air_store_ptr(c, p->ptr, co, 0))\n"
      "      return false;\n"
      "   air_set(c, &in->base, air_val_ssa(c, s));\n"
      "   return true;\n"
      "}\n\n"
      "/* -- the dispatcher ----------------------------------------------------- */\n",
      "sincos_op(struct air_ctx *c, const struct air_inst *in)\n")
patch(ai, "   if (!strcmp(n.part[0], \"discard_fragment\"))\n      return discard_op(c, in);\n",
      "   if (!strcmp(n.part[0], \"discard_fragment\"))\n      return discard_op(c, in);\n"
      "   if (!strcmp(n.part[0], \"sincos\") || !strcmp(n.part[0], \"fast_sincos\"))\n"
      "      return sincos_op(c, in);\n",
      "return sincos_op(c, in);")

# 9. -generateMipmapsForTexture: on freedreno. rwa_texture_mipmaps called pipe->generate_mipmap
#    with no NULL check; freedreno never sets it (0 assignments in src/gallium/drivers/freedreno),
#    so boot #28's MercuryPosterExtension (MTKTextureLoader -newTextureWithContentsOfURL:, which
#    asks for mipmaps) jumped to 0: 16 crashes, lr libDrgAir+0xc12c = the blr after
#    `ldr x9, [x0, #0x498]`, offsetof(struct pipe_context, generate_mipmap) = 0x498.
#    Gallium's own fallback (what st/mesa does): util_gen_mipmap, built on pipe->blit.
am = os.path.join(air, "air_metal.c")
patch(am, "#include \"util/u_sampler.h\"\n",
      "#include \"util/u_sampler.h\"\n#include \"util/u_gen_mipmap.h\"\n",
      "#include \"util/u_gen_mipmap.h\"")
patch(am,
      "   if (!pipe->generate_mipmap(pipe, texture->res, texture->format, texture->base_level,\n"
      "                              texture->base_level + texture->levels - 1, first_layer,\n"
      "                              last_layer)) {\n",
      "   /* freedreno has no generate_mipmap: gallium's blit-based fallback (fdk-air-integrate 9) */\n"
      "   unsigned last_level = texture->base_level + texture->levels - 1;\n"
      "   bool made = pipe->generate_mipmap\n"
      "                  ? pipe->generate_mipmap(pipe, texture->res, texture->format,\n"
      "                                          texture->base_level, last_level, first_layer,\n"
      "                                          last_layer)\n"
      "                  : util_gen_mipmap(pipe, texture->res, texture->format, texture->base_level,\n"
      "                                    last_level, first_layer, last_layer,\n"
      "                                    PIPE_TEX_FILTER_LINEAR);\n"
      "   if (!made) {\n",
      "freedreno has no generate_mipmap: gallium's blit-based fallback")
print("air integrated into", mesa)
