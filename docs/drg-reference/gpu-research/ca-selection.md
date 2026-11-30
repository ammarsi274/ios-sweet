# How iOS 16.7.16 CoreAnimation picks its renderer, and what `CA::OGL::GLESContext` needs

Topic G0 of `drg/GPU-PLAN.md`. Read-only research, 2026-10-29. Source: the r10 root image's dyld shared cache (unslid base 0x180000000),
QuartzCore at 0x188284000 (`__text` 0x188285f84 + 0x2c9a08), OpenGLES at 0x1d3f4b000. Every address below is an unslid shared-cache address.

Confidence tags used throughout:
- **[read]**: read in Apple's code (disassembly at the address given) or in a file at the line given.
- **[measured]**: seen in this phone's own logs (boot 16/17/18 log strings in WSL `/root/drgtools/boot1{6,7,8}-logstrings.txt`).
- **[inferred]**: my conclusion from the above; not checked on the phone.

Annotated disassembly behind the claims is in `drg/gpu-research/ca-selection-evidence/` (file names given per section).
How it was made is in section 7.

---

## 0. Short answer

1. backboardd's display server is `CA::WindowServer::EAGLServer`. Its virtual `renderer()` (0x1882eaf3c) picks the back-end in this fixed order:
   **Metal → OpenGL ES → nothing.** If it returns nothing, the base class falls back to `Server::sw_renderer()` (0x1884f4c54), which builds
   `CA::OGL::SWContext`. This is the path the Nokia uses today. [read]
2. **Metal** is used if `CAMetalContextCreate()` returns a device. That function is `MTLCreateSystemDefaultDevice()`, preceded, once per process,
   by a loop that waits up to **301 × IOServiceGetMatchingServices("IOAcceleratorES") with 100 ms sleeps (about 30 s)** for a GPU service to appear. [read]
3. **OpenGL ES** is tried only when Metal failed and `CA_ENABLE_OGL` is unset or non-zero. **The default is on.** The code creates
   `[[EAGLContext alloc] initWithAPI:3 properties:{kEAGLContextPropertyAccelerated:YES, kEAGLContextPropertyClientRetainRelease:YES}]`. If that
   returns nil it tries API 2, but a `GLESContext` is built **only if `-[EAGLContext API]` returns 3 (OpenGL ES 3)**. [read]
4. No environment variable or defaults key can **force** GLES. `CA_ENABLE_OGL` can only switch GLES **off**. No defaults key takes part in the
   Metal/GLES/SW choice. [read]
5. The Nokia is on SWContext because **both** attempts fail: there is no Metal device, and EAGL cannot initialise because OpenGLES finds no
   `IOAcceleratorES` / `IOAcceleratorESLegacy` service. The phone's logs show exactly this sequence in backboardd on boots 16, 17 and 18. [measured + read]
6. To get `GLESContext` **without changing QuartzCore**, one thing has to become true: an **ES3** `EAGLContext` has to be creatable in backboardd
   while Metal still fails. Then `GLESContext` drives the GPU only through:
   - the EAGL object (7 selectors), and
   - a function table returned by `-[EAGLContext getMacroContextPrivate]`. QuartzCore uses **63 OpenGL ES entry points** from that table
     (section 2.3). It imports **no** `gl*` symbol directly.

   The display is drawn into the IOMobileFramebuffer swap **IOSurface**: the surface is attached to a `GL_TEXTURE_2D` with
   `-[EAGLContext attachImage:toCoreSurface:invertedRender:]`, and that texture becomes `GL_COLOR_ATTACHMENT0` of an FBO.
   It does **not** use CAEAGLLayer and does **not** use a renderbuffer. [read]

---

## 1. Where the render server creates its contexts

### 1.1 Display → server
- `CA::WindowServer::AppleDisplay::new_server()` 0x1883abea4 [read]:
  - allocates 0x328 bytes;
  - calls `CA::WindowServer::EAGLServer::EAGLServer(IOMFBDisplay*, CFString*)` (0x1883da11c);
  - the name argument is `@"LCD"` (0x1d5b4d3c0) or `@"TVOut"` (0x1d5b4d3e0), chosen by bit 0x100 of the 64-bit field at display+0x9f2.

  This is the only caller of the EAGLServer constructor that the xref scan found.
- EAGLServer's vtable 0x1d5b39ee0 (evidence `eagl_render_update_surface.txt`) [read]:
  - slot +0x1a0 is `EAGLServer::renderer()`. In the base vtable 0x1d5b29c28 the same slot is `Server::renderer()` (0x1884f4c4c: `mov x0,#0; ret`).
  - slot +0x178 is `EAGLServer::render_update`.
  - slot +0x180 is `EAGLServer::render_surface`.
- [inferred] The Nokia's AppleCLCD display goes through `AppleDisplay` and therefore `EAGLServer`. This is consistent with the IOAcceleratorES
  lookups that backboardd makes (section 3.1).

### 1.2 `EAGLServer::EAGLServer` (0x1883da11c, evidence `eaglserver_ctor.txt`) [read]
- The first time the constructor runs (once-flag byte at 0x1dcdf86f8), it reads `CA_ENABLE_OGL`:
  ```
  1883da844  adrp/add x0 -> "CA_ENABLE_OGL" (cstring 0x18857f493)
  1883da84c  bl getenv
  1883da854  cbz x0 -> w8 = 1                 ; unset -> enabled
  1883da858  bl atoi ; w8 = (atoi(value) != 0) ; set -> enabled iff the number is non-zero
  1883da870  strb w8, [0x1dcdf81b9]           ; global "enable OGL" byte
  ```
  `0x1dcdf81b9` is written only here and read only in `EAGLServer::renderer()` at 0x1882eb044 (xref scan over QuartzCore `__text`).
- At the end of the constructor:
  ```
  1883da880  ldrh w8, [display, #0x240]
  1883da884  tst  w8, #0x1c00
  1883da888  b.ne skip
  1883da890  bl   EAGLServer::renderer()
  ```
  So the renderer is created eagerly in the constructor when those display bits are 0. Otherwise it is created lazily on the first render.
  The meaning of the bits at display+0x240 is **unknown**.

