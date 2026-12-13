import re
from collections import OrderedDict

pat = re.compile(r"^([RWM]) \d+ ([\d.]+) \d+ (0x[0-9a-f]+) (0x[0-9a-f]+)")
win = None
pages = OrderedDict()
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
        page = phys & ~0xfff
        off = phys & 0xfff
        rec = pages.setdefault(page, [off, off, 0])
        rec[0] = min(rec[0], off)
        rec[1] = max(rec[1], off)
        rec[2] += 1
for page, (lo, hi, n) in list(pages.items())[:40]:
    print(f"0x{page:09x}: offs 0x{lo:03x}..0x{hi:03x} writes {n}")
print("pages", len(pages), "writes", sum(v[2] for v in pages.values()))
