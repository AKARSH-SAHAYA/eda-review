#!/usr/bin/env python3
"""Verify a KiCad schematic + PCB. Runs ERC, DRC (with schematic parity) and engineering rule checks,
and writes eda_review/issues.json with an exact location for every problem.
usage: kicad_checks.py <project dir|.kicad_pro> [--out eda_review/issues.json] [--no-pcb]"""
import argparse, json, re, subprocess, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
import edaenv, sexpr

GND_RX = re.compile(r"(^|/)(A|D|P|S)?GND\w*$|(^|/)VSS\w*$|(^|/)0V$|EARTH|CHASSIS", re.I)
PWR_RX = re.compile(r"(^|/)(\+?\d+V\d*|\+?\d+V|V(CC|DD|IN|BAT|BUS|SYS|DDA|REF|USB)\w*|\+\w+|.*3V3.*|.*5V0?.*|VDD\w*)$", re.I)
PASSIVE = ("R", "C", "L", "FB", "D", "LED", "JP", "TP", "H", "SW", "J", "Y", "X", "F", "Q", "BT")
GENERIC_LIBS = ("Device:", "power:", "Connector", "Switch:", "Jumper:", "Mechanical:", "Diode:", "LED:", "Crystal", "Oscillator")

def prefix(ref): return re.match(r"[A-Za-z#]+", ref).group(0)

class Issues:
    def __init__(s): s.items = []
    def add(s, severity, category, msg, where, x=None, y=None, refs=(), source="rule", sheet=None, layer=None, fix=None):
        s.items.append({"severity": severity, "category": category, "message": msg, "where": where, "x": x, "y": y,
                        "refs": list(refs), "source": source, "sheet": sheet, "layer": layer, "suggestion": fix})

def run_erc(pj, I, syms):
    tmp = edaenv.work_tmp(); out = tmp / "erc.json"
    edaenv.run_cli(["sch", "erc", "--format", "json", "--severity-all", "-o", str(out), str(pj["sch"])], check=False)
    if not out.exists(): I.add("error", "tool", "ERC did not run", "schematic"); return
    d = json.loads(out.read_text())
    pos_all = [i["pos"] for sh in d.get("sheets", []) for v in sh["violations"] for i in v.get("items", []) if "pos" in i]
    # KiCad 9.0.x ERC JSON writes positions /100 although it says mm -> detect and fix
    scale = 100.0 if pos_all and max(max(p["x"], p["y"]) for p in pos_all) < 10 else 1.0
    lib_missing = []
    for sh in d.get("sheets", []):
        for v in sh["violations"]:
            if v["type"] in ("lib_symbol_issues", "footprint_link_issues") and ("library" in v["description"].lower()):
                lib_missing.append(v); continue
            it = v.get("items", [{}]); p = it[0].get("pos", {})
            refs = re.findall(r"Symbol (\S+)", " ".join(i.get("description", "") for i in it))
            I.add("error" if v["severity"] == "error" else "warning", f"erc:{v['type']}",
                  v["description"] + " — " + "; ".join(i.get("description", "") for i in it), "schematic",
                  p.get("x", 0) * scale, p.get("y", 0) * scale, refs, "erc", sheet=sh.get("path"))
    if lib_missing:
        I.add("info", "env", f"{len(lib_missing)} symbols/footprints reference libraries this KiCad install does not have configured "
              "(library-table issue, not a design error).", "schematic", source="erc")

def ground(n): return bool(GND_RX.search(n or ""))
def power(net):
    if ground(net["name"]): return False
    if PWR_RX.search(net["name"] or ""): return True
    return any(nd["pintype"] == "power_out" for nd in net["nodes"])

