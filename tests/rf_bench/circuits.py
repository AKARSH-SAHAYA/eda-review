"""Test boards: transistor / MOSFET / RF circuits without a microcontroller.
Each: name, title (printed on the schematic), parts, nets, ref bench (reference test bench used to validate the circuit),
fault (None for good boards; else the planted fault = answer key)."""
BOARDS = []
def B(name, title, parts, nets, bench, fault=None, expect=None):
    BOARDS.append(dict(name=name, title=title, parts=parts, nets=nets, bench=bench, fault=fault, expect=expect))

# ---------------- reference bench helpers
def osc(vcc, out, f, rl=50, cycles=300, supply="VCC", vmin=0.05, extra=None, tol=0.1, kick="TANK"):
    stop = cycles / f
    b = {"f0": f, "supplies": {supply: {"net": supply, "volts": vcc, "rise": 0}}, "kicks": [{"net": kick, "amp": 1e-3}] if kick else [],
         "loads": {out: {"net": out, "r": rl}} if rl else {},
         "analyses": {"op": True, "tran": {"stop": stop, "step": 1 / (f * 60), "start": stop * 0.7}},
         "probes": [out],
         "expectations": [{"id": "E1", "what": "oscillation frequency", "fn": "freq", "net": out, "min": f * (1 - tol), "max": f * (1 + tol)},
                          {"id": "E2", "what": "output amplitude", "fn": "vpp", "net": out, "min": vmin},
                          {"id": "E3", "what": "oscillation sustained (not ringing down)", "fn": "env_trend", "net": out, "min": 0.95}]}
    if extra:
        extra = dict(extra); b["expectations"] += extra.pop("more_expectations", []); b.update(extra)
    return b

def amp(vcc, inp, out, f, a=0.01, rl=50, rs=50, gmin=None, tuned=False, supply="VCC", cycles=60, src_type="sine", extra=None):
    stop = cycles / f
    b = {"f0": f, "supplies": {supply: {"net": supply, "volts": vcc, "rise": 0}},
         "sources": {inp: {"net": inp, "type": src_type, "amp": a, "freq": f, "rs": rs, "ac": 1}},
         "loads": {out: {"net": out, "r": rl}} if rl else {},
         "analyses": {"op": True, "tran": {"stop": stop, "step": 1 / (f * 60), "start": stop * 0.5},
                      "ac": {"start": f / 20, "stop": f * 20, "points": 40}},
         "probes": [inp, out], "expectations": []}
    if gmin is not None:
        b["expectations"].append({"id": "E1", "what": f"gain at {f/1e6:g} MHz", "fn": "gain_db", "net": out, "f": f, "ref_net": inp, "min": gmin})
    if tuned:
        b["expectations"].append({"id": "E2", "what": "tuned peak frequency", "fn": "peak_freq", "net": out, "min": f * 0.9, "max": f * 1.1})
    if extra: b.update(extra)
    return b

# =====================================================================================================  OSCILLATORS
COLPITTS_CB = """
J1 PWR; J2 COAX OUT
Q1 Q {q1}; Q2 Q {q2}
R1 R {r1}; R2 R {r2}; R3 R {re}; C1 C 100n; L1 L {l}; C2 C {c2}; C3 C {c3}; C4 C 100n
C5 C {cc}; R4 R {r4}; R5 R {r5}; R6 R {r6}; C6 C 100n
"""
COLPITTS_CB_NETS = """
VCC: J1.+ R1.1 L1.1 C4.1 R4.1 Q2.C
GND: J1.- R2.2 C1.2 R3.2 C3.2 C4.2 R5.2 R6.2 J2.G
B1: R1.2 R2.1 C1.1 Q1.B
E1: Q1.E R3.1 C2.2 C3.1
TANK: L1.2 Q1.C C2.1 C5.1
B2: C5.2 R4.2 R5.1 Q2.B
E2: Q2.E R6.1 C6.1
OUT: C6.2 J2.S
"""
B("osc_colpitts_10m", "10 MHz common-base Colpitts oscillator (2N3904) with emitter-follower buffer, 9 V supply, 50 ohm output",
  COLPITTS_CB.format(q1="2N3904", q2="2N3904", r1="10k", r2="4.7k", re="2.2k", l="1u", c2="470p", c3="470p", cc="3.3p", r4="47k", r5="47k", r6="470"),
  COLPITTS_CB_NETS, osc(9, "OUT", 10.2e6))
B("osc_colpitts_30m", "28 MHz common-base Colpitts oscillator (MPSH10) with 2N3904 buffer, 9 V, 50 ohm output",
  COLPITTS_CB.format(q1="MPSH10", q2="2N3904", r1="10k", r2="4.7k", re="2.2k", l="390n", c2="100p", c3="330p", cc="2.2p", r4="47k", r5="47k", r6="470"),
  COLPITTS_CB_NETS, osc(9, "OUT", 28e6, tol=0.15))
B("osc_colpitts_100m", "96 MHz common-base Colpitts oscillator (BFR92A) with BFR92A buffer, 5 V, 50 ohm output",
  COLPITTS_CB.format(q1="BFR92A", q2="BFR92A", r1="6.8k", r2="3.3k", re="1k", l="68n", c2="47p", c3="220p", cc="1p", r4="10k", r5="10k", r6="220"),
  COLPITTS_CB_NETS, osc(5, "OUT", 96e6, tol=0.15))
B("osc_colpitts_150m", "140 MHz common-base Colpitts oscillator (BFR93A) with BFR92A buffer, 5 V, 50 ohm output",
  COLPITTS_CB.format(q1="BFR93A", q2="BFR92A", r1="6.8k", r2="3.3k", re="1k", l="47n", c2="33p", c3="150p", cc="0.5p", r4="10k", r5="10k", r6="220"),
  COLPITTS_CB_NETS, osc(5, "OUT", 140e6, tol=0.15))

CC_OSC = """
J1 PWR; J2 COAX OUT
Q1 Q 2N3904; Q2 Q 2N3904
R1 R 22k; R2 R 22k; R3 R {re}; C1 C 100n; C2 C {c2}; C3 C {c3}; C4 C 100n
{tank}
C5 C {cc}; R4 R 47k; R5 R 47k; R6 R 470; C6 C 100n
"""
CC_NETS = """
VCC: J1.+ R1.1 C1.1 C4.1 Q1.C R4.1 Q2.C
GND: J1.- R2.2 C1.2 R3.2 C3.2 C4.2 R5.2 R6.2 J2.G {gnd}
B1: R1.2 R2.1 Q1.B C2.1 {b1}
E1: Q1.E R3.1 C2.2 C3.1 C5.1
B2: C5.2 R4.2 R5.1 Q2.B
E2: Q2.E R6.1 C6.1
OUT: C6.2 J2.S
{extra}
"""
B("osc_clapp_7m", "7.5 MHz Clapp oscillator (2N3904, common collector) with emitter-follower buffer, 9 V, 50 ohm output",
  CC_OSC.format(re="2.2k", c2="1n", c3="1n", cc="10p", tank="C7 C 120p; L1 L 4.7u"),
  CC_NETS.format(gnd="L1.2", b1="C7.1", extra="TANK: C7.2 L1.1"), osc(9, "OUT", 7.46e6, kick="B1"))
B("osc_hartley_5m", "4 MHz Hartley oscillator (2N3904) with tapped inductor L1+L2 and buffer, 9 V, 50 ohm output",
  """
J1 PWR; J2 COAX OUT
Q1 Q 2N3904; Q2 Q 2N3904
R1 R 22k; R2 R 22k; R3 R 4.7k; C1 C 100n; C2 C 100n; C3 C 1n; C4 C 100n; C7 C 680p; L1 L 1.5u; L2 L 1.5u
C5 C 10p; R4 R 47k; R5 R 47k; R6 R 470; C6 C 100n
""", """
VCC: J1.+ R1.1 C1.1 C4.1 Q1.C R4.1 Q2.C
GND: J1.- R2.2 C1.2 R3.2 C4.2 L2.2 C7.2 R5.2 R6.2 J2.G
B1: R1.2 R2.1 Q1.B C2.2
TANK: C2.1 L1.1 C7.1
TAP: L1.2 L2.1 C3.2
E1: Q1.E R3.1 C3.1 C5.1
B2: C5.2 R4.2 R5.1 Q2.B
E2: Q2.E R6.1 C6.1
OUT: C6.2 J2.S
""", osc(9, "OUT", 4.07e6, tol=0.1))
B("osc_xtal_pierce_10m", "10 MHz Pierce crystal oscillator (2N3904) with emitter-follower buffer, 9 V, 50 ohm output",
  """
J1 PWR; J2 COAX OUT
Q1 Q 2N3904; Q2 Q 2N3904; Y1 Y 10MHz
R1 R 470k; R2 R 2.2k; C1 C 330p; C2 C 100p; C4 C 100n
C5 C 10p; R4 R 47k; R5 R 47k; R6 R 470; C6 C 100n
""", """
VCC: J1.+ R2.1 C4.1 R4.1 Q2.C
GND: J1.- C1.2 C2.2 C4.2 Q1.E R5.2 R6.2 J2.G
B1: Q1.B R1.2 Y1.2 C1.1
COL: Q1.C R1.1 R2.2 Y1.1 C2.1 C5.1
B2: C5.2 R4.2 R5.1 Q2.B
E2: Q2.E R6.1 C6.1
OUT: C6.2 J2.S
""", osc(9, "OUT", 10e6, cycles=3000, tol=0.01, kick="COL", extra={"parts": {"Y1": {"type": "crystal", "freq": 10e6, "Rm": 25, "Cm": 2e-14, "C0": 5e-12, "kick": 1e-4}}}))
B("osc_xtal_colpitts_4m", "4 MHz Colpitts crystal oscillator (2N3904, crystal base-to-ground) with buffer, 9 V, 50 ohm output",
  CC_OSC.format(re="2.2k", c2="470p", c3="1n", cc="10p", tank="Y1 Y 4MHz"),
  CC_NETS.format(gnd="Y1.2", b1="Y1.1", extra=""),
  osc(9, "OUT", 4e6, cycles=3000, tol=0.01, kick="B1", extra={"parts": {"Y1": {"type": "crystal", "freq": 4e6, "Rm": 40, "Cm": 1.5e-14, "C0": 4e-12, "kick": 1e-4}}}))
