# RISC-V workbench

Use the workbench to build a small RV64 design, debug real simulations and compare implementations. It also displays imported Chipyard evidence and includes a synthetic Rocket example. The factory runs commands in a trusted workspace containing the generator and tools. The installed app, daemon and submodule pins are unchanged.

## Open it

In a desktop build from the modified frontend, use **Cmd+Shift+P** on macOS or **Ctrl+Shift+P** elsewhere. Search for **RISC-V workbench**. The panel starts empty. The palette command is scoped to the active workspace. A source link opens a relative file at its recorded line. A handoff writes a private note only when requested. Copy the packet to share it with an agent after inspection.

For a component preview, use the saved **RISC-V local preview** service or run the following from the monorepo root. Use the reported port and append `/sandbox/riscv?state=factory&fit=component` to the daemon.localhost origin. Other named states are `empty`, `parent`, `failure` and `cycles`. The preview can prepare a command. Launch, file and note actions require the workspace tab.

```sh
make sandbox-status
# When this worktree's UI mode is free, with Corepack on PATH
make dev-sandbox-ui
```

## Create and verify a chip

Open **Chip factory**. Choose a name, core, instruction subset and program. **Build and simulate** starts the displayed local command with a unique attempt ID. **Open last run** reads the latest completed attempt, including failures. Switching panes can discard the form and comparison. Keep the printed run directory for replay. Cancelling leaves partial files on disk. A stopped run cannot earn a pass.

The design input is the form or its equivalent [command line](../../scripts/riscv/design.py). Each job records `design.json`, generates `ISA.adoc` and `Architecture.adoc`, and builds `Design.scala` from the shared [integer unit](../../scripts/riscv/Tiny.scala) and selected [pipeline](../../scripts/riscv/Pipeline.scala). ISA choices constrain the actual decoder. The AsciiDoc files document the design and are regenerated on each run. Defining new opcodes requires extending the generator, reference model, decoder and proofs. Each attempt uses one RV64 hart, a single clock, 1 KiB instruction RAM at `0x80000000`, reset-time loading, and 1–256 supported 32-bit instructions. There are no branches, data memory, interrupts, OS or privilege transitions.

| Core | Scheduling | Use |
|---|---|---|
| Separate fetch | Two clocks per instruction | Reference and rollback configuration |
| Fused fetch | Fetch and execute in one clock | Check the tradeoff between active cycles and logic depth |
| In order | Two queue entries, issue the oldest pending instruction | Observe stalls on read-after-write dependencies |
| Out of order | Four queue entries, issue the oldest ready instruction | Observe an independent instruction passing a stalled one |

Both pipelines read committed registers, issue at most once per clock and retire in order. These are standalone cores with a shared `TinyChip` port contract. The Rocket and BOOM generators are separate projects.

### Local setup and replay

On Apple silicon use the prerequisites in the Lean section below and Homebrew GMP. Use Python 3.11 for setup. Archives, tool environments and build caches stay under `.dev/rv`. Start in the monorepo root. If the frozen Lean study is already installed and its receipt matches, reuse it. Full verification uses the FireSim assembly for Rocket Chip Diplomacy even when metasimulation is disabled.

```sh
bash scripts/riscv/setup.sh
bash scripts/riscv/check.sh
bash scripts/riscv/setup-spike.sh
bash scripts/riscv/setup-firesim.sh
bash scripts/riscv/setup-physical.sh
python3 -B scripts/riscv/design.py --name Orbit --schedule fetch --program edges --flow all
```

| Interface | CLI flow | What has to pass |
|---|---|---|
| Verilator | `rtl` | Generate specifications and ELF, run Sail, emit CHIRRTL and CIRCT SystemVerilog, simulate `TinyChip` and `TinySmoke`, prepare a hashed FireSim bundle |
| Full verification | `verify` | Also compare Spike, generate and check Lean proofs, negotiate the fetch contract in Diplomacy |
| Hammer | `physical` | Full verification, cell mapping, gate simulation and dry run of implementation dependencies |
| FireSim | `metasim` | Full verification, Golden Gate compilation and local Verilator metasimulation |
| Hammer + FireSim | `all` | Both of the preceding flows on the same input |

The runner prints `.dev/designs/<run>`. Inspect `stages.log`, `result.json`, per-stage logs, `TinyChip.fir`, `TinyChip.sv`, `program.sail`, `spike.json`, `Proof.lean`, `diplomacy.json`, `samples.txt` and `waves.vcd`. A missing required tool or changed frozen input stops the run. Keep private logs and source material on the approved machine. Only execute scripts and replay simulator binaries built from trusted local sources.

