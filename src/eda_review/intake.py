#!/usr/bin/env python3
"""Take in whatever design files the user has and build one design model for the review.

Accepted (any mix, files or folders):
  KiCad project (.kicad_pro/.kicad_sch/.kicad_pcb)   -> full flow (ERC, DRC, PCB rules, markers)
  Netlist: KiCad XML (.xml/.net), KiCad S-expression (.net), Altium/Protel (.net)
  BOM: .csv/.tsv/.txt/.xlsx (Altium, KiCad, OrCAD, EasyEDA, JLCPCB exports; columns detected automatically)
  Schematic PDF                                         -> text (refs, part numbers) + page images for Claude to read
  PCB: .kicad_pcb; Gerbers (.gbr/.gtl/... or .zip) noted; other native formats -> import into KiCad first
Writes <base>/eda_review/design.json (+ bom.json for the datasheet step) and prints what can be checked.

usage: intake.py PATH [PATH ...] [--out DIR] [--name NAME]
"""
import argparse, csv, io, json, re, shutil, subprocess, sys, zipfile
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import edaenv, sexpr
from kicad_bom import MPN_FIELDS, MFR_FIELDS, LCSC_FIELDS, needs_datasheet

REF_COLS = ["designator", "reference", "references", "ref", "refdes", "ref des", "part reference", "designators", "refs"]
VAL_COLS = ["value", "comment", "val", "part value", "description value"]
FP_COLS = ["footprint", "package", "pcb footprint", "case", "case/package", "footprint name"]
QTY_COLS = ["quantity", "qty", "qnty", "count"]
MPN_COLS = [c.lower() for c in MPN_FIELDS] + ["manufacturer part", "mfr part number", "mfr part", "mfr. part number", "part number",
                                                "mpn", "manufacturer_pn", "mfr_pn", "manufacturer pn", "mfr #"]
MFR_COLS = [c.lower() for c in MFR_FIELDS] + ["manufacturer", "mfr", "manufacturer name", "mfg", "brand"]
LCSC_COLS = [c.lower() for c in LCSC_FIELDS] + ["lcsc part #", "lcsc part number", "supplier part", "jlcpcb part #"]
MCU_RX = re.compile(r"\b(STM32[A-Z]\d\w*|GD32\w+|NRF5\d\w*|NRF91\w*|ATSAM\w+|SAM[DE]\d\w*|ATMEGA\d+\w*|RP2040|RP2350|ESP32\w*|"
                    r"EFR32\w+|EFM32\w+|MIMXRT\w+|MK\d\dF\w+|LPC\d+\w*|CC26\d\d\w*|FE310\w*|GD32V\w*|CH32V\w*)", re.I)
GERBER_EXT = {".gbr", ".gtl", ".gbl", ".gto", ".gbo", ".gts", ".gbs", ".gm1", ".gko", ".drl", ".xln"}


def expand_refs(s):
    out = []
    for tok in re.split(r"[,\s;]+", s or ""):
        m = re.match(r"^([A-Za-z_]+)(\d+)\s*-\s*(?:[A-Za-z_]+)?(\d+)$", tok)
        if m and int(m.group(3)) >= int(m.group(2)) and int(m.group(3)) - int(m.group(2)) < 500:
            out += [f"{m.group(1)}{i}" for i in range(int(m.group(2)), int(m.group(3)) + 1)]
        elif re.match(r"^[A-Za-z_]+\d+[A-Za-z]?$", tok):
            out.append(tok)
    return out


# ---------------------------------------------------------------- netlists
def _comp(ref, value="", footprint=""):
    return {"ref": ref, "value": value, "footprint": footprint, "datasheet": "", "fields": {}, "props": {}, "lib_id": "",
            "sheet": "/", "description": "", "dnp": False, "exclude_from_bom": False}