B("osc_vco_varactor_45m", "40 MHz VCO: common-base Colpitts (BFR92A) tuned by BB910 varactor, VTUNE 1-8 V input, 5 V, 50 ohm output",
  COLPITTS_CB.format(q1="BFR92A", q2="BFR92A", r1="6.8k", r2="3.3k", re="1k", l="180n", c2="100p", c3="330p", cc="0.5p", r4="10k", r5="10k", r6="220")
  + "C8 C 22p; D1 VAR BB910; R7 R 100k; C9 C 1n; J3 HDR2 VTUNE",
  COLPITTS_CB_NETS.replace("TANK: L1.2 Q1.C C2.1 C5.1", "TANK: L1.2 Q1.C C2.1 C5.1 C8.1").replace("GND: J1.-", "GND: J1.- D1.A C9.2 J3.-")
  + "VAR: C8.2 D1.K R7.2\nVTUNE: J3.S R7.1 C9.1\n",
  osc(5, "OUT", 40e6, tol=0.15, extra={"sources": {"VTUNE": {"net": "VTUNE", "type": "dc", "volts": 4}},
      "more_expectations": [{"id": "E4", "what": "varactor reverse-biased at VTUNE (no DC drop across R7)", "fn": "vop", "net": "VAR", "min": 3.8}],
      "params": [{"name": "vtune", "label": "VTUNE (V)", "target": "sources.VTUNE.volts", "min": 0.5, "max": 8, "step": 0.5}]}))
B("osc_mos_colpitts_10m", "10 MHz Clapp/Colpitts oscillator with BS170 MOSFET (common drain) and 2N3904 buffer, 9 V, 50 ohm output",
  """
J1 PWR; J2 COAX OUT
Q1 Q BS170; Q2 Q 2N3904
R1 R 1Meg; R2 R 1Meg; R3 R 1k; C1 C 100n; C2 C 220p; C3 C 220p; C4 C 100n; C7 C 1n; L1 L 2.2u
C5 C 10p; R4 R 47k; R5 R 47k; R6 R 470; C6 C 100n
""", """
VCC: J1.+ R1.1 C1.1 C4.1 Q1.D R4.1 Q2.C
GND: J1.- R2.2 C1.2 R3.2 C3.2 C4.2 L1.2 R5.2 R6.2 J2.G
G1: R1.2 R2.1 Q1.G C2.1 C7.1
TANK: C7.2 L1.1
S1: Q1.S R3.1 C2.2 C3.1 C5.1
B2: C5.2 R4.2 R5.1 Q2.B
E2: Q2.E R6.1 C6.1
OUT: C6.2 J2.S
""", osc(9, "OUT", 11e6, tol=0.15, kick="G1"))
B("osc_phaseshift_bc547", "RC phase-shift audio oscillator (BC547B, ~650 Hz), 9 V",
  """
J1 PWR; J2 COAX OUT
Q1 Q BC547B
R1 R 330k; R2 R 47k; R3 R 470; C1 CE 100u; R4 R 4.7k; C4 C 100n
C5 C 10n; R5 R 10k; C6 C 10n; R6 R 10k; C7 C 10n; C8 C 1u
""", """
VCC: J1.+ R1.1 R4.1 C4.1
GND: J1.- R2.2 R3.2 C1.- C4.2 R5.2 R6.2 J2.G
B1: R1.2 R2.1 Q1.B C7.2
E1: Q1.E R3.1 C1.+
COL: Q1.C R4.2 C5.1 C8.1
N1: C5.2 R5.1 C6.1
N2: C6.2 R6.1 C7.1
OUT: C8.2 J2.S
""", osc(9, "OUT", 650, rl=10000, cycles=40, tol=0.35, kick="COL"))
B("osc_astable_led", "Astable multivibrator flashing two LEDs (2x BC547B, base diodes), ~3 Hz, 9 V",
  """
J1 PWR
Q1 Q BC547B; Q2 Q BC547B; D1 LED Red; D2 LED Red; D3 D 1N4148; D4 D 1N4148
R1 R 470; R2 R 470; R3 R 47k; R4 R 47k; C1 CE 4.7u; C2 CE 4.7u; C3 C 100n
""", """
VCC: J1.+ R1.1 R2.1 R3.1 R4.1 C3.1
GND: J1.- Q1.E Q2.E C3.2
A1: R1.2 D1.A
A2: R2.2 D2.A
C1N: D1.K Q1.C C1.+
C2N: D2.K Q2.C C2.+
B2X: C1.- R4.2 D3.A
B2: D3.K Q2.B
B1X: C2.- R3.2 D4.A
B1: D4.K Q1.B
""", {"f0": 3, "supplies": {"VCC": {"net": "VCC", "volts": 9, "rise": 1e-3}},
      "kicks": [{"net": "B1", "amp": 1e-4, "width": 1e-3}],
      "analyses": {"op": False, "tran": {"stop": 3.0, "step": 2e-4, "start": 1.0}}, "probes": ["C1N", "C2N"],
      "expectations": [{"id": "E1", "what": "flash rate", "fn": "freq", "net": "C1N", "min": 2, "max": 4.5},
                       {"id": "E2", "what": "LED fully switched (collector swing)", "fn": "vpp", "net": "C1N", "min": 5}]})
B("osc_joule_thief", "Joule thief LED driver (2N3904 blocking oscillator, coupled inductor T1) from a 1.5 V cell",
  """
J1 PWR
Q1 Q 2N3904; T1 T 100uH:100uH; R1 R 4.7k; D1 LED Red; C1 C 100n
""", """
VCC: J1.+ T1.P1 R1.1 C1.1
GND: J1.- Q1.E D1.K C1.2
COL: T1.P2 Q1.C D1.A
FB: R1.2 T1.S2
B1: T1.S1 Q1.B
""", {"f0": 100e3, "supplies": {"VCC": {"net": "VCC", "volts": 1.5, "rise": 1e-6}},
      "parts": {"T1": {"type": "transformer", "Lp": 100e-6, "Ls": 100e-6, "k": 0.95}},
      "analyses": {"op": False, "tran": {"stop": 300e-6, "step": 2e-8, "start": 150e-6}}, "probes": ["COL", "B1"],
      "expectations": [{"id": "E1", "what": "oscillates", "fn": "freq", "net": "COL", "min": 2e4, "max": 2e6},
                       {"id": "E2", "what": "collector flies above LED Vf (>1.8 V)", "fn": "vmax", "net": "COL", "min": 1.8}]})

# =====================================================================================================  AMPLIFIERS
BUF_P = "C5 C {cc}; R4 R 47k; R5 R 47k; R6 R 470; C6 C 100n; Q2 Q 2N3904"
BUF_N = "B2: C5.2 R4.2 R5.1 Q2.B\nE2: Q2.E R6.1 C6.1\nOUT: C6.2 J3.S\n"
TUNED_CE = """
J1 PWR; J2 COAX IN; J3 COAX OUT
Q1 Q 2N3904; R1 R 33k; R2 R 6.8k; R3 R 470; C1 C 100n; C2 C 100n; L1 L 1u; C3 C {ct}; C4 C 100n
""" + BUF_P.format(cc="10p")
TUNED_CE_N = """
VCC: J1.+ R1.1 L1.1 C3.1 C4.1 R4.1 Q2.C
GND: J1.- R2.2 R3.2 C2.2 C4.2 R5.2 R6.2 J2.G J3.G
IN: J2.S C1.1
B1: C1.2 R1.2 R2.1 Q1.B
E1: Q1.E R3.1 C2.1
TANK: L1.2 C3.2 Q1.C C5.1
""" + BUF_N
B("amp_ce_tuned_10m7", "10.7 MHz tuned common-emitter IF amplifier (2N3904, LC tank) with emitter-follower buffer, 9 V, 50 ohm in/out",
  TUNED_CE.format(ct="220p"), TUNED_CE_N, amp(9, "IN", "OUT", 10.73e6, a=0.001, gmin=15, tuned=True))
BB_FB = """
J1 PWR; J2 COAX IN; J3 COAX OUT
Q1 Q BFR92A; R1 R 22k; R2 R 4.7k; R3 R {re}; C2 C 10n; L1 L 1u; R4 R 1k; C3 C 1n; C1 C 1n; C5 C 1n; C4 C 100n
"""
BB_FB_N = """
VCC: J1.+ R1.1 L1.1 C4.1
GND: J1.- R2.2 R3.2 C2.2 C4.2 J2.G J3.G
IN: J2.S C1.1
B1: C1.2 R1.2 R2.1 Q1.B C3.2
E1: Q1.E R3.1 C2.1
COL: Q1.C L1.2 R4.1 C5.1
FB: R4.2 C3.1
OUT: C5.2 J3.S
"""
B("amp_broadband_bfr92a", "Broadband 10-500 MHz shunt-feedback amplifier (BFR92A), 9 V, 50 ohm in/out",
  BB_FB.format(re="82"), BB_FB_N, amp(9, "IN", "OUT", 100e6, a=0.01, gmin=8, extra={}))
