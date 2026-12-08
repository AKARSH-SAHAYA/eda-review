#!/usr/bin/env python3
"""Extract a grouped BOM from a KiCad schematic.  usage: kicad_bom.py <project|.kicad_sch> [--out bom.json]
Groups by (Value, Footprint, MPN). MPN is taken from the first non-empty of the usual fields."""
import argparse, re, json, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
import edaenv

MPN_FIELDS = ["MPN", "Manufacturer_Part_Number", "Manufacturer Part Number", "MFR_PN", "PartNumber", "Part Number", "MPN1", "Mfr. Part #"]
MFR_FIELDS = ["Manufacturer", "MFR", "Manufacturer_Name", "Mfr"]
LCSC_FIELDS = ["LCSC", "LCSC Part", "LCSC_Part", "JLCPCB"]

GENERIC = re.compile(r"^(Conn_|Screw_?Terminal|Pin_?Header|PinHeader|TestPoint|MountingHole|SW_Push|Jumper|SolderJumper|"
                     r"USB_|Barrel_Jack|LED(_\w+)?$|(Red|Green|Blue|White|Yellow|Amber|Orange)$|\d+(\.\d+)?\s*[kKmMuUnNpP]?(Hz|MHz|V)?$|\d+(\.\d+)?\s*[kM]?Hz\b)", re.I)

def needs_datasheet(ref, value, mpn):
    """(needs a datasheet?, search key). Passives and generic connectors/switches without an MPN don't."""
    pre = re.sub(r"\d+$", "", ref)
    passive = pre in ("R", "C", "L", "FB", "JP", "TP", "H", "MH", "FID") or pre in ("J", "P", "SW", "BT", "CN", "X") and not mpn
    if mpn: return True, mpn
    if passive or GENERIC.match(value or ""): return False, ""
    return True, value

def main():
    ap = argparse.ArgumentParser(); ap.add_argument("project"); ap.add_argument("--out")
    a = ap.parse_args()
    pj = edaenv.find_project(a.project)
    if not pj["sch"]: raise SystemExit("schematic not found")
    net = edaenv.netlist(pj)
    groups = {}
    for ref, c in sorted(net["components"].items()):
        if ref.startswith("#") or c["dnp"] or c["exclude_from_bom"]: continue
        f = c["fields"]
        pick = lambda names: next((f[n] for n in names if f.get(n) and f[n] != "~"), "")
        mpn, mfr, lcsc = pick(MPN_FIELDS), pick(MFR_FIELDS), pick(LCSC_FIELDS)
        key = (c["value"], c["footprint"], mpn)
        g = groups.setdefault(key, {"refs": [], "value": c["value"], "footprint": c["footprint"], "mpn": mpn,
                                    "manufacturer": mfr, "lcsc": lcsc, "datasheet_url": c["datasheet"],
                                    "description": c["description"], "lib_id": c["lib_id"]})
        g["refs"].append(ref)
    items = sorted(groups.values(), key=lambda g: (g["refs"][0][0], len(g["refs"][0]), g["refs"][0]))
    for g in items:
        g["qty"] = len(g["refs"])
        # A part needs a datasheet if it is an IC/connector/crystal etc., or has an MPN
        g["needs_datasheet"], g["search_key"] = needs_datasheet(g["refs"][0], g["value"], g["mpn"])
    out = Path(a.out) if a.out else pj["dir"] / "eda_review" / "bom.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    edaenv.dump({"project": str(pj["pro"] or pj["sch"]), "lines": len(items), "parts": sum(g["qty"] for g in items), "items": items}, out)
    print(f"BOM: {len(items)} lines, {sum(g['qty'] for g in items)} parts -> {out}")
    for g in items:
        print(f"  {','.join(g['refs'])[:40]:40s} x{g['qty']:<3} {g['value'][:28]:28s} mpn={g['mpn'] or '-':18s} ds={'url' if g['datasheet_url'] else '-'}")

if __name__ == "__main__":
    main()
