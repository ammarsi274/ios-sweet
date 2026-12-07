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

   struct kgsl_gpu_command req = {
      .flags = 0,
      .cmdlist = (uintptr_t)cmds,
      .cmdsize = sizeof(struct kgsl_command_object),
      .numcmds = cmd_idx,
      .context_id = kp->context_id,
   };

   ret = fdk_ioctl(pipe->dev->fd, IOCTL_KGSL_GPU_COMMAND, &req);
   if (ret) {
      ERROR_MSG("GPU_COMMAND failed: %d (%s), %u IBs", ret, strerror(errno), cmd_idx);
   } else {
      fd_submit->out_fence->kfence = req.timestamp;
   }
   return ret;
}

struct fd_submit *
kgsl_submit_sp_new(struct fd_pipe *pipe)
{
   return fd_submit_sp_new(pipe, flush_submit_list);
}
