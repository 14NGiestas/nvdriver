import ghidra.app.decompiler.DecompInterface;
import ghidra.app.decompiler.DecompileResults;
import ghidra.app.script.GhidraScript;
import ghidra.program.model.address.Address;
import ghidra.program.model.listing.Function;
import ghidra.program.model.symbol.Symbol;

import java.io.FileWriter;
import java.util.List;

public class DecompileFifo extends GhidraScript {
    private static final String[] NAMES = {
        "_nv028267rm", "_nv028266rm", "_nv028203rm", "_nv028192rm",
        "_nv015976rm", "_nv015977rm", "_nv055557rm", "_nv055489rm",
        "_nv028159rm", "_nv040436rm", "_nv040437rm",
    };

    private Function ensure(String name) throws Exception {
        List<Function> fs = getGlobalFunctions(name);
        if (!fs.isEmpty()) {
            return fs.get(0);
        }
        Symbol sym = getSymbol(name, null);
        if (sym == null) {
            return null;
        }
        Address a = sym.getAddress();
        if (getFunctionAt(a) == null) {
            disassemble(a);
            if (getFunctionAt(a) == null) {
                createFunction(a, name);
            }
        }
        return getFunctionAt(a);
    }

    @Override
    public void run() throws Exception {
        DecompInterface ifc = new DecompInterface();
        ifc.toggleCCode(true);
        ifc.toggleSyntaxTree(false);
        ifc.openProgram(currentProgram);
        for (String name : NAMES) {
            Function f = ensure(name);
            if (f == null) {
                println("MISSING " + name);
                continue;
            }
            DecompileResults res = ifc.decompileFunction(f, 120, monitor);
            String out = res.decompileCompleted() && res.getDecompiledFunction() != null
                    ? res.getDecompiledFunction().getC()
                    : "// decompile failed: " + res.getErrorMessage();
            try (FileWriter w = new FileWriter("/tmp/nvrs-work/decomp_" + name + ".c")) {
                w.write(out);
            }
            println("DECOMPILED " + name + " bytes=" + out.length());
        }
        ifc.dispose();
    }
}
