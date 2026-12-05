/*
 * DRG (Nokia 6.1 Plus): emulate FEAT_FP16 (ARMv8.2) scalar half-precision
 * instructions for 64-bit user code.
 *
 * The Kryo 260 cores of the SDM636 are ARMv8.0 (ID_AA64PFR0.FP = 0: no
 * half-precision arithmetic). iOS 27 userland uses scalar FP16 (CoreAutoLayout,
 * SystemStatusUI, libBNNS, libswiftCore ...); each such instruction raises an
 * "unknown reason" synchronous exception. handle_uncategorized() in sleh.c
 * hands user-mode ones to drg_emulate_user_fp16(), which decodes the
 * instruction, computes it and steps over it. Anything not recognised stays
 * SIGILL.
 *
 * Arithmetic: the half operands are widened to double (FCVT Dd, Hn is ARMv8.0
 * and exact), the operation runs in double precision on the CPU under the
 * user's rounding mode and DN (drg_fp16_emul.s) and the result is narrowed back
 * with FCVT Hd, Dn (ARMv8.0). For add, sub, mul, div and sqrt this is correctly
 * rounded (53 >= 2 * 11 + 2); min/max/compare/round-to-integral are exact.
 * FPCR.FZ16: denormal half inputs become signed zeros (C), a result whose
 * unrounded value is below 2^-14 becomes a signed zero with UFC only (assembly);
 * the double operation runs with FZ = 0 and AHP = 0, which FP16 arithmetic
 * ignores. NaN operands follow the Arm rules on the half values (C). Exception
 * flags of the double operation and the narrowing are ORed into the user's FPSR.
 *
 * Encodings (Arm Architecture Reference Manual, A64 scalar floating point,
 * ftype = 11 = half precision):
 *   1 source     0001 1110 111 0 opcode(6) 10000 Rn Rd   mask 0xffe07c00 == 0x1ee04000
 *   2 source     0001 1110 111 Rm opcode(4) 10 Rn Rd      mask 0xffe00c00 == 0x1ee00800
 *   3 source     0001 1111 11 o1 Rm o0 Ra Rn Rd           mask 0xffc00000 == 0x1fc00000
 *   compare      0001 1110 111 Rm 00 1000 Rn opc2(5)      mask 0xffe0fc07 == 0x1ee02000
 *   cond compare 0001 1110 111 Rm cond 01 Rn op nzcv      mask 0xffe00c00 == 0x1ee00400
 *   cond select  0001 1110 111 Rm cond 11 Rn Rd           mask 0xffe00c00 == 0x1ee00c00
 *   immediate    0001 1110 111 imm8 100 00000 Rd          mask 0xffe01fe0 == 0x1ee01000
 *   int <-> fp   sf 001 1110 111 rmode opc 000000 Rn Rd   mask 0x7fe0fc00 == 0x1ee00000
 *   fixed point  sf 001 1110 110 rmode opc scale Rn Rd    mask 0x7fe00000 == 0x1ec00000
 * FCVT between half and single/double (1 source opcode 0001xx) is ARMv8.0 and
 * never traps, so it is not handled here.
 *
 * AdvSIMD FP16 (vector .4H/.8H and the scalar H forms in the SIMD space): three
 * same, two-register misc, by element (FMLA/FMLS/FMUL/FMULX), FMOV immediate,
 * scalar pairwise and across lanes; each lane uses the scalar routines.
 *
 * Built with DRG_FP16_TEST, only the core (drg_fp16_core) is compiled, for the
 * offline test (tools/test-drg-fp16: the same instruction on Unicorn's
 * Cortex-A53 through this code versus on a CPU model with FP16).
 */

#if !defined(DRG_FP16_TEST)
#include <pexpert/arm64/board_config.h>  /* defines DRG for the Nokia build */
#endif

#if defined(DRG) || defined(DRG_FP16_TEST)

#include <stdbool.h>
#include <stdint.h>

/* Register file the core works on (copied from / to the saved user state). */
struct drg_fp16_ctx {
	uint64_t x[32];         /* x[31] = XZR in data processing (reads 0, writes dropped) */
	uint64_t v[32][2];      /* q0..q31, low and high 64 bits */
	uint32_t nzcv;          /* PSTATE.NZCV in bits 31:28 */
	uint32_t fpcr;
	uint32_t fpsr;
	uint32_t pad;
};

/* Assembly helpers (drg_fp16_emul.s); ARMv8.0 instructions only. a/b/c are
 * the half operands as bit patterns (or an integer for the conversions); the
 * user's FPCR is used during the operation, *fpsr receives the new FPSR flags. */
uint64_t drg_fp16_op(uint32_t op, uint64_t a, uint64_t b, uint64_t c, uint64_t fpcr, uint32_t *fpsr);

