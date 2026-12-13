import re

pat = re.compile(r"^([RWM]) \d+ ([\d.]+) \d+ (0x[0-9a-f]+) (0x[0-9a-f]+)")
win = None
pages = {}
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
        pages.setdefault(page, {}).setdefault(v, 0)
        pages[page][v] += 1
for page in sorted(pages):
    vals = pages[page]
    if sum(vals.values()) >= 500:
        targets = sorted(((v & 0xffff_ff00) << 4, c) for v, c in vals.items() if v & 1)
        if not targets:
            continue
        lo = targets[0][0]
        hi = targets[-1][0]
        print(f"PT 0x{page:09x}: {len(targets)} distinct targets 0x{lo:08x}..0x{hi:08x} counts {targets[0][1]}..{targets[-1][1]}")
