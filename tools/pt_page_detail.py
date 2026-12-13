import re

pat = re.compile(r"^([RWM]) \d+ ([\d.]+) \d+ (0x[0-9a-f]+) (0x[0-9a-f]+)")
win = None
vals = {}
for line in open("/home/agent/nvdriver/target/mmiotrace/stock-fifo-mmiotrace.txt", errors="ignore"):
    m = pat.match(line)
    if not m:
        continue
    op, ts, reg, val = m.groups()
    r = int(reg, 16)
    v = int(val, 16)
    if r == 0x91001700 and op == "W":
        win = v << 16
    elif 0x91700000 <= r < 0x91710000 and win is not None and v != 0:
        phys = win | (r - 0x91700000)
        if phys & ~0xfff == 0x7ffea000:
            vals[phys & 0xfff] = v
for off in sorted(vals):
    v = vals[off]
    print(f"off 0x{off:03x} pte 0x{v:08x} -> phys 0x{(v & 0xffff_ff00) << 4:08x}")
