/* slide5.c: vm_shared_region_slide_page_v5 (DRG branch: auth pointers stored unsigned) over a whole mapping,
 * for emu27 (same arithmetic as the kernel, page by page). cc -O2 -shared -fPIC -o slide5.so slide5.c */
#include <stdint.h>
#include <string.h>
struct v5 { uint32_t version, page_size, page_starts_count, pad; uint64_t value_add; uint16_t page_starts[]; };
uint64_t slide5(uint8_t *map, uint64_t size, const uint8_t *info, uint64_t info_size, uint32_t slide)
{
	const struct v5 *s = (const void *)info;
	uint64_t n = 0;
	if (s->version != 5 || info_size < sizeof(*s) + 2ull * s->page_starts_count) return (uint64_t)-1;
	for (uint32_t pi = 0; pi < s->page_starts_count && (uint64_t)pi * s->page_size < size; pi++) {
		uint16_t e = s->page_starts[pi];
		if (e == 0xffff) continue;
		uint8_t *page = map + (uint64_t)pi * s->page_size, *loc = page;
		uint64_t delta = e;
		do {
			loc += delta;
			uint64_t v; memcpy(&v, loc, 8);
			delta = ((v & 0x7FF0000000000000ULL) >> 52) * 8;
			uint64_t high8 = (v << 22) & 0xFF00000000000000ULL;
			int auth = (v >> 63) & 1;
			v = (v & 0x3FFFFFFFFULL) + s->value_add + slide;
			if (!auth) v += high8;
			memcpy(loc, &v, 8); n++;
		} while (delta != 0);
	}
	return n;
}
