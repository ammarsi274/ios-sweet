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
# ours: every QuartzCore shader through ir3 on the Adreno, one child process each (boot #35 follow-up)
shutil.copy(os.path.join(fdk, "air", "fdk_air_qc_test.c"), air)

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
# 10. Null textures, for QuartzCore's compositing shader (boot #34 plan step 2: iOS 27 QuartzCore.framework
#     default.metallib, 249 functions, logs/b35/qc-report.txt). fixed_frag_* picks `air.get_null_texture_2d()`
#     for an attachment its function constant says is absent (fc_has_attachment_N == 0) and the bound texture
#     otherwise, merged by a phi; the translator had no name for the call and no phi of two different
#     textures. A null texture is now a texture pointer marked null_only; a phi of it with one real texture is
#     that texture marked maybe_null; step 19 normally decides such a phi from the function constant, and one
#     it cannot decide is refused (a run-time choice of texture). Through a null_only texture: reads and queries are zero, writes do nothing, is_null is
#     true. A phi of a null texture and anything that is not one texture is still refused.
pr = os.path.join(air, "air_private.h")
patch(pr, "   const struct air_type *pointee;   /* for sizes, and for loads without a type */\n",
      "   const struct air_type *pointee;   /* for sizes, and for loads without a type */\n"
      "   bool null_only;    /* air.get_null_texture_* (step 10), or air.get_read_sampler (step 11) */\n"
      "   bool maybe_null;   /* a texture or the null texture, told apart by the bound-slot word */\n",
      "bool null_only;")
patch(a2n, """      if (!first)
         first = v;
      else if (!same_ptr(&first->ptr, &v->ptr))
         return air_error(c, "instruction: a phi between pointers that name different "
                             "places, which would have to be chosen at run time");
   }
   if (!first)
      return air_error(c, "instruction: a phi of pointers with no reachable operand");
   air_set(c, &in->base, first);
   return true;
""", """      if (v->ptr.class == AIR_PTR_TEXTURE && v->ptr.null_only) {   /* step 10 */
         null_side = v;
         continue;
      }
      if (!first)
         first = v;
      else if (!same_ptr(&first->ptr, &v->ptr))
         return air_error(c, "instruction: a phi between pointers that name different "
                             "places, which would have to be chosen at run time");
   }
   if (!first && null_side) {
      air_set(c, &in->base, null_side);
      return true;
   }
   if (!first)
      return air_error(c, "instruction: a phi of pointers with no reachable operand");
   if (null_side) {
      if (first->ptr.class != AIR_PTR_TEXTURE || first->ptr.null_only)
         return air_error(c, "instruction: a phi between the null texture and something that "
                             "is not a texture");
      struct air_ptr p = first->ptr;
      p.maybe_null = true;
      air_set(c, &in->base, air_val_ptr(c, p));
      return true;
   }
   air_set(c, &in->base, first);
   return true;
""", "null_side = v;")
patch(a2n, "   struct air_val *first = NULL;\n   for (unsigned k = 0; k < in->num_operands; k++) {\n      if (!in->targets[k] || !reachable[in->targets[k]->index])\n",
      "   struct air_val *first = NULL, *null_side = NULL;\n   for (unsigned k = 0; k < in->num_operands; k++) {\n      if (!in->targets[k] || !reachable[in->targets[k]->index])\n",
      "*first = NULL, *null_side = NULL;")
# the calls
patch(ai, "   if (!strcmp(n.part[0], \"is_function_constant_defined\"))\n",
      """   /* step 10/11: the null texture, and the sampler iOS 27's read_texture form takes (a fetch has no
    * sampler state, so it is marked and refused anywhere a sampler would be used) */
   if (!strncmp(n.part[0], "get_null_texture_", 17) || !strncmp(n.part[0], "get_null_depth_", 15)) {
      struct air_ptr p = { .class = AIR_PTR_TEXTURE, .null_only = true };
      air_set(c, &in->base, air_val_ptr(c, p));
      return true;
   }
   if (!strcmp(n.part[0], "get_read_sampler")) {
      struct air_ptr p = { .class = AIR_PTR_SAMPLER, .null_only = true };
      air_set(c, &in->base, air_val_ptr(c, p));
      return true;
   }
   if (!strcmp(n.part[0], "is_function_constant_defined"))
""", "get_null_texture_")
# texture_op: null_only answers, maybe_null gate
patch(ai, """   if (!strcmp(t.op, "is_null"))
      return null_texture_query(c, in, n, &tex);
""", """   if (!strcmp(t.op, "is_null")) {
      if (tex.null_only) {   /* step 10 */
         unsigned bits = air_nir_bit_size(c, in->base.type);
         air_set(c, &in->base, air_val_ssa(c, bits == 1 ? nir_imm_true(&c->b)
                                                         : nir_imm_intN_t(&c->b, 1, bits)));
         return true;
      }
      return null_texture_query(c, in, n, &tex);
   }
   if (tex.null_only) {   /* step 10: zero, or nothing for a write */
      if (!strcmp(t.op, "write"))
         return true;
      const struct air_type *vt = in->base.type;
      if (vt->kind == AIR_TYPE_STRUCT && vt->num_members)
         vt = vt->members[0];
      set_tex_result(c, in, nir_imm_zero(&c->b, air_nir_components(vt), air_nir_bit_size(c, vt)));
      return true;
   }
   nir_if *null_gate = NULL;
   if (tex.maybe_null)   /* step 10: a phi step 19 could not decide (no structured `if` here: the CFG is gotos) */
      return air_error(c, "intrinsic: air.%s through a texture that is the null texture on one path and "
                          "a bound one on another, chosen at run time", n->part[0]);
""", "nir_if *null_gate = NULL;")
patch(ai, """static bool
null_texture_query(struct air_ctx *c, const struct air_inst *in, const struct air_name *n,
                   const struct air_ptr *tex)
{""", """static bool
null_texture_query(struct air_ctx *c, const struct air_inst *in, const struct air_name *n,
                   const struct air_ptr *tex);

/* step 10: close the `if` a maybe-null texture's operation runs in; zero on the unbound side */
static nir_def *
null_gate_end(struct air_ctx *c, nir_if *gate, nir_def *res)
{
   if (!gate)
      return res;
   nir_pop_if(&c->b, gate);
   return nir_if_phi(&c->b, res, nir_imm_zero(&c->b, res->num_components, res->bit_size));
}

static bool
null_texture_query(struct air_ctx *c, const struct air_inst *in, const struct air_name *n,
                   const struct air_ptr *tex)
{""", "null_gate_end(struct air_ctx")
patch(ai, "      air_set(c, &in->base, air_val_ssa(c, nir_u2uN(&c->b, res, dest_bits)));\n      return true;\n",
      "      air_set(c, &in->base, air_val_ssa(c, null_gate_end(c, null_gate, nir_u2uN(&c->b, res, dest_bits))));\n      return true;\n",
      "null_gate_end(c, null_gate, nir_u2uN")
patch(ai, "                      .src_type = dest_type);\n      return true;\n",
      "                      .src_type = dest_type);\n      if (null_gate)\n         nir_pop_if(&c->b, null_gate);\n      return true;\n",
      "         nir_pop_if(&c->b, null_gate);\n      return true;")
patch(ai, "      set_tex_result(c, in, res);\n      return true;\n   }\n",
      "      set_tex_result(c, in, null_gate_end(c, null_gate, res));\n      return true;\n   }\n",
      "      set_tex_result(c, in, null_gate_end(c, null_gate, res));\n      return true;\n   }\n")
patch(ai, "   set_tex_result(c, in, res);\n   return true;\n}\n",
      "   set_tex_result(c, in, null_gate_end(c, null_gate, res));\n   return true;\n}\n",
      "   set_tex_result(c, in, null_gate_end(c, null_gate, res));\n   return true;\n}\n")

