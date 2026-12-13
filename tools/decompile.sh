#!/bin/sh
# usage: decompile.sh <out.txt> <symbol> [<symbol>...]
out=$1
shift
exec env JAVA_OPTS=-Xmx4g /nix/store/fmq91062wv1azw7jn51phdrp2zp0f1pc-ghidra-12.1.2/bin/ghidra-analyzeHeadless \
  /home/agent/ghidra-full nvk580full -process nvk.rel.o -noanalysis \
  -scriptPath /home/agent/nvdriver/tools/ghidra \
  -postScript DecompileNamed.java "$out" "$@"
