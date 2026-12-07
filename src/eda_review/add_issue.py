#!/usr/bin/env python3
"""Add Claude's own finding (e.g. from a datasheet cross-check) to issues.json with an exact location.
  add_issue.py <project> --severity error|warning|info --category datasheet --message "..." --ref U4 [--pin 5] [--pcb] [--fix "..."]
  add_issue.py <project> ... --at 120.5 88.2 --where schematic|pcb
Location: --ref/--pin resolves the pin (schematic) or pad (with --pcb) position automatically."""
import argparse, json, subprocess, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
import edaenv, sexpr
def main():
    ap = argparse.ArgumentParser(); ap.add_argument("project"); ap.add_argument("--severity", required=True, choices=["error", "warning", "info"])
    ap.add_argument("--category", default="review"); ap.add_argument("--message", required=True); ap.add_argument("--fix")
    ap.add_argument("--ref"); ap.add_argument("--pin"); ap.add_argument("--pcb", action="store_true")
    ap.add_argument("--at", nargs=2, type=float); ap.add_argument("--where", choices=["schematic", "pcb"])
    ap.add_argument("--no-investigate", action="store_true")
    a = ap.parse_args(); pj = edaenv.find_project(a.project)
    ip = pj["dir"] / "eda_review" / "issues.json"
    data = json.loads(ip.read_text()) if ip.exists() else {"project": str(pj["pro"]), "summary": {}, "issues": []}
    where = a.where or ("pcb" if a.pcb else "schematic"); x = y = None
    if a.at: x, y = a.at
    elif a.ref and where == "schematic":
        s = sexpr.all_symbols(pj["sch"]).get(a.ref) or {}
        x, y = s.get("pins", {}).get(a.pin, (s.get("x"), s.get("y"))) if a.pin else (s.get("x"), s.get("y"))
    elif a.ref and where == "pcb":
        code = ("import pcbnew,sys,json;B=pcbnew.LoadBoard(sys.argv[1]);f=B.FindFootprintByReference(sys.argv[2]);p=f.GetPosition()\n"
                "if sys.argv[3]:\n pd=[q for q in f.Pads() if q.GetNumber()==sys.argv[3]]\n p=pd[0].GetPosition() if pd else p\n"
                "print(json.dumps([pcbnew.ToMM(p.x),pcbnew.ToMM(p.y)]))")
        r = subprocess.run([edaenv.pcbnew_python(), "-I", "-c", code, str(pj["pcb"]), a.ref, a.pin or ""], capture_output=True, text=True)
        x, y = json.loads(r.stdout.strip().splitlines()[-1])
    n = sum(1 for i in data["issues"] if i["severity"] == a.severity) + 1
    item = {"id": f"{a.severity[0].upper()}{n}", "severity": a.severity, "category": a.category, "message": a.message, "where": where,
            "x": x, "y": y, "refs": [a.ref] if a.ref else [], "source": "claude", "sheet": None, "layer": None, "suggestion": a.fix}
    ids = {i["id"] for i in data["issues"]}
    while item["id"] in ids: n += 1; item["id"] = f"{a.severity[0].upper()}{n}"
    import hashlib; item["uid"] = hashlib.sha1(f"{a.category}|{where}|{a.message}".encode()).hexdigest()[:10]
    data["issues"].append(item); data["summary"][a.severity] = data["summary"].get(a.severity, 0) + 1
    ip.parent.mkdir(parents=True, exist_ok=True); ip.write_text(json.dumps(data, indent=2))
    if not a.no_investigate:  # immediately check the datasheets of the parts involved
        import investigate
        r = investigate.investigate_issues(a.project, ids=[item["id"]]).get(item["id"], {})
        item["datasheet_evidence"] = r.get("evidence", []); item["datasheets_missing"] = r.get("datasheets_missing", [])
    print(json.dumps(item, indent=1))
if __name__ == "__main__":
    main()