def parse_netlist(path):
    text = Path(path).read_text(errors="ignore")
    head = text.lstrip()[:200]
    if head.startswith("<?xml") or "<export" in head:
        return "kicad-xml", edaenv.parse_kicad_xml(path)
    if head.startswith("(export"):
        root = sexpr.parse(text)
        root = root[0] if root and isinstance(root[0], list) else root
        comps, nets = {}, []
        for c in sexpr.find(sexpr.first(root, "components") or [], "comp"):
            ref = (sexpr.first(c, "ref") or [None, ""])[1]
            comps[ref] = _comp(ref, (sexpr.first(c, "value") or [None, ""])[1], (sexpr.first(c, "footprint") or [None, ""])[1])
            for f in sexpr.find(sexpr.first(c, "fields") or [], "field"):
                name = (sexpr.first(f, "name") or [None, ""])[1]
                comps[ref]["fields"][name] = f[-1] if isinstance(f[-1], str) else ""
        for n in sexpr.find(sexpr.first(root, "nets") or [], "net"):
            nodes = [{"ref": (sexpr.first(nd, "ref") or [None, ""])[1], "pin": (sexpr.first(nd, "pin") or [None, ""])[1],
                      "pinfunction": (sexpr.first(nd, "pinfunction") or [None, ""])[1],
                      "pintype": (sexpr.first(nd, "pintype") or [None, ""])[1]} for nd in sexpr.find(n, "node")]
            nets.append({"code": (sexpr.first(n, "code") or [None, ""])[1], "name": (sexpr.first(n, "name") or [None, ""])[1], "nodes": nodes})
        return "kicad-sexpr", {"components": comps, "nets": nets}
    if re.search(r"^\[\s*$", text, re.M) and re.search(r"^\(\s*$", text, re.M):  # Altium / Protel / OrCAD "Protel" format
        comps, nets = {}, []
        for blk in re.findall(r"^\[\s*\n(.*?)^\]", text, re.M | re.S):
            ls = [l.strip() for l in blk.splitlines()]
            if ls and ls[0]:
                comps[ls[0]] = _comp(ls[0], ls[2] if len(ls) > 2 else "", ls[1] if len(ls) > 1 else "")
        for blk in re.findall(r"^\(\s*\n(.*?)^\)", text, re.M | re.S):
            ls = [l.strip() for l in blk.splitlines() if l.strip()]
            if not ls: continue
            nodes = []
            for l in ls[1:]:
                m = re.match(r"^([A-Za-z_]+\d+[A-Za-z]?)-(\w+)", l)
                if m: nodes.append({"ref": m.group(1), "pin": m.group(2), "pinfunction": "", "pintype": ""})
            nets.append({"code": str(len(nets) + 1), "name": ls[0], "nodes": nodes})
        return "protel", {"components": comps, "nets": nets}
    raise ValueError("unknown netlist format (supported: KiCad XML / S-expression, Altium/Protel). Export one of these, "
                     "or import the design into KiCad.")


# ---------------------------------------------------------------- BOMs
def _rows(path):
    p = Path(path)
    if p.suffix.lower() in (".xlsx", ".xlsm"):
        try:
            import openpyxl
        except ImportError:
            raise ValueError("reading .xlsx needs openpyxl (pip install openpyxl) - or save the BOM as CSV")
        ws = openpyxl.load_workbook(p, read_only=True, data_only=True).active
        return [["" if v is None else str(v).strip() for v in r] for r in ws.iter_rows(values_only=True)]
    text = p.read_text(errors="ignore")
    try:
        dialect = csv.Sniffer().sniff(text[:5000], delimiters=",;\t|")
    except csv.Error:
        dialect = csv.excel_tab if "\t" in text[:2000] else csv.excel
    return [[c.strip() for c in r] for r in csv.reader(io.StringIO(text), dialect)]


def parse_bom(path):
    rows = _rows(path)
    hi = next((i for i, r in enumerate(rows[:40]) if any(c.lower().strip(" #*") in REF_COLS for c in r)), None)
    if hi is None: raise ValueError("no reference/designator column found in the BOM header")
    hdr = [re.sub(r"[\s_]*\d$", "", c.lower().strip(" *")).strip() for c in rows[hi]]
    def col(names):
        return next((i for i, h in enumerate(hdr) if h in names or h.strip("#").strip() in names), None)
    ci = {k: col(v) for k, v in (("ref", REF_COLS), ("value", VAL_COLS), ("footprint", FP_COLS), ("qty", QTY_COLS),
                                 ("mpn", MPN_COLS), ("manufacturer", MFR_COLS), ("lcsc", LCSC_COLS))}
    lines = []
    for r in rows[hi + 1:]:
        g = lambda k: r[ci[k]].strip() if ci[k] is not None and ci[k] < len(r) else ""
        refs = expand_refs(g("ref"))
        if not refs: continue
        lines.append({"refs": refs, "value": g("value"), "footprint": g("footprint"), "mpn": g("mpn"),
                      "manufacturer": g("manufacturer"), "lcsc": g("lcsc"), "qty_field": g("qty")})
    return {"columns": {k: (rows[hi][v] if v is not None else None) for k, v in ci.items()}, "lines": lines}


