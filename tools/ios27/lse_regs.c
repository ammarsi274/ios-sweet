/*
 * lse_regs: milestone 2 step 2. For every FEAT_LSE atomic in the listed code ranges (stdin from dsc_code_ranges.py,
 * filtered to the images named in argv), find the scratch registers and flags that are dead right after it, by a
 * conservative forward scan (A64 decode of read/write sets; Arm ARM encodings):
 *   - a register written before it is read is dead; x18 (platform), x29, sp never used;
 *   - bl/blr: reads x0-x8, then x9-x17 count as dead if not read yet (caller-saved), flags dead;
 *   - ret: x9-x17 and flags dead; callee-saved stay live;
 *   - any other branch, an exclusive/atomic, SIMD/FP or unknown encoding: stop, the rest stays live.
 * Output: how many sites have >= 3 / 2 / 1 / 0 dead scratch registers, flags dead or not, per class and image.
 *   cc -O2 -o lse_regs lse_regs.c && lse_regs IMAGE... < ranges.txt
 */
#include <stdio.h>
#include <stdlib.h>
#include <stdint.h>
#include <string.h>
#include <fcntl.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <unistd.h>

#define R(n) (1u << (n))
#define SCRATCH_OK (0x3ffffu | 0x1ff80000u | R(30))	/* x0-x17, x19-x28, x30 */

struct eff { uint32_t rd, wr; int frd, fwr, stop, call, ret; };

static void reg(uint32_t *s, uint32_t r) { if (r != 31) *s |= R(r); }

static struct eff decode(uint32_t w)
{
	struct eff e = { 0, 0, 0, 0, 0, 0, 0 };
	uint32_t rd = w & 31, rn = (w >> 5) & 31, rm = (w >> 16) & 31, ra = (w >> 10) & 31;
	if (w == 0xd503201f || (w & 0xfffff01f) == 0xd503201f) return e;		/* nop / hints (incl. pacibsp) */
	if ((w & 0xfffffc1f) == 0xd65f0000 || w == 0xd65f03c0) { e.ret = 1; reg(&e.rd, rn); return e; }	/* ret */
	if ((w & 0xfc000000) == 0x94000000) { e.call = 1; return e; }			/* bl */
	if ((w & 0xfffffc1f) == 0xd63f0000) { e.call = 1; reg(&e.rd, rn); return e; }	/* blr */
	if ((w & 0x1f000000) == 0x11000000 && (w & 0x60000000) != 0x60000000 + 0) {	/* add/sub imm (op x 0 10001) */
	}
	if ((w & 0x1f800000) == 0x11000000) {						/* add/sub immediate */
		int s = (w >> 29) & 1;
		reg(&e.rd, rn); reg(&e.wr, rd); e.fwr = s; return e;
	}
	if ((w & 0x1f800000) == 0x12000000) {						/* logical immediate */
		int ands = ((w >> 29) & 3) == 3;
		reg(&e.rd, rn); reg(&e.wr, rd); e.fwr = ands; return e;
	}
	if ((w & 0x1f800000) == 0x12800000) {						/* movn/movz/movk */
		if (((w >> 29) & 3) == 3) reg(&e.rd, rd);
		reg(&e.wr, rd); return e;
	}
	if ((w & 0x1f000000) == 0x10000000) { reg(&e.wr, rd); return e; }		/* adr/adrp */
	if ((w & 0x1f800000) == 0x13000000) {						/* bitfield */
		if (((w >> 29) & 3) == 1) reg(&e.rd, rd);				/* bfm reads rd */
		reg(&e.rd, rn); reg(&e.wr, rd); return e;
	}
	if ((w & 0x1f800000) == 0x13800000) { reg(&e.rd, rn); reg(&e.rd, rm); reg(&e.wr, rd); return e; }	/* extr */
	if ((w & 0x1f000000) == 0x0a000000) {						/* logical shifted register */
		reg(&e.rd, rn); reg(&e.rd, rm); reg(&e.wr, rd); e.fwr = ((w >> 29) & 3) == 3; return e;
	}
	if ((w & 0x1f000000) == 0x0b000000) {						/* add/sub shifted/extended */
		reg(&e.rd, rn); reg(&e.rd, rm); reg(&e.wr, rd); e.fwr = (w >> 29) & 1; return e;
	}
	if ((w & 0x1fe00000) == 0x1a000000) {						/* adc/sbc */
		reg(&e.rd, rn); reg(&e.rd, rm); reg(&e.wr, rd); e.frd = 1; e.fwr = (w >> 29) & 1; return e;
	}
	if ((w & 0x1fe00000) == 0x1a400000) {						/* ccmp/ccmn */
		reg(&e.rd, rn); if (!((w >> 11) & 1)) reg(&e.rd, rm); e.frd = 1; e.fwr = 1; return e;
	}
	if ((w & 0x1fe00000) == 0x1a800000) {						/* csel/csinc/csinv/csneg */
		reg(&e.rd, rn); reg(&e.rd, rm); reg(&e.wr, rd); e.frd = 1; return e;
	}
	if ((w & 0x5fe00000) == 0x1ac00000) {						/* data-processing 1/2 source */
		reg(&e.rd, rn); if (!((w >> 30) & 1)) reg(&e.rd, rm); reg(&e.wr, rd); return e;
	}
	if ((w & 0x1f000000) == 0x1b000000) {						/* data-processing 3 source */
		reg(&e.rd, rn); reg(&e.rd, rm); reg(&e.rd, ra); reg(&e.wr, rd); return e;
	}
	if ((w & 0x3b000000) == 0x39000000 || (w & 0x3b200000) == 0x38000000 || (w & 0x3b200c00) == 0x38200800) {
		/* load/store register: unsigned imm | unscaled/pre/post | register offset */
		int v = (w >> 26) & 1, opc = (w >> 22) & 3, size = w >> 30;
		int load = opc != 0, prfm = (size == 3 && opc == 2 && !v);
		reg(&e.rd, rn);
		if ((w & 0x3b200c00) == 0x38200800) reg(&e.rd, rm);
		else if ((w & 0x3b000000) == 0x38000000 && ((w >> 10) & 1)) reg(&e.wr, rn);	/* pre/post writeback */
		if (!v && !prfm) { if (load) reg(&e.wr, rd); else reg(&e.rd, rd); }
		return e;
	}
	if ((w & 0x3a000000) == 0x28000000) {						/* load/store pair */
		int v = (w >> 26) & 1, load = (w >> 22) & 1, rt2 = ra;
		reg(&e.rd, rn);
		if (((w >> 23) & 3) == 1 || ((w >> 23) & 3) == 3) reg(&e.wr, rn);		/* post / pre index */
		if (!v) { if (load) { reg(&e.wr, rd); reg(&e.wr, rt2); } else { reg(&e.rd, rd); reg(&e.rd, rt2); } }
		return e;
	}
	if ((w & 0x3b000000) == 0x18000000) { if (!((w >> 26) & 1)) reg(&e.wr, rd); return e; }	/* ldr literal */
	if ((w & 0xfff00000) == 0xd5300000) { reg(&e.wr, rd); return e; }		/* mrs */
	if ((w & 0xfff00000) == 0xd5100000) { reg(&e.rd, rd); return e; }		/* msr */
	e.stop = 1;									/* branches, exclusives, SIMD/FP, unknown */
	return e;
}

