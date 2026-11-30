/*
 * pac_rewrite: stage 1 of iOS 27 on ARMv8.0 (Nokia 6.1 Plus): remove pointer authentication from a COPY of the
 * dyld shared cache, same length, in the code ranges listed by dsc_code_ranges.py (stdin: "file offset size image";
 * the files named there must be the copies to patch).
 *
 * Nothing is ever signed on this hardware (stage 3: the kernel maps the cache's auth pointers unsigned), so:
 *   retaa/retab              -> ret
 *   braa/brab/braaz/brabz Xn -> br Xn          blraa/blrab/blraaz/blrabz Xn -> blr Xn
*   pac-, aut-, xpac- (register forms, data-processing 1 source opcode2 = 00001) -> nop
 *   pacga Xd, Xn, Xm         -> eor Xd, Xn, Xm  (deterministic stand-in for the generic MAC; sites logged)
 *   ldraa/ldrab Xt, [Xn, #imm]  -> ldr Xt, [Xn, #imm] when imm >= 0 and no writeback; others listed, unchanged
 * HINT-space pac/aut (pacibsp, autibsp, ...) execute as NOP on ARMv8.0 and are left alone.
 * Encodings: Arm ARM A64 (FEAT_PAuth). Output: counts, and every unhandled site as "file offset word image".
 *   cc -O2 -o pac_rewrite pac_rewrite.c && pac_rewrite < ranges.txt > report.txt
 */
#include <stdio.h>
#include <stdlib.h>
#include <stdint.h>
#include <string.h>
#include <fcntl.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <unistd.h>

#define NOP 0xd503201fu
#define RET 0xd65f03c0u

static long n_ret, n_br, n_blr, n_pacreg, n_pacga, n_ldra_ok, n_ldra_left, n_eret;

static uint32_t rewrite(uint32_t w, int *left)
{
	*left = 0;
	if ((w | 0x400) == 0xd65f0fff) { n_ret++; return RET; }				/* retaa / retab */
	if ((w | 0x400) == 0xd69f0fff) { n_eret++; *left = 1; return w; }		/* eretaa/b: not in userland */
	uint32_t rn = (w >> 5) & 31;
	/* braaz/brabz = d61f081f | M<<10 | Rn<<5; braa/brab = d71f0800 | M<<10 | Rn<<5 | Rm (same for blr with bit 21) */
	if ((w & 0xfffff81f) == 0xd61f081f || (w & 0xfffff800) == 0xd71f0800) { n_br++; return 0xd61f0000u | rn << 5; }
	if ((w & 0xfffff81f) == 0xd63f081f || (w & 0xfffff800) == 0xd73f0800) {	/* blraaz/blrabz, blraa/blrab */
		n_blr++;
		return 0xd63f0000u | rn << 5;
	}
	if ((w & 0xffff0000) == 0xdac10000) {						/* pac/aut/xpac register forms (op 0..17) */
		uint32_t op = (w >> 10) & 63;
		if (op <= 17) { n_pacreg++; return NOP; }
		*left = 1;
		return w;
	}
	if ((w & 0xffe0fc00) == 0x9ac03000) {						/* pacga Xd, Xn, Xm */
		n_pacga++;
		uint32_t rd = w & 31, rm = (w >> 16) & 31;
		return 0xca000000u | rm << 16 | rn << 5 | rd;				/* eor Xd, Xn, Xm */
	}
	if ((w & 0xff200400) == 0xf8200400) {						/* ldraa/ldrab */
		int s = (w >> 22) & 1, wb = (w >> 11) & 1;
		uint32_t imm9 = (w >> 12) & 0x1ff, rt = w & 31;
		int32_t simm = (int32_t)((s << 9 | imm9) << 22) >> 22;		/* 10-bit signed, scaled by 8 */
		if (!wb && simm >= 0 && simm < 4096) {
			n_ldra_ok++;
			return 0xf9400000u | (uint32_t)simm << 10 | rn << 5 | rt;	/* ldr Xt, [Xn, #simm*8] */
		}
		n_ldra_left++;
		*left = 1;
		return w;
	}
	return w;
}

int main(void)
{
	char path[512], name[512], cur[512] = "";
	long long off, size;
	int fd = -1;
	uint8_t *map = 0;
	size_t mlen = 0;
	long words = 0, changed = 0;
	while (scanf("%511s %lld %lld %511[^\n]", path, &off, &size, name) == 4) {
		if (strcmp(path, cur)) {
			if (map) { msync(map, mlen, MS_SYNC); munmap(map, mlen); }
			if (fd >= 0) close(fd);
			fd = open(path, O_RDWR);
			if (fd < 0) { perror(path); return 1; }
			struct stat st;
			fstat(fd, &st);
			mlen = st.st_size;
			map = mmap(0, mlen, PROT_READ | PROT_WRITE, MAP_SHARED, fd, 0);
			if (map == MAP_FAILED) { perror("mmap"); return 1; }
			snprintf(cur, sizeof(cur), "%s", path);
		}
		uint32_t *p = (uint32_t *)(map + off);
		for (long long k = 0; k < size / 4; k++) {
			int left;
			uint32_t w = p[k], n = rewrite(w, &left);
			words++;
			if (n != w) { p[k] = n; changed++; }
			if (left)
				printf("LEFT %s %lld %08x %s\n", path, off + k * 4, w, name);
		}
	}
	if (map) { msync(map, mlen, MS_SYNC); munmap(map, mlen); }
	printf("words %ld changed %ld: ret %ld br %ld blr %ld pac/aut/xpac->nop %ld pacga->eor %ld ldraa->ldr %ld;"
	       " left unchanged: ldraa %ld eretaa %ld\n", words, changed, n_ret, n_br, n_blr, n_pacreg, n_pacga, n_ldra_ok,
	       n_ldra_left, n_eret);
	return 0;
}
