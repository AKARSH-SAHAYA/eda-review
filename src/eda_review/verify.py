#!/usr/bin/env python3
"""Cross-examination of review conclusions by a panel of 4-5 verifier agents.

Protocol (ledger: <project>/eda_review/verification.json, keyed by the issue's stable uid):
  round 1  every applicable verifier gives a verdict on the claim: confirm | challenge | reject (+ question, citations)
  answer   the reviewer (main Claude) must answer every challenge/reject with evidence - or concede
  round 2  each challenger re-judges, seeing the justification
  finalize verified (all but at most one confirm, no reject) | withdrawn (conceded or >= half reject) | disputed

Verifiers run either as Claude Code subagents (plugin agents eda-review:<role>, driven by the skill) or headless
(`claude -p`, started by this module: `cross_examine`) for clients without subagents.

usage:
  verify.py brief    <project> [--issue ID ...] [--max 10]
  verify.py verdict  <project> --issue ID --verifier ROLE --verdict confirm|challenge|reject --reasoning TEXT [--question Q] [--cite C ...] [--severity S] [--round N]
  verify.py justify  <project> --issue ID --verifier ROLE --response TEXT [--cite C ...] [--concede]
  verify.py run      <project> [--issue ID ...] [--round 1|2] [--max 10]      # headless verifiers via `claude -p`
  verify.py finalize <project> [--issue ID ...]
  verify.py status   <project>
"""
import argparse, concurrent.futures as cf, datetime, hashlib, json, os, re, shutil, subprocess, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import edaenv

HERE = Path(__file__).resolve().parent
SEV = {"error": 0, "warning": 1, "info": 2}
SKIP = {"env", "tool", "bom", "datasheet"}
PCB_CATS = re.compile(r"pcb|drc|distance|trace|track|clearance|placement|layout|width|unconnected|outline", re.I)

COMMON = """You are one verifier on a panel that cross-examines a single conclusion from an electronics design review
(KiCad project). Your job is NOT to agree: check the claim independently against primary evidence and return a verdict.
- confirm   : you checked it yourself and it is correct and fairly rated.
- challenge : something is unproven, imprecise, mis-cited, or the severity looks wrong -> ask ONE precise question the
              reviewer must answer with evidence.
- reject    : you found evidence that the claim is false or not a real problem.
Never confirm from memory alone. Quote the datasheet text / netlist lines / measurements you used in `citations`.
Do not modify any project file. Be concise. Return only the JSON verdict."""

ROLES = {
    "datasheet-auditor": {
        "title": "Datasheet auditor",
        "focus": """Verify every datasheet-based statement in the claim. Open the datasheet text files (paths given) and find
the quoted sentence/table yourself (grep). Check it really says that, applies to THIS part number / package / variant /
operating condition, and is not taken out of context (e.g. a note that applies only to another mode). If the claim has no
datasheet basis but needs one, challenge. If a required datasheet is missing, say so.""",
        "applies": lambda it: True},
    "netlist-tracer": {
        "title": "Netlist tracer",
        "focus": """Verify every connectivity fact in the claim against the schematic netlist: which pins are on which nets, what is
(not) connected, component values, strap pins. Re-derive them yourself with the command given; do not trust the claim's
description. Challenge any fact that does not match, or that ignores a connection that changes the conclusion
(e.g. an internal pull-up, a resistor on another sheet, a no-connect flag).""",
        "applies": lambda it: it.get("where") == "schematic" or bool(it.get("refs"))},
    "electrical-analyst": {
        "title": "Electrical analyst",
        "focus": """Check the engineering reasoning: does the stated consequence actually follow? Recompute any numbers
(currents, voltages, thresholds, dissipation, timing, I2C addresses, RC constants) from datasheet values. Judge whether the
severity is right (error = board will not work / will be damaged; warning = works out of spec / risky; info = advice).
Challenge overstated or understated severity and unsupported consequences.""",
        "applies": lambda it: True},
    "pcb-inspector": {
        "title": "PCB inspector",
        "focus": """Verify the layout facts on the .kicad_pcb: positions, distances, track widths/lengths, clearances, which
cap serves which pad, zones. Measure them yourself with KiCad's Python (/usr/bin/python3 -c 'import pcbnew; ...') or by
reading the file. Challenge any number that does not match your measurement or a conclusion that ignores the layout
(e.g. a pour that provides the connection).""",
        "applies": lambda it: it.get("where") == "pcb" or bool(PCB_CATS.search(it.get("category", "")))},
    "devils-advocate": {
        "title": "Devil's advocate",
        "focus": """Argue for the design. Look actively for reasons the flagged item is intentional or acceptable: internal
pull-ups/terminations, an alternative configuration the datasheet allows, a mode where the pin may float, low currents
that make the margin irrelevant, the issue being a tool artefact (library symbol, ERC pin type, net naming). Confirm only if
you cannot build a credible defence; reject if your defence is backed by evidence; challenge if the reviewer must rule it out.""",
        "applies": lambda it: True},
}

