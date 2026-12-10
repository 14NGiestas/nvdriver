import re
import sys

T = sys.argv[1] if len(sys.argv) > 1 else "target/mmiotrace/stock-fifo-mmiotrace.txt"
pat = re.compile(r'^([RWM]) (\d+) ([\d.]+) (\d+) (0x[0-9a-f]+) (0x[0-9a-f]+)')
rows = []
for line in open(T, errors='ignore'):
    m = pat.match(line)
    if not m:
        continue
    op, width, ts, dev, addr, val = m.groups()
    if dev != '3':
        continue
    rows.append((float(ts), op, int(addr, 16) - 0x91000000, int(val, 16)))

t_ctx = min(ts for ts, op, a, v in rows if op in 'WM' and a == 0x26a4)
t_end = max(ts for ts, op, a, v in rows if op in 'WM' and a == 0x26ac)
print("ctx %.3f .. teardown %.3f" % (t_ctx, t_end))
gr = [(ts, a, v) for ts, op, a, v in rows
      if op in 'WM' and 0x400000 <= a < 0x410000 and t_ctx <= ts <= t_end]
print("GR writes in ctx..teardown: %d" % len(gr))
seen = set()
for ts, a, v in gr:
    if (a, v) in seen:
        continue
    seen.add((a, v))
    print("%.3f 0x%06x = 0x%08x" % (ts, a, v))
