/*
 * stub_islands: find the cache's stub islands outside image sections (stdin: "file offset size ..." lines from
 * dsc_orphan_code.py) and, with -w, rewrite their PAC instructions the pac_rewrite way. A stub is a 16-byte aligned
 * group; only these exact shapes count (iOS 27 .43 dump, 2026-12-02):
 *   auth:  adrp x17,P | add x17,x17,#o | ldr x16,[x17]      | braa x16,x17   -> braa becomes br x16
 *   auth2: adrp x17,P | add x17,x17,#o | ldraa x16,[x17,#0]  | br/braa x16    -> ldraa becomes ldr, braa -> br
 *   plain: adrp x16,P | add x16,x16,#o | br x16             | brk #1         (nothing to do)
 * Every braa/ldraa word in the input that is NOT inside such a group is listed (not touched).
 *   cc -O2 -o stub_islands stub_islands.c && stub_islands [-w] < orphan.txt
 */
#include <stdio.h>
#include <stdint.h>
#include <string.h>
#include <fcntl.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <unistd.h>
static int is_adrp(uint32_t w, int rd) { return (w & 0x9f000000u) == 0x90000000u && (int)(w & 31) == rd; }
static int is_add(uint32_t w, int r) { return (w & 0xffc00000u) == 0x91000000u && (int)(w & 31) == r && (int)((w >> 5) & 31) == r; }
#define LDR_X16_X17   0xf9400230u
#define BRAA_X16_X17  0xd71f0a11u
#define BR_X16        0xd61f0200u
#define LDR_X16_X17_0 0xf9400230u
static int is_braa(uint32_t w) { return (w & 0xfffff800u) == 0xd71f0800u || (w & 0xfffff81fu) == 0xd61f081fu; }
static int is_ldra(uint32_t w) { return (w & 0xff200400u) == 0xf8200400u; }
int main(int argc, char **argv)
{
	int wr = argc > 1 && !strcmp(argv[1], "-w");
	char path[512], last[512] = "";
	unsigned long long off, size;
	long n_auth = 0, n_auth2 = 0, n_plain = 0, n_stray_braa = 0, n_stray_ldra = 0;
	int fd = -1; uint8_t *m = NULL; size_t flen = 0;
	while (scanf("%511s %llu %llu %*[^\n]", path, &off, &size) == 3) {
		if (strcmp(path, last)) {
			if (m) munmap(m, flen);
			if (fd >= 0) close(fd);
			fd = open(path, wr ? O_RDWR : O_RDONLY);
			struct stat sb; fstat(fd, &sb); flen = sb.st_size;
			m = mmap(NULL, flen, wr ? PROT_READ | PROT_WRITE : PROT_READ, MAP_SHARED, fd, 0);
			strcpy(last, path);
		}
		uint64_t s = (off + 15) & ~15ull, e = (off + size) & ~15ull;
		for (uint64_t g = s; g + 16 <= e; g += 16) {
			uint32_t *w = (uint32_t *)(m + g);
			if (is_adrp(w[0], 17) && is_add(w[1], 17) && w[2] == LDR_X16_X17 && w[3] == BRAA_X16_X17) {
				n_auth++; if (wr) w[3] = BR_X16; continue;
			}
			if (is_adrp(w[0], 17) && is_add(w[1], 17) && (w[2] & 0xfffffc00u) == 0xf8200400u && ((w[2] >> 5) & 31) == 17 &&
			    (w[2] & 31) == 16 && ((w[2] >> 12) & 0x1ff) == 0 && !(w[2] & (1u << 22)) && (w[3] == BR_X16 || w[3] == BRAA_X16_X17)) {
				n_auth2++; if (wr) { w[2] = LDR_X16_X17_0; w[3] = BR_X16; } continue;
			}
			if (is_adrp(w[0], 16) && is_add(w[1], 16) && w[2] == BR_X16 && w[3] == 0xd4200020u) { n_plain++; continue; }
			for (int k = 0; k < 4; k++) {
				if (is_braa(w[k])) { n_stray_braa++; if (n_stray_braa <= 20) printf("stray braa %s +0x%llx %08x\n", path, (unsigned long long)g + 4 * k, w[k]); }
				if (is_ldra(w[k])) { n_stray_ldra++; if (n_stray_ldra <= 20) printf("stray ldra %s +0x%llx %08x\n", path, (unsigned long long)g + 4 * k, w[k]); }
			}
		}
	}
	printf("auth stubs %ld, auth2 (ldraa) stubs %ld, plain stubs %ld; outside stubs: braa-like %ld, ldraa-like %ld%s\n",
	    n_auth, n_auth2, n_plain, n_stray_braa, n_stray_ldra, wr ? " (stubs rewritten)" : "");
	return 0;
}