# ---------------------------------------------------------------- schematic PDF
def parse_pdf(path, workdir):
    txt = workdir / (Path(path).stem + ".txt")
    subprocess.run(["pdftotext", "-layout", str(path), str(txt)], capture_output=True)
    text = txt.read_text(errors="ignore") if txt.exists() else ""
    pages = 0
    info = subprocess.run(["pdfinfo", str(path)], capture_output=True, text=True).stdout if shutil.which("pdfinfo") else ""
    m = re.search(r"Pages:\s+(\d+)", info); pages = int(m.group(1)) if m else text.count("\f") + 1
    refs = sorted(set(re.findall(r"\b((?:U|IC|Q|D|LED|Y|X|J|P|CN|SW|K|F|L|FB|T|BT|R|C)\d{1,4})\b", text)),
                  key=lambda r: (re.sub(r"\d", "", r), int(re.sub(r"\D", "", r) or 0)))
    pns = sorted({t for t in re.findall(r"\b[A-Z][A-Z0-9]{2,}[0-9][A-Z0-9\-/]{2,}\b", text)
                  if re.search(r"[A-Z]{2}", t) and re.search(r"\d", t) and not re.match(r"^(PIN|NET|REV|PAGE|SHEET)", t)})
    return {"text_file": str(txt), "pages": pages, "refs": refs, "part_numbers": pns[:300], "has_text": len(text.strip()) > 50}


def render_pdf_page(pdf, page, out_dir, dpi=110):
    """PNG of one schematic page (so Claude can look at it)."""
    out_dir = Path(out_dir); out_dir.mkdir(parents=True, exist_ok=True)
    base = out_dir / f"{Path(pdf).stem}_p{page}"
    subprocess.run(["pdftoppm", "-png", "-r", str(dpi), "-f", str(page), "-l", str(page), "-singlefile", str(pdf), str(base)],
                   capture_output=True, check=True)
    return base.with_suffix(".png")


# ---------------------------------------------------------------- main
def classify(paths):
    files = []
    for p in map(lambda x: Path(x).expanduser().resolve(), paths):
        if p.is_dir():
            files += [f for f in sorted(p.rglob("*")) if f.is_file() and not ({"eda_review", "backup", "backups", "firmware"} & set(f.parts))
                      and "-backups" not in str(f) and not f.name.startswith(("~", "."))]
        elif p.exists():
            files.append(p)
        else:
            raise SystemExit(f"not found: {p}")
    kinds = {"kicad_pro": [], "kicad_sch": [], "kicad_pcb": [], "netlist": [], "bom": [], "pdf": [], "gerber": [], "other_eda": [], "ignored": []}
    for f in files:
        ext = f.suffix.lower(); name = f.name.lower()
        if ext == ".kicad_pro": kinds["kicad_pro"].append(f)
        elif ext == ".kicad_sch": kinds["kicad_sch"].append(f)
        elif ext == ".kicad_pcb" and not f.stem.endswith("_routed"): kinds["kicad_pcb"].append(f)
        elif ext in (".net", ".xml") and ext != ".xml" or (ext == ".xml" and "<export" in f.read_text(errors="ignore")[:400]):
            kinds["netlist"].append(f)
        elif ext in (".csv", ".tsv", ".xlsx", ".xlsm") or (ext == ".txt" and "bom" in name): kinds["bom"].append(f)
        elif ext == ".pdf": kinds["pdf"].append(f)
        elif ext in GERBER_EXT or (ext == ".zip" and any(n.lower().endswith(tuple(GERBER_EXT)) for n in zipfile.ZipFile(f).namelist())):
            kinds["gerber"].append(f)
        elif ext in (".schdoc", ".pcbdoc", ".prjpcb", ".sch", ".brd", ".dsn", ".opj", ".pads", ".asc", ".epro", ".json") and ext != ".json" \
                or name.endswith(".easyeda.json"):
            kinds["other_eda"].append(f)
        else:
            kinds["ignored"].append(f)
    return kinds


