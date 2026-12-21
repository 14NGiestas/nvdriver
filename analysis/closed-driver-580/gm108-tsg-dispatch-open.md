# GM108 CUDA context: why PFIFO never dispatches the TSG

Status 2026-12-07. Open question, evidence and next REA steps for the Maxwell
(`GM107`/`GM108`) host-channel path. Written after live reproduction on
`0000:01:00.0` (GM108, 10de:134d) with the exact 580.178.04 userspace.

## Symptom

`cuInit` and `cuDeviceGet` succeed, `cuCtxCreate_v2` hangs. The process spins in
userspace (`utime` grows, `stime` flat, `wchan` 0): libcuda busy-waits on a
mapped page, almost certainly the channel USERD `GP_GET`, which never advances.

## Live evidence (notes in dmesg, `0x524c....`/`0x4c47....` codes)

- Runlist submit completes: `NV_PFIFO_ENG_RUNLIST(0)` PENDING clears, no
  `SCHED_ERROR` is raised any more after the encoding fixes.
- `NV_PFIFO_ENG_RUNLIST(0) = 0x00000011` at first teardown: `LENGTH` (bits 15:0)
  17, PENDING clear.
- Channel is bound and enabled: CCSR status reads `0x11000001` (matches the
  V100 reference expectation).
- RAMFC (read back through PRAMIN): distinct `GP_BASE` per channel
  (`0x2_00XX0000`, 1024 entries), USERD pointer and ChID all correct.
- USERD at teardown: `GP_PUT (0x8c) = 1`, `GP_GET (0x88) = 0` for every channel:
  the kick happened, nothing consumed it.
- Scheduler idle at first teardown: `0x2630 = 0`, `0x2638 = 0`, `0x263c = 0`,
  `0x2a00 = 0`, `0x2100 = 0`, `NV_PFIFO_ENGINE_STATUS(0..2)` show no context.
- PBDMA0/1 (the only GM108 PBDMAs) error latches are clean; PBDMA2..13 read
  the `0xbadxxxxx` PRI sentinel because they do not exist.
- `NV_PFIFO_INTR_SCHED_ERROR (0x254c)` code was `0x20` in the runs where it was
  read; neither the GV100 reference header nor Nouveau decodes `0x20`.

## Channel preconditions verified against the reference checklist

Bind and enable (`CCSR 0x11000001`), USERD pointer, ChID, per-channel `GP_BASE`, and the GR
context commit (`RAMFC 0xac = 0x30000`, `0x210 = ctx_va | 4`, `0x214 = ctx_va >> 32`) all
match. The host doorbell is not the blocker: writing both the Maxwell offset (`0x810056`)
and the GV100 offset (`0x810090`) with the ChID changed nothing (`GP_GET` stayed 0).

## Already fixed and verified live in this line

- Maxwell 8-byte runlist entries: channel entry `[chid, inst >> 12]`
  (Nouveau `gm107_runl_insert_chan`), TSG header in the `gk110_runl_insert_cgrp`
  layout. These removed the `RUNLIST_FETCH_BUSY` / `SCHED_ERROR` stall.
- CCSR enable trigger is `0x400` (bit 10), not `0x100`.
- UVM `0x1b` channel resources only for GR engine channels (a CE channel in the
  same TSG has none; UVM ignores `base`/`length` when the count is 0).

## Ruled out

- Runlist image malformed or referencing unbound channels (image matches CCSR).
- Channel not bound/enabled.
- RAMFC fields missing.
- PBDMA error latches (the `0xbad` reads are absent hardware).
- A tight ioctl retry loop (histogram: no control hotter than ~90 calls).

## Next REA steps (needs the closed object; `nv-kernel.o_binary` from the .run)

