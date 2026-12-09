"""MCP server ("connector") exposing eda-review to any MCP client (Claude Code, Claude Desktop, ...).
Each tool runs one of the bundled scripts and returns its output, so the CLI scripts and the connector behave identically."""
import json, re, subprocess, sys
from pathlib import Path
try:  # mcp >= 2
    from mcp.server.mcpserver import MCPServer as FastMCP
except ImportError:  # mcp 1.x
    from mcp.server.fastmcp import FastMCP

HERE = Path(__file__).resolve().parent
FLOW = """eda-review: electronics design review + simulation. Works for KiCad projects AND for designs from other tools
(schematic PDF, BOM csv/xlsx, netlist KiCad/Altium/Protel, PCB).
WHEN THE USER WANTS A BOARD REVIEWED/SIMULATED, follow this flow:
1. Ask for the design files if not given (any of: KiCad project folder, schematic PDF, PCB file, BOM, netlist) ->
   intake_design(paths). It reports what each file is, BOM/schematic mismatches and which checks are possible.
   Schematic PDF only: look at the pages with view_schematic_page and confirm values/connections visually.
2. fetch_datasheets(design_dir) for every part; for 'needs_web_search' parts find the manufacturer PDF on the web and call
   fetch_datasheets again with urls={"U5": "https://...pdf"}.
3. run_checks(design_dir) -> read the datasheets (datasheet_search) for every error/warning and for each IC's key pins;
   record real findings with add_issue (quote the datasheet) -> cross_examine/finalize_verification -> mark_issues.
4. If the board has a microcontroller: ASK THE USER FOR THE FIRMWARE FILE (.elf preferred, .hex or .bin) - find_firmware
   lists candidates in the design folder. Then renode_config -> fill sim.json from the datasheets (I2C addresses from the
   strap pins, ID/data registers, realistic sensor sequences) -> renode_simulate headless to check it boots ->
   renode_simulate(gui=True) so the user SEES the board running (live UART terminal).
   No firmware yet? Offer to write a small test firmware for the board's sensors.
5. Analog parts (regulators, filters, op-amps): spice_simulate. Trace/via/LDO maths: pcb_calc.
6. Boards WITHOUT a microcontroller (transistor/MOSFET/RF/analog: oscillators, amplifiers, PAs, mixers, switchers):
   analog_describe -> build eda_review/sim/bench.json from the datasheets + BOM (or let the 3-agent panel do it:
   sim_panel_run = builder writes the bench, verifier checks it and the results, challenger cross-examines both) ->
   analog_simulate -> analog_lab opens the virtual lab GUI (oscilloscope, spectrum analyser, Bode, sliders, datasheet stress
   bars). EVERY ask_user item from the panel is a dispute the agents could not settle: show the user both positions and ASK
   (AskUserQuestion in Claude Code, a plain question in Claude Desktop), then sim_panel_decide.
Never edit the user's original design files. Run doctor first on a new machine (install_renode if needed)."""
mcp = FastMCP("eda-review", instructions=FLOW)
MAX = 60000

def _run(script, *args, timeout=1800):
    p = subprocess.run([sys.executable, str(HERE / script), *[str(a) for a in args]], capture_output=True, text=True, timeout=timeout)
    out = (p.stdout or "") + (("\n[stderr]\n" + p.stderr[-4000:]) if p.returncode and p.stderr else "")
    out = "\n".join(l for l in out.splitlines() if "GetWidth called without a layer" not in l)
    return out[-MAX:] if len(out) > MAX else out

def _review_dir(project):
    import edaenv  # noqa
    return edaenv.find_project(project)["dir"] / "eda_review"

sys.path.insert(0, str(HERE))

@mcp.tool()
def doctor() -> str:
    """Check which capabilities are installed (kicad-cli, KiCad Python, pdftotext, ngspice, Renode) and how to install missing ones."""
    return _run("doctor.py")

@mcp.tool()
def install_renode() -> str:
    """Install the Renode firmware simulator (Linux: portable release into ~/.local/opt, no sudo). Ask the user before calling."""
    return _run("setup_renode.py", timeout=900)

@mcp.tool()
def extract_bom(project: str) -> str:
    """Extract a grouped BOM (refs, qty, value, footprint, MPN, datasheet URL) from a KiCad project folder or .kicad_pro/.kicad_sch.
    Writes <project>/eda_review/bom.json."""
    return _run("kicad_bom.py", project)