enum {
	/* 2 source, in opcode order */
	OP_FMUL, OP_FDIV, OP_FADD, OP_FSUB, OP_FMAX, OP_FMIN, OP_FMAXNM, OP_FMINNM, OP_FNMUL,
	/* 3 source */
	OP_FMADD, OP_FMSUB, OP_FNMADD, OP_FNMSUB,
	/* 1 source arithmetic */
	OP_FSQRT, OP_FRINTN, OP_FRINTP, OP_FRINTM, OP_FRINTZ, OP_FRINTA, OP_FRINTX, OP_FRINTI,
	/* compare: returns NZCV in bits 31:28 */
	OP_FCMP, OP_FCMPE,
	/* conversions to integer: result is the 64-bit integer; b = 1 for 64-bit, c = fbits */
	OP_FCVTNS, OP_FCVTNU, OP_FCVTPS, OP_FCVTPU, OP_FCVTMS, OP_FCVTMU, OP_FCVTZS, OP_FCVTZU,
	OP_FCVTAS, OP_FCVTAU,
	/* conversions from integer: a = integer, b = 1 for 64-bit, c = fbits */
	OP_SCVTF, OP_UCVTF,
	/* reciprocal steps (a, b) and estimates (a) */
	OP_FRECPS, OP_FRSQRTS, OP_FRECPE, OP_FRSQRTE, OP_FRECPX,
	OP_COUNT
};

static bool
cond_holds(uint32_t cond, uint32_t nzcv)
{
	bool n = nzcv >> 31 & 1, z = nzcv >> 30 & 1, c = nzcv >> 29 & 1, v = nzcv >> 28 & 1;
	bool r;
	switch (cond >> 1) {
	case 0: r = z; break;
	case 1: r = c; break;
	case 2: r = n; break;
	case 3: r = v; break;
	case 4: r = c && !z; break;
	case 5: r = n == v; break;
	case 6: r = n == v && !z; break;
	default: r = true; break;       /* AL, NV */
	}
	if ((cond & 1) && cond != 0xf) {
		r = !r;
	}
	return r;
}

static uint16_t
vh(const struct drg_fp16_ctx *c, unsigned n)
{
	return (uint16_t)c->v[n][0];
}

static void
set_vh(struct drg_fp16_ctx *c, unsigned n, uint16_t h)
{
	/* A scalar write zeroes the rest of the vector register. */
	c->v[n][0] = h;
	c->v[n][1] = 0;
}

static uint64_t
xr(const struct drg_fp16_ctx *c, unsigned n, bool sf)
{
	uint64_t v = n == 31 ? 0 : c->x[n];
	return sf ? v : (uint32_t)v;
}

static void
set_xr(struct drg_fp16_ctx *c, unsigned n, uint64_t v, bool sf)
{
	if (n != 31) {
		c->x[n] = sf ? v : (uint32_t)v;
	}
}

/* VFPExpandImm for half precision: imm8 = a:b:cd:efgh -> a:NOT(b):bb:cd:efgh:000000 */
static uint16_t
fp16_expand_imm(uint32_t imm8)
{
	uint32_t a = imm8 >> 7 & 1, b = imm8 >> 6 & 1, cd = imm8 >> 4 & 3, efgh = imm8 & 0xf;
	return (uint16_t)(a << 15 | (b ^ 1) << 14 | (b ? 3 : 0) << 12 | cd << 10 | efgh << 6);
}

#define FPCR_FZ16        (1u << 19)
#define FPSR_IOC_DZC_OFC_UFC_IXC_IDC 0x9fu

/* FPCR.FZ16 on a half input: a denormal becomes a zero of the same sign
 * (for half precision this raises no IDC). */
static uint64_t
flush_in(const struct drg_fp16_ctx *c, uint64_t h)
{
	if ((c->fpcr & FPCR_FZ16) && (h & 0x7c00) == 0 && (h & 0x3ff) != 0) {
		return h & 0x8000;
	}
	return h;
}

/*
 * Run op in double precision (drg_fp16_emul.s). nin = how many of a, b, d are
 * half inputs (from the left). The assembly applies FZ16 to a half result
 * (flush when the unrounded value is below 2^-14, UFC only).
 */
static uint64_t
run_x(struct drg_fp16_ctx *c, uint32_t op, uint64_t a, uint64_t b, uint64_t d, unsigned nin)
{
	uint32_t fpsr = 0;
	if (nin > 0) {
		a = flush_in(c, a);
	}
	if (nin > 1) {
		b = flush_in(c, b);
	}
	if (nin > 2) {
		d = flush_in(c, d);
	}
	uint64_t r = drg_fp16_op(op, a, b, d, c->fpcr, &fpsr);
	c->fpsr |= fpsr & FPSR_IOC_DZC_OFC_UFC_IXC_IDC;
	return r;
}

#define FPCR_DN          (1u << 25)
#define FPSR_IOC         0x01u
#define H_DEFAULT_NAN    0x7e00

static bool
h_nan(uint64_t h)
{
	return (h & 0x7c00) == 0x7c00 && (h & 0x3ff) != 0;
}

static bool
h_snan(uint64_t h)
{
	return h_nan(h) && !(h & 0x200);
}

static bool
h_inf(uint64_t h)
{
	return (h & 0x7fff) == 0x7c00;
}

static bool
h_zero(uint64_t h)
{
	return (h & 0x7fff) == 0;
}

/* FPProcessNaN: quiet a signaling NaN (IOC); DN gives the default NaN. */
static uint64_t
nan_result(struct drg_fp16_ctx *c, uint64_t h)
{
	if (h_snan(h)) {
		c->fpsr |= FPSR_IOC;
	}
	return (c->fpcr & FPCR_DN) ? H_DEFAULT_NAN : (h | 0x200);
}

/* FPProcessNaNs / FPProcessNaNs3 over n operands in priority order: the first
 * signaling NaN, else the first quiet NaN. Returns false if none is a NaN. */
