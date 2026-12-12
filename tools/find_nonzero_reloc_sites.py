import sys
from pathlib import Path

from _elf64_reader import Elf64Relocatable

elf = Elf64Relocatable.from_path(Path(sys.argv[1]))
SIZE = {1: 8, 2: 4, 4: 4, 10: 4, 11: 4}
syms = elf.symbols()
count = 0
for sec in elf.sections:
    name = sec["name"]
    if not name.startswith(".rela"):
        continue
    target = name[len(".rela"):]
    if not elf.has_section(target):
        continue
    data = elf.section_data(target)
    try:
        rels = elf.relocations(name)
    except SystemExit:
        continue
    for off, sym, typ, addend in rels:
        size = SIZE.get(typ, 4)
        site = data[off:off + size]
        if len(site) == size and any(site):
            count += 1
            if count <= 10:
                print(
                    target, hex(off), "type", typ,
                    "sym", syms[sym].get("name", "?"),
                    "site", site.hex(),
                )
print("nonzero sites:", count)