@mcp.tool()
def fetch_datasheets(project: str, urls: dict[str, str] | None = None, refresh: bool = False) -> str:
    """Download and verify datasheets for the BOM (run extract_bom first). Sources: symbol URL, JLCPCB/LCSC catalogue (exact
    part-number match), manufacturer URL patterns. Every PDF must mention the part number. For parts reported as
    needs_web_search, find the manufacturer PDF and pass urls={"U5": "https://...pdf"}."""
    bom = _review_dir(project) / "bom.json"
    if not bom.exists(): _run("kicad_bom.py", project)
    args = [bom] + [a for r, u in (urls or {}).items() for a in ("--url", f"{r}={u}")]
    if refresh: args.append("--refresh")
    return _run("fetch_datasheets.py", *args)

@mcp.tool()
def list_datasheets(project: str) -> str:
    """List downloaded datasheets with status, source URL and text file path."""
    p = _review_dir(project) / "datasheets" / "index.json"
    return p.read_text() if p.exists() else "No datasheets yet: run extract_bom then fetch_datasheets."

@mcp.tool()
def datasheet_search(project: str, part: str, query: str, context: int = 4, max_hits: int = 12) -> str:
    """Search a downloaded datasheet's text (regex, case-insensitive) e.g. query='Pin Functions|Absolute Maximum|slave address'.
    part = reference (U4) or part number. Returns matching lines with context and line numbers. Quote these in findings."""
    idx = json.loads((_review_dir(project) / "datasheets" / "index.json").read_text())
    e = next((v for k, v in idx.items() if part in k.split(",") or v.get("key", "").upper() == part.upper()), None)
    if not e or e.get("status") != "ok": return f"No verified datasheet for {part}."
    lines = Path(e["text"]).read_text(errors="ignore").splitlines(); rx = re.compile(query, re.I); out = []; hits = 0
    for i, l in enumerate(lines):
        if rx.search(l):
            hits += 1; lo, hi = max(0, i - context), min(len(lines), i + context + 1)
            out.append(f"--- line {i+1} ---\n" + "\n".join(f"{j+1}: {lines[j]}" for j in range(lo, hi)))
            if hits >= max_hits: break
    return (f"{e['key']} ({e['url']})\n" + "\n".join(out)) if out else f"No match for /{query}/ in {e['key']}."

@mcp.tool()
def datasheet_read(project: str, part: str, start_line: int = 1, num_lines: int = 120) -> str:
    """Read a range of lines from a downloaded datasheet's text (use after datasheet_search)."""
    idx = json.loads((_review_dir(project) / "datasheets" / "index.json").read_text())
    e = next((v for k, v in idx.items() if part in k.split(",") or v.get("key", "").upper() == part.upper()), None)
    if not e or e.get("status") != "ok": return f"No verified datasheet for {part}."
    lines = Path(e["text"]).read_text(errors="ignore").splitlines()
    return "\n".join(f"{j+1}: {lines[j]}" for j in range(start_line - 1, min(len(lines), start_line - 1 + num_lines)))

@mcp.tool()
def get_netlist(project: str, refs: list[str] | None = None) -> str:
    """Components (value, footprint, lib symbol, fields) and nets with pin names/types from the schematic.
    Optionally only nets touching the given refs."""
    import edaenv
    nl = edaenv.netlist(edaenv.find_project(project))
    comps = {k: {kk: v[kk] for kk in ("value", "footprint", "lib_id", "datasheet", "fields")} for k, v in nl["components"].items()
             if not k.startswith("#") and (not refs or k in refs)}
    nets = [n for n in nl["nets"] if not refs or any(nd["ref"] in refs for nd in n["nodes"])]
    lines = ["COMPONENTS"] + [f"{k}: {v['value']} | {v['lib_id']} | {v['footprint']}" for k, v in sorted(comps.items())]
    lines.append("NETS (ref.pin(name/type))")
    for n in nets:
        lines.append(n["name"] + ": " + " ".join(f"{d['ref']}.{d['pin']}({d.get('pinfunction') or ''}/{d.get('pintype') or ''})" for d in n["nodes"]))
    return "\n".join(lines)[:MAX]

