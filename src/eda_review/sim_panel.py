#!/usr/bin/env python3
"""Three-agent simulation panel for boards without an MCU.

  sim-builder     writes the test bench / GUI (eda_review/sim/bench.json) from the netlist, BOM and datasheets, and runs it
  sim-verifier    independently verifies the bench against the design + datasheets and judges the simulation results
  sim-challenger  cross-examines the verification; builder and verifier must answer every challenge with evidence or concede
Anything still disputed after round 2 is handed to the user (ask_user) - Claude asks and records the answer with `decide`.

Ledger: <design>/eda_review/sim/panel.json
usage: sim_panel.py run DESIGN [--rebuild]       full headless panel (claude -p sessions)
       sim_panel.py status DESIGN | decide DESIGN --item ID --answer TEXT | brief DESIGN --role ROLE | write-agents DIR
       sim_panel.py record DESIGN --role ROLE --json FILE      (record a subagent's JSON output when run as plugin agents)
"""
import argparse, concurrent.futures as cf, json, os, re, shutil, subprocess, sys, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import edaenv, analog_sim

HERE = Path(__file__).resolve().parent
PY = sys.executable
SIM = f"{PY} {HERE / 'analog_sim.py'}"

COMMON = f"""You are part of a three-agent panel that simulates an electronics board WITHOUT a microcontroller (transistor,
MOSFET, RF and analog circuits) in ngspice and builds the user's virtual-lab GUI from the bench file.
Tools you can run (Bash):
  {SIM} DESIGN --describe              parts, pin functions per pin NUMBER, symbol, footprint, nets, notes on the schematic,
                                        matched SPICE models with their bundled ratings, and the bench file format
  {SIM} DESIGN [--bench F] [--set p=v]  runs the bench; prints operating point, measurements, stress vs ratings, expectations
  {SIM} DESIGN --json                    same, full JSON
Datasheets: DESIGN/eda_review/datasheets/*.txt (index.json maps refs -> file). grep them; quote with file:line.
Rules: every number you rely on must come from a datasheet (quote it), the schematic notes, or a formula you show.
Do not invent part data. If a datasheet is missing say so. Never edit the user's design files (.kicad_*).
Physical pinout matters: the netlist pin NUMBERS are the footprint pads. Check them against the datasheet package pinout
(TO-92 / SOT-23 pin orders differ between part families and vendors)."""