### 1.3 `EAGLServer::renderer()`: the selection logic (0x1882eaf3c..0x1882eb21c, evidence `eaglserver_renderer.txt`) [read]
Offsets are in the EAGLServer object (`this`) and in the IOMFBDisplay (`disp` = this+0x60). The field names are mine; the offsets are Apple's.

1. **Cached path.** If `this+0x320` (the `CA::OGL::Renderer*`) is non-NULL, it is returned. The exception: if the context at `this+0x318` has
   bit 12 set in its halfword at +0x308, `purge_contexts()` runs and the renderer is rebuilt (0x1882eaf68..0x1882eaf8c).
2. **Metal.**
   - If `disp+0x108` is NULL, call `_CAMetalContextCreate()` (0x18838421c) and store the result there (0x1882eaf9c).
   - If it is still NULL, go to step 3.
   - Otherwise, at 0x1882eafc4, call `CA::OGL::new_metal_context(device, 0, 0, 0, 0, MetalPriority 4, @"com.apple.coreanimation.EAGLServer")`
     and store the result in this+0x318. Then build `new Renderer(ctx)` (0x180 bytes) in this+0x320.
   - Call `ctx->vtable[0x98](flag)`. That slot is `warmup_shaders(bool)` in the GLES and SW vtables. Here `flag` is
     `CADeviceUseFramebufferCompression && !(disp+0x9f2 & 0x400000)` (section 1.7).
   - Store the renderer in `disp+0x118`. If the renderer is non-NULL, return it.
3. **OpenGL ES** (0x1882eb040):
   - `if (!*(u8*)0x1dcdf81b9) return NULL;` (`CA_ENABLE_OGL` = 0).
   - `ctx = disp+0x100`. If it is NULL:
     - `props = [NSMutableDictionary new]`, then `props[kEAGLContextPropertyAccelerated] = kCFBooleanTrue` and
       `props[kEAGLContextPropertyClientRetainRelease] = kCFBooleanTrue` (0x1882eb058..0x1882eb09c).
     - `ctx = [[EAGLContext alloc] initWithAPI:3 properties:props]` (0x1882eb0b4).
     - If nil: `ctx = [[EAGLContext alloc] initWithAPI:2 properties:props]` (0x1882eb0e8).
     - `disp+0x100 = ctx`. **A nil result is stored too, so the attempt repeats on the next call.**
     - If ctx is non-nil: `[ctx setParameter:0x260 to:&(int)0]` (0x1882eb10c).
   - `if ([ctx API] != 3) return NULL;` (0x1882eb11c..0x1882eb124). **ES2 contexts are rejected.**
   - `this+0x318 = new (calloc 0x870) GLESContext(ctx)` (0x1882eb140); `this+0x320 = new Renderer(ctx)`; `ctx->warmup_shaders(false)`;
     `disp+0x118 = renderer`.
4. If a renderer exists, its context's flags are set (`ctx+0xd0 = this+0xb8 | 0x20010`, `ctx+0x1e0 |= [0x1dcdfb918]`), and the renderer is returned.
   Otherwise the function returns NULL.

Two properties of this code [read]:
- An ES2-only EAGLContext gets cached in `disp+0x100` and is never replaced. That would leave the display on SW permanently.
- While no renderer exists, **every call repeats the whole Metal + EAGL attempt**. Neither `disp+0x108` nor `disp+0x100` holds a negative result.

### 1.4 The software fallback [read]
- `EAGLServer::render_update` (0x1883601dc) calls `this->renderer()` (vtable +0x1a0):
  - with a renderer, it calls `Display::render_display(renderer, update)`;
  - with NULL, it **tail-calls `Server::render_update`** (0x1884f4b58).
- `Server::render_update` calls `Server::sw_renderer()` and then `Display::render_display`. It also sets bit 0x80 of the halfword at display+0x251.
- `EAGLServer::render_surface` (0x188365724) has the same structure and falls back to `Server::render_surface` (0x1884f4bac).
- `Server::sw_renderer()` (0x1884f4c54, evidence `server_sw_renderer.txt`):
  - builds the renderer once (cached in this+0xc8): `calloc(0x4fe0)` and `CA::OGL::Context::Context()`, then the vtable 0x1d5b317c8 (= SWContext);
  - `new Renderer(swctx)`;
  - on that first creation it logs `"CoreAnimation: Software renderer! Simulating crash!\n"` (os_log type 0x10) and
    `"CoreAnimation: Failed to initialize Metal or OpenGLES contexts!"` (type 0x11, fault). There is no abort or trap after them.
  - [measured: not visible] These are static os_log strings, which are stored by reference, so the extracted log strings do not show them.
    That they were logged on the Nokia is therefore **not confirmed**.
- `sw_new_context` (0x1884409d0) builds the same SWContext for the public C API (section 1.6).

### 1.5 `CAMetalContextCreate()`: the Metal probe and the 30 s wait (evidence `camtlctx_wait_block.txt`) [read]
```
18838421c _CAMetalContextCreate:
   objc_autoreleasePoolPush
   dispatch_once(0x1dcdfa150, block 0x1d5b4c810)   ; ___CAMetalContextCreate_block_invoke 0x18853e5f8
   x0 = MTLCreateSystemDefaultDevice()             ; 0x188384240
   objc_autoreleasePoolPop; return x0
18853e5f8 ___CAMetalContextCreate_block_invoke:
   IOMainPort(bootstrap_port, &port)               ; return on error
   for (n = 0;; n++) {                             ; w21 = n
     IOServiceGetMatchingServices(port, IOServiceMatching("IOAcceleratorES" @0x1885a2536), &it)   ; return on error
     found = (IOIteratorNext(it) != 0) ...; IOObjectRelease(it)
     if (found || n > 299) return;                 ; cmp w21,#0x12b ; cset hi  (0x18853e6b4)
     usleep(100000);                               ; mov w0,#0x186a0 (0x18853e6c8)
   }
```
- With no `IOAcceleratorES` service, this means 301 lookups and 300 × 100 ms ≈ **30 s**, once per process, before the first
  `MTLCreateSystemDefaultDevice()`. The 30 s figure comes from the code; the wall time on the phone was not measured.