@mcp.tool()
def run_checks(project: str, include_pcb: bool = True) -> str:
    """Run ERC, DRC (+schematic parity) and engineering rule checks. Writes <project>/eda_review/issues.json with ids and mm locations."""
    return _run("kicad_checks.py", project, *([] if include_pcb else ["--no-pcb"]))

@mcp.tool()
def add_issue(project: str, severity: str, message: str, category: str = "review", ref: str | None = None, pin: str | None = None,
              on_pcb: bool = False, x: float | None = None, y: float | None = None, fix: str | None = None) -> str:
    """Record your own finding at an exact location: ref (+pin) on the schematic, or on the PCB pad with on_pcb=True, or explicit x/y mm.
    severity: error|warning|info. Quote the datasheet for datasheet-based findings."""
    args = [project, "--severity", severity, "--category", category, "--message", message]
    if ref: args += ["--ref", ref]
    if pin: args += ["--pin", pin]
    if on_pcb: args += ["--pcb"]
    if x is not None and y is not None: args += ["--at", x, y, "--where", "pcb" if on_pcb else "schematic"]
    if fix: args += ["--fix", fix]
    return _run("add_issue.py", *args)

@mcp.tool()
def mark_issues(project: str, min_severity: str = "info") -> str:
    """Point at every issue: writes a marked KiCad copy (<project>/eda_review/marked, circles+labels on schematic and PCB Cmts.User)
    and an HTML report with zoomed views (<project>/eda_review/report.html). Original files are not modified."""
    return _run("mark_issues.py", project, "--min-severity", min_severity)

@mcp.tool()
def spice_simulate(out_dir: str, netlist: str | None = None, netlist_path: str | None = None, project: str | None = None,
                   analysis: str | None = None, probes: list[str] | None = None) -> str:
    """Run ngspice. Give a SPICE test bench as text (netlist) or file (netlist_path) — include the analysis (.tran/.ac/.dc/.op) and
    optional .meas lines — or project + analysis to simulate KiCad's own SPICE export (needs Sim models on all parts).
    Returns min/max/final per vector and .meas results; writes sim.csv and plot.svg into out_dir."""
    od = Path(out_dir); od.mkdir(parents=True, exist_ok=True); args = ["--out", od]
    if netlist:
        f = od / "bench.cir"; f.write_text(netlist); args += ["--netlist", f]
    elif netlist_path: args += ["--netlist", netlist_path]
    elif project: args += ["--schematic", project]
    if analysis: args += ["--analysis", analysis]
    for p in probes or []: args += ["--probe", p]
    return _run("spice_sim.py", *args)

@mcp.tool()
def pcb_calc(mode: str, project: str | None = None, current: float | None = None, width: float | None = None, drill: float | None = None,
             vin: float | None = None, vout: float | None = None, rja: float | None = None, tamb: float | None = None,
             rise: float = 10, oz: float = 1, internal: bool = False) -> str:
    """IPC-2221 PCB calculators. mode: 'board' (project: per power net narrowest track and its current limit),
    'width' (current -> min width mm), 'current' (width mm -> max A), 'via' (drill mm -> max A), 'ldo' (vin, vout, current, rja, tamb)."""
    a = [mode]
    if mode == "board": a += [project, "--rise", rise]
    elif mode in ("width", "current"):
        a += (["--current", current] if mode == "width" else ["--width", width]) + ["--rise", rise, "--oz", oz] + (["--internal"] if internal else [])
    elif mode == "via": a += ["--drill", drill, "--rise", rise]
    elif mode == "ldo":
        a += ["--vin", vin, "--vout", vout, "--current", current] + (["--rja", rja] if rja else []) + (["--tamb", tamb] if tamb else [])
    return _run("pcb_calc.py", *a)

@mcp.tool()
def renode_config(project: str) -> str:
    """Draft <project>/eda_review/sim.json for firmware simulation: MCU platform and the I2C devices found on the schematic.
    Fill addresses and ID/default registers from the datasheets before renode_simulate."""
    return _run("renode_config.py", project)

