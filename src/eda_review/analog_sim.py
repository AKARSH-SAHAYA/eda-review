#!/usr/bin/env python3
"""Simulate a board WITHOUT a microcontroller (transistor / MOSFET / RF / analog circuits) in ngspice.

The circuit comes straight from the design netlist (KiCad schematic or a netlist imported with intake.py); the test bench
<design>/eda_review/sim/bench.json says how to drive it, written from the datasheets + BOM (by Claude / the bench-builder):

{
 "title": "10 MHz Colpitts oscillator",
 "intent": "what the circuit is supposed to do",
 "ground": ["GND"],                                   # extra ground net names (GND/AGND/... are automatic)
 "supplies": {"VCC": {"net": "VCC", "volts": 9, "rise": 1e-6}},
 "sources":  {"RF_IN": {"net": "RF_IN", "type": "sine", "amp": 0.05, "freq": 10e6, "rs": 50, "ac": 1, "dc": 0}},
             # type sine | pulse (v1, v2, freq, duty, rise) | dc (volts)
 "loads":    {"RF_OUT": {"net": "RF_OUT", "r": 50, "c": 0}},
 "kicks":    [{"net": "TANK", "amp": 1e-3, "width": 5e-9}],
 "extra":    ["R_motor {OUTA} n_m 10", "L_motor n_m {OUTB} 1m"],   # raw SPICE lines, {NET} = node of that net   # oscillators: start from the DC bias ("rise": 0) + kick
 "parts":    {"Y1": {"type": "crystal", "freq": 10e6, "Rm": 20, "Cm": 2e-14, "C0": 5e-12},
              "T1": {"type": "transformer", "Lp": 10e-6, "Ls": 2.5e-6, "k": 0.98},
              "Q1": {"model": "BFR92A"}, "R3": {"value": "2.2k"}, "U1": {"spice": "<subckt instance, pins as {pin}>"}},
 "f0": 10e6, "inductor_q": 50,                       # inductor loss = 2*pi*f0*L/Q unless parts.Lx.rser / .q given
 "model_files": ["models/vendor.lib"],                # relative to the design folder
 "analyses": {"op": true, "tran": {"stop": 20e-6, "step": 1e-9, "start": 10e-6},
              "ac": {"start": 1e5, "stop": 1e9, "points": 40, "source": "RF_IN"}},
 "probes": ["RF_OUT", "VCC"],                         # nets shown on the oscilloscope / spectrum
 "params": [{"name": "vcc", "label": "Supply (V)", "target": "supplies.VCC.volts", "min": 3, "max": 15, "step": 0.5}],
 "expectations": [{"id": "E1", "what": "oscillates at 10 MHz", "fn": "freq", "net": "RF_OUT", "min": 9.5e6, "max": 10.5e6,
                   "source": "f = 1/(2*pi*sqrt(L1*Cs)), L1=1uH Cs=253pF"}],
 "limits": {"Q1": {"vce_max": 15, "source": "BFR92A datasheet: VCEO 15 V"}}
}

usage: analog_sim.py DESIGN [--bench FILE] [--set name=value ...] [--out DIR] [--json]
"""
import argparse, json, math, re, shutil, subprocess, sys, tempfile, copy
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import edaenv

HERE = Path(__file__).resolve().parent
MODELS_LIB = HERE / "spice_models" / "models.lib"
MODELS = json.loads((HERE / "spice_models" / "models.json").read_text())
GND_RX = re.compile(r"^/?(GND|AGND|DGND|GNDA|GNDD|GNDPWR|GNDREF|0|EARTH|CHASSIS|PGND|SGND|RF_GND)$", re.I)
SKIP_PREFIX = ("J", "P", "TP", "H", "MH", "FID", "SW", "CN", "JP", "NT", "LOGO", "#")
SI = {"f": 1e-15, "p": 1e-12, "n": 1e-9, "u": 1e-6, "µ": 1e-6, "m": 1e-3, "k": 1e3, "K": 1e3, "M": 1e6, "G": 1e9, "T": 1e12}


# ------------------------------------------------------------------ values / names
def parse_value(v):
    """'4.7k' '4k7' '100nF' '10uH 1A' '1M' (mega) '2.2 pF' '0R1' -> float; None if not a value."""
    if isinstance(v, (int, float)): return float(v)
    s = str(v).strip().replace("Ω", "").replace("ohm", "").replace("Ohm", "")
    s = s.split()[0] if s.split() and not re.match(r"^[\d.]+\s+[a-zA-Zµ]", s) else s.replace(" ", "")
    m = re.match(r"^([\d.]+)\s*(Meg|meg|MEG)", s)
    if m: return float(m.group(1)) * 1e6
    m = re.match(r"^(\d+)([fpnuµmkKMGTR])(\d+)", s)            # 4k7, 2n2, 0R1
    if m:
        mult = 1.0 if m.group(2) == "R" else SI[m.group(2)]
        return float(f"{m.group(1)}.{m.group(3)}") * mult
    m = re.match(r"^([+-]?[\d.]+(?:[eE][+-]?\d+)?)\s*([fpnuµmkKMGT]?)", s)
    if not m or m.group(1) in (".", ""): return None
    try:
        return float(m.group(1)) * (SI[m.group(2)] if m.group(2) else 1.0)
    except ValueError:
        return None


def node_name(net, grounds):
    n = (net or "").strip()
    if GND_RX.match(n) or n.lstrip("/") in grounds or n in grounds: return "0"
    return "n_" + re.sub(r"[^A-Za-z0-9]+", "_", n.lstrip("/")).strip("_").lower()[:60]


def find_model(name):
    if not name: return None, None
    key = re.sub(r"[^A-Z0-9]", "", str(name).upper())
    for k, m in MODELS.items():
        if k.startswith("_"): continue
        for cand in [k] + m.get("aliases", []):
            c = re.sub(r"[^A-Z0-9]", "", cand.upper())
            if key == c or (len(c) >= 5 and key.startswith(c)):
                return k, m
    return None, None


# ------------------------------------------------------------------ netlist -> deck
def component_pins(nl):
    pins = {}
    for n in nl["nets"]:
        for nd in n["nodes"]:
            pins.setdefault(nd["ref"], {})[str(nd["pin"])] = {"net": n["name"], "fn": (nd.get("pinfunction") or "").strip()}
    return pins


def _pin(pmap, names, fallback=None):
    """node of the pin whose function/name is one of names (B, C, E, G, D, S, K, A); fallback = pin number."""
    for num, p in pmap.items():
        fn = re.sub(r"[^A-Za-z]", "", p["fn"]).upper()
        if fn in names: return p["net"]
    if fallback and fallback in pmap: return pmap[fallback]["net"]
    return None