- After that, `MTLCreateSystemDefaultDevice()` is called again each time `renderer()` runs and `disp+0x108` is still NULL.
- Other callers of `CAMetalContextCreate` [read, xref scan]:
  - `IOMFBDisplay::get_ctx` block 0x18853bfe8;
  - `VirtualServer::renderer` 0x1883cebb8;
  - `OGL::AsynchronousDispatcher::renderer` 0x188303040;
  - `CG::AccelRenderer::acquire` 0x188507984;
  - `create_cgimage_from_iosurface` block 0x1883c1664;
  - `-[CARenderer _initWithMTLTexture:options:]`.

  All of these are **Metal-only**: none falls back to GLES.

### 1.6 Other ways a context gets made (not the backboardd display path) [read]
- **Public C API.** Exported data `_kCARenderGLESCallbacks` 0x1d5b37c68, `_kCARenderMetalCallbacks` 0x1d5b37c70 and `_kCARenderSoftwareCallbacks`
  0x1d5b37c78 each hold one function pointer: `gles_new_context` 0x188440b4c, `metal_new_context` 0x188440b98 and `sw_new_context` 0x1884409d0.
  - `_CARenderOGLNew(callbacks, a, b)` (0x188440c0c) → `_CARenderOGLNew_` (0x188440bb4) calls `callbacks->fn(a, b, flags)` and wraps the result in a Renderer.
  - `gles_new_context(info, …)` needs `*(int*)info == 3`. It then builds `GLESContext(*(void**)(info+8))`, with an EAGLContext at info+8.
- **`-[CARenderer _initWithEAGLContext:options:]`** (calls `API` and `GLESContext::GLESContext` at 0x18854961c). This is app-side offscreen
  rendering, not the render server.

### 1.7 Every environment variable and defaults key on this path [read]

| Key | Kind | Read at | Effect |
|---|---|---|---|
| `CA_ENABLE_OGL` | getenv + atoi | `EAGLServer::EAGLServer` 0x1883da84c, once per process | unset or non-zero: GLES attempt allowed (default). `0` or non-numeric: never try GLES |
| `CAEnableFramebufferCompression` | `CFPreferencesGetAppBooleanValue(…, kCFPreferencesCurrentApplication)` | `___CADeviceUseFramebufferCompression_block_invoke` 0x1884cae3c (dispatch_once 0x1dcdf8610 in `renderer()`) | Metal branch only: the bool passed to `ctx->vtable[0x98]` |
| `CA_DISABLE_WORKAROUNDS` | getenv + atoi | `GLESContext::GLESContext` 0x1884096cc | non-zero: do not force feature bits 0..1 in ctx+0x824 |
| `CA_MAX_TEXTURE_UNITS` | getenv + atoi | 0x1884096ec | lowers the GL_MAX_TEXTURE_IMAGE_UNITS value CA uses (logs "maximum %d texture units") |
| `CA_MAX_TEXTURE_SIZE` | getenv + atoi | 0x188409704 | lowers GL_MAX_TEXTURE_SIZE (logs "maximum texture %d pixels") |

- On the display side the constructor also runs `CADeviceUseVBL` (`CA_FORCE_TIMER`, MobileGestalt `ChipID`) and
  `CADeviceSupportsBrightnessTransactions` (MG `DeviceSupportsFrameSynchronousBrightness`, defaults `SynchronousBrightnessTransactions`).
  Neither influences the renderer choice.
- A dump of all CFStrings in QuartzCore (evidence: the `cfstrings.txt` scratch file) shows no defaults key with OGL/GLES/Software in its name.
- backboardd's launchd job has no `EnvironmentVariables`, in either place [read]:
  - `System/Library/LaunchDaemons/com.apple.backboardd.plist`: `{Label, POSIXSpawnType: Interactive, ProgramArguments: [/usr/libexec/backboardd]}`;
  - the r10 `System/Library/xpc/launchd.plist` entry, which has the same three keys.

---

## 2. What `GLESContext` uses

### 2.1 Objective-C EAGL API (all from QuartzCore's `objc_msgSend$` stubs; the list of callers is complete over QuartzCore `__text`) [read]

| Selector (OpenGLES impl.) | Called from | Use |
|---|---|---|
| `+alloc` / `-initWithAPI:properties:` (0x1d3f51270) | `EAGLServer::renderer` | API 3, then API 2; props = Accelerated + ClientRetainRelease |
| `-setParameter:to:` (0x1d3f52064) | `EAGLServer::renderer` | parameter 0x260 (608), value 0; OpenGLES forwards it to `gliSetInteger(priv+0x20, 608, &v)` (slot 0x1e25b0df0). The meaning of 608 is **unknown** |
| `-API` (0x1d3f51880) | `EAGLServer::renderer`, `GLESContext::GLESContext` (API > 2 enables feature bits 0xe3800 in ctx+0x824), `-[CARenderer _initWithEAGLContext:]` | must be 3 |
| `-getMacroContextPrivate` (0x1d3f5211c: `return self->_private + 0x20`) | `GLESContext::GLESContext` 0x188409690, stored at ctx+0x7f8 | the GL call table (2.2) |
| `-attachImage:toCoreSurface:invertedRender:` (0x1d3f51c60) | `GLESContext::make_buffer_current` 0x188407ac8, `attach_surface_texture` | binds an IOSurface as the storage of a GL texture (2.5) |
| `-texImageIOSurface:target:internalFormat:width:height:format:type:plane:invert:` (0x1d3f51efc) | `GLESContext::create_surface_from_iosurface` 0x188407080 (internalFormat 0x1908 GL_RGBA), `attach_surface_texture` | IOSurface-backed layer contents |

- `+setCurrentContext:` / `+currentContext` are called only by `-[CARenderer render]` and `-[CATextLayer drawInContext:]`, not by the render
  server. GLESContext never makes the context current: every GL call passes the GL context explicitly (2.2).
