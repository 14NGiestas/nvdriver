import ghidra.app.script.GhidraScript;
import ghidra.program.model.address.Address;
import ghidra.program.model.mem.Memory;
import ghidra.program.model.symbol.Symbol;

public class ReadVtable extends GhidraScript {
    @Override
    public void run() throws Exception {
        Memory mem = currentProgram.getMemory();
        long base = 0x5d23740L;
        Address a = currentProgram.getAddressFactory().getDefaultAddressSpace().getAddress(base);
        for (int i = 0; i < 0x100; i += 8) {
            Address slot = a.add(i);
            long v = mem.getLong(slot);
            Symbol sym = getSymbolAt(
                    currentProgram.getAddressFactory().getDefaultAddressSpace().getAddress(v));
            println(String.format("vtable+0x%02x = 0x%x %s", i, v, sym == null ? "" : sym.getName()));
        }
    }
}