def build_deck(design, bench, out_dir):
    pj = edaenv.find_project(design) if not isinstance(design, dict) else design
    nl = edaenv.netlist(pj)
    grounds = set(bench.get("ground", []))
    node = lambda net: node_name(net, grounds)
    pins = component_pins(nl)
    parts_cfg = bench.get("parts", {})
    L, warn, devices, used_models = [], [], {}, {}
    model_lib = [str(MODELS_LIB)] + [str((Path(pj["dir"]) / f).resolve()) for f in bench.get("model_files", [])]
    user_models = {}
    for f in model_lib[1:]:
        if Path(f).exists():
            for mm in re.finditer(r"^\s*\.(model|subckt)\s+(\S+)", Path(f).read_text(errors="ignore"), re.I | re.M):
                user_models[mm.group(2).upper()] = mm.group(1).lower()
        else:
            warn.append(f"model file not found: {f}")
    nc = [0]
    def pnode(ref, pinnum):
        pm = pins.get(ref, {})
        if pinnum in pm: return node(pm[pinnum]["net"])
        nc[0] += 1; return f"nc_{ref.lower()}_{pinnum}"

    for ref, c in sorted(nl["components"].items(), key=lambda kv: kv[0]):
        if ref.startswith("#") or c.get("dnp"): continue
        cfg = parts_cfg.get(ref, {})
        pre = re.sub(r"\d+.*$", "", ref).upper()
        pm = pins.get(ref, {})
        lib = (c.get("lib_id") or "").lower()
        val = cfg.get("value", c.get("value", ""))
        mpn = cfg.get("model") or (c.get("fields") or {}).get("MPN") or c.get("value", "")
        if "spice" in cfg:  # raw element / subckt instance supplied by the bench
            line = cfg["spice"]
            for num in pm: line = line.replace("{" + num + "}", pnode(ref, num))
            L.append(line); continue
        if cfg.get("skip") or (pre in SKIP_PREFIX and not cfg) or pre in ("H", "MH", "FID"):
            continue
        nodes = [pnode(ref, k) for k in sorted(pm, key=lambda x: (len(x), x))]
        if pre == "R" or (pre in ("FB",) and not cfg):
            v = parse_value(val) if pre == "R" else 0.05
            if v is None: warn.append(f"{ref}: cannot parse value '{val}'"); continue
            L.append(f"R_{ref} {pnode(ref, '1')} {pnode(ref, '2')} {max(v, 1e-3):.6g}")
        elif pre == "C":
            v = parse_value(val)
            if v is None: warn.append(f"{ref}: cannot parse value '{val}'"); continue
            L.append(f"C_{ref} {pnode(ref, '1')} {pnode(ref, '2')} {v:.6g}")
        elif pre == "L":
            v = parse_value(val)
            if v is None: warn.append(f"{ref}: cannot parse value '{val}'"); continue
            # loss: parts.Lx.rser (ohm) or parts.Lx.q / bench inductor_q (default 50) at bench f0; else DCR-like 0.1 ohm
            q = cfg.get("q", bench.get("inductor_q", 50)); f0 = bench.get("f0")
            rser = cfg.get("rser", (2 * math.pi * float(f0) * v / float(q)) if f0 and q else 0.1)
            mid = f"xl_{ref.lower()}"
            L += [f"L_{ref} {pnode(ref, '1')} {mid} {v:.6g}", f"R_{ref}s {mid} {pnode(ref, '2')} {max(float(rser), 1e-4):.4g}"]
        elif pre in ("Y", "X") or "crystal" in lib or cfg.get("type") == "crystal":
            f0 = cfg.get("freq") or parse_value(re.sub(r"[Hh]z.*", "", str(val)))
            if not f0: warn.append(f"{ref}: crystal frequency unknown - set parts.{ref}.freq"); continue
            Cm, Rm, C0 = cfg.get("Cm", 20e-15), cfg.get("Rm", 25), cfg.get("C0", 5e-12)
            Lm = 1 / ((2 * math.pi * f0) ** 2 * Cm)
            a, b = pnode(ref, "1"), pnode(ref, "2"); m = f"xm_{ref.lower()}"
            L += [f"* {ref} crystal {f0:.6g} Hz (BVD: Rm={Rm} Lm={Lm:.4g} Cm={Cm:.3g} C0={C0:.3g})",
                  f"R_{ref}m {a} {m}a {Rm}", f"L_{ref}m {m}a {m}b {Lm:.6g}", f"C_{ref}m {m}b {b} {Cm:.6g}", f"C_{ref}0 {a} {b} {C0:.6g}"]
            if cfg.get("kick"):  # start-up aid: decaying burst of current at f0 injected into the motional arm (~kick_cycles)
                nk = float(cfg.get("kick_cycles", 50))
                L.append(f"I_{ref}kick {m}a {m}b SIN(0 {float(cfg['kick']):.4g} {f0:.8g} 0 {5 * f0 / nk:.6g})")
        elif pre == "T" or "transformer" in lib or cfg.get("type") == "transformer":
            Lp, Ls, k = cfg.get("Lp"), cfg.get("Ls"), cfg.get("k", 0.98)
            if not (Lp and Ls): warn.append(f"{ref}: transformer needs parts.{ref}.Lp/Ls/k in the bench"); continue
            # Transformer_1P_1S: AA(1) AB(2) primary, SA(3) SB(4) secondary; L_Coupled: 1-2, 3-4
            L += [f"L_{ref}p {pnode(ref, '1')} {pnode(ref, '2')} {parse_value(Lp):.6g}",
                  f"L_{ref}s {pnode(ref, '3')} {pnode(ref, '4')} {parse_value(Ls):.6g}", f"K_{ref} L_{ref}p L_{ref}s {k}"]
        elif pre in ("D", "LED", "CR") or lib.startswith("device:d") or lib.startswith("device:led"):
            name, meta = find_model(mpn)
            if not meta and "led" in lib:
                name, meta = find_model("LED_GREEN" if "green" in val.lower() else "LED_RED")
            if not meta or meta["kind"] != "diode":
                if mpn.upper() in user_models: name, meta = mpn, {"kind": "diode", "fidelity": "user", "ratings": {}}
                else:
                    warn.append(f"{ref}: no SPICE model for diode '{mpn}' - generic 1N4148 used; add the vendor model")
                    name, meta = find_model("1N4148"); meta = dict(meta, fidelity="substitute")
            k_, a_ = _pin(pm, {"K"}, "1"), _pin(pm, {"A"}, "2")
            L.append(f"D_{ref} {node(a_) if a_ else pnode(ref, '2')} {node(k_) if k_ else pnode(ref, '1')} {name}")
            devices[ref] = {"type": "diode", "model": name, "fidelity": meta["fidelity"], "a": node(a_) if a_ else None,
                            "k": node(k_) if k_ else None, "ratings": dict(meta.get("ratings", {}))}
            used_models[ref] = name
        elif pre in ("Q", "M", "T", "TR"):
            name, meta = find_model(mpn)
            if not meta and mpn.upper() in user_models:
                kind = "nmos" if "nmos" in lib else "pmos" if "pmos" in lib else "pnp" if "pnp" in lib else "npn"
                name, meta = mpn, {"kind": kind, "fidelity": "user", "ratings": {}}
            if not meta:
                kind = "nmos" if "nmos" in lib or "_nmos" in lib else "pmos" if "pmos" in lib else "pnp" if "pnp" in lib else "npn"
                sub = {"npn": "2N3904", "pnp": "2N3906", "nmos": "2N7000", "pmos": "BSS84"}[kind]
                warn.append(f"{ref}: no SPICE model for '{mpn}' - simulated as {sub}; results are only indicative. "
                            f"Put the vendor model in model_files.")
                name, meta = find_model(sub); meta = dict(meta, fidelity="substitute")
            kind = meta["kind"]
            if kind in ("npn", "pnp"):
                b, cc, e = _pin(pm, {"B"}), _pin(pm, {"C"}), _pin(pm, {"E"})
                if not (b and cc and e):
                    warn.append(f"{ref}: cannot identify B/C/E pins (pin functions: {[p['fn'] for p in pm.values()]})"); continue
                L.append(f"Q_{ref} {node(cc)} {node(b)} {node(e)} {name}")
                devices[ref] = {"type": kind, "model": name, "fidelity": meta["fidelity"], "c": node(cc), "b": node(b), "e": node(e)}
            else:
                g, d, s = _pin(pm, {"G"}), _pin(pm, {"D"}), _pin(pm, {"S"})
                if not (g and d and s):
                    warn.append(f"{ref}: cannot identify G/D/S pins (pin functions: {[p['fn'] for p in pm.values()]})"); continue
                G, D_, S = node(g), node(d), node(s)
                if meta.get("fidelity") == "user":
                    L.append((f"X_{ref} {D_} {G} {S} {name}") if user_models.get(name.upper()) == "subckt" else f"M_{ref} {D_} {G} {S} {S} {name}")
                else:
                    core = meta["core"]
                    L += [f"M_{ref} {D_} {G} {S} {S} {core} W=1 L=1", f"C_{ref}gs {G} {S} {meta['cgs']:.4g}",
                          f"C_{ref}gd {G} {D_} {meta['cgd']:.4g}",
                          (f"D_{ref}body {S} {D_} {meta['body']}" if kind == "nmos" else f"D_{ref}body {D_} {S} {meta['body']}")]
                devices[ref] = {"type": kind, "model": name, "fidelity": meta["fidelity"], "d": D_, "g": G, "s": S}
            devices[ref]["ratings"] = dict(meta.get("ratings", {}))
            used_models[ref] = name
        elif pre in ("U", "IC", "A"):
            warn.append(f"{ref} ({val}): integrated circuit without a SPICE model - not simulated. Give parts.{ref}.spice "
                        "(subckt instance) or the board is simulated without it.")
        elif pre not in SKIP_PREFIX:
            warn.append(f"{ref} ({val}): unknown part type - not simulated")

    # stimuli
    extra_nodes = {node(m) for l in bench.get("extra", []) for m in re.findall(r"\{([^}]+)\}", l)}
    nodes_used = {n for l in L if not l.startswith("*") for n in l.split()[1:4]} | extra_nodes
    for name, s in bench.get("supplies", {}).items():
        n = node(s["net"]); v = float(s["volts"]); rise = s.get("rise", 1e-6)
        L.append(f"V_{_id(name)} {n} 0 DC {v:.6g}" + (f" PWL(0 0 {rise:.4g} {v:.6g})" if rise else ""))
        if n not in nodes_used: warn.append(f"supply {name}: net '{s['net']}' is not connected to any simulated part")
    for kind in ("sources", "loads"):
        for name, s in bench.get(kind, {}).items():
            if node(s["net"]) not in nodes_used and node(s["net"]) != "0":
                warn.append(f"{kind[:-1]} {name}: net '{s['net']}' is not connected to any simulated part (typo in the net name?)")
    for name, s in bench.get("sources", {}).items():
        n = node(s["net"]); t = s.get("type", "sine"); rs = s.get("rs", 0); sid = _id(name)
        src = f"n_src_{sid}" if rs else n
        ac = f" AC {s['ac']}" if s.get("ac") is not None else ""
        if t == "sine":
            spec = f"DC {s.get('dc', 0)}{ac} SIN({s.get('dc', 0)} {s['amp']} {s['freq']} {s.get('delay', 0)})"
        elif t == "pulse":
            per = 1 / float(s["freq"]); duty = s.get("duty", 0.5); tr = s.get("rise", per / 100)
            spec = f"DC {s.get('v1', 0)}{ac} PULSE({s.get('v1', 0)} {s['v2']} {s.get('delay', 0)} {tr:.4g} {tr:.4g} {duty * per - tr:.6g} {per:.6g})"
        elif t == "am":
            spec = f"DC 0{ac} AM({s['amp']} {s.get('offset', 1)} {s['fmod']} {s['freq']} 0)"
        elif t == "sffm":
            spec = f"DC 0{ac} SFFM(0 {s['amp']} {s['freq']} {s.get('mdi', 5)} {s['fmod']})"
        else:
            spec = f"DC {s.get('volts', 0)}{ac}"
        L.append(f"V_{sid} {src} 0 {spec}")
        if rs: L.append(f"R_{sid}s {src} {n} {rs}")
    for name, ld in bench.get("loads", {}).items():
        n = node(ld["net"]); lid = _id(name)
        if ld.get("r"): L.append(f"R_{lid}load {n} 0 {parse_value(ld['r']):.6g}")
        if ld.get("c"): L.append(f"C_{lid}load {n} 0 {parse_value(ld['c']):.6g}")
        if ld.get("i"): L.append(f"I_{lid}load {n} 0 DC {parse_value(ld['i']):.6g}")

    for line in bench.get("extra", []):  # raw SPICE lines; {NET} -> node of that net (differential loads, bias tees, ...)
        L.append(re.sub(r"\{([^}]+)\}", lambda m: node(m.group(1)), line))
    for i, k in enumerate(bench.get("kicks", [])):  # start-up kick for oscillators (current pulse into a node)
        w = float(k.get("width", 5e-9))
        L.append(f"I_kick{i} 0 {node(k['net'])} PULSE(0 {float(k.get('amp', 1e-3)):.4g} {float(k.get('t', 0)):.4g} 1e-10 1e-10 {w:.4g} 1)")
    # merge datasheet limits from the bench (they override bundled ratings)
    for ref, lim in bench.get("limits", {}).items():
        if ref in devices: devices[ref]["ratings"].update({k: v for k, v in lim.items() if k != "source"}); devices[ref]["limit_source"] = lim.get("source")
    return {"elements": L, "warnings": warn, "devices": devices, "models": used_models, "model_files": model_lib, "nl": nl,
            "node": node, "pj": pj}