- The EAGLContext is kept at disp+0x100 and at GLESContext+0xa8. The OpenGLES class reference is the classref at 0x1dcdf6528 → `_OBJC_CLASS_$_EAGLContext`.

### 2.2 How QuartzCore calls OpenGL ES [read]
- QuartzCore's `__stubs` (1225 stubs) and its branch islands (1124 cross-image targets) contain **no `gl*` function**. QuartzCore links
  `OpenGLES.framework`, but it calls GL only through a function table.
- `M = [ctx getMacroContextPrivate]` = EAGLContext `_private` + 0x20 (0x1d3f52120 `add x0, x8, #0x20`), stored at GLESContext+0x7f8. Every call has the form:
  ```
  ldr x8, [ctx, #0x7f8]      ; M
  ldr x9, [x8, #OFF]         ; function pointer
  ldr x0, [x8]               ; first argument = M[0] (the GLI context)
  blr x9                     ; f(M[0], gl args...)
  ```
  Example: `GLESContext::update` 0x188405740..0x188405754 calls OFF 0x348 with `0x8ca6` (GL_FRAMEBUFFER_BINDING).
- **How each OFF was named.** Every one of OpenGLES's 457 exported `gl*` functions is a trampoline. For example `_glGetIntegerv` at 0x1d3f4d5e4:
  `mrs x8, TPIDRRO_EL0; ldr x8,[x8,#0xf0]; cbz x8,ret; mov x2,x1; mov x1,x0; ldr x3,[x8,#0x368]; ldr x0,[x8,#0x20]; br x3`.
  - The TLS pointer is `_private`, so the GL context is at `_private+0x20` and the function at `_private+OFF_ogles`.
  - Therefore `OFF_quartzcore = OFF_ogles − 0x20`. The full table of 409 slots is in evidence `gl-offsets.txt` (columns: OpenGLES offset, QuartzCore offset, names).
  - Cross-check: the constants CA passes match the names. For example glGetIntegerv(0x8872 GL_MAX_TEXTURE_IMAGE_UNITS, 0xd33 GL_MAX_TEXTURE_SIZE),
    glGetString(0x1f03 GL_EXTENSIONS), glTexParameteri(…, 0x2801/0x2800 MIN/MAG_FILTER, 0x2600 NEAREST),
    glBindFramebuffer(0x8d40), glFramebufferTexture2D(0x8d40, 0x8ce0 COLOR_ATTACHMENT0, …), glFenceSync(0x9117, 0).

### 2.3 The OpenGL ES functions QuartzCore calls (63) [read]
Sites were found by a scan of every function named `GLContext::`, `GLESContext::`, `GLESImage`, `GLImage`, `gl_*` or `GLShader`.
- The scan counts `blr`/`br xF` where `xF = [B,#OFF]` and `x0 = [B]` for the same base B. The 0x7f8 origin was confirmed for 163 sites.
- 2 slots are reached through a computed offset (function_uniform) and 1 through a register kept across a loop (glLabelObjectEXT).
- The other 76 indirect calls in those functions were checked: they are C++ virtual calls, jump tables, or `___chkstk_darwin`.

Columns: **CA off** = offset in M; **OGLES off** = offset in OpenGLES's `_private`.

