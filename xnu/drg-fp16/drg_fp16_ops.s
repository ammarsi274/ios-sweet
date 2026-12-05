/*
 * DRG (Nokia 6.1 Plus, Kryo 260 = ARMv8.0): double-precision core of the
 * FEAT_FP16 emulation. See drg_fp16_emul.c for the decoder and the caller. (Not named
 * drg_fp16_emul.s: xnu names objects by basename, drg_fp16_emul.o is the C file's.)
 * ARMv8.0 instructions only (FCVT between half and double is ARMv8.0).
 *
 * uint64_t drg_fp16_op(uint32_t op, uint64_t a, uint64_t b, uint64_t c,
 *                      uint64_t fpcr, uint32_t *fpsr)
 *
 * w0 op (DRG_FP16 OP_* order in drg_fp16_emul.c), x1/x2/x3 operands: half bit
 * patterns, except for the integer conversions (FCVT*: x2 = 1 for a 64-bit
 * result, x3 = fbits; SCVTF/UCVTF: x1 = integer, x2 = 1 for 64-bit, x3 =
 * fbits; 35..39 FRECPS FRSQRTS FRECPE FRSQRTE FRECPX). x4 = the user's FPCR: its rounding mode and DN apply (AHP, FZ, FZ16 cleared).
 * Returns the half result (zero-extended), the integer, or NZCV in bits
 * 31:28 for FCMP/FCMPE. *fpsr receives the FPSR after the operation (the
 * caller ORs the cumulative flags into the user's FPSR). The caller runs
 * with interrupts disabled: v0-v3 are clobbered.
 */

#if !defined(DRG_FP16_TEST)
#include <pexpert/arm64/board_config.h>
#endif

#if defined(DRG) || defined(DRG_FP16_TEST)

/* one directive per line: ';' starts a comment in the Mach-O arm64 assembler */
#if defined(DRG_FP16_TEST)
	.text
	.align 2
	.globl drg_fp16_op
drg_fp16_op:
#else
#include <arm64/asm.h>
	.text
	.align 2
	.globl EXT(drg_fp16_op)
LEXT(drg_fp16_op)
#endif
	mrs		x9, FPCR			// kernel FPCR, restored at the end
	mov		x10, #((1 << 26) | (1 << 24) | (1 << 19))	// AHP, FZ, FZ16 off (FZ16: done in C)
	bic		x10, x4, x10
	msr		FPCR, x10
	msr		FPSR, xzr
	cmp		w0, #33				// SCVTF/UCVTF (33, 34): x1 is an integer
	b.eq	Lfp16_from_int
	cmp		w0, #34
	b.eq	Lfp16_from_int
	fmov	s0, w1				// operands: half -> double (exact)
	fcvt	d0, h0
	fmov	s1, w2
	fcvt	d1, h1
	fmov	s2, w3
	fcvt	d2, h2
	cmp		w0, #40
	b.hs	Lfp16_bad
	adr		x11, Lfp16_table
	add		x11, x11, w0, uxtw #2
	br		x11
Lfp16_table:
	b		Lfp16_fmul			// 0
	b		Lfp16_fdiv
	b		Lfp16_fadd
	b		Lfp16_fsub
	b		Lfp16_fmax
	b		Lfp16_fmin			// 5
	b		Lfp16_fmaxnm
	b		Lfp16_fminnm
	b		Lfp16_fnmul
	b		Lfp16_fmadd
	b		Lfp16_fmsub			// 10
	b		Lfp16_fnmadd
	b		Lfp16_fnmsub
	b		Lfp16_fsqrt
	b		Lfp16_frintn
	b		Lfp16_frintp			// 15
	b		Lfp16_frintm
	b		Lfp16_frintz
	b		Lfp16_frinta
	b		Lfp16_frintx
	b		Lfp16_frinti			// 20
	b		Lfp16_fcmp
	b		Lfp16_fcmpe
	b		Lfp16_fcvtns
	b		Lfp16_fcvtnu
	b		Lfp16_fcvtps			// 25
	b		Lfp16_fcvtpu
	b		Lfp16_fcvtms
	b		Lfp16_fcvtmu
	b		Lfp16_fcvtzs
	b		Lfp16_fcvtzu			// 30
	b		Lfp16_fcvtas
	b		Lfp16_fcvtau
	b		Lfp16_bad			// 33, 34: handled above
	b		Lfp16_bad
	b		Lfp16_frecps			// 35
	b		Lfp16_frsqrts
	b		Lfp16_frecpe
	b		Lfp16_frsqrte
	b		Lfp16_frecpx

Lfp16_fmul:	fmul	d0, d0, d1
	b		Lfp16_half
Lfp16_fdiv:	fdiv	d0, d0, d1
	b		Lfp16_half
Lfp16_fadd:	fadd	d0, d0, d1
	b		Lfp16_half
Lfp16_fsub:	fsub	d0, d0, d1
	b		Lfp16_half
Lfp16_fmax:	fmax	d0, d0, d1
	b		Lfp16_half
Lfp16_fmin:	fmin	d0, d0, d1
	b		Lfp16_half
Lfp16_fmaxnm:	fmaxnm	d0, d0, d1
	b		Lfp16_half
Lfp16_fminnm:	fminnm	d0, d0, d1
	b		Lfp16_half
Lfp16_fnmul:	fnmul	d0, d0, d1
	b		Lfp16_half
Lfp16_fmadd:	fmadd	d0, d0, d1, d2
	b		Lfp16_half
