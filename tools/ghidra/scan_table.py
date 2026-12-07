import subprocess
import sys

elf = sys.argv[1]

syms = {}
for line in subprocess.run(["nm", "-S", elf], capture_output=True, text=True).stdout.splitlines():
    parts = line.split()
    if len(parts) == 4 and parts[2] in ("t", "T"):
        syms[int(parts[0], 16)] = parts[3]

print(f"function symbols: {len(syms)}")

sections = {}
hdr = None
for line in subprocess.run(["readelf", "-x", ".data", elf], capture_output=True, text=True).stdout.splitlines():
    if "0x" in line and len(line) > 10 and line[0].isdigit():
        pass
# parse readelf -x .data hex dump
out = subprocess.run(["readelf", "-x", ".data", elf], capture_output=True, text=True).stdout
data = bytearray()
base = None
import re
for line in out.splitlines():
    line = line.strip()
    m = re.match(r"^(0x[0-9a-f]+) ((?:[0-9a-f]{8} )+[0-9a-f]{8})", line)
    if not m:
        continue
    chunk = bytes.fromhex(m.group(2).replace(" ", ""))
    if base is None:
        base = int(m.group(1), 16)
    data.extend(chunk)
print(f".data base 0x{base:x} size 0x{len(data):x}")

# find clusters of u32 values equal to function entry addresses
hits = []
for off in range(0, len(data) - 4, 4):
    v = int.from_bytes(data[off:off+4], "little")
    if v in syms:
        hits.append((base + off, v))

clusters = []
for addr, v in hits:
    if clusters and addr - clusters[-1][2] <= 0x100:
        clusters[-1][2] = addr
        clusters[-1][3] += 1
    else:
        clusters.append([addr, addr, addr, 1])

print("clusters >= 4 entries:")
target = None
for start, _, end, n in clusters:
    if n >= 4:
        print(f"  0x{start:08x}..0x{end:08x} ({n} fn ptrs)")
        if 0xbd0000 <= (start & 0xffffff) <= 0xbd2000 or target is None:
            target = (start, end)

if target is None:
    sys.exit("no cluster")
print(f"scanning code refs into 0x{target[0]:x}..0x{target[1]:x}")
proc = subprocess.Popen(["objdump", "-d", "--no-show-raw-insn", elf], stdout=subprocess.PIPE, text=True)
fn = "?"
refs = 0
for line in proc.stdout:
    line = line.rstrip()
    if line.endswith(">:") and line.startswith("0"):
        fn = line
    for marker in (f"$0x{target[0]:x}",):
        pass
    if "$0x" in line:
        import re
        for m in re.finditer(r"\$0x([0-9a-f]+)", line):
            v = int(m.group(1), 16)
            if target[0] <= v <= target[1]:
                print(f"REF in {fn}: {line.strip()}")
                refs += 1
proc.wait()
print("refs:", refs)