| CA off | OGLES off | Function | Sites | Called from (CA::OGL::) |
|---|---|---|---|---|
| 0x30 | 0x50 | glBindTexture | 6 | GLContext::restore_state/update_state/update_texture; GLESContext::make_buffer_current |
| 0x40 | 0x60 | glBlendFunc | 1 | GLContext::load_blend_func |
| 0x58 | 0x78 | glClear | 2 | GLContext::clear_region; GLESContext::set_surface |
| 0x68 | 0x88 | glClearColor | 3 | GLContext::clear_region/init_state |
| 0x1c8 | 0x1e8 | glCopyTexSubImage2D | 1 | GLESContext::copy_destination |
| 0x1e0 | 0x200 | glDeleteTextures | 7 | GLESContext::delete_image/finalize_surface/purge |
| 0x200 | 0x220 | glDisable | 5 | GLContext::clear_region/init_state/restore_state; GLESContext::set_surface |
| 0x210 | 0x230 | glDrawArrays | 4 | GLContext::draw_elements/draw_lines/draw_points |
| 0x220 | 0x240 | glDrawElements | 1 | GLContext::draw_elements |
| 0x248 | 0x268 | glEnable | 2 | GLContext::clear_region/restore_state |
| 0x2d0 | 0x2f0 | glFinish | 3 | GLContext::finish; GLESContext::finish/finish_image |
| 0x2d8 | 0x2f8 | glFlush | 2 | GLContext::flush; GLESContext::flush_texture_cache |
| 0x318 | 0x338 | glGenTextures | 6 | GLESContext::bind_noise/create_surface/create_surface_from_iosurface/make_buffer_current/mipmapped_texture/update_texture_plane |
| 0x338 | 0x358 | glGetError | 1 | GLContext::get |
| 0x348 | 0x368 | glGetIntegerv | 6 | GLContext::init_state; GLESContext::GLESContext/update |
| 0x3b0 | 0x3d0 | glGetString | 3 | GLESContext::GLESContext |
| 0x620 | 0x640 | glPixelStorei | 7 | GLESContext::init_state/mipmapped_texture/update_image |
| 0x7e0 | 0x800 | glScissor | 3 | GLContext::clear_region/restore_state/update_state |
| 0x970 | 0x990 | glTexImage2D | 5 | GLESContext::bind_noise/create_surface/mipmapped_texture/update_image |
| 0x978 | 0x998 | glTexParameterf | 2 | GLESContext::mipmapped_texture |
| 0x988 | 0x9a8 | glTexParameteri | 37 | GLESContext (11 functions) |
| 0x9a0 | 0x9c0 | glTexSubImage2D | 1 | GLESContext::modify_subimage_impl |
| 0xa80 | 0xaa0 | glViewport | 2 | GLESContext::set_surface |
| 0xa88 | 0xaa8 | glBlendFuncSeparate(OES) | 1 | GLContext::load_blend_func |
| 0xa98 | 0xab8 | glBlendEquation(OES) | 1 | GLContext::load_blend_func |
| 0xab8 | 0xad8 | glActiveTexture | 6 | GLContext::init_state/restore_state/update_state/update_texture |
| 0xbe8 | 0xc08 | glCompressedTexImage2D | 1 | GLESContext::update_compressed_image |
| 0xeb8 | 0xed8 | glFinishObjectAPPLE | 1 | GLESContext::finish_image |
| 0x1000 | 0x1020 | glVertexAttribPointer | 12 | GLContext::draw_lines/draw_points/init_client_state/restore_state |
| 0x1008 | 0x1028 | glEnableVertexAttribArray | 8 | same |
| 0x1010 | 0x1030 | glDisableVertexAttribArray | 10 | same |
| 0x1280 | 0x12a0 | glDeleteProgram / glDeleteShader (one slot) | 4 | GLContext::create_shader/purge; gl_delete_shader |
| 0x1298 | 0x12b8 | glCreateShader | 2 | GLContext::create_shader |
| 0x12a0 | 0x12c0 | glShaderSource | 2 | GLContext::create_shader |
| 0x12a8 | 0x12c8 | glCompileShader | 2 | GLContext::create_shader |
| 0x12b0 | 0x12d0 | glCreateProgram | 1 | GLContext::create_shader |
| 0x12b8 | 0x12d8 | glAttachShader | 2 | GLContext::create_shader |
| 0x12c0 | 0x12e0 | glLinkProgram | 1 | GLContext::create_shader |
| 0x12c8 | 0x12e8 | glUseProgram | 6 | GLContext::create_shader/purge/restore_state/update_shader |
| 0x12d8 | 0x12f8 | glUniform1f | 1 | GLContext::update_shader |
| 0x12f0 | 0x1310 | glUniform4f | 1 | GLContext::update_shader |
| 0x12f8 | 0x1318 | glUniform1i | 1 | GLContext::create_shader |
| 0x1318 | 0x1338 | glUniform1fv | 1 | GLContext::function_uniform (computed, 0x1884b2220) |
| 0x1320 | 0x1340 | glUniform2fv | 1 | GLContext::function_uniform (computed, 0x1884b223c) |
| 0x1328 | 0x1348 | glUniform3fv | 1 (+1 computed) | GLContext::update_shader; function_uniform (computed, 0x1884b2244) |
| 0x1330 | 0x1350 | glUniform4fv | 8 (+1 computed) | GLContext::update_shader; function_uniform (computed, 0x1884b224c) |
| 0x1360 | 0x1380 | glUniformMatrix3fv | 1 | GLContext::update_shader |
| 0x1368 | 0x1388 | glUniformMatrix4fv | 1 | GLContext::update_shader |
| 0x1390 | 0x13b0 | glGetUniformLocation | 30 | GLContext::create_shader |
| 0x13b8 | 0x13d8 | glBindAttribLocation | 1 | GLContext::create_shader |
| 0x1508 | 0x1528 | glBindFramebuffer(OES) | 5 | GLESContext::make_buffer_current/set_surface |
| 0x1510 | 0x1530 | glDeleteFramebuffers(OES) | 1 | GLESContext::finalize_surface |
| 0x1518 | 0x1538 | glGenFramebuffers(OES) | 2 | GLESContext::make_buffer_current/set_surface |
| 0x1530 | 0x1550 | glFramebufferTexture2D(OES) | 2 | GLESContext::make_buffer_current/set_surface |
| 0x1550 | 0x1570 | glGenerateMipmap(OES) | 3 | GLESContext::bind_image_impl/bind_surface_impl/create_surface |
| 0x1860 | 0x1880 | glFenceSync(APPLE) | 1 | GLESContext::set_fence (0x9117, 0) |
| 0x1870 | 0x1890 | glDeleteSync(APPLE) | 1 | GLESContext::delete_fence |
| 0x1878 | 0x1898 | glClientWaitSync(APPLE) | 1 | GLESContext::test_fence |
| 0x1978 | 0x1998 | glLabelObjectEXT | 1 | GLESContext::attach_surface_texture (type 0x1702 GL_TEXTURE) |
| 0x1988 | 0x19a8 | glInsertEventMarkerEXT | 1 | GLContext::insert_event_marker |
| 0x1990 | 0x19b0 | glPushGroupMarkerEXT | 1 | GLContext::push_group_marker |
| 0x1998 | 0x19b8 | glPopGroupMarkerEXT | 1 | GLContext::pop_group_marker |
| 0x2008 | 0x2028 | glFramebufferParameteriAPPLE | 1 | GLESContext::set_surface (0x8d40, 0x8a79, …) |

- The scan cannot see calls whose function pointer travels through memory or through another function, so treat the list as complete **for the
  patterns checked**. [inferred]
- The 0x7f8 field is read only inside those classes (the unrestricted scan found M-based calls nowhere else).

### 2.4 Limits, extensions and shaders GLESContext needs (`GLESContext::GLESContext` 0x18840960c, evidence `gles_ctor.txt`; `update` 0x188405544) [read]
- **Strings.** `glGetString(GL_EXTENSIONS 0x1f03)` and `glGetString(0x8a1e)` are passed together to `GLContext::check_extension`, and
  `glGetString(GL_RENDERER 0x1f01)` is read too. **0x8a1e is not identified** (not a Khronos enum I can confirm).
- **Extensions.** Each one probed sets one bit in ctx+0x824:
  - GL_APPLE_fence, GL_APPLE_texture_filter_cubic, GL_APPLE_texture_ycbcr_basic_formats, GL_APPLE_texture_ycbcr_extended_formats,
    GL_APPLE_texture_xr, GL_APPLE_tile_order_rot;
  - GL_EXT_shader_framebuffer_fetch, GL_EXT_texture_filter_anisotropic, GL_EXT_texture_lod_bias;
  - GL_OES_standard_derivatives, GL_OES_texture_half_float(_linear), GL_OES_texture_float(_linear);
  - GL_IMG_texture_compression_pvrtc, GL_KHR_texture_compression_astc_ldr.

  None is mandatory in the constructor.
