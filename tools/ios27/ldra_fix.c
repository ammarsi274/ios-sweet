/*
 * ldra_fix: the LDRAA/LDRAB sites pac_rewrite.c left (writeback or negative offset). Without PAC the base
 * register already holds the plain pointer, so (offset = simm10 * 8):
 *   writeback, -256 <= off <= 255   -> ldr  Xt, [Xn, #off]!   (pre-index)
 *   no writeback, -256 <= off < 0   -> ldur Xt, [Xn, #off]
 * Others are listed and left for the kernel. Same length: run cs_rehash.py write afterwards.
 *   ldra_fix [-w] < ranges.txt         ("file offset size image" lines from dsc_code_ranges.py)
 */
#include <fcntl.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <unistd.h>

int main(int argc, char **argv)
{
	int wr = argc > 1 && !strcmp(argv[1], "-w");
	char path[512], name[512], cur[512] = "";
	long long off, size;
	int fd = -1;
	uint8_t *map = 0;
	size_t mlen = 0;
	long fixed = 0, left = 0;
	while (scanf("%511s %lld %lld %511[^\n]", path, &off, &size, name) == 4) {
		if (strcmp(path, cur)) {
			if (map) { if (wr) msync(map, mlen, MS_SYNC); munmap(map, mlen); }
			if (fd >= 0) close(fd);
			fd = open(path, wr ? O_RDWR : O_RDONLY);
			struct stat st;
			fstat(fd, &st);
			mlen = st.st_size;
			map = mmap(0, mlen, wr ? PROT_READ | PROT_WRITE : PROT_READ, MAP_SHARED, fd, 0);
			snprintf(cur, sizeof(cur), "%s", path);
		}
		uint32_t *p = (uint32_t *)(map + off);
		for (long long k = 0; k < size / 4; k++) {
			uint32_t w = p[k];
			if ((w & 0xff200400) != 0xf8200400)
				continue;
			int s = (w >> 22) & 1, wb = (w >> 11) & 1, key = (w >> 23) & 1;
			uint32_t imm9 = (w >> 12) & 0x1ff, rt = w & 31, rn = (w >> 5) & 31;
			int32_t simm = (int32_t)((uint32_t)(s << 9 | imm9) << 22) >> 22;
			int32_t o = simm * 8;
			uint32_t n = 0;
			if (wb && o >= -256 && o <= 255)
				n = 0xf8400c00u | ((uint32_t)o & 0x1ff) << 12 | rn << 5 | rt;
			else if (!wb && o < 0 && o >= -256)
				n = 0xf8400000u | ((uint32_t)o & 0x1ff) << 12 | rn << 5 | rt;
			const char *b = strrchr(name, '/');
			printf("%s+0x%llx %s: ldra%c x%u, [x%u, #%d]%s -> %s\n", strrchr(path, '/') + 1,
			       (unsigned long long)(off + k * 4), b ? b + 1 : name, key ? 'b' : 'a', rt, rn, o, wb ? "!" : "",
			       n ? (wb ? "ldr pre-index" : "ldur") : "LEFT (kernel)");
			if (n) {
				fixed++;
				if (wr)
					p[k] = n;
			} else {
				left++;
			}
		}
	}
	if (map) { if (wr) msync(map, mlen, MS_SYNC); munmap(map, mlen); }
	printf("ldraa/ldrab sites: %ld rewritable, %ld left%s\n", fixed, left, wr ? " (written)" : " (dry run)");
	return 0;
}
