/*
 * cache_diff: verify a rewritten cache copy against the original. For every file pair, count differing 4-byte
 * words and check that each one lies inside a code range from ranges.txt (paths of the ORIGINAL files).
 *   cache_diff ORIG_DIR PATCHED_DIR < ranges.txt
 */
#include <stdio.h>
#include <stdlib.h>
#include <stdint.h>
#include <string.h>
#include <dirent.h>
#include <fcntl.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <unistd.h>

struct r { char file[256]; long long off, size; };
static struct r *rs;
static long nr;

static int cmp_r(const void *a, const void *b)
{
	const struct r *x = a, *y = b;
	int c = strcmp(x->file, y->file);
	return c ? c : (x->off > y->off) - (x->off < y->off);
}

/* ranges sorted by (file basename, offset): binary search */
static int in_ranges(const char *base, long long off)
{
	long lo = 0, hi = nr - 1, best = -1;
	while (lo <= hi) {
		long m = (lo + hi) / 2;
		int c = strcmp(rs[m].file, base);
		if (c < 0 || (c == 0 && rs[m].off <= off)) {
			if (c == 0) best = m;
			lo = m + 1;
		} else {
			hi = m - 1;
		}
	}
	return best >= 0 && off < rs[best].off + rs[best].size;
}

static uint8_t *mapf(const char *p, size_t *len)
{
	int fd = open(p, O_RDONLY);
	if (fd < 0) return 0;
	struct stat st;
	fstat(fd, &st);
	*len = st.st_size;
	uint8_t *m = mmap(0, *len, PROT_READ, MAP_PRIVATE, fd, 0);
	close(fd);
	return m == MAP_FAILED ? 0 : m;
}

int main(int argc, char **argv)
{
	char path[512], name[512];
	long long off, size;
	rs = calloc(200000, sizeof(*rs));
	while (nr < 200000 && scanf("%511s %lld %lld %511[^\n]", path, &off, &size, name) == 4) {
		const char *bn = strrchr(path, '/');
		snprintf(rs[nr].file, sizeof(rs[nr].file), "%s", bn ? bn + 1 : path);
		rs[nr].off = off, rs[nr].size = size;
		nr++;
	}
	qsort(rs, nr, sizeof(*rs), cmp_r);
	DIR *d = opendir(argv[1]);
	struct dirent *e;
	long total = 0, outside = 0;
	while ((e = readdir(d))) {
		if (e->d_name[0] == '.') continue;
		char a[600], b[600];
		snprintf(a, sizeof(a), "%s/%s", argv[1], e->d_name);
		snprintf(b, sizeof(b), "%s/%s", argv[2], e->d_name);
		size_t la, lb;
		uint8_t *ma = mapf(a, &la), *mb = mapf(b, &lb);
		if (!ma || !mb || la != lb) { printf("%s: missing or size differs\n", e->d_name); outside++; continue; }
		long diff = 0, out = 0;
		const uint32_t *wa = (const uint32_t *)ma, *wb = (const uint32_t *)mb;
		for (size_t k = 0; k < la / 4; k++)
			if (wa[k] != wb[k]) {
				diff++;
				if (!in_ranges(e->d_name, (long long)k * 4)) out++;
			}
		if (memcmp(ma + la / 4 * 4, mb + la / 4 * 4, la % 4)) out++;
		if (diff) printf("%-40s %10ld words changed, %ld outside code ranges\n", e->d_name, diff, out);
		total += diff, outside += out;
		munmap(ma, la), munmap(mb, lb);
	}
	printf("TOTAL %ld words changed, %ld outside code ranges\n", total, outside);
	return outside != 0;
}