ROLES = {
 "sim-builder": {"title": "Bench builder (writes the simulation + GUI from datasheets and BOM)", "write": True, "focus": """
Write DESIGN/eda_review/sim/bench.json so the circuit can be simulated and shown in the virtual lab:
1. Run --describe. Work out what the board is for (schematic notes, connectors, topology).
2. Supplies: on the power nets at the voltage the notes/datasheets say (respect abs-max ratings). RF/signal inputs: sources
   with realistic amplitude/frequency and source resistance (50 ohm for coax). Outputs: loads the notes call for (50 ohm coax
   unless stated). Oscillators: supply "rise": 0 and a small "kicks" pulse into the tank so they start from their bias point.
   Inductors: set "f0" and "inductor_q" (or parts.Lx.q/rser) from the inductor data you have; crystals/transformers need
   parts.Yx / parts.Tx parameters - state where they come from.
3. analyses: op + tran long enough to reach steady state (start = beginning of the measured window) + ac for amplifiers.
4. probes: the nets a technician would scope. params: 2-5 sliders that matter (supply, drive level, tuning voltage, load).
5. limits: per transistor/MOSFET/diode the datasheet absolute-maximum values you verified (vce_max, vcb_max, veb_max, ic_max,
   pd_max | vds_max, vgs_max, id_max, pd_max | vr_max, if_max) each with "source": "file:line quote".
6. expectations: what the design must do according to its notes/intent and the datasheets (frequency, gain, output power,
   efficiency, regulated voltage, LED current, ...), each with min/max and "source" (formula with values or datasheet quote).
   Use fn names from the bench format. Do NOT tune expectations to whatever the simulation shows - derive them first.
7. Run the simulator, fix bench errors (not the design), and keep "intent" = one sentence on what the board should do.
Report the assumptions you had to make.""",
  "out": {"bench_path": "string", "intent": "string", "assumptions": ["string"], "citations": ["string"], "notes": "string"}},
 "sim-verifier": {"title": "Verifier (checks the bench and judges the results)", "write": False, "focus": """
Independently verify the builder's bench and the simulation results:
A. Faithfulness: supplies/sources/loads on the right nets with values justified by the notes/datasheets; nothing that makes
   the design look better or worse than reality (e.g. ideal parts, missing loads, an oscillator kicked into a fake start).
B. Models & pinout: each transistor/diode model matches the MPN; pin functions per pad match the datasheet package pinout.
C. Limits: the datasheet abs-max values are correct (re-grep them).
D. Expectations: re-derive each min/max yourself (show the formula). Are important behaviours missing?
E. Results: run the bench (try --set variations when useful) and explain every FAIL / stress WARN/FAIL / no-oscillation as a
   design issue or a bench issue. List real design problems as design_findings with evidence.
Verdict per item: confirm (correct), challenge (doubtful - ask a precise question), reject (wrong).""",
  "out": {"items": [{"id": "string", "kind": "bench|model|limit|expectation|result", "verdict": "confirm|challenge|reject",
                     "claim": "string", "reasoning": "string", "question": "string", "citations": ["string"]}],
          "design_findings": [{"id": "string", "severity": "error|warning|info", "refs": ["string"], "message": "string", "evidence": "string"}],
          "overall": "design_ok|design_has_problems|bench_invalid|unsure", "summary": "string"}},
 "sim-challenger": {"title": "Challenger (cross-examines the verification)", "write": False, "focus": """
Cross-examine the verifier's conclusions (and the builder's bench where the verifier accepted it):
- Every "confirm" that is not backed by a datasheet quote, formula or simulation number is suspect.
- Look for what both missed: pinout vs package, abs-max stress at start-up or peaks, unrealistic stimuli/loads/kicks,
  expectations tuned to the result, design findings that are really bench artefacts (or the reverse).
- Re-run the simulator with --set to test your doubts. Raise only challenges you can state precisely; agree with the rest.
In the final round you see the answers: mark each challenge resolved (answer convincing, or conceded) or still_disputed.""",
  "out": {"challenges": [{"id": "string", "target": "string", "to": "sim-builder|sim-verifier", "question": "string",
                          "reasoning": "string", "severity": "high|medium|low"}],
          "rulings": [{"id": "string", "status": "resolved|still_disputed", "reason": "string"}],
          "agree": ["string"], "summary": "string"}},
 "responder": {"title": "Answer challenges", "write": False, "focus": "", "out": {
     "answers": [{"id": "string", "response": "string", "concede": "boolean", "citations": ["string"]}], "bench_changed": "boolean"}},
}


def _schema(role):
    def conv(x):
        if isinstance(x, dict): return {"type": "object", "properties": {k: conv(v) for k, v in x.items()}, "required": list(x)}
        if isinstance(x, list): return {"type": "array", "items": conv(x[0])}
        if x == "boolean": return {"type": "boolean"}
        return {"type": "string"}
    return conv(ROLES[role]["out"])


def paths(design):
    pj = edaenv.find_project(design); d = Path(pj["dir"]) / "eda_review" / "sim"; d.mkdir(parents=True, exist_ok=True)
    return pj, d, d / "panel.json"


def load(design):
    pj, d, lp = paths(design)
    led = json.loads(lp.read_text()) if lp.exists() else {"design": str(pj["dir"]), "rounds": [], "status": "new", "ask_user": [], "decisions": []}
    return pj, d, lp, led


def save(lp, led):
    lp.write_text(json.dumps(led, indent=1))


def prompt(role, design, context):
    r = ROLES[role]
    out = json.dumps(r["out"], indent=1)
    return f"""{COMMON}

## Your role: {r['title']}
{r['focus']}

DESIGN = {design}
{context}

## Output
Finish with ONLY a JSON object of this shape:
{out}"""


def _claude():
    return os.environ.get("EDA_REVIEW_CLAUDE") or shutil.which("claude")