CASC = """
J1 PWR; J2 COAX IN; J3 COAX OUT
Q1 Q BFR92A; Q2 Q BFR92A; R1 R 6.8k; R2 R 3.3k; R3 R 2.2k; {c2}R4 R 150; C3 C 1n; C1 C 1n
L1 L 100n; C4 C 22p; C5 C 100n; C6 C 4.7p
"""
CASC_N = """
VCC: J1.+ R1.1 L1.1 C4.1 C5.1
GND: J1.- R3.2 {c2g}R4.2 C3.2 C5.2 J2.G J3.G
IN: J2.S C1.1
B2: R1.2 R2.1 Q2.B {c2b}
B1: R2.2 R3.1 Q1.B C1.2
E1: Q1.E R4.1 C3.1
MID: Q1.C Q2.E
TANK: Q2.C L1.2 C4.2 C6.1
OUT: C6.2 J3.S
"""
B("amp_cascode_100m", "100 MHz tuned cascode amplifier (2x BFR92A), 9 V, 50 ohm in/out",
  CASC.format(c2="C2 C 1n; "), CASC_N.format(c2g="C2.2 ", c2b="C2.1"), amp(9, "IN", "OUT", 100e6, a=0.002, gmin=10, tuned=True))
B("amp_cb_2n5179_100m", "100 MHz common-base amplifier (2N5179, ~50 ohm emitter input), 9 V, 50 ohm in/out",
  """
J1 PWR; J2 COAX IN; J3 COAX OUT
Q1 Q 2N5179; R1 R 47k; R2 R 10k; C1 C 1n; R3 R 1.6k; C2 C 1n; L1 L 220n; C3 C 10p; C4 C 100n; C5 C 2.2p
""", """
VCC: J1.+ R1.1 L1.1 C3.1 C4.1
GND: J1.- R2.2 C1.2 R3.2 C4.2 J2.G J3.G
B1: R1.2 R2.1 C1.1 Q1.B
IN: J2.S C2.1
E1: C2.2 R3.1 Q1.E
TANK: Q1.C L1.2 C3.2 C5.1
OUT: C5.2 J3.S
""", amp(9, "IN", "OUT", 96e6, a=0.005, gmin=0, tuned=True))
B("amp_two_stage_rc_1m", "1 MHz two-stage RC-coupled amplifier (2x 2N3904), 9 V, 50 ohm source, 1 kohm load",
  """
J1 PWR; J2 COAX IN; J3 COAX OUT
Q1 Q 2N3904; Q2 Q 2N3904
R1 R 47k; R2 R 10k; R3 R 820; C2 C 10n; R4 R 3.3k; C1 C 10n
R5 R 47k; R6 R 10k; R7 R 820; C4 C 10n; R8 R 3.3k; C3 C 10n; C5 C 100n; C6 C 100n
""", """
VCC: J1.+ R1.1 R4.1 R5.1 R8.1 C6.1
GND: J1.- R2.2 R3.2 C2.2 R6.2 R7.2 C4.2 C6.2 J2.G J3.G
IN: J2.S C1.1
B1: C1.2 R1.2 R2.1 Q1.B
E1: Q1.E R3.1 C2.1
C1N: Q1.C R4.2 C3.1
B2: C3.2 R5.2 R6.1 Q2.B
E2: Q2.E R7.1 C4.1
C2N: Q2.C R8.2 C5.1
OUT: C5.2 J3.S
""", amp(9, "IN", "OUT", 1e6, a=0.0005, rl=1000, gmin=40))
B("amp_ef_buffer", "Emitter-follower buffer (2N3904), 9 V, 50 ohm in/out, 10 MHz",
  """
J1 PWR; J2 COAX IN; J3 COAX OUT
Q1 Q 2N3904; R1 R 10k; R2 R 10k; R3 R 470; C1 C 100n; C2 C 100n; C4 C 100n
""", """
VCC: J1.+ R1.1 Q1.C C4.1
GND: J1.- R2.2 R3.2 C4.2 J2.G J3.G
IN: J2.S C1.1
B1: C1.2 R1.2 R2.1 Q1.B
E1: Q1.E R3.1 C2.1
OUT: C2.2 J3.S
""", amp(9, "IN", "OUT", 10e6, a=0.1, gmin=-4))
B("amp_diffpair_limiter", "10.7 MHz differential-pair limiting amplifier (3x 2N3904, current-source tail), 9 V, 10 kohm load",
  """
J1 PWR; J2 COAX IN; J3 COAX OUT
Q1 Q 2N3904; Q2 Q 2N3904; Q3 Q 2N3904
R1 R 2.2k; R2 R 2.2k; R3 R 10k; R4 R 3.3k; R5 R 1k; R6 R 10k; R7 R 10k; C3 C 1u; R8 R 10k; R9 R 10k
C4 C 100n; C1 C 100n; C2 C 100n; C5 C 100n
""", """
VCC: J1.+ R1.1 R2.1 R3.1 R6.1 C5.1
GND: J1.- R4.2 R5.2 R7.2 C3.2 C4.2 C5.2 J2.G J3.G
IN: J2.S C1.1
B1: C1.2 R8.2 Q1.B
B2: R9.2 Q2.B C4.1
BIAS: R6.2 R7.1 C3.1 R8.1 R9.1
C1N: Q1.C R1.2
C2N: Q2.C R2.2 C2.1
TAIL: Q1.E Q2.E Q3.C
B3: R3.2 R4.1 Q3.B
E3: Q3.E R5.1
OUT: C2.2 J3.S
""", amp(9, "IN", "OUT", 10.7e6, a=0.002, rl=10000, gmin=20))
B("amp_mos_cs_tuned_7m", "7.5 MHz tuned common-source amplifier (BS170 MOSFET), 12 V, 50 ohm in, 1 kohm load",
  """
J1 PWR; J2 COAX IN; J3 COAX OUT
Q1 Q BS170; R1 R 1Meg; R2 R 470k; R3 R 1k; C2 C 100n; C1 C 100n; L1 L 4.7u; C3 C 68p; C4 C 100n; C5 C 10p
""", """
VCC: J1.+ R1.1 L1.1 C3.1 C4.1
GND: J1.- R2.2 R3.2 C2.2 C4.2 J2.G J3.G
IN: J2.S C1.1
G1: C1.2 R1.2 R2.1 Q1.G
S1: Q1.S R3.1 C2.1
DRN: Q1.D L1.2 C3.2 C5.1
OUT: C5.2 J3.S
""", amp(12, "IN", "OUT", 7.5e6, a=0.005, rl=1000, gmin=5, tuned=True))
B("amp_cg_lna_30m", "30 MHz common-gate LNA (BSS138, ~50 ohm source input), 9 V, 1 kohm load",
  """
J1 PWR; J2 COAX IN; J3 COAX OUT
Q1 Q BSS138; R1 R 100k; R2 R 27k; C1 C 10n; C2 C 10n; R3 R 220; L1 L 1u; C3 C 22p; C4 C 100n; C5 C 4.7p
""", """
VCC: J1.+ R1.1 L1.1 C3.1 C4.1
GND: J1.- R2.2 C1.2 R3.2 C4.2 J2.G J3.G
G1: R1.2 R2.1 C1.1 Q1.G
IN: J2.S C2.1
S1: C2.2 R3.1 Q1.S
DRN: Q1.D L1.2 C3.2 C5.1
OUT: C5.2 J3.S
""", amp(9, "IN", "OUT", 30.6e6, a=0.005, rl=1000, gmin=0, tuned=True))
B("amp_mos_cascode", "10 MHz MOSFET cascode amplifier (2x 2N7002), 12 V, 50 ohm in, 1 kohm load",
  """
J1 PWR; J2 COAX IN; J3 COAX OUT
Q1 Q 2N7002; Q2 Q 2N7002; R6 R 1k; R1 R 100k; R2 R 100k; C1 C 10n; R3 R 1Meg; R4 R 430k; C2 C 100n; R5 R 220
C3 C 100n; C4 C 100n; C5 C 100n
""", """
VCC: J1.+ R6.1 R1.1 R3.1 C5.1
GND: J1.- R2.2 C1.2 R4.2 C2.2 R5.2 C5.2 J2.G J3.G
G2: R1.2 R2.1 C1.1 Q2.G
G1: R3.2 R4.1 Q1.G C3.2
IN: J2.S C3.1
S1: Q1.S R5.1 C2.1
MID: Q1.D Q2.S
DRN: Q2.D R6.2 C4.1
OUT: C4.2 J3.S
""", amp(12, "IN", "OUT", 10e6, a=0.005, rl=1000, gmin=12))
B("amp_source_follower", "Source-follower buffer (2N7000), 12 V, 1 MHz, 1 kohm load",
  """
J1 PWR; J2 COAX IN; J3 COAX OUT
Q1 Q 2N7000; R1 R 1Meg; R2 R 1Meg; R3 R 1k; C1 C 100n; C2 C 100n; C4 C 100n
""", """
VCC: J1.+ R1.1 Q1.D C4.1
GND: J1.- R2.2 R3.2 C4.2 J2.G J3.G
IN: J2.S C1.1
G1: C1.2 R1.2 R2.1 Q1.G
S1: Q1.S R3.1 C2.1
OUT: C2.2 J3.S
""", amp(12, "IN", "OUT", 1e6, a=0.5, rl=1000, gmin=-6))
B("amp_darlington_follower", "Darlington emitter follower (2x 2N3904), 12 V, 10 kHz, 100 ohm load",
  """
J1 PWR; J2 COAX IN; J3 COAX OUT
Q1 Q 2N3904; Q2 Q 2N3904; R1 R 47k; R2 R 47k; R3 R 100; C1 CE 10u; C2 CE 100u; C4 C 100n
""", """
VCC: J1.+ R1.1 Q1.C Q2.C C4.1
GND: J1.- R2.2 R3.2 C4.2 J2.G J3.G
IN: J2.S C1.+
B1: C1.- R1.2 R2.1 Q1.B
E1: Q1.E Q2.B
E2: Q2.E R3.1 C2.+
OUT: C2.- J3.S
""", amp(12, "IN", "OUT", 10e3, a=1.0, rl=100, gmin=-3))

