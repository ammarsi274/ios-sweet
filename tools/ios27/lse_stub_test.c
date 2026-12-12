/*
 * lse_stub_test: run every stub from lse_stub.h on the phone's own ARMv8.0 cores (TWRP, Linux) against a C
 * reference model of the LSE instruction. Per case: random size/ordering/registers/values; the trampoline loads
 * x0-x25 and NZCV from a context, branches to the stub, and comes back through "br x26" at site+4; then every
 * register and NZCV are compared with the model (only the atomic's own result register and memory may change).
 * Then a multithreaded check: N threads add 1 through the ldadd stub / a cas-stub loop; the totals must be exact.
 * Boot #38: CASP{,A,L,AL} W/X pairs as a fourth kind, and N threads adding (1, 3) to a 16-byte pair through a
 * caspal-stub loop (a torn pair would break hi == 3 * lo).
 *   build: clang --target=aarch64-linux-android29 ... (see build line in BOOTLOG); run: lse_stub_test [cases]
 */
#include <stdio.h>
#include <stdlib.h>
#include <stdint.h>
#include <string.h>
#include <sys/mman.h>
#include <pthread.h>
#include "lse_stub.h"

struct ctx { uint64_t x[31]; uint64_t nzcv; };
void run_stub(struct ctx *c, uint64_t stub);
__asm__(".text\n.globl run_stub\n.type run_stub,%function\nrun_stub:\n"
	"stp x29, x30, [sp, #-112]!\n stp x19, x20, [sp, #16]\n stp x21, x22, [sp, #32]\n stp x23, x24, [sp, #48]\n"
	"stp x25, x26, [sp, #64]\n stp x27, x28, [sp, #80]\n"
	"mov x28, x0\n mov x27, x1\n adr x26, 1f\n"
	"ldr x0, [x28, #248]\n msr nzcv, x0\n"
	"ldp x0, x1, [x28, #0]\n ldp x2, x3, [x28, #16]\n ldp x4, x5, [x28, #32]\n ldp x6, x7, [x28, #48]\n"
	"ldp x8, x9, [x28, #64]\n ldp x10, x11, [x28, #80]\n ldp x12, x13, [x28, #96]\n ldp x14, x15, [x28, #112]\n"
	"ldp x16, x17, [x28, #128]\n ldp x19, x20, [x28, #152]\n ldp x21, x22, [x28, #168]\n ldp x23, x24, [x28, #184]\n"
	"ldr x25, [x28, #200]\n"
	"br x27\n"
	"1:\n"
	"stp x0, x1, [x28, #0]\n stp x2, x3, [x28, #16]\n stp x4, x5, [x28, #32]\n stp x6, x7, [x28, #48]\n"
	"stp x8, x9, [x28, #64]\n stp x10, x11, [x28, #80]\n stp x12, x13, [x28, #96]\n stp x14, x15, [x28, #112]\n"
	"stp x16, x17, [x28, #128]\n stp x19, x20, [x28, #152]\n stp x21, x22, [x28, #168]\n stp x23, x24, [x28, #184]\n"
	"str x25, [x28, #200]\n mrs x0, nzcv\n str x0, [x28, #248]\n"
	"ldp x19, x20, [sp, #16]\n ldp x21, x22, [sp, #32]\n ldp x23, x24, [sp, #48]\n ldp x25, x26, [sp, #64]\n"
	"ldp x27, x28, [sp, #80]\n ldp x29, x30, [sp], #112\n ret\n");

static uint64_t rng = 0x9e3779b97f4a7c15ull;
static uint64_t rnd(void) { rng ^= rng << 13; rng ^= rng >> 7; rng ^= rng << 17; return rng; }

/* make freshly written code visible to instruction fetch (ARMv8: clean D to PoU, invalidate I) */
static void sync_code(void *beg, void *end)
{
	for (uintptr_t a = (uintptr_t)beg & ~63ul; a < (uintptr_t)end; a += 64)
		__asm__ volatile("dc cvau, %0" :: "r"(a) : "memory");
	__asm__ volatile("dsb ish" ::: "memory");
	for (uintptr_t a = (uintptr_t)beg & ~63ul; a < (uintptr_t)end; a += 64)
		__asm__ volatile("ic ivau, %0" :: "r"(a) : "memory");
	__asm__ volatile("dsb ish" ::: "memory");
	__asm__ volatile("isb" ::: "memory");
}

static long casp_eq;
static uint32_t *page;			/* RWX: [0] site, [1] br x26, stub at [16] */