def _id(s):
    return re.sub(r"[^A-Za-z0-9]", "_", str(s)).lower()


def write_deck(b, bench, out_dir):
    an = bench.get("analyses", {"op": True})
    node = b["node"]
    probes = [node(p) for p in bench.get("probes", [])]
    devv = []
    for ref, d in b["devices"].items():
        if d["type"] in ("npn", "pnp"): devv += [f"@q_{ref.lower()}[ic]", f"@q_{ref.lower()}[ib]"]
        elif d["type"] in ("nmos", "pmos") and d["fidelity"] != "user": devv += [f"@m_{ref.lower()}[id]"]
        elif d["type"] == "diode": devv += [f"@d_{ref.lower()}[id]"]
    supplies = [f"v_{_id(n)}#branch" for n in bench.get("supplies", {})]
    term_nodes = sorted({v for d in b["devices"].values() for k, v in d.items() if k in ("b", "c", "e", "g", "d", "s", "a", "k") and v and v != "0"})
    load_nodes = [node(l["net"]) for l in bench.get("loads", {}).values()]
    src_nodes = [node(s["net"]) for s in bench.get("sources", {}).values()]
    sup_nodes = [node(s["net"]) for s in bench.get("supplies", {}).values()]
    vec_nodes = sorted(set(probes + term_nodes + load_nodes + src_nodes + sup_nodes) - {"0"})
    vecs = [f"v({n})" for n in vec_nodes] + devv + supplies
    # gear is robust for hard-switching circuits but numerically damps high-Q resonators (a crystal at Q~30k never
    # sustains under it) -> trapezoidal whenever a crystal is on the bench, unless the bench says otherwise
    has_xtal = any(isinstance(c, dict) and c.get("type") == "crystal" for c in bench.get("parts", {}).values())
    method = bench.get("method") or ("trap" if has_xtal else "gear")
    lines = [f"* {bench.get('title', 'eda-review analog bench')}", f".option rshunt=1e12 gmin=1e-12 reltol=1e-3 itl4=200 method={method}"]
    lines += [f".include {f}" for f in b["model_files"] if Path(f).exists()]
    lines += b["elements"]
    ctl = [".control", "set filetype=ascii", "set noaskquit", f"save {' '.join(['all'] + devv)}"]
    o = out_dir
    if an.get("op", True):
        ctl += ["op", f"write {o}/op.raw all {' '.join(devv)}"]
    if an.get("tran"):
        t = an["tran"]; stop = float(t["stop"]); step = float(t.get("step", stop / 5000)); start = float(t.get("start", 0))
        if (stop - start) / step > 400000: step = (stop - start) / 400000
        ctl += [f"tran {step:.4g} {stop:.4g} 0 {min(step, stop / 200):.4g}" + (" uic" if t.get("uic") else ""),
                f"linearize {' '.join(vecs)}", f"write {o}/tran.raw {' '.join(vecs)}"]
    if an.get("ac"):
        a = an["ac"]
        ctl += [f"ac dec {int(a.get('points', 40))} {float(a['start']):.4g} {float(a['stop']):.4g}",
                f"write {o}/ac.raw {' '.join(f'v({n})' for n in vec_nodes)}"]
    if an.get("dc"):
        d = an["dc"]; ctl += [f"dc v_{_id(d['source'])} {d['start']} {d['stop']} {d['step']}", f"write {o}/dc.raw {' '.join(vecs)}"]
    ctl += ["quit", ".endc", ".end"]
    deck = "\n".join(lines + ctl) + "\n"
    (Path(o) / "deck.cir").write_text(deck)
    return deck, vec_nodes


