---
description: Review a board end-to-end - design files (KiCad, schematic PDF, BOM, netlist, PCB) -> datasheets -> checks -> firmware simulation or analog/RF virtual lab
argument-hint: "[design files or folder] [firmware .elf/.hex/.bin]"
---
Run the eda-review flow on the user's board. Arguments given: $ARGUMENTS

1. If no design files were given, ask the user for them: a KiCad project folder, or any mix of schematic PDF, PCB file,
   BOM (csv/xlsx) and netlist. Then call `intake_design` with all paths and tell the user in 3-5 lines what was found
   (parts, nets, MCU, BOM/schematic mismatches, which checks are possible).
2. `fetch_datasheets` for all parts; web-search the manufacturer PDF for anything `needs_web_search` and pass it via `urls`.
3. `run_checks`, then investigate errors/warnings against the datasheets (`datasheet_search`), add real findings with
   `add_issue`, run `cross_examine` + `finalize_verification`, then `mark_issues` and give the user the report path.
4. If there is a microcontroller: ask the user for the firmware file (suggest candidates from `find_firmware`; .elf
   preferred). If they have none, offer to write a small test firmware for the board's sensors/peripherals.
   `renode_config` -> fill sim.json from the datasheets -> `renode_simulate` headless to verify it boots ->
   `renode_simulate(gui=True)` so the user sees it run, and explain how to interact (macros, SetRegister, pause/start).
5. No microcontroller (RF / transistor / MOSFET / analog board): run the 3-agent simulation panel (skill section 8),
   ASK the user about every disputed item (AskUserQuestion), record with `sim_panel_decide`, then open `analog_lab` so the
   user sees the virtual oscilloscope / spectrum analyser, and summarise the findings.
Use the eda-review skill for the detailed rules. Never modify the user's original design files.