def call(role, pj, text, timeout=1800, schema_role=None):
    if not _claude(): raise SystemExit("claude CLI not found: run the panel as plugin subagents (sim-builder, sim-verifier, sim-challenger)")
    write = ROLES[role]["write"]
    tools = "Read,Grep,Glob,Bash" + (",Write,Edit" if write else "")
    allowed = ["Read", "Grep", "Glob", "Bash(python3:*)", f"Bash({PY}:*)", "Bash(grep:*)", "Bash(ls:*)", "Bash(cat:*)", "Bash(head:*)",
               "Bash(sed:*)", "Bash(mkdir:*)"] + ([f"Write(/{pj['dir']}/eda_review/**)", f"Edit(/{pj['dir']}/eda_review/**)"] if write else [])  # '//' = absolute path
    cmd = [_claude(), "-p", "--output-format", "json", "--json-schema", json.dumps(_schema(schema_role or role)), "--no-session-persistence",
           "--strict-mcp-config", "--mcp-config", '{"mcpServers":{}}', "--setting-sources", "project", "--disable-slash-commands",
           "--tools", tools, "--allowedTools", *allowed, "--add-dir", str(pj["dir"]), str(HERE)]
    if os.environ.get("EDA_REVIEW_PANEL_MODEL"): cmd += ["--model", os.environ["EDA_REVIEW_PANEL_MODEL"]]
    env = {k: v for k, v in os.environ.items() if k not in ("CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT")}
    t = time.time()
    p = subprocess.run(cmd, input=text, capture_output=True, text=True, timeout=timeout, cwd=str(pj["dir"]), env=env)
    try:
        d = json.loads(p.stdout)
    except ValueError:
        raise RuntimeError(f"{role} failed: {(p.stderr or p.stdout)[-500:]}")
    if d.get("is_error"): raise RuntimeError(f"{role}: {str(d.get('result'))[:400]}")
    v = d.get("structured_output")
    if v is None:
        m = re.search(r"\{.*\}", d.get("result", ""), re.S)
        v = json.loads(m.group(0)) if m else None
    if v is None: raise RuntimeError(f"{role} returned no JSON: {str(d)[:300]}")
    v["_meta"] = {"cost_usd": d.get("total_cost_usd"), "seconds": round(time.time() - t), "turns": d.get("num_turns")}
    return v


def sim_text(design, bench_path):
    try:
        bench = json.loads(Path(bench_path).read_text())
        res = analog_sim.run(design, bench)
        return analog_sim.summary(res), res
    except BaseException as e:  # noqa: BLE001
        return f"simulation failed: {e}", None


def _fmt(obj):
    return json.dumps({k: v for k, v in obj.items() if k != "_meta"}, indent=1)


