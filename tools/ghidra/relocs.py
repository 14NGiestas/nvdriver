#!/usr/bin/env python3
"""Emit absolute relocations of a relocatable ELF as "SEC LOC TSEC TOFF" lines.

SEC/LOC: section and offset of the relocated field.
TSEC/TOFF: target section and offset of the final value (symbol + addend).
Only absolute types are emitted (32S, 32, 64); PC-relative calls stay as the
disassembler resolves them. Parses readelf output by columns, not by locale.
"""
import os
import re
import subprocess
import sys

path = sys.argv[1]
ABS = {"R_X86_64_32S", "R_X86_64_32", "R_X86_64_64"}

sec_by_index = {}
for line in subprocess.run(env=dict(os.environ, LC_ALL="C"), args=["readelf", "-SW", path], capture_output=True, text=True,
                           check=True).stdout.splitlines():
    m = re.match(r"\s*\[\s*(\d+)\]\s+(\S+)", line)
    if m:
        sec_by_index[int(m.group(1))] = m.group(2)

sym_by_index = {}
for line in subprocess.run(env=dict(os.environ, LC_ALL="C"), args=["readelf", "-sW", path], capture_output=True, text=True,
                           check=True).stdout.splitlines():
    m = re.match(r"\s*(\d+):\s+([0-9a-f]+)\s+(\d+)\s+(\S+)\s+(\S+)\s+(\S+)\s+(?:(\d+)\s+(\S+)|(\S+))\s*$", line)
    if not m:
        continue
    index, value, _size, _type, _bind, _vis, ndx, name, abs_name = m.groups()
    if ndx is not None:
        sym_by_index[int(index)] = (int(ndx), int(value, 16), name)
    elif abs_name is not None:
        sym_by_index[int(index)] = (0, int(value, 16), abs_name)

current_sec = None
out = []
for line in subprocess.run(env=dict(os.environ, LC_ALL="C"), args=["readelf", "-rW", path], capture_output=True, text=True,
                           check=True).stdout.splitlines():
    m = re.match(r"Relocation section '(\S+)'", line)
    if m:
        rel = m.group(1)
        for prefix in (".rela", ".rel"):
            if rel.startswith(prefix):
                rel = rel[len(prefix):]
                break
        current_sec = rel if rel.startswith(".") else "." + rel
        continue
    m = re.match(r"\s*([0-9a-f]+)\s+[0-9a-f]+\s+(\S+)\s+[0-9a-f]+\s+(\S+)(?:\s+\+\s+([0-9a-f]+))?\s*$", line)
    if not m or current_sec is None:
        continue
    offset, rtype, sym, addend_hex = m.groups()
    if rtype not in ABS:
        continue
    addend = int(addend_hex, 16) if addend_hex else 0
    if sym.isdigit():
        ndx, value, _ = sym_by_index.get(int(sym), (0, 0, ""))
    else:
        ndx, value = (next((k for k, v in sec_by_index.items() if v == sym), 0), 0)
    tsec = sec_by_index.get(ndx)
    if tsec is None:
        continue
    out.append(f"{current_sec} {int(offset, 16):x} {tsec} {value + addend:x}")

sys.stdout.write("\n".join(out) + "\n")
print(f"emitted {len(out)} relocations", file=sys.stderr)
