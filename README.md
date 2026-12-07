# EDA Review — KiCad design review & simulation for Claude

A Claude **skill + MCP connector** that reviews and simulates electronics designs:

| | |
|---|---|
| **BOM** | Grouped BOM from the KiCad schematic (MPN, footprint, datasheet links) |
| **Datasheets** | Downloads each part's datasheet by part number (symbol URL → JLCPCB/LCSC catalogue → manufacturer sites, no API keys) and **verifies the PDF mentions the part number**; Claude web-searches the rest |
| **Checks** | KiCad ERC + DRC (with schematic parity) + engineering rules: missing decoupling, I2C/open-drain pull-ups, crystal load caps, symbol/part mismatch, single-pin nets, decoupling distance, power-track width, crystal trace length |
| **Datasheet cross-check** | Claude compares pinouts, voltages, required parts, I2C addresses against the datasheet text — quoting it |
| **Datasheet check on every problem** | As soon as a check or Claude finds a problem, the datasheets of the parts involved are fetched (via the BOM) and the relevant passages (with line numbers) are attached to the issue |
| **Cross-examination panel** | Each conclusion is checked by 4–5 independent verifier agents (datasheet auditor, netlist tracer, electrical analyst, PCB inspector, devil's advocate). Every challenge must be answered with evidence; the result is *verified*, *disputed* (needs a human) or *withdrawn*, and the full debate is in the report |
| **Points at errors** | Marked copy of the KiCad project (numbered circles on schematic + PCB `Cmts.User`) and an HTML report with a zoomed view of every issue |
| **Circuit simulation** | ngspice test benches → `.meas` results, CSV, SVG plots |
| **PCB calcs** | IPC-2221 track/via current, power-net audit, LDO dissipation |
| **Firmware simulation** | Runs your `.elf/.hex/.bin` on the board's MCU in [Renode](https://renode.io) (Proteus-style): UART output, errors, unhandled peripherals. I2C parts without a Renode model use a generic register-map model filled from their datasheet |

Your design files are never modified.

## Requirements (on your computer)

| Tool | Needed for | Install |
|---|---|---|
| [uv](https://docs.astral.sh/uv/) | running the connector | `curl -LsSf https://astral.sh/uv/install.sh \| sh` |
| KiCad 8/9 (`kicad-cli`) | everything | [kicad.org/download](https://www.kicad.org/download/) — Ubuntu: `sudo add-apt-repository ppa:kicad/kicad-9.0-releases && sudo apt install kicad` |
| KiCad Python (`pcbnew`) | PCB rule checks, PCB markers | included with apt/Windows/macOS KiCad (not the Snap/Flatpak) |
| pdftotext | datasheet text | `sudo apt install poppler-utils` / `brew install poppler` |
| ngspice | circuit simulation | `sudo apt install ngspice` / `brew install ngspice` |
| Renode | firmware simulation | Linux: ask Claude to run `install_renode` (no sudo); macOS/Windows: [installer](https://github.com/renode/renode/releases) |

Ask Claude to run **`doctor`** to see what is available.

## Install

### Claude Code (terminal or Desktop app's Code tab) — plugin
```bash
claude plugin marketplace add AKARSH-SAHAYA/eda-review
claude plugin install eda-review@eda-review
```
Then: *"review ~/projects/my_board"*, *"fetch the datasheets for my BOM"*, *"simulate firmware build/app.elf on my board"*,
or `/eda-review:eda-review`.

### Claude Desktop / any MCP client — connector only
Add to `claude_desktop_config.json` (Settings → Developer → Edit Config) or your client's MCP config:
```json
{
  "mcpServers": {
    "eda-review": {
      "command": "uvx",
      "args": ["--from", "git+https://github.com/AKARSH-SAHAYA/eda-review", "eda-review-mcp"]
    }
  }
}
```
Claude Code without the plugin:
`claude mcp add eda-review --scope user -- uvx --from git+https://github.com/AKARSH-SAHAYA/eda-review eda-review-mcp`

## Tools (connector)
`doctor`, `install_renode`, `extract_bom`, `fetch_datasheets`, `list_datasheets`, `datasheet_search`, `datasheet_read`,
`get_netlist`, `run_checks`, `add_issue`, `investigate_issue`, `verification_brief`, `record_verdict`, `record_justification`,
`cross_examine`, `finalize_verification`, `mark_issues`, `spice_simulate`, `pcb_calc`, `renode_config`, `renode_simulate`,
`renode_selftest`. The same scripts run standalone: `python3 src/eda_review/<script>.py --help`.

## Cross-examination
In Claude Code the verifiers run as parallel subagents (`eda-review:datasheet-auditor`, `…:netlist-tracer`, `…:electrical-analyst`,
`…:pcb-inspector`, `…:devils-advocate`). Elsewhere `cross_examine` starts them as headless `claude -p` sessions (needs the Claude
Code CLI; each claim costs ~4–5 short sessions of your Claude usage — by default only errors and warnings, max 10 claims).
Set `EDA_REVIEW_VERIFIER_MODEL` to choose the verifier model. Rules: *verified* = all but one confirm and none reject;
*withdrawn* = reviewer conceded or half the panel rejects; otherwise *disputed*.

## Output
Everything goes to `<project>/eda_review/`: `bom.json`, `datasheets/`, `issues.json`, `verification.json`, `report.html`, `marked/` (KiCad copy with markers), `spice/`, `sim/`.

## Notes & limits
- Native format is KiCad. Altium/Eagle/EasyEDA/CADSTAR designs: import into KiCad first (File → Import Non-KiCad Project).
- "PCB simulation" = IPC-2221 current/thermal calculations, not field-solver SI/PI.
- Firmware simulation shows UART/log/register behaviour, not an animated schematic. Simulated sensors return the register values taken from their datasheets.
- KiCad Snap: `kicad-cli` has a private `/tmp`; the tools use `~/snap/kicad/common/` automatically.
- KiCad 9.0.x writes ERC positions ÷100 in JSON; the checker corrects this.

## License
MIT © Akarsh Sahaya