struct img { char name[120]; long sites, d3, d2, d1, d0, fdead; };

int main(int argc, char **argv)
{
	static struct img im[64];
	int ni = 0;
	char path[512], name[512], cur[512] = "";
	long long off, size;
	int fd = -1;
	uint8_t *map = 0;
	size_t mlen = 0;
	long hist[8] = { 0 }, fdead_all = 0, sites = 0;
	while (scanf("%511s %lld %lld %511[^\n]", path, &off, &size, name) == 4) {
		const char *b = strrchr(name, '/');
		b = b ? b + 1 : name;
		int want = -1;
		for (int a = 1; a < argc; a++)
			if (!strcmp(argv[a], b)) want = a;
		if (want < 0) continue;
		int j;
		for (j = 0; j < ni && strcmp(im[j].name, b); j++)
			;
		if (j == ni) snprintf(im[ni++].name, 120, "%s", b);
		if (strcmp(path, cur)) {
			if (map) munmap(map, mlen);
			if (fd >= 0) close(fd);
			fd = open(path, O_RDONLY);
			struct stat st;
			fstat(fd, &st);
			mlen = st.st_size;
			map = mmap(0, mlen, PROT_READ, MAP_PRIVATE, fd, 0);
			snprintf(cur, sizeof(cur), "%s", path);
		}
		const uint32_t *p = (const uint32_t *)(map + off);
		long n = size / 4;
		for (long k = 0; k < n; k++) {
			uint32_t w = p[k];
			int lse = (w & 0x3fa07c00) == 0x08a07c00 || (w & 0xbfa07c00) == 0x08207c00 || (w & 0x3f200c00) == 0x38200000;
			if (!lse) continue;
			uint32_t used = R((w >> 16) & 31) | R((w >> 5) & 31) | R(w & 31);	/* rs, rn, rt */
			uint32_t dead = 0, read = 0, decided = 0;
			int fdec = 0, fdead = 0;
			for (long q = k + 1; q < n && q < k + 65; q++) {
				struct eff e = decode(p[q]);
				if (e.call) {
					read |= 0x1ffu & ~decided;			/* args x0-x8 */
					decided |= 0x1ffu;
					dead |= 0x3fe00u & ~decided;			/* x9-x17 */
					decided |= 0x3fe00u;
					if (!fdec) { fdec = 1; fdead = 1; }
					uint32_t lr = R(30);
					if (!(decided & lr)) { dead |= lr; decided |= lr; }
					continue;
				}
				if (e.ret) {
					read |= e.rd & ~decided; decided |= e.rd;
					dead |= 0x3fe00u & ~decided; decided |= 0x3fe00u;
					if (!fdec) { fdec = 1; fdead = 1; }
					break;
				}
				if (e.stop) break;
				read |= e.rd & ~decided;
				decided |= e.rd;
				if (e.frd && !fdec) { fdec = 1; fdead = 0; }
				dead |= e.wr & ~decided;
				decided |= e.wr;
				if (e.fwr && !fdec) { fdec = 1; fdead = 1; }
			}
			dead &= SCRATCH_OK & ~used;
			int c = __builtin_popcount(dead);
			int bucket = c >= 3 ? 3 : c;
			hist[bucket]++;
			sites++;
			fdead_all += fdead;
			im[j].sites++;
			im[j].fdead += fdead;
			if (bucket == 3) im[j].d3++; else if (bucket == 2) im[j].d2++; else if (bucket == 1) im[j].d1++; else im[j].d0++;
		}
	}
	printf("%ld hot LSE sites: >=3 dead scratch regs %ld, 2: %ld, 1: %ld, 0: %ld; flags dead at %ld\n", sites, hist[3],
	       hist[2], hist[1], hist[0], fdead_all);
	printf("%-28s %6s %6s %6s %6s %6s %6s\n", "image", "sites", ">=3", "2", "1", "0", "flagsdead");
	for (int j = 0; j < ni; j++)
		printf("%-28s %6ld %6ld %6ld %6ld %6ld %6ld\n", im[j].name, im[j].sites, im[j].d3, im[j].d2, im[j].d1, im[j].d0,
		       im[j].fdead);
	return 0;
}
