"""Score the sim panel against the answer keys: faulty boards must be flagged, good boards must not have error findings."""
import os
import json, sys, re
from pathlib import Path
import circuits
rows = []; R = Path(os.environ.get("EDA_RF_BENCH", Path(__file__).resolve().parent / "boards"))
for b in circuits.BOARDS:
    lp = R / b["name"] / "eda_review/sim/panel.json"
    if not lp.exists(): rows.append((b["name"], "not run", "", "")); continue
    led = json.loads(lp.read_text()); f = led.get("design_findings", [])
    if led.get("status") not in ("verified", "ask_user"): rows.append((b["name"], "incomplete", "", "")); continue
    errs = [x for x in f if x.get("severity") == "error"]; warns = [x for x in f if x.get("severity") == "warning"]
    flagged = led.get("overall") == "design_has_problems" or bool(errs)
    if b.get("fault"):
        verdict = "CAUGHT" if flagged else ("weak(warn only)" if warns else "MISSED")
    else:
        verdict = "false-alarm" if errs else ("ok(warns)" if warns else "ok")
    msg = "; ".join(f"[{x['severity'][0]}] {','.join(x.get('refs', []))}: {x['message'][:110]}" for x in errs + warns)[:400]
    rows.append((b["name"], verdict, f"{led.get('status')}/{led.get('overall')} ask={len(led.get('ask_user', []))} ${led.get('cost_usd')}", msg))
for r in rows: print(f"{r[0]:28s} {r[1]:16s} {r[2]:40s} {r[3]}")
from collections import Counter; print(Counter(r[1] for r in rows))
