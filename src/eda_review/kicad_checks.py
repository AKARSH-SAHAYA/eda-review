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

def uid(it):
    """Stable identity across re-runs (ids are renumbered)."""
    import hashlib
    return hashlib.sha1(f"{it.get('category')}|{it.get('where')}|{it.get('message')}".encode()).hexdigest()[:10]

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
            it = v.get("items") or [{}]; p = it[0].get("pos", {})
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

def is_regulator(c):
    t = " ".join(str(c.get(k) or "") for k in ("lib_id", "description", "value")).lower()
    return "regulator" in t or bool(re.search(r"\b(ldo|1117|78\d\d|lm317|buck|boost)", t))

def cap_farads(v):
    """'100nF' / '0.1uF' / '4u7' / '10uF 25V' -> farads (None if unknown)."""
    m = re.match(r"\s*(\d+(?:\.\d+)?)\s*([pnuµm])?(\d*)", (v or "").replace(",", "."), re.I)
    if not m: return None
    mult = {"p": 1e-12, "n": 1e-9, "u": 1e-6, "µ": 1e-6, "m": 1e-3}.get((m.group(2) or "").lower())
    if mult is None: return None
    return float(m.group(1) + ("." + m.group(3) if m.group(3) else "")) * mult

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
    # R1b one small (<=1 uF) bypass cap per IC supply pin on each supply net
    for n in nets:
        if ground(n["name"]): continue
        pins = [nd for nd in n["nodes"] if prefix(nd["ref"]) in ("U", "IC") and nd["pintype"] == "power_in"
                and not ground(nd["pinfunction"] or "") and not is_regulator(comps.get(nd["ref"], {}))]
        if len(pins) < 2: continue
        smallc = sorted({nd["ref"] for nd in n["nodes"] if prefix(nd["ref"]) == "C" and is_gnd(two_pin_other(nd["ref"], n["name"]) or "")
                         and (cap_farads(comps.get(nd["ref"], {}).get("value")) or 1) <= 1.01e-6})
        if 0 < len(smallc) < len(pins):
            ics = {}
            for nd in pins: ics.setdefault(nd["ref"], []).append(nd["pin"])
            top = max(ics, key=lambda r: len(ics[r])); x, y = at(top, ics[top][0])
            desc = ", ".join(f"{r} pins {'/'.join(v)}" for r, v in ics.items())
            I.add("warning", "decoupling_count", f"Net {n['name']} feeds {len(pins)} IC supply pins ({desc}) but has only {len(smallc)} "
                  f"bypass capacitor(s) <=1uF ({', '.join(smallc)}) — usually one 100 nF per supply pin", "schematic", x, y, list(ics),
                  fix="Add a 100 nF capacitor per supply pin (check the datasheet's power-supply scheme), each placed at its pin.")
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
        if m and libpart and not c["lib_id"].startswith(GENERIC_LIBS) and prefix(ref) in ("U", "IC", "Q") and m.group(0) not in libpart:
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

def pcb_rules(pj, I, nl=None):
    py = edaenv.pcbnew_python()
    if not py:
        I.add("info", "tool", "pcbnew Python not available: PCB rule checks skipped (DRC still ran)", "pcb"); return
    tmp = edaenv.work_tmp(); out = tmp / "pcb_rules.json"; pt = tmp / "pintypes.json"
    # pin types/values from the schematic (PCBs made by some tools carry no pad pin types)
    pt.write_text(json.dumps({"pins": {f"{nd['ref']}:{nd['pin']}": nd["pintype"] for n in (nl or {}).get("nets", []) for nd in n["nodes"]},
                              "values": {r: c.get("value") for r, c in (nl or {}).get("components", {}).items()},
                              "regulators": [r for r, c in (nl or {}).get("components", {}).items() if is_regulator(c)]}))
    p = subprocess.run([py, "-I", str(Path(__file__).parent / "pcb_rules.py"), str(pj["pcb"]), str(out), str(pt)], capture_output=True, text=True,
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
            it = v.get("items") or [{}]; p = it[0].get("pos", {})
            refs = re.findall(r"\bof (\w+)|Footprint (\w+)", " ".join(i.get("description", "") for i in it))
            refs = [a or b for a, b in refs]
            sev = "error" if kind != "violations" or v["severity"] == "error" else v["severity"]
            where, x, y = "pcb", p.get("x"), p.get("y")
            if x is None:  # e.g. parity "missing footprint": no PCB position -> point at the schematic symbol
                refs = refs or re.findall(r"\b([A-Z]{1,3}\d+)\b", v["description"])
                sy = sexpr.all_symbols(pj["sch"]).get(refs[0]) if refs else None
                if sy: where, x, y = "schematic", sy["x"], sy["y"]
            I.add(sev, f"drc:{v['type']}", v["description"] + " — " + "; ".join(i.get("description", "") for i in it[:2] if i),
                  where, x, y, refs, "drc", layer=None)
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
    ap.add_argument("--no-investigate", action="store_true", help="don't attach datasheet evidence to issues")
    ap.add_argument("--no-fetch", action="store_true", help="don't download missing datasheets while investigating")
    a = ap.parse_args(); pj = edaenv.find_project(a.project); I = Issues()
    syms = sexpr.all_symbols(pj["sch"]) if pj["sch"] else {}
    nl = None
    if pj["sch"] or pj.get("design"):
        if pj["sch"]: run_erc(pj, I, syms)
        else: I.add("info", "env", "No KiCad schematic: ERC skipped; rule checks ran on the imported netlist "
                    "(pin types unknown, so supply/open-drain rules are limited).", "schematic")
        nl = edaenv.netlist(pj); schematic_rules(pj, nl, I, syms); datasheet_notes(pj, I, syms)
    if pj.get("design"):  # BOM / netlist / PDF consistency found by intake.py
        for c in json.loads(Path(pj["design"]).read_text()).get("consistency", []):
            r0 = (c.get("refs") or [None])[0]; s0 = syms.get(r0, {}) if r0 else {}
            I.add(c["severity"], "bom_mismatch", c["message"], "schematic", s0.get("x"), s0.get("y"), c.get("refs") or [],
                  fix="Make the BOM and the schematic agree (same revision), then re-run intake_design.")
    if pj["pcb"] and not a.no_pcb:
        run_drc(pj, I); pcb_rules(pj, I, nl)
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
        it.setdefault("uid", uid(it))
    edaenv.dump({"project": str(pj["pro"] or pj["sch"] or pj.get("design")), "summary": {k: sum(1 for i in I.items if i["severity"] == k) for k in order},
                 "issues": I.items}, out)
    print(json.dumps({k: sum(1 for i in I.items if i["severity"] == k) for k in order}), "->", out)
    for it in I.items:
        loc = f"{it['where']}@({it['x']:.1f},{it['y']:.1f})" if it["x"] is not None else it["where"]
        print(f"{it['id']:4s} {it['category']:22s} {loc:28s} {it['message'][:150]}")
    if not a.no_investigate and not a.out and nl:
        import investigate
        res = investigate.investigate_issues(a.project, min_severity="warning", fetch=not a.no_fetch)
        n_ev = sum(1 for r in res.values() if r["evidence"])
        miss = sorted({f"{m['ref']} ({m['part']})" for r in res.values() for m in r["datasheets_missing"]})
        print(f"datasheet evidence attached to {n_ev}/{len(res)} errors+warnings (field datasheet_evidence; investigate.py for details)"
              + (f"; datasheets still needed (web search): {', '.join(miss)}" if miss else ""))

if __name__ == "__main__":
    main()