Lfp16_fmsub:	fmsub	d0, d0, d1, d2
	b		Lfp16_half
Lfp16_fnmadd:	fnmadd	d0, d0, d1, d2
	b		Lfp16_half
Lfp16_fnmsub:	fnmsub	d0, d0, d1, d2
	b		Lfp16_half
Lfp16_fsqrt:	fsqrt	d0, d0
	b		Lfp16_half
Lfp16_frintn:	frintn	d0, d0
	b		Lfp16_half
Lfp16_frintp:	frintp	d0, d0
	b		Lfp16_half
Lfp16_frintm:	frintm	d0, d0
	b		Lfp16_half
Lfp16_frintz:	frintz	d0, d0
	b		Lfp16_half
Lfp16_frinta:	frinta	d0, d0
	b		Lfp16_half
Lfp16_frintx:	frintx	d0, d0
	b		Lfp16_half
Lfp16_frinti:	frinti	d0, d0
	b		Lfp16_half

/* FRECPS: 2 - a*b, FRSQRTS: (3 - a*b) / 2, fused (the caller handles NaN and inf*0) */
Lfp16_frecps:	fmov	d3, #2.0
	fmsub	d0, d0, d1, d3
	b		Lfp16_half
Lfp16_frsqrts:	fmov	d3, #3.0
	fmsub	d0, d0, d1, d3
	fmov	d3, #0.5
	fmul	d0, d0, d3
	b		Lfp16_half
/* estimates in single precision (same 8-bit estimate as the half form) */
Lfp16_frecpe:	fcvt	s0, d0
	frecpe	s0, s0
	fcvt	d0, s0
	b		Lfp16_half
Lfp16_frsqrte:	fcvt	s0, d0
	frsqrte	s0, s0
	fcvt	d0, s0
	b		Lfp16_half
Lfp16_frecpx:	fcvt	s0, d0
	frecpx	s0, s0
	fcvt	d0, s0
	b		Lfp16_half

Lfp16_fcmp:	fcmp	d0, d1
	mrs		x0, NZCV
	b		Lfp16_done
Lfp16_fcmpe:	fcmpe	d0, d1
	mrs		x0, NZCV
	b		Lfp16_done

/* to integer: scale by 2^fbits (exact), then convert; x2 = 1: 64-bit. No calls: leaf. */
.macro FP16_TO_INT name, insn
\name:
	cbz		x3, 2f				// d0 *= 2^fbits (exact)
	mov		x12, #1023
	add		x12, x12, x3
	lsl		x12, x12, #52
	fmov	d3, x12
	fmul	d0, d0, d3
2:	cbnz	x2, 1f
	\insn	w0, d0
	b		Lfp16_done
1:	\insn	x0, d0
	b		Lfp16_done
.endm
	FP16_TO_INT Lfp16_fcvtns, fcvtns
	FP16_TO_INT Lfp16_fcvtnu, fcvtnu
	FP16_TO_INT Lfp16_fcvtps, fcvtps
	FP16_TO_INT Lfp16_fcvtpu, fcvtpu
	FP16_TO_INT Lfp16_fcvtms, fcvtms
	FP16_TO_INT Lfp16_fcvtmu, fcvtmu
	FP16_TO_INT Lfp16_fcvtzs, fcvtzs
	FP16_TO_INT Lfp16_fcvtzu, fcvtzu
	FP16_TO_INT Lfp16_fcvtas, fcvtas
	FP16_TO_INT Lfp16_fcvtau, fcvtau

/* from integer: x1 = integer, x2 = 1 for 64-bit, x3 = fbits */
Lfp16_from_int:
	cmp		w0, #34
	b.hi	Lfp16_bad
	b.eq	Lfp16_ucvtf
	cbnz	x2, 1f
	scvtf	d0, w1
	b		Lfp16_from_int_scale
1:	scvtf	d0, x1
	b		Lfp16_from_int_scale
Lfp16_ucvtf:
	cbnz	x2, 1f
	ucvtf	d0, w1
	b		Lfp16_from_int_scale
1:	ucvtf	d0, x1
Lfp16_from_int_scale:
	cbz		x3, Lfp16_half
	mov		x12, #1023			// d0 *= 2^-fbits
	sub		x12, x12, x3
	lsl		x12, x12, #52
	fmov	d3, x12
	fmul	d0, d0, d3
	b		Lfp16_half

Lfp16_half:
	tbz		x4, #19, 1f			// FPCR.FZ16: flush if |unrounded| < 2^-14
	fabs	d1, d0
	mov		x12, #((1023 - 14) << 52)
	fmov	d2, x12
	fcmp	d1, d2
	b.ge	1f				// normal half range (or larger)
	b.vs	1f				// NaN
	fmov	x0, d0
	lsr		x0, x0, #48
	and		x0, x0, #0x8000			// signed zero
	fcmp	d1, #0.0
	b.eq	Lfp16_done			// exact zero: no flag
	mrs		x11, FPSR			// flushed: UFC, and no IXC
	bic		x11, x11, #0x10
	orr		x11, x11, #0x08
	msr		FPSR, x11
	b		Lfp16_done
1:	fcvt	h0, d0				// double -> half, user rounding mode
	fmov	w0, s0
	and		w0, w0, #0xffff
	b		Lfp16_done
Lfp16_bad:
	mov		x0, #0
Lfp16_done:
	mrs		x11, FPSR
	str		w11, [x5]
	msr		FPCR, x9
	ret

#endif /* DRG || DRG_FP16_TEST */
