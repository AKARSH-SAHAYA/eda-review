---
name: eda-review
description: Review and simulate electronics designs - KiCad projects or any schematic PDF / BOM / netlist / PCB files, including boards without a microcontroller (RF, transistor, MOSFET, analog) simulated in a virtual lab GUI by a 3-agent panel. Extracts the BOM, downloads and verifies each part's datasheet by part number, runs ERC/DRC plus engineering rule checks, cross-checks the design against datasheets, simulates circuits (ngspice) and PCB current/thermal limits, and runs uploaded firmware (ELF/HEX/BIN) on a simulated board in Renode (Proteus-style). Every problem is pointed at on the schematic/PCB (marked KiCad copy + HTML report with zoomed views). Use when the user asks to review, verify, check, audit or simulate a PCB/schematic/KiCad project, fetch datasheets for a BOM, or test/simulate firmware (.elf/.hex/.bin) on their board.
---

# EDA review & simulation

Use the **eda-review MCP tools** (this plugin's connector). All outputs go to `<design_dir>/eda_review/`.
**Never modify the user's original design files** — markers go into `eda_review/marked/`, a copy.

## Start: get the design — `intake_design`
Ask for whatever the user has: KiCad project folder, schematic PDF, PCB file, BOM (csv/xlsx), netlist (KiCad, Altium/Protel).
`intake_design(paths)` classifies them, merges BOM part numbers into the netlist, reports BOM/schematic/PDF mismatches
(these become `bom_mismatch` issues in run_checks), detects the MCU and returns `design_dir` — pass it as `project` to
every other tool. Without a KiCad schematic, ERC and markers are skipped but rule checks run on the imported netlist.
Schematic PDF only: read the pages with `view_schematic_page` and confirm values/connections yourself; record findings
with `add_issue`. Native Altium/Eagle/EasyEDA files: suggest exporting a netlist + BOM (or KiCad → File → Import) for full checks.
Then continue with steps 0–7; at step 7 **ask the user for their firmware file** (`find_firmware` suggests candidates).

## 0. Environment
Call `doctor` once per session. A missing tool only disables its step; give the user the install hint it prints.
Renode can be installed with `install_renode` (ask first). `renode_selftest` must print `I2C 0x46 reg 0x01 = 0x50`.

## 1. BOM — `extract_bom`
Show the user a compact BOM table (refs, qty, value, MPN, datasheet found?).

## 2. Datasheets — `fetch_datasheets`
Sources: symbol URL → JLCPCB/LCSC catalogue (exact part-number match only) → manufacturer URL patterns.
Each PDF is verified to mention the part number; wrong/clone datasheets are discarded.
For `needs_web_search` parts: WebSearch the manufacturer's PDF, then `fetch_datasheets(project, urls={"U5": "https://…pdf"})`.
`no_part_number` parts → recommend adding an MPN field.

## 3. Automated checks — `run_checks`
ERC; DRC with schematic parity and unconnected items; rules — IC supply/VCAP pins without a capacitor to GND, fewer bypass caps than supply pins on a rail, I2C/open-drain
nets without pull-up, crystal load caps and MCU connection, missing footprints, symbol-vs-value mismatch (pinout risk),
single-pin nets; PCB — each bypass cap matched to one supply pad and flagged if > 6 mm away, power tracks < 0.3 mm, crystal traces > 15 mm, missing outline.
`env` items (library tables not configured on this machine) are environment noise, not design errors.

## 4. Datasheet cross-check (your own review — the valuable part)
For each IC/connector with a verified datasheet use `datasheet_search` (e.g. `Pin (Configuration|Functions)|Absolute Maximum|
Typical Application|Layout|slave address|I2C address`) and `datasheet_read`, and compare with `get_netlist(project, refs=[...])`:
- symbol pin numbers/names vs the datasheet package (critical when `symbol_mismatch` fired);
- supply voltage per supply pin within the recommended range; logic levels compatible between connected parts;
- required external parts present with sensible values (bypass caps, pull-ups, Rref, load caps, termination, VCAP, BOOT/RESET);
- strap pins (address/mode) and resulting I2C addresses — flag duplicates on one bus;
- package/footprint matches the part; thermal pads handled as the datasheet says.
Record each real finding with `add_issue` (ref + pin for schematic, `on_pcb=true` for the pad).
**Quote the datasheet sentence/table and section in the message** — never state a datasheet requirement from memory;
if the text does not say it, don't claim it.

## 4b. Immediate datasheet check + cross-examination (do this for every conclusion)
- `run_checks` and `add_issue` automatically attach `datasheet_evidence` (quotes + line numbers from the involved parts'
  datasheets). Read it before concluding anything; `investigate_issue` re-runs it (e.g. after fetching more datasheets).
- Before reporting, cross-examine the errors/warnings: `verification_brief` → for each claim launch its panel (4-5 verifiers)
  **in parallel** as subagents `eda-review:<role>` with the claim block as prompt (or `cross_examine` when subagents are not
  available) → `record_verdict` for each answer.
- For every challenge/reject you MUST justify yourself with evidence via `record_justification` (quote datasheet/netlist/
  measurement), or concede if they are right. Then send your answer to that verifier for round 2 and record its final verdict.
- `finalize_verification`. Report verified issues as findings, disputed ones as "needs human check" with the open question,
  withdrawn ones only in a short list. Never upgrade a claim's certainty beyond what the panel confirmed.

## 5. Point at the errors — `mark_issues`
Produces `eda_review/marked/<name>.kicad_pro` (coloured numbered circles + labels on the schematic, PCB layer `Cmts.User`)
and `eda_review/report.html` (each issue with message, fix and a zoomed image of the exact spot). Give both paths and
summarise the top errors in chat (id, what, where, fix).

## 6. Simulation
**Circuit** — `spice_simulate` with a small test bench you write from schematic values and datasheet parameters
(behavioural sources are fine for ICs without SPICE models — state the simplification; add `.meas` lines for the numbers you
want). Cite the datasheet tables used in the bench comments. Whole-schematic simulation (`project` + `analysis`) only works when
every part has a Sim model; on errors the tool shows the offending netlist line.
**PCB** — `pcb_calc(mode="board", project=…)` for power-net current limits; `width|current|via|ldo` for specific questions.
Turn violations into issues with `add_issue(on_pcb=true)`.

## 7. Firmware simulation (Renode, Proteus-style)
Ask the user for the firmware (.elf preferred; .hex; .bin is loaded at 0x08000000). None yet → offer to write a small
bare-metal test firmware for the board's sensors (pins/addresses from the netlist + datasheets).
1. `renode_config(project)` drafts `eda_review/sim.json`: MCU platform + every I2C device on the schematic. Devices Renode
   models natively become `builtin_devices`; the rest use the generic register-map model. **Fill in from the datasheets**:
   7-bit address (with strap pins from the schematic) and the registers the firmware checks (CHIP_ID/WHO_AM_I, status, a plausible
   measurement) as `"registers": {"0x01": "0x50"}`; set `"uarts"` to the UARTs the firmware prints on.
   16-bit register sensors (TI TMP1xx, many ADCs): `"register_width": 2, "auto_increment": false`. To make readings move
   like a real sensor add `"sequences": {"<reg>": ["hex", ...]}` (value advances on every read; multi-byte values LSB in the
   lowest register) and optional `"macros"` (e.g. "heat") the user can run live. Compute raw values from the datasheet formulas.
2. `renode_simulate(firmware, mcu, config=<project>/eda_review/sim.json, seconds=2)` (headless, to check the output yourself),
   then **show it to the user** with `gui=True`: Renode window + live UART terminal (Proteus-style virtual terminal).
   Tell them how to drive it: monitor commands `runMacro $heat`, `sysbus.i2c1.<dev> SetRegister <reg> <val>`, `pause`/`start`. → UART output, Renode errors, accesses to
   unimplemented peripherals. Supported MCUs = Renode platforms (STM32F0/F4/F7/G0/H7/L0/L4/L5/U5/WBA, nRF52, SAM, RP2040, RISC-V …).
3. Explain like a debugger session: what the firmware printed, where it stopped/hung, which peripheral accesses were unhandled
   (missing model ≠ firmware bug — say which), and mismatches with the schematic (wrong I2C bus/address vs strap pins, UART not
   routed to the header, …).

## 8. Boards WITHOUT a microcontroller — analog / RF virtual lab
Oscillators, amplifiers, PAs, mixers, detectors, switchers, LED drivers… Detect it in intake (no MCU) and do this instead of step 7.
1. Datasheets first (step 2) — the panel cites them for every rating and expectation.
2. **3-agent panel** — builder writes `eda_review/sim/bench.json` from netlist + BOM + datasheets; verifier independently
   checks bench, models, pinout, abs-max limits and expectations and judges the results; challenger cross-examines both,
   who must answer each challenge with evidence or concede.
   - Claude Code: run it as subagents — `sim_panel_brief(project, role)` → launch `eda-review:sim-builder` with that text →
     `sim_panel_record` its JSON; same for `sim-verifier` then `sim-challenger`; give each challenged agent the challenges
     (round 2, answers shape) and the challenger the answers (round 2 rulings) → `sim_panel_status`.
   - Or headless in one call: `sim_panel_run(project)` (claude -p sessions; `EDA_REVIEW_PANEL_MODEL` picks the model).
3. **Disputes go to the user.** For every `ask_user` item show both positions in 2-3 lines and ask with AskUserQuestion
   (Claude Desktop: ask in chat). Record with `sim_panel_decide(project, item, answer)`. Never settle a dispute yourself.
4. `analog_lab(project)` opens the **virtual lab** in the browser: triggered oscilloscope, spectrum analyser (dBm peaks),
   Bode plot, schematic, sliders (supply, drive, tuning, load) that re-simulate, probes on any net, operating point with
   transistor regions, datasheet stress bars (WARN > 80 %, FAIL > 100 % of abs-max; currents are RMS/average vs the
   continuous rating, peaks vs the pulsed one). `static=True` writes a self-contained HTML snapshot (Desktop/no browser).
5. Report: design findings (with evidence), expectation PASS/FAIL, stress, what was decided by the user, model fidelity
   (vendor / derived / substitute models — say which parts are approximated).
Bench tips: oscillators need supply `rise: 0` + a small `kicks` pulse (crystals: `parts.Yx.kick`, trap integration is used
automatically); give inductors `f0` + `inductor_q`; derive expectations from the notes/datasheets BEFORE simulating.

## Reporting
Lead with errors that block manufacturing → warnings → simulation results → datasheets still missing. Cite issue ids. Be explicit
about what was **not** verified (no SPICE model, missing datasheet, peripheral not modelled in Renode).