**Architectural checks.** The design-specific Sail override in `zero.json` initializes the device tree address to zero so that x11 matches the reset state of Spike and TinyChip. Spike starts at the ELF entry with the device tree disabled. Match PC, instruction, destination and 64-bit write value in order. x0 writes have zero effect. A final zero must fault without retiring within 4096 active clocks. The [per-program Lean proof](../../scripts/riscv/prove.py) checks RAM bounds, encoding, enabled profile and architectural effects against Sail with an axiom audit. Only full-mask, unmodified fetch and fused RTL can match the earlier frozen study. The new pipelines have no sequential RTL refinement theorem.

**Connectivity.** [Topology.scala](../../scripts/riscv/Topology.scala) negotiates a read-only TileLink edge from hart 0 to the instruction RAM using the pinned Rocket Chip libraries. It checks a single source, a four-byte aligned Get, the exact address range and expected rejections. The simulated core still reads local memory directly. `rtlWired` remains false.

### Triage and compare

1. Select separate fetch, `edges`, Verilator and **Inject a sign-extension bug**. Cycle 2 shows x1 = `0xfff` for `ADDI x1,x0,-1`. Sail expects `0xffffffffffffffff`. Jump to the mismatch, step through events, zoom and inspect `mismatch.json`. Remove the fault and rerun. The prior attempt remains available on disk.
2. Select out-of-order issue and custom words `00100093 00108093 00108093 00700113`. Click **issueBypass · 5** in the waveform. At cycle 5, PC `0x8000000c` issues ahead of the blocked instruction at `0x80000008`. In-order issue stalls there. Both retire four words in eight clocks. The VCD records the pre-edge ports at tick `2 × cycle`. The viewer checks those ports against the sample stream before overlaying pipeline signals.
3. **Run and compare all 4 cores** runs each schedule sequentially using the selected flow, including FireSim. The cycle ranking requires all four successes with matching ELF and Sail trace digests. For Hammer runs, switch between **TinyChip.sv** and **TinyChip.mapped.v** at the same waveform cycle. The viewer checks the hashes, mapped cell counts, area, stalls, retirement and stop against the saved reports before displaying a successful comparison. Internal issue signals are available on pipeline RTL only.
4. Use **Prepare specialist tasks** to create private review cards for Chisel and Diplomacy, ISA and Lean, Verilator, and FireSim and Hammer. Assign the cards to agents in Intent and reconcile their findings against the same attempt ID. The panel does not send tasks externally or promote a design.

Run the following probes in a trusted checkout. The last command should reject the first disabled instruction at index 4. The ISA mask is hexadecimal, with bit 0 first in the order ADD, SLL, SLT, SLTU, XOR, SRL, OR, AND, SUB, SRA, ADDI, SLTI, SLTIU, XORI, ORI, ANDI.

```sh
python3 -B scripts/riscv/design.py --name ResetProbe --flow verify --program custom --isa 0400 --words 00058093
python3 -B scripts/riscv/design.py --name Orbit --schedule ooo --flow all --program custom --words 00100093,00108093,00108093,00700113
python3 -B scripts/riscv/design.py --name MissingOp --flow verify --program edges --isa 0400
```

For a regression run, pass three full-mask run directories in fetch, in-order, out-of-order order to `python3 -B scripts/riscv/regress.py`. It compares five images against Sail and Spike, checks the cycle 5 issue witness and rejects a missing stop or changed harness.

### Compare the measured results

The same 22-word `edges` program ran through all four configurations. Active clocks count through the last retirement. FireSim target clocks include reset, image loading and termination. The mapped area uses one Nangate45 typical Liberty view with RAM implemented as registers and logic.

| Schedule | Active clocks | FireSim target clocks | Mapped cells | Liberty area units |
|---|---:|---:|---:|---:|
| fetch | 44 | 357 | 44,705 | 90,882.358 |
| fused | 22 | 334 | 48,977 | 93,451.120 |
| inorder | 25 | 337 | 47,716 | 92,822.828 |
| ooo | 25 | 337 | 49,111 | 96,545.498 |

Fused fetch used the fewest active clocks. Its mapped area rose by about 2.8% over separate fetch. Compare post-route timing, energy and area before promoting it. Retain `--schedule fetch --isa ffff` as the parent. The 64-instruction dependency chain took 129 clocks on both pipelines and 128 on the parent. The full 256-word seed-42 image took 268 clocks on each pipeline and 512 on the parent. Engineering productivity requires a separate timed study with the same acceptance criteria, including human intervention and retries.

### FireSim and physical handoff

