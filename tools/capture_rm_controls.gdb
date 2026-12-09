# Captures the NV_ESC_RM_CONTROL command sequence of a CUDA process.
#
# Usage (against a working stock or replacement driver):
#   gdb -batch -x tools/capture_rm_controls.gdb --args <cuda test binary>
#
# Each NV_ESC_RM_CONTROL is stopped on syscall entry; the command id and reply
# status from the 32-byte nv_ioctl_rm_api_control are printed in order. Entry and
# exit stops alternate, so take every other line when post-processing.
set pagination off
set confirm off
catch syscall ioctl
commands
silent
if (($rsi >> 8) & 0xff) == 0x46 && ($rsi & 0xff) == 0x2a && $rdx != 0
  printf "RM_CONTROL cmd=0x%x params=0x%x size=%u status=0x%x\n", *(unsigned int*)($rdx+8), *(unsigned int*)($rdx+16), *(unsigned int*)($rdx+24), *(unsigned int*)($rdx+28)
end
continue
end
run