@mcp.tool()
def renode_simulate(firmware: str, mcu: str, config: str | None = None, seconds: float = 2.0, out_dir: str | None = None,
                    gui: bool = False) -> str:
    """Run firmware (.elf/.hex/.bin) on a simulated board in Renode. mcu e.g. 'STM32H743VIT6'. config = sim.json path.
    Headless (default): returns UART output, errors and accesses to unimplemented peripherals after `seconds` of emulated time.
    gui=True: shows the simulation to the user - Renode window + a live terminal per UART, running in real time until closed;
    sensor values/sequences and sim.json "macros" can be changed live in the Renode monitor (runMacro $name)."""
    out = out_dir or str(Path(firmware).resolve().parent / "renode_out")
    return _run("renode_sim.py", "--firmware", firmware, "--mcu", mcu, *(["--config", config] if config else []),
                "--seconds", seconds, "--out", out, *(["--gui"] if gui else []), timeout=900)

@mcp.tool()
def renode_selftest() -> str:
    """Verify the Renode toolchain: runs a bundled STM32H743 test firmware that reads an I2C register and prints it on UART."""
    t = HERE / "renode" / "test_fw"
    return _run("renode_sim.py", "--firmware", t / "selftest.elf", "--mcu", "STM32H743", "--config", t / "selftest.json",
                "--seconds", "0.2", "--out", Path.home() / ".cache" / "eda-review" / "selftest", timeout=600)

@mcp.tool()
def investigate_issue(project: str, issue_ids: list[str] | None = None, fetch: bool = True) -> str:
    """Immediately check the datasheets of the parts involved in issues: finds the parts (issue refs + ICs on mentioned nets),
    downloads missing datasheets via the BOM, and attaches the most relevant datasheet passages (with line numbers) to each issue.
    Runs automatically after run_checks and add_issue; call it again after fetching more datasheets. No ids = all errors+warnings."""
    args = [project] + [a for i in (issue_ids or []) for a in ("--issue", i)] + ([] if fetch else ["--no-fetch"])
    return _run("investigate.py", *args)

@mcp.tool()
def verification_brief(project: str, issue_ids: list[str] | None = None, max_claims: int = 10) -> str:
    """Start cross-examination: returns, per conclusion, the claim block and the panel of 4-5 verifiers
    (datasheet-auditor, netlist-tracer, electrical-analyst, pcb-inspector for layout issues, devils-advocate).
    In Claude Code launch each verifier as subagent eda-review:<role> with the claim block; else use cross_examine."""
    return _run("verify.py", "brief", project, "--max", max_claims, *[a for i in (issue_ids or []) for a in ("--issue", i)])

@mcp.tool()
def record_verdict(project: str, issue_id: str, verifier: str, verdict: str, reasoning: str, question: str = "",
                   citations: list[str] | None = None, severity_opinion: str | None = None) -> str:
    """Record a verifier's verdict (confirm|challenge|reject) on a conclusion. Returns the open challenges to answer."""
    a = ["verdict", project, "--issue", issue_id, "--verifier", verifier, "--verdict", verdict, "--reasoning", reasoning, "--question", question]
    a += [x for c in (citations or []) for x in ("--cite", c)] + (["--severity", severity_opinion] if severity_opinion else [])
    return _run("verify.py", *a)

@mcp.tool()
def record_justification(project: str, issue_id: str, verifier: str, response: str, citations: list[str] | None = None,
                         concede: bool = False) -> str:
    """Answer a verifier's challenge with evidence (datasheet quote, netlist line, measurement) - or concede (claim withdrawn).
    Then the verifier re-judges in round 2."""
    a = ["justify", project, "--issue", issue_id, "--verifier", verifier, "--response", response] + [x for c in (citations or []) for x in ("--cite", c)]
    return _run("verify.py", *(a + (["--concede"] if concede else [])))

@mcp.tool()
def cross_examine(project: str, issue_ids: list[str] | None = None, round: int = 1, max_claims: int = 10) -> str:
    """Run the verifier panel headless (claude -p, needs the Claude Code CLI; uses your Claude usage: ~5 sessions per claim).
    round=1: all verifiers judge; then answer challenges with record_justification; round=2: challengers re-judge; then finalize_verification."""
    return _run("verify.py", "run", project, "--round", round, "--max", max_claims, *[a for i in (issue_ids or []) for a in ("--issue", i)], timeout=3600)

