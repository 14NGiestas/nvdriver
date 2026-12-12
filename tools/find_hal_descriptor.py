import sys
from pathlib import Path

from _elf64_reader import Elf64Relocatable

elf = Elf64Relocatable.from_path(Path(sys.argv[1]))
syms = elf.symbols()
slots = [int(a, 16) for a in sys.argv[2:]] or [0xdd0, 0xd20]
for sec in (".data.rel.ro", ".data"):
    if not elf.has_section(sec):
        continue
    try:
        relocs = {off: (sym, typ, addend) for off, sym, typ, addend in elf.relocations(".rela" + sec)}
    except SystemExit:
        continue
    by_base = {}
    for off in relocs:
        for slot in slots:
            if off >= slot:
                by_base.setdefault(off - slot, []).append(slot)
    for base, hit in sorted(by_base.items()):
        if len(set(hit)) == len(slots):
            names = []
            for slot in slots:
                sym, typ, addend = relocs[base + slot]
                names.append(syms[sym].get("name", "?"))
            print(f"{sec}+0x{base:x}: " + " ".join(f"+0x{slot:x}={n}" for slot, n in zip(slots, names)))