# 11. iOS 27's read form: air.read_texture_2d(tex, sampler, coord, offset, lod, 0) -- QuartzCore's fixed_frag and
#     read_surf_frag (sampler from air.get_read_sampler). The sampler is skipped (a fetch has no sampler state),
#     the offset must be zero and the last argument a constant zero; both are refused otherwise, not dropped.
patch(ai, """      if (!tex_handle(c, in, arg, AIR_PTR_SAMPLER, &samp))
         return false;
      arg++;
   }
""", """      if (!tex_handle(c, in, arg, AIR_PTR_SAMPLER, &samp))
         return false;
      if (samp.null_only)
         return air_error(c, "intrinsic: air.%s through air.get_read_sampler's sampler, which "
                             "has no sampler state", n->part[0]);
      arg++;
   }
   bool read_sampler = false;   /* step 11 */
   if (!strcmp(t.op, "read") && arg < in->num_operands) {
      struct air_val *sv = air_get(c, in->operands[arg]);
      if (sv && sv->kind == AIR_VAL_PTR && sv->ptr.class == AIR_PTR_SAMPLER) {
         read_sampler = true;
         arg++;
      }
   }
""", "bool read_sampler = false;")
patch(ai, """   /* sample, gather, read: a texture instruction, or an image load */
   nir_def *coord = tex_coord_and_layer(c, in, &t, n, &arg, ncoord);
   if (!coord)
      return false;
""", """   /* sample, gather, read: a texture instruction, or an image load */
   nir_def *coord = tex_coord_and_layer(c, in, &t, n, &arg, ncoord);
   if (!coord)
      return false;
   if (read_sampler) {   /* step 11: the offset */
      nir_def *off = air_get_ssa(c, in->operands[arg++]);
      if (!off)
         return false;
      if (!all_zero(off))
         return air_error(c, "intrinsic: air.%s with a non-zero offset in the sampler form",
                          n->part[0]);
      if (tex.is_image)
         return air_error(c, "intrinsic: air.%s in the sampler form on a written texture",
                          n->part[0]);
   }
""", "step 11: the offset")
patch(ai, "      op = t.is_ms ? nir_texop_txf_ms : nir_texop_txf;\n",
      """      op = t.is_ms ? nir_texop_txf_ms : nir_texop_txf;
      if (read_sampler) {   /* step 11: the last argument */
         uint64_t last;
         if (!tex_flag(c, in, arg, &last))
            return false;
         if (last != 0)
            return air_error(c, "intrinsic: air.%s with %u as its last argument (only 0 is "
                                "understood)", n->part[0], (unsigned)last);
         arg++;
      }
""", "step 11: the last argument")

# 12. llvm.umax/umin/smax/smin (QuartzCore's stroke_arc_instanced_vert_*): integer max/min, as named.
patch(ai, "   if (!strncmp(name, \"llvm.fabs.\", 10)) {\n",
      """   if (!strncmp(name, "llvm.umax.", 10) || !strncmp(name, "llvm.umin.", 10) ||
       !strncmp(name, "llvm.smax.", 10) || !strncmp(name, "llvm.smin.", 10)) {   /* step 12 */
      nir_def *a = air_get_ssa(c, in->operands[1]);
      nir_def *b = air_get_ssa(c, in->operands[2]);
      if (!a || !b)
         return false;
      bool s = name[5] == 's', mx = name[7] == 'a';
      nir_def *r = mx ? (s ? nir_imax(&c->b, a, b) : nir_umax(&c->b, a, b))
                      : (s ? nir_imin(&c->b, a, b) : nir_umin(&c->b, a, b));
      air_set(c, &in->base, air_val_ssa(c, r));
      return true;
   }
   if (!strncmp(name, "llvm.fabs.", 10)) {
""", "step 12 */")

# 13. insertvalue through a nested member that is still undef (QuartzCore's fixed_frag_* and
#     path_stroke_curve_vert_*: `insertvalue %struct.StrokeCurveVertexOutput poison, i8 %x, 5, 0`). A poison
#     aggregate's members stay NONE until written, so the second index had no aggregate to go into; the
#     member is now made, empty, from its declared type, exactly as the outer level is.
patch(a2n, """      struct air_val *copy = clone_val(c, agg);
      struct air_val **slot = agg_slot(c, copy, in->indices, in->num_indices);
""", """      struct air_val *copy = clone_val(c, agg);
      {   /* step 13 */
         struct air_val *cur = copy;
         const struct air_type *ty = in->operands[0]->type;
         for (unsigned i = 0; i + 1 < in->num_indices && cur && cur->kind == AIR_VAL_AGG && ty; i++) {
            unsigned k = in->indices[i];
            if (k >= cur->num_elems)
               break;
            const struct air_type *et = ty->kind == AIR_TYPE_STRUCT
                                           ? (k < ty->num_members ? ty->members[k] : NULL)
                                           : ty->kind == AIR_TYPE_ARRAY ? ty->elem : NULL;
            if (!cur->elems[k] && et && (et->kind == AIR_TYPE_STRUCT || et->kind == AIR_TYPE_ARRAY))
               cur->elems[k] = air_val_agg(c, et->kind == AIR_TYPE_STRUCT ? et->num_members : et->count);
            cur = cur->elems[k];
            ty = et;
         }
      }
      struct air_val **slot = agg_slot(c, copy, in->indices, in->num_indices);
""", "/* step 13 */")

# 14. A select between POINTERS whose condition is a constant is decided while translating. QuartzCore's
#     fixed_frag_* chooses every optional resource on a function constant (`select (fc_has_gamma_luts == 0),
#     ptr null, ptr %18`, has_config, fc_has_lod_bias, fc_has_ycbcr_matrix, ...); the constants are values by
#     the time a pipeline is built, so the choice is known, and keeping it as a run-time select stopped the
#     shader where the pointer is passed to a helper ("a call passing a pointer chosen at run time").
patch(a2n, """         nir_def *pc = air_get_ssa(c, in->operands[0]);
         if (!pc)
            return false;
         if (pc->num_components != 1)
            return air_error(c, "instruction: a vector select between pointers");
""", """         nir_def *pc = air_get_ssa(c, in->operands[0]);
         if (!pc)
            return false;
         if (pc->num_components != 1)
            return air_error(c, "instruction: a vector select between pointers");
         if (nir_src_is_const(nir_src_for_ssa(pc))) {   /* step 14 */
            air_set(c, &in->base, nir_src_as_uint(nir_src_for_ssa(pc)) ? pa : pb);
            return true;
         }
""", "/* step 14 */")

#     (14b) ...which needs the comparison on the constant to be a constant: the builder folds every ALU whose
#     sources are all constants (nir_try_constant_fold_alu, what nir_opt_constant_folding does afterwards
#     anyway), in the entry point and in every helper translated for it.
patch(a2n, "   c.b = nir_builder_at(nir_before_impl(nir_function_impl_create(main)));\n",
      "   c.b = nir_builder_at(nir_before_impl(nir_function_impl_create(main)));\n   c.b.constant_fold_alu = true;   /* step 14b */\n",
      "c.b.constant_fold_alu = true;   /* step 14b */")
patch(a2n, "   c->b = nir_builder_at(nir_before_impl(nir_function_impl_create(fn)));\n",
      "   c->b = nir_builder_at(nir_before_impl(nir_function_impl_create(fn)));\n   c->b.constant_fold_alu = true;   /* step 14b */\n",
      "c->b.constant_fold_alu = true;   /* step 14b */")

# 15. Program-scope flags the static initializer fills from function constants, forwarded as constants.
#     QuartzCore's fixed_frag_* (ogl_metal_uber.metal) keeps ~60 of them as `internal addrspace(2)` globals
#     (`store i8 <fc_has_image_0A>, @_ZL15fc_has_image_0A` in _GLOBAL__sub_I_ogl_metal_uber.metal) and chooses
#     its samplers and textures on them; read back through scratch they are run-time values, so step 14 never
#     saw a constant. Sound because: the global is in the constant address space (the shader body cannot
#     write it), the store is in the initializer's ENTRY block (it always runs, before the body), the value is
#     a translation-time constant, and a second store anywhere cancels it. Loads in the body then get that
#     value; anything else loads from memory as before.
patch(pr, "   const struct air_function *fn;\n",
      "   const struct air_function *fn;\n"
      "   struct hash_table *known_globals;   /* step 15: air_global -> struct air_known_global */\n"
      "   bool static_init_inline;           /* step 15: translating a one-block initializer in place */\n",
      "known_globals;   /* step 15")
