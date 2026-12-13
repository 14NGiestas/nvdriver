import sys
from pathlib import Path

from _elf64_reader import Elf64Relocatable

elf = Elf64Relocatable.from_path(Path(sys.argv[1]))
name = sys.argv[2]
count = int(sys.argv[3]) if len(sys.argv) > 3 else 8
syms = elf.symbols()
target = next(s for s in syms if s["name"] == name and s["st_type"] in (1, 2))
sec = elf.sections[target["st_shndx"]]
secname = sec["name"]
relocs = {}
try:
    for off, sym, typ, addend in elf.relocations(".rela" + secname):
        relocs[off] = (sym, typ, addend)
except SystemExit:
    pass
base = target["st_value"]
print(f"{name} in {secname} at 0x{base:x}")
for i in range(count):
    off = base + i * 8
    rel = relocs.get(off)
    if rel:
        s, t, a = rel
        print(f"+0x{i*8:02x}: reloc -> {syms[s].get('name','?')} addend=0x{a:x}")
    else:
        print(f"+0x{i*8:02x}: (no reloc)")
