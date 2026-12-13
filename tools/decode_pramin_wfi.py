import re

pat = re.compile(r"^([RWM]) \d+ ([\d.]+) \d+ (0x[0-9a-f]+) (0x[0-9a-f]+)")
addr = None
out = []
for line in open("/home/agent/nvdriver/target/mmiotrace/stock-fifo-mmiotrace.txt", errors="ignore"):
    m = pat.match(line)
    if not m:
        continue
    op, ts, reg, val = m.groups()
    if op != "W":
        continue
    r = int(reg, 16)
    v = int(val, 16)
    if r == 0x91001700:
        addr = v
    elif r == 0x91001714 and addr is not None:
        if addr & 0xfff in (0x210, 0x214, 0x200, 0x204):
            out.append((float(ts), addr, v))
        addr = None
for ts, a, v in out[:40]:
    print(f"{ts:.3f} 0x{a:09x} = 0x{v:08x}")
print("total", len(out))