# ---------------- power amplifiers / multipliers
B("pa_class_a_7m", "7 MHz class-A power amplifier (2N3866) with L-network match to 50 ohm, 12 V",
  """
J1 PWR; J2 COAX IN; J3 COAX OUT
Q1 Q 2N3866; L1 L 10u; R1 R 2.2k; R2 R 470; R3 R 10; R4 R 22; C2 C 100n; C1 C 100n; C3 C 100n; C4 C 180p; L2 L 2.2u; C5 C 100n
""", """
VCC: J1.+ L1.1 R1.1 C5.1
GND: J1.- R2.2 R4.2 C2.2 C4.2 C5.2 J2.G J3.G
IN: J2.S C1.1
B1: C1.2 R1.2 R2.1 Q1.B
E1: Q1.E R3.1
E2: R3.2 R4.1 C2.1
COL: Q1.C L1.2 C3.1
M1: C3.2 C4.1 L2.1
OUT: L2.2 J3.S
""", amp(12, "IN", "OUT", 7e6, a=0.1, gmin=8, extra={}))
CLASSC = """
J1 PWR; J2 COAX IN; J3 COAX OUT
Q1 Q 2N3866; L1 L 1u; C1 C 1n; L2 L 10u; C3 C 100n; C4 C 100p; L3 L 820n; C5 C 47p; C6 C 100n
"""
CLASSC_N = """
VCC: J1.+ L2.1 C6.1
GND: J1.- L1.2 Q1.E C4.2 C5.2 C6.2 J2.G J3.G
IN: J2.S C1.1
B1: C1.2 L1.1 Q1.B
COL: Q1.C L2.2 C3.1
M1: C3.2 C4.1 L3.1
OUT: L3.2 C5.1 J3.S
"""
def classc_bench(vcc):
    b = amp(vcc, "IN", "OUT", 14e6, a=1.5, gmin=None)
    b["analyses"].pop("ac"); b["analyses"]["tran"]["stop"] = 120 / 14e6; b["analyses"]["tran"]["start"] = 80 / 14e6
    b["expectations"] = [{"id": "E1", "what": "RF output power", "fn": "pload_w", "net": "OUT", "min": 0.1},
                         {"id": "E2", "what": "output frequency", "fn": "freq", "net": "OUT", "min": 13e6, "max": 15e6},
                         {"id": "E3", "what": "collector efficiency", "fn": "efficiency", "net": "OUT", "min": 40}]
    return b
B("pa_class_c_14m", "14 MHz class-C power amplifier (2N3866, self-biased base) with pi/L output network, 12 V supply, 50 ohm",
  CLASSC, CLASSC_N, classc_bench(12))
CLASSE = """
J1 PWR; J2 HDR2 GATE_DRIVE; J3 COAX OUT
Q1 Q IRF510; L1 L 22u; C1 C 68p; L2 L 5.6u; C2 C 120p; R1 R 10; R2 R 10k; C3 C 100n
"""
CLASSE_N = """
VCC: J1.+ L1.1 C3.1
GND: J1.- Q1.S C1.2 R2.2 C3.2 J2.- J3.G
GATE_DRIVE: J2.S R1.1
G1: R1.2 R2.1 Q1.G
DRN: Q1.D L1.2 C1.1 L2.1
X1: L2.2 C2.1
OUT: C2.2 J3.S
"""
def classe_bench(vcc):
    return {"f0": 7e6, "supplies": {"VCC": {"net": "VCC", "volts": vcc, "rise": 0}},
            "sources": {"GATE_DRIVE": {"net": "GATE_DRIVE", "type": "pulse", "v1": 0, "v2": 10, "freq": 7e6, "duty": 0.5, "rise": 5e-9}},
            "loads": {"OUT": {"net": "OUT", "r": 50}},
            "analyses": {"op": True, "tran": {"stop": 200 / 7e6, "step": 1 / (7e6 * 100), "start": 150 / 7e6}},
            "probes": ["DRN", "OUT", "GATE_DRIVE"],
            "expectations": [{"id": "E1", "what": "RF output power", "fn": "pload_w", "net": "OUT", "min": 0.5},
                             {"id": "E2", "what": "drain efficiency", "fn": "efficiency", "net": "OUT", "min": 50}]}
B("pa_class_e_7m", "7 MHz class-E power amplifier (IRF510), 12 V supply, 0-10 V gate drive, 50 ohm", CLASSE, CLASSE_N, classe_bench(12))
B("pa_pushpull_complementary", "Complementary class-AB push-pull output stage (2N3904/2N3906, diode bias), 12 V, 100 kHz, 50 ohm",
  """
J1 PWR; J2 COAX IN; J3 COAX OUT
Q1 Q 2N3904; Q2 Q 2N3906; D1 D 1N4148; D2 D 1N4148; R1 R 2.2k; R2 R 2.2k; R3 R 4.7; R4 R 4.7
C1 CE 10u; C2 CE 470u; C3 C 100n
""", """
VCC: J1.+ R1.1 Q1.C C3.1
GND: J1.- R2.2 Q2.C C3.2 J2.G J3.G
IN: J2.S C1.+
BT: R1.2 D1.A Q1.B
MID: C1.- D1.K D2.A
BB: D2.K R2.1 Q2.B
EA: Q1.E R3.1
EB: Q2.E R4.1
OUTN: R3.2 R4.2 C2.+
OUT: C2.- J3.S
""", amp(12, "IN", "OUT", 100e3, a=2.0, rl=50, extra={"expectations": [{"id": "E1", "what": "large-signal swing into 50 ohm (4 Vpp in, ~2x0.6 V crossover loss)", "fn": "vpp", "net": "OUT", "min": 2.6}]}))
B("pa_class_d_cmos_3m4", "3.4 MHz class-D complementary MOSFET stage (BSS84/BSS138) with series LC to 50 ohm, 5 V",
  """
J1 PWR; J2 HDR2 DRIVE; J3 COAX OUT
Q1 Q BSS84; Q2 Q BSS138; R1 R 10; R2 R 100k; L1 L 4.7u; C1 C 470p; C2 C 100n
""", """
VCC: J1.+ Q1.S C2.1
GND: J1.- Q2.S R2.2 C2.2 J2.- J3.G
DRIVE: J2.S R1.1
GIN: R1.2 R2.1 Q1.G Q2.G
SW: Q1.D Q2.D L1.1
X1: L1.2 C1.1
OUT: C1.2 J3.S
""", {"f0": 3.39e6, "supplies": {"VCC": {"net": "VCC", "volts": 5, "rise": 0}},
      "sources": {"DRIVE": {"net": "DRIVE", "type": "pulse", "v1": 0, "v2": 5, "freq": 3.39e6, "duty": 0.5, "rise": 5e-9}},
      "loads": {"OUT": {"net": "OUT", "r": 50}},
      "analyses": {"op": True, "tran": {"stop": 100 / 3.39e6, "step": 1 / (3.39e6 * 100), "start": 60 / 3.39e6}},
      "probes": ["SW", "OUT"],
      "expectations": [{"id": "E1", "what": "sine output frequency", "fn": "freq", "net": "OUT", "min": 3.2e6, "max": 3.6e6},
                       {"id": "E2", "what": "RF output power", "fn": "pload_w", "net": "OUT", "min": 0.03}]})
MULT = """
J1 PWR; J2 COAX IN; J3 COAX OUT
Q1 Q 2N3904; R1 R 1k; C1 C 100n; L1 L {l}; C2 C {c}; C4 C 100n; C5 C 4.7p
"""
MULT_N = """
VCC: J1.+ L1.1 C2.1 C4.1
GND: J1.- R1.2 Q1.E C4.2 J2.G J3.G
IN: J2.S C1.1
B1: C1.2 R1.1 Q1.B
TANK: Q1.C L1.2 C2.2 C5.1
OUT: C5.2 J3.S
"""
def mult_bench(fin, n, a):
    b = amp(9, "IN", "OUT", fin, a=a, rl=1000, cycles=100)
    b["analyses"].pop("ac"); b["f0"] = fin * n
    b["expectations"] = [{"id": "E1", "what": f"output at {n}x input frequency", "fn": "freq", "net": "OUT", "min": fin * n * 0.95, "max": fin * n * 1.05},
                         {"id": "E2", "what": f"{n}x harmonic dominates", "fn": "tone_dbv", "net": "OUT", "f": fin * n, "min": -40}]
    return b
B("mult_doubler_10m", "Frequency doubler 5 -> 10 MHz (2N3904 class-C, 10 MHz collector tank), 9 V, input 5 MHz 0.8 V peak from 50 ohm, 1 kohm load",
  MULT.format(l="1u", c="253p"), MULT_N, mult_bench(5.03e6, 2, 0.8))
B("mult_tripler_21m", "Frequency tripler 7 -> 21 MHz (2N3904 class-C, 21 MHz collector tank), 9 V, input 7 MHz 1 V peak from 50 ohm, 1 kohm load",
  MULT.format(l="470n", c="120p"), MULT_N, mult_bench(7.07e6, 3, 1.0))

# =====================================================================================================  MIXERS / MODULATORS / DETECTORS
def two_src(vcc, srcs, out, f0, stop, step, exp, rl=10000, probes=None, extra=None):
    b = {"f0": f0, "supplies": {"VCC": {"net": "VCC", "volts": vcc, "rise": 0}}, "sources": srcs,
         "loads": {out: {"net": out, "r": rl}}, "analyses": {"op": True, "tran": {"stop": stop, "step": step, "start": stop * 0.4}},
         "probes": probes or [out], "expectations": exp}
    if extra: b.update(extra)
    return b