def run(design, rebuild=False, log=print):
    pj, d, lp, led = load(design)
    bench_path = d / "bench.json"
    led["rounds"] = [] if rebuild or not bench_path.exists() else led["rounds"]
    R = {x["role"] + str(x.get("round", 1)): x for x in led["rounds"]}

    def rec(role, rnd, out):
        led["rounds"] = [x for x in led["rounds"] if not (x["role"] == role and x.get("round", 1) == rnd)]
        led["rounds"].append({"role": role, "round": rnd, "at": time.strftime("%Y-%m-%d %H:%M:%S"), "output": out}); save(lp, led)
        R[role + str(rnd)] = led["rounds"][-1]

    # 1. builder
    if "sim-builder1" not in R or rebuild or not bench_path.exists():
        log("builder: writing bench ...")
        rec("sim-builder", 1, call("sim-builder", pj, prompt("sim-builder", pj["dir"], "Write the bench now.")))
    if not bench_path.exists(): raise SystemExit("builder did not write eda_review/sim/bench.json")
    st, res = sim_text(design, bench_path)
    led["sim_round1"] = st
    # 2. verifier
    b_out = R["sim-builder1"]["output"]
    ctx = f"Builder's report:\n{_fmt(b_out)}\n\nBench file: {bench_path}\n\nSimulation result:\n{st}"
    if "sim-verifier1" not in R:
        log("verifier: checking ...")
        rec("sim-verifier", 1, call("sim-verifier", pj, prompt("sim-verifier", pj["dir"], ctx)))
    v_out = R["sim-verifier1"]["output"]
    # 3. challenger
    if "sim-challenger1" not in R:
        log("challenger: cross-examining ...")
        rec("sim-challenger", 1, call("sim-challenger", pj, prompt("sim-challenger", pj["dir"], ctx + f"\n\nVerifier's report:\n{_fmt(v_out)}")))
    ch = R["sim-challenger1"]["output"].get("challenges", [])
    # 4. answers
    if ch:
        for who in ("sim-builder", "sim-verifier"):
            mine = [c for c in ch if c.get("to") == who]
            if not mine or who + "2" in R: continue
            log(f"{who}: answering {len(mine)} challenge(s) ...")
            extra = ("You may correct the bench file if a challenge shows it is wrong (say so: bench_changed=true). "
                     if who == "sim-builder" else "")
            text = prompt(who, pj["dir"], ctx + f"\n\nVerifier's report:\n{_fmt(v_out)}\n\nCHALLENGES addressed to you:\n{json.dumps(mine, indent=1)}\n\n"
                          f"Answer EACH challenge by id: give evidence (datasheet quote, formula, simulation run) or concede. {extra}"
                          "Use the responder JSON shape below instead of your usual output.")
            text = text.rsplit("## Output", 1)[0] + "## Output\nFinish with ONLY a JSON object:\n" + json.dumps(ROLES["responder"]["out"], indent=1)
            rec(who, 2, call(who, pj, text, schema_role="responder"))
        st2, res = sim_text(design, bench_path)
        led["sim_final"] = st2
        if "sim-challenger2" not in R:
            log("challenger: final ruling ...")
            answers = {w: R[w + "2"]["output"] for w in ("sim-builder", "sim-verifier") if w + "2" in R}
            rec("sim-challenger", 2, call("sim-challenger", pj, prompt("sim-challenger", pj["dir"],
                ctx + f"\n\nVerifier's report:\n{_fmt(v_out)}\n\nYour challenges:\n{json.dumps(ch, indent=1)}\n\nAnswers:\n"
                f"{json.dumps({k: {kk: vv for kk, vv in v.items() if kk != '_meta'} for k, v in answers.items()}, indent=1)}\n\n"
                f"Simulation after answers:\n{st2}\n\nFINAL ROUND: give a ruling for every challenge id.")))
    return finalize(design)


def finalize(design):
    pj, d, lp, led = load(design)
    R = {x["role"] + str(x.get("round", 1)): x["output"] for x in led["rounds"]}
    v = R.get("sim-verifier1", {}); ch = R.get("sim-challenger1", {}).get("challenges", [])
    rulings = {r["id"]: r for r in R.get("sim-challenger2", {}).get("rulings", [])}
    answers = {a["id"]: a for w in ("sim-builder2", "sim-verifier2") for a in R.get(w, {}).get("answers", [])}
    ask = []
    for c in ch:
        a = answers.get(c["id"], {}); r = rulings.get(c["id"], {})
        if a.get("concede"): c["outcome"] = "conceded"
        elif r.get("status") == "resolved": c["outcome"] = "resolved"
        elif r.get("status") == "still_disputed" or (not r and not a):
            c["outcome"] = "disputed"
            ask.append({"id": c["id"], "question": c["question"], "challenger": c.get("reasoning", ""),
                        "answer": a.get("response", "(no answer)"), "ruling": r.get("reason", ""), "target": c.get("target")})
        else: c["outcome"] = "resolved"
    decided = {x["item"] for x in led.get("decisions", [])}
    led["ask_user"] = [x for x in ask if x["id"] not in decided]
    led["challenges"] = ch
    led["design_findings"] = v.get("design_findings", [])
    led["overall"] = v.get("overall")
    st, res = sim_text(design, d / "bench.json") if (d / "bench.json").exists() else ("", None)
    led["result_summary"] = st
    led["status"] = "ask_user" if led["ask_user"] else ("verified" if led["rounds"] else "new")
    led["cost_usd"] = round(sum((x["output"].get("_meta") or {}).get("cost_usd") or 0 for x in led["rounds"]), 3)
    save(lp, led)
    return {"status": led["status"], "overall": led["overall"], "design_findings": led["design_findings"],
            "challenges": [{k: c.get(k) for k in ("id", "to", "question", "outcome")} for c in ch],
            "ask_user": led["ask_user"], "cost_usd": led["cost_usd"], "simulation": st,
            "next": ("ASK THE USER each ask_user item (show both positions), then record it with decide." if led["ask_user"]
                     else "Show the user the virtual lab (analog_lab) and the design findings.")}