static bool
process_nans(struct drg_fp16_ctx *c, const uint64_t *op, unsigned n, uint64_t *res)
{
	for (unsigned i = 0; i < n; i++) {
		if (h_snan(op[i])) {
			for (unsigned j = 0; j < n; j++) {
				if (h_snan(op[j])) {
					c->fpsr |= FPSR_IOC;
				}
			}
			*res = (c->fpcr & FPCR_DN) ? H_DEFAULT_NAN : (op[i] | 0x200);
			return true;
		}
	}
	for (unsigned i = 0; i < n; i++) {
		if (h_nan(op[i])) {
			*res = nan_result(c, op[i]);
			return true;
		}
	}
	return false;
}

/* Half arithmetic with the Arm NaN rules done on the half values (widening a
 * signaling NaN to double would quiet it and change which NaN wins). */
static uint64_t
run(struct drg_fp16_ctx *c, uint32_t op, uint64_t a, uint64_t b, uint64_t d)
{
	uint64_t r;

	a = flush_in(c, a);
	b = flush_in(c, b);
	d = flush_in(c, d);
	if (op >= OP_FMADD && op <= OP_FNMSUB) {
		/* Rd = Ra + Rn * Rm with the negations of FMSUB, FNMADD, FNMSUB applied
		 * first (FPNeg flips a NaN's sign too); a = Rn, b = Rm, d = Ra. */
		uint64_t n1 = (op == OP_FMSUB || op == OP_FNMADD) ? a ^ 0x8000 : a;
		uint64_t ad = (op == OP_FNMADD || op == OP_FNMSUB) ? d ^ 0x8000 : d;
		uint64_t ops[3] = { ad, n1, b };
		bool have = process_nans(c, ops, 3, &r);
		if (h_nan(ad) && !h_snan(ad) &&
		    ((h_inf(n1) && h_zero(b)) || (h_zero(n1) && h_inf(b)))) {
			c->fpsr |= FPSR_IOC;
			return H_DEFAULT_NAN;
		}
		if (have) {
			return r;
		}
		return run_x(c, op, a, b, d, 3);
	}
	if (op <= OP_FNMUL) {
		if ((op == OP_FMAXNM || op == OP_FMINNM) && !h_snan(a) && !h_snan(b)) {
			/* FPMaxNum/FPMinNum: one quiet NaN loses against a number */
			if (h_nan(a) && !h_nan(b)) {
				a = b;
			} else if (h_nan(b) && !h_nan(a)) {
				b = a;
			}
		}
		uint64_t ops[2] = { a, b };
		if (process_nans(c, ops, 2, &r)) {
			return op == OP_FNMUL ? r ^ 0x8000 : r;
		}
		if (op == OP_FNMUL) {           /* FPNeg(FPMul(a, b)): negate after rounding */
			return run_x(c, OP_FMUL, a, b, 0, 2) ^ 0x8000;
		}
		return run_x(c, op, a, b, 0, 2);
	}
	/* 1 source: FSQRT, FRINT* */
	if (h_nan(a)) {
		return nan_result(c, a);
	}
	return run_x(c, op, a, 0, 0, 1);
}

static bool drg_fp16_simd(uint32_t insn, struct drg_fp16_ctx *c);