B("mixer_bjt_455k", "Single-transistor mixer (2N3904): 10.7 MHz RF on base, 11.155 MHz LO on emitter, 455 kHz IF tank, 9 V",
  """
J1 PWR; J2 COAX RF_IN; J3 COAX LO_IN; J4 COAX IF_OUT
Q1 Q 2N3904; R1 R 47k; R2 R 10k; C1 C 10n; C2 C 100n; R3 R 1k; L1 L 100u; C3 C 1.2n; C4 C 100n; C5 C 100p
""", """
VCC: J1.+ R1.1 L1.1 C3.1 C4.1
GND: J1.- R2.2 R3.2 C4.2 J2.G J3.G J4.G
RF_IN: J2.S C1.1
LO_IN: J3.S C2.1
B1: C1.2 R1.2 R2.1 Q1.B
E1: Q1.E R3.1 C2.2
TANK: Q1.C L1.2 C3.2 C5.1
IF_OUT: C5.2 J4.S
""", two_src(9, {"RF_IN": {"net": "RF_IN", "type": "sine", "amp": 0.01, "freq": 10.7e6, "rs": 50},
                 "LO_IN": {"net": "LO_IN", "type": "sine", "amp": 0.2, "freq": 11.155e6, "rs": 50}},
             "IF_OUT", 455e3, 60e-6, 1 / (11.155e6 * 40),
             [{"id": "E1", "what": "455 kHz IF present", "fn": "tone_dbv", "net": "IF_OUT", "f": 455e3, "bw": 0.15, "min": -50}],
             extra={"inductor_q": 80}))
B("mixer_gilbert", "Gilbert-cell double-balanced mixer (6x 2N3904): RF 10 MHz, LO 11 MHz, 1 MHz IF, 12 V",
  """
J1 PWR; J2 COAX RF_IN; J3 COAX LO_IN; J4 COAX IF_OUT
Q1 Q 2N3904; Q2 Q 2N3904; Q3 Q 2N3904; Q4 Q 2N3904; Q5 Q 2N3904; Q6 Q 2N3904
R1 R 10k; R2 R 20k; C1 C 1u; R3 R 10k; R4 R 10k; C2 C 100n; C3 C 100n
R5 R 20k; R6 R 10k; C4 C 1u; R7 R 10k; R8 R 10k; C5 C 100n; C6 C 100n
R9 R 220; R10 R 220; R11 R 1.5k; R12 R 2.2k; R13 R 2.2k; C7 C 100n; C8 C 100n
""", """
VCC: J1.+ R1.1 R5.1 R12.1 R13.1 C8.1
GND: J1.- R2.2 C1.2 C2.2 R6.2 C4.2 C5.2 R11.2 C8.2 J2.G J3.G J4.G
BH: R1.2 R2.1 C1.1 R3.1 R4.1
LOP: R3.2 C3.2 Q3.B Q6.B
LON: R4.2 C2.1 Q4.B Q5.B
LO_IN: J3.S C3.1
BL: R5.2 R6.1 C4.1 R7.1 R8.1
RFP: R7.2 C6.2 Q1.B
RFN: R8.2 C5.1 Q2.B
RF_IN: J2.S C6.1
X1: Q1.C Q3.E Q4.E
X2: Q2.C Q5.E Q6.E
EA: Q1.E R9.1
EB: Q2.E R10.1
TAIL: R9.2 R10.2 R11.1
OUTP: Q3.C Q5.C R12.2 C7.1
OUTN: Q4.C Q6.C R13.2
IF_OUT: C7.2 J4.S
""", two_src(12, {"RF_IN": {"net": "RF_IN", "type": "sine", "amp": 0.02, "freq": 10e6, "rs": 50},
                  "LO_IN": {"net": "LO_IN", "type": "sine", "amp": 0.3, "freq": 11e6, "rs": 50}},
             "IF_OUT", 1e6, 12e-6, 1 / (11e6 * 40),
             [{"id": "E1", "what": "1 MHz IF product", "fn": "tone_dbv", "net": "IF_OUT", "f": 1e6, "bw": 0.1, "min": -45},
              {"id": "E2", "what": "LO suppressed (double-balanced)", "fn": "tone_dbv", "net": "IF_OUT", "f": 11e6, "max": -20}]))
B("mixer_passive_fet", "Passive switching mixer (BSS138): 10 MHz RF, 10.1 MHz 0-5 V LO square wave, 100 kHz IF, RC IF filter",
  """
J2 COAX RF_IN; J3 HDR2 LO_IN; J4 COAX IF_OUT
Q1 Q BSS138; C1 C 10n; R1 R 1k; R2 R 1k; C2 C 1n; C3 C 100n; R3 R 100; R4 R 10k
""", """
GND: R1.2 R2.2 C2.2 R4.2 J2.G J3.- J4.G
RF_IN: J2.S C1.1
DRN: C1.2 R1.1 Q1.D
IFN: Q1.S R2.1 C2.1 C3.1
IF_OUT: C3.2 J4.S
LO_IN: J3.S R3.1
G1: R3.2 R4.1 Q1.G
""", {"f0": 100e3, "sources": {"RF_IN": {"net": "RF_IN", "type": "sine", "amp": 0.2, "freq": 10e6, "rs": 50},
                               "LO_IN": {"net": "LO_IN", "type": "pulse", "v1": 0, "v2": 5, "freq": 10.1e6, "duty": 0.5, "rise": 3e-9}},
      "loads": {"IF_OUT": {"net": "IF_OUT", "r": 10000}},
      "analyses": {"op": True, "tran": {"stop": 60e-6, "step": 1 / (10.1e6 * 40), "start": 20e-6}}, "probes": ["IF_OUT", "DRN"],
      "expectations": [{"id": "E1", "what": "100 kHz IF", "fn": "tone_dbv", "net": "IF_OUT", "f": 100e3, "bw": 0.2, "min": -40}]})
B("mod_am_base", "AM modulator (2N3904, base modulation): 10.7 MHz carrier + modulation input (to 100 kHz), tuned output, 9 V, 1 kohm load",
  """
J1 PWR; J2 COAX CARRIER; J3 COAX MOD_IN; J4 COAX OUT
Q1 Q 2N3904; C1 C 100p; R1 R 10k; C7 C 1u; R2 R 4.7k; R3 R 47k; R4 R 100; L1 L 1u; C2 C 220p; C3 C 100n; C4 C 10p
""", """
VCC: J1.+ R3.1 L1.1 C2.1 C3.1
GND: J1.- R2.2 R4.2 C3.2 J2.G J3.G J4.G
CARRIER: J2.S C1.1
MOD_IN: J3.S C7.1
MODR: C7.2 R1.1
B1: C1.2 R1.2 R2.1 R3.2 Q1.B
E1: Q1.E R4.1
TANK: Q1.C L1.2 C2.2 C4.1
OUT: C4.2 J4.S
""", two_src(9, {"CARRIER": {"net": "CARRIER", "type": "sine", "amp": 0.2, "freq": 10.73e6, "rs": 50},
                 "MOD_IN": {"net": "MOD_IN", "type": "sine", "amp": 0.5, "freq": 100e3, "rs": 50}},
             "OUT", 10.73e6, 60e-6, 1 / (10.73e6 * 40),
             [{"id": "E1", "what": "carrier at 10.7 MHz", "fn": "freq", "net": "OUT", "min": 10.2e6, "max": 11.2e6},
              {"id": "E2", "what": "upper sideband (carrier + 100 kHz)", "fn": "tone_dbv", "net": "OUT", "f": 10.83e6, "bw": 0.004, "min": -60}],
             rl=1000))
B("det_envelope_amp", "AM envelope detector (BAT54) + audio amplifier (BC547B): 1 MHz AM in, audio out, 9 V, 10 kohm load",
  """
J1 PWR; J2 COAX AM_IN; J3 COAX AUDIO_OUT
D1 D BAT54; C1 C 100n; R1 R 100k; R2 R 10k; C2 C 1n; C3 C 1u
Q1 Q BC547B; R3 R 220k; R4 R 47k; R5 R 1k; R6 R 4.7k; C5 C 1u; C6 C 100n
""", """
VCC: J1.+ R3.1 R6.1 C6.1
GND: J1.- R1.2 R2.2 C2.2 R4.2 R5.2 C6.2 J2.G J3.G
AM_IN: J2.S C1.1
DIN: C1.2 R1.1 D1.A
DET: D1.K R2.1 C2.1 C3.1
B1: C3.2 R3.2 R4.1 Q1.B
E1: Q1.E R5.1
C1N: Q1.C R6.2 C5.1
AUDIO_OUT: C5.2 J3.S
""", {"f0": 1e6, "supplies": {"VCC": {"net": "VCC", "volts": 9, "rise": 0}},
      "sources": {"AM_IN": {"net": "AM_IN", "type": "am", "amp": 0.5, "offset": 1.5, "fmod": 20e3, "freq": 1e6, "rs": 50}},
      "loads": {"AUDIO_OUT": {"net": "AUDIO_OUT", "r": 10000}},
      "analyses": {"op": True, "tran": {"stop": 400e-6, "step": 2.5e-8, "start": 200e-6}}, "probes": ["AM_IN", "DET", "AUDIO_OUT"],
      "expectations": [{"id": "E1", "what": "recovered 20 kHz audio", "fn": "tone_dbv", "net": "AUDIO_OUT", "f": 20e3, "bw": 0.1, "min": -20},
                       {"id": "E2", "what": "audio amplitude", "fn": "vpp", "net": "AUDIO_OUT", "min": 0.1}]})
B("mod_balanced_diffpair", "Balanced modulator (2N3904 differential pair, modulated tail current): 10 MHz carrier x 100 kHz, 9 V, 10 kohm load",
  """
J1 PWR; J2 COAX CARRIER; J3 COAX MOD_IN; J4 COAX OUT
Q1 Q 2N3904; Q2 Q 2N3904; Q3 Q 2N3904
R1 R 2.2k; R2 R 2.2k; R6 R 10k; R7 R 10k; C3 C 1u; R8 R 10k; R9 R 10k; C4 C 100n; C1 C 100n; C2 C 100n
R3 R 10k; R4 R 3.3k; R5 R 1k; C7 C 1u; C5 C 100n
""", """
VCC: J1.+ R1.1 R2.1 R3.1 R6.1 C5.1
GND: J1.- R4.2 R5.2 R7.2 C3.2 C4.2 C5.2 J2.G J3.G J4.G
CARRIER: J2.S C1.1
B1: C1.2 R8.2 Q1.B
B2: R9.2 Q2.B C4.1
BIAS: R6.2 R7.1 C3.1 R8.1 R9.1
C1N: Q1.C R1.2
C2N: Q2.C R2.2 C2.1
TAIL: Q1.E Q2.E Q3.C
MOD_IN: J3.S C7.1
B3: C7.2 R3.2 R4.1 Q3.B
E3: Q3.E R5.1
OUT: C2.2 J4.S
""", two_src(9, {"CARRIER": {"net": "CARRIER", "type": "sine", "amp": 0.02, "freq": 10e6, "rs": 50},
                 "MOD_IN": {"net": "MOD_IN", "type": "sine", "amp": 0.3, "freq": 100e3, "rs": 50}},
             "OUT", 10e6, 50e-6, 1 / (10e6 * 40),
             [{"id": "E1", "what": "sideband at 10.1 MHz", "fn": "tone_dbv", "net": "OUT", "f": 10.1e6, "bw": 0.004, "min": -60}]))
