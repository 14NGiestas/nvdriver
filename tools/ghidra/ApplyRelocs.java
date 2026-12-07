import ghidra.app.script.GhidraScript;
import ghidra.program.model.mem.Memory;
import ghidra.program.model.mem.MemoryBlock;

import java.nio.file.Files;
import java.nio.file.Path;

public class ApplyRelocs extends GhidraScript {
    @Override
    public void run() throws Exception {
        Memory mem = currentProgram.getMemory();
        int applied = 0, skipped = 0;
        for (String line : Files.readAllLines(Path.of("/tmp/nvrs-work/relocs.txt"))) {
            String[] p = line.trim().split("\\s+");
            if (p.length != 3) {
                continue;
            }
            MemoryBlock b = mem.getBlock(p[0]);
            if (b == null) {
                skipped++;
                continue;
            }
            if (!b.isWrite()) {
                b.setWrite(true);
            }
            long loc = Long.parseUnsignedLong(p[1], 16);
            long target = Long.parseUnsignedLong(p[2], 16);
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