static uint32_t make(int kind, int op, int size, int acq, int rel, uint32_t rs, uint32_t rt, uint32_t rn)
{
	if (kind == LSE_CASP)
		return (uint32_t)(size == 3) << 30 | 0x08207c00u | (uint32_t)acq << 22 | rs << 16 | (uint32_t)rel << 15 | rn << 5 | rt;
	if (kind == LSE_CAS)
		return (uint32_t)size << 30 | 0x08a07c00u | (uint32_t)acq << 22 | rs << 16 | (uint32_t)rel << 15 | rn << 5 | rt;
	return (uint32_t)size << 30 | 0x38200000u | (uint32_t)acq << 23 | (uint32_t)rel << 22 | rs << 16 | (uint32_t)op << 12 |
	       rn << 5 | rt;
}

static int prepare(uint32_t w)
{
	uint32_t s[LSE_STUB_MAX];
	int n = lse_stub_emit(w, (uint64_t)(uintptr_t)&page[0], (uint64_t)(uintptr_t)&page[16], s);
	if (n <= 0 || n > LSE_STUB_MAX) return -1;
	memcpy(&page[16], s, (size_t)n * 4);
	sync_code(page, &page[16 + n]);
	return n;
}

static uint64_t mem[4] __attribute__((aligned(64)));
static volatile uint64_t pair[2] __attribute__((aligned(64)));

/*
 * Atomicity under contention: every thread adds 1 to one shared counter `iters` times through the ldaddal stub,
 * then through a casal-stub retry loop. Both stubs live in their own code page slots; contexts are per thread.
 */
static uint32_t *mtpage;
static volatile uint64_t counter __attribute__((aligned(64)));
static long mt_iters;

static void *mt_worker(void *arg)
{
	(void)arg;
	struct ctx c;
	memset(&c, 0, sizeof(c));
	for (long i = 0; i < mt_iters; i++) {			/* ldaddal x1, x2, [x0] */
		c.x[0] = (uint64_t)(uintptr_t)&counter, c.x[1] = 1;
		run_stub(&c, (uint64_t)(uintptr_t)&mtpage[16]);
	}
	for (long i = 0; i < mt_iters; i++) {			/* casal x1, x2, [x0] until it succeeds */
		for (;;) {
			uint64_t seen = counter;
			c.x[0] = (uint64_t)(uintptr_t)&counter, c.x[1] = seen, c.x[2] = seen + 1;
			run_stub(&c, (uint64_t)(uintptr_t)&mtpage[48]);
			if (c.x[1] == seen) break;
		}
	}
	for (long i = 0; i < mt_iters; i++) {			/* caspal x2, x3, x4, x5, [x0] until it succeeds */
		for (;;) {
			uint64_t lo = pair[0], hi = pair[1];
			c.x[0] = (uint64_t)(uintptr_t)pair, c.x[2] = lo, c.x[3] = hi, c.x[4] = lo + 1, c.x[5] = hi + 3;
			run_stub(&c, (uint64_t)(uintptr_t)&mtpage[80]);
			if (c.x[2] == lo && c.x[3] == hi) break;
		}
	}
	return 0;
}

static long mt_test(int threads, long iters)
{
	mtpage = mmap(0, 4096, PROT_READ | PROT_WRITE | PROT_EXEC, MAP_PRIVATE | MAP_ANONYMOUS, -1, 0);
	if (mtpage == MAP_FAILED) return 1;
	mtpage[1] = 0xd61f0000u | 26u << 5;			/* br x26 at site + 4 */
	uint32_t s[LSE_STUB_MAX];
	int n1 = lse_stub_emit(make(LSE_LDOP, 0, 3, 1, 1, 1, 2, 0), (uint64_t)(uintptr_t)&mtpage[0], (uint64_t)(uintptr_t)&mtpage[16], s);
	memcpy(&mtpage[16], s, (size_t)n1 * 4);
	int n2 = lse_stub_emit(make(LSE_CAS, 0, 3, 1, 1, 1, 2, 0), (uint64_t)(uintptr_t)&mtpage[0], (uint64_t)(uintptr_t)&mtpage[48], s);
	memcpy(&mtpage[48], s, (size_t)n2 * 4);
	int n3 = lse_stub_emit(make(LSE_CASP, 0, 3, 1, 1, 2, 4, 0), (uint64_t)(uintptr_t)&mtpage[0], (uint64_t)(uintptr_t)&mtpage[80], s);
	if (n3 <= 0) return 1;
	memcpy(&mtpage[80], s, (size_t)n3 * 4);
	sync_code(mtpage, &mtpage[80 + n3]);
	pair[0] = pair[1] = 0;
	counter = 0;
	mt_iters = iters;
	pthread_t t[16];
	for (int i = 0; i < threads; i++) pthread_create(&t[i], 0, mt_worker, 0);
	for (int i = 0; i < threads; i++) pthread_join(t[i], 0);
	uint64_t want = 2ull * (uint64_t)threads * (uint64_t)iters;
	printf("multithread: %d threads x %ld ldaddal + %ld casal increments: counter %llu, want %llu: %s\n", threads, iters,
	       iters, (unsigned long long)counter, (unsigned long long)want, counter == want ? "EXACT" : "LOST UPDATES");
	uint64_t pw = (uint64_t)threads * (uint64_t)iters;
	int pok = pair[0] == pw && pair[1] == 3 * pw;
	printf("multithread: %d threads x %ld caspal pair increments (+1, +3): pair %llu/%llu, want %llu/%llu: %s\n", threads,
	       iters, (unsigned long long)pair[0], (unsigned long long)pair[1], (unsigned long long)pw,
	       (unsigned long long)(3 * pw), pok ? "EXACT" : "LOST OR TORN UPDATES");
	fflush(stdout);
	return counter != want || !pok;
}