patch(a2n, "static struct air_val *\nair_constant_val(struct air_ctx *c, const struct air_constant *k)\n",
      """/* step 15 */
struct air_known_global {
   bool dead;
   unsigned nc, bits;
   nir_const_value v[NIR_MAX_VEC_COMPONENTS];
};

static bool
in_static_init_entry(struct air_ctx *c, const struct air_inst *in)
{
   if (c->static_init_inline)
      return true;
   if (!c->fn || !c->fn->section || strcmp(c->fn->section, "air.static_init") || !c->fn->num_blocks)
      return false;
   const struct air_block *b0 = &c->fn->blocks[0];
   for (unsigned i = 0; i < b0->num_insts; i++)
      if (b0->insts[i] == in)
         return true;
   return false;
}

static void
note_global_store(struct air_ctx *c, const struct air_inst *in, nir_def *v)
{
   const struct air_value *pv = in->operands[1];
   if (pv->kind != AIR_VALUE_GLOBAL || ((const struct air_global *)pv)->addrspace != 2)
      return;
   if (!c->known_globals)
      c->known_globals = _mesa_pointer_hash_table_create(c->mem_ctx);
   struct hash_entry *e = _mesa_hash_table_search(c->known_globals, pv);
   if (e) {
      ((struct air_known_global *)e->data)->dead = true;
      return;
   }
   struct air_known_global *k = rzalloc(c->mem_ctx, struct air_known_global);
   nir_load_const_instr *lc = nir_def_as_load_const_or_null(v);
   if (!in_static_init_entry(c, in) || !lc || v->num_components > NIR_MAX_VEC_COMPONENTS) {
      k->dead = true;
   } else {
      k->nc = v->num_components;
      k->bits = v->bit_size;
      memcpy(k->v, lc->value, sizeof(k->v[0]) * k->nc);
   }
   _mesa_hash_table_insert(c->known_globals, pv, k);
}

static nir_def *
known_global_load(struct air_ctx *c, const struct air_inst *in)
{
   const struct air_value *pv = in->operands[0];
   if (!c->known_globals || pv->kind != AIR_VALUE_GLOBAL)
      return NULL;
   if (c->fn && c->fn->section && !strcmp(c->fn->section, "air.static_init"))
      return NULL;
   struct hash_entry *e = _mesa_hash_table_search(c->known_globals, pv);
   if (!e)
      return NULL;
   const struct air_known_global *k = e->data;
   if (k->dead || k->nc != air_nir_components(in->base.type) || k->bits != air_nir_bit_size(c, in->base.type))
      return NULL;
   return nir_build_imm(&c->b, k->nc, k->bits, k->v);
}

static struct air_val *
air_constant_val(struct air_ctx *c, const struct air_constant *k)
""", "struct air_known_global {")
patch(a2n, """      nir_def *v = air_get_ssa(c, in->operands[0]);
      if (!v)
         return false;
      if (p->kind != AIR_VAL_PTR)
         return air_error(c, "instruction: a store to something that is not a pointer");
      return air_store_ptr(c, p->ptr, v, in->align);
""", """      nir_def *v = air_get_ssa(c, in->operands[0]);
      if (!v)
         return false;
      if (p->kind != AIR_VAL_PTR)
         return air_error(c, "instruction: a store to something that is not a pointer");
      note_global_store(c, in, v);   /* step 15 */
      return air_store_ptr(c, p->ptr, v, in->align);
""", "note_global_store(c, in, v);   /* step 15 */")
patch(a2n, """      if (p->kind != AIR_VAL_PTR)
         return air_error(c, "instruction: a load from something that is not a pointer");
""", """      if (p->kind != AIR_VAL_PTR)
         return air_error(c, "instruction: a load from something that is not a pointer");
      {   /* step 15 */
         nir_def *known = known_global_load(c, in);
         if (known) {
            air_set(c, &in->base, air_val_ssa(c, known));
            return true;
         }
      }
""", "nir_def *known = known_global_load(c, in);")
patch(a2n, """      /* its instructions, in place, without its ret */
      const struct air_block *blk = &f->blocks[0];
      for (unsigned k = 0; k < blk->num_insts; k++) {
         const struct air_inst *in = blk->insts[k];
         if (in->op == AIR_OP_RET)
            continue;
         if (!translate_instruction(c, in))
            return;
      }
""", """      /* its instructions, in place, without its ret */
      const struct air_block *blk = &f->blocks[0];
      c->static_init_inline = true;   /* step 15 */
      for (unsigned k = 0; k < blk->num_insts; k++) {
         const struct air_inst *in = blk->insts[k];
         if (in->op == AIR_OP_RET)
            continue;
         if (!translate_instruction(c, in)) {
            c->static_init_inline = false;
            return;
         }
      }
      c->static_init_inline = false;
""", "c->static_init_inline = true;   /* step 15 */")

# 16. A load through the null pointer reads zero; a store through it does nothing. With step 14 a pointer a
#     function constant switches off is null (`select (fc_has_asg_77_weights == 0), ptr null, %19`), and the
#     code that would use it is still translated because branches on constants are not folded: fixed_frag_*'s
#     asg77_sample loads the weights unconditionally and is called on a path the same constants rule out.
#     Reaching such a load at run time is undefined behaviour in the source program, so any value is
#     correct; zero is the one that cannot fault.
patch(a2n, """   default:
      return air_error(c, "instruction: a load through a %s pointer",
                       ptr.class == AIR_PTR_NONE ? "null" : "texture or sampler"), NULL;
""", """   case AIR_PTR_NONE:   /* step 16 */
      res = nir_imm_zero(&c->b, comps, bits);
      break;
   default:
      return air_error(c, "instruction: a load through a %s pointer",
                       ptr.class == AIR_PTR_NONE ? "null" : "texture or sampler"), NULL;
""", "case AIR_PTR_NONE:   /* step 16 */\n      res =")
patch(a2n, """   default:
      return air_error(c, "instruction: a store through a %s pointer",
""", """   case AIR_PTR_NONE:   /* step 16 */
      return true;
   default:
      return air_error(c, "instruction: a store through a %s pointer",
""", "case AIR_PTR_NONE:   /* step 16 */\n      return true;")

# 17. Metal's max3/min3/median3 (QuartzCore's fixed_frag_*: air.fmax3.f16, air.fast_fmax3.f32), as two
#     max/min, and the median as max(min(a,b), min(max(a,b), c)).
patch(ai, """   } else if (!strcmp(op, "fast_fmin") || !strcmp(op, "fmin") || !strcmp(op, "min")) {
""", """   } else if (argc == 3 && (!strcmp(op, "fast_fmax3") || !strcmp(op, "fmax3") || !strcmp(op, "max3") ||
                            !strcmp(op, "fast_fmin3") || !strcmp(op, "fmin3") || !strcmp(op, "min3") ||
                            !strcmp(op, "fast_fmedian3") || !strcmp(op, "fmedian3") ||
                            !strcmp(op, "median3"))) {   /* step 17 */
#define AIR_MX(x, y) (is_float ? nir_fmax(&c->b, x, y) : is_signed ? nir_imax(&c->b, x, y) : nir_umax(&c->b, x, y))
#define AIR_MN(x, y) (is_float ? nir_fmin(&c->b, x, y) : is_signed ? nir_imin(&c->b, x, y) : nir_umin(&c->b, x, y))
      if (strstr(op, "max3"))
         r = AIR_MX(AIR_MX(a[0], a[1]), a[2]);
      else if (strstr(op, "min3"))
         r = AIR_MN(AIR_MN(a[0], a[1]), a[2]);
      else
         r = AIR_MX(AIR_MN(a[0], a[1]), AIR_MN(AIR_MX(a[0], a[1]), a[2]));
#undef AIR_MX
#undef AIR_MN
   } else if (!strcmp(op, "fast_fmin") || !strcmp(op, "fmin") || !strcmp(op, "min")) {
""", "/* step 17 */")

