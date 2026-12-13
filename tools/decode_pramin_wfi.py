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
    elif 0x91070000 <= r < 0x91080000 and win is not None:
        phys = win | (r - 0x91070000)
        if phys & 0xffff in (0x200, 0x204, 0x210, 0x214):
            out.append((float(ts), op, phys, v))
            win = None
for ts, op, a, v in out[:40]:
    print(f"{ts:.3f} {op} 0x{a:09x} = 0x{v:08x}")
print("total", len(out))
