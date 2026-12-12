import ghidra.app.decompiler.DecompInterface;
import ghidra.app.decompiler.DecompileResults;
import ghidra.app.script.GhidraScript;
import ghidra.program.model.address.Address;
import ghidra.program.model.listing.Function;
import ghidra.program.model.symbol.Symbol;

import java.io.FileWriter;
import java.util.List;

public class DecompileNamed extends GhidraScript {
    @Override
    protected void run() throws Exception {
        String[] args = getScriptArgs();
        if (args.length < 2) {
            printerr("usage: DecompileNamed <out.txt> <symbol> [<symbol>...]");
            return;
        }
        DecompInterface ifc = new DecompInterface();
        ifc.openProgram(currentProgram);
        try (FileWriter out = new FileWriter(args[0])) {
            for (int i = 1; i < args.length; i++) {
                String name = args[i];
                Function f = null;
                List<Function> fs = getGlobalFunctions(name);
                if (!fs.isEmpty()) {
                    f = fs.get(0);
                } else {
                    Symbol sym = getSymbol(name, null);
                    if (sym != null) {
                        Address a = sym.getAddress();
                        if (getFunctionAt(a) == null) {
                            disassemble(a);
                        }
                        f = getFunctionAt(a);
                    }
                }
                out.write("==== " + name + " ====\n");
                if (f == null) {
                    out.write("(not found)\n");
                    continue;
                }
                out.write("entry " + f.getEntryPoint() + "\n");
                DecompileResults res = ifc.decompileFunction(f, 600, monitor);
                if (res.decompileCompleted()) {
                    out.write(res.getDecompiledFunction().getC());
                } else {
                    out.write("(decompile failed: " + res.getErrorMessage() + ")\n");
                }
                out.write("\n");
            }
        } finally {
            ifc.dispose();
        }
    }
}
