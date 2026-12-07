/* linux/ioctl.h stand-in for Mesa's KGSL UAPI header on iOS: Darwin's own _IO/_IOR/_IOW/_IOWR.
 * The request numbers then differ from Linux's only in bits 16-31 (direction and size encoding);
 * group (bits 8-15) and number (bits 0-7) are the same, and gpu/drgles/kgsl_ios.c dispatches on those
 * two alone (TYPE()/NR()). Every KGSL struct is under Darwin's 13-bit size limit. Using Darwin's
 * macros also keeps them consistent with <sys/ioctl.h> in the same file. */
#ifndef _FDK_LINUX_IOCTL_H
#define _FDK_LINUX_IOCTL_H
#include <sys/ioccom.h>
#endif