@mcp.tool()
def finalize_verification(project: str, issue_ids: list[str] | None = None) -> str:
    """Compute each conclusion's final status: verified (all but one confirm, no reject) | withdrawn (conceded or >= half reject)
    | disputed | incomplete. Written to issues.json (field verification) and eda_review/verification.json."""
    return _run("verify.py", "finalize", project, *[a for i in (issue_ids or []) for a in ("--issue", i)])

@mcp.tool()
def intake_design(paths: list[str], out_dir: str | None = None, name: str | None = None) -> str:
    """START HERE with any design files: KiCad project folder/.kicad_pro, schematic PDF, PCB (.kicad_pcb, Gerbers noted),
    BOM (.csv/.tsv/.xlsx from Altium, KiCad, OrCAD, EasyEDA, JLCPCB...), netlist (KiCad XML/S-expr, Altium/Protel .net).
    Paths may be files or folders. Builds <design_dir>/eda_review/design.json + bom.json, cross-checks BOM vs netlist vs PDF,
    detects the MCU and Renode platform, and returns which checks/simulations are possible and the design_dir to use as
    `project` in all other tools."""
    return _run("intake.py", *paths, *(["--out", out_dir] if out_dir else []), *(["--name", name] if name else []))

@mcp.tool()
def view_schematic_page(pdf: str, page: int = 1, dpi: int = 110):
    """Render one page of a schematic PDF as an image so you can read it (values, connections, notes). Use for PDF-only
    designs and to confirm anything the text extraction can't show. Higher dpi (150-200) for dense sheets."""
    import intake
    png = intake.render_pdf_page(pdf, page, Path(pdf).expanduser().resolve().parent / "eda_review" / "pages", dpi)
    try:
        from mcp.server.mcpserver.utilities.types import Image
    except ImportError:
        from mcp.server.fastmcp import Image
    return Image(path=str(png))

@mcp.tool()
def find_firmware(project: str, extra_dirs: list[str] | None = None) -> str:
    """List firmware images (.elf/.axf/.hex/.bin) in the design folder (and extra_dirs), newest first, so you can propose
    one to the user. Always confirm the file with the user before simulating; .elf is preferred (has symbols)."""
    import time
    base = edaenv_dir(project); dirs = [base] + [Path(d).expanduser() for d in (extra_dirs or [])]
    found = []
    for d in dirs:
        for f in d.rglob("*"):
            if f.suffix.lower() in (".elf", ".axf", ".hex", ".bin") and f.is_file() and "eda_review" not in f.parts \
                    and "renode" not in str(f).lower() and f.stat().st_size > 200:
                found.append((f.stat().st_mtime, f))
    rank = {".elf": 0, ".axf": 0, ".hex": 1, ".bin": 2}
    found.sort(key=lambda tf: (rank[tf[1].suffix.lower()], -tf[0]))
    if not found:
        return ("No firmware found. Ask the user for the path to their .elf/.hex/.bin (build output, e.g. Debug/<name>.elf "
                "in STM32CubeIDE, .pio/build/<env>/firmware.elf in PlatformIO) - or offer to write a test firmware.")
    return json.dumps([{"path": str(f), "size": f.stat().st_size, "modified": time.strftime("%Y-%m-%d %H:%M", time.localtime(t))}
                       for t, f in found[:15]], indent=1)

# ---------------- boards without a microcontroller: analog / RF simulation ----------------
@mcp.tool()
def analog_describe(project: str) -> str:
    """For boards WITHOUT an MCU: parts with pin functions per pad -> net, matched SPICE models with their datasheet ratings,
    nets, schematic notes, and the bench.json format you need to write eda_review/sim/bench.json."""
    return _run("analog_sim.py", project, "--describe")

@mcp.tool()
def analog_simulate(project: str, bench: str | None = None, set_params: dict[str, float] | None = None, as_json: bool = False) -> str:
    """Run the analog/RF bench (ngspice): operating point with transistor regions, transient + spectrum + AC, power,
    expectations PASS/FAIL and every transistor/diode stress vs its datasheet absolute-max (WARN > 80 %, FAIL > 100 %)."""
    args = [project, *(["--bench", bench] if bench else []), *[a for k, v in (set_params or {}).items() for a in ("--set", f"{k}={v}")]]
    return _run("analog_sim.py", *args, *(["--json"] if as_json else []), timeout=900)