/* Returns true if the instruction was emulated (the caller steps over it). */
bool
drg_fp16_core(uint32_t insn, struct drg_fp16_ctx *c)
{
	unsigned rd = insn & 31, rn = insn >> 5 & 31, rm = insn >> 16 & 31;

	if ((insn & 0xffe01fe0) == 0x1ee01000) {                /* FMOV Hd, #imm */
		set_vh(c, rd, fp16_expand_imm(insn >> 13 & 0xff));
		return true;
	}
	if ((insn & 0xffe07c00) == 0x1ee04000) {                /* 1 source */
		uint32_t opc = insn >> 15 & 0x3f;
		uint16_t h = vh(c, rn);
		switch (opc) {
		case 0: set_vh(c, rd, h); return true;                  /* FMOV (register) */
		case 1: set_vh(c, rd, h & 0x7fff); return true;         /* FABS */
		case 2: set_vh(c, rd, h ^ 0x8000); return true;         /* FNEG */
		case 3: set_vh(c, rd, (uint16_t)run(c, OP_FSQRT, h, 0, 0)); return true;
		case 8: case 9: case 10: case 11: case 12: case 14: case 15: {
			static const uint8_t ops[8] = { OP_FRINTN, OP_FRINTP, OP_FRINTM, OP_FRINTZ, OP_FRINTA, 0, OP_FRINTX, OP_FRINTI };
			set_vh(c, rd, (uint16_t)run(c, ops[opc - 8], h, 0, 0));
			return true;
		}
		default:
			return false;           /* FCVT (ARMv8.0, never traps) or unallocated */
		}
	}
	if ((insn & 0xffe00c00) == 0x1ee00800) {                /* 2 source */
		uint32_t opc = insn >> 12 & 0xf;
		if (opc > 8) {
			return false;
		}
		set_vh(c, rd, (uint16_t)run(c, OP_FMUL + opc, vh(c, rn), vh(c, rm), 0));
		return true;
	}
	if ((insn & 0xffc00000) == 0x1fc00000) {                /* 3 source */
		unsigned ra = insn >> 10 & 31;
		uint32_t o = (insn >> 21 & 1) << 1 | (insn >> 15 & 1);
		set_vh(c, rd, (uint16_t)run(c, OP_FMADD + o, vh(c, rn), vh(c, rm), vh(c, ra)));
		return true;
	}
	if ((insn & 0xffe0fc07) == 0x1ee02000) {                /* FCMP / FCMPE */
		bool zero = insn >> 3 & 1, signaling = insn >> 4 & 1;
		uint64_t r = run_x(c, signaling ? OP_FCMPE : OP_FCMP, vh(c, rn), zero ? 0 : vh(c, rm), 0, 2);
		c->nzcv = (uint32_t)r & 0xf0000000;
		return true;
	}
	if ((insn & 0xffe00c00) == 0x1ee00400) {                /* FCCMP / FCCMPE */
		uint32_t cond = insn >> 12 & 0xf;
		if (cond_holds(cond, c->nzcv)) {
			bool signaling = insn >> 4 & 1;
			uint64_t r = run_x(c, signaling ? OP_FCMPE : OP_FCMP, vh(c, rn), vh(c, rm), 0, 2);
			c->nzcv = (uint32_t)r & 0xf0000000;
		} else {
			c->nzcv = (insn & 0xf) << 28;
		}
		return true;
	}
	if ((insn & 0xffe00c00) == 0x1ee00c00) {                /* FCSEL */
		uint32_t cond = insn >> 12 & 0xf;
		set_vh(c, rd, cond_holds(cond, c->nzcv) ? vh(c, rn) : vh(c, rm));
		return true;
	}
	if ((insn & 0x7fe0fc00) == 0x1ee00000) {                /* integer <-> half */
		bool sf = insn >> 31 & 1;
		uint32_t rmode = insn >> 19 & 3, opc = insn >> 16 & 7;
		if (rmode == 0 && opc == 6) {                   /* FMOV Wd/Xd, Hn: zero-extended */
			set_xr(c, rd, vh(c, rn), sf);
			return true;
		}
		if (rmode == 0 && opc == 7) {                   /* FMOV Hd, Wn/Xn */
			set_vh(c, rd, (uint16_t)xr(c, rn, sf));
			return true;
		}
		if (rmode == 0 && (opc == 2 || opc == 3)) {     /* SCVTF / UCVTF */
			uint64_t i = xr(c, rn, sf);
			set_vh(c, rd, (uint16_t)run_x(c, opc == 2 ? OP_SCVTF : OP_UCVTF, i, sf, 0, 0));
			return true;
		}
		static const int8_t to_int[4][8] = {
			{ OP_FCVTNS, OP_FCVTNU, -1, -1, OP_FCVTAS, OP_FCVTAU, -1, -1 },
			{ OP_FCVTPS, OP_FCVTPU, -1, -1, -1, -1, -1, -1 },
			{ OP_FCVTMS, OP_FCVTMU, -1, -1, -1, -1, -1, -1 },
			{ OP_FCVTZS, OP_FCVTZU, -1, -1, -1, -1, -1, -1 },
		};
		int op = to_int[rmode][opc];
		if (op < 0) {
			return false;
		}
		set_xr(c, rd, run_x(c, (uint32_t)op, vh(c, rn), sf, 0, 1), sf);
		return true;
	}
	if ((insn & 0x7fe00000) == 0x1ec00000) {                /* fixed point <-> half */
		bool sf = insn >> 31 & 1;
		uint32_t rmode = insn >> 19 & 3, opc = insn >> 16 & 7, scale = insn >> 10 & 0x3f;
		uint32_t fbits = 64 - scale;
		if (!sf && scale < 32) {
			return false;           /* unallocated */
		}
		if (rmode == 0 && (opc == 2 || opc == 3)) {
			uint64_t i = xr(c, rn, sf);
			set_vh(c, rd, (uint16_t)run_x(c, opc == 2 ? OP_SCVTF : OP_UCVTF, i, sf, fbits, 0));
			return true;
		}
		if (rmode == 3 && (opc == 0 || opc == 1)) {
			set_xr(c, rd, run_x(c, opc == 0 ? OP_FCVTZS : OP_FCVTZU, vh(c, rn), sf, fbits, 1), sf);
			return true;
		}
		return false;
	}
	return drg_fp16_simd(insn, c);
}


/* ---------------------------------------------------------------- AdvSIMD FP16 */

static uint16_t
lane(const struct drg_fp16_ctx *c, unsigned n, unsigned i)
{
	return (uint16_t)(c->v[n][i >> 2] >> (16 * (i & 3)));
}

static void
put_lane(uint64_t *q, unsigned i, uint16_t h)
{
	unsigned w = i >> 2, sh = 16 * (i & 3);
	q[w] = (q[w] & ~(0xffffull << sh)) | (uint64_t)h << sh;
}

/* Write a vector result of nl lanes (4: upper 64 bits zeroed). */
static void
set_vec(struct drg_fp16_ctx *c, unsigned rd, const uint64_t q[2], unsigned nl)
{
	c->v[rd][0] = q[0];
	c->v[rd][1] = nl == 8 ? q[1] : 0;
}

/* FMULX: like FMUL, but (+-)inf * (+-)0 gives +-2.0. */
static uint16_t
op_fmulx(struct drg_fp16_ctx *c, uint64_t a, uint64_t b)
{
	uint64_t r, ops[2];
	a = flush_in(c, a);
	b = flush_in(c, b);
	ops[0] = a;
	ops[1] = b;
	if (process_nans(c, ops, 2, &r)) {
		return (uint16_t)r;
	}
	if ((h_inf(a) && h_zero(b)) || (h_zero(a) && h_inf(b))) {
		return (uint16_t)(0x4000 | ((a ^ b) & 0x8000));
	}
	return (uint16_t)run_x(c, OP_FMUL, a, b, 0, 2);
}

