#!/usr/bin/env python3
"""Emulate the original FIFO load path, auto-expanding the relocated set.

Each emulation attempt links the current root set (plus the transitive call and
vtable closure from _fifo_oracle_elf-style expansion). When execution faults in
an unrelocated .text function, that function is added and the attempt restarts,
so the set converges without hand-picking callees. No GPU, no kernel.
"""

import struct
import sys
from pathlib import Path

sys.path.insert(0, "/home/agent/nvdriver/tools")
from _fifo_oracle_elf import (  # noqa: E402
    SHN_UNDEF,
    discover_rm_object,
    parse_elf64_rm_object,
    require_unicorn,
)

TEXT = 0x10000000
RO = 0x18000000
DATA = 0x30000000
STACK = 0x40000000
STUB = 0x50000000
STOP = 0x60000000
SLOT = 0x7f00000000
HEAP = DATA + 0x380000
CAP = 700

BASE_ROOTS = ["_nv028025rm", "_nv054454rm", "_nv054844rm", "_nv040436rm",
              "_nv006688rm", "_nv011488rm", "_nv011486rm"]


def expand(parsed, roots, cap):
    syms = parsed["defined"]
    symbols = parsed["symbols"]
    ti = parsed["section_index"](".text")
    ri = parsed["section_index"](".rodata")
    text_relocs = list(parsed["iter_relocations"](".rela.text"))
    ro_relocs = {}
    for off, sym_idx, _kind, _addend in parsed["iter_relocations"](".rela.rodata"):
        if symbols[sym_idx]["st_shndx"] == ti:
            ro_relocs.setdefault(off, []).append(symbols[sym_idx]["name"])
    spans = {n: (syms[n]["st_value"], syms[n]["st_size"]) for n in roots if n in syms}
    changed = True
    while changed and len(spans) < cap:
        changed = False
        pending = list(spans.values())
        for off, sym_idx, _kind, addend in text_relocs:
            if not any(a <= off < a + size for a, size in pending):
                continue
            sym = symbols[sym_idx]
            if sym["st_shndx"] == ti and sym["name"] and sym["name"] not in spans:
                spans[sym["name"]] = (syms[sym["name"]]["st_value"], syms[sym["name"]]["st_size"])
                changed = True
            elif sym["st_shndx"] == ri:
                for slot in range(addend, addend + 0x200, 4):
                    for name in ro_relocs.get(slot, ()):
                        if name and name not in spans:
                            spans[name] = (syms[name]["st_value"], syms[name]["st_size"])
                            changed = True
    return sorted(spans)


def link(parsed, names):
    symbols = parsed["symbols"]
    syms = parsed["defined"]
    text = bytearray(parsed["section_bytes"](".text"))
    ro = bytearray(parsed["section_bytes"](".rodata"))
    ti = parsed["section_index"](".text")
    ri = parsed["section_index"](".rodata")
    spans = [(syms[n]["st_value"], syms[n]["st_size"]) for n in names]
    external = {}

    def reloc_into(buf, relocs, base):
        for off, sym_idx, kind, addend in relocs:
            if base != TEXT and not any(a <= off < a + size for a, size in spans):
                continue
            symbol = symbols[sym_idx]
            shndx = symbol["st_shndx"]
            if shndx == ti:
                target = TEXT + symbol["st_value"]
            elif shndx == ri:
                target = RO + symbol["st_value"]
            elif shndx == SHN_UNDEF:
                target = external.setdefault(
                    symbol["name"], STUB + 0x100 + 16 * len(external)
                )
            else:
                target = DATA + symbol["st_value"]
            value = target + addend
            if kind in (2, 4):
                value -= base + off
            if kind in (1, 10):
                struct.pack_into("<Q", buf, off, value & 0xFFFFFFFFFFFFFFFF)
            else:
                struct.pack_into("<i", text if base == TEXT else buf, off, value)

    reloc_into(text, parsed["iter_relocations"](".rela.text"), TEXT)
    for rela, buf, base in ((".rela.rodata", ro, RO), (".rela.data", None, DATA)):
        if buf is not None:
            reloc_into(buf, parsed["iter_relocations"](rela), base)
    return text, ro, external