# ------------------------------------------------------------------ raw files
def read_raw(path):
    """ngspice ASCII raw -> {'name':..., 'vars':[...], 'data': {var: list}} (complex as (re, im))."""
    t = Path(path).read_text(errors="ignore").splitlines()
    i = 0; plots = []
    while i < len(t):
        if t[i].startswith("Plotname:"):
            name = t[i].split(":", 1)[1].strip(); flags = ""; nv = npnt = 0; vars_ = []
            while not t[i].startswith("Variables:"):
                if t[i].startswith("Flags:"): flags = t[i]
                if t[i].startswith("No. Variables:"): nv = int(t[i].split(":")[1])
                if t[i].startswith("No. Points:"): npnt = int(t[i].split(":")[1])
                i += 1
            i += 1
            for _ in range(nv):
                vn = t[i].split()[1].lower()
                m = re.match(r"^i\((.+)\)$", vn)
                if m: vn = m.group(1) if m.group(1).startswith("@") else m.group(1) + "#branch"
                vars_.append(vn); i += 1
            i += 1  # Values:
            cplx = "complex" in flags
            vals = [[] for _ in vars_]; k = 0
            tok = []
            while len(tok) < npnt * (nv + 1) and i < len(t) and not t[i].startswith("Title:"):
                tok += t[i].split(); i += 1
            for p in range(npnt):
                base = p * (nv + 1)
                for v in range(nv):
                    s = tok[base + 1 + v]
                    if cplx:
                        re_, im_ = s.split(","); vals[v].append((float(re_), float(im_)))
                    else:
                        vals[v].append(float(s))
            plots.append({"name": name, "vars": vars_, "data": dict(zip(vars_, vals))})
        else:
            i += 1
    return plots


