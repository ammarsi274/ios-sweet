/*
 * macho_rewrite: milestone 4 of iOS 27 on ARMv8.0 (Nokia 6.1 Plus): the pointer-authentication rewrite of
 * pac_rewrite.c + ldra_fix.c, applied to standalone Mach-O files (everything outside the dyld shared cache),
 * then the code-signature page hashes recomputed, like cs_rehash.py does for the cache.
 *
 *   macho_rewrite [-w] < paths.txt > report.txt        (one path per line; without -w nothing is written)
 *
 * Per file: thin Mach-O 64 or fat (32/64-bit fat headers). Only CPU_TYPE_ARM64 slices are looked at; arm64e
 * (subtype 2) slices are rewritten, plain arm64 slices only counted. Code = every section with
 * S_ATTR_PURE_INSTRUCTIONS or S_ATTR_SOME_INSTRUCTIONS; LC_DATA_IN_CODE ranges are skipped.
 * Rewrites (same length, Arm ARM A64 encodings, as in pac_rewrite.c):
 *   retaa/retab -> ret; braa/brab/braaz/brabz -> br; blraa/blrab/blraaz/blrabz -> blr;
 *   pac/aut/xpac register forms -> nop; pacga Xd,Xn,Xm -> eor Xd,Xn,Xm;
 *   ldraa/ldrab: imm >= 0, no writeback -> ldr; writeback within +-256 -> ldr pre-index; negative within -256 -> ldur;
 *   other ldra and eretaa/b are left and listed;
 *   ldapr (RCPC, ARMv8.3; dyld has 12) -> ldar (acquire RCsc, stronger than RCpc: same results, no kernel trap).
 *   RCPC2 ldapur/stlur (v8.4) are listed as RCPC2 lines (the kernel does not emulate them).
 * HINT-space pac/aut (pacibsp, autibsp, ...) are NOPs on ARMv8.0 and stay. LSE atomics are counted, not changed
 * (the kernel emulates them; drg_lse_emul.c counts traps per PC).
 * Signature: LC_CODE_SIGNATURE -> SuperBlob 0xfade0cc0 -> every CodeDirectory 0xfade0c02: each code page hash
 * over the slice's bytes [page*size, min(+size, codeLimit)) is recomputed (sha1, sha256, sha256-truncated, sha384).
 * Output lines:
 *   FILE slice <cpusub> words <n> changed <n> lse <n> ldra_left <n> eret <n> pages <n> rehashed <n>\t<path>
 *   LEFT <path> +0x<off> <word>          SKIP <path> <reason>
 *   TOTAL ...
 * Build: cc -O2 -o macho_rewrite macho_rewrite.c -lcrypto
 */
#include <errno.h>
#include <fcntl.h>
#include <openssl/evp.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <unistd.h>

#define NOP 0xd503201fu
#define RET 0xd65f03c0u

static long t_files, t_slices, t_arm64, t_words, t_changed, t_lse, t_ldra_left, t_eret, t_pages, t_rehash, t_skip;
static long n_ret, n_br, n_blr, n_pacreg, n_pacga, n_ldra, n_ldapr, t_rcpc2;
static int wr;

static uint32_t be32(const uint8_t *p) { return (uint32_t)p[0] << 24 | p[1] << 16 | p[2] << 8 | p[3]; }
static uint64_t be64(const uint8_t *p) { return (uint64_t)be32(p) << 32 | be32(p + 4); }
static uint32_t le32(const uint8_t *p) { uint32_t v; memcpy(&v, p, 4); return v; }

