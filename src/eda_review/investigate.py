#!/usr/bin/env python3
"""Investigate issues against the datasheets of the parts involved.

For every issue: collect the parts involved (the issue's refs, refs named in the message, ICs on the nets it mentions),
make sure their datasheets are downloaded (via the BOM), search the datasheet text for the topic of the issue and for the
pin names involved, and attach the best quotes (with line numbers) to the issue as `datasheet_evidence`.

usage: investigate.py <project> [--issue ID ...] [--min-severity warning] [--no-fetch]
"""
import argparse, json, re, subprocess, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import edaenv

HERE = Path(__file__).resolve().parent
SEV = {"error": 0, "warning": 1, "info": 2}
SKIP_CATEGORIES = {"env", "tool", "bom", "datasheet"}
# topic keywords per issue category (regex fragments, case-insensitive)
TOPICS = [
    (r"decoupl|bypass|power", [r"decoupl", r"bypass", r"\d+\s*[nu]F", r"power supply scheme", r"capacitor"]),
    (r"pull|open.?drain|i2c|alert", [r"pull-?up", r"open[- ]drain", r"open[- ]collector", r"\bR[_ ]?P\b|RPU|pull up"]),
    (r"crystal|osc|hse|lse", [r"load capacitance", r"\bC_?L\d?\b", r"crystal", r"oscillator", r"resonator", r"ESR"]),
    (r"address", [r"slave address", r"(device|i2c|bus) address", r"ADD\d|ADDR|A0\b"]),
    (r"voltage|supply|overvolt|abs|max|level", [r"absolute maximum", r"recommended operating", r"supply voltage", r"V_?IH|V_?IL"]),
    (r"symbol|pin|footprint|package|swap|mismatch|connect|driven|float|dangling", [r"pin (configuration|functions|description)",
        r"pin assignment", r"package", r"\bNC\b|no connect|must be (connected|tied)|do not leave|floating|unused"]),
    (r"thermal|ldo|regulator|dissip|current|track|width", [r"thermal", r"dissipation", r"current limit", r"output current", r"θJA|RθJA|junction"]),
    (r"layout|distance|placement|trace|clearance", [r"layout", r"place(d|ment)? (as )?close", r"trace", r"ground plane"]),
]
GENERIC = [r"must", r"should", r"recommend", r"required?"]


def _load(pj):
    rv = pj["dir"] / "eda_review"
    return rv, json.loads((rv / "issues.json").read_text())


def _ds_index(rv):
    p = rv / "datasheets" / "index.json"
    return json.loads(p.read_text()) if p.exists() else {}


def ensure_datasheets(pj, refs, fetch=True):
    """Make sure the BOM exists and datasheets were attempted for these refs. Returns {ref: index entry or None}."""
    rv = pj["dir"] / "eda_review"; bom = rv / "bom.json"
    if not bom.exists():
        subprocess.run([sys.executable, str(HERE / "kicad_bom.py"), str(pj["pro"] or pj["sch"])], capture_output=True, text=True)
    idx = _ds_index(rv)
    def entry(ref): return next((v for k, v in idx.items() if ref in k.split(",")), None)
    if fetch and bom.exists() and any(entry(r) is None for r in refs):
        subprocess.run([sys.executable, str(HERE / "fetch_datasheets.py"), str(bom)], capture_output=True, text=True, timeout=1800)
        idx = _ds_index(rv)
    return {r: entry(r) for r in refs}


def involved(issue, nl):
    comps = nl["components"]; refs = list(issue.get("refs") or [])
    msg = issue.get("message", "") + " " + (issue.get("suggestion") or "")
    for r in re.findall(r"\b([A-Z]{1,3}\d{1,4})\b", msg):
        if r in comps and r not in refs: refs.append(r)
    gnd = re.compile(r"(^|/)(A|D|P)?GND\w*$|(^|/)VSS\w*$", re.I)
    nets = [n for n in nl["nets"] if n["name"] and not gnd.search(n["name"]) and len(n["name"].strip("/")) > 2
            and re.search(r"(?<![\w+])" + re.escape(n["name"].strip("/")) + r"(?![\w])", msg)]
    pins = {}
    for n in nets:
        big = len(n["nodes"]) > 8  # supply rails: only pull in the ICs
        for nd in n["nodes"]:
            ok = re.match(r"(U|IC)\d", nd["ref"]) if big else re.match(r"(U|IC|Y|X|Q|D|K)\d", nd["ref"])
            if ok and nd["ref"] not in refs and len(refs) < 8: refs.append(nd["ref"])
            pins.setdefault(nd["ref"], set()).add(nd.get("pinfunction") or "")
    # pins of the involved refs mentioned by number in the message ("pin 8", "pad 24")
    for r in refs:
        for num in re.findall(r"(?:pin|pad)s?\s+(\d+)", msg, re.I):
            for n in nl["nets"]:
                for nd in n["nodes"]:
                    if nd["ref"] == r and nd["pin"] == num: pins.setdefault(r, set()).add(nd.get("pinfunction") or "")
    return refs, {r: sorted(p for p in v if p) for r, v in pins.items()}, [n["name"] for n in nets]


