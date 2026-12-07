#!/usr/bin/env python3
"""PCB electrical/thermal calculators (IPC-2221 based) + board power-net audit.
  pcb_calc.py width --current 2 [--rise 10] [--oz 1] [--internal]       -> min track width
  pcb_calc.py current --width 0.3 [--rise 10] [--oz 1] [--internal]     -> max current
  pcb_calc.py via --drill 0.3 [--plating 0.025] [--rise 10]             -> via current capacity
  pcb_calc.py ldo --vin 12 --vout 3.3 --current 0.2 [--rja 60] [--tamb 40]  -> dissipation & junction temp
  pcb_calc.py board <project|.kicad_pcb> [--rise 10]                    -> per power net: narrowest track & its current limit"""
import argparse, json, math, re, subprocess, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
MIL = 0.0254; OZ_UM = 34.79
def area_mil2(width_mm, oz): return (width_mm / MIL) * (oz * OZ_UM / 25.4)
def imax(width_mm, rise=10, oz=1, internal=False):
    k = 0.024 if internal else 0.048; return k * rise ** 0.44 * area_mil2(width_mm, oz) ** 0.725
def wmin(current, rise=10, oz=1, internal=False):
    k = 0.024 if internal else 0.048; A = (current / (k * rise ** 0.44)) ** (1 / 0.725)
    return A / (oz * OZ_UM / 25.4) * MIL

def main():
    ap = argparse.ArgumentParser(); sub = ap.add_subparsers(dest="cmd", required=True)
    for n in ("width", "current"):
        s = sub.add_parser(n); s.add_argument("--current", type=float); s.add_argument("--width", type=float)
        s.add_argument("--rise", type=float, default=10); s.add_argument("--oz", type=float, default=1); s.add_argument("--internal", action="store_true")
    v = sub.add_parser("via"); v.add_argument("--drill", type=float, required=True); v.add_argument("--plating", type=float, default=0.025); v.add_argument("--rise", type=float, default=10)
    l = sub.add_parser("ldo"); [l.add_argument(f"--{k}", type=float, required=r) for k, r in (("vin", 1), ("vout", 1), ("current", 1))]
    l.add_argument("--rja", type=float, default=60, help="°C/W junction-ambient (SOT-223 on 1in² copper ~60, SOT-23 ~200)"); l.add_argument("--tamb", type=float, default=40)
    b = sub.add_parser("board"); b.add_argument("project"); b.add_argument("--rise", type=float, default=10)
    a = ap.parse_args()
    if a.cmd == "width": print(json.dumps({"current_A": a.current, "min_width_mm": round(wmin(a.current, a.rise, a.oz, a.internal), 3), "rise_C": a.rise, "oz": a.oz, "layer": "internal" if a.internal else "external"}))
    elif a.cmd == "current": print(json.dumps({"width_mm": a.width, "max_current_A": round(imax(a.width, a.rise, a.oz, a.internal), 3), "rise_C": a.rise, "oz": a.oz}))
    elif a.cmd == "via":
        circ = math.pi * (a.drill + a.plating); w_equiv = circ  # barrel treated as an internal conductor of width = circumference
        I = 0.024 * a.rise ** 0.44 * ((w_equiv / MIL) * (a.plating / MIL)) ** 0.725
        print(json.dumps({"drill_mm": a.drill, "plating_mm": a.plating, "max_current_A": round(I, 2), "rise_C": a.rise}))
    elif a.cmd == "ldo":
        P = (a.vin - a.vout) * a.current; Tj = a.tamb + P * a.rja
        print(json.dumps({"dissipation_W": round(P, 3), "junction_C": round(Tj, 1), "ok": Tj < 125,
                          "note": "Tj>125°C: reduce Vin, add copper, or use a buck converter" if Tj >= 125 else "within limits"}))
    else:
        import edaenv
        pj = edaenv.find_project(a.project); py = edaenv.pcbnew_python()
        if not py: raise SystemExit("needs KiCad's pcbnew Python")
        code = ("import pcbnew,json,re,sys;B=pcbnew.LoadBoard(sys.argv[1]);r={}\n"
                "for t in B.GetTracks():\n if t.GetClass()!='PCB_TRACK': continue\n n=t.GetNetname();w=pcbnew.ToMM(t.GetWidth())\n"
                " e=r.setdefault(n,{'min_w':9e9,'len':0,'layers':set()});e['min_w']=min(e['min_w'],w);e['len']+=pcbnew.ToMM(t.GetLength());e['layers'].add(pcbnew.LayerName(t.GetLayer()))\n"
                "zones={z.GetNetname() for z in B.Zones() if not z.GetIsRuleArea()}\n"
                "print(json.dumps({k:{'min_w':v['min_w'],'len':round(v['len'],1),'layers':sorted(v['layers']),'pour':k in zones} for k,v in r.items()}))")
        p = subprocess.run([py, "-I", "-c", code, str(pj["pcb"])], capture_output=True, text=True)
        nets = json.loads(p.stdout.strip().splitlines()[-1])
        PWR = re.compile(r"(^|/)(\+?\d+V\d*|V(CC|DD|IN|BAT|BUS|SYS)\w*|\+\w+|.*3V3.*|VDD\w*|VIN\w*|GND\w*)$", re.I)
        rows = []
        for n, d in sorted(nets.items()):
            if not PWR.search(n): continue
            rows.append({"net": n, "narrowest_mm": round(d["min_w"], 3), "max_current_A_at_rise": round(imax(d["min_w"], a.rise), 3),
                         "track_length_mm": d["len"], "has_pour": d["pour"], "layers": d["layers"]})
        print(json.dumps({"rise_C": a.rise, "power_nets": rows}, indent=1))

if __name__ == "__main__":
    main()