def schematic_rules(pj, nl, I, syms):
    comps, nets = nl["components"], nl["nets"]
    net_of = {}; by_net = {}
    for n in nets:
        by_net[n["name"]] = n
        for nd in n["nodes"]: net_of[(nd["ref"], nd["pin"])] = n["name"]
    def two_pin_other(ref, netname):
        pins = [p for (r, p), nn in net_of.items() if r == ref]
        others = [net_of[(ref, p)] for p in pins if net_of[(ref, p)] != netname]
        return others[0] if others else None
    def has_part_to(netname, pref, pred):
        for nd in by_net[netname]["nodes"]:
            if prefix(nd["ref"]) == pref:
                o = two_pin_other(nd["ref"], netname)
                if o and pred(o): return nd["ref"]
        return None
    def at(ref, pin=None):
        s = syms.get(ref) or {}
        if pin and pin in s.get("pins", {}): return s["pins"][pin]
        return (s.get("x"), s.get("y"))
    is_gnd = lambda nn: ground(nn)
    is_pwr = lambda nn: nn in by_net and power(by_net[nn])
    # R1 decoupling on every IC supply pin; VCAP-style pins need a cap to ground
    for n in nets:
        for nd in n["nodes"]:
            if prefix(nd["ref"]) not in ("U", "IC"): continue
            fn = nd["pinfunction"].upper()
            supply = nd["pintype"] == "power_in" and not ground(n["name"]) and not ground(fn)
            vcap = "CAP" in fn and nd["pintype"] in ("power_out", "passive", "power_in")
            if (supply or vcap) and not has_part_to(n["name"], "C", is_gnd):
                x, y = at(nd["ref"], nd["pin"])
                I.add("warning", "decoupling", f"{nd['ref']} pin {nd['pin']} ({nd['pinfunction']}) on net {n['name']} has no capacitor to ground",
                      "schematic", x, y, [nd["ref"]], fix="Add a 100 nF (plus bulk) capacitor from this supply pin to GND, placed close to the pin.")
    # R2 I2C pull-ups, R3 open-drain pull-ups
    for n in nets:
        name = n["name"] or ""
        tokens = lambda f: set(t.upper() for t in re.split(r"[/_\s]", f) if t)
        i2c = re.search(r"(^|[/_])(I2C\d*_)?(SCL|SDA)\d*$", name, re.I) or \
              any(tokens(nd["pinfunction"]) & {"SCL", "SDA"} for nd in n["nodes"])
        od = [nd for nd in n["nodes"] if nd["pintype"] in ("open_collector", "open_emitter")]
        # MCU reset pins have an internal pull-up
        if od and any(re.fullmatch(r"N?RST|NRESET|~?\{?RESET\}?|MCLR", nd["pinfunction"], re.I) and prefix(nd["ref"]) in ("U", "IC") for nd in n["nodes"]): od = []
        if (i2c or od) and not has_part_to(name, "R", is_pwr) and len(n["nodes"]) > 1:
            nd = (od or n["nodes"])[0]; x, y = at(nd["ref"], nd["pin"])
            I.add("error" if i2c else "warning", "pullup", f"Net {name} ({'I2C' if i2c else 'open-drain'}) has no pull-up resistor to a supply",
                  "schematic", x, y, [nd["ref"]], fix="Add a pull-up (2.2k-10k for I2C) to the bus supply.")
    # R4 crystals
    for ref, c in comps.items():
        if prefix(ref) not in ("Y", "X") or "OSC" in c["value"].upper(): continue
        pins = [(p, nn) for (r, p), nn in net_of.items() if r == ref and not ground(nn)]
        for p, nn in pins:
            if not has_part_to(nn, "C", is_gnd):
                x, y = at(ref, p); I.add("warning", "crystal", f"{ref} pin {p} (net {nn}) has no load capacitor to ground", "schematic", x, y, [ref],
                                         fix="Add load caps: C = 2*(CL - Cstray), Cstray ~3-5 pF.")
            if not any(prefix(nd["ref"]) in ("U", "IC") for nd in by_net[nn]["nodes"]):
                x, y = at(ref, p); I.add("error", "crystal", f"{ref} pin {p} is not connected to any IC", "schematic", x, y, [ref])
    # R5 symbol vs value mismatch (pinout risk), R6 missing footprint
    for ref, c in comps.items():
        if ref.startswith("#"): continue
        if not c["footprint"]:
            x, y = at(ref); I.add("error", "footprint", f"{ref} ({c['value']}) has no footprint assigned", "schematic", x, y, [ref])
        val = re.sub(r"[^A-Z0-9]", "", c["value"].upper()); m = re.match(r"[A-Z]{2,}\d{2,}", val)
        libpart = re.sub(r"[^A-Z0-9]", "", c["lib_id"].split(":")[-1].upper())
        if m and not c["lib_id"].startswith(GENERIC_LIBS) and prefix(ref) in ("U", "IC", "Q") and m.group(0) not in libpart:
            x, y = at(ref); I.add("warning", "symbol_mismatch",
                f"{ref}: value '{c['value']}' but symbol is '{c['lib_id']}' — check the pinout against the {c['value']} datasheet",
                "schematic", x, y, [ref], fix="Use the matching symbol or confirm pin numbers/names are identical.")
    # R7 nets that reach only one pin (label typo / dangling net), ignoring auto 'unconnected-' nets
    for n in nets:
        if len(n["nodes"]) == 1 and not (n["name"] or "").startswith("unconnected-") and not n["name"].startswith("Net-("):
            nd = n["nodes"][0]
            if nd["pintype"] in ("no_connect",): continue
            x, y = at(nd["ref"], nd["pin"])
            I.add("warning", "single_pin_net", f"Net {n['name']} connects to only {nd['ref']} pin {nd['pin']} — label typo or missing wire?",
                  "schematic", x, y, [nd["ref"]])

