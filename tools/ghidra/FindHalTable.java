import ghidra.app.script.GhidraScript;
import ghidra.program.model.address.Address;
import ghidra.program.model.listing.Instruction;
import ghidra.program.model.listing.Listing;
import ghidra.program.model.mem.Memory;
import ghidra.program.model.mem.MemoryBlock;
import ghidra.program.model.symbol.Symbol;
import ghidra.program.model.symbol.SymbolTable;

import java.util.ArrayList;
import java.util.HashSet;
import java.util.List;
import java.util.Set;

public class FindHalTable extends GhidraScript {
    @Override
    public void run() throws Exception {
        Memory mem = currentProgram.getMemory();
        SymbolTable st = currentProgram.getSymbolTable();
        Set<Long> funcs = new HashSet<>();
        for (Symbol sym : st.getAllSymbols(true)) {
            Address a = sym.getAddress();
            if (a != null && a.isMemoryAddress()) {
                funcs.add(a.getOffset());
            }
        }
        println("symbols: " + funcs.size());

        // Scan every initialized block for 32-bit values that equal a known symbol
        // address; cluster adjacent hits (gap <= 0x100).
        List<long[]> clusters = new ArrayList<>();
        List<String> where = new ArrayList<>();
        for (MemoryBlock b : mem.getBlocks()) {
            if (!b.isInitialized() || b.isExecute()) {
                continue;
            }
            long start = b.getStart().getOffset();
            long end = b.getEnd().getOffset();
            long hitStart = -1, hitEnd = -1;
            for (long off = start; off + 4 <= end; off += 4) {
                int v;
                try {
                    v = mem.getInt(b.getStart().add(off - start));
                } catch (Exception e) {
                    break;
                }
                boolean isFn = funcs.contains(v & 0xffffffffL);
                if (isFn) {
                    if (hitStart < 0) {
                        hitStart = off;
                    } else if (off - hitEnd > 0x100) {
                        clusters.add(new long[] { hitStart, hitEnd });
                        where.add(b.getName());
                        hitStart = off;
                    }
                    hitEnd = off;
                }
            }
            if (hitStart >= 0) {
                clusters.add(new long[] { hitStart, hitEnd });
                where.add(b.getName());
            }
        }
        println("clusters with function pointers: " + clusters.size());
        for (int i = 0; i < clusters.size(); i++) {
            long[] c = clusters.get(i);
            if (c[1] - c[0] >= 8) {
                println(String.format("cluster %s 0x%08x..0x%08x (%d bytes)",
                        where.get(i), c[0], c[1], c[1] - c[0] + 4));
            }
        }

        // Does any instruction operand reference the HAL table range?
        Listing listing = currentProgram.getListing();
        long lo = -1, hi = -1;
        for (int i = 0; i < clusters.size(); i++) {
            long[] c = clusters.get(i);
            if (c[1] - c[0] >= 8 && (lo < 0 || c[0] > 0xbd0000 && c[0] < 0xbd2000)) {
                lo = c[0];
                hi = c[1];
            }
        }
        println(String.format("selected range 0x%x..0x%x", lo, hi));
        int refs = 0;
        for (Instruction insn : listing.getInstructions(true)) {
            for (int op = 0; op < insn.getNumOperands(); op++) {
                Object[] objs = insn.getOpObjects(op);
                for (Object o : objs) {
                    if (o instanceof ghidra.program.model.scalar.Scalar) {
                        long v = ((ghidra.program.model.scalar.Scalar) o).getUnsignedValue();
                        if (v >= lo && v <= hi) {
                            println("REF " + insn.getAddress() + " " + insn);
                            refs++;
                        }
                    }
                }
            }
        }
        println("references into range: " + refs);
    }
}