/* returns the new word; *left = 1 for an authenticated form that could not be rewritten */
static uint32_t rewrite(uint32_t w, int *left, int *eret)
{
	*left = *eret = 0;
	if ((w | 0x400) == 0xd65f0fff) { n_ret++; return RET; }			/* retaa / retab */
	if ((w | 0x400) == 0xd69f0fff) { *eret = 1; return w; }			/* eretaa / eretab */
	uint32_t rn = (w >> 5) & 31;
	if ((w & 0xfffff81f) == 0xd61f081f || (w & 0xfffff800) == 0xd71f0800) { n_br++; return 0xd61f0000u | rn << 5; }
	if ((w & 0xfffff81f) == 0xd63f081f || (w & 0xfffff800) == 0xd73f0800) { n_blr++; return 0xd63f0000u | rn << 5; }
	if ((w & 0xffff0000) == 0xdac10000) {
		uint32_t op = (w >> 10) & 63;
		if (op <= 17) { n_pacreg++; return NOP; }
		return w;
	}
	if ((w & 0xffe0fc00) == 0x9ac03000) {						/* pacga */
		n_pacga++;
		return 0xca000000u | ((w >> 16) & 31) << 16 | rn << 5 | (w & 31);
	}
	if ((w & 0x3ffffc00) == 0x38bfc000) {						/* ldapr (RCPC, v8.3) */
		n_ldapr++;
		return (w & 0xc00003ffu) | 0x08dffc00u;					/* ldar: same size/regs, RCsc >= RCpc */
	}
	if ((w & 0xff200400) == 0xf8200400) {						/* ldraa / ldrab */
		int s = (w >> 22) & 1, wb = (w >> 11) & 1;
		uint32_t imm9 = (w >> 12) & 0x1ff, rt = w & 31;
		int32_t simm = (int32_t)((uint32_t)(s << 9 | imm9) << 22) >> 22, o = simm * 8;
		if (!wb && o >= 0) { n_ldra++; return 0xf9400000u | (uint32_t)simm << 10 | rn << 5 | rt; }
		if (wb && o >= -256 && o <= 255) { n_ldra++; return 0xf8400c00u | ((uint32_t)o & 0x1ff) << 12 | rn << 5 | rt; }
		if (!wb && o < 0 && o >= -256) { n_ldra++; return 0xf8400000u | ((uint32_t)o & 0x1ff) << 12 | rn << 5 | rt; }
		*left = 1;
		return w;
	}
	return w;
}

static int is_lse(uint32_t w)
{
	if ((w & 0x3ffffc00) == 0x38bfc000)			/* ldapr: rewritten to ldar, not LSE */
		return 0;
	return (w & 0x3fa07c00) == 0x08a07c00 ||		/* cas* */
	       (w & 0xbfa07c00) == 0x08207c00 ||		/* casp* */
	       (w & 0x3f200c00) == 0x38200000;			/* ld<op>/st<op>/swp */
}

/* RCPC2 (v8.4) ldapur / stlur (all sizes): size 011001 opc 0 imm9 00 Rn Rt; counted, not emulated by the kernel */
static int is_rcpc2(uint32_t w) { return (w & 0x3f200c00) == 0x19000000; }

struct dic { uint32_t off, len; };

static const EVP_MD *md_for(int type, int *n)
{
	switch (type) {
	case 1: *n = 20; return EVP_sha1();
	case 2: *n = 32; return EVP_sha256();
	case 3: *n = 20; return EVP_sha256();
	case 4: *n = 48; return EVP_sha384();
	}
	return 0;
}