# 18. Structs and arrays passed BY VALUE to a function of the module (QuartzCore's fixed_frag_*: `[2 x
#     FragmentShaderConfig::Image]`, `[3 x i8]` to set_lum_clip_on_format; variable_blur_downsample_frag_*:
#     `[8 x i8] undef`). A NIR parameter is one scalar or vector, so the aggregate is passed as one parameter
#     per number in it, depth first, and the callee rebuilds the tree from them. A pointer inside takes no
#     parameter and is null in the callee (an aggregate that actually holds a pointer is specialised before
#     this, as before); a field the caller left undef is passed as undef.
patch(a2n, "static nir_function *\ntranslate_callee(struct air_ctx *c, const struct air_function *f,\n                 struct air_val **argv, bool *is_param, bool *offset_param)\n{\n",
"""/* step 18 */
static bool
type_is_agg(const struct air_type *t)
{
   return t && (t->kind == AIR_TYPE_STRUCT || t->kind == AIR_TYPE_ARRAY);
}

static const struct air_type *
agg_member(const struct air_type *t, unsigned i)
{
   return t->kind == AIR_TYPE_STRUCT ? t->members[i] : t->elem;
}

static unsigned
agg_count(const struct air_type *t)
{
   return t->kind == AIR_TYPE_STRUCT ? t->num_members : (unsigned)t->count;
}

static unsigned
agg_leaves(const struct air_type *t)
{
   if (!type_is_agg(t))
      return t && t->kind != AIR_TYPE_POINTER ? 1 : 0;
   unsigned n = 0;
   for (unsigned i = 0; i < agg_count(t); i++)
      n += agg_leaves(agg_member(t, i));
   return n;
}

static void
agg_make_params(struct air_ctx *c, const struct air_type *t, nir_parameter *params, unsigned *idx)
{
   if (!type_is_agg(t)) {
      if (t->kind != AIR_TYPE_POINTER)
         params[(*idx)++] = (nir_parameter){
            .num_components = (uint8_t)air_nir_components(t),
            .bit_size = (uint8_t)air_nir_bit_size(c, t),
         };
      return;
   }
   for (unsigned i = 0; i < agg_count(t); i++)
      agg_make_params(c, agg_member(t, i), params, idx);
}

static struct air_val *
agg_from_params(struct air_ctx *c, const struct air_type *t, unsigned *pidx)
{
   if (!type_is_agg(t)) {
      if (t->kind == AIR_TYPE_POINTER) {
         struct air_ptr p = { .class = AIR_PTR_NONE, .pointee = t->elem };
         return air_val_ptr(c, p);
      }
      return air_val_ssa(c, nir_load_param(&c->b, (*pidx)++));
   }
   struct air_val *v = air_val_agg(c, agg_count(t));
   for (unsigned i = 0; i < agg_count(t); i++)
      v->elems[i] = agg_from_params(c, agg_member(t, i), pidx);
   return v;
}

static bool
agg_to_srcs(struct air_ctx *c, const struct air_val *v, const struct air_type *t,
            nir_call_instr *call, unsigned *idx)
{
   if (!type_is_agg(t)) {
      if (t->kind == AIR_TYPE_POINTER)
         return true;
      unsigned nc = air_nir_components(t), bits = air_nir_bit_size(c, t);
      nir_def *d = v && v->kind == AIR_VAL_SSA ? v->def : NULL;
      if (v && !d && v->kind != AIR_VAL_NONE)
         return air_error(c, "intrinsic: a field of an aggregate argument that is not a number");
      if (d && (d->num_components != nc || d->bit_size != bits))
         return air_error(c, "intrinsic: a field of an aggregate argument of the wrong shape");
      call->params[(*idx)++] = nir_src_for_ssa(d ? d : nir_undef(&c->b, nc, bits));
      return true;
   }
   /* an array of numbers may be one vector here (a data constant) */
   if (v && v->kind == AIR_VAL_SSA && t->kind == AIR_TYPE_ARRAY && !type_is_agg(t->elem) &&
       t->elem->kind != AIR_TYPE_POINTER && air_nir_components(t->elem) == 1 &&
       v->def->num_components == t->count) {
      for (unsigned i = 0; i < t->count; i++)
         call->params[(*idx)++] = nir_src_for_ssa(nir_channel(&c->b, v->def, i));
      return true;
   }
   if (v && v->kind != AIR_VAL_AGG && v->kind != AIR_VAL_NONE)
      return air_error(c, "intrinsic: an aggregate argument that is not an aggregate here");
   for (unsigned i = 0; i < agg_count(t); i++) {
      const struct air_val *e = v && v->kind == AIR_VAL_AGG && i < v->num_elems ? v->elems[i] : NULL;
      if (!agg_to_srcs(c, e, agg_member(t, i), call, idx))
         return false;
   }
   return true;
}

static nir_function *
translate_callee(struct air_ctx *c, const struct air_function *f,
                 struct air_val **argv, bool *is_param, bool *offset_param)
{
""", "agg_from_params(struct air_ctx")
patch(a2n, """   unsigned nparams = f->num_args + nret;
   nir_function *fn = nir_function_create""", """   unsigned nparams = f->num_args + nret;
   for (unsigned i = 0; i < f->num_args; i++)   /* step 18 */
      if (is_param[i] && !offset_param[i] && type_is_agg(f->args[i].type))
         nparams += agg_leaves(f->args[i].type);
   nir_function *fn = nir_function_create""", "/* step 18 */\n      if (is_param[i] && !offset_param[i] && type_is_agg")
patch(a2n, """      if (!is_param[i])
         continue;
      const struct air_type *at = f->args[i].type;
      fn->params[idx++] = (nir_parameter){""", """      if (!is_param[i])
         continue;
      const struct air_type *at = f->args[i].type;
      if (type_is_agg(at)) {   /* step 18 */
         agg_make_params(c, at, fn->params, &idx);
         continue;
      }
      fn->params[idx++] = (nir_parameter){""", "agg_make_params(c, at, fn->params, &idx);")
patch(a2n, """      air_set(c, &f->args[i], air_val_ssa(c, nir_load_param(&c->b, pidx++)));
""", """      if (type_is_agg(f->args[i].type)) {   /* step 18 */
         air_set(c, &f->args[i], agg_from_params(c, f->args[i].type, &pidx));
         continue;
      }
      air_set(c, &f->args[i], air_val_ssa(c, nir_load_param(&c->b, pidx++)));
""", "agg_from_params(c, f->args[i].type, &pidx)")
patch(a2n, """      if (!is_param[i])
         continue;
      nir_def *a = air_get_ssa(c, in->operands[i + 1]);
""", """      if (!is_param[i])
         continue;
      if (type_is_agg(f->args[i].type)) {   /* step 18 */
         if (!agg_to_srcs(c, argv[i], f->args[i].type, call, &idx))
            return false;
         continue;
      }
      nir_def *a = air_get_ssa(c, in->operands[i + 1]);
""", "agg_to_srcs(c, argv[i], f->args[i].type, call, &idx)")

# 19. Edges a function constant rules out are dead while translating. The CFG walk records, for every block it
#     has finished, which of its out-edges can be taken: a conditional branch whose condition is a constant (a
#     function constant, folded by step 14b) takes one edge; anything else all of them; a block no live edge
#     reaches has none. A pointer phi then ignores an operand that comes in over a dead edge. QuartzCore's
#     fixed_frag_* picks each attachment as `phi [get_null_texture_2d, %no], [%tex, %yes]` under
#     fc_has_attachment_N; with the constants given that is one texture. Only phi resolution uses this; the
#     blocks are all still translated, and a back edge (a predecessor not yet walked) is treated as before.
patch(pr, "   struct hash_table *phi_regs;\n",
      "   struct hash_table *phi_regs;\n"
      "   /* step 19: per block of the function being walked: finished, live, and which out-edges are live */\n"
      "   bool *blk_done, *blk_live;\n"
      "   struct hash_table *dead_edges;   /* (pred block index << 32 | succ index) + 1 -> dead */\n",
      "bool *blk_done, *blk_live;")
