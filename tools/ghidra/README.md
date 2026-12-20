# Ghidra workspace for the closed driver object

The scripts here analyse the relocatable closed object (`ld -r` of
`nv-kernel.o_binary` from the NVIDIA .run):

- `relocs.py OBJ > relocs.txt` - emits the absolute relocations as
  `SEC LOC TSEC TOFF` lines (readelf output is parsed under `LC_ALL=C`).
- `ApplyRelocs2.java` - headless pre-script that resolves each line against the
  loaded image (`getBlock(TSEC).getStart() + TOFF`) so data pointers are
  patched **before** analysis.
- `FindHalTable.java`, `ReadVtable.java`, `DecompileNamed.java`,
  `DecompileFifo.java`, `scan_table.py`, `fifo_hal_auto.py`,
  `fifo_auto_harness.py` - HAL-table, vtable and function-level analysis.

Reproducing the project (Ghidra 12.1.2 from nixpkgs):

```sh
ld -r -o nvk_rel.o nv-kernel.o_binary
python3 tools/ghidra/relocs.py nvk_rel.o > relocs.txt   # ApplyRelocs2 reads it
ghidra-analyzeHeadless <proj-dir> <project> -import nvk_rel.o \
    -scriptPath tools/ghidra -preScript ApplyRelocs2.java
```

The analysis takes about 15 minutes on a 112 MB object; most relocations
apply, and the rest are against external kernel symbols, which stay
unresolved by design.