/* recompute the code page hashes of every CodeDirectory; returns pages, adds mismatches to *re */
static long rehash(const char *path, uint8_t *s, uint64_t ssize, uint32_t so, uint32_t sz, long *re)
{
	long pages = 0;
	if ((uint64_t)so + sz > ssize || sz < 12 || be32(s + so) != 0xfade0cc0) {
		printf("SKIP %s bad signature blob\n", path);
		return -1;
	}
	uint32_t count = be32(s + so + 8);
	for (uint32_t i = 0; i < count && 12 + 8 * (i + 1) <= sz; i++) {
		uint32_t off = be32(s + so + 12 + 8 * i + 4);
		uint8_t *cd = s + so + off;
		if (off + 44 > sz || be32(cd) != 0xfade0c02)
			continue;
		uint32_t version = be32(cd + 8), hoff = be32(cd + 16), ncode = be32(cd + 28);
		uint64_t climit = be32(cd + 32);
		int hsize = cd[36], htype = cd[37], pshift = cd[39], n;
		if (version >= 0x20300 && be64(cd + 0x38))
			climit = be64(cd + 0x38);
		const EVP_MD *md = md_for(htype, &n);
		if (!md || n != hsize || climit > ssize) {
			printf("SKIP %s cd type %d size %d limit %llu\n", path, htype, hsize, (unsigned long long)climit);
			return -1;
		}
		uint64_t psz = pshift ? (uint64_t)1 << pshift : climit;
		for (uint32_t k = 0; k < ncode; k++) {
			uint64_t a = k * psz, b = a + psz < climit ? a + psz : climit;
			uint8_t h[64];
			unsigned hl;
			EVP_Digest(s + a, b - a, h, &hl, md, 0);
			uint8_t *slot = cd + hoff + (uint64_t)k * n;
			if (memcmp(slot, h, n)) {
				(*re)++;
				if (wr)
					memcpy(slot, h, n);
			}
			pages++;
		}
	}
	return pages;
}

static void slice(const char *path, uint8_t *s, uint64_t ssize)
{
	if (ssize < 32 || le32(s) != 0xfeedfacf) {
		printf("SKIP %s slice not mach-o 64\n", path);
		t_skip++;
		return;
	}
	uint32_t cpu = le32(s + 4), sub = le32(s + 8) & 0xff, ncmds = le32(s + 16), sizeofcmds = le32(s + 20);
	if (cpu != 0x0100000c)
		return;
	int e = sub == 2;
	t_slices++;
	if (!e)
		t_arm64++;
	struct { uint64_t off, size; } code[256];
	int ncode = 0;
	struct dic d[1];
	uint32_t dic_off = 0, dic_size = 0, sig_off = 0, sig_size = 0;
	(void)d;
	uint8_t *lc = s + 32, *end = s + 32 + sizeofcmds;
	if (end > s + ssize) {
		printf("SKIP %s load commands past end\n", path);
		t_skip++;
		return;
	}
	for (uint32_t i = 0; i < ncmds && lc + 8 <= end; i++) {
		uint32_t cmd = le32(lc), csz = le32(lc + 4);
		if (csz < 8 || lc + csz > end)
			break;
		if (cmd == 0x19) {								/* LC_SEGMENT_64 */
			uint32_t nsect = le32(lc + 64);
			for (uint32_t j = 0; j < nsect; j++) {
				uint8_t *sec = lc + 72 + 80 * j;
				if (sec + 80 > lc + csz)
					break;
				uint64_t size;
				memcpy(&size, sec + 40, 8);
				uint32_t off = le32(sec + 48), flags = le32(sec + 64), type = flags & 0xff;
				if ((flags & 0x80000400) && size && off && type != 1 && type != 0xc && ncode < 256 &&
				    off + size <= ssize) {
					code[ncode].off = off;
					code[ncode].size = size;
					ncode++;
				}
			}
		} else if (cmd == 0x29) {							/* LC_DATA_IN_CODE */
			dic_off = le32(lc + 8);
			dic_size = le32(lc + 12);
		} else if (cmd == 0x1d) {							/* LC_CODE_SIGNATURE */
			sig_off = le32(lc + 8);
			sig_size = le32(lc + 12);
		}
		lc += csz;
	}
	long words = 0, changed = 0, lse = 0, left = 0, eret = 0, pages = 0, re = 0;
	for (int c = 0; c < ncode; c++) {
		uint32_t *p = (uint32_t *)(s + code[c].off);
		for (uint64_t k = 0; k < code[c].size / 4; k++) {
			uint64_t fo = code[c].off + k * 4;
			int in_data = 0;
			for (uint32_t q = 0; dic_size && q + 8 <= dic_size && dic_off + q + 8 <= ssize; q += 8) {
				uint32_t o = le32(s + dic_off + q);
				uint32_t l = le32(s + dic_off + q + 4) & 0xffff;
				if (fo >= o && fo < (uint64_t)o + l) { in_data = 1; break; }
			}
			if (in_data)
				continue;
			uint32_t w = p[k];
			words++;
			if (is_lse(w))
				lse++;
			if (is_rcpc2(w)) {
				t_rcpc2++;
				printf("RCPC2 +0x%llx %08x\t%s\n", (unsigned long long)fo, w, path);
			}
			if (!e)
				continue;
			int lf, er;
			uint32_t n = rewrite(w, &lf, &er);
			if (lf) { left++; printf("LEFT %s +0x%llx %08x\n", path, (unsigned long long)fo, w); }
			if (er) { eret++; printf("LEFT %s +0x%llx %08x eret\n", path, (unsigned long long)fo, w); }
			if (n != w) {
				changed++;
				if (wr)
					p[k] = n;
			}
		}
	}
	if (e && sig_size)
		pages = rehash(path, s, ssize, sig_off, sig_size, &re);
	printf("FILE slice %s words %ld changed %ld lse %ld ldra_left %ld eret %ld pages %ld rehashed %ld%s\t%s\n",
	       e ? "arm64e" : "arm64", words, changed, lse, left, eret, pages, re, sig_size ? "" : " unsigned", path);
	t_words += words;
	t_changed += changed;
	t_lse += lse;
	t_ldra_left += left;
	t_eret += eret;
	if (pages > 0)
		t_pages += pages;
	t_rehash += re;
}