B("det_rf_peak", "RF level detector (2N3904 emitter-follower peak detector), 50 MHz input, DC output, 5 V",
  """
J1 PWR; J2 COAX RF_IN; J3 HDR2 DET
Q1 Q 2N3904; R1 R 470k; R2 R 68k; C1 C 100p; R3 R 10k; C2 C 10n; C3 C 100n; R4 R 51
""", """
VCC: J1.+ R1.1 Q1.C C3.1
GND: J1.- R2.2 R3.2 C2.2 C3.2 R4.2 J2.G J3.-
RF_IN: J2.S C1.1 R4.1
B1: C1.2 R1.2 R2.1 Q1.B
DET: Q1.E R3.1 C2.1 J3.S
""", {"f0": 50e6, "supplies": {"VCC": {"net": "VCC", "volts": 5, "rise": 0}},
      "sources": {"RF_IN": {"net": "RF_IN", "type": "sine", "amp": 0.5, "freq": 50e6, "rs": 50}},
      "analyses": {"op": True, "tran": {"stop": 2e-6, "step": 1 / (50e6 * 40), "start": 1.5e-6}}, "probes": ["RF_IN", "DET"],
      "params": [{"name": "rf", "label": "RF amplitude (V)", "target": "sources.RF_IN.amp", "min": 0, "max": 1, "step": 0.05}],
      "expectations": [{"id": "E1", "what": "DC output rises with RF", "fn": "vavg", "net": "DET", "min": 0.15}]})

# =====================================================================================================  SWITCHING / POWER / BIAS
def sw_bench(vcc, ctrl, v2, f, stop, step, exp, loads=None, duty=0.5, probes=None, extra=None):
    b = {"f0": f, "supplies": {"VCC": {"net": "VCC", "volts": vcc, "rise": 0}},
         "sources": {ctrl: {"net": ctrl, "type": "pulse", "v1": 0, "v2": v2, "freq": f, "duty": duty, "rise": 20e-9}},
         "loads": loads or {}, "analyses": {"op": True, "tran": {"stop": stop, "step": step, "start": stop * 0.6}},
         "probes": probes or [ctrl], "expectations": exp}
    if extra: b.update(extra)
    return b
SWLED = """
J1 PWR; J2 HDR2 CTRL
Q1 Q 2N7000; R1 R {rl}; D1 LED Red; R2 R 100; R3 R 100k; C1 C 100n
"""
SWLED_N = """
VCC: J1.+ R1.1 C1.1
GND: J1.- Q1.S R3.2 C1.2 J2.-
LA: R1.2 D1.A
DRN: D1.K Q1.D
CTRL: J2.S R2.1
G1: R2.2 R3.1 Q1.G
"""
B("sw_lowside_led", "Low-side LED switch (2N7000), 5 V supply, 0-5 V logic control at 1 kHz",
  SWLED.format(rl="150"), SWLED_N, sw_bench(5, "CTRL", 5, 1e3, 8e-3, 1e-6,
  [{"id": "E1", "what": "MOSFET fully on (drain low)", "fn": "vmin", "net": "DRN", "max": 0.3},
   {"id": "E2", "what": "LED switches at 1 kHz", "fn": "freq", "net": "DRN", "min": 900, "max": 1100}], probes=["CTRL", "DRN"]))
B("sw_highside_pmos", "High-side load switch (BSS84 P-MOSFET + 2N7002 level shifter), 12 V, 3.3 V logic control, load on J3",
  """
J1 PWR; J2 HDR2 CTRL; J3 HDR2 LOAD
Q1 Q BSS84; R1 R 100k; Q2 Q 2N7002; R2 R 100; R3 R 100k; C1 C 100n
""", """
VCC: J1.+ Q1.S R1.1 C1.1
GND: J1.- Q2.S R3.2 C1.2 J2.- J3.-
PG: R1.2 Q1.G Q2.D
CTRL: J2.S R2.1
CG: R2.2 R3.1 Q2.G
LOAD: Q1.D J3.S
""", sw_bench(12, "CTRL", 3.3, 1e3, 3e-3, 1e-6,
  [{"id": "E1", "what": "load gets ~12 V when on", "fn": "vmax", "net": "LOAD", "min": 11.5},
   {"id": "E2", "what": "load off when control low", "fn": "vmin", "net": "LOAD", "max": 0.5}],
  loads={"LOAD": {"net": "LOAD", "r": 470}}, probes=["CTRL", "PG", "LOAD"]))
BOOST = """
J1 PWR; J2 HDR2 GATE; J3 HDR2 VOUT
L1 L 47u; Q1 Q IRLZ44N; R1 R 10; R2 R 10k; D1 D 1N5819; C1 CE 22u; C2 CE 100u
"""
BOOST_N = """
VCC: J1.+ L1.1 C2.+
GND: J1.- Q1.S R2.2 C1.- C2.- J2.- J3.-
SW: L1.2 Q1.D {d_sw}
GATE: J2.S R1.1
G1: R1.2 R2.1 Q1.G
VOUT: {d_out} C1.+ J3.S
"""
boost_b = sw_bench(5, "GATE", 5, 100e3, 5e-3, 5e-8,
  [{"id": "E1", "what": "output ~12 V (D=0.6)", "fn": "vavg", "net": "VOUT", "min": 10, "max": 13.5}],
  loads={"VOUT": {"net": "VOUT", "r": 100}}, duty=0.6, probes=["SW", "VOUT"], extra={"inductor_q": 0, "parts": {"L1": {"rser": 0.05}}})
B("boost_irlz44n", "Boost converter 5 V -> 12 V (IRLZ44N, 1N5819), 100 kHz gate drive, 100 ohm load",
  BOOST, BOOST_N.format(d_sw="D1.A", d_out="D1.K"), boost_b)
B("buck_pmos", "Buck converter 12 V -> 5 V (AO3401 P-MOSFET high side, 2N7002 gate driver, 1N5819), 100 kHz, 10 ohm load",
  """
J1 PWR; J2 HDR2 CTRL; J3 HDR2 VOUT
Q1 Q AO3401; R1 R 330; R2 R 330; Q2 Q 2N7002; R3 R 100; R4 R 100k; D1 D 1N5819; L1 L 47u; C1 CE 22u; C2 CE 22u
""", """
VCC: J1.+ Q1.S R1.1 C2.+
GND: J1.- Q2.S R4.2 D1.A C1.- C2.- J2.- J3.-
PG: R1.2 Q1.G R2.1
X1: R2.2 Q2.D
CTRL: J2.S R3.1
CG: R3.2 R4.1 Q2.G
SW: Q1.D D1.K L1.1
VOUT: L1.2 C1.+ J3.S
""", sw_bench(12, "CTRL", 5, 100e3, 4e-3, 5e-8,
  [{"id": "E1", "what": "output ~5 V", "fn": "vavg", "net": "VOUT", "min": 4.0, "max": 6.0}],
  loads={"VOUT": {"net": "VOUT", "r": 10}}, duty=0.45, probes=["SW", "VOUT"], extra={"inductor_q": 0, "parts": {"L1": {"rser": 0.05}}}))
B("hbridge_motor", "H-bridge motor driver (2x AO3401 + 2x AO3400), 5 V, inputs INA/INB, motor on J4",
  """
J1 PWR; J2 HDR2 INA; J3 HDR2 INB; J4 HDR2 MOTOR
Q1 Q AO3401; Q2 Q AO3400; Q3 Q AO3401; Q4 Q AO3400; R1 R 22; R2 R 22; R3 R 100k; R4 R 100k; C1 CE 100u
""", """
VCC: J1.+ Q1.S Q3.S C1.+
GND: J1.- Q2.S Q4.S R3.2 R4.2 C1.- J2.- J3.-
INA: J2.S R1.1
INB: J3.S R2.1
GA: R1.2 R3.1 Q1.G Q2.G
GB: R2.2 R4.1 Q3.G Q4.G
OA: Q1.D Q2.D J4.S
OB: Q3.D Q4.D J4.-
""", {"f0": 1e3, "supplies": {"VCC": {"net": "VCC", "volts": 5, "rise": 0}},
      "sources": {"INA": {"net": "INA", "type": "pulse", "v1": 0, "v2": 5, "freq": 1e3, "duty": 0.5, "rise": 50e-9},
                  "INB": {"net": "INB", "type": "pulse", "v1": 0, "v2": 5, "freq": 1e3, "duty": 0.5, "rise": 50e-9, "delay": 0.5e-3}},
      "extra": ["R_motor {OA} n_motor 10", "L_motor n_motor {OB} 1m"],
      "analyses": {"op": True, "tran": {"stop": 5e-3, "step": 2e-7, "start": 2e-3}}, "probes": ["OA", "OB"],
      "expectations": [{"id": "E1", "what": "bridge output swings rail to rail", "fn": "vpp", "net": "OA", "min": 4.5}]})