- **Integers.**
  - GL_MAX_TEXTURE_IMAGE_UNITS → ctx+0x808;
  - GL_MAX_TEXTURE_SIZE → ctx+0x80c;
  - GL_MAX_VIEWPORT_DIMS (0xd3a) → ctx+0x818;
  - GL_SUBPIXEL_BITS (0xd50) → ctx+0x2f0;
  - the result is also clamped to `IOSurfaceGetPropertyMaximum(kIOSurfaceWidth/Height/BytesPerRow)`.
- **Hard requirement.** In `GLESContext::update()`, if `ctx+0x808 <= 2` it logs `"CoreAnimation: unsupported graphics hardware"` +
  `"; need three or more texture units"` and returns false (0x18840558c..0x1884055b0). **The GL must report ≥ 3 texture image units.**
- **Shaders** are generated at run time in **GLSL ES 1.00 style**:
  - `attribute highp vec4 vertex_position;`, `varying lowp vec4 color;`, `texture2D(...)` (cstrings 0x188593be0.., 0x188594b90);
  - `#extension GL_OES_standard_derivatives : require` and `#extension GL_EXT_shader_framebuffer_fetch : require` (0x188595044, 0x188595077)
    are emitted only when the matching feature bit is set [inferred from the strings' presence];
  - the GLES preamble is `"#define NOISE_SIZE 32\n"` (`GLESContext::shader_preamble` returns ctx+0x828, built at 0x188409d18).

  The GLES driver therefore needs a GLSL ES 1.00 compiler, even though the EAGL context must be API 3.

### 2.5 Where GLESContext draws the display (evidence `gles_make_buffer_current.txt`) [read]
- `Display::render_display(Renderer&, Update*)` calls `ctx->vtable[0x358](surface)`, and calls it again with NULL at the end
  (0x1882e1cb4 and 0x1882e1d5c; `Display::render_surface` 0x18835706c/0x188357100).
  - Slot 0x358 is `make_buffer_current(WindowServer::Surface*)` in all three vtables: GLES 0x188407980, SW 0x188445294, Null 0x188440b28.
- `GLESContext::make_buffer_current(s)`:
  1. `ios = s->vtable[0x98]()`. In `CA::WindowServer::IOSurface`'s vtable (0x1d5b2cbf8) slot 0x98 is `IOSurface::iosurface()` 0x1882e0ce4.
     Non-IOSurface surfaces (`MemorySurface`) return NULL, and then make_buffer_current returns false.
  2. On the first use of that surface it builds a 0x70-byte `OGL::Surface` (target 0xde1 GL_TEXTURE_2D), cached in s+0x28 with release hook
     `GLESContext::release_display_surface`:
     ```
     glGenTextures(1,&tex); glBindTexture(GL_TEXTURE_2D, tex)
     glTexParameteri(MIN/MAG_FILTER = NEAREST, WRAP_S/T = CLAMP_TO_EDGE 0x812f)
     [eaglctx attachImage:GL_TEXTURE_2D toCoreSurface:ios invertedRender:NO]     ; 0x188407ac8, return value not checked
     glGenFramebuffers(1,&fbo); glBindFramebuffer(GL_FRAMEBUFFER, fbo)
     glFramebufferTexture2D(GL_FRAMEBUFFER, GL_COLOR_ATTACHMENT0, GL_TEXTURE_2D, tex, 0)
     glBindFramebuffer(GL_FRAMEBUFFER, 0)
     ```
  3. `Context::push_surface()` makes it the destination.
- So the destination is **the same `WindowServer::IOSurface` buffers that IOMFBServer swaps to the panel**, which today are our DrgSurface/DrgFramebuffer
  ones. `SWContext::make_buffer_current` reaches the same surfaces through `s->vtable[0x80]` (= `IOSurface::lock`, slot 0x80 in 0x1d5b2cbf8).
  **The present/swap path does not change** between SW and GLES. [read for the calls; the "same buffers" statement is inferred from the shared caller]
- Offscreen surfaces (`create_surface`) are glTexImage2D textures + FBOs (`set_surface`). Client IOSurfaces (app backing stores, video) go
  through `texImageIOSurface:…` (`create_surface_from_iosurface`, `attach_surface_texture`).
- **CAEAGLLayer and renderbuffers are not used** by the server path. `renderbufferStorage:fromDrawable:` is not called from QuartzCore's `__text`.

### 2.6 What EAGL needs underneath (pointer for the GLEngine/plug-in topic; evidence `opengles_eagl_init.txt`) [read]
- The call chain:
  - `-[EAGLContext initWithAPI:properties:]` → `-commonInitWithAPI:properties:` → `-[EAGLSharegroup initWithAPI:sharedWithCompute:]` (0x1d3f521b8);
  - that requires API 1..3 (`sub x22,x2,#1; cmp x22,#3; b.hs fail`), then calls `_eagl_init` (0x1d3f52444), then `-loadGLIPlugin:sharedWithCompute:`;
  - `commonInit…` then calls `gliCreateContextWithShared` (table slot 0x1e25b0dd0).
- `_eagl_init`:
  - success is cached in byte 0x1e25b0e44, so **a failure is retried on every call**;
  - `dlopen("<OpenGLES.framework>/GLEngine.bundle/GLEngine", 5)`, then `dlsym("gliInitializeLibrary")`;
  - `IOServiceGetMatchingService(kIOMainPortDefault, IOServiceMatching("IOAcceleratorES"))`, falling back to `"IOAcceleratorESLegacy"`;
  - `gliInitializeLibrary(&service, &out, 1, 0, flags)`. With no service it is called as `(NULL, NULL, 0, 0, flags)`. Env `GL_BORON`='1' adds 0x20000000 to flags;
  - then `dlsym`s 18 `gli*` names (table `_eagl_gli_names` 0x1d3f53350): gliChoosePixelFormat, gliDestroyPixelFormat, gliQueryRendererInfo,
    gliDestroyRendererInfo, gliCreateContext, gliCreateContextWithShared, gliDestroyContext, gliAttachDrawable, gliAttachDrawableWithOptions,
    gliSetInteger, gliGetInteger, gliGetAttribute, gliSetAttribute, gliCopyAttributes, gliGetMemoryAnnotationList, gliGetVersion,
    gliBindViewES, gliPresentViewES;
  - `gliGetVersion()` must return non-zero, then `gliChoosePixelFormat(&pf @0x1e25b0e38, attribs @0x1d3f53328 = {4,8,0x20,0xc,0x18,0xd,8,7,0,0})`
    must return 0 and a non-NULL pf.
- `-[EAGLSharegroup initWithAPI:]` then walks the pf list. A renderer is accepted for API n only if `(flags@+0xc & 0x100)` and
  `(mask[n−1] & ~flags) == 0`, where mask = {0, 0, 0x20000} (0x1d3f5331c). **An ES3 context therefore needs a renderer entry with bit 0x20000.**
  What these bits mean in GLEngine is for the GLEngine/plug-in research.

---

## 3. Why the Nokia renders with SWContext today, and what would switch it to GLES

### 3.1 What the phone shows [measured]
- Our kernel traces backboardd's and SpringBoard's IOKit matching calls (`drg_iolog`, `/root/drgxnu/tree-0904/iokit/Kernel/IOUserClient.cpp:2615`,
  at most **400 lines per boot**). It logs `"matching … N found"` for `IOServiceGetMatchingServices` (line 2690) and `"matching1 … class|none"`
  for `IOServiceGetMatchingService` (line 2781).
- Identical on boots 16, 17 and 18, all from **backboardd**:

| Lookup | Count | Lines in boot18 strings |
|---|---|---|
| `IOServiceGetMatchingServices(IOAcceleratorES)` → 0 found | 302 | 2176..51825 (all of them come first) |
| `IOServiceGetMatchingService(IOAcceleratorES)` → none | 21 | 55283..78440 |
| `IOServiceGetMatchingService(IOAcceleratorESLegacy)` → none | 20 | 55286..78437 |
| `IOServiceGetMatchingService(AGXAccelerator)` → none | 2 | 68197, 68325 (QuartzCore `init_alignment` / `IOMFBDisplay::hint_agx_timing` look up this class) |

- Reading [inferred]:
  - **302 = the 301-lookup wait loop of 1.5, plus 1.** The extra one is unattributed; Metal.framework also contains the string `IOAcceleratorES` (0x181b773ad).
  - Then come **pairs IOAcceleratorES + IOAcceleratorESLegacy**, which is `_eagl_init` failing and being retried. Two attempts per `renderer()` call
    (API 3, then API 2) means about 10 `renderer()` calls before the 400-line cap. The real number of retries after the cap is **unknown**.
  - With both failing, `renderer()` returns NULL and SWContext draws. That matches what the phone shows (CPU drawing).
- Also [measured, BOOTLOG.md:52]: AegirPoster crashed for lack of a Metal device ("no Metal device"). This is independent evidence that
  `MTLCreateSystemDefaultDevice` returns nil on this phone.

### 3.2 The conditions for `GLESContext`, with today's state

| # | Condition (code) | Today on the Nokia |
|---|---|---|
| A | `CAMetalContextCreate()` returns nil, or Metal yields no renderer (1.3 step 2) | **true** (no Metal device) |
| B | `CA_ENABLE_OGL` unset or non-zero in backboardd's environment | **true** (no variable set, so on by default) |
| C | `[[EAGLContext alloc] initWithAPI:3 properties:…]` returns non-nil | **false**: `_eagl_init` finds no IOAcceleratorES(Legacy) service and fails |
| D | `-[ctx API] == 3` | follows from C |
| E | `GLESContext::update()`: GL_MAX_TEXTURE_IMAGE_UNITS ≥ 3, else rendering fails with "unsupported graphics hardware" | n/a yet |

- **Without any change to QuartzCore or launchd**, GLES is chosen as soon as C holds while A still holds. **No env var or defaults key is needed,
  and none can force GLES.** `CA_ENABLE_OGL=1` changes nothing because it is already the default.
- Ways to make C true:
  1. **Through Apple's own EAGL → GLEngine path** (plan 3A).
     - Give OpenGLES what `_eagl_init` and `EAGLSharegroup` check: a matching IOKit service and a GLEngine/renderer plug-in that gets through
       `gliInitializeLibrary`, `gliGetVersion` and `gliChoosePixelFormat`, offers an ES3-capable renderer (flag bits 0x100 | 0x20000), and
       backs `gliCreateContextWithShared`.
     - Then OpenGLES's own `getMacroContextPrivate` table and `attachImage`/`texImageIOSurface` come from GLEngine.
     - Needs the GLEngine plug-in ABI (another G0 topic).
  2. **Our own EAGL objects in backboardd** (plan 3B).
     - QuartzCore only needs `initWithAPI:properties:`, `setParameter:to:`, `API`, `getMacroContextPrivate`,
       `attachImage:toCoreSurface:invertedRender:`, `texImageIOSurface:…`, plus retain/release.
     - The table behind `getMacroContextPrivate` has to hold the GL context at +0 and the 63 functions of 2.3 at their offsets.
       The other slots are never read by QuartzCore [read, within the scan limits].
     - Getting this into backboardd without editing Apple binaries means injecting a dylib, for example `DYLD_INSERT_LIBRARIES` through the
       launchd plist's `EnvironmentVariables`, plus Objective-C method replacement on `EAGLContext`.
     - **Unknown whether dyld honours `DYLD_INSERT_LIBRARIES` under our kernel.** dyld asks the MAC policy named "AMFI" for its policy. Our
       stand-in registers only "Sandbox" and "DRG AMFI" (`bsd/kern/drg_amfi.c:355,363`), and only "Sandbox" has a `mpo_policy_syscall`
       (line 350). What dyld does when that query fails was not checked.
- **Pitfalls found in the code** [read]:
  - An ES2-only stack gets its ES2 context cached at disp+0x100. The display then stays on SW for the life of backboardd (1.3).
  - Registering any `IOAcceleratorES` service in the kernel ends the 30 s wait. But Metal (which has the same string) and OpenGLES would then
    probe it. Metal must still fail cleanly (condition A), or `renderer()` takes the Metal branch.
    - If the Metal branch then crashes: after `new_metal_context` the code calls `ctx->vtable[0x98]` without a NULL check (0x1882eb020..0x1882eb02c).
    - How Metal decides a service is usable is **unknown** (not researched here).

### 3.3 Side findings that matter for today's software path [read; effects inferred]
1. **About 30 s of extra delay before backboardd's first renderer** on every boot. It comes from the IOAcceleratorES wait in
   `___CAMetalContextCreate_block_invoke`: 302 lookups measured, 100 ms each per the code. Wall time not measured.
2. **On every render update**, until a renderer exists, `EAGLServer::renderer()` runs `MTLCreateSystemDefaultDevice()` and, with `CA_ENABLE_OGL` on,
   one dictionary, two `EAGLContext` inits, and two `_eagl_init` attempts (each `dlopen`s GLEngine and does two IOKit lookups).
   - This is CPU time spent beside the SW renderer. Its size is **not measured**.
   - `CA_ENABLE_OGL=0` in backboardd's launchd `EnvironmentVariables` would remove the EAGL part. It is a root-image change, needs no CI,
     and can be undone. But it also blocks the GLES path, so it must be removed again for G5.
   - No equivalent switch skips the Metal probe.

---

## 4. Open questions (not determined)
- The meaning of `setParameter:608` (gliSetInteger 0x260), of `glGetString(0x8a1e)`, of the display flag bits at disp+0x240 (0x1c00) and disp+0x9f2,
  and of the renderer flag bits 0x100 / 0x20000 in EAGL's pixel-format walk.
- Whether `MTLCreateSystemDefaultDevice` would try to open an `IOAcceleratorES` service we might add, and what it needs to fail cleanly.
- The wall-clock length of the IOAcceleratorES wait on the phone, and how often `renderer()` actually runs per second in SW mode. Both are capped
  or absent in the logs we have.
- Whether dyld accepts `DYLD_INSERT_LIBRARIES` in backboardd under our AMFI stand-in.
- Whether the two SW-fallback fault messages are actually logged on the phone. They are not visible in the string extraction, because os_log stores static strings by reference.

## 5. What this means for the plan [inferred]
- **G5/3B is small on the QuartzCore side**: 7 EAGL selectors and 63 GL entry points, with one destination model (IOSurface → texture → FBO).
  Our own EAGL plus an ES3-capable GL that can import IOSurfaces as textures is enough for backboardd. CAEAGLLayer, renderbuffers and present
  calls are not needed for the home screen.
- **The GL driver (2A or 2B) must offer:**
  - an API-3 context;
  - GLSL ES 1.00 compilation;
  - ≥ 3 texture units;
  - FBOs with texture attachments;
  - fences (`glFenceSync`/`glClientWaitSync`, used when the `GL_APPLE_fence` bits are set);
  - IOSurface-as-texture import, which is how the display buffer and client buffers reach the GPU. This maps onto the Layer 1 requirement
    "import/export of IOSurfaces" in GPU-PLAN.md.

## 6. Evidence files (`drg/gpu-research/ca-selection-evidence/`)

| File | Contents |
|---|---|
| `eaglserver_ctor.txt` | `EAGLServer::EAGLServer` (CA_ENABLE_OGL) |
| `eaglserver_renderer.txt` | `EAGLServer::renderer` (selection) |
| `eagl_render_update_surface.txt` | EAGLServer::render_update/render_surface, Server::render_update, AppleDisplay::new_server |
| `server_sw_renderer.txt` | `Server::sw_renderer` |
| `camtlctx_wait_block.txt` | the IOAcceleratorES wait block and `_CAMetalContextCreate` |
| `gles_ctor.txt`, `gles_update.txt`, `gles_make_buffer_current.txt` | GLESContext |
| `opengles_eagl_init.txt` | OpenGLES `_eagl_init` and `-[EAGLSharegroup initWithAPI:sharedWithCompute:]` |
| `gl-offsets.txt` | all 409 OpenGLES dispatch slots: OpenGLES offset, QuartzCore offset, names |
| `glscan2.out`, `gl-table.txt` | the GL call-site scan |

Pointer values printed as `[->0x201…]` in these files carry dyld slide-info bits in their top bits; the target is the low 36 bits.
A few `ldr` annotations name an unrelated symbol for non-adrp bases, so trust only adrp-based resolutions.

## 7. Method (reproducible, WSL `/root/gpures/ca-selection/`)
1. QuartzCore and OpenGLES `__text` were cut from the cache with `dsc.read()` and disassembled with `llvm-objdump`.
   - Offsets were turned back into cache addresses. ADRP targets were recomputed from the real PC.
   - Branch islands in the stub sub-caches (`adrp x16; add/ldr x16; br x16`) and `__stubs`/GOT entries (low 36 bits of the slid value) were
     followed to their targets.
2. Names come from:
   - the cache's local symbols (`/root/drgtools/dsc-syms.txt`);
   - the export tries of all images (`exports-all.txt`, 1,723,178 exports);
   - QuartzCore's `__cstring`, `__oslogstring` and `__cfstring`.
3. Xrefs: ADRP+ADD/LDR/LDRB/STRB to a target, and direct `b`/`bl`.
4. GL dispatch:
   - OpenGLES's 457 `gl*` exports were parsed for their `[TLS_private, #off]` loads, giving the slot names.
   - QuartzCore's `[M, #off]` + `x0 = [M]` call pattern was scanned and the offset mapping applied (QuartzCore offset = OpenGLES offset − 0x20).
     This is backed by `getMacroContextPrivate` returning `_private + 0x20`.
5. Phone logs: the boot 16/17/18 tracev3 string extractions in `/root/drgtools/boot1*-logstrings.txt`, attributed to the process named two
   lines before each `matching` entry.
