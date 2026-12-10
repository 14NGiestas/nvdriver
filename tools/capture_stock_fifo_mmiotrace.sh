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
# Reloading the stock driver in the same boot after a traced session oopsed the
# kernel in vmap_range_noflush (2026-12-10): the mmiotrace ioremap hooks stay armed
# even with tracing_on=0. Only a fresh boot is known good; require an override.
if [ "${FORCE_RELOAD:-0}" != 1 ] && sudo -n dmesg 2>/dev/null | grep -q 'nvidia'; then
    echo "error: nvidia was already loaded earlier this boot; reboot before retracing" >&2
    echo "       (set FORCE_RELOAD=1 only if you accept the vmap oops risk)" >&2
    exit 2
fi
sudo -n cp "$TRACE/available_tracers" "$OUT/available_tracers"
sudo -n chmod 644 "$OUT/available_tracers"
if ! grep -qw mmiotrace "$OUT/available_tracers"; then
    echo "error: this kernel has no mmiotrace (boot the tracing kernel)" >&2
    exit 2
fi

write() { # write <value-file> <tracefs-file>
    sudo -n cp "$1" "$TRACE/$2"
}

printf '65536' > "$OUT/bufkb"
printf 'mmiotrace' > "$OUT/tracer"
printf '1' > "$OUT/on"
write "$OUT/bufkb" buffer_size_kb
write "$OUT/tracer" current_tracer
# Arm the ioremap hook but record nothing during driver load: the trace window
# is the CUDA run only (the load's MMIO flood is what makes the run unusably slow).
printf '0' > "$OUT/off"
write "$OUT/off" tracing_on

sudo -n insmod "$STOCK"
if [ -e "$STOCK_UVM" ]; then sudo -n insmod "$STOCK_UVM"; fi
sudo -n mknod /dev/nvidiactl c 195 255 2>/dev/null || true
sudo -n mknod /dev/nvidia0 c 195 0 2>/dev/null || true
UVM=$(awk '/nvidia-uvm/{print $1}' /proc/devices)
[ -n "$UVM" ] && { sudo -n mknod /dev/nvidia-uvm c "$UVM" 0 2>/dev/null || true; }
sudo -n chmod 666 /dev/nvidiactl /dev/nvidia0 /dev/nvidia-uvm

write "$OUT/on" tracing_on
printf 'X is up' > "$OUT/marker1"
write "$OUT/marker1" trace_marker
timeout 180 "${CUDA_TEST:-/tmp/nvrs-work/cuda_ctx_test}" || true
printf 'cuda done' > "$OUT/marker2"
write "$OUT/marker2" trace_marker
write "$OUT/off" tracing_on

# Extract BEFORE stopping: switching the tracer clears the ring buffer.
# (Unloading stays outside the traced window, where the earlier attempt oopsed.)
sudo -n cp "$TRACE/trace" "$OUT/stock-fifo-mmiotrace.txt"
sudo -n chmod 644 "$OUT/stock-fifo-mmiotrace.txt"
printf 'nop' > "$OUT/nop"
write "$OUT/nop" current_tracer

# The driver is deliberately left loaded: unloading after tracing is the window
# where the earlier attempts oopsed and then froze the machine. A reboot clears it.
echo "note: stock nvidia modules left loaded (reboot to clear)"

LOST=$(grep -ci lost "$OUT/stock-fifo-mmiotrace.txt" || true)
echo "wrote $OUT/stock-fifo-mmiotrace.txt (lost-event notes: $LOST)"
