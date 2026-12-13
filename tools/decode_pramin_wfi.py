import re

pat = re.compile(r"^([RWM]) \d+ ([\d.]+) \d+ (0x[0-9a-f]+) (0x[0-9a-f]+)")
win = None
out = []
for line in open("/home/agent/nvdriver/target/mmiotrace/stock-fifo-mmiotrace.txt", errors="ignore"):
    m = pat.match(line)
    if not m:
        continue
    op, ts, reg, val = m.groups()
    r = int(reg, 16)
    v = int(val, 16)
    if r == 0x91001700 and op == "W":
        win = v << 16
    elif 0x91700000 <= r < 0x91710000 and win is not None:
        phys = win | (r - 0x91700000)
        if v != 0:
            out.append((float(ts), op, phys, v))
for ts, op, a, v in out[:60]:
    print(f"{ts:.3f} {op} 0x{a:09x} = 0x{v:08x}")
print("total", len(out))
