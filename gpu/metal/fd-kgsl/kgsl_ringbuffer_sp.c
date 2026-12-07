/*
 * freedreno KGSL backend: submits. Softpin ("sp") ringbuffers as in drm/msm/msm_ringbuffer_sp.c
 * (Rob Clark, MIT); each ring is one KGSL IB in IOCTL_KGSL_GPU_COMMAND. KGSL has no per-submit
 * bo list (every GPU object stays mapped in the context's address space), and the fence is the
 * context timestamp KGSL returns.
 * SPDX-License-Identifier: MIT
 */
#include <assert.h>
#include <inttypes.h>
#include <unistd.h>

#ifndef __APPLE__
#include "util/libsync.h"
#endif

#include "freedreno_ringbuffer_sp.h"
#include "kgsl_priv.h"

static int
flush_submit_list(struct list_head *submit_list)
{
   struct fd_submit_sp *fd_submit = to_fd_submit_sp(last_submit(submit_list));
   struct fd_pipe *pipe = fd_submit->base.pipe;
   struct kgsl_pipe *kp = to_kgsl_pipe(pipe);
   unsigned nr_cmds = 0;
   int ret;

   foreach_submit (submit, submit_list) {
      assert(submit->pipe == pipe);
      nr_cmds += to_fd_ringbuffer_sp(submit->primary)->u.nr_cmds;
   }

   struct kgsl_command_object cmds[nr_cmds ? nr_cmds : 1];
   unsigned cmd_idx = 0;

   /* Merge every deferred submit into the last one (as msm does). */
   foreach_submit_safe (submit, submit_list) {
      struct fd_ringbuffer_sp *primary = to_fd_ringbuffer_sp(submit->primary);

      for (unsigned i = 0; i < primary->u.nr_cmds; i++) {
         struct fd_bo *ring_bo = primary->u.cmds[i].ring_bo;
         /* keeps the ring bo alive until this submit's fence passes */
         fd_submit_append_bo(fd_submit, ring_bo);
         cmds[cmd_idx] = (struct kgsl_command_object){
            .gpuaddr = fd_bo_get_iova(ring_bo) + submit_offset(ring_bo, primary->offset),
            .size = primary->u.cmds[i].size,
            .flags = KGSL_CMDLIST_IB,
            .id = ring_bo->handle,
         };
         cmd_idx++;
      }

      if (submit == last_submit(submit_list))
         break;

      struct fd_submit_sp *deferred = to_fd_submit_sp(submit);
      for (unsigned i = 0; i < deferred->nr_bos; i++)
         fd_submit_append_bo(fd_submit, deferred->bos[i]);

      list_del(&submit->node);
      fd_submit_del(submit);
   }

   /* Fence fds are not supported here: wait in userspace on an in-fence, no out-fence fd. */
   if (fd_submit->in_fence_fd != -1) {
#ifndef __APPLE__
      sync_wait(fd_submit->in_fence_fd, -1);
#endif
      close(fd_submit->in_fence_fd);
   }
   fd_submit->out_fence->fence_fd = -1;

   /* DrgGPU takes at most DRGPU_UC_MAX_IBS (16) IBs per submit (gpu/drgpu/drgpu_uc.h,
    * DrgGPU::submit). The IBs run in order on one context either way, so a longer list goes as
    * several GPU_COMMANDs; the fence is the last one's timestamp. FDK_MAX_IBS (1..16) lowers the
    * cap, to exercise the split on real KGSL. */
   unsigned max_ibs = kgsl_max_ibs();
   kgsl_stats.submits++;
   kgsl_stats.ibs += cmd_idx;
   kgsl_stats.max_ibs = MAX2(kgsl_stats.max_ibs, cmd_idx);
   unsigned done = 0;
   ret = 0;
   do {
      unsigned n = MIN2(cmd_idx - done, max_ibs);
      struct kgsl_gpu_command req = {
         .flags = 0,
         .cmdlist = (uintptr_t)&cmds[done],
         .cmdsize = sizeof(struct kgsl_command_object),
         .numcmds = n,
         .context_id = kp->context_id,
      };

      ret = fdk_ioctl(pipe->dev->fd, IOCTL_KGSL_GPU_COMMAND, &req);
      if (ret) {
         ERROR_MSG("GPU_COMMAND failed: %d (%s), IBs %u..%u of %u", ret, strerror(errno), done,
                   done + n, cmd_idx);
         break;
      }
      fd_submit->out_fence->kfence = req.timestamp;
      kgsl_stats.commands++;
      done += n;
   } while (done < cmd_idx);
   return ret;
}

#define KGSL_DRGPU_MAX_IBS 16

struct kgsl_submit_stats kgsl_stats;

unsigned
kgsl_max_ibs(void)
{
   static unsigned cap;
   if (!cap) {
      unsigned v = (unsigned)debug_get_num_option("FDK_MAX_IBS", KGSL_DRGPU_MAX_IBS);
      cap = (v >= 1 && v <= KGSL_DRGPU_MAX_IBS) ? v : KGSL_DRGPU_MAX_IBS;
   }
   return cap;
}

struct fd_submit *
kgsl_submit_sp_new(struct fd_pipe *pipe)
{
   return fd_submit_sp_new(pipe, flush_submit_list);
}
