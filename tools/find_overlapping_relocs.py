import sys
from pathlib import Path

from _elf64_reader import Elf64Relocatable

elf = Elf64Relocatable.from_path(Path(sys.argv[1]))
SIZE = {1: 8, 2: 4, 4: 4, 10: 4, 11: 4, 24: 8}
syms = elf.symbols()
for sec in elf.sections:
    name = sec["name"]
    if not name.startswith(".rela"):
        continue
    target = name[len(".rela"):]
    try:
        rels = elf.relocations(name)
    except SystemExit:
        continue
    spans = sorted(
        (off, off + SIZE.get(typ, 4), syms[s].get("name", "?"), typ)
        for off, s, typ, a in rels
    )
    for i in range(1, len(spans)):
        if spans[i][0] < spans[i - 1][1]:
            print(
                target,
                hex(spans[i - 1][0]),
                spans[i - 1][2],
                "overlaps",
                hex(spans[i][0]),
                spans[i][2],
            )
