#!/usr/bin/env python3
"""Circuit simulation with ngspice (batch).  Two ways in:
  spice_sim.py --netlist circuit.cir [--out dir]            # Claude-written test bench (recommended for sub-circuits)
  spice_sim.py --schematic <project> --analysis ".tran 10u 20m" [--out dir]
               # KiCad's own SPICE export; parts need Sim.* fields / models (passives work out of the box)
Optional: --probe "v(out)" --probe "i(V1)"  (default: all vectors).  .meas lines in the netlist are reported.
Outputs: sim.csv, plot.svg (one panel per vector, max 8), summary.json (min/max/final per vector, measurements, errors)"""
import argparse, json, re, shutil, subprocess, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))

def ngspice():
    p = shutil.which("ngspice")
    if not p: raise SystemExit("ngspice not installed: sudo apt install -y ngspice")
    return p

def parse_raw_ascii(path):
    lines = Path(path).read_text(errors="ignore").splitlines()
    names, i, n = [], 0, 0
    while i < len(lines) and not lines[i].startswith("Variables:"):
        if lines[i].startswith("No. Variables:"): n = int(lines[i].split(":")[1])
        i += 1
    for k in range(n):
        parts = lines[i + 1 + k].split(); names.append(parts[1])
    i += n + 1
    while not lines[i].startswith("Values:"): i += 1
    vals = " ".join(lines[i + 1:]).split()
    data = {nm: [] for nm in names}; k = 0
    while k < len(vals):
        if re.fullmatch(r"\d+", vals[k]): k += 1
        for nm in names:
            v = vals[k].split(",")[0]; data[nm].append(float(v)); k += 1
    return names, data

def svg_plot(names, data, path, maxpanels=8):
    x = data[names[0]]; ys = [n for n in names[1:]][:maxpanels]
    W, H, PH, L = 900, 0, 150, 70; panels = []
    for idx, n in enumerate(ys):
        y = data[n]; y0 = 30 + idx * (PH + 30); lo, hi = min(y), max(y); hi = hi if hi > lo else lo + 1e-12
        xs = [L + (W - L - 20) * (xi - x[0]) / ((x[-1] - x[0]) or 1) for xi in x]
        pts = " ".join(f"{a:.1f},{y0 + PH - PH * (b - lo) / (hi - lo):.1f}" for a, b in zip(xs, y))
        panels.append(f'<text x="{L}" y="{y0-8}" font-size="13" font-weight="bold">{n}</text>'
                      f'<rect x="{L}" y="{y0}" width="{W-L-20}" height="{PH}" fill="#fafafa" stroke="#ccc"/>'
                      f'<polyline points="{pts}" fill="none" stroke="#1565c0" stroke-width="1.5"/>'
                      f'<text x="{L-6}" y="{y0+10}" font-size="11" text-anchor="end">{hi:.4g}</text>'
                      f'<text x="{L-6}" y="{y0+PH}" font-size="11" text-anchor="end">{lo:.4g}</text>')
        H = y0 + PH + 30
    panels.append(f'<text x="{L}" y="{H}" font-size="11">{names[0]}: {x[0]:.4g} … {x[-1]:.4g}</text>')
    Path(path).write_text(f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H+10}" font-family="sans-serif">{"".join(panels)}</svg>')

def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--netlist"); ap.add_argument("--schematic"); ap.add_argument("--analysis")
    ap.add_argument("--probe", action="append", default=[]); ap.add_argument("--out", default="spice_out")
    a = ap.parse_args(); out = Path(a.out).resolve(); out.mkdir(parents=True, exist_ok=True)
    if a.schematic:
        import edaenv
        pj = edaenv.find_project(a.schematic); cir = out / "from_schematic.cir"
        edaenv.run_cli(["sch", "export", "netlist", "--format", "spice", "-o", str(cir), str(pj["sch"])])
        text = cir.read_text()
        if not a.analysis: raise SystemExit("--analysis is required with --schematic, e.g. \".tran 10u 20m\" or \".op\"")
    elif a.netlist:
        text = Path(a.netlist).read_text()
        first = next((l for l in text.splitlines() if l.strip()), "")
        if re.match(r"^\s*[A-Za-z]\w*(\s+\S+){3,}", first) and not first.lstrip().startswith((".", "*")):
            text = "* eda-review test bench (title line added: SPICE ignores the first line)\n" + text
    else:
        raise SystemExit("give --netlist or --schematic")
    raw = out / "sim.raw"
    body = re.sub(r"(?im)^\s*\.end\s*$", "", text)
    body = re.sub(r"(?is)\.control.*?\.endc", "", body)
    analysis = a.analysis or ""
    probes = " ".join(a.probe) if a.probe else "all"
    deck = f"{body.rstrip()}\n{analysis}\n.control\nset filetype=ascii\nrun\nwrite {raw} {probes}\nquit\n.endc\n.end\n"
    (out / "run.cir").write_text(deck)
    p = subprocess.run([ngspice(), "-b", str(out / "run.cir")], capture_output=True, text=True, timeout=600)
    log = p.stdout + p.stderr; (out / "ngspice.log").write_text(log)
    ll = log.splitlines(); errors = []
    for k, l in enumerate(ll):
        if re.search(r"error|unknown|could not|singular|timestep too small|no such|can't find model", l, re.I):
            ctx = next((x.strip() for x in ll[k + 1:k + 3] if x.strip()), "")
            errors.append(l.strip() + (f"  -> {ctx}" if ctx and not re.search(r"error|warning", ctx, re.I) else ""))
    meas = [l.strip() for l in log.splitlines() if re.match(r"\s*\w+\s*=\s*[-+0-9.eE]+", l) and "=" in l][:50]
    summary = {"ok": raw.exists() and not [e for e in errors if "warning" not in e.lower()], "errors": errors[:30], "measurements": meas, "out_dir": str(out)}
    if raw.exists():
        names, data = parse_raw_ascii(raw)
        with open(out / "sim.csv", "w") as f:
            f.write(",".join(names) + "\n")
            for r in zip(*[data[n] for n in names]): f.write(",".join(f"{v:.6g}" for v in r) + "\n")
        summary["vectors"] = {n: {"min": min(v), "max": max(v), "final": v[-1]} for n, v in data.items()}
        summary["points"] = len(data[names[0]])
        if len(data[names[0]]) > 1: svg_plot(names, data, out / "plot.svg")
    (out / "summary.json").write_text(json.dumps(summary, indent=2)); print(json.dumps(summary, indent=2)[:4000])

if __name__ == "__main__":
    main()
