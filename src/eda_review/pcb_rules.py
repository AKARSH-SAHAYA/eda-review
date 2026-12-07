"""PCB engineering checks run inside KiCad's Python (pcbnew). usage: python3 pcb_rules.py board.kicad_pcb out.json [schematic_meta.json]"""
import json, math, re, sys
import pcbnew
B = pcbnew.LoadBoard(sys.argv[1]); mm = pcbnew.ToMM
GND = re.compile(r"(^|/)(A|D|P)?GND\w*$|(^|/)VSS\w*$", re.I)
PWR = re.compile(r"(^|/)(\+?\d+V\d*|V(CC|DD|IN|BAT|BUS|SYS)\w*|\+\w+|.*3V3.*|VDD\w*|VIN\w*)$", re.I)
out = []
META = json.load(open(sys.argv[3])) if len(sys.argv) > 3 else {"pins": {}, "values": {}, "regulators": []}
def pintype(p):
    t = p.GetPinType() if hasattr(p, "GetPinType") else ""
    return t or META["pins"].get(f"{p.GetParentFootprint().GetReference()}:{p.GetNumber()}", "")
def add(sev, cat, msg, x, y, refs, layer="F.Cu", fix=None):
    out.append({"severity": sev, "category": cat, "message": msg, "where": "pcb", "x": round(x, 3), "y": round(y, 3),
                "refs": refs, "source": "rule", "sheet": None, "layer": layer, "suggestion": fix})
fps = list(B.GetFootprints())
caps = [p for f in fps if re.match(r"C\d", f.GetReference()) for p in f.Pads()]
# P0 board outline
if not any(d.GetLayer() == pcbnew.Edge_Cuts for d in B.GetDrawings()):
    add("error", "outline", "Board has no Edge.Cuts outline", 0, 0, [])
# P1 decoupling distance: each bypass cap (<=1 uF) serves one supply pad; match closest pairs first
def farads(v):
    m = re.match(r"\s*(\d+(?:\.\d+)?)\s*([pnuµm])?(\d*)", (v or "").replace(",", "."), re.I)
    mult = m and {"p": 1e-12, "n": 1e-9, "u": 1e-6, "µ": 1e-6, "m": 1e-3}.get((m.group(2) or "").lower())
    return float(m.group(1) + ("." + m.group(3) if m.group(3) else "")) * mult if mult else None
pads_by_net = {}
for f in fps:
    if not re.match(r"(U|IC)\d", f.GetReference()) or f.GetReference() in META["regulators"]: continue
    for p in f.Pads():
        net = p.GetNetname(); pt = pintype(p)
        if pt == "power_in" and net and not GND.search(net): pads_by_net.setdefault(net, []).append(p)
for net, pads in pads_by_net.items():
    cps = [c for c in caps if c.GetNetname() == net and (farads(c.GetParentFootprint().GetValue()) or 1) <= 1.01e-6]
    if not cps: continue
    pairs = sorted((math.dist((mm(p.GetX()), mm(p.GetY())), (mm(c.GetX()), mm(c.GetY()))), i, j)
                   for i, p in enumerate(pads) for j, c in enumerate(cps))
    used_p, used_c = set(), set()
    for d, i, j in pairs:
        if i in used_p or j in used_c: continue
        used_p.add(i); used_c.add(j); p, c = pads[i], cps[j]
        if d > 6.0:
            f = p.GetParentFootprint(); cr = c.GetParentFootprint().GetReference()
            add("warning", "decoupling_distance", f"{f.GetReference()} pad {p.GetNumber()} ({net}): its bypass cap {cr} is {d:.1f} mm away (>6 mm)",
                mm(p.GetX()), mm(p.GetY()), [f.GetReference(), cr], fix="Move the capacitor next to the pin; keep the loop to GND short.")
# P2 power track width
worst = {}
for t in B.GetTracks():
    if t.GetClass() != "PCB_TRACK": continue
    n = t.GetNetname()
    if n and (PWR.search(n) or GND.search(n)) and mm(t.GetWidth()) < 0.3:
        if n not in worst or t.GetWidth() < worst[n].GetWidth(): worst[n] = t
for n, t in worst.items():
    m = t.GetCenter()
    add("warning", "power_track_width", f"Power net {n} has {mm(t.GetWidth()):.2f} mm tracks (<0.30 mm) — check current capacity",
        mm(m.x), mm(m.y), [], pcbnew.LayerName(t.GetLayer()), fix="Widen power tracks (use pcb_calc.py for the current) or use a pour.")
# P3 crystal trace length
for f in fps:
    if not re.match(r"(Y|X)\d", f.GetReference()): continue
    for p in f.Pads():
        n = p.GetNetname()
        if not n or GND.search(n): continue
        L = sum(mm(t.GetLength()) for t in B.GetTracks() if t.GetClass() == "PCB_TRACK" and t.GetNetname() == n)
        if L > 15:
            add("warning", "crystal_trace", f"Crystal {f.GetReference()} net {n} is {L:.1f} mm long (>15 mm) — keep oscillator traces short",
                mm(p.GetX()), mm(p.GetY()), [f.GetReference()], fix="Place the crystal next to the MCU OSC pins.")
json.dump(out, open(sys.argv[2], "w"), indent=1)
