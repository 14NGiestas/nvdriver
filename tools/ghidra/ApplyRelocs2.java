import ghidra.app.script.GhidraScript;
import ghidra.program.model.mem.Memory;
import ghidra.program.model.mem.MemoryBlock;

import java.nio.file.Files;
import java.nio.file.Path;

/** Applies absolute relocations listed as "SEC LOC TSEC TOFF" to the loaded image. */
public class ApplyRelocs2 extends GhidraScript {
    @Override
    public void run() throws Exception {
        Memory mem = currentProgram.getMemory();
        int applied = 0, skipped = 0;
        for (String line : Files.readAllLines(Path.of("/tmp/gh/relocs.txt"))) {
            String[] p = line.trim().split("\\s+");
            if (p.length != 4) {
                continue;
            }
            MemoryBlock b = mem.getBlock(p[0]);
            MemoryBlock t = mem.getBlock(p[2]);
            if (b == null || t == null) {
                skipped++;
                continue;
            }
            if (!b.isWrite()) {
                b.setWrite(true);
            }
            long loc = Long.parseUnsignedLong(p[1], 16);
            long target = t.getStart().add(Long.parseUnsignedLong(p[3], 16)).getOffset();
            try {
                mem.setInt(b.getStart().add(loc), (int) target);
                applied++;
            } catch (Exception e) {
                skipped++;
            }
        }
        println("relocations applied=" + applied + " skipped=" + skipped);
    }
}