/* FRECPS / FRSQRTS: FPNeg(op1) first; inf * 0 gives 2.0 / 1.5. */
static uint16_t
op_step(struct drg_fp16_ctx *c, uint32_t op, uint64_t a, uint64_t b)
{
	uint64_t r, ops[2];
	a = flush_in(c, a);
	b = flush_in(c, b);
	ops[0] = a ^ 0x8000;
	ops[1] = b;
	if (process_nans(c, ops, 2, &r)) {
		return (uint16_t)r;
	}
	if ((h_inf(a) && h_zero(b)) || (h_zero(a) && h_inf(b))) {
		return op == OP_FRECPS ? 0x4000 : 0x3e00;
	}
	return (uint16_t)run_x(c, op, a, b, 0, 2);
}

/* Estimates (FRECPE, FRSQRTE, FRECPX): NaN rules here, the rest in single precision. */
static uint16_t
op_est(struct drg_fp16_ctx *c, uint32_t op, uint64_t a)
{
	a = flush_in(c, a);
	if (h_nan(a)) {
		return (uint16_t)nan_result(c, a);
	}
	return (uint16_t)run_x(c, op, a, 0, 0, 1);
}

/* FRECPX (FPRecpX) on the half's own exponent: sign, NOT(exponent) (zero and
 * denormal: 11110), fraction 0. */
static uint16_t
op_frecpx(struct drg_fp16_ctx *c, uint64_t a)
{
	a = flush_in(c, a);
	if (h_nan(a)) {
		return (uint16_t)nan_result(c, a);
	}
	uint32_t e = a >> 10 & 0x1f;
	uint32_t ne = e == 0 ? 0x1e : (~e & 0x1f);
	return (uint16_t)((a & 0x8000) | ne << 10);
}

/* Compare kinds on (a, b); abs = compare magnitudes. Returns 0xffff or 0. */
enum { CMP_EQ, CMP_GE, CMP_GT, CMP_LT0, CMP_LE0 };
static uint16_t
op_cmp(struct drg_fp16_ctx *c, unsigned kind, uint64_t a, uint64_t b, bool absval)
{
	if (absval) {
		a &= 0x7fff;
		b &= 0x7fff;
	}
	uint64_t f = run_x(c, kind == CMP_EQ ? OP_FCMP : OP_FCMPE, a, b, 0, 2);
	bool n = f >> 31 & 1, z = f >> 30 & 1, cc = f >> 29 & 1, v = f >> 28 & 1;
	bool unordered = cc && v && !z && !n;
	bool r;
	switch (kind) {
	case CMP_EQ:  r = z; break;
	case CMP_GE:  r = !unordered && n == v; break;
	case CMP_GT:  r = !unordered && !z && n == v; break;
	case CMP_LT0: r = !unordered && n; break;           /* a < 0 */
	default:      r = !unordered && (n || z); break;    /* a <= 0 */
	}
	return r ? 0xffff : 0;
}

/* Half -> 16-bit integer with the rounding of op (FCVT*), saturating (IOC). */
static uint16_t
op_to_i16(struct drg_fp16_ctx *c, uint32_t op, uint64_t a)
{
	bool is_unsigned = (op - OP_FCVTNS) & 1;
	int64_t v = (int64_t)run_x(c, op, a, 0, 0, 1);       /* 32-bit conversion */
	if (is_unsigned) {
		uint32_t uv = (uint32_t)v;
		if (uv > 0xffff) {
			c->fpsr |= FPSR_IOC;
			return 0xffff;
		}
		return (uint16_t)uv;
	}
	int32_t sv = (int32_t)v;
	if (sv > 32767) {
		c->fpsr |= FPSR_IOC;
		return 0x7fff;
	}
	if (sv < -32768) {
		c->fpsr |= FPSR_IOC;
		return 0x8000;
	}
	return (uint16_t)sv;
}

static uint16_t
op_from_i16(struct drg_fp16_ctx *c, bool is_unsigned, uint16_t i)
{
	uint64_t x = is_unsigned ? (uint64_t)i : (uint64_t)(uint32_t)(int32_t)(int16_t)i;
	return (uint16_t)run_x(c, is_unsigned ? OP_UCVTF : OP_SCVTF, x, 0, 0, 0);
}

/* 2-operand arithmetic used by the pairwise, across-lanes and three-same forms. */
static uint16_t
op2(struct drg_fp16_ctx *c, uint32_t op, uint16_t a, uint16_t b)
{
	return (uint16_t)run(c, op, a, b, 0);
}

/* Reduce(): the Arm recursive halving order. */
static uint16_t
reduce(struct drg_fp16_ctx *c, uint32_t op, const uint16_t *e, unsigned n)
{
	if (n == 1) {
		return e[0];
	}
	uint16_t lo = reduce(c, op, e, n / 2), hi = reduce(c, op, e + n / 2, n / 2);
	return op2(c, op, lo, hi);
}