/* one random CASP case (W or X pair, any ordering, registers as the encoding allows) against the model */
static int casp_case(long *fails)
{
	int size = rnd() & 1 ? 3 : 2, acq = (int)(rnd() & 1), rel = (int)(rnd() & 1);
	uint32_t rs, rt, rn;
	do { rs = (uint32_t)(rnd() % 9) * 2; rt = (uint32_t)(rnd() % 9) * 2; rn = (uint32_t)(rnd() % 18); }
	while (rn == rs || rn == rs + 1 || rn == rt || rn == rt + 1);
	uint32_t w = make(LSE_CASP, 0, size, acq, rel, rs, rt, rn);
	if (prepare(w) < 0) { printf("emit failed %08x\n", w); (*fails)++; return 0; }
	struct ctx in, out;
	for (int r = 0; r < 31; r++) in.x[r] = rnd();
	in.nzcv = (rnd() & 0xf) << 28;
	uint64_t mask = size == 3 ? ~0ull : 0xffffffffull;
	unsigned esz = size == 3 ? 8 : 4, off = size == 3 ? 0 : (unsigned)(rnd() & 1) * 8;
	mem[0] = rnd(); mem[1] = rnd(); mem[2] = rnd();
	uint8_t *addr = (uint8_t *)mem + off;
	uint64_t o0 = 0, o1 = 0;
	memcpy(&o0, addr, esz);
	memcpy(&o1, addr + esz, esz);
	if (rnd() & 1) {				/* half the cases compare equal */
		in.x[rs] = o0 | (rnd() & ~mask);
		in.x[rs + 1] = o1 | (rnd() & ~mask);
	}
	in.x[rn] = (uint64_t)(uintptr_t)addr;
	if (rn == rs || rn == rs + 1 || rn == rt || rn == rt + 1) return 0;
	struct ctx exp = in;
	uint64_t s0 = in.x[rs] & mask, s1 = in.x[rs + 1] & mask, t0 = in.x[rt] & mask, t1 = in.x[rt + 1] & mask;
	int eq = o0 == s0 && o1 == s1;
	uint64_t m[3] = { mem[0], mem[1], mem[2] };
	if (eq) {
		memcpy((uint8_t *)m + off, &t0, esz);
		memcpy((uint8_t *)m + off + esz, &t1, esz);
	}
	exp.x[rs] = o0, exp.x[rs + 1] = o1;
	out = in;
	run_stub(&out, (uint64_t)(uintptr_t)&page[16]);
	int bad = mem[0] != m[0] || mem[1] != m[1] || mem[2] != m[2] || out.nzcv != in.nzcv;
	for (int r = 0; r <= 25; r++)
		if (r != 18 && out.x[r] != exp.x[r]) bad = 1;
	if (bad) {
		if (*fails < 10) {
			printf("FAIL casp %08x size %d acq %d rel %d rs %u rt %u rn %u eq %d\n", w, size, acq, rel, rs, rt, rn, eq);
			for (int r = 0; r <= 25; r++)
				if (r != 18 && out.x[r] != exp.x[r])
					printf("  x%d = %016llx want %016llx\n", r, (unsigned long long)out.x[r], (unsigned long long)exp.x[r]);
		}
		(*fails)++;
	}
	casp_eq += eq;
	return 1;
}

