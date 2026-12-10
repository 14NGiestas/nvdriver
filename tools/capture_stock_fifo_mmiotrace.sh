#!/bin/sh
# Captures the STOCK driver's MMIO during a working CUDA context creation.
#
# Requires: the mmiotrace-enabled kernel (CONFIG_MMIOTRACE), root (sudo), the
# stock 580 module staged under kernel-open/, and device nodes.
#
# WARNING: mmiotrace on the proprietary driver has oopsed before (page-crossing
# MMIO copies). This script stops tracing BEFORE unloading the driver, which is
# where the earlier attempt failed, but a crash still costs a reboot.
set -eu
ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
OUT=${OUT:-$ROOT/target/mmiotrace}
TRACE=/sys/kernel/debug/tracing
STOCK=$ROOT/kernel-open/stock580-nvidia.ko
STOCK_UVM=$ROOT/kernel-open/stock580-nvidia-uvm.ko

mkdir -p "$OUT"
if [ ! -e "$STOCK" ]; then
    echo "error: stock module not staged at $STOCK" >&2
    exit 2
fi
if lsmod | grep -qE '^nvidia'; then
    echo "error: an nvidia module is already loaded" >&2
    exit 2
fi
if ! grep -qw mmiotrace "$TRACE/available_tracers"; then
    echo "error: this kernel has no mmiotrace (boot the tracing kernel)" >&2
    exit 2
fi

write() { # write <value-file> <tracefs-file>
    sudo -n cp "$1" "$TRACE/$2"
}

printf '262144' > "$OUT/bufkb"
printf 'mmiotrace' > "$OUT/tracer"
printf '1' > "$OUT/on"
write "$OUT/bufkb" buffer_size_kb
write "$OUT/tracer" current_tracer
write "$OUT/on" tracing_on

sudo -n insmod "$STOCK"
if [ -e "$STOCK_UVM" ]; then sudo -n insmod "$STOCK_UVM"; fi
sudo -n mknod /dev/nvidiactl c 195 255 2>/dev/null || true
sudo -n mknod /dev/nvidia0 c 195 0 2>/dev/null || true
UVM=$(awk '/nvidia-uvm/{print $1}' /proc/devices)
[ -n "$UVM" ] && { sudo -n mknod /dev/nvidia-uvm c "$UVM" 0 2>/dev/null || true; }
sudo -n chmod 666 /dev/nvidiactl /dev/nvidia0 /dev/nvidia-uvm

printf 'X is up' > "$OUT/marker1"
write "$OUT/marker1" trace_marker
timeout 300 "${CUDA_TEST:-/tmp/nvrs-work/cuda_ctx_test}" || true
printf 'cuda done' > "$OUT/marker2"
write "$OUT/marker2" trace_marker

# Stop tracing and extract BEFORE unloading: the previous attempt hit the
# documented oops in the unload window while tracing was active.
printf 'nop' > "$OUT/nop"
write "$OUT/nop" current_tracer
sudo -n cp "$TRACE/trace" "$OUT/stock-fifo-mmiotrace.txt"
sudo -n chmod 644 "$OUT/stock-fifo-mmiotrace.txt"

sudo -n rmmod nvidia_uvm 2>/dev/null || true
sudo -n rmmod nvidia 2>/dev/null || true

LOST=$(grep -ci lost "$OUT/stock-fifo-mmiotrace.txt" || true)
echo "wrote $OUT/stock-fifo-mmiotrace.txt (lost-event notes: $LOST)"
