/*
 * lse_census: the FEAT_LSE atomics in the code ranges from dsc_code_ranges.py (stdin), by operation, size,
 * ordering, store-alias (Rt = ZR) and image. Encodings (Arm ARM A64):
 *   CAS{A,L,AL}{B,H,}   size 001000 1 L 1 Rs o0 11111 Rn Rt     mask 3fa07c00 = 08a07c00
 *   CASP{A,L,AL}        0 sz 001000 0 L 1 Rs o0 11111 Rn Rt     mask bfa07c00 = 08207c00
 *   LD<op>/SWP {A,L,AL}{B,H,}  size 111 0 00 A R 1 Rs o3 opc 00 Rn Rt   mask 3f200c00 = 38200000
 *     o3:opc = 0000 ADD 0001 CLR 0010 EOR 0011 SET 0100 SMAX 0101 SMIN 0110 UMAX 0111 UMIN 1000 SWP
 *   ST<op> = LD<op> with Rt = 31.
 *   cc -O2 -o lse_census lse_census.c && lse_census < ranges.txt
 */
#include <stdio.h>
#include <stdlib.h>
#include <stdint.h>
#include <string.h>
#include <fcntl.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <unistd.h>

static const char *opn[16] = { "add", "clr", "eor", "set", "smax", "smin", "umax", "umin", "swp", "?9", "?a", "?b",
			       "?c", "?d", "?e", "?f" };
static const char *szn[4] = { "b", "h", "w", "x" };
static const char *ordn[4] = { "", "l", "a", "al" };	/* index = A<<1 | R  (CAS: L<<1? see below) */

struct img { char name[120]; long n; };
static struct img imgs[6000];
static int nimgs;

int main(void)
{
	static long byop[16][4], byord[4], cas[4], casp, st_alias, total;
	char path[512], name[512], cur[512] = "";
	long long off, size;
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
			snprintf(cur, sizeof(cur), "%s", path);
		}
		long here = 0;
		const uint32_t *p = (const uint32_t *)(map + off);
		for (long long k = 0; k < size / 4; k++) {
			uint32_t w = p[k];
			if ((w & 0x3fa07c00) == 0x08a07c00) {
				cas[w >> 30]++;
				byord[((w >> 22) & 1) << 1 | ((w >> 15) & 1)]++;
				here++;
			} else if ((w & 0xbfa07c00) == 0x08207c00) {
				casp++;
				here++;
			} else if ((w & 0x3f200c00) == 0x38200000) {
				uint32_t op = (w >> 12) & 15, sz = w >> 30;
				byop[op][sz]++;
				byord[((w >> 23) & 1) << 1 | ((w >> 22) & 1)]++;
				if ((w & 31) == 31 && op != 8) st_alias++;
				here++;
			}
		}
		total += here;
		if (here) {
			const char *b = strrchr(name, '/');
			b = b ? b + 1 : name;
			int j;
			for (j = 0; j < nimgs && strcmp(imgs[j].name, b); j++)
				;
			if (j == nimgs && nimgs < 6000) snprintf(imgs[nimgs++].name, 120, "%s", b);
			if (j < 6000) imgs[j].n += here;
		}
	}
	printf("LSE atomics: %ld in %d images\n", total, nimgs);
	printf("  cas: b %ld h %ld w %ld x %ld; casp %ld\n", cas[0], cas[1], cas[2], cas[3], casp);
	for (int op = 0; op < 9; op++)
		printf("  ld%-5s b %7ld h %7ld w %8ld x %8ld\n", opn[op], byop[op][0], byop[op][1], byop[op][2], byop[op][3]);
	printf("  st<op> aliases (no result register): %ld\n", st_alias);
	printf("  ordering: none %ld, release %ld, acquire %ld, acq+rel %ld\n", byord[0], byord[1], byord[2], byord[3]);
	(void)szn; (void)ordn;
	for (int r = 0; r < 25; r++) {
		int bi = -1;
		for (int j = 0; j < nimgs; j++)
			if (imgs[j].n > 0 && (bi < 0 || imgs[j].n > imgs[bi].n)) bi = j;
		if (bi < 0) break;
		printf("  top %2d %7ld %s\n", r + 1, imgs[bi].n, imgs[bi].name);
		imgs[bi].n = -imgs[bi].n;
	}
	static const char *hot[] = { "libobjc.A.dylib", "libdispatch.dylib", "libsystem_malloc.dylib", "libsystem_pthread.dylib",
		"libsystem_platform.dylib", "libswiftCore.dylib", "CoreFoundation", "libsystem_kernel.dylib", "libc++.1.dylib",
		"QuartzCore", "UIKitCore", "Foundation", "dyld" };
	printf("  hot runtime libraries:\n");
	for (unsigned h = 0; h < sizeof(hot) / sizeof(*hot); h++)
		for (int j = 0; j < nimgs; j++)
			if (!strcmp(imgs[j].name, hot[h])) printf("    %7ld %s\n", labs(imgs[j].n), hot[h]);
	return 0;
}