SCHEMA = {"type": "object", "additionalProperties": False,
          "required": ["verdict", "confidence", "reasoning", "question", "citations", "severity_opinion"],
          "properties": {"verdict": {"type": "string", "enum": ["confirm", "challenge", "reject"]},
                         "confidence": {"type": "number", "minimum": 0, "maximum": 1},
                         "reasoning": {"type": "string"},
                         "question": {"type": "string", "description": "for challenge/reject: the question the reviewer must answer; else empty"},
                         "citations": {"type": "array", "items": {"type": "string"}},
                         "severity_opinion": {"type": "string", "enum": ["error", "warning", "info", "not_an_issue"]}}}


# ---------------------------------------------------------------- ledger helpers
def _paths(project):
    pj = edaenv.find_project(project); rv = pj["dir"] / "eda_review"
    return pj, rv, rv / "issues.json", rv / "verification.json"


def _uid(it):
    return it.get("uid") or hashlib.sha1(f"{it.get('category')}|{it.get('where')}|{it.get('message')}".encode()).hexdigest()[:10]


def _load(project):
    pj, rv, ip, vp = _paths(project)
    data = json.loads(ip.read_text())
    led = json.loads(vp.read_text()) if vp.exists() else {"claims": {}}
    return pj, rv, ip, vp, data, led


def _save(ip, vp, data, led):
    ip.write_text(json.dumps(data, indent=2)); vp.write_text(json.dumps(led, indent=2))


def _find(data, key):
    return next((i for i in data["issues"] if i["id"] == key or i.get("uid") == key), None)


def panel_for(it):
    return [r for r, d in ROLES.items() if d["applies"](it)]


def select(data, ids=None, max_claims=10):
    if ids:
        return [i for i in (_find(data, k) for k in ids) if i]
    cand = [i for i in data["issues"] if i.get("category") not in SKIP and SEV.get(i["severity"], 3) <= 1]
    # reviewer conclusions first (they carry the reasoning), then automated errors, then warnings
    cand.sort(key=lambda i: (SEV[i["severity"]], 0 if i.get("source") == "claude" else 1))
    return cand[:max_claims]


def _now():
    return datetime.datetime.now().isoformat(timespec="seconds")