def attempt(parsed, unicorn, x86, roots):
    names = expand(parsed, roots, CAP)
    text, ro, external = link(parsed, names)
    uc = unicorn.Uc(unicorn.UC_ARCH_X86, unicorn.UC_MODE_64)
    uc.mem_map(TEXT, (len(text) + 0xFFF) & ~0xFFF)
    uc.mem_write(TEXT, bytes(text))
    uc.mem_map(RO, (len(ro) + 0xFFF) & ~0xFFF)
    uc.mem_write(RO, bytes(ro))
    uc.mem_map(DATA, 0x400000)
    # Absent optional sub-objects are null pointers: a zero page lets the
    # original code take its "absent" branches instead of faulting.
    uc.mem_map(0, 0x100000)
    uc.mem_map(STACK, 0x10000)
    uc.mem_map(STUB, 0x10000)
    uc.mem_map(STOP, 0x10000)
    uc.mem_map(SLOT, 0x20000)

    regs, writes, heap, calls, recorded = {}, [], [HEAP], {}, []
    regs[0x2004] = 0x2  # PBDMA count (GM108 has two)
    hooks = {addr: name for name, addr in external.items()}
    hooks[STUB + 0x8] = "alloc_hook"
    uc.mem_write(DATA + 0x39e50, struct.pack("<Q", STUB + 0x8))

    def ret(emu, value):
        sp = emu.reg_read(x86.UC_X86_REG_RSP)
        target = struct.unpack("<Q", emu.mem_read(sp, 8))[0]
        emu.reg_write(x86.UC_X86_REG_RAX, value)
        emu.reg_write(x86.UC_X86_REG_RSP, sp + 8)
        emu.reg_write(x86.UC_X86_REG_RIP, target)

    def on_code(emu, address, _size, _user):
        if address == STOP:
            emu.emu_stop()
            return
        if SLOT <= address < SLOT + 0x20000:
            recorded.append((address - SLOT, emu.reg_read(x86.UC_X86_REG_RDI),
                             emu.reg_read(x86.UC_X86_REG_RSI), emu.reg_read(x86.UC_X86_REG_RDX)))
            ret(emu, 0)
            return
        if address == TEXT + 0x51c74a:
            print("rbx at write:", hex(emu.reg_read(x86.UC_X86_REG_RBX)))
        if address == TEXT + 0x51b14d:
            print("51b14d r12:", hex(emu.reg_read(x86.UC_X86_REG_R12)),
                  "r10:", hex(emu.reg_read(x86.UC_X86_REG_R10)),
                  "rbx:", hex(emu.reg_read(x86.UC_X86_REG_RBX)))
        name = hooks.get(address)
        if not name:
            return
        calls[name] = calls.get(name, 0) + 1
        if name.startswith("__x86_indirect_thunk_"):
            target = emu.reg_read(x86.UC_X86_REG_RAX)
            sp = emu.reg_read(x86.UC_X86_REG_RSP)
            retaddr = struct.unpack("<Q", emu.mem_read(sp, 8))[0]
            print(f"thunk_rax -> 0x{target:x} from 0x{retaddr:x}")
            emu.reg_write(x86.UC_X86_REG_RIP, target)
        elif name == "_nv053907rm":
            ret(emu, regs.get(emu.reg_read(x86.UC_X86_REG_RCX), 0))
        elif name == "_nv053912rm":
            reg = emu.reg_read(x86.UC_X86_REG_RCX)
            val = emu.reg_read(x86.UC_X86_REG_R8)
            writes.append((reg, val))
            regs[reg] = val
            ret(emu, 0)
        elif name == "alloc_hook":
            size = emu.reg_read(x86.UC_X86_REG_RSI)
            p = (heap[0] + 0xFFF) & ~0xFFF
            heap[0] = p + ((size + 0xFFF) & ~0xFFF)
            ret(emu, p)
        elif name == "_nv052687rm":
            size = emu.reg_read(x86.UC_X86_REG_RDI)
            p = (heap[0] + 0xFFF) & ~0xFFF
            heap[0] = p + ((size + 0xFFF) & ~0xFFF)
            ret(emu, p)
        elif name == "_nv052705rm":
            dst = emu.reg_read(x86.UC_X86_REG_RDI)
            val = emu.reg_read(x86.UC_X86_REG_RSI) & 0xFF
            size = emu.reg_read(x86.UC_X86_REG_RDX)
            emu.mem_write(dst, bytes([val]) * size)
            ret(emu, 0)
        else:
            ret(emu, 0)

    uc.hook_add(unicorn.UC_HOOK_CODE, on_code)

    def on_write(emu, access, address, size, value, _user):
        # Direct MMIO writes (BAR0 base is 0 in the fixture).
        if address < 0x100000:
            writes.append((address, value))

    uc.hook_add(unicorn.UC_HOOK_MEM_WRITE, on_write)

    gpu = DATA
    objfifo = DATA + 0x8000
    uc.mem_write(DATA + 0x8, struct.pack("<Q", DATA + 0x20000))
    # Global tables (e.g. the 0xe8-byte entries at 0x5b60) hold function pointers:
    # give every field a callable probe stub; specific pointers are set below.
    # HAL fields alternate 32- and 64-bit. With the stub region at 0x7f00000000
    # (canonical, high half 0x7f) every view is mapped: the full value and its low
    # half in the stub region, its high half (0x7f) in the zero page.
    FIXTURE = SLOT + 0x1000
    for off in range(0x100, 0x40000, 8):
        uc.mem_write(DATA + off, struct.pack("<Q", FIXTURE))
    uc.mem_write(DATA + 0x20000 + 0x1e0, struct.pack("<Q", DATA + 0x30000))
    for slot in range(0, 0x800, 8):
        uc.mem_write(objfifo + slot, struct.pack("<Q", SLOT + slot))
    for slot, name in ((0x660, "_nv054454rm"), (0x668, "_nv054844rm"), (0x1d8, "_nv040436rm")):
        uc.mem_write(objfifo + slot, struct.pack("<Q", TEXT + parsed["defined"][name]["st_value"]))
    # Maxwell HAL slots recovered by emulating _nv005912rm: point the FIFO slots at
    # the real chip functions; the convergence loop relocates them if it faults.
    hal = {}
    for line in open("/tmp/nvrs-work/hal_slots.txt"):
        parts = line.split()
        hal[int(parts[0][3:], 16)] = int(parts[2], 16)
    for slot in (0x118, 0x128, 0x140, 0x150, 0x1d0):
        if slot in hal:
            uc.mem_write(objfifo + slot, struct.pack("<Q", TEXT + hal[slot]))
    for helper in ("_nv053907rm", "_nv053912rm"):
        hooks[TEXT + parsed["defined"][helper]["st_value"]] = helper

    for reg in (x86.UC_X86_REG_RAX, x86.UC_X86_REG_RBX, x86.UC_X86_REG_RCX,
                x86.UC_X86_REG_RDX, x86.UC_X86_REG_RSI, x86.UC_X86_REG_RDI,
                x86.UC_X86_REG_R8, x86.UC_X86_REG_R9, x86.UC_X86_REG_R12):
        uc.reg_write(reg, 0)
    uc.reg_write(x86.UC_X86_REG_RSP, STACK + 0xFFF8)
    uc.mem_write(STACK + 0xFFF8, struct.pack("<Q", STOP))
    uc.reg_write(x86.UC_X86_REG_RBP, STACK + 0x8000)
    uc.reg_write(x86.UC_X86_REG_RDI, gpu)
    uc.reg_write(x86.UC_X86_REG_RSI, objfifo)
    # Callee-saved output pointer used by the HAL chain: give it fixture memory.
    uc.reg_write(x86.UC_X86_REG_RBX, DATA + 0x7000)
    try:
        uc.emu_start(TEXT + parsed["defined"]["_nv028025rm"]["st_value"], STOP, count=5_000_000)
    except Exception as error:
        return False, uc.reg_read(x86.UC_X86_REG_RIP) - TEXT, names, error

    # FIFO PostLoad (`kfifoStatePostLoad_GM107`) in the same image.
    uc.reg_write(x86.UC_X86_REG_RSP, STACK + 0xFFF8)
    uc.mem_write(STACK + 0xFFF8, struct.pack("<Q", STOP))
    uc.reg_write(x86.UC_X86_REG_RDI, gpu)
    uc.reg_write(x86.UC_X86_REG_RSI, objfifo)
    uc.reg_write(x86.UC_X86_REG_RDX, 0)
    try:
        uc.emu_start(TEXT + parsed["defined"]["_nv040427rm"]["st_value"], STOP, count=5_000_000)
    except Exception as error:
        return False, uc.reg_read(x86.UC_X86_REG_RIP) - TEXT, names, error

    print("protocol slots:", ", ".join(f"0x{slot:x}" for slot, _, _, _ in recorded))
    print("mmio writes:", ", ".join(f"0x{reg:x}=0x{val:x}" for reg, val in writes[:60]))
    return True, None, names, None


def main() -> int:
    unicorn, x86 = require_unicorn()
    parsed = parse_elf64_rm_object(discover_rm_object())
    roots = list(BASE_ROOTS)
    known = {s["st_value"]: s["name"] for s in parsed["symbols"]
             if s["st_shndx"] == parsed["section_index"](".text") and s["name"] and s["st_type"] == 2}
    for step in range(400):
        ok, fault, names, error = attempt(parsed, unicorn, x86, roots)
        if ok:
            print(f"converged after {step} additions, {len(names)} functions selected")
            return 0
        hit = None
        for start in sorted(known, reverse=True):
            if start <= fault:
                hit = known[start]
                break
        if hit is None or hit in roots:
            print(f"fault at 0x{fault:x} ({hit}), cannot expand further: {error}")
            return 1
        print(f"add {hit} (fault at 0x{fault:x})")
        roots.append(hit)
    print("did not converge")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