patch(a2n, """   for (unsigned k = 0; k < in->num_operands; k++) {
      if (!in->targets[k] || !reachable[in->targets[k]->index])
         continue;
      struct hash_entry *e = _mesa_hash_table_search(c->values, in->operands[k]);
      if (!e)
         return air_error(c, "instruction: a phi of pointers whose operand comes in over "
""", """   for (unsigned k = 0; k < in->num_operands; k++) {
      if (!in->targets[k] || !reachable[in->targets[k]->index])
         continue;
      if (c->blk_done && c->blk_done[in->targets[k]->index]) {   /* step 19 */
         unsigned pi = in->targets[k]->index;
         uintptr_t key = ((uintptr_t)pi << 20 | c->cur_block) + 1;
         if (!c->blk_live[pi] || (c->dead_edges && _mesa_hash_table_search(c->dead_edges, (void *)key)))
            continue;
      }
      struct hash_entry *e = _mesa_hash_table_search(c->values, in->operands[k]);
      if (!e)
         return air_error(c, "instruction: a phi of pointers whose operand comes in over "
""", "/* step 19 */\n         unsigned pi")
patch(pr, "   bool *blk_done, *blk_live;\n", "   bool *blk_done, *blk_live;\n   unsigned cur_block;\n", "   unsigned cur_block;\n")
patch(a2n, """   for (unsigned oi = 0; oi < num_order; oi++)
      reachable[order[oi]] = true;

   for (unsigned oi = 0; oi < num_order; oi++) {
      unsigned bi = order[oi];
      const struct air_block *blk = &f->blocks[bi];
      nir_block *nb = nir_block_of(c, blk);
      c->b.cursor = nir_after_block(nb);
""", """   for (unsigned oi = 0; oi < num_order; oi++)
      reachable[order[oi]] = true;

   /* step 19: saved, because a call translates its callee's body in the middle of this walk */
   bool *saved_done = c->blk_done, *saved_live = c->blk_live;
   struct hash_table *saved_dead = c->dead_edges;
   unsigned saved_cur = c->cur_block;
   c->blk_done = rzalloc_array(c->mem_ctx, bool, MAX2(f->num_blocks, 1));
   c->blk_live = rzalloc_array(c->mem_ctx, bool, MAX2(f->num_blocks, 1));
   c->dead_edges = _mesa_pointer_hash_table_create(c->mem_ctx);
   c->blk_live[0] = true;
   bool walk_ok = translate_walk(c, f, order, num_order, reachable);
   c->blk_done = saved_done;
   c->blk_live = saved_live;
   c->dead_edges = saved_dead;
   c->cur_block = saved_cur;
   return walk_ok;
}

static bool
translate_walk(struct air_ctx *c, const struct air_function *f, const unsigned *order,
               unsigned num_order, const bool *reachable)
{
   for (unsigned oi = 0; oi < num_order; oi++) {
      unsigned bi = order[oi];
      const struct air_block *blk = &f->blocks[bi];
      nir_block *nb = nir_block_of(c, blk);
      c->b.cursor = nir_after_block(nb);
      c->cur_block = bi;   /* step 19 */
""", "bool walk_ok = translate_walk(")
# mark edges after the terminator: insert right before `const struct air_inst *term = ...; switch (term->op) {`
patch(a2n, """      const struct air_inst *term = blk->insts[blk->num_insts - 1];
      switch (term->op) {
      case AIR_OP_RET:
""", """      const struct air_inst *term = blk->insts[blk->num_insts - 1];
      {   /* step 19: which out-edges of this block can be taken */
         c->blk_done[bi] = true;
         if (c->blk_live[bi]) {
            int taken = -1;   /* -1: every edge */
            if (term->op == AIR_OP_BR && term->num_targets == 2 && term->targets[0] != term->targets[1]) {
               struct air_val *cv = air_get(c, term->operands[0]);
               if (cv && cv->kind == AIR_VAL_SSA && nir_src_is_const(nir_src_for_ssa(cv->def)))
                  taken = nir_src_as_uint(nir_src_for_ssa(cv->def)) ? 0 : 1;
            }
            for (unsigned t = 0; t < term->num_targets; t++) {
               if (!term->targets[t])
                  continue;
               if (taken < 0 || (int)t == taken) {
                  c->blk_live[term->targets[t]->index] = true;
               } else {
                  uintptr_t key = ((uintptr_t)bi << 20 | term->targets[t]->index) + 1;
                  _mesa_hash_table_insert(c->dead_edges, (void *)key, (void *)1);
               }
            }
         }
      }
      switch (term->op) {
      case AIR_OP_RET:
""", "/* step 19: which out-edges of this block can be taken */")

patch(a2n, "static bool translate_body(struct air_ctx *c);\n",
      "static bool translate_body(struct air_ctx *c);\n"
      "static bool translate_walk(struct air_ctx *c, const struct air_function *f, const unsigned *order,\n"
      "                           unsigned num_order, const bool *reachable);   /* step 19 */\n",
      "unsigned num_order, const bool *reachable);   /* step 19 */")

# 20. air2nir (the host tool only): AIR2NIR_FC=<n> gives every function constant the value n instead of 0, so
#     a census can translate the paths a pipeline that switches its features ON takes (QuartzCore's fixed_frag_*
#     under fc_has_attachment_N = 1 and the like). Unset, nothing changes.
a2t = os.path.join(air, "air2nir.c")
_t = open(a2t).read()
if "AIR2NIR_FC" not in _t:
    _old = "mod->size, &fc);\n"
    assert _t.count(_old) >= 3, "air2nir anchor"
    _t = _t.replace(_old, _old + "   air2nir_fc_override(fc, num_fc);   /* step 20 */\n")
    _t = _t.replace("mods[k].size, &fc);\n", "mods[k].size, &fc);\n      air2nir_fc_override(fc, num_fc);   /* step 20 */\n")
    _i = _t.index("\nint\nmain(int argc") if "\nint\nmain(int argc" in _t else None
    _helper = """
/* step 20 */
static void
air2nir_fc_override(struct air_constant_value *fc, unsigned n)
{
   const char *e = getenv("AIR2NIR_FC");
   if (!e)
      return;
   uint64_t v = strtoull(e, NULL, 0);
   for (unsigned i = 0; i < n; i++)
      fc[i].bits = v;
}
"""
    # before the first function that calls it
    _j = _t.index("air_module_function_constants(")
    _k = _t.rfind("\nstatic ", 0, _j)
    _t = _t[:_k] + "\n" + _helper + _t[_k:]
    open(a2t, "w").write(_t)

# 21. An exact ffma reaches ir3, which has no fused multiply-add and aborts on it (boot #35: backboardd, twice,
#     "Unhandled ALU op: ffma" in a 16-bit fragment shader -- TdkfBvcmA3Xhfc_IsrcM1 and the Liquid Glass shader
#     glass_background_cr_lph; ir3_context_error is an assertion in this -Db_ndebug=false build). The translator
#     emits nir_ffma for llvm.fmuladd, air.fma/fast_fma/mad and inside fmod. This Mesa only lowers the WEAK form:
#     ir3 sets float_mul_add = has_fmad | fuse, nir_opt_algebraic turns ffma_weak into fmul + fadd, and its late
#     pass fuses those into ir3's own fmad. So, before the driver sees the shader, every ffma of a bit size the
#     screen has no fused multiply-add for becomes ffma_weak. A screen that has one keeps its ffma.
am = os.path.join(air, "air_metal.c")
patch(am, "static void\nfinalize_for_gallium(nir_shader *nir, struct pipe_screen *screen)\n{\n",
      """/* step 21 (fdk-air-integrate.py) */
static bool
fdk_weaken_ffma_instr(nir_builder *b, nir_alu_instr *alu, void *data)
{
   const nir_shader_compiler_options *o = data;
   if (alu->op != nir_op_ffma)
      return false;
   unsigned bits = alu->def.bit_size;
   unsigned muladd = bits == 16 ? o->float_mul_add16 : bits == 64 ? o->float_mul_add64 : o->float_mul_add32;
   if (muladd & nir_float_muladd_support_has_ffma)
      return false;
   alu->op = nir_op_ffma_weak;
   return true;
}

static bool
fdk_weaken_ffma(nir_shader *nir, const nir_shader_compiler_options *o)
{
   if (!o)
      return false;
   return nir_shader_alu_pass(nir, fdk_weaken_ffma_instr, nir_metadata_all, (void *)o);
}

static void
finalize_for_gallium(nir_shader *nir, struct pipe_screen *screen)
{
   NIR_PASS(_, nir, fdk_weaken_ffma, screen->nir_options[nir->info.stage]);   /* step 21 */
""", "fdk_weaken_ffma_instr")

# 22. A texture over a buffer (-[MTLBuffer newTextureWithDescriptor:offset:bytesPerRow:]) handed the buffer's memory
#     over as a dma-buf, and the KGSL backend has no dma-buf export (kgsl_bo_dmabuf: -ENOSYS, "fd_bo_dmabuf:573:
#     failed to get dmabuf fd: -78" on iOS), so every such texture was refused and backboardd crashed on the nil
#     (boot #35, sig 11). Buffer and texture are on ONE screen, so the GEM-style handle is enough: freedreno's
#     WINSYS_HANDLE_TYPE_KMS gives fd_bo_handle(bo) and takes it back through fd_bo_from_handle, which finds the
#     same fd_bo in the device's handle table and takes a reference -- one memory, no export, no kernel call.
patch(am, """   struct winsys_handle out = { .type = WINSYS_HANDLE_TYPE_FD };
   if (device->software || !device->screen->resource_get_handle ||""",
      """   struct winsys_handle out = { .type = WINSYS_HANDLE_TYPE_KMS };   /* step 22 */
   if (device->software || !device->screen->resource_get_handle ||""", "WINSYS_HANDLE_TYPE_KMS };   /* step 22 */")