static void one(const char *path)
{
	int fd = open(path, wr ? O_RDWR : O_RDONLY);
	if (fd < 0) { printf("SKIP %s open: %s\n", path, strerror(errno)); t_skip++; return; }
	struct stat st;
	if (fstat(fd, &st) || !S_ISREG(st.st_mode) || st.st_size < 32) { close(fd); return; }
	uint8_t *m = mmap(0, st.st_size, wr ? PROT_READ | PROT_WRITE : PROT_READ, MAP_SHARED, fd, 0);
	if (m == MAP_FAILED) { printf("SKIP %s mmap\n", path); t_skip++; close(fd); return; }
	uint32_t magic = be32(m);
	t_files++;
	if (magic == 0xcafebabe || magic == 0xcafebabf) {
		uint32_t n = be32(m + 4);
		int f64 = magic == 0xcafebabf;
		for (uint32_t i = 0; i < n && n < 64; i++) {
			uint8_t *a = m + 8 + i * (f64 ? 32 : 20);
			uint64_t off = f64 ? be64(a + 8) : be32(a + 8), size = f64 ? be64(a + 16) : be32(a + 12);
			if (off + size > (uint64_t)st.st_size) { printf("SKIP %s fat slice past end\n", path); continue; }
			if (be32(a) == 0x0100000c)
				slice(path, m + off, size);
		}
	} else if (le32(m) == 0xfeedfacf) {
		slice(path, m, st.st_size);
	} else {
		t_files--;
	}
	if (wr)
		msync(m, st.st_size, MS_SYNC);
	munmap(m, st.st_size);
	close(fd);
}

int main(int argc, char **argv)
{
	wr = argc > 1 && !strcmp(argv[1], "-w");
	char line[4096];
	while (fgets(line, sizeof line, stdin)) {
		line[strcspn(line, "\n")] = 0;
		if (*line)
			one(line);
	}
	printf("TOTAL files %ld arm64-slices %ld (plain arm64 %ld) words %ld changed %ld lse %ld ldra_left %ld eret %ld "
	       "pages %ld rehashed %ld skipped %ld%s\n", t_files, t_slices, t_arm64, t_words, t_changed, t_lse, t_ldra_left,
	       t_eret, t_pages, t_rehash, t_skip, wr ? " (written)" : " (dry run)");
	printf("REWRITES ret %ld br %ld blr %ld pac/aut/xpac->nop %ld pacga->eor %ld ldra %ld ldapr->ldar %ld; rcpc2 seen %ld\n",
	       n_ret, n_br, n_blr, n_pacreg, n_pacga, n_ldra, n_ldapr, t_rcpc2);
	return 0;
}