def search(text_path, patterns, pin_names, max_snips=4, ctx=2):
    lines = Path(text_path).read_text(errors="ignore").splitlines()
    rx_topic = [re.compile(p, re.I) for p in patterns]; rx_gen = [re.compile(p, re.I) for p in GENERIC]
    # pin names: case-insensitive, allow a short continuation (VO -> VOUT, VI -> VIN)
    rx_pin = [re.compile(r"\b" + re.escape(n) + r"[A-Z0-9]{0,3}\b", re.I)
              for p in pin_names for n in re.split(r"[/,]", p) if len(n) >= 2][:16]
    scored = []
    for i, l in enumerate(lines):
        if len(l.strip()) < 12 or re.search(r"\.\s?\.\s?\.\s?\.|^\s*•?\s*(Changed|Added|Deleted|Updated)\b|Revision History", l):
            continue  # skip short lines, table-of-contents leaders, revision history
        t = sum(2 for r in rx_topic if r.search(l)); p = sum(2 for r in rx_pin if r.search(l)); g = sum(0.5 for r in rx_gen if r.search(l))
        s = t + p + (g if t or p else 0)
        if s >= 2: scored.append((s, i))
    scored.sort(key=lambda x: (-x[0], x[1])); picked = []
    for s, i in scored:
        if any(abs(i - j) <= ctx * 2 + 1 for _, j in picked): continue
        picked.append((s, i))
        if len(picked) >= max_snips: break
    out = []
    for s, i in sorted(picked, key=lambda x: x[1]):
        lo, hi = max(0, i - ctx), min(len(lines), i + ctx + 1)
        out.append({"line": i + 1, "score": s, "text": "\n".join(l.rstrip() for l in lines[lo:hi]).strip()})
    return out


def investigate(pj, issue, nl, fetch=True):
    refs, pins, nets = involved(issue, nl)
    blob = " ".join([issue.get("category", ""), issue.get("message", "")]).lower()
    patterns = [p for key, ps in TOPICS if re.search(key, blob) for p in ps] or [p for _, ps in TOPICS[:3] for p in ps]
    ds = ensure_datasheets(pj, refs, fetch)
    evidence, missing = [], []
    for r in refs:
        e = ds.get(r)
        if not e or e.get("status") != "ok":
            if e and e.get("status") == "needs_web_search" and re.match(r"(U|IC|Q|Y|X|K)\d", r) \
                    and not re.match(r"(conn|pin_?header)", str(e.get("key")), re.I):
                missing.append({"ref": r, "part": e.get("key"), "status": e["status"]})
            continue
        if any(ev["part"] == e["key"] for ev in evidence): continue  # same datasheet already searched
        names = pins.get(r, [])
        snips = search(e["text"], patterns, names)
        for s in snips:
            evidence.append({"ref": r, "part": e["key"], "url": e.get("url"), "text_file": e["text"], **s})
    evidence.sort(key=lambda x: -x["score"])
    return {"refs": refs, "pins": pins, "nets": nets, "evidence": evidence[:8], "datasheets_missing": missing}


def investigate_issues(project, ids=None, min_severity="warning", fetch=True, quiet=False):
    pj = edaenv.find_project(project); rv, data = _load(pj)
    nl = edaenv.load_netlist(pj["sch"])
    todo = [i for i in data["issues"] if (ids and i["id"] in ids) or
            (not ids and SEV.get(i["severity"], 3) <= SEV[min_severity] and i.get("category") not in SKIP_CATEGORIES)]
    results = {}
    for it in todo:
        r = investigate(pj, it, nl, fetch); fetch = fetch and not results  # fetch at most once per run
        it["datasheet_evidence"] = r["evidence"]; it["datasheets_missing"] = r["datasheets_missing"]; it["involved_refs"] = r["refs"]
        results[it["id"]] = r
    (rv / "issues.json").write_text(json.dumps(data, indent=2))
    return results


def main():
    ap = argparse.ArgumentParser(); ap.add_argument("project"); ap.add_argument("--issue", action="append")
    ap.add_argument("--min-severity", default="warning", choices=list(SEV)); ap.add_argument("--no-fetch", action="store_true")
    ap.add_argument("--json", action="store_true", help="print full JSON")
    a = ap.parse_args()
    res = investigate_issues(a.project, a.issue, a.min_severity, not a.no_fetch)
    if a.json: print(json.dumps(res, indent=1)); return
    for iid, r in res.items():
        print(f"== {iid}  parts: {', '.join(r['refs']) or '-'}")
        for m in r["datasheets_missing"]: print(f"   ! no datasheet for {m['ref']} ({m['part']}): {m['status']} -> web-search it, then fetch_datasheets --url")
        for ev in r["evidence"][:4]:
            print(f"   [{ev['ref']} {ev['part']} line {ev['line']}] " + ev["text"].replace("\n", " ⏎ ")[:300])
        if not r["evidence"] and not r["datasheets_missing"]: print("   (no datasheet text matched)")


if __name__ == "__main__":
    main()
