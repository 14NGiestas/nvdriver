import struct
import sys

from _elf64_reader import Elf64Relocatable

elf = Elf64Relocatable.from_path(__import__("pathlib").Path(sys.argv[1]))
want = int(sys.argv[2], 16)
syms = elf.symbols()
for sec in (".rodata", ".data", ".data.rel.ro"):
    if not elf.has_section(sec):
        continue
    data = elf.section_data(sec)
    relocs = {}
    try:
        for off, sym, typ, addend in elf.relocations(".rela" + sec):
            relocs[off] = (sym, typ, addend)
    except Exception:
        pass
    i = 0
    while True:
        i = data.find(struct.pack("<I", want), i)
        if i == -1:
            break
        print(f"{sec}+0x{i:x}: 0x{want:08x}", end="")
        rel = relocs.get(i)
        if rel:
            sym, typ, addend = rel
            name = syms[sym].get("name", "?") if sym < len(syms) else "?"
            print(f"  reloc type={typ} sym={name} addend=0x{addend:x}", end="")
        print()
        i += 4
