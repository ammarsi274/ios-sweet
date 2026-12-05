/*
 * DRG (Nokia 6.1 Plus, Kryo 260 = ARMv8.0): FEAT_FP16 emulation for 64-bit
 * user code, see drg_fp16_emul.c.
 */
#ifndef _ARM64_DRG_FP16_EMUL_H_
#define _ARM64_DRG_FP16_EMUL_H_

#include <mach/arm/thread_status.h>

#define DRG_FP16_NOT_EMULATED   0
#define DRG_FP16_EMULATED       1

/*
 * instr is the 32-bit user instruction that raised the "unknown reason"
 * exception. Returns DRG_FP16_EMULATED after updating the saved user state
 * (registers, FPSR, NZCV, pc += 4), else DRG_FP16_NOT_EMULATED (SIGILL path).
 */
int drg_emulate_user_fp16(arm_saved_state_t *state, uint32_t instr);

#endif /* _ARM64_DRG_FP16_EMUL_H_ */
