/*
 * lse_island: milestone 2 tier 2. In a COPY of the cache (ranges on stdin point at it), replace every handled LSE
 * atomic of the selected images by "b stub" and build the stubs (lse_stub.h, the code tested on the phone) in
 * islands placed in shared-cache address gaps (gaps.txt from dsc_layout.py), the nearest gap with room within
 * +-120 MiB. Writes OUT.islands: "DRGISL1\0" u32 count, then per island u64 vmaddr, u64 size, data (vmaddr is the
 * unslid cache address; the kernel maps islands at vmaddr + slide, read+execute).
 *   lse_island MAPS GAPS OUT.islands IMAGE... < ranges.txt
 */
#include <stdio.h>
#include <stdlib.h>
#include <stdint.h>
#include <string.h>
#include <fcntl.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <unistd.h>
#include "lse_stub.h"

struct map { char file[256]; uint64_t addr, size, off; };
struct gap { uint64_t start, size, used; uint32_t *buf; };
static struct map maps[256];
static struct gap gaps[128];
static int nmaps, ngaps;

static uint64_t addr_of(const char *file, uint64_t off)
{
	for (int i = 0; i < nmaps; i++)
		if (!strcmp(maps[i].file, file) && off >= maps[i].off && off < maps[i].off + maps[i].size)
			return maps[i].addr + off - maps[i].off;
	return 0;
}

int main(int argc, char **argv)
{
	FILE *f = fopen(argv[1], "r");
	unsigned ip;
	while (nmaps < 256 && fscanf(f, "%255s %lu %lu %lu %u", maps[nmaps].file, &maps[nmaps].addr, &maps[nmaps].size,
				     &maps[nmaps].off, &ip) == 5)
		nmaps++;
	fclose(f);
	f = fopen(argv[2], "r");
	while (ngaps < 128 && fscanf(f, "%lu %lu", &gaps[ngaps].start, &gaps[ngaps].size) == 2) {
		gaps[ngaps].used = 0;
		gaps[ngaps].buf = calloc(1, gaps[ngaps].size > (8u << 20) ? (8u << 20) : gaps[ngaps].size);
		if (gaps[ngaps].size > (8u << 20)) gaps[ngaps].size = 8u << 20;	/* at most 8 MiB used per gap */
		ngaps++;
	}
	fclose(f);
	char path[512], name[512], cur[512] = "";
	long long off, size;
	int fd = -1;
	uint8_t *map = 0;
	size_t mlen = 0;
	long sites = 0, done = 0, skipped = 0, far = 0;
	while (scanf("%511s %lld %lld %511[^\n]", path, &off, &size, name) == 4) {
		const char *b = strrchr(name, '/');
		b = b ? b + 1 : name;
		int want = 0;
		for (int a = 4; a < argc; a++)
			if (!strcmp(argv[a], b)) want = 1;
		if (!want) continue;
		if (strcmp(path, cur)) {
			if (map) { msync(map, mlen, MS_SYNC); munmap(map, mlen); }
			if (fd >= 0) close(fd);
			fd = open(path, O_RDWR);
			struct stat st;
			fstat(fd, &st);
			mlen = st.st_size;
			map = mmap(0, mlen, PROT_READ | PROT_WRITE, MAP_SHARED, fd, 0);
			snprintf(cur, sizeof(cur), "%s", path);
		}
		/* the ranges list the original files; the copy has the same basenames */
		const char *pb = strrchr(path, '/');
		char orig[600];
		snprintf(orig, sizeof(orig), "%s", path);
		(void)pb;
		uint64_t base = addr_of(orig, (uint64_t)off);
		uint32_t *p = (uint32_t *)(map + off);
		for (long long k = 0; k < size / 4; k++) {
			uint32_t w = p[k];
			int lse = (w & 0x3fa07c00) == 0x08a07c00 || (w & 0xbfa07c00) == 0x08207c00 || (w & 0x3f200c00) == 0x38200000;
			if (!lse) continue;
			sites++;
			uint64_t site = base + (uint64_t)k * 4;
			int best = -1;
			uint64_t bestd = ~0ull;
			for (int g = 0; g < ngaps; g++) {
				if (gaps[g].used + LSE_STUB_MAX * 4 > gaps[g].size) continue;
				uint64_t at = gaps[g].start + gaps[g].used;
				uint64_t dist = at > site ? at - site : site - at;
				if (dist < bestd) { bestd = dist; best = g; }
			}
			if (best < 0 || bestd >= (120ull << 20)) { far++; continue; }
			uint64_t stub = gaps[best].start + gaps[best].used;
			uint32_t s[LSE_STUB_MAX];
			int n = lse_stub_emit(w, site, stub, s);
			if (n <= 0) { skipped++; continue; }
			memcpy(gaps[best].buf + gaps[best].used / 4, s, (size_t)n * 4);
			gaps[best].used += (uint64_t)n * 4;
			gaps[best].used = (gaps[best].used + 15) & ~15ull;	/* 16-byte aligned stubs */
			p[k] = lse_branch(site, stub);
			done++;
		}
	}
	if (map) { msync(map, mlen, MS_SYNC); munmap(map, mlen); }
	FILE *o = fopen(argv[3], "wb");
	uint32_t cnt = 0;
	for (int g = 0; g < ngaps; g++) cnt += gaps[g].used != 0;
	fwrite("DRGISL1", 1, 8, o);
	fwrite(&cnt, 4, 1, o);
	uint64_t bytes = 0;
	for (int g = 0; g < ngaps; g++) {
		if (!gaps[g].used) continue;
		uint64_t sz = (gaps[g].used + 16383) & ~16383ull;	/* whole 16 KiB pages */
		fwrite(&gaps[g].start, 8, 1, o);
		fwrite(&sz, 8, 1, o);
		fwrite(gaps[g].buf, 1, sz, o);
		bytes += gaps[g].used;
		printf("island at 0x%lx: %lu bytes of stubs\n", gaps[g].start, gaps[g].used);
	}
	fclose(o);
	printf("hot sites %ld: rewritten %ld, left to kernel emulation %ld (casp/min/max), out of range %ld; stub bytes %lu in %u islands\n",
	       sites, done, skipped, far, bytes, cnt);
	return far != 0;
}
