/*
 * lse_stub.h: turn one FEAT_LSE atomic into an ARMv8.0 stub (shared by the cache patcher and the on-phone test).
 * Stub = save scratch registers below sp | ld(a)xr / op / st(l)xr / cbnz loop | result into Rt (CAS: Rs) |
 * restore | b site+4. The kernel keeps 256 bytes below sp free on signal delivery (red zone), the stub uses
 * [sp-160, sp-136). Scratch registers come from x9..x17 and never alias Rs, Rt, Rn. NZCV is never written
 * (CAS compares with eor/and/cbnz). Handled: CAS{,A,L,AL}{B,H,W,X}, LD{ADD,CLR,EOR,SET}{,A,L,AL}{B,H,W,X},
 * SWP{,A,L,AL}{B,H,W,X}, ST<op> aliases. Not handled (return 0 -> kernel emulation): CASP, LD{S,U}{MAX,MIN}.
 * Encodings: Arm ARM A64.
 */
#ifndef LSE_STUB_H
#define LSE_STUB_H
#include <stdint.h>

#define LSE_STUB_MAX 16

enum { LSE_NONE, LSE_CAS, LSE_LDOP, LSE_SWP };

struct lse_insn { int kind, op, size, acq, rel; uint32_t rs, rt, rn; };

static inline int lse_decode(uint32_t w, struct lse_insn *d)
{
	d->rs = (w >> 16) & 31, d->rn = (w >> 5) & 31, d->rt = w & 31, d->size = w >> 30;
	if ((w & 0x3fa07c00) == 0x08a07c00) {			/* CAS: L = bit 22 (acquire), o0 = bit 15 (release) */
		d->kind = LSE_CAS, d->op = 0, d->acq = (w >> 22) & 1, d->rel = (w >> 15) & 1;
		return 1;
	}
	if ((w & 0x3f200c00) == 0x38200000) {			/* LD<op>/SWP: A = bit 23, R = bit 22 */
		uint32_t o = (w >> 12) & 15;
		d->acq = (w >> 23) & 1, d->rel = (w >> 22) & 1;
		if (o == 8) { d->kind = LSE_SWP, d->op = 8; return 1; }
		if (o <= 3) { d->kind = LSE_LDOP, d->op = (int)o; return 1; }	/* add clr eor set */
		return 0;					/* smax/smin/umax/umin: kernel emulation */
	}
	return 0;						/* CASP and anything else */
}

/* emit the stub for `w` placed at stub_addr, returning to site_addr + 4; number of words, 0 if not handled */
static inline int lse_stub_emit(uint32_t w, uint64_t site_addr, uint64_t stub_addr, uint32_t *o)
{
	struct lse_insn d;
	if (!lse_decode(w, &d))
		return 0;
	uint32_t sc[3], n = 0;
	for (uint32_t r = 9; r <= 17 && n < 3; r++)
		if (r != d.rs && r != d.rt && r != d.rn)
			sc[n++] = r;
	uint32_t a = sc[0], b = sc[1], c = sc[2], sp = 31;
	int k = 0;
	uint32_t is64 = d.size == 3, sf = is64 ? 0x80000000u : 0;
	/* save: stp xa, xb, [sp, #-160] ; stur xc, [sp, #-144] */
	o[k++] = 0xa9000000u | ((uint32_t)(-20) & 0x7f) << 15 | b << 10 | sp << 5 | a;
	o[k++] = 0xf8000000u | ((uint32_t)(-144) & 0x1ff) << 12 | sp << 5 | c;
	int loop = k;
	/* ld(a)xr{b,h} wa/xa, [rn] */
	o[k++] = (d.size << 30) | 0x085f7c00u | (d.acq ? 0x8000u : 0) | d.rn << 5 | a;
	uint32_t val = b;					/* register holding the value to store */
	int fail_br = -1;
	if (d.kind == LSE_LDOP) {
		static const uint32_t base[4] = { 0x0b000000u, 0x0a200000u, 0x4a000000u, 0x2a000000u };	/* add bic eor orr */
		o[k++] = sf | base[d.op] | d.rs << 16 | a << 5 | b;
	} else if (d.kind == LSE_SWP) {
		val = d.rs;
	} else {						/* CAS: compare old (a) with rs, low `size` bytes */
		o[k++] = sf | 0x4a000000u | d.rs << 16 | a << 5 | b;	/* eor b, a, rs */
		if (d.size == 0) o[k++] = 0x12001c00u | b << 5 | b;	/* and wb, wb, #0xff */
		if (d.size == 1) o[k++] = 0x12003c00u | b << 5 | b;	/* and wb, wb, #0xffff */
		fail_br = k;
		o[k++] = (is64 ? 0xb5000000u : 0x35000000u) | b;	/* cbnz b, fail (patched below) */
		val = d.rt;
	}
	/* st(l)xr{b,h} wc, wval/xval, [rn] ; cbnz wc, loop */
	o[k++] = (d.size << 30) | 0x08007c00u | (d.rel ? 0x8000u : 0) | c << 16 | d.rn << 5 | val;
	{
		int rel = loop - k;				/* back to the ld(a)xr */
		o[k] = 0x35000000u | ((uint32_t)rel & 0x7ffff) << 5 | c;
		k++;
	}
	if (d.kind == LSE_CAS) {
		o[k++] = 0x14000002u;				/* b done (skip clrex) */
		o[fail_br] |= (uint32_t)(k - fail_br) << 5;	/* fail: */
		o[k++] = 0xd5033f5fu;				/* clrex */
		/* done: rs = old (32-bit forms zero-extend) */
		o[k++] = (is64 ? 0xaa0003e0u : 0x2a0003e0u) | a << 16 | d.rs;
	} else if (d.rt != 31) {
		o[k++] = (is64 ? 0xaa0003e0u : 0x2a0003e0u) | a << 16 | d.rt;	/* mov rt, old */
	}
	/* restore: ldp xa, xb, [sp, #-160] ; ldur xc, [sp, #-144] ; b site+4 */
	o[k++] = 0xa9400000u | ((uint32_t)(-20) & 0x7f) << 15 | b << 10 | sp << 5 | a;
	o[k++] = 0xf8400000u | ((uint32_t)(-144) & 0x1ff) << 12 | sp << 5 | c;
	int64_t back = (int64_t)(site_addr + 4) - (int64_t)(stub_addr + 4u * (uint64_t)k);
	o[k++] = 0x14000000u | ((uint32_t)(back >> 2) & 0x3ffffff);
	return k;
}

/* site word: b stub */
static inline uint32_t lse_branch(uint64_t from, uint64_t to)
{
	return 0x14000000u | ((uint32_t)(((int64_t)to - (int64_t)from) >> 2) & 0x3ffffff);
}
#endif
