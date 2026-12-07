/* Does the sysroot carry what Mesa's util and freedreno include on Apple? Compile-only probe. */
#include <assert.h>
#include <ctype.h>
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <inttypes.h>
#include <limits.h>
#include <locale.h>
#include <math.h>
#include <poll.h>
#include <pthread.h>
#include <sched.h>
#include <signal.h>
#include <stdarg.h>
#include <stdatomic.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <strings.h>
#include <time.h>
#include <unistd.h>
#include <sys/ioctl.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <sys/time.h>
#include <sys/types.h>
#include <sys/sysctl.h>
#include <sys/param.h>
#include <libkern/OSByteOrder.h>
#include <mach/mach_time.h>
#include <os/lock.h>

_Static_assert(sizeof(pthread_mutex_t) == 64, "pthread_mutex_t");
_Static_assert(sizeof(pthread_cond_t) == 48, "pthread_cond_t");
_Static_assert(sizeof(pthread_t) == 8, "pthread_t");
_Static_assert(sizeof(struct stat) == 144, "struct stat");
_Static_assert(sizeof(off_t) == 8, "off_t");
_Static_assert(sizeof(struct timespec) == 16, "timespec");
_Static_assert(sizeof(long) == 8, "LP64");

int main(void)
{
   printf("%d\n", (int)sizeof(pthread_mutex_t));
   return 0;
}