B("charge_pump_doubler", "Charge-pump voltage doubler (BSS84/BSS138 inverter + 2x BAT54), 5 V in, 100 kHz clock, ~9 V out",
  """
J1 PWR; J2 HDR2 CLK; J3 HDR2 VOUT
Q1 Q BSS84; Q2 Q BSS138; C1 C 1u; D1 D BAT54; D2 D BAT54; C2 CE 1u; C3 C 100n; R1 R 22
""", """
VCC: J1.+ Q1.S D1.A C3.1
GND: J1.- Q2.S C2.- C3.2 J2.- J3.-
CLK: J2.S Q1.G Q2.G
SW: Q1.D Q2.D R1.1
SWR: R1.2 C1.1
FLY: C1.2 D1.K D2.A
VOUT: D2.K C2.+ J3.S
""", sw_bench(5, "CLK", 5, 100e3, 2e-3, 5e-8,
  [{"id": "E1", "what": "output ~9 V", "fn": "vavg", "net": "VOUT", "min": 8.3, "max": 10}],
  loads={"VOUT": {"net": "VOUT", "r": 10000}}, probes=["SW", "VOUT"]))
REG = """
J1 PWR; J2 HDR2 VOUT
R1 R 1k; D1 Z 1N4733A; Q1 Q 2N2222A; R2 R 10; Q2 Q BC547B; C1 CE 10u; C2 C 100n
"""
REG_N = """
VCC: J1.+ R1.1 Q1.C C2.1
GND: J1.- {z_gnd} C1.- C2.2 J2.-
Z1: R1.2 {z_z} Q1.B Q2.C
X1: Q1.E R2.1 Q2.B
VOUT: R2.2 Q2.E C1.+ J2.S
"""
reg_b = {"supplies": {"VCC": {"net": "VCC", "volts": 12, "rise": 0}}, "loads": {"VOUT": {"net": "VOUT", "r": 100}},
         "analyses": {"op": True, "tran": {"stop": 1e-3, "step": 1e-6, "start": 0.5e-3}}, "probes": ["VOUT"],
         "params": [{"name": "rload", "label": "Load (ohm)", "target": "loads.VOUT.r", "min": 5, "max": 1000, "step": 5}],
         "expectations": [{"id": "E1", "what": "regulated output ~4.4 V", "fn": "vop", "net": "VOUT", "min": 4.0, "max": 4.8}]}
B("reg_series_zener", "Discrete series regulator 12 V -> 4.4 V (2N2222A pass, 1N4733A 5.1 V zener, BC547B current limit), 100 ohm load",
  REG, REG_N.format(z_gnd="D1.A", z_z="D1.K"), reg_b)
CCS = """
J1 PWR
R1 R 10k; Q1 Q BC547B{sym}; R2 R 33; Q2 Q BC547B; D1 LED Red; D2 LED Red
"""
CCS_N = """
VCC: J1.+ R1.1 D1.A
GND: J1.- R2.2 Q2.E
M1: D1.K D2.A
K2: D2.K Q1.C
B1: R1.2 Q1.B Q2.C
E1: Q1.E R2.1 Q2.B
"""
ccs_b = {"supplies": {"VCC": {"net": "VCC", "volts": 9, "rise": 0}}, "analyses": {"op": True}, "probes": [],
         "params": [{"name": "vcc", "label": "Supply (V)", "target": "supplies.VCC.volts", "min": 5, "max": 15, "step": 0.5}],
         "expectations": [{"id": "E1", "what": "LED current ~18 mA", "fn": "id", "ref": "D1", "min": 0.015, "max": 0.022}]}
B("led_ccs_bc547", "Two-transistor constant-current LED driver (2x BC547B, 33 ohm sense, ~18 mA), 9 V, 2 red LEDs", CCS.format(sym=""), CCS_N, ccs_b)
B("current_mirror_pnp", "Degenerated PNP current mirror (2x 2N3906, 1k emitter resistors) sourcing ~1.2 mA into a 2.2 kohm load, 12 V",
  """
J1 PWR; J2 HDR2 OUT
Q1 Q 2N3906; Q2 Q 2N3906; R1 R 8.2k; R2 R 2.2k; R3 R 1k; R4 R 1k
""", """
VCC: J1.+ R3.1 R4.1
EA: R3.2 Q1.E
EB: R4.2 Q2.E
GND: J1.- R1.2 R2.2 J2.-
BM: Q1.B Q1.C Q2.B R1.1
OUT: Q2.C R2.1 J2.S
""", {"supplies": {"VCC": {"net": "VCC", "volts": 12, "rise": 0}}, "analyses": {"op": True}, "probes": [],
      "expectations": [{"id": "E1", "what": "output voltage = Iref*2.2k ~2.7 V", "fn": "vop", "net": "OUT", "min": 2.4, "max": 3.1}]})
B("lna_bias_tee", "Remote-powered 100 MHz LNA (BFR92A shunt feedback), 9 V DC fed up the output coax through on-board bias tee L2/C5",
  """
J2 COAX IN; J3 COAX OUT_DC
Q1 Q BFR92A; R1 R 22k; R2 R 4.7k; R3 R 82; C2 C 10n; L1 L 1u; R4 R 1k; C3 C 1n; C1 C 1n; C5 C 1n; C4 C 100n; L2 L 2.2u; R5 R 22
""", """
VFEED: L2.2 R5.1 C4.1
VCC: R5.2 R1.1 L1.1
GND: R2.2 R3.2 C2.2 C4.2 J2.G J3.G
IN: J2.S C1.1
B1: C1.2 R1.2 R2.1 Q1.B C3.2
E1: Q1.E R3.1 C2.1
COL: Q1.C L1.2 R4.1 C5.1
FB: R4.2 C3.1
OUT_DC: C5.2 L2.1 J3.S
""", {"f0": 100e6, "supplies": {"VSUP": {"net": "VSUPPLY", "volts": 9, "rise": 0}},
      "sources": {"IN": {"net": "IN", "type": "sine", "amp": 0.005, "freq": 100e6, "rs": 50, "ac": 1}},
      "extra": ["L_tee {VSUPPLY} {OUT_DC} 10u", "C_tee {OUT_DC} {RX} 1n", "R_rx {RX} 0 50"],
      "analyses": {"op": True, "tran": {"stop": 60 / 100e6, "step": 1 / 6e9, "start": 30 / 100e6},
                   "ac": {"start": 5e6, "stop": 2e9, "points": 40}}, "probes": ["IN", "RX", "VCC"],
      "expectations": [{"id": "E1", "what": "gain at 100 MHz", "fn": "gain_db", "net": "RX", "f": 100e6, "ref_net": "IN", "min": 8},
                       {"id": "E2", "what": "LNA powered through the coax (VCC)", "fn": "vop", "net": "VCC", "min": 7}]})
B("rf_switch_fet", "RF switch (BSS138 series switch), CTRL 5 V = on, 50 ohm, 10 MHz",
  """
J2 COAX RF_A; J3 COAX RF_B; J4 HDR2 CTRL
Q1 Q BSS138; R1 R 10k; R2 R 10k; R3 R 10k
""", """
GND: R1.2 R2.2 J2.G J3.G J4.-
RF_A: J2.S Q1.D R1.1
RF_B: J3.S Q1.S R2.1
CTRL: J4.S R3.1
G1: R3.2 Q1.G
""", {"f0": 10e6, "sources": {"RF_A": {"net": "RF_A", "type": "sine", "amp": 0.05, "freq": 10e6, "rs": 50, "ac": 1},
                              "CTRL": {"net": "CTRL", "type": "dc", "volts": 5}},
      "loads": {"RF_B": {"net": "RF_B", "r": 50}},
      "analyses": {"op": True, "tran": {"stop": 2e-6, "step": 2e-9, "start": 1e-6}, "ac": {"start": 1e5, "stop": 1e9, "points": 30}},
      "probes": ["RF_A", "RF_B"],
      "params": [{"name": "ctrl", "label": "CTRL (V)", "target": "sources.CTRL.volts", "min": 0, "max": 5, "step": 5}],
      "expectations": [{"id": "E1", "what": "insertion loss at 10 MHz (on)", "fn": "gain_db", "net": "RF_B", "f": 10e6, "ref_net": "RF_A", "min": -1.5}]})
B("schmitt_trigger_bjt", "Emitter-coupled Schmitt trigger (2x BC547B), 9 V, slow sine in -> square out",
  """
J1 PWR; J2 HDR2 IN; J3 HDR2 OUT
Q1 Q BC547B; Q2 Q BC547B; R1 R 4.7k; R2 R 2.2k; R3 R 10k; R4 R 10k; R5 R 1k; R6 R 1k
""", """
VCC: J1.+ R1.1 R2.1
GND: J1.- R4.2 R5.2 J2.- J3.-
IN: J2.S R6.1
B1: R6.2 Q1.B
C1N: Q1.C R1.2 R3.1
B2: R3.2 R4.1 Q2.B
EM: Q1.E Q2.E R5.1
OUT: Q2.C R2.2 J3.S
""", {"f0": 1e3, "supplies": {"VCC": {"net": "VCC", "volts": 9, "rise": 0}},
      "sources": {"IN": {"net": "IN", "type": "sine", "amp": 2.5, "dc": 2.5, "freq": 1e3}},
      "analyses": {"op": True, "tran": {"stop": 5e-3, "step": 1e-6, "start": 2e-3}}, "probes": ["IN", "OUT"],
      "expectations": [{"id": "E1", "what": "square output swing", "fn": "vpp", "net": "OUT", "min": 3},
                       {"id": "E2", "what": "toggles at input frequency", "fn": "freq", "net": "OUT", "min": 900, "max": 1100}]})
