"""MCP server ("connector") exposing eda-review to any MCP client (Claude Code, Claude Desktop, ...).
Each tool runs one of the bundled scripts and returns its output, so the CLI scripts and the connector behave identically."""
import json, re, subprocess, sys
from pathlib import Path
try:  # mcp >= 2
    from mcp.server.mcpserver import MCPServer as FastMCP
except ImportError:  # mcp 1.x
    from mcp.server.fastmcp import FastMCP

HERE = Path(__file__).resolve().parent
mcp = FastMCP("eda-review", instructions=(
    "Electronics design review for KiCad projects. Typical flow: doctor -> extract_bom -> fetch_datasheets "
    "(web-search any 'needs_web_search' parts, then fetch_datasheets with urls) -> run_checks -> read datasheets with "
    "datasheet_search and record real findings with add_issue (quote the datasheet) -> mark_issues (marked KiCad copy + "
    "HTML report) -> spice_simulate / pcb_calc / renode_config + renode_simulate. Never edit the user's original design files."))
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
    args = [_review_dir(project) / "bom.json"] + [a for r, u in (urls or {}).items() for a in ("--url", f"{r}={u}")]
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
    nl = edaenv.load_netlist(edaenv.find_project(project)["sch"])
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

def main():
    mcp.run()

if __name__ == "__main__":
    main()