def main():
    ap = argparse.ArgumentParser(); ap.add_argument("paths", nargs="+"); ap.add_argument("--out"); ap.add_argument("--name")
    a = ap.parse_args()
    kinds = classify(a.paths)
    kicad = next((f for f in kinds["kicad_pro"] if not f.stem.endswith("_routed")), kinds["kicad_pro"][0] if kinds["kicad_pro"] else None)
    allf = [f for v in kinds.values() for f in v]
    if a.out: base = Path(a.out).expanduser().resolve()
    elif kicad: base = kicad.parent
    else:
        import os
        base = Path(os.path.commonpath([str(f.parent) for f in allf])) if allf else Path.cwd()
    rv = base / "eda_review"; rv.mkdir(parents=True, exist_ok=True)
    notes, consistency = [], []
    design = {"name": a.name or (kicad.stem if kicad else base.name), "base": str(base),
              "sources": {k: [str(f) for f in v] for k, v in kinds.items() if v and k != "ignored"},
              "components": {}, "nets": [], "netlist_source": None}

    # 1. connectivity: KiCad schematic > netlist file
    if kicad:
        pj = edaenv.find_project(kicad)
        if pj["sch"]:
            nl = edaenv.load_netlist(pj["sch"]); design["netlist_source"] = f"KiCad schematic {pj['sch'].name}"
            design["components"], design["nets"] = nl["components"], nl["nets"]
    if not design["nets"] and kinds["netlist"]:
        for f in kinds["netlist"]:
            try:
                fmt, nl = parse_netlist(f)
                design["components"], design["nets"], design["netlist_source"] = nl["components"], nl["nets"], f"{fmt} netlist {f.name}"
                break
            except (ValueError, IndexError) as e:
                notes.append(f"{f.name}: {e}")

    # 2. BOM files: add MPN / manufacturer; cross-check with the netlist
    boms = []
    for f in kinds["bom"]:
        try:
            b = parse_bom(f); boms.append((f, b)); notes.append(f"BOM {f.name}: {len(b['lines'])} lines, columns {b['columns']}")
        except ValueError as e:
            notes.append(f"{f.name}: not used as BOM ({e})")
    comps = design["components"]
    for f, b in boms:
        for ln in b["lines"]:
            for r in ln["refs"]:
                if r not in comps:
                    if design["nets"]:
                        consistency.append({"severity": "warning", "refs": [r], "message": f"{r} is in the BOM ({f.name}) but not in the "
                                            f"schematic/netlist ({design['netlist_source']})"})
                    comps[r] = _comp(r, ln["value"], ln["footprint"]); comps[r]["sheet"] = "(BOM only)"
                c = comps[r]
                if ln["value"] and c["value"] and _norm(ln["value"]) != _norm(c["value"]) and not ln["mpn"].upper().startswith(c["value"].upper()):
                    consistency.append({"severity": "warning", "refs": [r], "message": f"{r}: value '{c['value']}' in the schematic but "
                                        f"'{ln['value']}' in the BOM ({f.name})"})
                for k in ("mpn", "manufacturer", "lcsc"):
                    if ln[k]: c["fields"][{"mpn": "MPN", "manufacturer": "Manufacturer", "lcsc": "LCSC"}[k]] = ln[k]
                if not c["footprint"] and ln["footprint"]: c["footprint"] = ln["footprint"]
        if design["nets"]:
            in_bom = {r for ln in b["lines"] for r in ln["refs"]}
            for r, c in comps.items():
                if r.startswith("#") or c.get("dnp") or c.get("exclude_from_bom") or c.get("sheet") == "(BOM only)": continue
                if r not in in_bom and not re.match(r"^(TP|H|MH|FID|NT|LOGO)\d", r):
                    consistency.append({"severity": "warning", "refs": [r], "message": f"{r} ({c['value']}) is in the schematic but missing from the BOM ({f.name})"})

    # 3. schematic PDFs
    pdfs = []
    for f in kinds["pdf"]:
        info = parse_pdf(f, rv); info["file"] = str(f); pdfs.append(info)
        if not info["has_text"]:
            notes.append(f"{f.name}: scanned/image-only PDF - Claude can only read it visually (view_schematic_page)")
        if comps and info["refs"]:
            missing = [r for r in info["refs"] if r not in comps and re.match(r"^(U|IC|Q|Y|J|D|SW|K|F)\d", r)]
            if missing:
                consistency.append({"severity": "info", "refs": missing[:20], "message": f"Schematic PDF {f.name} shows "
                                    f"{', '.join(missing[:20])} which are not in the BOM/netlist - is the PDF from the same revision?"})
        if not comps:  # PDF only: seed components from the text (Claude must confirm values visually)
            for r in info["refs"]: comps[r] = _comp(r); comps[r]["sheet"] = "(from PDF text)"
    design["schematic_pdfs"] = pdfs

    # 4. PCB
    kp = edaenv.find_project(kicad)["pcb"] if kicad else None
    design["pcb"] = str(kp) if kp else (str(kinds["kicad_pcb"][0]) if kinds["kicad_pcb"] else None)
    if kinds["gerber"]: notes.append("Gerbers found: used for reference only (no DRC on Gerbers) - give the KiCad PCB for layout checks")
    for f in kinds["other_eda"]:
        notes.append(f"{f.name}: native {f.suffix} file - import it into KiCad (File > Import) for ERC/DRC/PCB checks, "
                     "or export a netlist + BOM from your EDA tool")

    # 5. BOM for the datasheet step
    if kicad and edaenv.find_project(kicad)["sch"]:
        subprocess.run([sys.executable, str(Path(__file__).parent / "kicad_bom.py"), str(kicad)], capture_output=True, text=True)
        bomj = json.loads((rv / "bom.json").read_text())
        for it in bomj["items"]:  # enrich with MPNs from external BOM files
            for r in it["refs"]:
                fl = comps.get(r, {}).get("fields", {})
                for k, f in (("mpn", "MPN"), ("manufacturer", "Manufacturer"), ("lcsc", "LCSC")):
                    if not it.get(k) and fl.get(f): it[k] = fl[f]
            it["needs_datasheet"], it["search_key"] = needs_datasheet(it["refs"][0], it["value"], it.get("mpn", ""))
    else:
        groups = {}
        for r, c in sorted(comps.items()):
            if r.startswith("#"): continue
            mpn = c["fields"].get("MPN", "")
            g = groups.setdefault((c["value"], c["footprint"], mpn), {"refs": [], "value": c["value"], "footprint": c["footprint"], "mpn": mpn,
                                  "manufacturer": c["fields"].get("Manufacturer", ""), "lcsc": c["fields"].get("LCSC", ""),
                                  "datasheet_url": c.get("datasheet", ""), "description": "", "lib_id": c.get("lib_id", "")})
            g["refs"].append(r)
        items = list(groups.values())
        for g in items:
            g["qty"] = len(g["refs"]); g["needs_datasheet"], g["search_key"] = needs_datasheet(g["refs"][0], g["value"], g["mpn"])
        bomj = {"project": str(rv / "design.json"), "lines": len(items), "parts": sum(g["qty"] for g in items), "items": items}
    (rv / "bom.json").write_text(json.dumps(bomj, indent=2))

    # 6. MCU / firmware simulation readiness
    mcus = []
    for r, c in comps.items():
        for txt in (c["fields"].get("MPN", ""), c["value"]):
            m = MCU_RX.search(txt or "")
            if m: mcus.append({"ref": r, "part": m.group(1).upper()}); break
    plat = None
    if mcus:
        try:
            import renode_sim
            plat = renode_sim.pick_platform(mcus[0]["part"])
        except BaseException:  # noqa: BLE001 - renode not installed or no platform
            plat = None
    design["mcu"] = mcus; design["renode_platform"] = plat
    design["consistency"] = consistency; design["notes"] = notes
    (rv / "design.json").write_text(json.dumps(design, indent=1, default=str))

    can = {
        "datasheets (all parts with a part number)": bool(comps),
        "schematic rule checks": bool(design["nets"]),
        "KiCad ERC": bool(kicad and edaenv.find_project(kicad)["sch"]),
        "PCB DRC + layout rules + PCB markers": bool(design["pcb"]),
        "datasheet cross-check / verifier panel": bool(comps),
        "circuit simulation (ngspice test benches)": bool(comps),
        "firmware simulation (Renode)": bool(plat)}
    summary = {"design_dir": str(base), "review_dir": str(rv), "name": design["name"],
               "files": {k: [Path(x).name for x in v] for k, v in design["sources"].items()},
               "components": len([r for r in comps if not r.startswith("#")]), "nets": len(design["nets"]),
               "netlist_source": design["netlist_source"],
               "bom_lines": bomj["lines"], "parts_needing_datasheets": sum(1 for i in bomj["items"] if i["needs_datasheet"]),
               "mcu": mcus[:3], "renode_platform": plat, "consistency_issues": consistency[:30], "notes": notes,
               "can_do": can,
               "next": "fetch_datasheets(project=design_dir), then run_checks; for firmware: ask the user for the .elf/.hex/.bin path"}
    print(json.dumps(summary, indent=1))


def _norm(v):
    return re.sub(r"[\s_]|(?<=\d)(?=[a-z])", "", str(v).lower().replace("µ", "u").replace("ω", "").replace("ohm", "").replace("r", "")
                  if re.match(r"^\d", str(v)) else str(v).lower().replace(" ", ""))


if __name__ == "__main__":
    main()
