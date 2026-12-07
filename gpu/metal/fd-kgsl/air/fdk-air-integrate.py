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
print("air integrated into", mesa)