def pcb_rules(pj, I):
    py = edaenv.pcbnew_python()
    if not py:
        I.add("info", "tool", "pcbnew Python not available: PCB rule checks skipped (DRC still ran)", "pcb"); return
    out = edaenv.work_tmp() / "pcb_rules.json"
    p = subprocess.run([py, "-I", str(Path(__file__).parent / "pcb_rules.py"), str(pj["pcb"]), str(out)], capture_output=True, text=True,
                       env=edaenv.kicad_env(), timeout=600)
    if not out.exists():
        I.add("info", "tool", "PCB rule script failed: " + p.stderr[-400:], "pcb"); return
    for it in json.loads(out.read_text()): I.items.append(it)

def run_drc(pj, I):
    tmp = edaenv.work_tmp(); out = tmp / "drc.json"
    edaenv.run_cli(["pcb", "drc", "--format", "json", "--severity-all", "--schematic-parity", "-o", str(out), str(pj["pcb"])], check=False)
    if not out.exists(): I.add("error", "tool", "DRC did not run", "pcb"); return
    d = json.loads(out.read_text()); lib = 0
    for kind in ("violations", "unconnected_items", "schematic_parity"):
        for v in d.get(kind, []):
            if v["type"] in ("lib_footprint_issues", "lib_footprint_mismatch") and "library" in v["description"].lower(): lib += 1; continue
            it = v.get("items", [{}]); p = it[0].get("pos", {})
            refs = re.findall(r"\bof (\w+)|Footprint (\w+)", " ".join(i.get("description", "") for i in it))
            refs = [a or b for a, b in refs]
            sev = "error" if kind != "violations" or v["severity"] == "error" else v["severity"]
            I.add(sev, f"drc:{v['type']}", v["description"] + " — " + "; ".join(i.get("description", "") for i in it[:2]),
                  "pcb", p.get("x"), p.get("y"), refs, "drc", layer=None)
    if lib: I.add("info", "env", f"{lib} footprints could not be compared with their library (library not configured in this KiCad).", "pcb", source="drc")

def datasheet_notes(pj, I, syms):
    idx = pj["dir"] / "eda_review" / "datasheets" / "index.json"
    if not idx.exists(): return
    for refs, e in json.loads(idx.read_text()).items():
        r0 = refs.split(",")[0]; s = syms.get(r0, {})
        if e["status"] == "needs_web_search":
            I.add("info", "datasheet", f"No verified datasheet yet for {refs} ({e['key']})", "schematic", s.get("x"), s.get("y"), refs.split(","))
        elif e["status"] == "no_part_number" and prefix(r0) in ("U", "IC", "Q", "Y", "J", "D"):
            I.add("info", "bom", f"{refs} has no manufacturer part number ({e['key']})", "schematic", s.get("x"), s.get("y"), refs.split(","),
                  fix="Add an MPN field so the part can be sourced and its datasheet fetched.")

def main():
    ap = argparse.ArgumentParser(); ap.add_argument("project"); ap.add_argument("--out"); ap.add_argument("--no-pcb", action="store_true")
    a = ap.parse_args(); pj = edaenv.find_project(a.project); I = Issues()
    syms = sexpr.all_symbols(pj["sch"]) if pj["sch"] else {}
    if pj["sch"]:
        run_erc(pj, I, syms)
        nl = edaenv.load_netlist(pj["sch"]); schematic_rules(pj, nl, I, syms); datasheet_notes(pj, I, syms)
    if pj["pcb"] and not a.no_pcb:
        run_drc(pj, I); pcb_rules(pj, I)
    order = {"error": 0, "warning": 1, "info": 2}
    I.items.sort(key=lambda i: (order.get(i["severity"], 3), i["where"], i["category"]))
    out = Path(a.out) if a.out else pj["dir"] / "eda_review" / "issues.json"; out.parent.mkdir(parents=True, exist_ok=True)
    # keep findings recorded with add_issue (datasheet cross-check etc.) across re-runs
    try:
        kept = [i for i in json.loads(out.read_text()).get("issues", []) if i.get("source") == "claude"]
    except (OSError, ValueError):
        kept = []
    I.items += sorted(kept, key=lambda i: order.get(i["severity"], 3))
    counters = {}
    for it in I.items:
        letter = it["severity"][0].upper(); counters[letter] = counters.get(letter, 0) + 1
        it["id"] = f"{letter}{counters[letter]}"
    edaenv.dump({"project": str(pj["pro"] or pj["sch"]), "summary": {k: sum(1 for i in I.items if i["severity"] == k) for k in order},
                 "issues": I.items}, out)
    print(json.dumps({k: sum(1 for i in I.items if i["severity"] == k) for k in order}), "->", out)
    for it in I.items:
        loc = f"{it['where']}@({it['x']:.1f},{it['y']:.1f})" if it["x"] is not None else it["where"]
        print(f"{it['id']:4s} {it['category']:22s} {loc:28s} {it['message'][:150]}")

if __name__ == "__main__":
    main()