# ---------------------------------------------------------------- briefs
def claim_block(pj, it, nl=None):
    nl = nl or edaenv.netlist(pj)
    refs = it.get("involved_refs") or it.get("refs") or []
    comp = [f"{r}: {nl['components'][r]['value']} | {nl['components'][r]['lib_id']} | {nl['components'][r]['footprint']}"
            for r in refs if r in nl["components"]]
    nets = [n for n in nl["nets"] if any(nd["ref"] in refs for nd in n["nodes"])][:25]
    def nodes(n):  # big nets: always show the involved parts' pins, summarise the rest
        if len(n["nodes"]) <= 14: sel, rest = n["nodes"], 0
        else:
            sel = [d for d in n["nodes"] if d["ref"] in refs]; rest = len(n["nodes"]) - len(sel)
        return " ".join(f"{d['ref']}.{d['pin']}({d.get('pinfunction') or ''})" for d in sel) + (f"  (+{rest} other pins)" if rest else "")
    netl = [f"{n['name']}: {nodes(n)}" for n in nets]
    idx_p = pj["dir"] / "eda_review" / "datasheets" / "index.json"
    idx = json.loads(idx_p.read_text()) if idx_p.exists() else {}
    files = sorted({v["text"] for k, v in idx.items() if v.get("status") == "ok" and any(r in k.split(",") for r in refs)})
    ev = "\n".join(f"  [{e['part']} line {e['line']}] " + e["text"].replace("\n", " / ")[:400] for e in (it.get("datasheet_evidence") or [])[:5])
    loc = f"{it['where']} @ ({it['x']:.2f}, {it['y']:.2f}) mm" if it.get("x") is not None else it.get("where")
    return f"""CLAIM {it['id']} (uid {_uid(it)}) — severity {it['severity']}, category {it['category']}, source {it.get('source')}
Location: {loc}; refs: {', '.join(it.get('refs') or []) or '-'}
Statement: {it['message']}
Proposed fix: {it.get('suggestion') or '-'}

PROJECT: {pj['dir']}  (schematic {pj['sch'].name if pj['sch'] else '-'}, PCB {pj['pcb'].name if pj['pcb'] else '-'}{', imported design ' + str(pj.get('design')) if pj.get('design') else ''})
Parts involved:
  """ + "\n  ".join(comp or ["-"]) + """
Nets touching them (ref.pin(function)):
  """ + "\n  ".join(netl or ["-"]) + f"""
Datasheet text files: {', '.join(files) or 'none downloaded'}
Datasheet passages found automatically (verify them, they may be incomplete):
{ev or '  none'}
Full netlist: python3 -c "import sys; sys.path.insert(0,'{HERE}'); import edaenv, json; nl=edaenv.netlist(edaenv.find_project('{pj['dir']}')); print(json.dumps(nl['nets']))"
PCB access: /usr/bin/python3 -c "import pcbnew; b=pcbnew.LoadBoard('{pj['pcb']}'); ..." (units: pcbnew.ToMM)"""


def role_prompt(role, block, history=""):
    r = ROLES[role]
    return f"""{COMMON}

YOUR ROLE: {r['title']}
{r['focus']}

{block}
{history}
Return JSON: verdict, confidence (0-1), reasoning, question (empty if confirm), citations[], severity_opinion."""


def _history(claim, role):
    """For round 2: the verifier's round-1 verdict and the reviewer's answer."""
    v = [x for x in claim.get("verdicts", []) if x["verifier"] == role]
    j = [x for x in claim.get("justifications", []) if x["verifier"] == role]
    if not v or not j: return ""
    last = v[-1]; ans = j[-1]
    return f"""
ROUND 2. Your round-1 verdict was {last['verdict'].upper()}: {last['reasoning']}
Your question: {last.get('question')}
The reviewer answered: {ans['response']}
Reviewer citations: {'; '.join(ans.get('citations') or []) or '-'}
Re-check their answer against the evidence yourself, then give your FINAL verdict (confirm if the answer resolves your
point, otherwise keep challenge/reject and say why)."""


def brief(project, ids=None, max_claims=10):
    pj, rv, ip, vp, data, led = _load(project)
    nl = edaenv.netlist(pj); out = []
    for it in select(data, ids, max_claims):
        u = _uid(it); it["uid"] = u
        c = led["claims"].setdefault(u, {"issue_id": it["id"], "statement": it["message"], "created": _now(),
                                         "panel": panel_for(it), "verdicts": [], "justifications": [], "status": "open"})
        c["issue_id"] = it["id"]
        out.append({"issue": it["id"], "uid": u, "panel": c["panel"], "status": c["status"], "claim": claim_block(pj, it, nl)})
    _save(ip, vp, data, led)
    return {"protocol": __doc__.split("Protocol")[1].split("Verifiers run")[0].strip(), "roles": {k: v["title"] for k, v in ROLES.items()},
            "verdict_schema": SCHEMA, "claims": out}


