"""Build a KiCad project (schematic + PCB) for each board in circuits.py through the kicad MCP library.
usage (with env.sh sourced):  uvx --from mcp-server-kicad python factory.py [name ...]"""
import os
import json, re, sys, traceback
from pathlib import Path
from mcp_server_kicad.project import create_project
from mcp_server_kicad.schematic import place_component, wire_pins_to_net, set_component_property, add_text
import circuits

ROOT = Path(os.environ.get("EDA_RF_BENCH", Path(__file__).resolve().parent / "boards"))
QSYM = {  # MPN -> (symbol, footprint)  pin order follows the real package
 "2N3904": ("Q_NPN_EBC", "Package_TO_SOT_THT:TO-92_Inline"), "2N2222A": ("Q_NPN_EBC", "Package_TO_SOT_THT:TO-92_Inline"),
 "BC547B": ("Q_NPN_CBE", "Package_TO_SOT_THT:TO-92_Inline"), "BFR92A": ("Q_NPN_BEC", "Package_TO_SOT_SMD:SOT-23"),
 "BFR93A": ("Q_NPN_BEC", "Package_TO_SOT_SMD:SOT-23"), "2N5179": ("Q_NPN_EBC", "Package_TO_SOT_THT:TO-39-3"),
 "MPSH10": ("Q_NPN_BEC", "Package_TO_SOT_THT:TO-92_Inline"), "2N3866": ("Q_NPN_EBC", "Package_TO_SOT_THT:TO-39-3"),
 "2N3906": ("Q_PNP_EBC", "Package_TO_SOT_THT:TO-92_Inline"), "2N7000": ("Q_NMOS_SGD", "Package_TO_SOT_THT:TO-92_Inline"),
 "BS170": ("Q_NMOS_DGS", "Package_TO_SOT_THT:TO-92_Inline"), "2N7002": ("Q_NMOS_GSD", "Package_TO_SOT_SMD:SOT-23"),
 "BSS138": ("Q_NMOS_GSD", "Package_TO_SOT_SMD:SOT-23"), "AO3400": ("Q_NMOS_GSD", "Package_TO_SOT_SMD:SOT-23"),
 "BSS84": ("Q_PMOS_GSD", "Package_TO_SOT_SMD:SOT-23"), "AO3401": ("Q_PMOS_GSD", "Package_TO_SOT_SMD:SOT-23"),
 "IRF510": ("Q_NMOS_GDS", "Package_TO_SOT_THT:TO-220-3_Vertical"), "IRLZ44N": ("Q_NMOS_GDS", "Package_TO_SOT_THT:TO-220-3_Vertical"),
}
KIND = {
 "R": ("Device:R", "Resistor_SMD:R_0805_2012Metric"), "C": ("Device:C", "Capacitor_SMD:C_0805_2012Metric"),
 "CE": ("Device:C_Polarized", "Capacitor_SMD:CP_Elec_6.3x5.4"),
 "L": ("Device:L", "Inductor_SMD:L_1210_3225Metric"), "D": ("Device:D", "Diode_SMD:D_SOD-123"),
 "LED": ("Device:LED", "LED_SMD:LED_0805_2012Metric"), "VAR": ("Device:D_Capacitance", "Diode_SMD:D_SOD-323"),
 "Z": ("Device:D_Zener", "Diode_SMD:D_SOD-123"), "Y": ("Device:Crystal", "Crystal:Crystal_HC49-U_Vertical"),
 "T": ("Device:Transformer_1P_1S", "Inductor_THT:L_CommonMode_Toroid_Vertical_L13.0mm_W7.5mm_Px6.00mm_Py5.00mm_PRODTech_PDMCAT1065"),
 "PWR": ("Connector_Generic:Conn_01x02", "Connector_PinHeader_2.54mm:PinHeader_1x02_P2.54mm_Vertical"),
 "HDR2": ("Connector_Generic:Conn_01x02", "Connector_PinHeader_2.54mm:PinHeader_1x02_P2.54mm_Vertical"),
 "COAX": ("Connector:Conn_Coaxial", "Connector_Coaxial:SMA_Amphenol_132134_Vertical"),
}
PINS = {"PWR": {"+": "1", "-": "2"}, "HDR2": {"S": "1", "-": "2"}, "COAX": {"S": "1", "G": "2"},
        "T": {"P1": "1", "P2": "2", "S1": "3", "S2": "4"}, "D": {"K": "1", "A": "2"}, "LED": {"K": "1", "A": "2"},
        "VAR": {"K": "1", "A": "2"}, "Z": {"K": "1", "A": "2"}, "CE": {"+": "1", "-": "2"}}

def parse(b):
    parts = {}
    for chunk in re.split(r"[;\n]", b["parts"]):
        t = chunk.split()
        if not t: continue
        ref, kind, val = t[0], t[1], " ".join(t[2:]) or t[1]
        opt = {}
        if "{" in val: val, o = val.split("{", 1); opt = dict(x.split("=") for x in o.rstrip("}").split(",")); val = val.strip()
        parts[ref] = (kind, val, opt)
    nets = {}
    for line in b["nets"].strip().splitlines():
        if not line.strip(): continue
        n, pins = line.split(":", 1)
        nets[n.strip()] = pins.split()
    return parts, nets

def pin_number(parts, rp):
    ref, p = rp.split(".")
    kind, val, opt = parts[ref]
    if kind == "Q":
        sym = opt.get("sym") or QSYM[val][0]
        order = sym.split("_")[-1]
        return str(order.index(p) + 1)
    return PINS.get(kind, {}).get(p, p)

def build(b):
    d = ROOT / b["name"]; d.mkdir(parents=True, exist_ok=True)
    for f in d.glob(b["name"] + ".kicad_*"): f.unlink()
    print(create_project(str(d), b["name"])[:80])
    sch, pro = str(d / f"{b['name']}.kicad_sch"), str(d / f"{b['name']}.kicad_pro")
    parts, nets = parse(b)
    for i, (ref, (kind, val, opt)) in enumerate(parts.items()):
        x, y = 30 + (i % 9) * 26, 40 + (i // 9) * 30
        if kind == "Q":
            sym, fp = QSYM[val]; sym = "Transistor_BJT:" + (opt.get("sym") or sym) if "NPN" in (opt.get("sym") or sym) or "PNP" in (opt.get("sym") or sym) \
                else "Transistor_FET:" + (opt.get("sym") or sym)
        else:
            sym, fp = KIND[kind]
        place_component(sym, ref, val, x, y, schematic_path=sch, project_path=pro)
        set_component_property(ref, "Footprint", fp, schematic_path=sch)
        if kind in ("Q", "D", "VAR", "Z"):
            set_component_property(ref, "MPN", val, schematic_path=sch)
    for n, pins in nets.items():
        spec = [{"reference": p.split(".")[0], "pin": pin_number(parts, p)} for p in pins]
        r = wire_pins_to_net(spec, n, schematic_path=sch)
        if "rror" in r[:200]: print("  NET", n, r[:300])
    add_text(b["title"], 30, 25, schematic_path=sch)
    return d

if __name__ == "__main__":
    want = set(sys.argv[1:])
    for b in circuits.BOARDS:
        if want and b["name"] not in want: continue
        try:
            build(b); print("built", b["name"])
        except Exception:
            print("FAILED", b["name"]); traceback.print_exc()