Inspect `firesim/manifest.json` and run `python3 -B "$run/firesim/firesim.py" check` with `run` set to a trusted run directory. Follow the [standalone FireSim flow](https://github.com/firesim/firesim/blob/1.22.0/docs/Advanced-Usage/FireSim-without-Chipyard.rst) pinned by [setup-firesim.sh](../../scripts/riscv/setup-firesim.sh). The harness uses the examples project, `TinyHarness`, `NoConfig` and `F2Config`. Run one metasimulation per tool checkout. `bash scripts/riscv/metasim.sh "$run/firesim"` checks the clock, reset, peek/poke and termination bridges and requires `TinyChip PASS`. A prepared manifest alone carries no metasimulation credit. No FPGA image, allocation, deployment or guest boot is included.

The [Hammer stage](../../scripts/riscv/physical.py) resolves a 10 ns constraint at 1.1 V and 25 °C. Yosys maps the emitted RTL. Verilator replays the program using zero-delay cell functions derived from the same Liberty file. The comparison checks stalls, retirement values and the terminal fault. This is workload verification. Formal equivalence and timing closure remain open. Inspect `physical/status.json` for status and missing evidence, and the named attempt directory for the mapped netlist, SDC and gate waveform.

### Rehearse a block layout on Nangate45

Run **Hammer** or **Hammer + FireSim** in a trusted workspace. Keep the design ID printed in the workbench. Under **Open run by ID**, paste that ID to restore a previous design. After mapped simulation passes, choose **Place and route**. The command takes the verified Hammer netlist, SDC, RTL trace, program and harness. The synthesis report stays unchanged. Each OpenROAD attempt gets a separate directory under `layout/`. **Cancel** keeps partial logs. **Open last layout** opens that design's most recent completed export, including any reported violations.

The optional setup uses Docker, the GitHub CLI for public platform views and a local Python 3.11 environment for KLayout. It pins the ORFS image by digest and checks the individual library and rule file hashes. Apple Silicon uses a native OpenROAD package with the same ORFS views. During implementation the container has no network and mounts only the attempt directory.

The workbench and CLI share one OpenROAD slot per checkout. Detailed routing can exceed 4 GiB per core. Other layouts wait until OpenROAD exits, while replay, GDS export and saved checks can proceed independently. Cancel a queued run with Stop. If Docker exits with code 137, check for an out-of-memory event and other checkouts using the same Docker host. An interrupted route needs a fresh layout attempt.

```sh
# From the repository root after the local setup above
python3.11 -B scripts/riscv/route.py --setup
python3 -B scripts/riscv/design.py --name Orbit --schedule fetch --program edges --flow physical
run=".dev/designs/$(cat .dev/designs/latest)"
python3 -B scripts/riscv/route.py "$run"
python3 -B scripts/riscv/route.py "$run" --check
```

Use the specific printed run directory instead of `latest` when building in parallel. An explicit `--attempt` takes 32 lowercase hexadecimal characters. The [runner](../../scripts/riscv/route.py) rejects stale synthesis inputs and existing attempt directories. If the router succeeded and a later check failed, `python3 -B scripts/riscv/route.py "$run" --retry-checks "$failed_attempt"` rechecks a trusted local export in a fresh directory and records the source attempt. A retry cannot bypass an incomplete routing stage. For a changed design or floorplan start a new layout.

For electrical or antenna violations, select **Repair loads and reroute** or run `python3 -B scripts/riscv/route.py "$run" --repair-loads`. This creates another layout from the same synthesis inputs. To shorten input wires flagged by the FreePDK45 antenna check, the repair places a buffer near each input, including the clock. After global routing it resizes and buffers with a 40% capacitance margin and a 20% slew margin, then repairs hold against a 0.06 ns margin, legalizes placement and updates the route guides. The 10 ns clock, library limits and rule deck stay unchanged.

Compare `before-repair.rpt` and `after-repair.rpt` with the final extracted reports. A clean estimate alone cannot pass. Check the independent KLayout results even when the router reports zero violations. Multiple antenna markers can describe different polygons on the same wire. A specialist handoff includes the selected layout ID and GDS hash when a layout is open.

If a repaired layout still has electrical violations, open `electrical.rpt` and select **Repair loads and reroute** again. The equivalent command is `python3 -B scripts/riscv/route.py "$run" --repair-from "$attempt"`, where `attempt` is the ID of the repaired layout you just reviewed. Each pass starts from the same mapped design. The runner audits the earlier reports and routed netlists, reapplies the previous changes in order and adds one change per newly failing pin. It can resize supported Nangate45 buffers, replace a NAND2_X1 driving an overloaded ZN output with NAND2_X2, or add a BUF_X4 to isolate a flip-flop Q output. Each named driver must match the live cell and connect to a signal net. An unsupported driver stops the attempt for inspection.

Expand each **OpenROAD · --repair-from** entry to see the changes prompted by that report, most recent first. Keep all linked attempt directories together. Each receipt records the previous receipt hash and the cumulative changes. The audit checks the router log and rejects altered or cyclic history and repeated identical changes. Inspect the new routing, extracted timing, electrical report, Verilator replay and KLayout results before accepting the layout. A new overload on a different pin requires a separate review and reroute.

The [OpenROAD recipe](../../scripts/riscv/route.tcl) uses a 500 × 500 µm block, nominal 5 µm inset, metal2–metal10 signal routing, a power grid, clock tree, setup and hold repair, detailed routing, fill cells and OpenRCX extraction. The 10 ns test clock uses 0.1 ns uncertainty, 0–1 ns I/O delays and 5 fF output loads. The RTL RAM maps to standard cells. The density plot counts functional cell origins per bin, excluding fillers and taps. It does not measure routing congestion or occupied area.

The separate-fetch and in-order placements exhausted the default routing budget. For these two schedules the runner reserves 30% of metal2–metal3 and 15% of metal4–metal10 capacity during global routing. Fused and out-of-order use the platform defaults of 50% and 25%. All schedules require zero global overflow and the same detailed routing checks. Treat these runs as feasibility checks. Match the routing settings before comparing physical performance across schedules.

| Evidence in the attempt | How to interpret it |
|---|---|
| `route.log`, `routed.def`, `routed.spef`, `setup.rpt`, `hold.rpt`, `constraints.rpt`, `electrical.rpt` | OpenROAD checks connectivity and reports router violations. OpenSTA uses extracted parasitics at one typical corner. Inspect the worst setup and hold paths separately, including total negative slack. |
| `routed.v`, `replay/mapped.txt`, `replay/waves.vcd`, `replay/gates.log` | Verilator compares the zero-delay routed logic with the original RTL through the terminal fault. Only deliberate open outputs of individual clock balancing loads get a line-specific missing-pin exception. Select **routed.v** on the waveform to keep the RTL cursor. |
| `TinyChip.gds`, `TinyChip.lyrdb`, `streamout.json` | [KLayout](../../scripts/riscv/streamout.py) checks the placed component counts, merges cell geometry, reopens the GDS, compares geometry and runs the public FreePDK45 deck. Both the runner and `--check` verify the deck and report hashes and recount markers by rule in the KLayout database. A successful GDS export can still have rule violations. |
| `status.json` | `complete` requires clean routing, timing, constraint and electrical reports, matched replay and zero research DRC markers. `violations` preserves a reviewable export and returns nonzero. `failed` leaves the previous layout pointer intact. `--check` rechecks the stored hashes and measurements, including the binary files, without rerunning the tools. |

These are **block-level research results**. Every receipt keeps `signoff: false`. The public deck has limited coverage, including known via enclosure limitations. The replay does not model delays or prove equivalence. Keep the parent configuration until the intended process, memory macros, I/O, power grid, multicorner timing, DFT, formal equivalence, foundry DRC, LVS and power integrity have independent evidence.

### Plan implementation on a qualified site

The [implementation planner](../../scripts/riscv/implementation.py) verifies the RTL and gate artifacts, builds Hammer's dependency graph and checks a dry run for placement, routing, formal comparison, timing, power, DRC and LVS. It adds the post-route formal and timing prerequisites missing from Hammer 1.2's generated rules. Local plans use a placeholder technology and cannot qualify a design for fabrication.

On an approved host with Hammer on PATH, supply a trusted flat project with the actual technology, clocks, tools, physical constraints, simulation activity and verification decks. Keep the site environment and a fresh output directory outside the workspace. Use paths without whitespace or make metacharacters. The planner binds the verified RTL as the final input layer. The site flow must resynthesize for its own library.

```sh
python3 -B scripts/riscv/implementation.py "$run" --project "$project" --environment "$environment" --output "$output"
make -C "$output" -nf flow.mk implementation
```

After site approval, `make -C "$output" -f flow.mk implementation` runs the configured jobs. Review the generated commands before using site resources. No job exit status grants signoff. Require a packaged top with pad and power planning, DFT, SRAM views, routed GDS, extracted multicorner setup and hold, equivalence, power integrity, DRC, LVS and foundry review before tapeout.

## Synthetic Rocket template

The template follows the configuration declarations in Chipyard revision `46d3f3917d30cbe87efc80e2089af16cc7c70f0c`, in `generators/chipyard/src/main/scala/config/RocketConfigs.scala` and `variables.mk`. The project and generator package are `chipyard`, with top `ChipTop`, model `chipyard.harness.TestHarness` and Verilator entry point `sims/verilator/Makefile`. The generated Scala places `WithNHugeCores(n)` before `AbstractConfig` in Config lookup order. The template's declared count is the only generator knob here. Actual resolved harts, bus widths, device attachment, clocks, resets and bindings require elaboration. The MMIO proposal is separate from this template. The demonstration devices and source locations are synthetic.

## Run the Lean and Sail cycle experiment

Choose **Lean 4 · Sail · RSI** in the workbench header or open the named preview with `?state=cycles&fit=component`. The recorded run in `packages/cloudlands-fe/src/features/riscv/cycles.json` comes from the standalone [TinyChip generator](../../scripts/riscv/Tiny.scala). The Rocket example has separate, synthetic data. Expand the rejected candidate for its first mismatch. Expand a theorem for its statement and audited axioms. In a workspace containing these sources, **Open in workspace** jumps to the recorded Lean line.

The design has one hart, 32 integer registers, one clock, synchronous reset, a program loader and 256 words of asynchronous instruction RAM at `0x80000000`. The reset loader initializes the entire RAM before execution. Programs use aligned, straight-line, 32-bit encodings. The core implements ADD, SUB, SLL, SLT, SLTU, XOR, SRL, SRA, OR, AND, ADDI, SLTI, SLTIU, XORI, ORI and ANDI. An unsupported word raises a fault without committing. The harness stops on that signal. Branches, loads, stores, privileged state, architectural traps, interrupts, caches and a bus are outside this experiment. This is an RV64 integer subset with a standalone Chisel top. A full ISA and a Chipyard SoC remain future targets.

### Frozen objective and result

Reduce active clocks through the last retirement on **every** image. Match the ordered Sail trace exactly and pass the proof gates. Reset, image loading and observing the final fault are excluded. Both schedules run with identical inputs. A score measures cycles only. Combining fetch and execution can lengthen the critical path. An elapsed-time claim requires clock constraints and like-for-like timing results.

| Frozen input | Retired | Separate fetch | Fused fetch | Sail comparison |
|---|---:|---:|---:|---|
| Edge values, all operations, x0 and overflow | 22 | 44 | 22 | Matched both |
| Dependent additions | 64 | 128 | 64 | Matched both |
| Validation image, seed 42, fills RAM | 256 | 512 | 256 | Matched both |
| Total | 342 | 684 | 342 | Every retirement matched |

The search space contains the two-clock parent, a one-clock candidate and a one-clock negative control. A second fault injection tests the transition checker. The validation image is deterministic, public and fixed separately from the directed tests. It carries no claim of blind evaluation. The candidate changes one elaboration parameter, `staged`. The eligibility decision requires all images and the negative controls, even when the aggregate score improves.

### Evidence and trust boundaries

| Layer | Executed check | Boundary |
|---|---|---|
| Component | [Extraction](../../scripts/riscv/extract.py) reads the two-state combinational Verilator JSON of the emitted IntegerUnit. Both accepted variants must have identical extracted logic. [Unit.lean](../../scripts/riscv/Unit.lean) proves register fields, legality and arithmetic for every supported encoding and arbitrary 64-bit operands. It also checks illegal zero and the sign-extension counterexample. | The small JSON translator and the RTL tools are trusted. The theorem quantifies over supported encodings. It does not prove rejection of every other encoding. |
| Retirement | [Chip.lean](../../scripts/riscv/Chip.lean) proves `commit i = sail i` using the generated register accessors and the exact generated `execute_ITYPE` and `execute_RTYPE` declarations from [the pinned Sail translation](https://github.com/opencompl/sail-riscv-lean/tree/51c635c460125ac87955d061fcd902ce03b8011f). x0 reads zero and suppresses writes. | The proof shares the generated Sail register interface. The instruction dispatch, PC sequence and fetch schedule are modeled here. The separately versioned Sail executable provides the dynamic oracle. |
| Chip model | Induction over any supported finite instruction list proves equality of the Sail state computations and PC/result traces after N fused or 2N staged ticks. [Audit.lean](../../scripts/riscv/Audit.lean) checks dependencies of ten results. The only permitted axioms are `propext`, `Classical.choice` and `Quot.sound`. | Apply to a valid initialized register state with an aligned, stable program fitting RAM. The model advances through its predecoded list. It makes no claim about arbitrary boot environments or instruction fetch faults. |
| Emitted chip | [Transition checks](../../scripts/riscv/transition.py) use Yosys and Z3 on flattened RTL. For arbitrary current states, check reset, RAM loading and fetch, read ports, retirement, writeback, fault and next PC in one clock. Each design requires a satisfiable transition and an unsatisfiable violation query. There are 105 staged and 103 fused obligations. | These are separate symbolic checks with the ALU as a boundary. The connection between these queries, the Verilator translation and Lean induction still needs a single machine-checked refinement proof. |
| Integration | [Harness](../../scripts/riscv/sim.cpp) and [measurement](../../scripts/riscv/measure.py) compare PC, word, destination and value at each retirement to the Sail simulator, including the full RAM boundary. | The tests cover three images. Physical timing, power, area and FPGA behavior remain unmeasured. |

The zero-extension control retires `ADDI x1,x0,-1` as `0xfff` instead of `0xffffffffffffffff` on the first clock. It passes the positive-only chain. The separate PC+8 mutation must produce a symbolic counterexample. A missed control, incomplete trace, unsupported input, solver timeout or failed proof stops publication.

### Reproduce and review

From the monorepo root, the saved **RV64 Lean and Sail replay** command runs the second line below. The first line provisions an Apple silicon worktree with the pinned archives and a local Python environment. It requires GitHub CLI access for the public archives, a JDK, Python 3.11, zstd, a C++20 compiler, make and Z3 5.3.3. The first build downloads Scala and Chisel dependencies. The measured build used Lean 4.29.0, Sail 0.17.1, Chisel 6.7.0, firtool 1.62.1, Verilator 5.054 and Yosys 0.72.

```sh
bash scripts/riscv/setup.sh
bash scripts/riscv/check.sh
cmp .dev/rv/report.json packages/cloudlands-fe/src/features/riscv/cycles.json
```

Stop the saved command to cancel. Each run retains its RTL, extracted Lean definitions, solver inputs and outputs, ELF files, logs and traces under the printed `.dev/rv/attempt.*` directory. The previous receipt moves to `previous.json` before a new run. The fresh receipt appears only after all gates pass. In the panel, **Import JSON** accepts a matching replay in the emitter's field order. The display uses the frozen, checked-in evidence and executes no imported commands. Changed reports require a new experiment review.

For promotion, pin an independent reviewer's public key, then choose **Explore candidates**. Copy the packet or save it to a private note. The reviewer reproduces the checks in an independent checkout and runs the existing `node docs/riscv/review.mjs packet.json` workflow below. The helper checks the report, current source hashes, transition counts, traces and selected candidate before signing. Human independence and key ownership require external confirmation. Only a matching signature enables **Apply to draft**. It changes the displayed and exported TinyChip constructor. **Restore parent** returns to `staged = true`. The generator source stays unchanged. Require a new proof run and independent review for each subsequent design change.

## Try the failure

The example bundle in `packages/cloudlands-fe/src/features/riscv/example.json` contains illustrative input IDs, excerpts and normalized events. No simulator produced it. Choose **DualRocketConfig**. Both UART and Status cover `0x40001000`. Click **Trace mismatch**. Hart 1 revisits PC `0x80000004` at retirement 3. Spike writes 1 and the RTL fixture writes 0 to x5 at cycle 43. Select **status → Sources** to find the associated RTL excerpt. This is a clue to investigate, with no causal claim about the overlap.

Choose **RSI** and **Explore candidates**. Timer blocks the first page. The best candidate places Status at `0x40003000`. The star marks the best legal improvement. Later clear pages are farther away. Check that switching back to the parent shows matching events. Tab and Shift+Tab move among controls. Arrow keys move between tabs. Enter and Space activate buttons.

## Data agreement v1

The runtime schema in `packages/cloudlands-fe/src/features/riscv/run.ts` and example define the exchange format. Use UTF-8 JSON up to 2 MiB. Always set `synthetic: true` for fabricated inputs. Omitted synthetic markers mean imported, with no trust or execution implied.

- `intent.riscv.v1` carries revision and 1–12 ordered variants with unique run names. Each has config, core count (1–64), build SHA-256, run, seed, tools, devices, one movable name, firmware and source maps. Paths are workspace-relative and reject parent segments. Hashes use 64 lowercase hex digits. Addresses and values are hex strings. Ranges are half-open with a positive byte size, in a single flat physical address space. Supply every occupied and reserved range relevant to the search.
- The firmware contract records ELF SHA-256, ISA, ABI, entry, program and a SHA-256 for shared inputs. Derive the last digest from identical initial state, entry policy, ISA, memory map, seed, privilege settings, external stimuli and comparison policy. Local binary inspection checks ELF magic, class, little-endian RISC-V executable identity, entry and digest up to 32 MiB. It does not execute code or establish segment safety.
- Optional `spike` and `verilator` records each declare tool, build, elf, inputs, complete and up to 8192 normalized events. Use a zero-based hart and contiguous zero-based retirement order from the agreed entry, plus pc, insn, privilege and optional write, trap, memory, cycle and mapping. Each key must be unique. Cycle is only a navigation coordinate. Comparison uses the union of keys in hart/order order. Missing coverage never earns a match. An observed differing pair remains visible in a partial run. Completeness is declared by the producer. There is no cross-hart global timing inference.
- Map each instance ID to zero or more `stage, file, line, text, signal` records. Stage names are Chisel, FIRRTL, CIRCT, RTL, Firmware and Lean. Optional FireSim, Hammer and Lean records use the build digest and fields shown in Evidence. Their values are reported metadata. Inspect report files separately. No claims of FPGA execution, timing closure or proof checking follow from a receipt.
- The passive receipt adapters follow `agentic_chipyard.workflow_run.v1` and `agentic_chipyard.tool_response.v1` from workflow revision `fd7064c6339c18f8ba528248f1368a96d54f4916`, `src/agentic_chipyard/models.py`. They display state and artifact basenames and discard commands. Unknown run-bundle fields are refused. A receipt replaces the active dataset. Export important decisions before clearing or replacing an import.

## Independent review and rollback

The goal is the lowest legal 4 KiB page above the original base. A clean baseline cannot improve. Freeze the run, map, reviewer key, score, eight-step budget and oracle. Try the nearest page first. After a conflict, probe the middle of the remaining range. Each success narrows the search toward the original address. Recheck every remaining offset because occupied intervals can be discontinuous. Rejected overlaps, overflow and misalignment cannot win. Retain the nearest clear trial and compare all remaining pages. A cancelled sweep cannot be approved. Replay recomputes the proposal and digest before checking the signature. This bounds one address-search loop. It makes no changes to Scala, firmware, a running machine or repository files.

1. An independent reviewer supplies their trusted Ed25519 public key in Base64 DER SPKI format. They retain the PEM private key outside the workspace. The requester authenticates the key out of band and pastes only the public key **before** searching. Without a pinned key only exploration and export are available.
2. Copy the agent handoff JSON to `packet.json` outside version control. Review its content before sharing. It can include firmware metadata and source excerpts. The reviewer checks the referenced build, original map completeness, affected firmware and input digest against the approved source. The helper only validates the proposed map. The independent person and their key ownership are an organizational trust boundary.
3. On the reviewer's machine run `node docs/riscv/review.mjs packet.json`. Inspect the digest, baseline and selected address. The helper replays the search independently. Withhold the signature on any discrepancy. Only after deciding to approve, run `node docs/riscv/review.mjs packet.json --approve DIGEST KEY.pem` with the exact reviewed digest and their own private key path. Give the final Base64 signature to the requester.
4. Verify in the original panel. Apply to draft. Old traces are stale. **Restore parent** returns to the input map. New hardware evidence requires a fresh run and import. The signature covers the proposal snapshot only. Neither the surrounding handoff text nor arbitrary edits receive approval.

## Chipyard import and draft acceptance matrix

Use one native workspace tab and a versioned, data-only run bundle. Keep the selected run visible during replay, source inspection, review and rollback. The first variant is the comparison parent. A frozen run and an editable draft have separate lifetimes. A draft can change a proposed register base or generate a Rocket Scala template. It cannot change recorded evidence.

The ten owners below contributed independent design input, including the architect's integration decision. “Local” describes this branch. Nothing has been released. The last column is pending work and its acceptance test.

| Owner | Local decision and recovery | Acceptance in this revision | Planned integration gate |
|---|---|---|---|
| Chipyard Generator Architect | Bind config, seed, workload, map and sources to a build and run. Preserve the original through edits. | Switch parent → dual → parent. Change a field and see the stale marker. Reject zero or 65 cores. | Elaborate parent, changed and boundary configurations. Compare actual tiles, ports, binders and DTS before boot. |
| Spike | Use standalone architectural events. Compare input, ELF and build fingerprints before showing rows. | Reject an ELF mismatch. Find the second loop visit by hart and order even when events interleave differently. | Normalize real boot-to-entry traces, test ADDIW sign extension, x0 and illegal instruction traps. |
| Chisel | Edit the Rocket core count and copy the resulting Config. Retain an instance and signal at each mapped source location. | Show valid templates for 1, 2 and 64. Expose unresolved mappings. | Check elaborated ready/valid buffer widths. Stall A, replace with B and reset while stalled. |
| CIRCT and FIRRTL | Display every recorded checkpoint, including split mappings. Missing stages stay unknown. | From the example event open Status.scala, Status.fir, Status.mlir and Status.sv line 51. | Check wrapper binding separately from emission. Mask 0101 over 0x11223344 with 0xaabbccdd must yield 0x11bb33dd. |
| Interconnect Diplomacy | Highlight all decoders for a byte address. Use exact unsigned 64-bit intervals. | Identify the UART and Status alias, preserve adjacent devices, reject overflow and misalignment. | Add per-edge access sizes, visibility and masks. Test both ends, adjacent misses and backpressure. |
| RISC-V Software Stack | Attach ELF, ISA, ABI, entry and firmware source to the trace. Check a local executable header and digest. | Reject a changed byte or non-RISC-V machine. Show program and PC when inspecting a divergence. | Check load segments, stack and BSS against RAM. Verify M-mode ECALL cause 11, resume and exit signatures. |
| Verilator | Keep target cycle separate from architectural order. Step or replay the recorded window. | Reach hart 1, order 3, cycle 43. Missing coverage remains incomplete. | Run the real harness, retain logs on cancellation and require completion after PASS. Add bounded waveform capture. |
| FireSim | Keep board, image, expected/observed ABI, milestone and report together. Flag a stale build or driver. | Missing evidence stays empty. ABI mismatch requires review. No allocation path exists. | Validate driver and bridges before allocation. Verify guest boot, checksum, timeout and resource release on an approved host. |
| Hammer | Keep stage, corner, setup and hold separate. Preserve the report path for investigation. | Negative hold must remain visible with positive setup. Never infer signoff. | Require complete SRAM views, constraints, endpoint reports and like-for-like PPA comparisons. |
| Lean Proof and RSI | Show theorem, assumptions, audit and RTL correspondence independently. Restrict local promotion to the address or TinyChip schedule draft. | Require a matching reviewer signature and deterministic replay. Reject changed evidence and restore the parent. | Close the sequential RTL refinement in Lean. A FIFO dropping C during full replacement must fail. No PPA promotion without comparable evidence. |

## Interaction flows

1. Open the command palette in a workspace and choose **RISC-V workbench**. Import a JSON file or open the synthetic example. A rejected import leaves the previous run intact.
2. Compare the single-core parent and dual-core selection. Probe the overlapping address. Inspect the generated Scala and the firmware contract. Reset the draft before a search.
3. Follow **Trace mismatch** to the first differing retirement. Select another hart, step, play or pause. Follow the event mapping to the recorded compiler stages and firmware. Imported relative paths open the current workspace's file at the requested line. The file on disk can differ from the recorded excerpt.
4. Open **Evidence** to check provenance and missing reports. An incompatible build or workload requires a matching import. A receipt alone never populates a trace.
5. Open **RSI** from the failing event. Explore eight higher pages, inspect rejected trials and copy the handoff or save a private note. The recipient reviews a proposed address, checks the actual hardware map and requests a fresh firmware and RTL run. No agent receives a message automatically.
6. For a signed trial, pin an independent reviewer's public key before searching. The reviewer replays the proposal offline and signs its digest. Verify the signature, apply to the draft, inspect the stale marker, then use **Restore parent**. No change is made to the input file.

## System design and delivery order

- **Local integration** uses Intent's command registry, Redux panel navigation, workspace selector, lazy Svelte tab and existing note saga. A named preview mounts the same editor without a daemon. Session data is local to the panel. Switching variants preserves drafts. Clearing, replacing or unmounting the panel discards them.
- **Local verification** decodes bounded JSON and ELF inputs, indexes retirements by hart/order, resolves mapped snippets, and evaluates a deterministic address oracle. The independent reviewer uses sorted inclusive intervals, while the renderer uses pairwise half-open intervals. Only a matching replay and signature enable draft promotion.
- **Chip factory** runs the standalone designs above using workspace scripts. Its attempt directories survive panel closure. Cancellation and artifact inspection use the existing daemon.
- **Chipyard integration** still needs a generator exporter for resolved Config values, compiler mappings, firmware and board-specific bindings. External allocation and automatic source promotion remain outside this build.

## Reproduce the checks

From the pinned frontend directory, with pnpm 10.30.3 and the frozen lockfile installed, run the following.

```sh
pnpm exec vitest run src/features/riscv src/features/layout/tab-types/registry.test.ts src/store/renderer/slices/panel-layout/panel-tab-identity.test.ts
pnpm exec eslint src/features/riscv src/features/layout/tab-types/RiscvTabType.svelte --max-warnings=0
pnpm run lint:i18n-completeness
pnpm run lint:i18n-strings
pnpm run lint:design-cheatsheet
pnpm run check
```

From the monorepo root use `make sandbox-shot PREVIEW=riscv STATE=failure WIDTH=1080 THEME=dark`. Repeat at width 390 with the light theme. Check the palette separately in a desktop build before distributing. The last known clean baseline is monorepo `1f939003`, frontend `013614d2`, daemon `48b26349`. Preserve local work before checking out those revisions. No daemon migration is involved.