patch(am, """      struct winsys_handle whandle = {
         .type = WINSYS_HANDLE_TYPE_FD,
         .handle = (unsigned) import->id,""",
      """      struct winsys_handle whandle = {
         /* step 22: a buffer of this device comes as its handle, an IOSurface as its ID */
         .type = import->kind && !strcmp(import->kind, "buffer") ? WINSYS_HANDLE_TYPE_KMS : WINSYS_HANDLE_TYPE_FD,
         .handle = (unsigned) import->id,""", "a buffer of this device comes as its handle")

# 23. 16-bit (and 8-bit) image and storage-buffer data on the Adreno 5xx. ir3's a4xx/a5xx path has no half
#     registers on these: ldgb (load_ssbo) is always TYPE_U32, ldib/stib take full registers only (ir3's own
#     nir_opt_16bit_tex_image is a6xx-only: "blob dumps have no half regs on pixel 2's ldib or stib"). The
#     translator emits them at the data's own width -- a half texture read/write, a `device half *` load -- and
#     ir3_validate (this build keeps assertions) stopped 18 of QuartzCore's iOS 27 functions on the Adreno in
#     TWRP (air_qc_test, 2026-12-12: p3_clamp, edr_*, color_edr, stroke_*, fixed_vert_*_gen, buffer_image_blit,
#     inplace_copy). So, before the driver: image loads and stores of 16-bit data move 32-bit data and convert
#     beside them (the format still decides what is in memory), and every storage-buffer access is 32 bits wide
#     (nir_lower_mem_access_bit_sizes: aligned words and shifts for loads, atomics for a store narrower than a
#     word). A screen with 16-bit storage does not need it and is not harmed by it.
# 24. air.point_coord: ir3 has no load_point_coord ("Unhandled intrinsic type", fixed_frag_lph_cph/_cpf aborted
#     on the Adreno). Gallium takes gl_PointCoord as the PNTC varying (rasterizer sprite_coord_enable), so it
#     becomes one, as [[position]] becomes POS above for a screen that wants that.
patch(am, "static void\nfinalize_for_gallium(nir_shader *nir, struct pipe_screen *screen)\n{\n   NIR_PASS(_, nir, fdk_weaken_ffma, screen->nir_options[nir->info.stage]);   /* step 21 */\n",
      """/* step 23 (fdk-air-integrate.py) */
static bool
fdk_widen_image16_instr(nir_builder *b, nir_intrinsic_instr *in, void *data)
{
   switch (in->intrinsic) {
   case nir_intrinsic_image_load:
   case nir_intrinsic_bindless_image_load: {
      if (in->def.bit_size != 16)
         return false;
      nir_alu_type t = nir_alu_type_get_base_type(nir_intrinsic_dest_type(in));
      if (t == nir_type_invalid)
         t = nir_type_uint;
      in->def.bit_size = 32;
      nir_intrinsic_set_dest_type(in, t | 32);
      b->cursor = nir_after_instr(&in->instr);
      nir_def *n = t == nir_type_float ? nir_f2f16(b, &in->def) : nir_u2u16(b, &in->def);
      nir_def_rewrite_uses_after(&in->def, n);
      return true;
   }
   case nir_intrinsic_image_store:
   case nir_intrinsic_bindless_image_store: {
      nir_def *v = in->src[3].ssa;
      if (v->bit_size != 16)
         return false;
      nir_alu_type t = nir_alu_type_get_base_type(nir_intrinsic_src_type(in));
      if (t == nir_type_invalid)
         t = nir_type_uint;
      b->cursor = nir_before_instr(&in->instr);
      nir_def *w = t == nir_type_float ? nir_f2f32(b, v) : t == nir_type_int ? nir_i2i32(b, v) : nir_u2u32(b, v);
      nir_src_rewrite(&in->src[3], w);
      nir_intrinsic_set_src_type(in, t | 32);
      return true;
   }
   default:
      return false;
   }
}

static nir_mem_access_size_align
fdk_ssbo_words(nir_intrinsic_op intrin, uint8_t bytes, uint8_t bit_size, uint32_t align_mul,
               uint32_t align_offset, bool offset_is_const, enum gl_access_qualifier access,
               const void *cb_data)
{
   if (bit_size >= 32)
      return (nir_mem_access_size_align){
         .num_components = MAX2(1, MIN2(bytes / (bit_size / 8), 4)), .bit_size = bit_size,
         .align = MIN2(bit_size / 8, 4), .shift = nir_mem_access_shift_method_scalar };
   return (nir_mem_access_size_align){
      .num_components = MAX2(1, MIN2(DIV_ROUND_UP(bytes, 4), 4)), .bit_size = 32, .align = 4,
      .shift = nir_mem_access_shift_method_scalar };
}

static bool
fdk_widen_mem16(nir_shader *nir)
{
   bool progress = nir_shader_intrinsics_pass(nir, fdk_widen_image16_instr, nir_metadata_control_flow, NULL);
   const nir_lower_mem_access_bit_sizes_options opts = {
      .callback = fdk_ssbo_words, .modes = nir_var_mem_ssbo,
      .may_lower_unaligned_stores_to_atomics = true };
   progress |= nir_lower_mem_access_bit_sizes(nir, &opts);
   return progress;
}

static void
finalize_for_gallium(nir_shader *nir, struct pipe_screen *screen)
{
   NIR_PASS(_, nir, fdk_weaken_ffma, screen->nir_options[nir->info.stage]);   /* step 21 */
   NIR_PASS(_, nir, fdk_widen_mem16);   /* step 23 */
   /* step 24: gl_PointCoord as the PNTC varying */
   if (nir->info.stage == MESA_SHADER_FRAGMENT) {
      static const nir_lower_sysvals_to_varyings_options pntc_opts = { .point_coord = true };
      if (nir_lower_sysvals_to_varyings(nir, &pntc_opts)) {
         nir_foreach_shader_in_variable(var, nir)
            if (var->data.location == VARYING_SLOT_PNTC)
               var->data.driver_location = nir->num_inputs++;
      }
   }
""", "fdk_widen_image16_instr")

# 25. (boot #36, 2026-12-12) MTLTextureUsage bits above 0xff: Apple's private ones. QuartzCore's
#     CA::OGL::MetalContext::create_surface_with_properties ORs 0x10000 (its flag bit 23) and 0x4000 (bit 25) into
#     the usage of its surface textures; the library refused them ("usage bits 0x10000 are not MTLTextureUsage's",
#     x4820 in backboardd), so every such surface was nil ("Failed to allocate WxH surface texture.", x7086, up to
#     1152x2496): the missing wallpaper and layers. The binding is decided by the public bits only, as before.
patch(am, """   unsigned known = RWA_USAGE_SHADER_READ | RWA_USAGE_SHADER_WRITE |
                    RWA_USAGE_RENDER_TARGET | RWA_USAGE_PIXEL_FORMAT_VIEW;
""", """   unsigned known = RWA_USAGE_SHADER_READ | RWA_USAGE_SHADER_WRITE |
                    RWA_USAGE_RENDER_TARGET | RWA_USAGE_PIXEL_FORMAT_VIEW |
                    0xffffff00u;   /* step 25: Apple's private bits (QuartzCore 0x10000, 0x4000) */
""", "step 25: Apple's private bits")

# 26. (boot #37, 2026-12-12) the last argument of the iOS 27 read form is the texture's declared access, as the
#     mangled helper names in VideoToolbox's VTMTSComputeFunction show: texture2d<T, access::sample> reads pass 0,
#     texture2d<T, access::read> reads pass 1. Both are read-only, bound as sampler views, and fetch the same texel.
#     The refusal of 1 left the poster snapshot (VTMTSComputeFunction, MercuryPosterExtension x347) without its
#     compute pipeline. Written access (2, 3) stays refused: that texture is an image.
patch(ai, """         if (last != 0)
            return air_error(c, "intrinsic: air.%s with %u as its last argument (only 0 is "
                                "understood)", n->part[0], (unsigned)last);
""", """         if (last > 1)   /* step 26: 0 access::sample, 1 access::read */
            return air_error(c, "intrinsic: air.%s with %u as its last argument (only 0 and 1, "
                                "a read-only texture, are understood)", n->part[0], (unsigned)last);
""", "step 26: 0 access::sample")