@mcp.tool()
def analog_lab(project: str, bench: str | None = None, static: bool = False) -> str:
    """Open the virtual electronics lab for the board in the browser: live oscilloscope (triggered), spectrum analyser, Bode
    plot, schematic, sliders for supply/drive/tuning that re-simulate, probes on any net, datasheet stress bars.
    static=True writes a self-contained HTML snapshot instead (for Claude Desktop / no local browser)."""
    if static:
        out = edaenv_dir(project) / "eda_review" / "sim" / "lab.html"; out.parent.mkdir(parents=True, exist_ok=True)
        return _run("analog_lab.py", project, *(["--bench", bench] if bench else []), "--static", out, timeout=900)
    import analog_lab as al
    return json.dumps(al.launch(project, bench, browser=True))

@mcp.tool()
def sim_panel_run(project: str, rebuild: bool = False) -> str:
    """Three-agent panel for boards without an MCU (headless claude -p; uses your Claude usage, ~5-6 sessions, 5-20 min):
    sim-builder writes bench.json from netlist/BOM/datasheets, sim-verifier checks it and judges the results, sim-challenger
    cross-examines; builder/verifier answer or concede. Returns status, design_findings and ask_user (disputes for the USER)."""
    return _run("sim_panel.py", "run", project, *(["--rebuild"] if rebuild else []), timeout=3600)

@mcp.tool()
def sim_panel_status(project: str) -> str:
    """Panel ledger summary: status (new|ask_user|verified), findings, challenges with outcomes, open ask_user items."""
    return _run("sim_panel.py", "status", project)

@mcp.tool()
def sim_panel_decide(project: str, item: str, answer: str) -> str:
    """Record the USER's decision on a disputed panel item (after you asked them). Re-finalizes the panel."""
    return _run("sim_panel.py", "decide", project, "--item", item, "--answer", answer)

@mcp.tool()
def sim_panel_brief(project: str, role: str) -> str:
    """Full task text for one panel role (sim-builder | sim-verifier | sim-challenger) - for running the panel as your own
    subagents instead of sim_panel_run. Record each subagent's JSON with sim_panel_record."""
    return _run("sim_panel.py", "brief", project, "--role", role)

@mcp.tool()
def sim_panel_record(project: str, role: str, output: dict, round: int = 1) -> str:
    """Record a panel subagent's JSON output (role sim-builder|sim-verifier|sim-challenger, round 1 or 2 - round-2 builder/
    verifier outputs use the answers shape). Then sim_panel_status to finalize."""
    import tempfile
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
        json.dump(output, f)
    return _run("sim_panel.py", "record", project, "--role", role, "--round", round, "--json", f.name)

@mcp.prompt()
def simulate_analog_board(design_dir: str = "") -> str:
    """Simulate a board without a microcontroller (RF / transistor / MOSFET / analog) and open the virtual lab."""
    return (f"Simulate my board with eda-review. Design: {design_files_or(design_dir)}. It has no microcontroller: do steps 1-2 "
            f"(intake, datasheets) then step 6 - run the 3-agent panel, ask me about every dispute, then open the virtual lab "
            f"and summarise the findings.\n{FLOW}")

def edaenv_dir(project):
    import edaenv
    return edaenv.find_project(project)["dir"]

@mcp.prompt()
def review_board(design_files: str = "", firmware: str = "") -> str:
    """Full board review: intake design files -> datasheets -> checks -> verified findings -> firmware simulation."""
    return (f"Review my board with the eda-review tools.\nDesign files: {design_files or '(ask me)'}\n"
            f"Firmware: {firmware or '(ask me when you get to simulation)'}\n\nFollow this flow:\n{FLOW}")

@mcp.prompt()
def simulate_firmware(design_dir: str = "", firmware: str = "") -> str:
    """Run my firmware on a simulated copy of my board and show it live."""
    return (f"Simulate my firmware on my board with eda-review. Design: {design_files_or(design_dir)}. Firmware: "
            f"{firmware or '(ask me; use find_firmware to suggest candidates)'}. Do step 4 of this flow, then show it with "
            f"renode_simulate(gui=True) and tell me how to interact:\n{FLOW}")

def design_files_or(x):
    return x or "(ask me for the design folder/files, then intake_design)"

def main():
    mcp.run()

if __name__ == "__main__":
    main()