# ------------------------------------------------------------------ analysis helpers
def _steady(t, v, start):
    import numpy as np
    t = np.asarray(t); v = np.asarray(v); m = t >= start
    return (t[m], v[m]) if m.sum() > 16 else (t[len(t) // 2:], v[len(v) // 2:])


def sig_freq(t, v):
    import numpy as np
    v = np.asarray(v) - np.mean(v)
    if np.ptp(v) < 1e-4: return 0.0
    s = np.signbit(v); idx = np.where(s[:-1] & ~s[1:])[0]
    if len(idx) < 3:
        return 0.0
    tc = [t[i] - v[i] * (t[i + 1] - t[i]) / (v[i + 1] - v[i]) for i in idx]
    return float((len(tc) - 1) / (tc[-1] - tc[0]))


def spectrum(t, v, fmax=None):
    import numpy as np
    t = np.asarray(t); v = np.asarray(v, dtype=float)
    if len(v) < 32: return [], []
    dt = (t[-1] - t[0]) / (len(t) - 1)
    w = np.hanning(len(v)); V = np.fft.rfft((v - v.mean()) * w) * 2 / w.sum()
    f = np.fft.rfftfreq(len(v), dt)
    db = 20 * np.log10(np.abs(V) / math.sqrt(2) + 1e-12)   # dBV rms
    if fmax: keep = f <= fmax; f, db = f[keep], db[keep]
    return f, db


def harmonic_dbc(t, v, n):
    import numpy as np
    f0 = sig_freq(t, v)
    if not f0: return None
    f, db = spectrum(t, v)
    pick = lambda fx: float(np.max(db[(f > fx * 0.9) & (f < fx * 1.1)])) if np.any((f > fx * 0.9) & (f < fx * 1.1)) else None
    a1, an = pick(f0), pick(n * f0)
    return None if a1 is None or an is None else an - a1


def decimate(t, ys, n=3000):
    """min/max decimation so RF carriers still show their envelope."""
    import numpy as np
    t = np.asarray(t)
    if len(t) <= n: return t.tolist(), {k: np.asarray(v).tolist() for k, v in ys.items()}
    b = len(t) // (n // 2)
    m = (len(t) // b) * b
    tt = np.repeat(t[:m].reshape(-1, b)[:, 0], 2)
    out = {}
    for k, v in ys.items():
        a = np.asarray(v)[:m].reshape(-1, b)
        out[k] = np.column_stack([a.min(1), a.max(1)]).ravel().tolist()
    return tt.tolist(), out


# ------------------------------------------------------------------ run
def run(design, bench, out_dir=None, params=None, keep_raw=False):
    import numpy as np
    bench = apply_params(bench, params or {})
    pj = edaenv.find_project(design)
    out = Path(out_dir) if out_dir else Path(pj["dir"]) / "eda_review" / "sim" / "analog"
    out.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix="eda_analog_", dir=str(edaenv.work_tmp())))
    b = build_deck(pj, bench, tmp)
    deck, vec_nodes = write_deck(b, bench, tmp)
    exe = shutil.which("ngspice")
    res = {"title": bench.get("title") or Path(str(design)).name, "warnings": list(b["warnings"]), "devices": {}, "measures": [], "limits": [], "errors": [],
           "models": {r: {"model": d["model"], "fidelity": d["fidelity"]} for r, d in b["devices"].items()}}
    if not exe:
        res["errors"].append("ngspice not installed (apt install ngspice / brew install ngspice)"); return res
    try:
        p = subprocess.run([exe, "-b", str(tmp / "deck.cir")], capture_output=True, text=True, timeout=bench.get("timeout", 240), cwd=tmp)
        log = p.stdout + p.stderr
    except subprocess.TimeoutExpired:
        log = "TIMEOUT"; res["errors"].append(f"ngspice took longer than {bench.get('timeout', 240)} s - shorten tran.stop or raise tran.step")
    (out / "deck.cir").write_text(deck); (out / "ngspice.log").write_text(log)
    for l in log.splitlines():
        if re.search(r"(?i)\berror\b|singular matrix|timestep too small|no convergence|unknown model|could not find", l) and "warning" not in l.lower():
            res["errors"].append(l.strip())
    res["errors"] = list(dict.fromkeys(res["errors"]))[:20]
    node = b["node"]; inv = {}
    for net in {n["name"] for n in b["nl"]["nets"]}:
        inv.setdefault(node(net), net.lstrip("/"))
    label = lambda n: inv.get(n, n)

    # ---- operating point
    if (tmp / "op.raw").exists():
        op = read_raw(tmp / "op.raw")[0]["data"]
        V = {k[2:-1]: v[0] for k, v in op.items() if k.startswith("v(")}
        V.update({k: v[0] for k, v in op.items() if not k.startswith(("v(", "@", "i(")) and "#" not in k})
        V["0"] = 0.0
        res["op"] = {label(k): round(v, 6) for k, v in V.items() if k != "0" and not k.startswith(("nc_", "n_src_", "xm_", "xl_")) and "#" not in k}
        for ref, d in b["devices"].items():
            g = lambda n: V.get(n, 0.0)
            r = ref.lower(); info = {"model": d["model"], "fidelity": d["fidelity"]}
            if d["type"] in ("npn", "pnp"):
                sgn = 1 if d["type"] == "npn" else -1
                ic = op.get(f"@q_{r}[ic]", [0])[0]; ib = op.get(f"@q_{r}[ib]", [0])[0]
                vbe, vce, vbc = sgn * (g(d["b"]) - g(d["e"])), sgn * (g(d["c"]) - g(d["e"])), sgn * (g(d["b"]) - g(d["c"]))
                region = "cut-off" if vbe < 0.45 else ("saturation" if vbc > 0.45 or vce < 0.2 else "active")
                info.update(ic=ic, ib=ib, vbe=vbe, vce=vce, region=region, pd=abs(vce * ic) + abs(vbe * ib), beta=(ic / ib if abs(ib) > 1e-12 else None))
            elif d["type"] in ("nmos", "pmos"):
                sgn = 1 if d["type"] == "nmos" else -1
                idd = op.get(f"@m_{r}[id]", [0])[0]
                vgs, vds = sgn * (g(d["g"]) - g(d["s"])), sgn * (g(d["d"]) - g(d["s"]))
                vth = abs(_core_vto(d["model"]))
                region = "off" if vgs < vth else ("triode (switch on)" if vds < vgs - vth else "saturation")
                info.update(id=idd, vgs=vgs, vds=vds, region=region, pd=abs(vds * idd), vth=vth)
            elif d["type"] == "diode":
                idd = op.get(f"@d_{r}[id]", [0])[0]
                info.update(id=idd, vf=g(d["a"]) - g(d["k"]))
            res["devices"][ref] = {k: (round(v, 9) if isinstance(v, float) else v) for k, v in info.items()}
        res["supply_current"] = {n: -op.get(f"v_{_id(n)}#branch", [0])[0] for n in bench.get("supplies", {})}

    # ---- transient
    tran = read_raw(tmp / "tran.raw")[0]["data"] if (tmp / "tran.raw").exists() else None
    if tran:
        t = np.asarray(tran.get("time") or next(iter(tran.values())))
        start = float(bench.get("analyses", {}).get("tran", {}).get("start", t[-1] / 2))
        get = lambda n: np.asarray(tran.get(f"v({n})", tran.get(n, np.zeros(len(t)))), dtype=float) if n != "0" else np.zeros(len(t))
        res["tran"] = {"start": start, "stop": float(t[-1])}
        probes = [p for p in bench.get("probes", []) if node(p) != "0"]
        ts, tt = _steady(t, t, start)
        sel = t >= ts[0]
        tr_d, wav = decimate(t, {p: get(node(p)) for p in probes})
        res["tran"]["time"], res["tran"]["v"] = tr_d, wav
        # "triggered" view: the last ~6 periods at full resolution, starting at a rising zero crossing of the first probe
        f_dom = next((sig_freq(t[sel], get(node(p))[sel]) for p in probes if sig_freq(t[sel], get(node(p))[sel]) > 0), 0)
        if f_dom and len(t) > 10:
            span = min(6 / f_dom, t[-1] - t[0]); zs = t >= t[-1] - span
            if probes:
                v0 = get(node(probes[0])); mu = v0[sel].mean()
                idx = np.where((v0[:-1] < mu) & (v0[1:] >= mu) & (t[:-1] >= t[-1] - span - 1.5 / f_dom))[0]
                if len(idx): zs = (t >= t[idx[0]]) & (t <= t[idx[0]] + span)
            zt, zv = decimate(t[zs], {p: get(node(p))[zs] for p in probes}, 2400)
            res["tran"]["zoom"] = {"time": zt, "v": zv, "f": f_dom}
        res["tran"]["steady"] = {}
        for p in probes:
            v = get(node(p))[sel]; f0 = sig_freq(t[sel], v)
            q = max(len(v) // 4, 2)
            trend = float(np.ptp(v[-q:]) / np.ptp(v[:q])) if np.ptp(v[:q]) > 1e-9 else None   # >1 growing, <1 decaying
            res["tran"]["steady"][p] = {"vavg": float(v.mean()), "vpp": float(np.ptp(v)), "vrms_ac": float(np.std(v)), "freq": f0,
                                        "vmax": float(v.max()), "vmin": float(v.min()), "env_trend": trend}
        # spectra
        res["spectrum"] = {}
        for p in probes:
            f, db = spectrum(t[sel], get(node(p))[sel])
            if len(f):
                f0 = res["tran"]["steady"][p]["freq"]
                fsrc = max([float(x.get("freq", 0) or 0) for x in bench.get("sources", {}).values()] + [float(bench.get("f0", 0) or 0), f0])
                fmax = min(f[-1], 6 * fsrc) if fsrc else f[-1]
                k = f <= fmax; fd, dd = f[k], db[k]
                if len(fd) > 4000:
                    s = len(fd) // 2000; m = (len(fd) // s) * s
                    fd, dd = fd[:m].reshape(-1, s)[:, 0], dd[:m].reshape(-1, s).max(1)
                res["spectrum"][p] = {"f": fd.tolist(), "dbv": np.round(dd, 2).tolist()}
        # supply power / load power
        res["power"] = {}
        tsupply = 0.0
        for n, s in bench.get("supplies", {}).items():
            i = -np.asarray(tran.get(f"v_{_id(n)}#branch", np.zeros(len(t))))[sel]
            pw = float(np.mean(i * get(node(s["net"]))[sel])); tsupply += pw
            res["power"][f"supply {n}"] = {"avg_w": pw, "avg_a": float(i.mean()), "peak_a": float(np.max(np.abs(i)))}
        for n, ld in bench.get("loads", {}).items():
            if ld.get("r"):
                v = get(node(ld["net"]))[sel]; r = parse_value(ld["r"])
                pac = float(np.var(v) / r); res["power"][f"load {n}"] = {"ac_w": pac, "ac_dbm": 10 * math.log10(pac / 1e-3 + 1e-30),
                                                                         "total_w": float(np.mean(v ** 2) / r)}
        res["power"]["_supply_total_w"] = tsupply
        # stress vs ratings over the whole transient (start-up included)
        for ref, d in b["devices"].items():
            rt = d.get("ratings", {}); r = ref.lower(); rows = []
            if d["type"] in ("npn", "pnp"):
                ic = np.asarray(tran.get(f"@q_{r}[ic]", np.zeros(len(t)))); ib = np.asarray(tran.get(f"@q_{r}[ib]", np.zeros(len(t))))
                vce = get(d["c"]) - get(d["e"]); vcb = get(d["c"]) - get(d["b"]); veb = get(d["e"]) - get(d["b"])
                sgn = 1 if d["type"] == "npn" else -1
                pd = float(np.mean((vce * ic + (get(d["b"]) - get(d["e"])) * ib)[sel]))
                rows = [("vce_max", float(np.max(sgn * vce)), "V"), ("vcb_max", float(np.max(sgn * vcb)), "V"),
                        ("veb_max", float(np.max(sgn * veb)), "V"), ("ic_max", float(np.sqrt(np.mean(ic[sel] ** 2))), "A (rms)"),
                        ("icm_max", float(np.max(np.abs(ic))), "A (peak)"), ("pd_max", abs(pd), "W")]
            elif d["type"] in ("nmos", "pmos"):
                idd = np.asarray(tran.get(f"@m_{r}[id]", np.zeros(len(t)))); sgn = 1 if d["type"] == "nmos" else -1
                vds = sgn * (get(d["d"]) - get(d["s"])); vgs = get(d["g"]) - get(d["s"])
                pd = float(np.mean(((get(d["d"]) - get(d["s"])) * idd)[sel]))
                rows = [("vds_max", float(np.max(vds)), "V"), ("vgs_max", float(np.max(np.abs(vgs))), "V"),
                        ("id_max", float(np.sqrt(np.mean(idd[sel] ** 2))), "A (rms)"), ("idm_max", float(np.max(np.abs(idd))), "A (peak)"),
                        ("pd_max", abs(pd), "W")]
            elif d["type"] == "diode":
                idd = np.asarray(tran.get(f"@d_{r}[id]", np.zeros(len(t)))); vr = get(d["k"]) - get(d["a"])
                rows = [("vr_max", float(np.max(vr)), "V"), ("if_max", float(np.mean(np.clip(idd[sel], 0, None))), "A (avg)"),
                        ("ifsm_max", float(np.max(idd)), "A (peak)")]
                if "pd_max" in rt: rows.append(("pd_max", float(np.mean((-vr * idd)[sel])), "W"))
            for key, val, unit in rows:
                lim = rt.get(key)
                if lim is None: continue
                pct = 100 * val / lim if lim else 0
                res["limits"].append({"ref": ref, "param": key, "value": val, "limit": lim, "unit": unit, "pct": round(pct, 1),
                                      "status": "FAIL" if pct > 100 else "WARN" if pct > 80 else "ok",
                                      "source": d.get("limit_source") or f"bundled {d['model']} ratings ({MODELS.get(d['model'], {}).get('source', '')})"})
    # ---- AC
    if (tmp / "ac.raw").exists():
        ac = read_raw(tmp / "ac.raw")[0]["data"]
        f = [x[0] for x in ac.get("frequency", [])]
        res["ac"] = {"f": f, "nets": {}}
        for p in bench.get("probes", []) + [s["net"] for s in bench.get("sources", {}).values()]:
            n = node(p)
            if f"v({n})" in ac:
                z = [complex(*x) for x in ac[f"v({n})"]]
                res["ac"]["nets"][p] = {"db": [round(20 * math.log10(abs(c) + 1e-15), 3) for c in z],
                                        "deg": [round(math.degrees(math.atan2(c.imag, c.real)), 2) for c in z]}
    # ---- expectations
    for e in bench.get("expectations", []):
        val = evaluate(e, res, bench)
        ok = None if val is None else ((e.get("min") is None or val >= e["min"]) and (e.get("max") is None or val <= e["max"]))
        res["measures"].append({**{k: e.get(k) for k in ("id", "what", "fn", "net", "ref", "min", "max", "unit", "source")},
                                "value": val, "pass": ok})
    if not keep_raw: shutil.rmtree(tmp, ignore_errors=True)
    res["deck"] = str(out / "deck.cir")
    return res


def _core_vto(model):
    m = re.search(rf"\.model\s+{re.escape(MODELS.get(model, {}).get('core', model))}\s+\w+\(.*?VTO=([-\d.]+)",
                  MODELS_LIB.read_text(), re.S | re.I)
    return float(m.group(1)) if m else 2.0


def evaluate(e, res, bench):
    """Expectation functions. tran: freq vpp vavg vrms vmax vmin env_trend (amplitude last/first quarter of the window:
    ~1 sustained, <1 dying out e.g. a kicked resonator ringing down) harmonic_dbc(n) tone_dbv(f) pload_w pload_dbm psupply_w isupply_a efficiency
    op: vop(net) ic/id/vce/vds/vgs/vbe(ref) region_ok(ref, region) ; ac: gain_db(net,f[,ref_net]) peak_freq(net) bw3db(net)"""
    fn = e.get("fn"); net = e.get("net"); ref = e.get("ref")
    st = res.get("tran", {}).get("steady", {}).get(net or "", {})
    try:
        if fn in ("freq", "vpp", "vavg", "vmax", "vmin", "env_trend"): return st.get(fn)
        if fn == "vrms": return st.get("vrms_ac")
        if fn == "harmonic_dbc":
            sp = res.get("spectrum", {}).get(net)
            f0 = st.get("freq")
            if not sp or not f0: return None
            import numpy as np
            f = np.asarray(sp["f"]); d = np.asarray(sp["dbv"])
            pk = lambda fx: float(d[(f > fx * 0.9) & (f < fx * 1.1)].max()) if np.any((f > fx * 0.9) & (f < fx * 1.1)) else None
            a1, an = pk(f0), pk(e.get("n", 2) * f0)
            return None if a1 is None or an is None else an - a1
        if fn == "tone_dbv":  # level of the spectral line nearest e["f"] (+-bw, default 3 %)
            sp = res.get("spectrum", {}).get(net)
            if not sp: return None
            import numpy as np
            f = np.asarray(sp["f"]); d = np.asarray(sp["dbv"]); ft = float(e["f"]); bw = float(e.get("bw", 0.03)) * ft
            m = (f > ft - bw) & (f < ft + bw)
            return float(d[m].max()) if m.any() else None
        if fn in ("pload_w", "pload_dbm"):
            ld = next((k for k, l in bench.get("loads", {}).items() if l["net"] == net or k == net), None)
            p = res.get("power", {}).get(f"load {ld}") if ld else None
            return None if not p else (p["ac_w"] if fn == "pload_w" else p["ac_dbm"])
        if fn == "psupply_w": return res.get("power", {}).get("_supply_total_w")
        if fn == "isupply_a":
            k = e.get("supply") or next(iter(bench.get("supplies", {})), None)
            return res.get("supply_current", {}).get(k)
        if fn == "efficiency":
            ld = next((k for k, l in bench.get("loads", {}).items() if l["net"] == net or k == net), None)
            p = res.get("power", {}).get(f"load {ld}"); ps = res.get("power", {}).get("_supply_total_w")
            return None if not p or not ps else 100 * p["ac_w"] / ps
        if fn == "vop": return res.get("op", {}).get(net.lstrip("/"))
        if fn in ("ic", "id", "vce", "vds", "vgs", "vbe", "ib", "pd"): return res.get("devices", {}).get(ref, {}).get(fn)
        if fn == "region_ok":
            r = res.get("devices", {}).get(ref, {}).get("region", ""); return 1.0 if e.get("region", "").lower() in r.lower() else 0.0
        if fn in ("gain_db", "peak_freq", "bw3db", "peak_gain_db"):
            ac = res.get("ac");
            if not ac or net not in ac["nets"]: return None
            f = ac["f"]; db = ac["nets"][net]["db"]
            if e.get("ref_net") and e["ref_net"] in ac["nets"]:
                db = [a - b for a, b in zip(db, ac["nets"][e["ref_net"]]["db"])]
            if fn == "gain_db":
                ft = float(e["f"]); i = min(range(len(f)), key=lambda k: abs(math.log(f[k] / ft)))
                return db[i]
            i = max(range(len(db)), key=lambda k: db[k])
            if fn == "peak_freq": return f[i]
            if fn == "peak_gain_db": return db[i]
            top = db[i] - 3; lo = i; hi = i
            while lo > 0 and db[lo] > top: lo -= 1
            while hi < len(db) - 1 and db[hi] > top: hi += 1
            return f[hi] - f[lo]
    except (KeyError, ValueError, TypeError, ZeroDivisionError):
        return None
    return None


def param_defs(bench):
    """Sliders the user always gets: supplies, source amplitude/frequency, loads (unless the bench defines them)."""
    have = {p["target"] for p in bench.get("params", [])}
    out = list(bench.get("params", []))
    for n, s in bench.get("supplies", {}).items():
        t = f"supplies.{n}.volts"
        if t not in have:
            v = float(s["volts"]); out.append({"name": f"sup_{n}", "label": f"{n} supply (V)", "target": t, "min": 0, "max": round(v * 1.6, 2), "step": round(max(v / 40, 0.05), 2), "value": v})
    for n, s in bench.get("sources", {}).items():
        if s.get("type", "sine") in ("sine", "am", "sffm") and f"sources.{n}.amp" not in have:
            a = float(s["amp"]); out.append({"name": f"amp_{n}", "label": f"{n} amplitude (V)", "target": f"sources.{n}.amp", "min": 0, "max": round(a * 4, 6), "step": round(a / 20, 6), "value": a})
        if s.get("freq") and f"sources.{n}.freq" not in have:
            f = float(s["freq"]); out.append({"name": f"f_{n}", "label": f"{n} frequency (Hz)", "target": f"sources.{n}.freq", "min": round(f * 0.5), "max": round(f * 1.5), "step": round(f / 200) or 1, "value": f})
        if s.get("type") == "dc" and f"sources.{n}.volts" not in have:
            v = float(s.get("volts", 0)); out.append({"name": f"dc_{n}", "label": f"{n} (V)", "target": f"sources.{n}.volts", "min": 0, "max": max(5, v * 2), "step": 0.1, "value": v})
    for n, l in bench.get("loads", {}).items():
        if l.get("r") and f"loads.{n}.r" not in have:
            r = parse_value(l["r"]); out.append({"name": f"rl_{n}", "label": f"{n} load (ohm)", "target": f"loads.{n}.r", "min": max(1, r / 10), "max": r * 10, "step": max(1, r / 50), "value": r})
    for p in out:
        if "value" not in p:
            cur = bench
            for k in p["target"].split("."):
                cur = cur.get(k, {}) if isinstance(cur, dict) else {}
            p["value"] = cur if isinstance(cur, (int, float)) else p.get("min", 0)
    return out



def apply_params(bench, params):
    """params: {name: value}; name = a bench/auto slider name (sup_VCC, amp_IN, f_IN, dc_VTUNE, rl_OUT, or bench params[])
    or a dotted bench path (supplies.VCC.volts, parts.R3.value)."""
    b = copy.deepcopy(bench)
    pdefs = {p["name"]: p for p in param_defs(b)}
    for name, val in params.items():
        if name not in pdefs and ("." not in name or name.split(".")[0] not in set(b) | {"parts", "supplies", "sources", "loads", "analyses"}):
            raise SystemExit(f"unknown parameter {name!r}; use one of {sorted(pdefs)} or a dotted bench path like supplies.VCC.volts")
        target = pdefs.get(name, {}).get("target", name)
        keys = target.split(".")
        cur = b
        for k in keys[:-1]:
            cur = cur.setdefault(k, {})
        cur[keys[-1]] = val
    return b


def load_bench(design, bench_path=None):
    pj = edaenv.find_project(design)
    p = Path(bench_path) if bench_path else Path(pj["dir"]) / "eda_review" / "sim" / "bench.json"
    if not p.exists(): raise SystemExit(f"No bench file {p}: write one (see analog_sim.py docstring / bench_template)")
    return json.loads(p.read_text()), p


def summary(res):
    L = [f"== {res.get('title')} =="]
    for e in res.get("errors", []): L.append(f"ERROR  {e}")
    for w in res.get("warnings", []): L.append(f"warn   {w}")
    for r, d in res.get("devices", {}).items():
        if "region" in d:
            extra = (f"Ic={d['ic']*1e3:.3g} mA Vce={d['vce']:.3g} V Vbe={d['vbe']:.3g} V" if "ic" in d
                     else f"Id={d['id']*1e3:.3g} mA Vds={d['vds']:.3g} V Vgs={d['vgs']:.3g} V")
            L.append(f"op     {r:5s} {d['model']:9s} [{d['fidelity']}] {d['region']:18s} {extra}")
    for p, s in res.get("tran", {}).get("steady", {}).items():
        tr = s.get("env_trend")
        L.append(f"tran   {p:12s} f={(s['freq'] or 0)/1e6:.4g} MHz  Vpp={s['vpp']:.4g} V  Vavg={s['vavg']:.4g} V"
                 + (f"  env_trend={tr:.3g}" if tr is not None else ""))
    for k, v in res.get("power", {}).items():
        if not k.startswith("_"): L.append(f"power  {k}: " + ", ".join(f"{a}={b:.4g}" for a, b in v.items()))
    for l in res.get("limits", []):
        if l["status"] != "ok": L.append(f"STRESS {l['ref']} {l['param']} {l['value']:.4g} {l['unit']} = {l['pct']}% of {l['limit']} ({l['status']})")
    ok = sorted((l for l in res.get("limits", []) if l["status"] == "ok"), key=lambda l: -l["pct"])
    if ok: L.append("stress ok (top): " + ", ".join(f"{l['ref']}.{l['param']} {l['pct']}%" for l in ok[:8]))
    if not res.get("limits"): L.append("stress: no datasheet ratings known for these parts - add bench limits{} from the datasheets")
    for m in res.get("measures", []):
        v = m["value"]; vs = "n/a" if v is None else f"{v:.5g}"
        L.append(f"expect {m['id']:4s} {'PASS' if m['pass'] else 'FAIL' if m['pass'] is False else '??? '} {m['what']}: {vs} "
                 f"(min {m.get('min')}, max {m.get('max')})")
    return "\n".join(L)


def describe(design):
    """Compact design description for the bench builder: notes on the schematic, parts (+symbol pin order, MPN, matched
    SPICE model), nets, connectors, and which parts cannot be simulated."""
    pj = edaenv.find_project(design); nl = edaenv.netlist(pj); pins = component_pins(nl)
    notes = []
    if pj.get("sch"):
        import sexpr
        try:
            root = sexpr.parse(Path(pj["sch"]).read_text())
            root = root[0] if root and isinstance(root[0], list) else root
            notes = [t[1] for t in sexpr.find(root, "text") if len(t) > 1 and isinstance(t[1], str)]
        except Exception:  # noqa: BLE001
            notes = []
    parts = []
    for ref, c in sorted(nl["components"].items(), key=lambda kv: (re.sub(r"\d", "", kv[0]), int(re.sub(r"\D", "", kv[0]) or 0))):
        if ref.startswith("#"): continue
        mpn = (c.get("fields") or {}).get("MPN") or ""
        name, meta = find_model(mpn or c.get("value"))
        pm = pins.get(ref, {})
        parts.append({"ref": ref, "value": c.get("value"), "mpn": mpn, "symbol": c.get("lib_id"), "footprint": c.get("footprint"),
                      "pins": {k: f"{v['fn'] or '-'} -> {v['net'].lstrip('/')}" for k, v in sorted(pm.items(), key=lambda kv: (len(kv[0]), kv[0]))},
                      "spice_model": ({"model": name, "fidelity": meta["fidelity"], "bundled_ratings": meta.get("ratings")} if meta else None)})
    return {"design": str(pj["dir"]), "schematic_notes": notes, "parts": parts,
            "nets": {n["name"].lstrip("/"): [f"{d['ref']}.{d['pin']}({d.get('pinfunction') or ''})" for d in n["nodes"]] for n in nl["nets"]},
            "bench_file": str(Path(pj["dir"]) / "eda_review" / "sim" / "bench.json"),
            "bench_format": __doc__.split("usage:")[0].strip()}


def main():
    ap = argparse.ArgumentParser(); ap.add_argument("design"); ap.add_argument("--bench"); ap.add_argument("--out")
    ap.add_argument("--describe", action="store_true", help="print the design description for writing a bench")
    ap.add_argument("--set", action="append", default=[], help="param=value"); ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    if a.describe:
        print(json.dumps(describe(a.design), indent=1)); return
    bench, bp = load_bench(a.design, a.bench)
    params = {k: float(v) if re.match(r"^[-\d.eE+]+$", v) else v for k, v in (s.split("=", 1) for s in a.set)}
    res = run(a.design, bench, a.out, params)
    out = Path(a.out) if a.out else bp.parent / "analog"
    out.mkdir(parents=True, exist_ok=True)
    (out / "results.json").write_text(json.dumps(res))
    print(json.dumps(res)[:200000] if a.json else summary(res) + f"\n-> {out / 'results.json'}")


if __name__ == "__main__":
    main()