# 27. (boot #37, 2026-12-12) a pointer that moves inside ONE buffer from iteration to iteration. RenderBox's
#     path_distance_vertex (RB::Shader::Path, the "path_distance" pipeline MercuryPosterExtension builds, refused
#     x4 in boot #37) binary-searches its CubicSegment array: `%71 = phi ptr [%61, entry], [%81, loop]` with
#     `%81 = select %c, ptr %71, ptr %75` and `%75 = gep %71, %n`. Every operand points into the same device
#     buffer; only the byte offset is decided at run time. A pointer here is (buffer, byte offset as a NIR value),
#     so: (a) a select between two places in the same buffer is one pointer whose offset is selected; (b) a pointer
#     phi whose operands all name the same buffer -- one of them still untranslated (a loop edge), or offsets
#     that differ -- carries its offset in a 32-bit register, stored at the end of every predecessor like every
#     other phi (translate_walk's store loop). A store that finds a different buffer is refused there.
patch(a2n, """   return nir_src_as_uint(nir_src_for_ssa(a->offset)) ==
          nir_src_as_uint(nir_src_for_ssa(b->offset));
}
""", """   return nir_src_as_uint(nir_src_for_ssa(a->offset)) ==
          nir_src_as_uint(nir_src_for_ssa(b->offset));
}

/* step 27: the buffers whose pointers are a byte offset that can live in a register */
static bool
offset_ptr(const struct air_val *v)
{
   return v && v->kind == AIR_VAL_PTR && !v->ptr.null_only && !v->ptr.maybe_null &&
          (v->ptr.class == AIR_PTR_SSBO || v->ptr.class == AIR_PTR_UBO ||
           v->ptr.class == AIR_PTR_SHARED || v->ptr.class == AIR_PTR_CONSTANT_DATA);
}

static bool
same_buffer(const struct air_ptr *a, const struct air_ptr *b)
{
   return a->class == b->class && a->binding == b->binding && a->is_image == b->is_image;
}

static nir_def *
ptr_offset32(struct air_ctx *c, const struct air_ptr *p)
{
   return p->offset ? nir_u2u32(&c->b, p->offset) : nir_imm_int(&c->b, 0);
}
""", "step 27: the buffers whose")
patch(a2n, """static bool
resolve_pointer_phi(struct air_ctx *c, const struct air_inst *in, const bool *reachable)
{
""", """/* step 27 (b): 1 handled, 0 not this case (the plain resolution goes on), -1 refused */
static int
carried_pointer_phi(struct air_ctx *c, const struct air_inst *in, const bool *reachable)
{
   struct air_val *first = NULL;
   bool missing = false, differ = false;
   for (unsigned k = 0; k < in->num_operands; k++) {
      if (!in->targets[k] || !reachable[in->targets[k]->index])
         continue;
      if (c->blk_done && c->blk_done[in->targets[k]->index]) {
         unsigned pi = in->targets[k]->index;
         uintptr_t key = ((uintptr_t)pi << 20 | c->cur_block) + 1;
         if (!c->blk_live[pi] || (c->dead_edges && _mesa_hash_table_search(c->dead_edges, (void *)key)))
            continue;
      }
      struct hash_entry *e = _mesa_hash_table_search(c->values, in->operands[k]);
      if (!e) {
         missing = true;
         continue;
      }
      struct air_val *v = e->data;
      if (!offset_ptr(v))
         return 0;
      if (!first)
         first = v;
      else if (!same_buffer(&first->ptr, &v->ptr))
         return 0;
      else if (!same_ptr(&first->ptr, &v->ptr))
         differ = true;
   }
   if (!first || (!missing && !differ))
      return 0;
   nir_builder eb = nir_builder_at(nir_before_impl(c->b.impl));
   nir_def *reg = nir_decl_reg(&eb, 1, 32, 0);
   _mesa_hash_table_insert(c->phi_regs, in, reg);
   struct air_ptr p = first->ptr;
   p.offset = nir_load_reg(&c->b, reg);
   air_set(c, &in->base, air_val_ptr(c, p));
   return 1;
}

static bool
resolve_pointer_phi(struct air_ctx *c, const struct air_inst *in, const bool *reachable)
{
   {   /* step 27 */
      int carried = carried_pointer_phi(c, in, reachable);
      if (carried)
         return carried > 0;
   }
""", "step 27 (b): 1 handled")
patch(a2n, """         if (nir_src_is_const(nir_src_for_ssa(pc))) {   /* step 14 */
            air_set(c, &in->base, nir_src_as_uint(nir_src_for_ssa(pc)) ? pa : pb);
            return true;
         }
""", """         if (nir_src_is_const(nir_src_for_ssa(pc))) {   /* step 14 */
            air_set(c, &in->base, nir_src_as_uint(nir_src_for_ssa(pc)) ? pa : pb);
            return true;
         }
         if (offset_ptr(pa) && offset_ptr(pb) && same_buffer(&pa->ptr, &pb->ptr)) {   /* step 27 (a) */
            struct air_ptr p = pa->ptr;
            p.offset = nir_bcsel(&c->b, pc, ptr_offset32(c, &pa->ptr), ptr_offset32(c, &pb->ptr));
            air_set(c, &in->base, air_val_ptr(c, p));
            return true;
         }
""", "step 27 (a)")
patch(a2n, """            c->b.cursor = *(nir_cursor *)ce->data;
            nir_def *val = air_get_ssa(c, in->operands[k]);
            if (!val)
               return false;
            nir_store_reg(&c->b, val, re->data);
""", """            c->b.cursor = *(nir_cursor *)ce->data;
            nir_def *val;
            if (in->base.type->kind == AIR_TYPE_POINTER) {   /* step 27 (b): the offset */
               unsigned pi = in->targets[k]->index;
               uintptr_t key = ((uintptr_t)pi << 20 | bi) + 1;
               if (!c->blk_live[pi] || _mesa_hash_table_search(c->dead_edges, (void *)key))
                  continue;
               struct hash_entry *pe = _mesa_hash_table_search(c->values, &in->base);
               struct air_val *ov = air_get(c, in->operands[k]);
               if (!pe || !ov)
                  return false;
               if (!offset_ptr(ov) || !same_buffer(&((struct air_val *)pe->data)->ptr, &ov->ptr))
                  return air_error(c, "instruction: a phi of pointers whose loop edge brings a "
                                      "pointer into a different buffer");
               val = ptr_offset32(c, &ov->ptr);
            } else {
               val = air_get_ssa(c, in->operands[k]);
            }
            if (!val)
               return false;
            nir_store_reg(&c->b, val, re->data);
""", "step 27 (b): the offset")

# 28. (boot #37, 2026-12-12) the unpack forms VideoToolbox's VTMTSComputeFunction declares besides unorm4x8:
#     air.unpack.unorm2x16 / snorm2x16 / snorm4x8 (.v2f32/.v2f16/.v4f..), and air.unpack.unorm.rgb10a2 (.v4f32/.v4f16).
#     Component 0 is the low bits in all of them (Metal's unpack_unorm2x16_to_float and unpack_unorm10a2_to_float,
#     GLSL's unpackUnorm2x16; RGB10A2 is R in bits 0-9, A in 30-31). NIR has unpack_unorm_2x16 / snorm opcodes
#     (ir3 lowers them); rgb10a2 is three 10-bit fields / 1023 and a 2-bit one / 3. Half results are narrowed.
patch(ai, """   } else if (!strcmp(op, "pack") && n->num >= 2 &&
              (!strcmp(n->part[1], "unorm4x8") || !strcmp(n->part[1], "snorm4x8") ||""",
"""   } else if (!strcmp(op, "unpack") && n->num >= 2 &&   /* step 28 */
              (!strcmp(n->part[1], "unorm2x16") || !strcmp(n->part[1], "snorm2x16") ||
               !strcmp(n->part[1], "snorm4x8") ||
               (n->num >= 3 && !strcmp(n->part[1], "unorm") && !strcmp(n->part[2], "rgb10a2")))) {
      const char *k = n->part[1];
      nir_def *w = nir_u2u32(&c->b, a[0]);
      if (!strcmp(k, "unorm2x16"))
         r = nir_unpack_unorm_2x16(&c->b, w);
      else if (!strcmp(k, "snorm2x16"))
         r = nir_unpack_snorm_2x16(&c->b, w);
      else if (!strcmp(k, "snorm4x8"))
         r = nir_unpack_snorm_4x8(&c->b, w);
      else {
         nir_def *ch[4];
         for (unsigned i = 0; i < 3; i++)
            ch[i] = nir_fmul_imm(&c->b, nir_u2f32(&c->b, nir_ubitfield_extract_imm(&c->b, w, 10 * i, 10)),
                                 1.0 / 1023.0);
         ch[3] = nir_fmul_imm(&c->b, nir_u2f32(&c->b, nir_ushr_imm(&c->b, w, 30)), 1.0 / 3.0);
         r = nir_vec(&c->b, ch, 4);
      }
      if (air_nir_bit_size(c, in->base.type) == 16)
         r = nir_f2f16(&c->b, r);
   } else if (!strcmp(op, "pack") && n->num >= 2 &&
              (!strcmp(n->part[1], "unorm4x8") || !strcmp(n->part[1], "snorm4x8") ||""", "step 28 */")