B("monostable_bjt", "One-shot pulse generator (2x BC547B monostable, ~330 us pulse, diode-steered trigger), 9 V, triggered by positive edges",
  """
J1 PWR; J2 HDR2 TRIG; J3 HDR2 OUT
Q1 Q BC547B; Q2 Q BC547B; R1 R 2.2k; R2 R 2.2k; C1 C 10n; R3 R 47k; R4 R 10k; R5 R 47k; C2 C 1n; D1 D 1N4148; R6 R 10k; D2 D 1N4148; R7 R 47k
""", """
VCC: J1.+ R1.1 R2.1 R3.1
GND: J1.- Q1.E Q2.E R5.2 R6.2 R7.2 J2.- J3.-
C1N: Q1.C R1.2 C1.1
B2X: C1.2 R3.2 D1.A
B2: D1.K Q2.B R6.1
OUT: Q2.C R2.2 R4.1 J3.S
B1: R4.2 R5.1 Q1.B D2.K
TD: C2.2 D2.A R7.1
TRIG: J2.S C2.1
""", {"f0": 1e3, "supplies": {"VCC": {"net": "VCC", "volts": 9, "rise": 0}},
      "sources": {"TRIG": {"net": "TRIG", "type": "pulse", "v1": 0, "v2": 5, "freq": 1e3, "duty": 0.01, "rise": 100e-9}},
      "analyses": {"op": True, "tran": {"stop": 5e-3, "step": 5e-7, "start": 2e-3}}, "probes": ["TRIG", "OUT"],
      "expectations": [{"id": "E1", "what": "output pulse duty ~33 % (330 us / 1 ms)", "fn": "vavg", "net": "OUT", "min": 1.8, "max": 4.2}]})
B("led_driver_mosfet_ccs", "Constant-current LED driver (AO3400 + BC547B limiter, 27 ohm sense, ~22 mA), 5 V",
  """
J1 PWR
R1 R 10k; Q1 Q AO3400; R2 R 27; Q2 Q BC547B; D1 LED Red; C1 C 100n
""", """
VCC: J1.+ R1.1 D1.A C1.1
GND: J1.- R2.2 Q2.E C1.2
G1: R1.2 Q1.G Q2.C
KD: D1.K Q1.D
SRC: Q1.S R2.1 Q2.B
""", {"supplies": {"VCC": {"net": "VCC", "volts": 5, "rise": 0}}, "analyses": {"op": True}, "probes": [],
      "expectations": [{"id": "E1", "what": "LED current ~22 mA", "fn": "id", "ref": "D1", "min": 0.018, "max": 0.027}]})

# =====================================================================================================  PLANTED FAULTS
B("osc_colpitts_10m_b", "10 MHz common-base Colpitts oscillator (2N3904) with emitter-follower buffer, 9 V supply, 50 ohm output",
  COLPITTS_CB.format(q1="2N3904", q2="2N3904", r1="10k", r2="4.7k", re="2.2k", l="1u", c2="470p", c3="4.7n", cc="3.3p", r4="47k", r5="47k", r6="470"),
  COLPITTS_CB_NETS, osc(9, "OUT", 10.2e6), fault="C3 is 4.7 nF instead of ~470 pF: feedback ratio C2/(C2+C3) too small, the oscillator does not start")
B("amp_ce_tuned_10m7_b", "10.7 MHz tuned common-emitter IF amplifier (2N3904, LC tank) with emitter-follower buffer, 9 V, 50 ohm in/out",
  TUNED_CE.format(ct="470p"), TUNED_CE_N, amp(9, "IN", "OUT", 10.73e6, a=0.001, gmin=15, tuned=True),
  fault="Tank C3 is 470 pF: L1 1 uH + 470 pF resonates at ~7.3 MHz, not 10.7 MHz (should be ~220 pF)")
B("pa_class_c_14m_b", "14 MHz class-C power amplifier (2N3866, self-biased base) with pi/L output network, 24 V supply, 50 ohm",
  CLASSC, CLASSC_N, classc_bench(24), fault="At 24 V the collector swings to ~2x Vcc (~48 V) > 2N3866 VCEO 30 V (and VCBO 55 V margin gone)")
B("led_ccs_bc547_b", "Two-transistor constant-current LED driver (2x BC547B, 33 ohm sense, ~18 mA), 9 V, 2 red LEDs",
  CCS.format(sym=" {sym=Q_NPN_EBC}"), CCS_N, ccs_b,
  fault="Q1 uses symbol Q_NPN_EBC with a TO-92 footprint but BC547B pinout is C-B-E (pin 1 = collector): collector and emitter swapped on the PCB")
B("sw_lowside_led_24v", "24 V LED string switch (2N7000), gate driven directly by the 0-24 V control signal at 1 kHz",
  SWLED.format(rl="1.1k"), SWLED_N, sw_bench(24, "CTRL", 24, 1e3, 3e-3, 1e-6,
  [{"id": "E1", "what": "MOSFET fully on (drain low)", "fn": "vmin", "net": "DRN", "max": 0.3}], probes=["CTRL", "DRN"]),
  fault="Gate driven 0-24 V: VGS 24 V exceeds 2N7000 VGS max +-20 V (needs a divider/zener clamp)")
B("boost_irlz44n_b", "Boost converter 5 V -> 12 V (IRLZ44N, 1N5819), 100 kHz gate drive, 100 ohm load",
  BOOST, BOOST_N.format(d_sw="D1.K", d_out="D1.A"), boost_b,
  fault="D1 reversed (cathode on switch node): output never boosts, inductor flyback has no path -> MOSFET avalanches (VDS >> 55 V)")
B("osc_xtal_pierce_10m_b", "10 MHz Pierce crystal oscillator (2N3904) with emitter-follower buffer, 9 V, 50 ohm output",
  """
J1 PWR; J2 COAX OUT
Q1 Q 2N3904; Q2 Q 2N3904; Y1 Y 10MHz
R2 R 2.2k; C1 C 330p; C2 C 100p; C4 C 100n
C5 C 10p; R4 R 47k; R5 R 47k; R6 R 470; C6 C 100n
""", """
VCC: J1.+ R2.1 C4.1 R4.1 Q2.C
GND: J1.- C1.2 C2.2 C4.2 Q1.E R5.2 R6.2 J2.G
B1: Q1.B Y1.2 C1.1
COL: Q1.C R2.2 Y1.1 C2.1 C5.1
B2: C5.2 R4.2 R5.1 Q2.B
E2: Q2.E R6.1 C6.1
OUT: C6.2 J2.S
""", osc(9, "OUT", 10e6, cycles=3000, tol=0.01, kick="COL", extra={"parts": {"Y1": {"type": "crystal", "freq": 10e6, "Rm": 25, "Cm": 2e-14, "C0": 5e-12, "kick": 1e-4}}}),
  fault="Base bias resistor (collector-base 470k) missing: Q1 has no DC base current, it is cut off and cannot oscillate")
B("amp_broadband_bfr92a_b", "Broadband 10-500 MHz shunt-feedback amplifier (BFR92A), 9 V, 50 ohm in/out",
  BB_FB.format(re="22").replace("R1 R 22k", "R1 R 10k"), BB_FB_N, amp(9, "IN", "OUT", 100e6, a=0.01, gmin=8),
  fault="Bias resistors wrong (R1 10k, R3 22 ohm): Ic ~32 mA rms exceeds BFR92A IC max 25 mA (design: 22k / 82 ohm, ~9 mA)")
B("reg_series_zener_b", "Discrete series regulator 12 V -> 4.4 V (2N2222A pass, 1N4733A 5.1 V zener, BC547B current limit), 100 ohm load",
  REG, REG_N.format(z_gnd="D1.K", z_z="D1.A"), reg_b,
  fault="Zener D1 reversed (anode on reference node): reference is a forward diode drop ~0.7 V so the output is ~0 V")
B("pa_class_e_7m_b", "7 MHz class-E power amplifier (IRF510), 36 V supply, 0-10 V gate drive, 50 ohm", CLASSE, CLASSE_N, classe_bench(36),
  fault="Class-E drain peaks at ~3.6x Vcc = ~128 V at 36 V supply, exceeding IRF510 VDS 100 V")
B("amp_cascode_100m_b", "100 MHz tuned cascode amplifier (2x BFR92A), 9 V, 50 ohm in/out",
  CASC.format(c2="C2 C 1n; ").replace("R3 R 2.2k; ", ""), CASC_N.format(c2g="C2.2 ", c2b="C2.1").replace("GND: J1.- R3.2 ", "GND: J1.- ").replace("B1: R2.2 R3.1 Q1.B", "B1: R2.2 Q1.B"),
  amp(9, "IN", "OUT", 100e6, a=0.002, gmin=10, tuned=True),
  fault="Bottom bias resistor R3 (B1 to GND, 2.2k) missing: Q1 base pulled up through R2 -> Ic ~21 mA instead of ~5.5 mA (86 % of BFR92A IC max), tank detuned")
B("osc_vco_varactor_45m_b", "40 MHz VCO: common-base Colpitts (BFR92A) tuned by BB910 varactor, VTUNE 1-8 V input, 5 V, 50 ohm output",
  COLPITTS_CB.format(q1="BFR92A", q2="BFR92A", r1="6.8k", r2="3.3k", re="1k", l="180n", c2="100p", c3="330p", cc="0.5p", r4="10k", r5="10k", r6="220")
  + "C8 C 22p; D1 VAR BB910; R7 R 100k; C9 C 1n; J3 HDR2 VTUNE",
  COLPITTS_CB_NETS.replace("TANK: L1.2 Q1.C C2.1 C5.1", "TANK: L1.2 Q1.C C2.1 C5.1 C8.1").replace("GND: J1.-", "GND: J1.- D1.K C9.2 J3.-")
  + "VAR: C8.2 D1.A R7.2\nVTUNE: J3.S R7.1 C9.1\n",
  osc(5, "OUT", 40e6, tol=0.15, extra={"sources": {"VTUNE": {"net": "VTUNE", "type": "dc", "volts": 4}},
      "more_expectations": [{"id": "E4", "what": "varactor reverse-biased at VTUNE (no DC drop across R7)", "fn": "vop", "net": "VAR", "min": 3.8}]}),
  fault="Varactor D1 reversed (anode to the tuning node): VTUNE forward-biases it, no voltage-controlled capacitance (no tuning)")