/* Two-register miscellaneous FP16 op on one value; returns false if unallocated. */
static bool
misc_op(struct drg_fp16_ctx *c, unsigned u, unsigned a, unsigned opc, bool scalar, uint16_t x, uint16_t *out)
{
	unsigned k = u << 6 | a << 5 | opc;
	switch (k) {
	/* U=0 a=0 */
	case 0x18: if (scalar) return false; *out = (uint16_t)run(c, OP_FRINTN, x, 0, 0); return true;
	case 0x19: if (scalar) return false; *out = (uint16_t)run(c, OP_FRINTM, x, 0, 0); return true;
	case 0x1a: *out = op_to_i16(c, OP_FCVTNS, x); return true;
	case 0x1b: *out = op_to_i16(c, OP_FCVTMS, x); return true;
	case 0x1c: *out = op_to_i16(c, OP_FCVTAS, x); return true;
	case 0x1d: *out = op_from_i16(c, false, x); return true;
	/* U=0 a=1 */
	case 0x2c: *out = op_cmp(c, CMP_GT, x, 0, false); return true;   /* FCMGT #0 */
	case 0x2d: *out = op_cmp(c, CMP_EQ, x, 0, false); return true;   /* FCMEQ #0 */
	case 0x2e: *out = op_cmp(c, CMP_LT0, x, 0, false); return true;  /* FCMLT #0 */
	case 0x2f: if (scalar) return false; *out = x & 0x7fff; return true;      /* FABS */
	case 0x38: if (scalar) return false; *out = (uint16_t)run(c, OP_FRINTP, x, 0, 0); return true;
	case 0x39: if (scalar) return false; *out = (uint16_t)run(c, OP_FRINTZ, x, 0, 0); return true;
	case 0x3a: *out = op_to_i16(c, OP_FCVTPS, x); return true;
	case 0x3b: *out = op_to_i16(c, OP_FCVTZS, x); return true;
	case 0x3d: *out = op_est(c, OP_FRECPE, x); return true;
	case 0x3f: if (!scalar) return false; *out = op_frecpx(c, x); return true;
	/* U=1 a=0 */
	case 0x58: if (scalar) return false; *out = (uint16_t)run(c, OP_FRINTA, x, 0, 0); return true;
	case 0x59: if (scalar) return false; *out = (uint16_t)run(c, OP_FRINTX, x, 0, 0); return true;
	case 0x5a: *out = op_to_i16(c, OP_FCVTNU, x); return true;
	case 0x5b: *out = op_to_i16(c, OP_FCVTMU, x); return true;
	case 0x5c: *out = op_to_i16(c, OP_FCVTAU, x); return true;
	case 0x5d: *out = op_from_i16(c, true, x); return true;
	/* U=1 a=1 */
	case 0x6c: *out = op_cmp(c, CMP_GE, x, 0, false); return true;   /* FCMGE #0 */
	case 0x6d: *out = op_cmp(c, CMP_LE0, x, 0, false); return true;  /* FCMLE #0 */
	case 0x6f: if (scalar) return false; *out = x ^ 0x8000; return true;      /* FNEG */
	case 0x79: if (scalar) return false; *out = (uint16_t)run(c, OP_FRINTI, x, 0, 0); return true;
	case 0x7a: *out = op_to_i16(c, OP_FCVTPU, x); return true;
	case 0x7b: *out = op_to_i16(c, OP_FCVTZU, x); return true;
	case 0x7d: *out = op_est(c, OP_FRSQRTE, x); return true;
	case 0x7f: if (scalar) return false; *out = (uint16_t)run(c, OP_FSQRT, x, 0, 0); return true;
	default: return false;
	}
}

/* Three-same FP16 op on (x, y) with accumulator d; false if unallocated or pairwise. */
static bool
same_op(struct drg_fp16_ctx *c, unsigned u, unsigned a, unsigned opc, bool scalar, uint16_t x, uint16_t y, uint16_t d, uint16_t *out)
{
	unsigned k = u << 4 | a << 3 | opc;
	switch (k) {
	case 0x00: if (scalar) return false; *out = op2(c, OP_FMAXNM, x, y); return true;
	case 0x01: if (scalar) return false; *out = (uint16_t)run(c, OP_FMADD, x, y, d); return true;   /* FMLA */
	case 0x02: if (scalar) return false; *out = op2(c, OP_FADD, x, y); return true;
	case 0x03: *out = op_fmulx(c, x, y); return true;
	case 0x04: *out = op_cmp(c, CMP_EQ, x, y, false); return true;
	case 0x06: if (scalar) return false; *out = op2(c, OP_FMAX, x, y); return true;
	case 0x07: *out = op_step(c, OP_FRECPS, x, y); return true;
	case 0x08: if (scalar) return false; *out = op2(c, OP_FMINNM, x, y); return true;
	case 0x09: if (scalar) return false; *out = (uint16_t)run(c, OP_FMSUB, x, y, d); return true;   /* FMLS */
	case 0x0a: if (scalar) return false; *out = op2(c, OP_FSUB, x, y); return true;
	case 0x0e: if (scalar) return false; *out = op2(c, OP_FMIN, x, y); return true;
	case 0x0f: *out = op_step(c, OP_FRSQRTS, x, y); return true;
	case 0x13: if (scalar) return false; *out = op2(c, OP_FMUL, x, y); return true;
	case 0x14: *out = op_cmp(c, CMP_GE, x, y, false); return true;
	case 0x15: *out = op_cmp(c, CMP_GE, x, y, true); return true;    /* FACGE */
	case 0x17: if (scalar) return false; *out = op2(c, OP_FDIV, x, y); return true;
	case 0x1a: *out = op2(c, OP_FSUB, x, y) & 0x7fff; return true;   /* FABD */
	case 0x1c: *out = op_cmp(c, CMP_GT, x, y, false); return true;
	case 0x1d: *out = op_cmp(c, CMP_GT, x, y, true); return true;    /* FACGT */
	default: return false;
	}
}

