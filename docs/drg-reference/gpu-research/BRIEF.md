# GPU research brief (shared by all research agents)

## The project
iOS 16.7.16 (iPhone X / iPhone10,3 userland, Apple's XNU 8796 kernel) runs on a **Nokia 6.1 Plus (DRG, Qualcomm SDM636)**.
Boot #31: home screen, touch, buttons work; everything is drawn by the **CPU** (CoreAnimation software renderer `CA::OGL::SWContext`) and is slow.
Goal: make iOS's UI render on the phone's **Adreno 509 GPU**. Plan: `F:\Nokia-HackiOs\drg\GPU-PLAN.md` (read it first).
Key fact: iOS 16's QuartzCore still has `CA::OGL::GLESContext` (OpenGL ES back-end) besides MetalContext/GLContext/SWContext.

## Hard project rules (from the user)
- Only Nokia-specific (this phone's own hardware data, HMD's Nokia kernel source, this phone's vendor files) or Apple-specific material;
  otherwise our own code. No other third-party code (no Mesa, no libhybris, no other phones' drivers).
- No assumptions: every number from this phone's device tree, HMD's source, Apple's binaries, or a measurement. Say "unknown" otherwise.
- **Read-only research.** Do not touch the phone, do not push to git, do not start CI, do not delete or overwrite any file, do not unmount anything.
  Write only inside `F:\Nokia-HackiOs\drg\gpu-research\` (and scratch files under `/root/gpures/<your-topic>/` in WSL).

## Environment (Windows 10; Git Bash for the Bash tool; WSL Ubuntu as root)
- Run WSL work as: `MSYS_NO_PATHCONV=1 wsl -d Ubuntu -u root -- bash -s <<'EOF' ... EOF` (a heredoc; wsl.exe expands `$vars` in plain args too early).
- WSL can restart between calls: start every WSL script with `. /root/drgtools/gpu-env.sh` (loads hfsplus, mounts the iOS root image read-only at `/mnt/r10ro`).
- F: is `/mnt/f/...` inside WSL and `/f/...` in Git Bash. WSL reads of F: are slow; keep big work inside WSL (`/root/...`).
- WSL has 7 GB RAM shared by all agents: do not load whole multi-GB files into Python memory; stream or mmap.
- Tools in WSL: python3, llvm-objdump/llvm-objcopy/llvm-readtapi/llvm-nm (LLVM 21), clang-21, ld64.lld (Mach-O linker), aarch64-linux-gnu-gcc, ffmpeg.

## iOS image and shared cache helpers
- Root: `/mnt/r10ro` (System/Library/Frameworks, PrivateFrameworks, Extensions, usr/lib, usr/libexec...).
- dyld shared cache: `/mnt/r10ro/System/Library/Caches/com.apple.dyld/dyld_shared_cache_arm64*` (unslid base 0x180000000).
- `python3` with `sys.path.insert(0,'/root/drgtools'); from dsc import *` gives:
  `read(addr, n)` (bytes at an unslid cache address), `find(addr)` (file, offset), `images()` (list of (header addr, path)),
  `macho_exports(header_addr)` (dict symbol -> addr from the image's export trie), `uleb()`.
- All local symbols of the cache (8.7 M lines, "hexaddr name"): `/root/drgtools/dsc-syms.txt` (grep it; 604 MB).
- Disassemble cache bytes: write `read(a, n)` to a file, `llvm-objcopy -I binary -O elf64-littleaarch64 --rename-section=.data=.text,code f.bin f.o`,
  then `llvm-objdump -d f.o` and add the start address to offsets. ADRP/ADD/LDR pairs need manual resolution (examples in `/root/drgtools/dsc.py` users).
- Mach-O dependencies of an on-disk binary: `/root/drgtools/macho_deps.py`.

## Nokia sources
- This phone's device tree (decoded): `F:\Nokia-HackiOs\device-info\fdt.dts` (`/mnt/f/Nokia-HackiOs/device-info/fdt.dts`).
- HMD's DRG kernel source (Nokia's own): GitHub `nokia-6-1-plus/kernel_nokia_DRG_sprout`, branch `dot-p`.
  Fetch single files with `gh api -H "Accept: application/vnd.github.raw" "repos/nokia-6-1-plus/kernel_nokia_DRG_sprout/contents/<path>?ref=dot-p"`
  (Git Bash). Already fetched files are in `F:\Nokia-HackiOs\research\hmd-drg-kernel\`; save new ones there too.
- Hardware facts measured so far: `F:\Nokia-HackiOs\drg\BOOTLOG.md`, `F:\Nokia-HackiOs\nokia61plus-hw-notes.md`.

## Our kernel (XNU 8796 + DRG patches 0900-0910)
- Patched tree with all patches applied: `/root/drgxnu/tree-0904` (name is historical). DRG files: `bsd/dev/drg_*.c`, `bsd/kern/drg_*.c`,
  `iokit/Kernel/arm/Drg*.cpp`, `iokit/Kernel/arm/hid/DrgHID.cpp`, `osfmk/arm64/drg_*`.
- Built-in AMFI stand-in: `bsd/kern/drg_amfi.c` (MAC policy "DRG AMFI" + permissive "Sandbox"; every signed root-volume binary is a platform binary).
- IOSurface/framebuffer stand-ins: `iokit/Kernel/arm/DrgSurface.cpp`, `DrgFramebuffer.cpp` (AppleCLCD).

## Output
Write your findings to `F:\Nokia-HackiOs\drg\gpu-research\<topic>.md`: what you found, with evidence for every claim
(symbol names, addresses, file:line in HMD's source, device-tree node and line). Separate "measured/read" from "inferred".