# 29. (boot #37, 2026-12-12) llvm.bswap (VTMTSComputeFunction, .i32 for its big-endian pixel words; .i16 too):
#     NIR has no byte-swap opcode, so it is the shifts and masks, per component.
patch(ai, """   if (!strncmp(name, "llvm.umax.", 10) || !strncmp(name, "llvm.umin.", 10) ||
""", """   if (!strncmp(name, "llvm.bswap.", 11)) {   /* step 29 */
      nir_def *x = air_get_ssa(c, in->operands[1]);
      if (!x)
         return false;
      nir_def *r;
      if (x->bit_size == 16) {
         r = nir_ior(&c->b, nir_ishl_imm(&c->b, x, 8), nir_ushr_imm(&c->b, x, 8));
      } else if (x->bit_size == 32) {
         r = nir_ior(&c->b,
                     nir_ior(&c->b, nir_ishl_imm(&c->b, x, 24), nir_ushr_imm(&c->b, x, 24)),
                     nir_ior(&c->b, nir_iand_imm(&c->b, nir_ishl_imm(&c->b, x, 8), 0x00ff0000),
                             nir_iand_imm(&c->b, nir_ushr_imm(&c->b, x, 8), 0x0000ff00)));
      } else {
         return air_error(c, "intrinsic: %s on %u bits (16 and 32 are understood)", name,
                          x->bit_size);
      }
      air_set(c, &in->base, air_val_ssa(c, r));
      return true;
   }
   if (!strncmp(name, "llvm.umax.", 10) || !strncmp(name, "llvm.umin.", 10) ||
""", "step 29 */")

# 30. (boot #37, 2026-12-12) `inttoptr (i64 K to ptr addrspace(N))` as a constant: what LLVM folds a field access
#     through a null struct pointer into (VTMTSComputeFunction: `load float, ptr addrspace(2) inttoptr (i64 48 ...)`
#     x67, on the switch cases of its disabled transfer modes, next to `load i32, ptr addrspace(2) null`). It is
#     null plus K, so it is step 16's null pointer: loads read zero, stores do nothing. A non-constant integer is
#     still refused.
patch(a2n, """      if (k->expr_op == AIR_OP_CAST && k->expr_sub == AIR_CAST_BITCAST &&
          k->base.type->kind == AIR_TYPE_POINTER)
         return air_get(c, k->operands[0]);
""", """      if (k->expr_op == AIR_OP_CAST && k->expr_sub == AIR_CAST_BITCAST &&
          k->base.type->kind == AIR_TYPE_POINTER)
         return air_get(c, k->operands[0]);
      {   /* step 30: inttoptr of a constant integer is null plus that many bytes */
         uint64_t addr;
         if (k->expr_op == AIR_OP_CAST && k->expr_sub == AIR_CAST_INTTOPTR &&
             k->base.type->kind == AIR_TYPE_POINTER && air_const_uint(k->operands[0], &addr)) {
            struct air_ptr p = { .class = AIR_PTR_NONE, .pointee = k->base.type->elem };
            return air_val_ptr(c, p);
         }
      }
""", "step 30: inttoptr")

# 31. (boot #37, 2026-12-12) air.pack.unorm.rgb10a2 (.v4f32/.v4f16, VTMTSComputeFunction): the inverse of step 28's
#     unpack, R in bits 0-9 and A in 30-31: each channel clamped to [0, 1], scaled (1023, 1023, 1023, 3) and
#     rounded to nearest even, as GLSL's packUnorm and Metal's pack_float_to_unorm10a2 round.
patch(ai, """   } else if (!strcmp(op, "pack") && n->num >= 2 &&
              (!strcmp(n->part[1], "unorm4x8") || !strcmp(n->part[1], "snorm4x8") ||""",
"""   } else if (!strcmp(op, "pack") && n->num >= 3 && !strcmp(n->part[1], "unorm") &&   /* step 31 */
              !strcmp(n->part[2], "rgb10a2")) {
      nir_def *x = a[0];
      if (x->bit_size != 32)
         x = nir_f2f32(&c->b, x);
      r = nir_imm_int(&c->b, 0);
      for (unsigned i = 0; i < 4 && i < x->num_components; i++) {
         nir_def *q = nir_f2u32(&c->b, nir_fround_even(&c->b, nir_fmul_imm(&c->b, nir_fsat(&c->b,
                                 nir_channel(&c->b, x, i)), i < 3 ? 1023.0 : 3.0)));
         r = nir_ior(&c->b, r, nir_ishl_imm(&c->b, q, 10 * i));
      }
   } else if (!strcmp(op, "pack") && n->num >= 2 &&
              (!strcmp(n->part[1], "unorm4x8") || !strcmp(n->part[1], "snorm4x8") ||""", "step 31 */")

# 32. (boot #38, 2026-12-12) A compute pipeline reports the compiled shader's own thread limit. It reported the
#     device's (512 on the Adreno 512); VideoToolbox's VTMTSComputeFunction then asked for 32 x 16 = 512 threads
#     (threadExecutionWidth x maxTotal / width) and every dispatch was refused: ir3's variant of that kernel takes
#     at most 32 (registers; TWRP, air_qc_test --threads, logs/b38/vt-threads.txt), so MercuryPosterExtension drew
#     no wallpaper. At creation the variant for (width, 1, 1) gives a first limit; a size counts once the variant
#     built for it accepts it (halving down to one wave), and that is what -maxTotalThreadsPerThreadgroup says.
#     The dispatch check stays.
am = os.path.join(air, "air_metal.c")
patch(am, """struct rwa_compute *
rwa_compute_create(struct rwa_device *device, const void *bitcode, size_t size,""",
"""static void *compute_state_for(struct rwa_compute *compute, const unsigned block[3],
                               char *why, size_t why_size);   /* step 32 */

struct rwa_compute *
rwa_compute_create(struct rwa_device *device, const void *bitcode, size_t size,""", "step 32 */")
patch(am, """   compute->caps.max_threads_per_group = device->max_threads_per_group;
""", """   compute->caps.max_threads_per_group = device->max_threads_per_group;
   {  /* step 32b: the compiled variant's limit. A larger group can make ir3 build a variant that takes
       * fewer threads (VTMTSComputeFunction: the variant for 32 takes 64, the one for 64 takes 32), so a
       * size counts only once the variant built FOR it accepts it: halve from the first answer down to
       * one wave. */
      const unsigned w = MAX2(device->thread_execution_width, 1);
      const unsigned probe[3] = { w, 1, 1 };
      char probe_why[256] = "";
      void *cso = compute_state_for(compute, probe, probe_why, sizeof(probe_why));
      if (cso && device->pipe->get_compute_state_info) {
         struct pipe_compute_state_object_info si = { 0 };
         device->pipe->get_compute_state_info(device->pipe, cso, &si);
         unsigned n = MIN2(si.max_threads ? si.max_threads : w, compute->caps.max_threads_per_group);
         n = MAX2(n / w * w, w);
         while (n > w) {
            const unsigned block[3] = { n, 1, 1 };
            if (compute_state_for(compute, block, probe_why, sizeof(probe_why)))
               break;
            n = MAX2(n / 2 / w * w, w);
         }
         compute->caps.max_threads_per_group = n;
      }
   }
""", "step 32b")

print("air integrated into", mesa)