def decide(design, item, answer):
    pj, d, lp, led = load(design)
    led.setdefault("decisions", []).append({"item": item, "answer": answer, "at": time.strftime("%Y-%m-%d %H:%M:%S")})
    save(lp, led)
    return finalize(design)


def record(design, role, rnd, data):
    pj, d, lp, led = load(design)
    led["rounds"] = [x for x in led["rounds"] if not (x["role"] == role and x.get("round", 1) == rnd)]
    led["rounds"].append({"role": role, "round": rnd, "at": time.strftime("%Y-%m-%d %H:%M:%S"), "output": data}); save(lp, led)
    return {"recorded": role, "round": rnd}


def brief(design, role):
    pj, d, lp, led = load(design)
    R = {x["role"] + str(x.get("round", 1)): x["output"] for x in led["rounds"]}
    ctx = ""
    if role != "sim-builder" and (d / "bench.json").exists():
        st, _ = sim_text(design, d / "bench.json")
        ctx = f"Builder's report:\n{_fmt(R.get('sim-builder1', {}))}\n\nBench file: {d / 'bench.json'}\n\nSimulation result:\n{st}"
        if role == "sim-challenger": ctx += f"\n\nVerifier's report:\n{_fmt(R.get('sim-verifier1', {}))}"
    return prompt(role, pj["dir"], ctx)


def write_agents(dest):
    """Plugin agent files. They must be machine-independent: the simulator commands become the connector's MCP tools
    (the brief the main session pastes in has the exact local script paths)."""
    dest = Path(dest); dest.mkdir(parents=True, exist_ok=True)
    common = re.sub(r"Tools you can run \(Bash\):.*?(?=Datasheets:)", """Tools: the eda-review MCP tools analog_describe(DESIGN) (parts, pin functions per pad NUMBER, nets, notes, matched
SPICE models with their bundled ratings, bench file format) and analog_simulate(DESIGN, set_params={...}, as_json) (runs
eda_review/sim/bench.json: operating point, measurements, stress vs ratings, expectations). If the prompt you were given
lists script commands instead, use those (Bash).
""", COMMON, flags=re.S)
    for role in ("sim-builder", "sim-verifier", "sim-challenger"):
        r = ROLES[role]
        (dest / f"{role}.md").write_text(f"""---
name: {role}
description: eda-review analog simulation panel - {r['title']}. For boards without a microcontroller. Launch with the text from the sim_panel_brief tool as prompt; returns the JSON it asks for (record it with sim_panel_record).
---

{common}

## Your role: {r['title']}
{r['focus']}

## Output
Finish with ONLY a JSON object of this shape:
{json.dumps(r['out'], indent=1)}
""")
    return sorted(p.name for p in dest.glob("sim-*.md"))


def main():
    ap = argparse.ArgumentParser(); sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("run"); s.add_argument("design"); s.add_argument("--rebuild", action="store_true")
    for n in ("status", "finalize"): sub.add_parser(n).add_argument("design")
    s = sub.add_parser("decide"); s.add_argument("design"); s.add_argument("--item", required=True); s.add_argument("--answer", required=True)
    s = sub.add_parser("brief"); s.add_argument("design"); s.add_argument("--role", required=True, choices=["sim-builder", "sim-verifier", "sim-challenger"])
    s = sub.add_parser("record"); s.add_argument("design"); s.add_argument("--role", required=True); s.add_argument("--round", type=int, default=1)
    s.add_argument("--json", required=True)
    s = sub.add_parser("write-agents"); s.add_argument("dest")
    a = ap.parse_args()
    if a.cmd == "run": out = run(a.design, a.rebuild, log=lambda m: print(m, file=sys.stderr, flush=True))
    elif a.cmd in ("status", "finalize"): out = finalize(a.design)
    elif a.cmd == "decide": out = decide(a.design, a.item, a.answer)
    elif a.cmd == "brief": print(brief(a.design, a.role)); return
    elif a.cmd == "record": out = record(a.design, a.role, a.round, json.loads(Path(a.json).read_text()))
    else: out = write_agents(a.dest)
    print(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()
