; Darwin-on-DRG: a hand-written check of air.fast_sincos (fdk-air-integrate.py step 8) and of the
; private (scratch) memory its cosine goes through. Nothing in it comes out of Apple's libraries.
; The call shape is the one iOS 27's compiler emits in MercuryPosterExtension's celosia::vertexShader:
;   %c = alloca float ; %s = call fast float @air.fast_sincos.f32(float %x, ptr %c) ; load %c
; In Metal:
;
;     kernel void sincos_store(device int *out [[buffer(0)]],
;                              uint tid [[thread_index_in_threadgroup]])
;     {
;         float c, s = sincos(float(tid) * 0.5f, c);
;         out[2 * tid] = int(s * 10000.0f);
;         out[2 * tid + 1] = int(c * 10000.0f);
;     }
;
; The first six words must come back near 0, 10000, 4794, 8775, 8414, 5403
; (0x0 0x2710 0x12ba 0x2247 0x20de 0x151b), give or take the GPU's fast sin/cos in the last unit.
; Sine and cosine swapped reads 10000, 0, 8775, ...; a cosine that never reached memory reads a5a5a5a5.

target datalayout = "e-p:64:64:64-i1:8:8-i8:8:8-i16:16:16-i32:32:32-i64:64:64-f32:32:32-f64:64:64-v16:16:16-v24:32:32-v32:32:32-v48:64:64-v64:64:64-v96:128:128-v128:128:128-v192:256:256-v256:256:256-v512:512:512-v1024:1024:1024-n8:16:32"
target triple = "air64-apple-ios16.5.0"

define void @sincos_store(ptr addrspace(1) %0, i32 %1) local_unnamed_addr {
  %c = alloca float, align 4
  %f = uitofp i32 %1 to float
  %x = fmul fast float %f, 5.000000e-01
  %s = call fast float @air.fast_sincos.f32(float %x, ptr %c)
  %cv = load float, ptr %c, align 4
  %s1 = fmul fast float %s, 1.000000e+04
  %c1 = fmul fast float %cv, 1.000000e+04
  %si = fptosi float %s1 to i32
  %ci = fptosi float %c1 to i32
  %t2 = shl i32 %1, 1
  %i0 = zext i32 %t2 to i64
  %p0 = getelementptr inbounds i32, ptr addrspace(1) %0, i64 %i0
  store i32 %si, ptr addrspace(1) %p0, align 4
  %p1 = getelementptr inbounds i32, ptr addrspace(1) %p0, i64 1
  store i32 %ci, ptr addrspace(1) %p1, align 4
  ret void
}

declare float @air.fast_sincos.f32(float, ptr)

!air.kernel = !{!14}
!air.version = !{!9}
!air.language_version = !{!10}

!9 = !{i32 2, i32 5, i32 0}
!10 = !{!"Metal", i32 3, i32 0, i32 0}
!14 = !{ptr @sincos_store, !15, !16}
!15 = !{}
!16 = !{!17, !18}
!17 = !{i32 0, !"air.buffer", !"air.location_index", i32 0, i32 1, !"air.read_write", !"air.address_space", i32 1, !"air.arg_type_size", i32 4, !"air.arg_type_align_size", i32 4, !"air.arg_type_name", !"int", !"air.arg_name", !"out"}
!18 = !{i32 1, !"air.thread_index_in_threadgroup", !"air.arg_type_name", !"uint", !"air.arg_name", !"tid"}