/* Pairwise ops of vector three-same (U=1). */
static int
pairwise_op(unsigned u, unsigned a, unsigned opc)
{
	if (!u) {
		return -1;
	}
	if (opc == 0) {
		return a ? OP_FMINNM : OP_FMAXNM;
	}
	if (opc == 2 && !a) {
		return OP_FADD;
	}
	if (opc == 6) {
		return a ? OP_FMIN : OP_FMAX;
	}
	return -1;
}

static bool
drg_fp16_simd(uint32_t insn, struct drg_fp16_ctx *c)
{
	unsigned rd = insn & 31, rn = insn >> 5 & 31, rm = insn >> 16 & 31;
	unsigned q = insn >> 30 & 1, u = insn >> 29 & 1, a = insn >> 23 & 1;
	unsigned nl = q ? 8 : 4;
	uint64_t res[2] = { 0, 0 };
	uint16_t o;

	if ((insn & 0x9f60c400) == 0x0e400400) {                /* vector three same FP16 */
		unsigned opc = insn >> 11 & 7;
		int pw = pairwise_op(u, a, opc);
		if (pw >= 0) {
			uint16_t e[16];
			for (unsigned i = 0; i < nl; i++) {
				e[i] = lane(c, rn, i);
				e[nl + i] = lane(c, rm, i);
			}
			for (unsigned i = 0; i < nl; i++) {
				put_lane(res, i, op2(c, (uint32_t)pw, e[2 * i], e[2 * i + 1]));
			}
			set_vec(c, rd, res, nl);
			return true;
		}
		for (unsigned i = 0; i < nl; i++) {
			if (!same_op(c, u, a, opc, false, lane(c, rn, i), lane(c, rm, i), lane(c, rd, i), &o)) {
				return false;
			}
			put_lane(res, i, o);
		}
		set_vec(c, rd, res, nl);
		return true;
	}
	if ((insn & 0xdf60c400) == 0x5e400400) {                /* scalar three same FP16 */
		unsigned opc = insn >> 11 & 7;
		if (!same_op(c, u, a, opc, true, lane(c, rn, 0), lane(c, rm, 0), lane(c, rd, 0), &o)) {
			return false;
		}
		set_vh(c, rd, o);
		return true;
	}
	if ((insn & 0x9f7e0c00) == 0x0e780800) {                /* vector two-reg misc FP16 */
		unsigned opc = insn >> 12 & 31;
		for (unsigned i = 0; i < nl; i++) {
			if (!misc_op(c, u, a, opc, false, lane(c, rn, i), &o)) {
				return false;
			}
			put_lane(res, i, o);
		}
		set_vec(c, rd, res, nl);
		return true;
	}
	if ((insn & 0xdf7e0c00) == 0x5e780800) {                /* scalar two-reg misc FP16 */
		unsigned opc = insn >> 12 & 31;
		if (!misc_op(c, u, a, opc, true, lane(c, rn, 0), &o)) {
			return false;
		}
		set_vh(c, rd, o);
		return true;
	}
	if ((insn & 0x9ff8fc00) == 0x0f00fc00) {                /* FMOV Vd.4H/8H, #imm */
		uint16_t h = fp16_expand_imm((insn >> 16 & 7) << 5 | (insn >> 5 & 31));
		for (unsigned i = 0; i < nl; i++) {
			put_lane(res, i, h);
		}
		set_vec(c, rd, res, nl);
		return true;
	}
	if ((insn & 0x9f000400) == 0x0f000000 || (insn & 0xdf000400) == 0x5f000000) {  /* by element */
		bool scalar = insn >> 28 & 1;
		unsigned opc = insn >> 12 & 15;
		unsigned idx = (insn >> 11 & 1) << 2 | (insn >> 21 & 1) << 1 | (insn >> 20 & 1);
		unsigned rm4 = insn >> 16 & 15;
		if ((insn >> 22 & 3) != 0 || !(opc == 1 || opc == 5 || opc == 9) || (u && opc != 9)) {
			return false;
		}
		uint16_t y = lane(c, rm4, idx);
		unsigned n = scalar ? 1 : nl;
		for (unsigned i = 0; i < n; i++) {
			uint16_t x = lane(c, rn, i), d = lane(c, rd, i);
			if (opc == 1) {
				o = (uint16_t)run(c, OP_FMADD, x, y, d);
			} else if (opc == 5) {
				o = (uint16_t)run(c, OP_FMSUB, x, y, d);
			} else if (u) {
				o = op_fmulx(c, x, y);
			} else {
				o = op2(c, OP_FMUL, x, y);
			}
			put_lane(res, i, o);
		}
		if (scalar) {
			set_vh(c, rd, (uint16_t)res[0]);
		} else {
			set_vec(c, rd, res, nl);
		}
		return true;
	}
	if ((insn & 0xff7ffc00) == 0x5e30c800 || (insn & 0xff7ffc00) == 0x5e30d800 ||
	    (insn & 0xff7ffc00) == 0x5e30f800) {                /* scalar pairwise FP16 (U=0, sz=0) */
		unsigned opc = insn >> 12 & 31;
		if (opc == 0x0d && a) {
			return false;
		}
		uint32_t op = opc == 0x0c ? (a ? OP_FMINNM : OP_FMAXNM) : opc == 0x0d ? OP_FADD : (a ? OP_FMIN : OP_FMAX);
		set_vh(c, rd, op2(c, op, lane(c, rn, 0), lane(c, rn, 1)));
		return true;
	}
	if ((insn & 0xbf7ffc00) == 0x0e30c800 || (insn & 0xbf7ffc00) == 0x0e30f800) {  /* across lanes FP16 */
		unsigned opc = insn >> 12 & 31;
		uint32_t op = opc == 0x0c ? (a ? OP_FMINNM : OP_FMAXNM) : (a ? OP_FMIN : OP_FMAX);
		uint16_t e[8];
		for (unsigned i = 0; i < nl; i++) {
			e[i] = lane(c, rn, i);
		}
		set_vh(c, rd, reduce(c, op, e, nl));
		return true;
	}
	return false;
}