1. Find the runlist entry writer. `fifo.md` line 71/180: object at
   `OBJFIFO+0x858`, methods `+0x48` (channel) and `+0x50` (TSG header), created
   by `_nv028064rm`. Recover the vtable by emulating `_nv028064rm` with
   binder-selected tables (the repo's Unicorn oracle harness pattern), or by
   reading the packed HAL table referenced around `.data` offset `0xbd0b4b`
   (32-bit function pointers, `R_X86_64_32S` relocations).
2. Compare the Maxwell TSG header bytes the original writes with ours.
   Ours: `(members << 26) | (128 << 18) | (3 << 14) | 0x2000 | tsg`. The
   `128 << 18` / `3 << 14` fields correspond to timeslice timeout `0x80` /
   scale `3`, the same values the V100 trace shows at bits `18..25` / `14..17`.
3. Trace the TSG activation. After the runlist submit the original services the
   runlist event (`R 0x100, R 0x2100, R 0x2140, R 0x2a00, W 0x2a00, R 0x2100`)
   and the trace shows the hardware raising `INTR_0` bit 30. Our submits raise
   nothing. Find where the original triggers the first timeslice (PTIMER alarm
   writes `0x9420..0x9428` were seen in the trace but not attributed; see
   `fifo.md` open question 3) and whether `NV_PFIFO_PREEMPT (0x2634)` is used.
4. Check the engine-to-PBDMA assignment for GM108 (`fifo.md` line 95: engine
   info rows carry two PBDMA ids at `+0x40/+0x44`; table built by `_nv027760rm`
   from PTOP) against what our `engine_runlist` mapping assumes.
5. Resolve the CE2 runlist mapping: `gm108-full-test` maps CE2 (engine 11) to
   runlist 6 with the generic `11..=17 => engine - 5`, while a later version on
   `gm108-bit-i-devinit` special-cases Maxwell CE2 as sharing runlist 0 with
   GR0 (GRCE). Only one can match the hardware; check which channels of the
   CUDA TSG are affected.
6. Reconsider `MC_SERVICE_INTERRUPTS`: our handler is a stub returning OK; the
   original `_nv058224rm` dispatches into the FIFO ISR `_nv037739rm` and other
   engine services. libcuda calls it ~89 times per run.

## HAL assignment: `_nv005912rm`

`objdump` on `.text+0xbd0a00` (inside `_nv005912rm`, the chip HAL initializer) shows
function pointers stored into object fields under architecture masks, e.g.
`movq $imm, 0x1d8(%rdi)` with `R_X86_64_32S _nv040437rm` (the doorbell) only after
`cmp $0x3,%ecx; jne ...`, and neighbors gated by `bt %rcx` against masks like
`0x9f8fc00`, `0x19f8fc00`, `0x3e0`, `0xff000000`, `0xfc000000`. So whether Maxwell gets a
doorbell function at `+0x1d8` at all is decided by the arch id in `%ecx` - decode the mask
bit for GM108 before assuming the doorbell exists on Maxwell (the live write to
`0x810056`/`0x810090` changed nothing either way).

Note on coordinates: `readelf -r` offsets are relative to the relocation's own section
(`R_X86_64_PC32 ... _nv040437rm` is in `.rela.text`, so `.text+0xbd0b5f`); always read the
preceding `Relocation section` line (with `LC_ALL=C` - the host locale is Portuguese).

## Doorbell HAL per architecture

The arch id in `_nv005912rm` is the 5-bit `PMC_BOOT_42` architecture value from
object+0x10 (Maxwell1 = `0x11`). For `0x11` the `+0x1d8` slot receives `_nv040436rm`, which
writes `u32(FIFO+0x416c) + 0x30090` - the same doorbell address family as GV100's
`_nv040437rm` (`0x810090` when the base is `0x510000`; `_nv029315rm` hands out
`base+0x30080/0x30084` as the usermode time words). So Maxwell does have a doorbell path,
and writing `0x810090`/`0x810056` with the ChID on live hardware changed nothing - the kick
is not the blocker. `_nv040435rm` (returns `0x56`) is assigned elsewhere and is not the
doorbell register.

## Schedule path does not touch the preempt/activation registers

A direct-call reachability search (depth 8) over the annotated disassembly shows
`_nv028267rm` cannot reach any of the functions that write `0x2634`/`0x2638`
(`_nv028103rm`, `_nv028338rm`, `_nv040364rm`, `_nv028344rm`, `_nv028063rm`,
`_nv027673rm`). Vtable calls break the direct graph, so this is not conclusive, but together
with the idle `SCHED_STATUS` and absent runlist event it points at the hardware never being
asked to schedule the first timeslice - or at an entry field the scheduler rejects silently.

## Runlist-owner vtable resolved

`_nv006688rm` (owner ctor, 0xdc18 bytes) stores the owner vtable pointer `0x4da68c0`
(`[D]`, the one `fifo.md` cites). In the Ghidra program the three packed sub-tables start at
`0x5d23740` (`.rodata` base `0xf7e880` + `0x4da68c0`). Slots:

- `+0x48 = _nv011488rm` (channel entry), `+0x50 = _nv011486rm` (TSG header) - both thunks
  that forward to `*(owner+0x18)` vtable slots `+0xa0` (channel) and `+0xb8` (TSG).
- The same packed region also holds `_nv040062rm`, `_nv040063rm`, `_nv040064rm` and
  `_nv006169rm`; `_nv040063rm` decompiles to channel/engine setup (not a plain entry writer).
- `_nv003389rm` (the sub-object init at owner+0x10) decompiles to a plain `return 0`, so
  `*(owner+0x18)` is set elsewhere.
- Dynamically confirmed in Unicorn (harness: relocate both thunks, synthetic owner,
  probe vtable): `_nv011488rm` calls `*(owner+0x18) + 0xa0` with rdi = owner+0x18, and
  `_nv011486rm` calls `*(owner+0x18) + 0xb8` with rsi = owner+0x18. The packed region at
  `0x4da68c0` is a sequence of 0x18-byte engine records `{func, 0x40, packed, data_ptr}`,
  not a plain vtable, so the real sub-vtable is runtime state.
- Next: find the writer of owner+0x18 (grep the 39 KB `_nv028064rm`/owner-ctor C for
  `+ 0x18` stores), then apply the thunk offsets to the real vtable; all decompiled C is in
  `/tmp/nvrs-work/decomp_*.c`.

## Vtable chain is runtime-populated past the first hop

`_nv004418rm` (target of `0x4da68f0 + 0xa0`) is itself a thunk: it reads `*(rdi-8)` and
dispatches `+0x1a8`. With rdi = owner+0x18 that reads `*(owner+0x10) = 0x4da68f0` again, and
`0x4da68f0 + 0x1a8` is **zero** in the static image - the slot is populated at runtime by
later object initialization (the `_nv006169rm` constructor sets `0x4da4bc0`-family vtables
on its objects). The emulation harness reproduces exactly this: the owner constructs
correctly, the first thunk dispatches, and the second hop calls a null slot.

Conclusion: finishing the dispatch trace needs the runtime vtable population sequence, not
just the constructor - i.e., the full FIFO load with `InitLocked` as the pre-existing
harness did. The static evidence chain above (thunk offsets, owner layout, arch HAL
assignment) is complete and independent of that.

## Method tour on the constructed owner

Calling every function entry of the owner's vtable (`0x4da68c0`) with the owner as
argument in the emulator: the methods at `+0x18..+0x58` fault reading unmapped memory
(they need the wider FIFO/GPU object graph), and the vtable pointer at `owner+0x10` is never
replaced by a heap copy. So the runtime-populated `+0x1a8` slot is filled by the FIFO
load/`InitLocked` sequence, not by any owner method alone.

## FIFO load protocol traced

`_nv028025rm(GPU, OBJFIFO)` runs in the emulator against a fake OBJFIFO whose every
vtable slot is a hooked stub. It calls, in order and all with `(rdi=GPU, rsi=OBJFIFO)`:
`+0x660, +0x668, +0x1d8` (the doorbell HAL), `+0x1d0, +0x128, +0x540, +0x118, +0x150,
+0x140` (the last two with `rdx=1`). This is the load-time HAL protocol. Mapping each slot to its chip function needs the
per-chip conditions in the HAL assignment code (each slot has many `.text` targets for
different chips; e.g. `_nv055132rm` assigns `+0x660 = _nv054454rm` and
`+0x668 = _nv054844rm` in one device-id range). Running the real HAL functions instead of
stubs needs the BAR0 fixture wired into `_nv053907rm`/`_nv053912rm` and the global HAL
registry `_nv029075rm` initialized (the first real HAL function dereferences its `+0x1e0`
table), i.e. essentially the module init state - the same conclusion as the owner tour.

## FIFO load executes end to end in emulation

`tools/ghidra/fifo_auto_harness.py` runs the original `_nv028025rm(GPU, OBJFIFO)` against
fixtures and auto-converges the relocated set: a fault inside an unrelocated `.text`
function adds that function and restarts (a zero page lets absent optional sub-objects
take their "absent" branches). It converges with 44 functions and no faults, dispatching
HAL slots `0x18, 0x20, 0x18, 0x20, 0x1d0, 0x128, 0x540, 0x150, 0x140` (the `0x660`,
`0x668` and `0x1d8` slots run as real functions) and producing the doorbell write
`0x30090 = 0x40007f48` (with the real `0x510000` base: `0x810090`). This is the FIFO-load
state source the earlier owner-thunk trace was missing.

## PTOP on GM108 and the real parser

Live PTOP dump (`0x22700`, all 64 words) on GM108: `8006183e 80000003 00400005 90828c3e
80000007 001040ad 00000000 00000000 00000000 9403aa3e 8000000f 001060dd` followed by
zeros - i.e. exactly three engine records (engine descriptors 0, 1, 3), no video engine
entry in the PTOP table. The table is
populated and uses the type-based record format decoded from the original `_nv027760rm`
(12 KB C): type = word & 3; type 2 = record (`PBDMA id = bits 21..24`, another id at
`26..29`, bit 5); type 1 = data (`runlist = bits 13:9`, valid flag = bit 2, unlike the
GV100-era parser in `legacy_hal.rs` which tests bit 28); type 3 = engine descriptor
(`bits 2..29`). The PBDMA present mask is read from BAR0 `0x2390 + i*4`. Decoding the
GM108 engine/runlist assignment from this is the next step; it decides whether the fixed
Maxwell mapping in `engine_runlist` matches the hardware.

Tentative manual decode of the live words with that format (not yet verified against the
executing parser): records list engine descriptors 0, 1, 3 with PBDMA ids 0, 4, 0 and data
words whose runlist field is 0 in every case; PBDMA 4 does not exist on GM108, so that
record would be dropped by the presence-mask check. If this reading holds, every GM108
engine in the table sits on runlist 0, which matches the assumption in `engine_runlist`
(GR0 -> 0) and means the TSG-dispatch stall is not a runlist-assignment mismatch.

## PTOP parser runs in emulation

`_nv027760rm` executes under Unicorn with the live GM108 PTOP words seeded into the
mock register file and stub-filled fixture objects (25 functions auto-selected, no
faults). Its first HAL dispatch is stubbed, so no real engine table is produced yet - the
stubbed call is the chip's table-builder HAL, whose Maxwell target is assigned in
`_nv005912rm`. Wiring `GPU+0x558 = _nv054443rm` (the assignment found in `_nv055132rm`)
runs real code that calls `_nv054965rm` and then faults on a stack-passed function
pointer the fixture does not provide - another fixture layer. Getting the hardware's
actual GM108 engine/runlist/PBDMA assignment still needs those stack arguments wired
(or a full FIFO object).

## `0xa9` GPIO derivation (for the EVGA replay)

The contributor's ROM (`evga-gtx750ti-3842-3751.rom`, replay bundle) has its DCB at
`0x5480` (pointer at ROM `0x36`, signature `0x4edcbdcb`, v4.0) and the GPIO table at
`0x4f03` (v4.1, header 6, 32 entries, 5 bytes each: `u32` word + one extra byte read as
`word1` by `dcb_gpio_parse`). Non-unused entries are pins 14, 15, 16, 18, 31 (plus pin 0
function `0x81`), exactly the pins the stock trace programs. Maxwell uses
`gf119_gpio_reset`: per entry, `nvkm_gpio_set` drives the line (`0xd610 + line*4`, mask
`0x3000` from `log[state]` bits), then masks in `(word0 >> 16) & 0xff`, then possibly
`0xd740 + (unk1-1)*4` with the line, and `gf119_gpio_drive` commits via `0xd604 = 1`.
The stock trace shows one combined RMW per pin at `0xd648 + pin*4` followed by the
`0xd604` write/read, so the exact per-pin combination has to be checked against their
hardware before it is implemented.

## GPFIFO VA translation probe

At teardown the channel's installed page directory and the external space's directory
are walked for the GPFIFO VA and for the committed GR context VA (RAMFC `0x210`). Both
directories report `sysmem = true` (`0x524c1940`/`0x524c1b40`/`0x524c1d40` read 1), so
their page tables live in system memory and the PRAMIN (VRAM window) reads of the PDE
return zeros - the walk is an artifact until a system-memory read path is wired. The GR
context commit is independently verified (`0xac = 0x30000`). A note hook on the client
`MAP_MEMORY_DMA` path never fires during the CUDA run, so the channel VA mappings come
from the UVM-side page-table code (`uvm_node.rs`), not from RM map controls - the walk
should move there, where the page-table pages also have kernel CPU mappings.

Note that the UVM page-table writes are themselves already validated against the
original (the UVM CRC oracle passes 76/76), so a raw PTE-encoding bug is unlikely; if the
walk is pursued it is to check that the GPFIFO/context VAs are mapped at all, not their
encoding. `NV_PFIFO_ENG_RUNLIST(0)` `LENGTH` reading 17 after two 9-entry submits is the
other open observation worth checking (a possible resubmission with fewer entries).

A per-submit trace (`0x524c4000 + slot` = runlist << 16 | entry count) was added, and
recent runs have not reached `runlist_submit` at all (`cuCtxCreate_v2` returns `999`
immediately with no nonzero RM/UVM status logged, `INTR_0` clean, eight channels bound at
teardown), while earlier runs submitted runlists and hung in the userspace USERD wait.
Both outcomes are consistent with a channel that never runs (libcuda's wait path either
spins or times out), so treat the submit-path observations as intermittent rather than
attributing them to the 2026-12-08 system rebuild - the root cause is unchanged.

A runlist-preempt kick experiment after each submit (`0x2638 = 1 << runlist`, polled;
`0x524c4100 + rl` readback) only executed on teardown submits (runlist 7, the scrub CE):
the CUDA path still never reaches `runlist_submit` in the current machine state. The kick
hypothesis remains untested; it needs a run that reaches the schedule path again.

## Submit gate decompiled

`_nv028192rm` refuses a submit with `0x40`/`0x65` when `_nv040361rm` says the runlist is
not usable. `_nv040361rm(chip, x, runlist)` is the restricted-runlist check: only when
`GPU+0x52f3` is set and `GPU+0x52f2` is clear does it look up the runlist in the tree at
`KernelFifo+0x428`; otherwise it returns 0 (allowed). It is not the blocker for our run.
`_nv028203rm` then writes `0x2270 = base | target << 28` and
`0x2274 = entries | runlist << 20`, matching our implementation.

## Timeslice suspect

`Engine::set_timeslice` in `rmapi_engine.rs` is a no-op returning OK, and the driver never
programs the PTIMER alarm registers the original writes (`0x9420..0x9428` appeared six
times in the V100 trace, once per scheduled TSG). The software scheduler may need that
alarm for the first timeslice, so this was a prime suspect. It is weakened: the only
`0x9420` writer in the closed object is `_nv059642rm`, which programs the alarm, polls
`PTIMER_TIME`, and retries with doubling timeouts - a generic wait-until-time helper (the
shape of `osDelay`/timeout waits), not a TSG scheduler path. The suspect stays open but is
no longer the leading explanation.

## GM200 working data point (#643, jose-cmd, [H])

A GM200 (Tesla M40) report states CUDA works end to end with this driver line, and lists
exactly two FIFO requirements: `NV_PCCSR_CHANNEL_ENABLE_SET` must be written (we now use the
`0x400` trigger) and TSG entries need the 8-byte gk110 layout with the header
`[0x1020_e007, 0]` for 4 members and TSG 7. That header differs from Nouveau's encoding in
the middle bits: member count at 26:31, the timeslice field at 13:21 (`0x20e000`), TSG id
in 11:0 (Nouveau has `128 << 18 | 3 << 14`). The Maxwell encoder now emits the observed
working value; it cannot be re-tested until the GPU is back in the schedule-reaching
state. The same report adds that Maxwell CE channels need a real TSG preempt (`0x2634`),
which matches our preempt_group implementation.

## HAL id at device+0x6a0 not attributable yet

`_nv055132rm` compares `*(device+0x6a0)` against chip ranges. Three stores exist
(`_nv019820rm`, `_nv028437rm`, `_nv014838rm`); the one in the FIFO range is
`(index + 1) % *(r15+0x6ac)` - a ring index, not obviously a chip id - so matching field
offsets across objects without type information is unreliable. Recovering GM108's value
needs typed object reconstruction (Ghidra types or the FIFO-load harness), not more
symbol greps.

## Stock 580.178.04 driver runs on this GM108

A stock `nvidia.ko` 580.178.04 built for the running kernel (nixpkgs `dc_580.mod`
overridden with the system's `6.18.42` kernel) loads and claims `0000:01:00.0`
(`enabling device (0002 -> 0003)`, `NVRM: loading ... 580.178.04`) and unloads cleanly.
The 595 module ignores the GPU ("No NVIDIA GPU found" - Maxwell support ended with 580)
and legacy_470 has no module for this kernel. Loading the stock driver and then
nvidia_rs did not change the immediate `cuCtxCreate_v2 = 999`, so that failure is not the
"first load after boot" trap described on #856. This also gives a way to capture stock
baseline traces on real GM108 hardware for parity work.

## ROOT-CAUSE LEAD: context buffer size reply (0x20801218)

With the stock 580 driver now running on this GM108, the full RM control sequences
of a WORKING context creation and ours were captured with a gdb syscall tracer and
aligned (deduped entry stops; the traces agree for 54 controls after one extra early
control on our side, `0x503c0102`). The first meaningful divergence is the reply to
`0x20801218` (context buffer sizes):

- stock: object `...19` -> word2 = `0x2fc000` (3 MiB)
- ours:  object `...1a` -> word2 = `0x17000` (94 KiB)

libcuda then abandons: ours' next and final control is `0x20800146`
(`RELEASE_COMPUTE_MODE_RESERVATION`, the abort path), while stock proceeds to
`0xa06c0101` (TSG schedule) and four `0xa06f0103` channel schedules.

Cause: the FECS size discovery in `adapter_start.rs` (~line 2250) queries only method
`0x10` (main) and the engine hardcodes a second `0x1000` buffer, whereas `_nv033633rm`
queries four methods (`0x10`, `0x16`, `0x25`, `0x1a`). Ours reported MAIN = `0x16000`,
which is implausibly small. Next: REA `_nv033633rm` for the four size queries, mailbox
registers and units, then build the full context buffer list.

Measured FECS answers live (naive extra queries of `0x16`, `0x25`, `0x1a` after the
normal `0x10`): `0x14e00`, `0x102c0`, `0x1200`, `0x0`. Their sum is far below the stock
`0x2fc000`, and the extra queries disturbed FECS enough that the open then failed with
`EIO` - so the original's exact query sequence and handshakes must be followed, not
improvised (diagnostic reverted). No `0x2fb000`/`0x2fc000` constants exist in the closed
object, so the stock total is probably computed, not a table entry.

## 0x20801218 handler chain

The original handler for `0x20801218` is `_nv058163rm` (control table id 58163). It
delegates into the GR context-buffer machinery: `_nv041164rm` then `_nv000114rm` /
`_nv041110rm` / `_nv041111rm` / `_nv041112rm`, allocating a `count * 0x50` descriptor
array. The size total is therefore computed there, not from the FECS image-size mailbox
alone (the FECS answers we can read are far smaller than the stock total). `_nv041112rm`
sorts a `count * 0x50` descriptor array and drives `_nv041099rm` per entry. `_nv041111rm`
computes the count: it counts the nonzero entries among ten engine buffer pointers from
`_nv041022rm` and adds 3 - so the original context has up to 13 buffers, while our driver
builds only two (MAIN from FECS plus a hardcoded `0x1000`). Each descriptor's size is the
memory object's size (`_nv041099rm`), so the `0x2fc000` total is the sum over those
buffers. Implementing the real buffer set is the proper fix for the size reply.
`_nv041022rm` shows the source: the GR engine object's table at `+0x1e0`, entries of
`0x60` bytes indexed by the buffer number, each carrying its size at `+0x38` (the field
`_nv041099rm` copies into the descriptor). Our `ContextBuffer { size, alignment }` array
is the same model - it just needs the full set of entries and their sizes. The table is
written from six sites in the closed object. In `_nv040182rm` it is published only when
`(engine+0x1b5) & 0x20` is set, and the entries are built by `_nv042359rm` from fields at
`engine+0x4..0x54` (with `_nv040183rm` as the sibling for the other configuration). So
the sizes are assembled from engine state at channel-construction time - reproducing it
means porting that construction, which is the remaining multi-step work.

## Size reply gates reaching the dispatch stall

Pinning our `0x20801218` reply to the stock total (`0x2fc000`, dev-branch experiment)
makes libcuda proceed all the way to `0xa06c0101` - previously it aborted before it. The
schedule then returns `0x65` with `NV_PFIFO_ENG_RUNLIST(0) = 0x00100009` (PENDING set,
LENGTH 9): the runlist engine starts the TSG and blocks on the first channel's context
load, which the PBDMA never completes. So the early abort was the size reply, and the
TSG-dispatch stall is exactly what remains. The size reply must be fixed properly via
the `_nv058163rm` chain above; the pin is only an experiment.

## Maxwell HAL table recovered by emulation

Emulating the chip HAL initializer `_nv005912rm` with a fixture whose arch id is Maxwell 1
(`0x11`) converges (41 functions) and writes real chip function pointers into the HAL
object: `+0x118 = 0x511320`, `+0x128 = 0x51c6d0`, `+0x140 = 0x51c510`,
`+0x150 = 0x51c6e0`, `+0x1d0 = 0x51f410`, `+0x1d8 = 0x51f790` (`_nv040436rm`, the Maxwell
doorbell writer), and so on through `+0x1a0..`. This is the architecture-conditional
assignment table executing correctly for Maxwell 1, and it gives the real function for
each FIFO slot (the earlier FIFO-load protocol used synthetic stubs for these).

## FIFO load with the real Maxwell HAL

`tools/ghidra/fifo_hal_auto.py` merges the recovered Maxwell HAL functions into the FIFO
load harness (`_nv028025rm`) and converges (450 functions selected, no faults) with the
GPU fixture's BAR0 base at 0 and direct MMIO writes captured. The captured register
writes are `0x810090 = 1`, then `0`, then `0` (the usermode doorbell), dispatching HAL
slots `0x19e50, 0x19e50, 0x1c8, 0x540, 0x5f38`. That is the original's load-time
doorbell sequence on this architecture, and the harness is now a working source for
register-level comparison with `fifo_bringup.rs`. Running the PostLoad entry
(`_nv040427rm`) as well reaches the same fixture-convergence limit one layer deeper: the
HAL table mixes 32- and 64-bit fields, and the stub fill cannot satisfy both (a 64-bit
read needs a pointer in the low half, after which a 32-bit read of the high half sees
zero). Continuing needs typed fixture fields rather than a uniform fill.

## Vtable slot +0x1a8 is a not-supported stub; use nvk.elf for rodata values

Resolved against the fully relocated `nvk.elf`: `0x4da68f0 + 0x1a8` is `_nv055568rm`,
which decompiles to `return 0x56` (`NV_ERR_NOT_SUPPORTED`). So the thunk branch that
dispatches there is a stub on this architecture, and the real runlist entry writer is a
different slot - `fifo.md`'s "+0x48/+0x50 entry writers" identification needs revisiting.

Coordinate caveat: `tools/ghidra/ApplyRelocs.java` writes section-relative addends into
the Ghidra program, whose blocks sit at nonzero bases, so 32-bit pointer fields read from
that project can be wrong (64-bit loader-applied ones are fine). The linked `nvk.elf`
(relocations applied by ld) is the reliable source for `.rodata` pointer values; use
`objcopy -O binary --only-section=.rodata nvk.elf` plus the symbol table.

## True owner vtable (from nvk.elf)

Reading `.rodata` at `0x4da68c0` from the fully relocated `nvk.elf` gives the real table:
`+0x48 = _nv004416rm` and `+0x50 = _nv004410rm` (the entry-writer methods), `+0xa0 =
_nv004422rm`, `+0x198 = _nv055557rm`, `+0x1d8 = _nv055568rm` (the `0x56` stub). Both writers
are thunks: `-0x8(%rdi)` then vtable `+0x140` (channel) / `+0x148` (TSG). Earlier thunk
readings taken from the Ghidra project (which named `_nv011488rm`/`_nv011486rm`) are
superseded by this linked-ELF reading.

Following them: `+0x140 = _nv055550rm` is the real channel-entry builder - it fills a
descriptor object at `param_1+0x90` (`+0x48 = arg5`, `+0x54 = arg6`, `+0x78 = arg4`) and
continues into the entry formatting; `+0x148 = _nv055540rm` is TSG teardown (frees the
group's retained channel slots). The entry word construction is below `_nv055550rm`'s
first block. `_nv015995rm` computes the timeslice/timeout inputs it passes on: defaults
`2,000,000`/`1,000,000` ns (stored at `+0xdbcc/+0xdbd0`), or the caller's value clamped to
`1,000,000..30,000,000` ns - these are the values that end up in the TSG header's
timeslice field (`0x20e000` on the working GM200), so porting this computation replaces
our hand-tuned constants. `_nv055573rm` then selects between `+0xdbd0` and `+0xdbcc`
(depending on `r12d < 9`, the channel index) and stores the result at channel `+0xac`,
where the later TSG-header construction reads it.

## Exact TSG header packing (_nv055353rm)

`_nv055353rm` builds the 8-byte TSG entry word as
`members << 26 | (timeout & 0xff) << 18 | (scale & 0xf) << 14 | 0x2000 | tsg_id`
(the two fields come from out-params of an indirect call at `0x542a19`). With stock GM200
inputs this is `[0x1020_e007, 0]`. Our encoder now implements exactly this; our current
timeslice inputs are `(timeout 0x80, scale 3)` while the GM200 header implies `(8, 3)` -
same scale, timeout differs by 16x, so the timeslice unit conversion upstream of
`encode_timeslice` still differs from the original. The two field values come from the
method at `+0x58` of the object passed as `rsi` to `_nv055353rm` (the runlist owner);
decompiled, the packing is exactly
`((localc & 0xf) << 14) | ((local8 & 0xff) << 18) | (tsg & 0xfff) | (members << 26) | 0x2000`
with `local8`/`localc` the method's two out-params. `_nv055353rm` itself is referenced only from the HAL table (`_nv006009rm` data relocations), so its runtime caller - and the `param_2` object whose `+0x58` method computes the fields - cannot be resolved statically. That
slot resolves to `_nv004421rm -> +0x150 -> _nv055556rm`, which is the channel-slot
allocator (0x68-byte slots at `+0xe8`, count at `+0xc4`, duplicate detection, `0x40` on
exhaustion) - so the unit conversion lives elsewhere and the out-params are filled by a
different path. Its placement helper `_nv015983rm` is the software scheduler's
bookkeeping: it takes the minimum age (`+0x18`) over active slots and rewrites each
slot's deadline (`+0x20`), i.e. the timeslice-expiry ordering that decides which TSG is
next. `_nv015984rm` computes the head slot's age as `interleave * timeslice` minus each
other active slot's `weight / factor` - weighted-fair-queueing selection.

## CE runlist mapping and preempt

A GM107/GM200 hardware report ([H] #643, #858, SAFry76/786234jose-cmd) puts Maxwell CE0/CE1
on runlists 4 and 5 and says CE channels need a real hardware TSG preempt (`0x2634`);
skipping it leaves CE contexts resident and later processes' CE channels PENDING. Our
fixed Maxwell mapping sends CE0/CE1 to runlist 0 (`engine_runlist`), and `preempt_group`
skips the hardware preempt for runlists 1..=5 on non-Pascal, treating them as video
engines. If GM108's PTOP also puts CE there, both are wrong for CE - but the tentative
GM108 PTOP decode showed engines only on runlist 0, so the mapping must be settled before
changing it. This is the same PBDMA-resident-context class as the TSG dispatch stall.

## FECS state at teardown (clean sample)

With the note codes separated, the FECS falcon at teardown reads CPUCTL (0x409100) =
`0x20`, BOOTVEC/DMACTL/HWCFG = 0, mailbox0 = 1, 0x409164 = 0. `0x20` is ambiguous without
the end-of-bring-up sample (queued for the next boot, `0x524c6000`), but our driver only
ever writes CPUCTL = 2 (start) and never halts FECS explicitly, so a halted state would
have to be induced by teardown.

## Local parity sweep (2026-12-09)

With the closed object present on this host, every binary oracle that does not need
the physical V100 BAR0 transcript runs and passes. Passing tools and what they verified:
`check_gpu_fifo_load_binary` (823 FIFO load rows, 176 original functions),
`check_gpu_clock_gating_providers_binary` (31,668 cases),
`check_gpu_clock_gating_binary` (7,249), `check_gpu_bus_stage_binary` (4,254),
`check_gpu_gmmu_fault_buffer_size_binary` (3,334), `check_gpu_acr_inputs_binary` (3,533),
`check_gpu_base_load_binary` (7,450), `check_gpu_base_post_load_binary` (4,540),
`check_gpu_base_pre_init_binary` (2,032), `check_vram_size_binary` (2,048),
`check_fault_decode_binary` (800), `check_gv100_nonstall_binary` (full FIFO/LPWR set),
`check_channel_binary_oracle` (2,496), `check_engine_discovery_binary` (505),
`check_gv100_tlb_oracle` (450), `check_root_migration_oracle` (336),
`check_bar2_bind_binary` (288), `check_bar2_root_binary` (238), `check_bar2_setup_binary`
(175), `check_bar2_tlb_binary` (128), `check_ramin_oracle` (576 C vectors),
`check_mmu_oracle` (16), `check_gpu_instances_binary` (193),
`check_thread_registration_binary` (288), `check_registry_string_binary` (160),
`check_fault_default_size_binary` (160), `check_timeout_config_binary`/`_registry_binary`,
`check_pmu_command_memory_binary` (68), `check_vram_pramin_binary`/`_read_binary` (36 each),
`check_bar2_timeout_policy_binary`, `check_fault_deferred_binary` (7),
`channel_bindings_binary` (83), `check_system_os_binary`, `check_engine_cache_binary`.
Blocked without the b3 transcript or pre-captured oracle files: ACR load/unload, falcon
LS start, PMU LS start/unbind, RM API channel/memory, UVM gpu-ops, engine dispatch/live,
BAR1 setup, graphics init, falcon VASpace.

## FIFO load protocol, all slots identified

`_nv028025rm` calls the following HAL slots (all now resolved by name):
`0x660 = _nv054454rm`, `0x668 = _nv054844rm`, `0x1d8 = _nv040436rm` (the Maxwell
doorbell, writes `FIFO+0x30090`), `0x1d0 = _nv040396rm`, `0x128 = _nv040211rm`,
`0x540 = _nv054553rm` (fills the descriptor at `+0x6a8` and queries engine info
`0xc2`/`0x18` through `_nv054965rm`), `0x118 = _nv040412rm`, `0x150 = _nv040399rm`
(work-submit-token query), `0x140 = _nv040440rm`. This replaces the synthetic stubs of
the earlier protocol trace with the original functions the driver actually dispatches.
Behavior so far: `_nv040412rm` conditionally issues engine control `0x20800a61`
(8-byte params) based on GPU flags at `+0xe00/+0xe01`; `_nv040440rm` branches on the
engine descriptor (`0xd334df`, `0x793ceb` - the same magic values as the HAL tables)
and returns 0/1; `_nv040399rm` reads the work-submit token.

## Proposed next experiment (needs the user)

Capture the STOCK driver's FIFO register writes during a working `cuCtxCreate` with
mmiotrace. That yields the exact register sequence of the dispatch handshake (PBDMA
context load, TSG activation) on GM108 - the reference everything above approximates.
The user confirmed tracing the original driver, but on this host the experiment is
not runnable as-is: the running kernel has no mmiotrace tracer (not compiled in), the RM
functions in nvidia.ko are not ftrace-instrumented (only 2772 OS wrapper functions are),
and the GPU has no IOMMU group, so the VFIO/QEMU route is unavailable too. To do it, the
system would need a kernel with CONFIG_MMIOTRACE (a nixos-config kernel patch plus a
reboot - the user's decision). Until then the REA chain above is the safe route.

## FECS is alive during the hang

Re-issuing FECS's documented image-size query while the CUDA context creation is hung
returns `0x14e00` in mailbox 0. So FECS is running at the moment the channel's GR context
fails to become valid - the wall is not a halted FECS (one of the GM107 report's
candidates). During the hang the FIFO interrupt registers are also clean
(`PMC_INTR_0 = 0`, `INTR_0 = 0`, `ENG_RUNLIST(0)` = LENGTH 9 with PENDING clear), the
PBDMA has consumed the work (`GP_GET == GP_PUT`) and the pushbuffer is fetched
(`PB_GET == PB_PUT`), while libcuda polls `MC_SERVICE_INTERRUPTS` once a second waiting
for an event that is never posted.

## Completion delivery on the legacy path

During the hang the GR context is VALID, GR is idle (`0x40060c = 0`, current context set),
PGRAPH and FIFO interrupt registers are clean, the pushbuffer is fetched, the GPFIFO entry
consumed and the acquire word clean (`0x7ffff902`). The OS-event posting machinery
(`nv_rs_rmapi_engine_events` -> `ga10x_events`) belongs to the GSP/Turing+ path; the
legacy IRQ servicer is created PGRAPH-scoped (`PMC_BIT_PGRAPH`). So on Maxwell there is
no FIFO non-stall event delivery to wake the waiting userspace, which is the remaining
gap after the dispatch and context-load fixes.

## Tooling

- Ghidra 12.1.2 through `tools/ghidra/flake.nix` (`ghidra-bin`):
  `.../lib/ghidra/support/analyzeHeadless`, JDK 21 from the store.
- The 112 MB RM object OOMs the box during full auto-analysis (~4.3 GB RSS killed at
  ~15 GB used by other workloads). What works: import `nvk.rel.o` with `-noanalysis`,
  then run `tools/ghidra/DecompileFifo.java` with `-noanalysis -postScript` - the script
  disassembles each named function on demand and decompiles it (11 FIFO functions done:
  `_nv028267rm` schedule, `_nv028266rm`, `_nv028203rm` submit, `_nv028192rm`,
  `_nv015976rm`/`_nv015977rm` runlist owner, `_nv055557rm`, `_nv055489rm`, `_nv028159rm`,
  `_nv040436rm`/`_nv040437rm` doorbells; plus `_nv028064rm` entry-writer ctor, 39 KB C).
  Decompiled output goes to `/tmp/nvrs-work/decomp_<fn>.c`. `tools/ghidra/FindHalTable.java`
  scans data sections for function-pointer clusters.
- The ELF import applies the PC-relative call relocations but not the 32-bit absolute ones
  (`R_X86_64_32S`/`32`). `tools/ghidra/ApplyRelocs.java` applies all 74,925 of them from a
  `readelf -r` dump (generate `relocs.txt` with `LC_ALL=C` - the host locale is Portuguese),
  which gives fully resolved constants in the decompiler output.
- Vtable calls remain unresolved in the decompiler output (`func_0x...`, 5 in `_nv028267rm`),
  which is where the object-graph REA has to continue.
- The binary oracles now run locally. `tools/rmapi_binary_emulator.py` accepts our
  extracted `nv-kernel.o_binary` (sha256 matches its pinned digest `5269a23f...`). The
  system python (3.15.0rc1) cannot load the nixpkgs Unicorn bindings (built for 3.14), so
  use the environment `/nix/store/javisckv86lbxzy32aamcjv8dvaky7cg-python3-3.14.6-env`
  (`pkgs.python3.withPackages (ps: [ ps.unicorn ])`):
  `NV_RS_RM_OBJECT=<nv-kernel.o_binary> $PY tools/check_channel_binary_oracle.py --check`
  reports `2496 original instruction-emulated channel vectors`, and
  `NV_KERNEL_O_BINARY=... NV_RS_OPEN_GPU_SRC=<open source>
  python3 tools/check_ramin_oracle.py --check` reports `576 original C RAMIN vectors`.
  The open 580 source tree comes from nixpkgs `nvidiaPackages.dc_580.open.src`
  (GitHub `NVIDIA/open-gpu-kernel-modules` tag `580.178.04`).
- A first owner-constructor harness works mechanically (transitive callee expansion from
  `.rela.text`, stubbed open-interface symbols, mock MMIO, fixture heap): it selects 14
  functions around `_nv006688rm`, but emulation stops at RIP 0 because the constructor
  dispatches through vtables on sub-objects built by code outside the direct-call closure.
  Completing it needs the vtable construction traced as well (or a pre-existing FIFO-load
  harness; `tools/check_gpu_fifo_load_binary.py` is cited in `fifo.md` but is not in this
  tree).

- `nvk.rel.o`: `ld -r` of `kernel/nvidia/nv-kernel.o_binary` from
  `/nix/store/dk06vdpbxlzr73cjf5rfax5049si6lcc-NVIDIA-Linux-x86_64-580.178.04.run`
  (extract with `sh <run> --extract-only`).
- `nvk.dr.dis` / `nvk.dis`: full `objdump -dr` disassembly (relocation targets
  included with `-r`).
- Live loop: `insmod nvidia_rs.ko`, hold `/dev/nvidia-rs-0000:01:00.0` +
  `/dev/nvidia-rs-rmapi-ctl` + `/dev/nvidia-rs-uvm`, run
  `tools/rmapi_namespace_launcher.py --gpu-node 0=/dev/nvidia-rs-rmapi-gpu0
  --bdf 0=0000:01:00.0 --user 1003:100 -- <cuda test>`, then `rmmod`.
  Userspace: nixpkgs rev `d83daba3` `nvidiaPackages.dc_580` (580.178.04,
  `allowUnfree`).

## 2026-12-10: safe stock mmiotrace capture succeeded (no freeze)

Earlier mmiotrace attempts oopsed the proprietary driver and froze the box (twice on
the unload window). The safe method now lives in
`tools/capture_stock_fifo_mmiotrace.sh` and is committed as `f4f81111`:

- Arm the ioremap hook (`mmiotrace` tracer) while `tracing_on=0`, insmod the stock
  driver quiet, then set `tracing_on=1` only around the CUDA run and back to 0 after.
  The load-time MMIO flood is what made the fully-traced run unusably slow.
- Extract `$TRACE/trace` **before** switching the tracer to `nop` (nop clears the ring).
- Never unload the driver in the script; a reboot clears it. The unload window after
  tracing is where the earlier attempts oopsed.
- Smaller ring (64 MiB) keeps the copy fast.

Result: `cuCtxCreate_v2=0` under trace, 745,489 entries, 0 lost events, no oops,
driver left loaded. Output: `target/mmiotrace/stock-fifo-mmiotrace.txt` (~30 MB,
git-ignored).

### Findings from the stock trace (GM108, 940MX)

- FIFO BAR (`dev 3`, base `0x91000000`) region `0x1000..0x4000`: 672 writes.
- Two FIFO registers are written at context creation (t=510.728s) that our driver has
  **no source reference** for:
  - `0x26a4 = 0x0000c242` (once)
  - `0x26ac = 0x00000100` (once, then `0x0001fffe` at teardown t=513.182s)
  These sit in the GR-engine configuration window below `0x400000`; candidate for the
  missing GR-context/config step. Cross-check against the GR region writes next.
- GR region (`0x400000..0x410000`): 7,935 writes, dominated by the FECS/PM/GPCCS
  microcode-load sequence and the `0x4000xx` padding/register init; the PGRAPH
  context setup writes need to be isolated from the load-time burst by timestamp.

### Trace-mining status (2026-12-10, follow-up)

- `tools/mine_pgraph.py` / `tools/mine_gr_window.py` extract the PGRAPH-window writes.
  The GR region after context creation is dominated by the FECS/GPCCS microcode load
  (method pushes through `0x404488`/`0x40448c`, ending ~512.476s), so a raw unique-write
  dump does not isolate the channel-context setup.
- Next step for the GR sequence: REA the stock context-construction path in the closed
  driver (or capture with a marker written immediately before `cuCtxCreate` so the
  microcode-load and context-setup windows separate cleanly), rather than more
  timestamp filtering of this trace.
- The FIFO lead stands: `0x26a4=0xc242`, `0x26ac=0x100` at context creation are never
  written by our driver.

### 0x26a4 / 0x26ac identified: GM108 FIFO clock-gating table entries

Searching `nv-kernel.o_binary` for the aligned u32 values (the first attempt used the
wrong byte order and matched inside pointers - a false positive) finds them adjacent
in .rodata table entries, confirmed by dumping the neighbours:

- `0xebfd30`: `(0x26a4, 0xc242)` - a BLCG (reg, value) pair.
- `0xec0fe8`: `(0x26ac, 0x100, 0x1fffe)` - an SLCG (reg, load, unload) triple; the
  unload value `0x1fffe` is exactly what the trace shows at teardown.

They are the GM108 values of the FIFO-engine clock-gating tables for which our
`src/nvidia/src/gpu/clock_gating_tables.rs` carries the GV100 variant
(`0x26e0 = 0xc242` BLCG, `0x26ec = 0x0/0x1fffe` SLCG). So this is a per-chip table
gap, not an unwritten bring-up step - our FIFO load already calls
`clock_gating::load_blcg/load_slcg(FIFO_BLOCK)` (`src/nvidia/src/fifo/load.rs:569`),
but the table data is GV100-only. `check_gpu_clock_gating_binary.py` validates
against the GV100 tables only.

Assessment: clock gating is power management and does not gate dispatch/completion,
so it is unlikely to be the hang cause; it is a parity gap for GM108 bring-up.
Fixing it faithfully needs the GM10x table set and the chip-family table selection
(the closed driver selects per family; ours is a single static set).

### GR window note

After the FECS microcode load (~512.476s) the only GR writes before teardown are the
teardown clears at 513.185s (`0x4001xx = 0`, `0x409c24`, `0x409048`, `0x409014`), so
the channel-context GR writes are interleaved with the ucode load and cannot be
separated by timestamp alone. A capture with a trace marker written immediately
before `cuCtxCreate` (by rebuilding `cuda_ctx_test` with `trace_marker` writes) is
the next step for the GR context sequence.

### Incident 2026-12-10: oops in vmap_range_noflush during stock insmod

Sequence: capture run 4 succeeded and left the stock driver loaded by design; after a
health check (taint 4673, no oops bit, no D-state tasks) `nvidia_uvm`/`nvidia` were
unloaded cleanly (rc=0), then the capture script was rerun with a marked CUDA binary.
The `sudo insmod nvidia.ko` process segfaulted (exit 139) and dmesg shows an oops in
`vmap_range_noflush+0x41c/0x710`, taint now 4801 (oops bit set). The `nvidia` module
shows loaded (1 use) but is treated as wedged: no /dev/nvidia* access, no rmmod until
the machine is rebooted (unloading an oopsed module froze this machine before).
Difference from run 4: this was a reload within the same boot after a traced session,
with the mmiotrace ioremap hooks still armed (tracing_on=0) - the vmap oops is in the
ioremap-remap path, so stale mmiotrace/vmap state on reload is the leading suspect.
Rule for next time: reload the stock driver only after a reboot, or reboot instead of
rmmod+insmod when retracing in the same boot.

### USERD BAR1 placement differs from stock (0x2254)

From the run-4 trace, stock GM108 writes `0x2254 = 0x1000fee0` at channel setup. Our
own encoding (`fifo::load::set_bar1_userd_base`: `(offset >> 12) | enable << 28`)
decodes this as enable + BAR1 offset `0xfee0000` - consistent with the original's
map-downward-from-the-aperture-top placement (`mmu/bar1_setup.rs`). Our Maxwell path
(`rmapi_engine.rs:5342`, from #856) writes `0x2254 = 0x1000_0000`, i.e. USERD at BAR1
offset 0 "in this pool". That is self-consistent only if our USERD is really mapped at
BAR1 offset 0; the PBDMA validates this (SNOOP_WITHOUT_BAR1, 0x252c code 2). Since the
remaining hang is exactly "completion never delivered" (PBDMA writes completion into
USERD), aligning the USERD placement with the original's is the next hardware test
once the machine is rebooted.

### Next hardware reads for the GR context stall (from SAFry76, PR #856 comment 7614261974)

SAFry76's M10 stalled in the same place after its copy channel ran: PBDMA
fetched the pushbuffer but held CUDA's first `SET_OBJECT` (0xb0c0), FECS showed the
channel instance current, and teardown found GR busy in CTXSW_LOAD. Their cause was
a zero context image - no golden context to copy from. Two reads during our hang
would test the same diagnosis on GM108:

- `0x400100` bit 19 (FECS interrupt pending).
- `0x409c18` (bit 0 is a firmware error in nouveau's reading; they saw 0x00080001).

Checked offline: our FECS mailbox methods already match the reference exactly -
bind writes `0x409840 = 0x30`, method 3, polls mailbox 0 for `0x10`
(`gr_golden.rs:290` `fecs_bind_with_aperture`); golden save writes `0x409840 = 0x03`,
method 9, polls for `0x01` (`gr_golden.rs:351` `fecs_golden_save`). GRFIFO enable
`0x400500 = 0x10001` is also present (`adapter_start.rs:2173`). So the remaining
difference is likely in what the golden image contains or how it is copied per TSG,
not in the mailbox protocol.

### Hardware session 2026-12-12: GPFIFO_SCHEDULE now fails with 0x65 (preempt timeout)

Environment: base system booted, switched into the nvdriver-test specialisation
(`nixos-rebuild switch --flake ... --specialisation nvdriver-test`); running kernel is
the non-tracing 6.18.42 (no mmiotrace available on this boot). Stock 580.178.04 ran
CUDA on the GM108 again (cuCtxCreate_v2 = 0, twice), so the card is healthy.

nvidia_rs results (three attempts: direct load, reload, and a stock-restore cycle
between reloads): `cuInit=0`, `cuDeviceGet=0`, then `cuCtxCreate_v2=999`.
Failing RM controls in dmesg: `0x2080012f` -> `0x56` and `0xa06c0101`
(`GPFIFO_SCHEDULE`) -> `0x65`.

- `0x2080012f` is `GPU_QUERY_ECC_STATUS`; `0x56` = `NV_ERR_NOT_SUPPORTED`, a
  documented benign Maxwell answer (`rmapi/gpu.rs:2690`), not the blocker.
- `0x65` is the preempt-wait timeout status of `preempt_group`
  (`rmapi/channel.rs` doc: "timeout status 0x65"). So the schedule call now fails
  while waiting for a TSG preempt pending bit, earlier than the previous session's
  stall (schedule returned 0, context VALID, completion never delivered).
- The M10 first-load trap (first load hangs, reload after stock passes) did not
  resolve it on this boot; all three sequences gave the same 0x65.

Note: the modules/guest_build steps of validate_all cannot run in this environment
(no kernel build tree, no static libc); everything else in the gate passes with the
rustup toolchain on PATH.

### 0x65 origin: CE TSG preempt, not a new FIFO bug

The `0xa06c0101` -> `0x65` failure comes from the UVM CE-channel teardown path
(`uvm_disable_preempt_ce_channel` in rmapi_engine: disable, `preempt_group(wait)`,
bus flush - each step returns 0x65 on timeout). `preempt_group` already routes Maxwell
CE runlists (4/5) to the hardware TSG preempt and only skips video runlists 1..=3, so
SAFry76's Maxwell preempt fix is in this tree. The wait then times out because the CE
TSG never acks - the same "copy channel fetches but never runs" wall the M10 hit.
Checked against the M10 wall list: RAMFC FEATURE_ENABLE (0x9c = 0x100) is present
(`maxwell_ramfc`), the 0x100c10 flush page is handled (`acr_bringup`), the CE enable
bits 6/21 were set during the stall, and the TLB invalidate bit-15 semantics match
the fixed form (`rm_tlb.rs`). The remaining suspect list from that comparison is the
golden-context contents (SAFry76's steps: sw_nonctx init, global buffers, replay of
sw_ctx/bundle_init/method_init, golden save) and the RAMFC NEW-header flag.

### REA hop: STATIC_KGR_GET_CONTEXT_BUFFERS_INFO handler located in nv-kernel.o_binary

Using the new `tools/find_method_export.py` (relocation-aware .rodata scan) and
`tools/dump_section_window.py` on the 580 object:

- NVOC export entry at `.rodata+0x4dad030`: method `0x20800a32`, paramSize `0x680`,
  handler relocation `_nv057935rm` (.text 0x61f670). Entry neighbours:
  `0x20800a30` -> `_nv057942rm`, `0x20800a31` -> `_nv058191rm`, `0x20800a33` -> `_nv058201rm`.
- `_nv057935rm` loops per engine calling `_nv032909rm` (.text 0x61f310), which switches
  on buffer id and dispatches through the FIFO engine object's HAL vtable at
  `+0xdd0` (`__x86_indirect_thunk_rax`), returning {size, alignment} pairs.
- This matches the existing chain in `uvm.md:627` (26 pairs, ids 0..25) and
  `ctrl_ext5.rs` (GV100-verified implementation). The next hop is the vtable target
  at engine+0xdd0 - the Maxwell context-property function whose values decide the
  per-buffer sizes (attribute CB included).

### GM108 FECS protocol confirmed from the stock trace

The stock GM108 trace shows the same FECS sequence as the GM107 VFIO extract
(h4rm0n1c, PR #856): start clears `0x409840 = 0xffffffff`, query `0x3fffffff` with
method `0x21`, then methods `0x10`, `0x16`, `0x25` answering main `0x14e00`,
zcull `0x102c0`, PM `0x1200`; golden bind `0x409840 = 0x30` + instance word
`0x8007fc44` (video aperture) + method `3` (answered `0x10`); golden save
`0x409840 = 0x03` + same instance word + method `9`. Our `fecs_bind_with_aperture` /
`fecs_golden_save` implement exactly this (poll `0x10` / `0x01`). Main `0x14e00`
matches what our driver's FECS query reads, so the image sizes are data-driven and
not a GM108-specific table.

### Doorbell question: no doorbell writes in stock GM108 context creation

The stock trace has zero accesses to the usermode doorbell window (BAR0 0x810000) and
none to 0x30090 during cuCtxCreate. Stock's kicks in this window are the runlist
semaphore writes at 0x2270/0x2274 and the TSG preempt at 0x2634, i.e. the kernel
channel path. Whatever userspace does later, context creation does not ring a
doorbell on GM108.

### Buffer-id map of _nv032909rm (from the disassembly)

The 26 context-buffer ids switch as follows (id -> route):
0 -> `_nv032884rm`; 8 -> `_nv033155rm`; 9 -> `_nv033034rm`; 0xa -> engine vtable `+0xdc8`
(arguments swapped: rcx = align, rdx = size); 0xb -> `+0xdd0` sub 3; 0xc -> `+0xdd0` sub 4;
0xd -> `+0xdd0` sub 6; 0xe -> `+0xdd0` sub 5; 0xf -> `+0xdd0` sub 7; 0x10 -> `+0x1158`
(align 0x1000); 0x11..0x18 -> `_nv032931rm` sub 0..7; 0x19 -> `+0xdd0` sub 9; anything
else -> error (status 0x1f). `_nv032931rm` itself forwards to engine vtable `+0xd20`
with the sub-id.

Correcting an earlier reading with the open-source header (`ctrl0080fifo.h`,
NV0080_CTRL_FIFO_GET_ENGINE_CONTEXT_PROPERTIES_ENGINE_ID): 0 GRAPHICS, 8 ZCULL,
9 PM, 0xa COMPUTE_PREEMPT, 0x10 PATCH, 0x11 BUNDLE_CB, 0x12 PAGEPOOL_GLOBAL,
**0x13 ATTRIBUTE_CB**, 0x14 RTV_CB_GLOBAL, 0x15 GFXP_POOL, 0x16 GFXP_CTRL_BLK,
0x17 FECS_EVENT, 0x18 PRIV_ACCESS_MAP, 0x19 SETUP. So ATTRIBUTE_CB (0x13)
resolves through `+0xd20` sub 2, BUNDLE_CB (0x11) sub 0, and FECS_EVENT (0x17)
sub 6. The next REA hop is the HAL table that fills engine object slots
0xd20 / 0xdd0 for GM107/GM108.

### Stock TSG preempt timing from the trace

Teardown writes `0x2634 = 0x01000000 | tsgid` (seen for tsg 5 at 512.8119) and the
pending bit 20 stays set (`0x1000005`) for ~80-90 ms of host polling before the
engine acks (`0x1100005` appears at 512.8919, then clears). Stock keeps waiting
across the whole window. Any software preempt timeout shorter than ~100 ms would
report 0x65 on a healthy GM108; worth checking `wait_timeout_us` (GPU+0x1e0c) if the
CE preempt timeout recurs.

### Candidate cause of the 0x65: our preempt budget is 50 ms

`preempt_wait_loop` (`rmapi_engine.rs:6000`) uses `timeout_us.unwrap_or(50_000)` -
a 50 ms budget - and the `uvm_disable_preempt_ce_channel` preempt passes `None`.
Stock's TSG preempt on this GM108 (trace above) keeps pending bit 20 set for
~80-90 ms before the ack. So a healthy preempt can exceed our budget and we report
0x65. The original derives its FIFO wait from the GPU property at +0x1e0c (read by
the FIFO load as `wait_timeout_us`); the engine does not currently have that value.
Planned fix when a kernel build tree is available: read 0x1e0c in the engine at
attach and use it as the default preempt budget instead of the hardcoded 50 ms.
Cannot be built or tested in this environment (no kernel tree).

### Decompile chain for the context-property sizing (fast Ghidra pass, -noanalysis)

Using the on-demand project at /home/agent/ghidra-fast (full auto-analysis is not needed;
note /tmp on this host fills the root filesystem - keep projects on /home):

- `_nv057935rm` loops ids 0..0x19, calls `_nv032909rm` per id and copies {size, align};
  statuses 0x56 and 0x1f are treated as "leave 0xffffffff defaults" and continue.
  When `Graphics+0x1fc8` is set there is an alternative path that walks a
  0x54-byte structure (`_nv017887rm`/`_nv017898rm`/`_nv017885rm`) and calls
  `_nv034063rm` + `_nv033983rm` per entry (index < 8).
- `_nv032931rm` zeroes the outputs, validates via `_nv041187rm(sub_id, *(u8)(obj+0x160c))`,
  then tail-calls `*(obj+0xd20)` with the sub-id.
- `_nv041187rm` accepts sub-id < 10 when (byte != 0 || sub-id in 6..9).
- `_nv000333rm` returns `*(Graphics+0x1fd8 + i*8)` for `i = _nv034037rm(...)` (<= 7), i.e.
  one of eight per-engine HAL objects; that object carries the +0xd20/+0xdd0 sizing vtables.

Next hops: `_nv034037rm` (which index) and the constructor of the +0x1fd8 objects
(fills the vtables) - or find the Maxwell implementation by decompiling the
+0xd20 slot of each object once the constructor is known.

### Follow-up: where +0x1fd8 is filled

- The store `mov %rax,0x1fd8(%rbx)` is inside `_nv020150rm` (huge constructor,
  0xd3f0 bytes; decompile times out, so read the disassembly around
  .text 0x2051a8). Each entry is loaded from consecutive pointers of the
  `.rodata` table `_nv021335rm` (0x4c45f40), whose 8 relocated entries are
  `_nv021335rm, _nv021084rm, _nv020591rm, _nv020596rm, _nv021053rm, _nv020115rm,
  _nv020875rm, _nv019883rm` (tools/dump_symbol_table.py).
- Open: whether those 8 entries are the HAL objects themselves (with embedded
  function pointers at +0xd20/+0xdd0, matching `mov 0xdd0(%rsi),%rax`) or vtable
  bases (no relocations exist at +0xd20/+0xdd0 of each, so not a dense vtable).
  Resolving this needs the object construction read in full - a Ghidra session
  with the full analysis, not the fast pass.

### Correction: _nv021335rm is one vtable, not eight objects

The entries dumped at `_nv021335rm` are consecutive slots of a single vtable:
slot 1 `_nv021084rm` decompiles as a destructor-like function (calls
`_nv021096rm`, zeroes `+0x74`). `_nv020150rm` copies those slots one by one into
`Graphics+0x1fd8`, `+0x1fe0`, ... so `Graphics+0x1fd8+i*8` is vtable slot i, and
`_nv034037rm` selects the index from a masked runtime topology value. The exact
meaning of the subsequent `mov 0xdd0(%rsi),%rax` (what object/interface rsi really
is) remains open and needs the full decompiler output.

### MAIN context size (id 0): _nv032884rm

For id 0 it selects `*(Graphics+0x2018 + *(engine+0x1600)*8)` (when the index < 8),
calls `_nv029329rm(*(engine+0x15f8), 0x18)`, then `_nv033633rm` (FECS start) and
`_nv041031rm(uVar4, 0, 0)`, and reports `*(object+0x154)` as the size. So the MAIN
size is read from a runtime object field, consistent with the FECS-reported
0x14e00 - not a static GM108 table. The same pattern (engine object fields) keeps
repeating for the other ids; the exact object graph is the remaining REA.

### Confirmed by full-analysis decompile (ghidra-full project)

`_nv032931rm` fully resolves as: zero both outputs, validate
`_nv041187rm(sub_id, *(u8)(engine+0x160c))`, then
`(*(engine+0xd20))(param_1, engine, sub_id, &size, &align)`. `_nv032909rm`'s map is
confirmed: MAIN 0 -> `_nv032884rm`; ZCULL 8 -> `_nv033155rm`; PM 9 -> `_nv033034rm`;
COMPUTE_PREEMPT 0xa -> `+0xdc8`; PATCH 0x10 -> `+0x1158`; SPILL/BETACB/PAGEPOOL/RTV
(0xc..0xf) -> `+0xdd0` subs 4/5/6/7; BUNDLE_CB 0x11 .. PRIV_ACCESS_MAP 0x18 ->
`_nv032931rm` subs 0..7 (ATTRIBUTE_CB 0x13 -> sub 2); SETUP 0x19 -> `+0xdd0` sub 9.
The engine object at `Graphics+0x1fd8+i*8` embeds callable pointers at +0xd20,
+0xdc8, +0xdd0 and +0x1158. How that object relates to the `_nv021335rm` table copied
by `_nv020150rm` is still open (the decompiler cannot render the 0xd3f0-byte
constructor: response buffer exceeded).

### REA: the original's TSG preempt wait services interrupts; ours does not

From the full-analysis decompile (ghidra-full project):

- `_nv040364rm` only triggers the preempt: it writes 0x2634 = `0x1000000 | (chid/tsgid)` through `_nv053912rm`, no wait.
- `_nv028338rm` is the wait: it polls 0x2634 while bit 20 is set, and on every
  iteration it calls the FIFO ISR `_nv037739rm`, yields (`_nv049819rm`), and checks
  the timeout record `_nv059505rm`; it returns 0x65 when the timeout expires.
- Our `preempt_wait_loop` (rmapi_engine.rs:6000) is a bare poll with a hardcoded
  50 ms budget: it services no interrupts and never yields. On GM108 the pending bit
  takes ~80-90 ms to clear even in stock teardown, and the ISR may be needed for the
  context switch to finish at all. This is the leading root-cause candidate for the
  observed 0x65 (both the budget and the missing service are wrong vs the original).
- Faithful fix (needs a kernel build tree, unavailable here): service FIFO
  interrupts and yield inside the wait, and take the budget from the GPU's
  wait-timeout property (0x1e0c) as the original does.

- `_nv037739rm` (the ISR the preempt wait calls) drains and dispatches all pending vectors under the ISR lock (`_nv013843rm`/`_nv037630rm`/`_nv013844rm`) and then runs the bottom half (`_nv054075rm`), so the wait services FIFO interrupts completely on each iteration.

#### Patch plan for the preempt wait (do not commit unverified)

In `preempt_group` (rmapi_engine.rs, the `if wait {}` branch), replace the
`preempt_wait_loop` call with an inline loop that mirrors `_nv028338rm`:
- budget = `timeout_us.unwrap_or(self.read_pascal_register(0x1e0c).unwrap_or(0x3f_ffff))`;
- each iteration: read 0x2634; PRI error -> 0x65; pending bit 20 clear -> done;
  otherwise `self.service_interrupts()`, a short delay (the original yields), and
  elapsed accounting;
- on budget expiry flush the bus and return 0x65.
`service_interrupts` (rmapi_engine.rs:5880) already acks runlist events (0x2a00),
PBDMA interrupts, and PGRAPH interrupts/SW methods, so no new ISR code is needed.
`preempt_wait_loop` stays for the pure-poll callers or gains a service callback.
Verify with `cargo test -p nv-rs-core` (engine tests use the mock HAL) and the
kernel-module gate; then hardware.

- `_nv059505rm` returns 0x65 when the timeout record expires (or immediately when the GPU-loss flags +0x917/+0x918/+0x926 are set), confirming 0x65 = wait expiry in the original.

### The cuCtxCreate hang loop is on MC_SERVICE_INTERRUPTS (0x20801702)

After the preempt-wait fix the module loads and `cuInit`/`cuDeviceGet` succeed; `cuCtxCreate` then loops. The driver's control table dumped at module exit shows `0x20801702` called 544 times (ring: repeated 20801702), i.e. libcuda retries MC_SERVICE_INTERRUPTS while some engine event it waits for never arrives. Our handler forwards to `engine.service_mc_interrupts` (gpu.rs:7680). The in-kernel sampler notes (0x524c25xx) did not appear in dmesg, so either the notes are rate-limited away or the service path returns before sampling - to check. Also seen: 0xd01 x162, 0x80170d x72, 0x906f0101 x120, 0xa06f0103 x24, 0x20801218 x48.

### Stock never calls MC_SERVICE_INTERRUPTS in cuCtxCreate

The golden baseline (`captures/golden/stock-580-gm108-cuCtxCreate-controls.txt`)
contains zero `0x20801702` controls. The 544-call retry loop therefore only happens
because libcuda is waiting for a GR interrupt/completion that our driver never
delivers (PGRAPH INTR reads 0 during the hang; the GR context load never finishes).
The loop is a symptom, not the cause: the root remains the GR context load (context
image contents / per-TSG copy, SAFry76's diagnosis).

### Merge of origin/master into the GM108 dev line: deferred

`origin/master` is `c1121e07` (fetched 2026-12-12). The dev line (`gm108-full-test`,
HEAD 132f24de) is 1329 ahead / 453 behind. A trial merge produced 19 conflicted
files (~170 hunks; largest: rmapi_engine.rs 47, uvm/interface_dispatch.rs 30,
uvm_bridge.c 22, uvm_interface_ffi.rs 15, rmapi_node.rs 14, channel.rs 12,
uvm_node.rs 12). Aborted to keep the tree clean; the merge deserves its own
session with a rebuild + test pass after resolution. The PR branches (#693, #856)
matter more for divergence than the dev line and should be checked against master
first.

Update: the merge is in progress in the worktree /home/agent/merge-wt (branch
gm108-merge-master). Resolved and staged there: HANDOFF.md, src/nvidia/Makefile
(export list union, 468 symbols), kernel-open/nvidia/pci_adapter.h,
kernel-open/nvidia/rmapi_node.c; one hunk of uvm_iface_exports.c. Fifteen
conflicts remain, documented in /home/agent/merge-wt/MERGE-STATE.txt. The main
tree is untouched and clean.

### REA: original set-page-directory handler _nv022170rm (control 0x801813)

Located via the NVOC export (.rodata+0x4daa5d0: 0x801813, size 0x20, validator _nv002907rm, handler _nv022170rm). The handler issues the 7-argument call as _nv054734rm(gpu, obj, *puVar2, puVar2[1], puVar2[2], *(u64*)(puVar2+4), puVar2[6]) where puVar2 = *(*(lVar9+0x48)+0x70) is a GPU-settings structure, not the ioctl params. This is the reference for mapping master (old,new,default,recovery_pde3) onto our uvm_set_page_directory arguments; the mapping is NOT yet established and must not be guessed.
- _nv054734rm is an internal control dispatcher (switch on param_5 = puVar2[2], a control id from the GPU settings structure, with params pointer puVar2[4..5] and size puVar2[6]). So the 0x801813 handler re-dispatches an internal control; the mapping to our uvm_set_page_directory needs that internal control id and its handler, another REA hop. All recorded in the brief.
- _nv054073rm -> _nv059517rm(1): the settings object behind the internal control id is the same probe that selects the +0x1fd8 index (_nv034037rm). Next hop: _nv059517rm and the +0x48/+0x70 fields of its result.
- _nv043255rm is a red-black tree lookup keyed by the probe index (no static constants); the settings registry behind the internal control id is populated at runtime by the probe object. Following it statically would need the registry initializer - multi-session REA.
- 2026-12-12 night (merged line, hardware): GPFIFO_SCHEDULE 0xa06c0101 still returns 0x65 with the preempt-wait fix in place, and no 524c51xx notes fired - so it is NOT the preempt_group wait. Candidate 0x65 sources in the merged engine: CE scrub/retire (rmapi_engine.rs:10760 ScrubCeOutcome::RetirePending "CE work may still be in flight", 10767), 10621/10643, 13248 - the CE path matches the M10 copy-channel-never-runs wall.
- 2026-12-12 night (merged line, ring dump): the cuCtxCreate loop is d01 80170d 906f0101 906f0101 20801218 repeated, ending in a06c0101 -> 0x65, then 20800146. 0x906f0101 is kchannelCtrlCmdGetClassEngineid (not a schedule); the failing control is the TSG-level GPFIFO schedule after the repeated GR context-size query 0x20801218. 0x20800146 is a GPU control (table id 0x118). Fixed this round: runlist wait (0x2284) now services interrupts with the configured timeout (35993bb8) - did not change the 0x65, so the remaining source is in the a06c0101 TSG-schedule path itself.
- 2026-12-12 late (instrumented run): schedule() returns 0x65 from submit_runlist_internal, with 0x2284 = 0x9 (PENDING clear) and 0x2100 = 0 at that moment, 0x2634 = 0. The pool forwarder for note_schedule was missing (added). Next: read runlist_begin/submit and the engine runlist_submit path for the 0x65 source.
- 2026-12-13 (instrumented run): 0x1e0c reads 1, so the wait budget from it was 1 us; with a 1 s floor the GPFIFO schedule now SUCCEEDS (stage 4 = 0) and cuCtxCreate returns 1 (INVALID_VALUE) instead of 999. New failure point: UVM ioctl 0x1b returns rmStatus 0x1e = NV_ERR_INVALID_ADDRESS (no RM control error in dmesg). Next: trace the 0x1b handler in va_space.rs/uvm path for the rejected address range. 0x2634/0x2284/0x2100 at note time were all clear.
- 2026-12-13: 0x1b block words f075a5b9 d7509245 a79706bc 4010fd1c 00000008 c1d00001 5c00003c 0x0 x7. As (base 0xd7509245f075a5b9, length 0x4010fd1ca79706bc, count 8): base is unaligned, so UVM correctly returns INVALID_ADDRESS. Our 0x1b params builder produces a bogus range - fix it (bind_channel_resources / retain_channel_into path).
- 2026-12-13 (hardware): restoring the GR gate on UVM channel resources removed the 0x1b INVALID_ADDRESS (libcuda passes an empty base/length window for the non-GR channel). cuCtxCreate now hangs in the GR-interrupt wait with five schedule calls succeeding and no RM control failures - back at the GR-context wall, now on the merged engine with 1 s wait budgets.
- 2026-12-13 (hang samples via gr_context_buffers, which repeats during the wait): PGRAPH INTR 0x400100 = 0, FECS error word 0x409c18 = 0 (no firmware error), FECS CPUCTL 0x409100 = 0x20 (halted). The golden context promoted without a firmware error, but FECS is halted and never raises the completion interrupt. Next: find where FECS should be running during channel context load and why it is halted.
- 2026-12-13: FECS CPUCTL 0x409100 reads 0x20 both during the hang and at teardown; stock only writes 0x2 at FECS start and never reads CPUCTL back, so 0x20 is likely the idle post-init state, not by itself the fault. Open question stays: why the channel context load never completes (PBDMA holds SET_OBJECT, no PGRAPH interrupt).
- 2026-12-13: the stock trace shows NO PGRAPH INTR register traffic between 512.44 and 513.18 (the context creation/load window) - INTR registers are only written at init (510.72) and teardown (513.18). So the context-load completion in stock is not a host-visible PGRAPH interrupt; it is PBDMA/engine state that releases the held SET_OBJECT. Root stays: our GR context load never completes.
- 2026-12-13: captured stock FE method stream (0x404488/0x40448c) right after the golden save at 512.470: headers 0x87bdb097,0x8786b097,0x878eb097,0x8796b097,...,0x87beb097 then data 0, then 0x8520b097... The low 16 bits are constant (0xb097) while bits 16-23 increment by 8 - the exact FE_METHOD_ADDR packing is not decoded; needs REA of the closed driver FE push path. Raw lines: awk window 512.47..512.70 on target/mmiotrace/stock-fifo-mmiotrace.txt.

### Next-session plan (2026-12-13)

Goal: why the channel GR context never loads (PBDMA holds SET_OBJECT).

1. Follow SAFry76 steps (PR #856 comment 7614261974): sw_nonctx init, global buffers, scratch instance, FECS bind (3), replay, golden save (9), per-TSG copy with header words. Ours does these (474f notes fire); the open delta is image contents/header words and the per-TSG copy.
2. Compare the per-TSG copy: TsgGrCtx / tsg_gr_ctxs in rmapi_engine (RAMIN +0x210/+0x214 = WFI ptr). Verify copy address/size/header words against stock (stock: no per-channel FECS method).
3. If needed REA _nv033210rm (golden header word +0x1c) in the Ghidra full project (tools/ghidra/DecompileNamed.java).
4. Hardware: after a change rerun target/run_ctx.sh and check for progress past the MC_SERVICE_INTERRUPTS wait (PGRAPH INTR 0, FECS error 0 today).
- 2026-12-13: the stock trace has 1110 PRAMIN address writes but only 4 data writes (0x1714), so channel/RAMFC words go through BAR2-mapped windows, not the PRAMIN window. Decoding the WFI ptr values needs the BAR2 window stream; tools/decode_pramin_wfi.py is the PRAMIN-only decoder (finds none).
- 2026-12-13: all 1264 accesses in the 0x700000 PRAMIN data window are at offset 0 (window handshake); the trace does not contain RAMFC word traffic in decodable form. This decode line ends here; next steps are in the plan section.
- 2026-12-13: decompiled _nv033210rm (per-TSG bind): sets the copy header word +0x1c = 1 then calls engine vtable +0xde8. Our tree writes +0x1c = 1 at golden creation (rmapi_engine 5957, 8825) and the per-TSG copy carries it over (full-image copy), so this step is covered. Decompile output at /home/agent/dec_33210.txt.
- 2026-12-13 lead: stock channel context list is MAIN, PATCH, PM (uvm.md); our retain_channel_into reports only ONE resource (MAIN) and per-TSG copies only store the MAIN image (tsg_gr_ctxs). If PGRAPH needs the PATCH (and PM) context mapped in the channel VAS to complete the context load, that would explain the PBDMA holding SET_OBJECT with CTX_STATUS seemingly valid. Next: allocate+copy all three images per TSG and report all three resources (ids 0,1,2) with the FECS-derived sizes (0x14e00, 0x102c0, 0x1200).
- 2026-12-13: reading the rest of _nv033210rm: the per-channel context is processed in a loop over the BITS of a mask (lVar6+0x154); each set bit does FECS bind (_nv031605rm), directory setup, save (_nv013582rm) and engine vtable calls for one buffer. So the original manages a list of up to 13 context buffers per channel, not one image; our implementation handles only the MAIN image. This is the concrete gap behind the context load never completing. Next: enumerate the mask bits (buffer ids) and port the per-buffer loop.
- 2026-12-13: per-buffer golden save confirmed in _nv033210rm loop: for each enabled buffer bit: _nv043717rm(directory entry addr, gpu) -> address; _nv013582rm(gpu, gr, addr, 2) (FECS WFI save mode 2); _nv043703rm/_nv043773rm directory bookkeeping; _nv044027rm tracks the entry. Our create_golden_diag_gm107 saves once (MAIN). Port = loop the save over gr_ctx_count buffers with each buffer directory entry.
- 2026-12-13: _nv043717rm(entry, gpu): if entry+0x90 < 2 return entry else _nv043718rm(entry, _nv031448rm(gpu)) - secondary table lookup for multi-entry directories. Port shape: per enabled buffer i: map_ctx_va_v1(pdb, va_i, vram_i) then FECS save mode 2; MAIN works, buffers 1..n need their VA slot and backing.
- 2026-12-13: _nv043718rm walks a linked list at entry+0xe0, param_2 nodes deep - the per-buffer directory entries are chain nodes. Our instantiation writes PDE slots directly (setup_golden_instance_block_v1/map_ctx_va_v1); multi-buffer support means installing one slot per buffer in the same chain order.
- 2026-12-13: map_ctx_va_v1(pdb, va, ctx_phys) is already generic per VA, so the port needs (a) per-buffer VA assignment, (b) per-buffer golden save loop, (c) per-buffer backing in TsgGrCtx, (d) resource list entries. Open evidence: the VAs stock assigns to buffers 1..n (instance subcontext entries of the GR channel in a stock trace).
- 2026-12-13 (PRAMIN decode, corrected window base 0x91700000): stock builds the channel v1 page tables with a huge VA range filled to a DUMMY page (PTE 0x7fd401 -> phys 0x7fd4000), and one PT (0x7ffea000) with a few real entries (0x7ffe000, 0x7fff000, flags 0x1/0x11/0x21). So the channel VAS is mostly a dummy mapping - the earlier three-images theory needs revisiting; the real mappings are few pages. Tools: tools/aggregate_pramin.py, tools/pte_targets.py, tools/pt_page_detail.py.
- 2026-12-13: every decoded directory entry also targets the dummy 0x7fd4000; the channel VAS is a placeholder reservation at alloc time and real context mappings are installed later by promotion (0x2080012b). Comparing our VAS against stock must use the promoted state, not the alloc-time tree. tools/dir_entries.py.
- 2026-12-13: the BAR2 windows in the stock trace are config/ROM mappings, not page tables; the PRAMIN stream shows only the dummy-filled VAS. The promoted (real) context mapping is not visible in this capture - it must be written by another route (instance/subcontext entries or a later phase). Open: capture the promoted state or REA the promotion handlers (_nv057863rm/_nv033820rm per uvm.md).
- 2026-12-13: the real entries in the channel VAS PT are 14 -> 0x7ffe000 and 3 -> 0x7fff000: a 2-page (8 KiB) runlist buffer mapping. So at this capture the channel VAS = dummy fill + runlist; the GR context images are not mapped here (they arrive by promotion or via instance subcontext entries). Decode line concluded.
- 2026-12-13: 6105/6106 never fire: tracked_channels is empty at gr_context_buffers time (0x20801218 precedes the TSG schedule that binds members). The WFI sample belongs in the bind/promote path (promote_ctx) instead. FECS samples from the same path stay 0/0/0x20.
- 2026-12-13 ROOT-CAUSE LEAD: promote runs with ONE entry (610a = buffer_id 0, MAIN) but gpu_virt_addr = 0, so promote_ctx never writes RAMIN 0x210/0x214 - the channel never references the GR context, matching the PBDMA holding SET_OBJECT. Earlier sessions saw PROMOTE_VA = 0x800200000 (nonzero), so this is a regression on the merged UVM. Suspect: map_channel_resource returns OK without mapping when find_tree_mut(gpu_va_space) is None (silent no-op), leaving the promote entry VA at 0. Next: check why the VA-space tree is absent at channel registration and make the no-op path fail loudly.
- 2026-12-13 CORRECTION: with samples moved, every channel promotes buffer 0 at the SAME VA 0x800200000 (dedupe hid repeats); instances 0x7c9a3000 downward are distinct channels. The WFI ptr IS written; the earlier VA-0 run never executed that branch. Context is referenced but the load still does not complete - next: shared-VA correctness and the FECS idle/PGRAPH INTR 0 state.
- 2026-12-13: during the hang NV_PGRAPH 0x2640 reads 0 - no context loaded on GR, consistent with PBDMA holding SET_OBJECT while the WFI ptr is written. Next: compare with stock 0x2640 during its context creation; why the GR context switch never starts.
- 2026-12-13: stock also reads 0x2640 = 0 throughout context creation (0x10051005 only at teardown), so our 0x2640 = 0 matches stock and does not discriminate. Next discriminating evidence: instance subcontext entries / promoted directory state.
- 2026-12-13 ROOT CAUSE PROVEN by in-driver walk: WFI ptr verified (0x200004/0x8) but the instance PDB (0x200 = 0x184d1c06 -> 0x184d1c000) has an EMPTY PDE for the context VA 0x800200000 (6110/6111 = 0/0). PGRAPH cannot fetch the context, so the load never completes and the PBDMA holds SET_OBJECT. Most likely the registration mapping was skipped: map_channel_resource returns Ok silently when find_tree_mut(gpu_va_space) is None. Next: why the VA-space tree is missing at UVM_REGISTER_CHANNEL (or the mapping targets another root than the instance PDB).
- 2026-12-13 CONCLUSION: instance PDB 0x200 = 0x184d1c06 / 0x204 = 1 is a SYSMEM root = UVM own tree. Master builds it in MMU v2 format while Maxwell walks v1, so the context PDE reads empty though UVM mapped the VA (matches SAFry76 wall: v2 tables, fixed by v1). Our pre-merge branch had v1-aware UVM mapping; the merge replaced it with master v2-only. FIX: build v1 tables in the UVM tree mapping (64K dual-PDE dir, 256K small-page tables, convert PTEs, big page size from 0x100c80 bit 0).
- 2026-12-13: v1 support ported into the merged UVM tree (6b8c29f2; build and 2625 tests green) but the context PDE is still empty on hardware (6110 = 0, PDB 0x200 = 0x23cbfc06). UVM maps v1 into its own tree; the channel instance PDB never receives that root: master uvm_set_page_directory (rmapi_engine 5352) is the v2 migration implementation and our Maxwell v1 branch (copy PDEs from copy_src, update instance +0x200 in bound channels) is missing. NEXT PORT TARGET: our v1 branch from e72e1c57 (our_engine.rs 2479-2650).

## Stock FIFO mmiotrace re-analysis (2026-12-20)

The stock 580.178.04 `cuCtxCreate` mmiotrace captured on this card
(`target/mmiotrace/stock-fifo-mmiotrace.txt`, 745,489 entries, BAR0
`0x91000000`, window 510.0-513.2 s, `cuCtxCreate_v2 = 0`) is still on disk and
was re-read against `nvkm/engine/fifo/gk104.c`/`gf100.c`. Facts, all [O]:

- **Runlist submits** (`0x2270 = target << 28 | addr >> 12`, `0x2274 = id << 20 | count`):
  target 0 (VRAM) on every submit. Runlist **4** gets single-entry submits
  `0x400001..0x400008` at buffers `0x7fd82000` / `0x7fd86000` (alternating);
  runlist **0** gets `count = 2` at `0x7fc60000` / `0x7fc80000`, later
  `count = 0xb`. So GM108 CUDA uses at least runlists 0 and 4, not only 0.
- **Pending reads**: `0x2284` (runlist 0) and `0x22a4` (runlist 4) after each
  submit; the value is the pending entry count and increments per submit
  (`gk104_runl_pending` reads `0x2284 + id * 8` bit 20).
- **PTIMER**: 16 writes of the alarm `0x9420` during the window (values like
  `0xcc9140e0`, `0x15d91ea0` = now + delta) and 292 reads of the time
  `0x9410`. Stock drives timeslice/timeout handling from the timer; our driver
  never writes `0x9420`.
- **Channel preempt**: `0x2634` is written with channel ids (`0x3`, `0x4`,
  `0x10..0x13`, `0x01000005`, `0x1`, `0x0`) and read back after each write
  (`gf100_chan_preempt` writes the id; `gf100_runl_preempt_pending` tests bit
  20). Stock does not touch `0x2638` in this window, which our schedule path
  polls.
- **PFIFO INTR**: `0x2100` stays 0 through all submissions, and `0x2a00` is
  never accessed in this window; the runlist-event path is not exercised by a
  healthy `cuCtxCreate` here. `0x100` (PMC_INTR_0) is handled as
  `W 0 / W 0x80000000 / R = 0xc1100000 / W 0`.
- **PBDMA registers** (`0x4xxxx`) are not accessed at all.
- **CCSR** (`0x800000 + chid * 8`, bind/enable/runlist field) does **not**
  appear in this capture: channels were bound before the capture started, so
  which channel sits on runlist 4 vs 0 still needs an earlier capture or the
  runlist image.
- `0x88000` is the PCI config mirror (reads `10de:134d`, class `030200`;
  writes `0x100403/0x100407` = memory/IO enable + bus master), not a FIFO
  register.

`0x70000` is the FB flush (`NV_UFLUSH_FB_FLUSH`): stock writes 1 and polls
until the low bits read 0 (534 writes / 546 reads), the same pulse our
`flush_pascal_bar1` performs.

Open questions from this trace: the channel-to-runlist assignment (4 vs 0);
and which timeout each PTIMER alarm delta implements.

### Ghidra project on the closed object (2026-12-20)

A headless Ghidra 12.1.2 project of the relocatable `nv-kernel.o_binary` now
exists with the absolute relocations applied before analysis
(`tools/ghidra/relocs.py` + `ApplyRelocs2.java` on the REA-tools slice).

- `_nv028064rm` (0x0062c8f0) drives the runlist entry writer object at
  channel `+0x858`: it first calls method `+0x50` with 7 arguments (instance,
  and `+0x128`, `+0x130`, `+0x140`, `+0x180` of a context object), then method
  `+0x48` with 11 arguments including `+0x274`, `+0x3c0`, `+0x3a4`, `+0x3a8`.
- Both `0x2634` (5 uses) and `0x2638` (12 uses) appear in the closed object, so
  our `0x2638` runlist-preempt poll has REA support next to stock's channel
  preempt on `0x2634`.
- Next hop: decompile the `+0x48` / `+0x50` method bodies (locate them through
  the vtable the creator stores) to recover the exact TSG-header and
  channel-entry words stock writes, and compare with
  `fifo::encode_runlist_tsg_v1` / `encode_runlist_channel_v1`.

### Independent confirmation against nvkm (Linux source, 2026-12-20)

Cross-checked our encodings against `nvkm/engine/fifo/gm107.c`/`gk110.c`/`gf100.c`
[O]:

- Channel runlist entry: `gm107_runl_insert_chan` writes `[chan->id,
  inst->addr >> 12]` - exactly `fifo::encode_runlist_channel_v1(chid, inst)`.
- TSG header: `gk110_runl_insert_cgrp` writes `(chan_nr << 26) | (128 << 18) |
  (3 << 14) | 0x2000 | cgrp->id`, word1 0 - exactly
  `fifo::encode_runlist_tsg_v1` with timeout 128, scale 3 (and the `_nv055353rm`
  packing we recovered).
- Preempt: `gk110_cgrp_preempt` writes `0x2634 = 0x01000000 | cgrp->id` (TSG);
  `gf100_chan_preempt` writes the channel id; `gf100_runl_preempt_pending`
  tests `0x2634 & 0x100000`. Our code also polls `0x2638` per-runlist bits,
  which the closed driver uses too (`_nv028063rm`, `_nv028344rm`,
  `_nv027673rm` shift the runlist bit into `0x2638`), so both registers are
  in use: `0x2634` channel/TSG preempt, `0x2638` runlist preempt.
- The PTIMER alarm writes (`0x9420`) track elapsed time at ~1 GHz with a
  roughly constant offset, retried with the same value; the timeout they
  implement is not established from the trace.

### CCSR channel setup from the same trace (2026-12-21)

The `0x800000 + chid * 8` block was missed by an earlier filter, so here is
what stock actually does [O]:

- Bind: `W 0x800000+ch*8 = 0x80000000 | (inst >> 12)` (e.g. ch0 =
  `0x8007fca0`, inst `0x7fca0000`), then `R 0x800004+ch*8 = 0x11000000`,
  `W = 0x11000400`, `R = 0x11000001`. The trigger is `0x400` and the runlist
  field (bits 16-19) is **0 for every channel** - all ~20 channels are bound to
  runlist 0 in CCSR.
- Teardown: read `0x11000001` (or `0x11000000`), `W = 0x11000801`
  (disable trigger `0x800`), `W 0x800000+ch*8 = 0`, then poll until the
  control reads 0. Channels 8-15 are disabled once before they are even bound.
- The instance blocks are 4 KiB (`0x7fca0000`, `0x7fc45000`, `0x7f74a000`,
  `0x7f749000` .. `0x7f726000`).

Open question this raises: the runlist submits use `0x2274 = 0x400001 ..
0x400008` (id 4 under `id << 20 | count`) and `0x2274 = 2` / `0xb` (id 0), yet
every CCSR entry is on runlist 0. The id is not a flag: `_nv028203rm`
(0x00642db0, decompiled) builds `0x2274` as `count | (param_5 & 0xf) << 20`
and `0x2270` as `addr & 0xfffffff | (param_4 & 3) << 28`, i.e. a genuine
4-bit runlist id and a 2-bit target. So either a channel is scheduled on
runlist 4 without a CCSR field (the engine-to-runlist mapping from PTOP), or
runlist 4 carries entries for channels bound outside this capture. Not
settled; the next evidence would be an earlier capture covering channel
creation, or REA of `_nv027760rm`'s engine-to-runlist table.

The PRAMIN stream in the same window (85,000 writes) covers
`0x7fd40000-0x7fd7ffff` (four 64 KiB blocks), one block at `0x7fd80000` and
`0x7ffe0000`/`0x7fff0000`; it does **not** cover the runlist buffers
(`0x7fc60000`, `0x7fd82000`), so their contents are still unrecovered.

### MMU dummy-page registers: stock's exact values (2026-12-21)

The trace also has a second BAR0 mapping at `0xb0000000`, which an earlier
filter missed. With it, stock's sequence in this run is [O]:

| Access | Value |
|---|---|
| `W 0x4188b4` | `0x007fd400` (buffer_word of `0x7fd40000`) |
| `W 0x4188b8` | `0x007fd600` |
| `W 0x100cc8` | `0x00000000` |
| `W 0x1facc8` | `0x00000000` (readback of `0x100cc8`) |

Closed-driver REA [D]: `_nv045271rm` calls `_nv045270rm` (writes `0x100cc8/ccc`
from the `MEMSYS+0x410/0x408` descriptors) and then `_nv046031rm` only when
`GPU+0x52fc == 0`; `_nv033298rm` writes `0x8b4/0x8b8` under the same
condition with `(flag & 1) << 2 | (addr >> 12) << 4 | target & 3`.

Open point: in the same run stock wrote a nonzero value to `0x4188b4` but
zero to `0x100cc8`, although the dossier pairs both with the MMU write page.
Either the descriptors differ at those two call sites or `0x100cc8` receives
a different buffer. Not settled; do not "fix" the values without that.

### FECS golden save runs on the channel's instance (2026-12-21)

Ordered `0x409500/0x409504` pairs from the stock trace [O]:

```
510.792  data=0x3fffffff method=0x21
510.792  data=0         method=0x10   discover image size
510.792  data=0         method=0x16   zcull size
510.792  data=0         method=0x25   pm size
512.4448 data=0x8007fc44 method=0x03  bind, instance 0x7fc44000
512.4759 data=0x8007fc44 method=0x09  golden save
```

Stock binds FECS to **the channel's own instance block** (the same
`0x7fc44000` that CCSR binds at 512.4795) for the golden save, so GR state is
saved into the context buffer the channel will execute. Our
`setup_golden_instance_block_v1` builds a separate scratch instance and binds
FECS to that, then maps/promotes the saved image at a fresh VA - a different
architecture. Whether it is equivalent for GR execution is not established;
changing it would need a hardware run.
