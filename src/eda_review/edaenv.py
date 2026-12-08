"""Shared helpers: locate KiCad tools (apt or snap), pcbnew Python, ngspice, renode."""
import json, os, shutil, subprocess, tempfile
from pathlib import Path

HOME = Path.home()
SNAP_SHARE = Path("/snap/kicad/current/usr/share/kicad")

def kicad_cli():
    for c in [os.environ.get("KICAD_CLI"), "/usr/bin/kicad-cli", shutil.which("kicad-cli"), "/snap/bin/kicad.kicad-cli",
              "/Applications/KiCad/KiCad.app/Contents/MacOS/kicad-cli",
              r"C:\Program Files\KiCad\9.0\bin\kicad-cli.exe", r"C:\Program Files\KiCad\8.0\bin\kicad-cli.exe"]:
        if c and Path(c).exists():
            return c
    raise SystemExit("kicad-cli not found. Install KiCad 8/9 (apt PPA recommended) or set KICAD_CLI.")

def work_tmp():
    """A temp dir kicad-cli can write to. A snap-confined kicad-cli has a private /tmp, so use ~/snap/kicad/common."""
    base = None
    try:
        if "snap" in os.path.realpath(kicad_cli()) or kicad_cli().startswith("/snap/"):
            base = HOME / "snap" / "kicad" / "common" / "eda-review-tmp"
    except SystemExit:
        pass
    if base:
        base.mkdir(parents=True, exist_ok=True)
    return Path(tempfile.mkdtemp(dir=base, prefix="eda-review-"))

def kicad_env():
    env = dict(os.environ)
    for kind, sub in [("FOOTPRINT", "footprints"), ("SYMBOL", "symbols"), ("3DMODEL", "3dmodels")]:
        for var in (f"KICAD9_{kind}_DIR", f"KICAD8_{kind}_DIR"):
            if var not in env:
                for root in (Path("/usr/share/kicad"), SNAP_SHARE):
                    if (root / sub).is_dir():
                        env[var] = str(root / sub); break
    return env

def run_cli(args, check=True, timeout=600):
    cli = kicad_cli()
    p = subprocess.run([cli] + args, capture_output=True, text=True, env=kicad_env(), timeout=timeout)
    if check and p.returncode not in (0, 5):   # 5 = DRC/ERC found violations with --exit-code-violations
        raise RuntimeError(f"kicad-cli {' '.join(args)} failed ({p.returncode}):\n{p.stdout}\n{p.stderr}")
    return p

def pcbnew_python():
    for c in [os.environ.get("KICAD_PYTHON"), "/usr/bin/python3", shutil.which("python3")]:
        if not c: continue
        if subprocess.run([c, "-c", "import pcbnew"], capture_output=True).returncode == 0:
            return c
    return None

def find_project(path):
    """Accept a .kicad_pro/.kicad_sch/.kicad_pcb or a folder; return dict of the project's files."""
    p = Path(path).expanduser().resolve()
    if p.name == "design.json": p = p.parent.parent
    if p.is_dir() and p.name == "eda_review" and (p / "design.json").exists(): p = p.parent
    if p.is_dir():
        pros = sorted(p.glob("*.kicad_pro"))
        if not pros and (p / "eda_review" / "design.json").exists():  # non-KiCad design imported with intake.py
            d = json.loads((p / "eda_review" / "design.json").read_text())
            return {"dir": p, "name": d.get("name") or p.name, "pro": None, "sch": None, "pcb": None,
                    "design": p / "eda_review" / "design.json"}
        if not pros: raise SystemExit(f"No KiCad project in {p}: run intake_design on your files first (schematic PDF, BOM, netlist, PCB)")
        p = [x for x in pros if not x.stem.endswith("_routed")][0] if len(pros) > 1 else pros[0]
    stem = p.with_suffix("")
    files = {"dir": p.parent, "name": stem.name,
             "pro": stem.with_suffix(".kicad_pro"), "sch": stem.with_suffix(".kicad_sch"), "pcb": stem.with_suffix(".kicad_pcb")}
    out = {k: (v if not isinstance(v, Path) or k == "dir" or v.exists() else None) for k, v in files.items()}
    dj = p.parent / "eda_review" / "design.json"
    out["design"] = dj if dj.exists() else None
    return out

def netlist(pj):
    """Components + nets: from the KiCad schematic if there is one, else from an imported design (intake.py)."""
    if pj.get("sch"): return load_netlist(pj["sch"])
    if pj.get("design"):
        d = json.loads(Path(pj["design"]).read_text())
        return {"components": d.get("components", {}), "nets": d.get("nets", [])}
    raise SystemExit("No schematic or imported netlist for this design")

def dump(obj, path):
    Path(path).write_text(json.dumps(obj, indent=2, default=str))

def load_netlist(sch):
    """Export the schematic netlist (KiCad XML) and parse components + nets."""
    import xml.etree.ElementTree as ET
    tmp = work_tmp(); xmlp = tmp / "net.xml"
    run_cli(["sch", "export", "netlist", "--format", "kicadxml", "-o", str(xmlp), str(sch)])
    return parse_kicad_xml(xmlp)

def parse_kicad_xml(xmlp):
    """Parse a KiCad XML netlist file (kicad-cli --format kicadxml, or File > Export > Netlist)."""
    import xml.etree.ElementTree as ET
    root = ET.parse(xmlp).getroot()
    libdocs = {}
    for lp in root.iter("libpart"):
        d = (lp.findtext("docs") or "").strip()
        pins = {p.get("num"): {"name": p.get("name"), "type": p.get("type")} for p in lp.iter("pin")}
        libdocs[(lp.get("lib"), lp.get("part"))] = {"docs": "" if d in ("~", "") else d, "pins": pins,
                                                     "description": (lp.findtext("description") or "").strip()}
    comps = {}
    for c in root.iter("comp"):
        ls = c.find("libsource")
        key = (ls.get("lib"), ls.get("part")) if ls is not None else (None, None)
        fields = {f.get("name"): (f.text or "").strip() for f in c.iter("field")}
        props = {p.get("name"): p.get("value") for p in c.iter("property")}
        ds = (c.findtext("datasheet") or "").strip()
        if ds in ("", "~"): ds = libdocs.get(key, {}).get("docs", "")
        sheet = c.find("sheetpath")
        comps[c.get("ref")] = {"ref": c.get("ref"), "value": (c.findtext("value") or "").strip(),
            "footprint": (c.findtext("footprint") or "").strip(), "datasheet": ds, "fields": fields, "props": props,
            "lib_id": f"{key[0]}:{key[1]}", "sheet": sheet.get("names") if sheet is not None else "/",
            "description": (c.findtext("description") or libdocs.get(key, {}).get("description", "")).strip(),
            "dnp": "dnp" in props, "exclude_from_bom": "exclude_from_bom" in props}
    nets = []
    for n in root.iter("net"):
        nodes = [{"ref": nd.get("ref"), "pin": nd.get("pin"), "pinfunction": nd.get("pinfunction") or "",
                  "pintype": nd.get("pintype") or ""} for nd in n.iter("node")]
        nets.append({"code": n.get("code"), "name": n.get("name"), "nodes": nodes})
    return {"components": comps, "nets": nets}