# ---------------------------------------------------------------- recording
def record_verdict(project, issue, verifier, verdict, reasoning, question="", citations=None, severity=None, confidence=None, round_=None):
    pj, rv, ip, vp, data, led = _load(project)
    it = _find(data, issue)
    if not it: raise SystemExit(f"no issue {issue}")
    u = _uid(it); it["uid"] = u
    c = led["claims"].setdefault(u, {"issue_id": it["id"], "statement": it["message"], "created": _now(), "panel": panel_for(it),
                                     "verdicts": [], "justifications": [], "status": "open"})
    if verifier not in c["panel"]: c["panel"].append(verifier)
    rnd = round_ or (2 if any(j["verifier"] == verifier for j in c["justifications"]) else 1)
    c["verdicts"].append({"verifier": verifier, "round": rnd, "verdict": verdict, "confidence": confidence, "reasoning": reasoning,
                          "question": question or "", "citations": citations or [], "severity_opinion": severity, "at": _now()})
    _save(ip, vp, data, led)
    return {"issue": it["id"], "uid": u, "recorded": verifier, "round": rnd, "open_challenges": open_challenges(c)}


def record_justification(project, issue, verifier, response, citations=None, concede=False):
    pj, rv, ip, vp, data, led = _load(project)
    it = _find(data, issue); u = _uid(it); c = led["claims"].get(u)
    if not c: raise SystemExit("no verdicts recorded for this claim yet")
    c["justifications"].append({"verifier": verifier, "response": response, "citations": citations or [], "concede": concede, "at": _now()})
    _save(ip, vp, data, led)
    return {"issue": it["id"], "uid": u, "answered": verifier, "conceded": concede,
            "next": "re-run this verifier for round 2 with the answer (verifier sees it via the brief/history)"}


def latest(c):
    v = {}
    for x in c["verdicts"]: v[x["verifier"]] = x
    return v


def open_challenges(c):
    """Challenges/rejects that have not been answered yet."""
    out = []
    for role, x in latest(c).items():
        if x["verdict"] != "confirm":
            answered = any(j["verifier"] == role and j["at"] >= x["at"] for j in c["justifications"])
            if not answered: out.append({"verifier": role, "verdict": x["verdict"], "question": x["question"]})
    return out


