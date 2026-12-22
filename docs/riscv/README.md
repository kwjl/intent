# RISC-V workbench

A local desktop renderer feature for inspecting Chipyard design evidence. It runs in any active workspace in this checkout. The installed app, daemon, tracked submodule URLs and base pins are unchanged. No release contains this work.

## Open it

In a desktop build from the modified frontend, use **Cmd+Shift+P** on macOS or **Ctrl+Shift+P** elsewhere. Search for **RISC-V workbench**. The panel starts empty. The palette command is scoped to the active workspace. A source link opens a relative file at its recorded line. A handoff writes a private note only when requested. Copy the packet to share it with an agent after inspection.

For an isolated preview, use the saved **RISC-V local preview** service or run the following from the monorepo root. Use the reported port and append `/sandbox/riscv?state=failure&width=1080&fit=component` to the daemon.localhost origin. Other named states are `empty`, `parent` and `cycles`. The preview supports imports, local checks, replay, copy and review. The workspace file and note actions require the desktop tab.

```sh
make sandbox-status
# When this worktree's UI mode is free, with Corepack on PATH
make dev-sandbox-ui
```

The template follows the configuration declarations in Chipyard revision `46d3f3917d30cbe87efc80e2089af16cc7c70f0c`, in `generators/chipyard/src/main/scala/config/RocketConfigs.scala` and `variables.mk`. The project and generator package are `chipyard`, with top `ChipTop`, model `chipyard.harness.TestHarness` and Verilator entry point `sims/verilator/Makefile`. The generated Scala places `WithNHugeCores(n)` before `AbstractConfig` in Config lookup order. The template's declared count is the only generator knob here. Actual resolved harts, bus widths, device attachment, clocks, resets and bindings require elaboration. The MMIO proposal is separate from this template. The demonstration devices and source locations are synthetic.

## Run the Lean and Sail cycle experiment

Choose **Lean 4 · Sail · RSI** in the workbench header or open the named preview with `?state=cycles&fit=component`. The [recorded run](../../packages/cloudlands-fe/src/features/riscv/cycles.json) comes from the standalone [TinyChip generator](../../scripts/riscv/Tiny.scala). The Rocket example has separate, synthetic data. Expand the rejected candidate for its first mismatch. Expand a theorem for its statement and audited axioms. In a workspace containing these sources, **Open in workspace** jumps to the recorded Lean line.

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

The [example bundle](../../packages/cloudlands-fe/src/features/riscv/example.json) contains illustrative input IDs, excerpts and normalized events. No simulator produced it. Choose **DualRocketConfig**. Both UART and Status cover `0x40001000`. Click **Trace mismatch**. Hart 1 revisits PC `0x80000004` at retirement 3. Spike writes 1 and the RTL fixture writes 0 to x5 at cycle 43. Select **status → Sources** to find the associated RTL excerpt. This is a clue to investigate, with no causal claim about the overlap.

Choose **RSI** and **Explore candidates**. Timer blocks the first page. The best candidate places Status at `0x40003000`. The star marks the best legal improvement. Later clear pages are farther away. Check that switching back to the parent shows matching events. Tab and Shift+Tab move among controls. Arrow keys move between tabs. Enter and Space activate buttons.

## Data agreement v1

The [runtime schema](../../packages/cloudlands-fe/src/features/riscv/run.ts) and example define the exchange format. Use UTF-8 JSON up to 2 MiB. Always set `synthetic: true` for fabricated inputs. Omitted synthetic markers mean imported, with no trust or execution implied.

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

## Decision and acceptance matrix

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
- **Next** add a trusted local exporter in the generator environment. Resolve the Config stack from elaboration, attach compiler mappings and derive the firmware contract. Freeze those artifacts before backend runs.
- **Then** add explicitly authorized runners, cancellation, artifact retention and hardware workload gates. Integrate physical, FPGA and proof evidence only after the software and RTL evidence links are reproducible. External allocation, licensed tooling and automatic source promotion remain outside this build.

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