#if !defined(DRG_FP16_TEST)

#include <arm64/proc_reg.h>
#include <arm/thread.h>
#include <kern/thread.h>
#include <kern/misc_protos.h>
#include <mach/arm/thread_status.h>
#include <machine/machine_routines.h>
#include <os/atomic_private.h>
#include <arm64/drg_fp16_emul.h>

static uint32_t drg_fp16_count;

/* Quick filter: the scalar FP encodings with ftype = 11 (half) and the
 * AdvSIMD FP16 groups decoded above. */
static bool
drg_fp16_candidate(uint32_t insn)
{
	if (((insn & 0x7f000000) == 0x1e000000 || (insn & 0xff000000) == 0x1f000000) && (insn >> 22 & 3) == 3) {
		return true;
	}
	return (insn & 0x9f60c400) == 0x0e400400 || (insn & 0xdf60c400) == 0x5e400400 ||
	       (insn & 0x9f7e0c00) == 0x0e780800 || (insn & 0xdf7e0c00) == 0x5e780800 ||
	       (insn & 0x9ff8fc00) == 0x0f00fc00 ||
	       (insn & 0x9fc00400) == 0x0f000000 || (insn & 0xdfc00400) == 0x5f000000 ||
	       (insn & 0xff3ffc00) == 0x5e30c800 || (insn & 0xff3ffc00) == 0x5e30d800 ||
	       (insn & 0xff3ffc00) == 0x5e30f800 ||
	       (insn & 0xbf3ffc00) == 0x0e30c800 || (insn & 0xbf3ffc00) == 0x0e30f800;
}

int
drg_emulate_user_fp16(arm_saved_state_t *state, uint32_t instr)
{
	if (!PSR64_IS_USER64(get_saved_state_cpsr(state)) || !drg_fp16_candidate(instr)) {
		return DRG_FP16_NOT_EMULATED;
	}
	thread_t th = current_thread();
	arm_neon_saved_state64_t *ns = neon_state64(th->machine.uNeon);
	struct drg_fp16_ctx c;

	for (unsigned i = 0; i < 29; i++) {
		c.x[i] = get_saved_state_reg(state, i);
	}
	c.x[29] = get_saved_state_fp(state);
	c.x[30] = get_saved_state_lr(state);
	c.x[31] = 0;
	for (unsigned i = 0; i < 32; i++) {
		__uint128_t q = ns->v.q[i];
		c.v[i][0] = (uint64_t)q;
		c.v[i][1] = (uint64_t)(q >> 64);
	}
	uint32_t cpsr = get_saved_state_cpsr(state);
	c.nzcv = cpsr & 0xf0000000;
	c.fpcr = ns->fpcr;
	c.fpsr = ns->fpsr;

	/* The double-precision work uses the FP registers: no preemption meanwhile
	 * (a kernel context switch does not save caller-saved FP registers). */
	boolean_t istate = ml_set_interrupts_enabled(FALSE);
	bool done = drg_fp16_core(instr, &c);
	ml_set_interrupts_enabled(istate);
	if (!done) {
		return DRG_FP16_NOT_EMULATED;
	}

	for (unsigned i = 0; i < 29; i++) {
		set_saved_state_reg(state, i, c.x[i]);
	}
	set_saved_state_fp(state, c.x[29]);
	set_saved_state_lr(state, c.x[30]);
	for (unsigned i = 0; i < 32; i++) {
		ns->v.q[i] = (__uint128_t)c.v[i][1] << 64 | c.v[i][0];
	}
	ns->fpsr = c.fpsr;
	mask_user_saved_state_cpsr(state, c.nzcv, ~c.nzcv & 0xf0000000u);
	add_saved_state_pc(state, 4);

	uint32_t n = os_atomic_inc_orig(&drg_fp16_count, relaxed);
	if (n < 16 || (n & (n - 1)) == 0) {
		kprintf("DRG FP16: emulated #%u pc=0x%llx insn=0x%08x\n", n + 1,
		    (unsigned long long)get_saved_state_pc(state) - 4, instr);
	}
	return DRG_FP16_EMULATED;
}

#endif /* !DRG_FP16_TEST */
#endif /* DRG || DRG_FP16_TEST */
