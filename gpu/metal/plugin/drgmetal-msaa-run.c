/*
 * drgmetal-msaa-run FILE WANT: run -[DrgMetalDevice supportsSampleCount:] from a DrgMetal Mach-O's own bytes on
 * an arm64 CPU (Linux, TWRP), for counts 0..70 and every power of two, and compare with WANT:
 *   "1"    the unpatched method (count == 1)
 *   "124"  drgmetal-msaa-patch.py's (count == 1, 2 or 4)
 * __TEXT (vmaddr 0 = file offset 0, 0x30000 bytes) is mapped read+exec as one block, so the method's branch to
 * its body in the padding runs exactly as laid out in the file. x0/x1 (self, _cmd) are unused by both bodies.
 * Exit 0 only if every answer is a clean 0 or 1 in w0 and matches WANT.
 */
#include <fcntl.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <sys/mman.h>
#include <unistd.h>

#define TEXT_SIZE 0x30000
#define IMP 0xb0b8

typedef uint32_t (*method_fn)(void *self, void *cmd, unsigned long count);

int main(int argc, char **argv)
{
	if (argc != 3) {
		fprintf(stderr, "usage: %s FILE 1|124\n", argv[0]);
		return 2;
	}
	int fd = open(argv[1], O_RDONLY);
	if (fd < 0) {
		perror(argv[1]);
		return 2;
	}
	void *text = mmap(NULL, TEXT_SIZE, PROT_READ | PROT_EXEC, MAP_PRIVATE, fd, 0);
	if (text == MAP_FAILED) {
		perror("mmap");
		return 2;
	}
	__builtin___clear_cache((char *)text, (char *)text + TEXT_SIZE);
	method_fn m = (method_fn)((char *)text + IMP);
	int want124 = strcmp(argv[2], "124") == 0, bad = 0, n = 0, yes = 0;
	unsigned long counts[140];
	int nc = 0;

	for (unsigned long c = 0; c <= 70; c++)
		counts[nc++] = c;
	for (int k = 0; k < 64; k++)
		counts[nc++] = 1ul << k;
	counts[nc++] = ~0ul;
	counts[nc++] = (1ul << 63) + 2;
	for (int i = 0; i < nc; i++) {
		unsigned long c = counts[i];
		uint32_t got = m(NULL, NULL, c);
		uint32_t want = want124 ? (c == 1 || c == 2 || c == 4) : (c == 1);

		n++;
		yes += got == 1;
		if (got != want) {
			printf("count %lu: got %#x, want %u\n", c, got, want);
			bad++;
		}
	}
	printf("%s: %d counts, %d YES (", argv[1], n, yes);
	for (unsigned long c = 0; c <= 8; c++)
		if (m(NULL, NULL, c) == 1)
			printf(" %lu", c);
	printf(" ), %d wrong -> %s\n", bad, bad ? "FAIL" : "PASS");
	return bad ? 1 : 0;
}