static int main_(int argc, char **argv, char **envp)
{
	(void)envp;
	long cases = argc > 1 ? atol(argv[1]) : 200000, fails = 0, done = 0;
	page = mmap(0, 4096, PROT_READ | PROT_WRITE | PROT_EXEC, MAP_PRIVATE | MAP_ANONYMOUS, -1, 0);
	if (page == MAP_FAILED) { perror("mmap rwx"); return 1; }
	page[1] = 0xd61f0000u | 26u << 5;	/* br x26 */
	for (long t = 0; t < cases; t++) {
		int kind = (int)(rnd() % 4) + 1, op = 0;
		if (kind == 4) {
			if (casp_case(&fails)) done++;
			continue;
		}
		if (kind == LSE_LDOP) op = (int)(rnd() % 4);
		if (kind == LSE_SWP) op = 8;
		int size = (int)(rnd() % 4), acq = (int)(rnd() & 1), rel = (int)(rnd() & 1);
		uint32_t rs, rt, rn;
		do { rs = (uint32_t)(rnd() % 18); rt = (uint32_t)(rnd() % 19); rn = (uint32_t)(rnd() % 18); }
		while (rs == rn || rt == rn || (rt == 18 && kind == LSE_CAS));
		if (rt == 18) rt = 31;			/* st<op> alias / store of zero */
		uint32_t w = make(kind, op, size, acq, rel, rs, rt, rn);
		if (prepare(w) < 0) { printf("emit failed %08x\n", w); fails++; continue; }
		struct ctx in, out;
		for (int r = 0; r < 31; r++) in.x[r] = rnd();
		in.nzcv = (rnd() & 0xf) << 28;
		unsigned sz = 1u << size, off = (unsigned)(rnd() % (8 / sz)) * sz;
		mem[0] = rnd(); mem[1] = rnd();
		uint8_t *addr = (uint8_t *)mem + off;
		in.x[rn] = (uint64_t)(uintptr_t)addr;
		uint64_t mask = size == 3 ? ~0ull : (1ull << (8 * sz)) - 1;
		uint64_t old = 0;
		memcpy(&old, addr, sz);
		uint64_t mem0 = mem[0], mem1 = mem[1];
		/* model */
		struct ctx exp = in;
		uint64_t rsv = in.x[rs] & mask, newv = old;
		uint64_t rtv = rt == 31 ? 0 : in.x[rt] & mask;
		if (kind == LSE_LDOP) newv = op == 0 ? old + rsv : op == 1 ? old & ~rsv : op == 2 ? old ^ rsv : old | rsv;
		if (kind == LSE_SWP) newv = rsv;
		if (kind == LSE_CAS) newv = old == rsv ? rtv : old;
		newv &= mask;
		if (kind == LSE_CAS) exp.x[rs] = old;
		else if (rt != 31) exp.x[rt] = old;
		uint64_t expmem0 = mem0, expmem1 = mem1;
		memcpy((uint8_t *)&expmem0 + off, &newv, sz);
		out = in;
		run_stub(&out, (uint64_t)(uintptr_t)&page[16]);
		int bad = mem[0] != expmem0 || mem[1] != expmem1 || out.nzcv != in.nzcv;
		for (int r = 0; r <= 25; r++)
			if (r != 18 && out.x[r] != exp.x[r]) bad = 1;
		done++;
		if (bad) {
			if (fails < 10) {
				printf("FAIL %08x kind %d op %d size %d acq %d rel %d rs %u rt %u rn %u\n", w, kind, op, size, acq, rel, rs, rt, rn);
				printf("  mem %016llx want %016llx; nzcv %llx want %llx\n", (unsigned long long)mem[0],
				       (unsigned long long)expmem0, (unsigned long long)out.nzcv, (unsigned long long)in.nzcv);
				for (int r = 0; r <= 25; r++)
					if (r != 18 && out.x[r] != exp.x[r])
						printf("  x%d = %016llx want %016llx\n", r, (unsigned long long)out.x[r], (unsigned long long)exp.x[r]);
			}
			fails++;
		}
	}
	printf("single-thread: %ld cases, %ld failures (CASP cases that compared equal: %ld)\n", done, fails, casp_eq);
	fflush(stdout);
	fails += mt_test(8, 200000);
	return fails != 0;
}

#ifdef LSE_TEST_GLIBC
/* static glibc build (boot #38): aarch64-linux-gnu-gcc -O2 -static -pthread -DLSE_TEST_GLIBC lse_stub_test.c */
int main(int argc, char **argv, char **envp) { return main_(argc, argv, envp); }
#else
/* bionic start-up as in the other TWRP probes: the dynamic linker jumps to _start with sp at argc */
extern void __libc_init(void *raw_args, void (*onexit)(void), int (*slingshot)(int, char **, char **), const void *structors);
__attribute__((used)) static void start_c(void *raw_args)
{
	static void *structors[6];
	__libc_init(raw_args, 0, main_, structors);
}
__asm__(".text\n.globl _start\n.type _start,%function\n_start:\n"
	"mov x29, #0\nmov x30, #0\nmov x0, sp\nb start_c\n");
#endif
