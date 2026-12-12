import struct
import sys
from pathlib import Path

from _elf64_reader import Elf64Relocatable

elf = Elf64Relocatable.from_path(Path(sys.argv[1]))
sec = sys.argv[2]
center = int(sys.argv[3], 16)
window = int(sys.argv[4], 16) if len(sys.argv) > 4 else 0x40
data = elf.section_data(sec)
relocs = {}
try:
    for off, sym, typ, addend in elf.relocations(".rela" + sec):
        relocs[off] = (sym, typ, addend)
except SystemExit:
    pass
syms = elf.symbols()
lo = max(0, center - window)
hi = min(len(data), center + window)
for off in range(lo, hi, 4):
    v = struct.unpack_from("<I", data, off)[0]
    tag = ""
    rel = relocs.get(off)
    if rel:
        s, t, a = rel
        name = syms[s].get("name", "?")
        tag = f"  RELOC type={t} sym={name} addend=0x{a:x}"
    print(f"{sec}+0x{off:x}: 0x{v:08x}{tag}")
