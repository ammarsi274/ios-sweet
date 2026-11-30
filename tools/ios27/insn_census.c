/*
 * insn_census: count A64 instructions an ARMv8.0 core (Cortex-A73/A53, the Nokia 6.1 Plus) cannot execute, in the
 * code ranges listed by dsc_code_ranges.py ("file offset size image" per line, read from stdin).
 * Encodings from the Arm ARM (A64 base + FEAT_PAuth, FEAT_LSE, FEAT_LRCPC, FEAT_JSCVT, FEAT_DotProd, FEAT_FlagM,
 * FEAT_FP16, FEAT_SHA3/SHA512). Counts are per class; also the top images by "must fix" count.
 *   cc -O2 -o insn_census insn_census.c && insn_census < ranges.txt
 */
#include <stdio.h>
#include <stdlib.h>
#include <stdint.h>
#include <string.h>
#include <fcntl.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <unistd.h>

enum { RETAx, ERETAx, BRAxZ, BRAx, LDRAx, PAC_REG, PACGA, HINT_PAC, LSE_CAS, LSE_CASP, LSE_LDOP, LDAPR, FJCVTZS,
       DOTPROD, FLAGM, FP16_SCALAR, SHA3_512, NCLS };
static const char *names[NCLS] = { "retaa/retab (UNDEF on v8.0)", "eretaa/eretab", "braaz/blraaz.. (UNDEF)",
	"braa/blraa.. (UNDEF)", "ldraa/ldrab (UNDEF)", "pac*/aut*/xpac* register form (UNDEF)", "pacga (UNDEF)",
	"pac/aut in HINT space (NOP on v8.0: ok)", "LSE cas* (UNDEF, emulated by 0902)", "LSE casp* (UNDEF)",
	"LSE ldadd/swp/st* (UNDEF, emulated by 0902)", "ldapr* RCpc (UNDEF)", "fjcvtzs (UNDEF)", "sdot/udot (UNDEF)",
	"cfinv/rmif/setf (UNDEF)", "FP16 scalar ftype=11 (mostly UNDEF; fcvt h<->s is v8.0)", "SHA3/SHA512 ce* (UNDEF)" };

static int classify(uint32_t w)
{
	if ((w | 0x400) == 0xd65f0fff) return RETAx;			/* d65f0bff / d65f0fff */
	if ((w | 0x400) == 0xd69f0fff) return ERETAx;
	if ((w & 0xfffff81f) == 0xd61f081f || (w & 0xfffff81f) == 0xd63f081f) return BRAxZ;	/* braaz/brabz/blraaz/blrabz */
	if ((w & 0xfffff800) == 0xd71f0800 || (w & 0xfffff800) == 0xd73f0800) return BRAx;
	if ((w & 0xff200400) == 0xf8200400) return LDRAx;
	if ((w & 0xffff0000) == 0xdac10000 && ((w >> 10) & 63) <= 17) return PAC_REG;	/* dp 1 source, opcode2 00001, op 0..17 */
	if ((w & 0xffe0fc00) == 0x9ac03000) return PACGA;
	if ((w & 0xfffffd1f) == 0xd503211f || (w & 0xffffff1f) == 0xd503231f || w == 0xd50320ff) return HINT_PAC;
	if ((w & 0x3fa07c00) == 0x08a07c00) return LSE_CAS;
	if ((w & 0xbfa07c00) == 0x08207c00) return LSE_CASP;
	if ((w & 0x3f200c00) == 0x38200000) return LSE_LDOP;
	if ((w & 0x3ffffc00) == 0x38bfc000) return LDAPR;
	if ((w & 0xfffffc00) == 0x1e7e0000) return FJCVTZS;
	if ((w & 0x9fe0fc00) == 0x0e809400 || (w & 0x9fc0f400) == 0x0f80e000) return DOTPROD;	/* size 10 in 23:22 */
	if (w == 0xd500401f || (w & 0xffe07c10) == 0xba000400 || (w & 0xffffbc1f) == 0x3a00080d) return FLAGM;
	if ((w & 0xffe00000) == 0x1ee00000 && (w & 0xfffe7c00) != 0x1ee24000) return FP16_SCALAR;	/* ftype 11; not fcvt from h */
	if ((w & 0xff000000) == 0xce000000) return SHA3_512;
	return -1;
}

struct img { char name[160]; long fix; };

int main(void)
{
	static long cnt[NCLS];
	long words = 0, nimg = 0;
	static struct img top[4096];
	char path[512], name[512];
	long long off, size;
	char cur[512] = "";
	int fd = -1;
	uint8_t *map = 0;
	size_t mlen = 0;
	while (scanf("%511s %lld %lld %511[^\n]", path, &off, &size, name) == 4) {
		if (strcmp(path, cur)) {
			if (map) munmap(map, mlen);
			if (fd >= 0) close(fd);
			fd = open(path, O_RDONLY);
			struct stat st;
			fstat(fd, &st);
			mlen = st.st_size;
			map = mmap(0, mlen, PROT_READ, MAP_PRIVATE, fd, 0);
			strcpy(cur, path);
		}
		long fix = 0;
		const uint32_t *p = (const uint32_t *)(map + off);
		for (long long k = 0; k < size / 4; k++) {
			int c = classify(p[k]);
			words++;
			if (c >= 0) {
				cnt[c]++;
				if (c != HINT_PAC) fix++;
			}
		}
		const char *b = strrchr(name, '/');
		b = b ? b + 1 : name;
		int j;
		for (j = 0; j < nimg && strcmp(top[j].name, b); j++)
			;
		if (j == nimg && nimg < 4096) {
			snprintf(top[nimg].name, sizeof(top[nimg].name), "%s", b);
			nimg++;
		}
		if (j < 4096) top[j].fix += fix;
	}
	printf("%ld instruction words in %ld images\n", words, nimg);
	long must = 0;
	for (int c = 0; c < NCLS; c++) {
		printf("%12ld  %s\n", cnt[c], names[c]);
		if (c != HINT_PAC) must += cnt[c];
	}
	printf("%12ld  total not executable on ARMv8.0 (%.3f %% of code)\n", must, 100.0 * must / words);
	for (int r = 0; r < 12; r++) {
		int bi = -1;
		for (int j = 0; j < nimg; j++)
			if (top[j].fix >= 0 && (bi < 0 || top[j].fix > top[bi].fix)) bi = j;
		if (bi < 0) break;
		printf("   top %2d: %8ld  %s\n", r + 1, top[bi].fix, top[bi].name);
		top[bi].fix = -1;
	}
	return 0;
}