def finalize(project, ids=None):
    pj, rv, ip, vp, data, led = _load(project); res = {}
    for u, c in led["claims"].items():
        it = next((i for i in data["issues"] if _uid(i) == u), None)
        if ids and (not it or (it["id"] not in ids and u not in ids)): continue
        fin = latest(c); n = len(c["panel"]) or 1
        conf = sum(1 for x in fin.values() if x["verdict"] == "confirm")
        rej = sum(1 for x in fin.values() if x["verdict"] == "reject")
        chal = sum(1 for x in fin.values() if x["verdict"] == "challenge")
        conceded = any(j.get("concede") for j in c["justifications"])
        missing = [r for r in c["panel"] if r not in fin]
        if missing: status = "incomplete"
        elif conceded or rej * 2 >= n: status = "withdrawn"
        elif rej == 0 and conf >= n - 1: status = "verified"
        else: status = "disputed"
        sev = sorted((x.get("severity_opinion") for x in fin.values() if x.get("severity_opinion")),
                     key=lambda s: {"error": 0, "warning": 1, "info": 2, "not_an_issue": 3}.get(s, 4))
        c["status"] = status
        summary = {"status": status, "confirm": conf, "challenge": chal, "reject": rej, "panel": n,
                   "panel_severity": sev[len(sev) // 2] if sev else None, "missing": missing, "rounds": max([x["round"] for x in c["verdicts"]] or [0])}
        c["final"] = summary
        if it: it["verification"] = summary
        res[c["issue_id"]] = summary
    _save(ip, vp, data, led)
    return res


def status(project):
    pj, rv, ip, vp, data, led = _load(project)
    return {c["issue_id"]: {"status": c["status"], "verdicts": {k: v["verdict"] for k, v in latest(c).items()},
                            "open_challenges": open_challenges(c), "panel": c["panel"]} for c in led["claims"].values()}


# ---------------------------------------------------------------- headless verifiers (claude -p)
def _claude():
    return os.environ.get("EDA_REVIEW_CLAUDE") or shutil.which("claude")


def _run_verifier(pj, role, prompt, timeout):
    # lean session: no user MCP servers / plugins / skills (4x cheaper), read-only tools
    cmd = [_claude(), "-p", "--output-format", "json", "--json-schema", json.dumps(SCHEMA), "--no-session-persistence",
           "--strict-mcp-config", "--mcp-config", '{"mcpServers":{}}', "--setting-sources", "project", "--disable-slash-commands",
           "--tools", "Read,Grep,Glob,Bash",
           "--allowedTools", "Read", "Grep", "Glob", "Bash(python3:*)", "Bash(/usr/bin/python3:*)", "Bash(grep:*)", "Bash(kicad-cli:*)",
           "--add-dir", str(pj["dir"]), str(HERE)]
    if os.environ.get("EDA_REVIEW_VERIFIER_MODEL"): cmd += ["--model", os.environ["EDA_REVIEW_VERIFIER_MODEL"]]
    env = {k: v for k, v in os.environ.items() if k not in ("CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT")}
    p = subprocess.run(cmd, input=prompt, capture_output=True, text=True, timeout=timeout, cwd=str(pj["dir"]), env=env)
    try:
        d = json.loads(p.stdout)
    except ValueError:
        raise RuntimeError(f"verifier {role} failed: {(p.stderr or p.stdout)[-400:]}")
    if d.get("is_error"):
        raise RuntimeError(f"verifier {role}: {str(d.get('result'))[:300]}")
    v = d.get("structured_output")
    if v is None:
        m = re.search(r"\{.*\}", d.get("result", ""), re.S)
        v = json.loads(m.group(0)) if m else None
    if not v: raise RuntimeError(f"verifier {role} returned no verdict: {str(d)[:300]}")
    return v


def run_headless(project, ids=None, round_=1, max_claims=10, workers=5, timeout=900):
    if not _claude(): raise SystemExit("claude CLI not found: run the verifiers as subagents instead (see SKILL.md), or install Claude Code")
    b = brief(project, ids, max_claims)
    pj, rv, ip, vp, data, led = _load(project)
    jobs = []
    for cl in b["claims"]:
        c = led["claims"][cl["uid"]]
        if round_ == 1:
            roles = [r for r in c["panel"] if r not in latest(c)]
        else:  # round 2: only verifiers whose challenge has been answered
            roles = [r for r, x in latest(c).items() if x["verdict"] != "confirm" and x["round"] == 1
                     and any(j["verifier"] == r for j in c["justifications"])]
        for r in roles:
            jobs.append((cl, r, role_prompt(r, cl["claim"], _history(c, r) if round_ == 2 else "")))
    results = []
    with cf.ThreadPoolExecutor(max_workers=workers) as ex:
        futs = {ex.submit(_run_verifier, pj, r, pr, timeout): (cl, r) for cl, r, pr in jobs}
        for f in cf.as_completed(futs):
            cl, r = futs[f]
            try:
                v = f.result()
                record_verdict(project, cl["issue"], r, v["verdict"], v["reasoning"], v.get("question", ""), v.get("citations"),
                               v.get("severity_opinion"), v.get("confidence"), round_)
                results.append({"issue": cl["issue"], "verifier": r, "verdict": v["verdict"], "question": v.get("question", "")})
            except Exception as e:  # noqa: BLE001
                results.append({"issue": cl["issue"], "verifier": r, "error": str(e)[:300]})
                if re.search(r"usage limit|hit your .*limit|out of (usage )?credits|rate limit", str(e), re.I):
                    for g in futs: g.cancel()
    st = status(project)
    return {"round": round_, "verdicts": results,
            "open_challenges": {k: v["open_challenges"] for k, v in st.items() if v["open_challenges"]},
            "next": ("Answer every open challenge with record_justification (evidence, or concede), then run round 2, then finalize."
                     if any(v["open_challenges"] for v in st.values()) else "No open challenges: call finalize.")}


# ---------------------------------------------------------------- plugin agent files
def write_agents(dest):
    dest = Path(dest); dest.mkdir(parents=True, exist_ok=True)
    for role, r in ROLES.items():
        tools = "Read, Grep, Glob, Bash"
        (dest / f"{role}.md").write_text(f"""---
name: {role}
description: eda-review verification panel — {r['title']}. Cross-examines ONE electronics design-review conclusion (claim block given in the prompt) and returns a JSON verdict (confirm/challenge/reject). Used by the eda-review skill's cross-examination step.
tools: {tools}
---

{COMMON}

## Your role: {r['title']}
{r['focus']}

## Output
Reply with ONLY a JSON object:
{{"verdict": "confirm|challenge|reject", "confidence": 0.0-1.0, "reasoning": "...", "question": "question the reviewer must answer (empty if confirm)", "citations": ["datasheet quote with file:line", "netlist line", "measurement"], "severity_opinion": "error|warning|info|not_an_issue"}}
In round 2 you will see your earlier verdict and the reviewer's answer: re-check it and give your final verdict.
""")
    return sorted(p.name for p in dest.glob("*.md"))


def main():
    ap = argparse.ArgumentParser(); sub = ap.add_subparsers(dest="cmd", required=True)
    for n in ("brief", "run", "finalize", "status", "verdict", "justify"):
        s = sub.add_parser(n); s.add_argument("project")
        if n in ("brief", "run", "finalize"): s.add_argument("--issue", action="append")
        if n in ("brief", "run"): s.add_argument("--max", type=int, default=10)
        if n == "run": s.add_argument("--round", type=int, default=1, choices=[1, 2])
        if n in ("verdict", "justify"):
            s.add_argument("--issue", required=True); s.add_argument("--verifier", required=True, choices=list(ROLES))
            s.add_argument("--cite", action="append")
        if n == "verdict":
            s.add_argument("--verdict", required=True, choices=["confirm", "challenge", "reject"]); s.add_argument("--reasoning", required=True)
            s.add_argument("--question", default=""); s.add_argument("--severity"); s.add_argument("--confidence", type=float); s.add_argument("--round", type=int)
        if n == "justify":
            s.add_argument("--response", required=True); s.add_argument("--concede", action="store_true")
    sa = sub.add_parser("write-agents"); sa.add_argument("dest")
    a = ap.parse_args()
    if a.cmd == "brief": r = brief(a.project, a.issue, a.max)
    elif a.cmd == "run": r = run_headless(a.project, a.issue, a.round, a.max)
    elif a.cmd == "finalize": r = finalize(a.project, a.issue)
    elif a.cmd == "status": r = status(a.project)
    elif a.cmd == "verdict": r = record_verdict(a.project, a.issue, a.verifier, a.verdict, a.reasoning, a.question, a.cite, a.severity, a.confidence, a.round)
    elif a.cmd == "justify": r = record_justification(a.project, a.issue, a.verifier, a.response, a.cite, a.concede)
    else: r = write_agents(a.dest)
    print(json.dumps(r, indent=1) if not isinstance(r, str) else r)


if __name__ == "__main__":
    main()
