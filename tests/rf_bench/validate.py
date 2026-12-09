"""Run every board's reference bench; good boards must pass, faulty boards must show the fault."""
import os
import json, sys, time
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src/eda_review"))
import analog_sim, circuits
ROOT = Path(os.environ.get("EDA_RF_BENCH", Path(__file__).resolve().parent / "boards")); OUT = Path(__file__).parent / "ref_results"; OUT.mkdir(exist_ok=True)
want = set(sys.argv[1:])
def one(b):
    t = time.time()
    try:
        r = analog_sim.run(ROOT / b["name"], b["bench"], OUT / b["name"])
    except Exception as e:
        return b, {"errors": [repr(e)], "measures": [], "limits": [], "warnings": []}, 0
    (OUT / b["name"] / "results.json").write_text(json.dumps(r))
    return b, r, time.time() - t
boards = [b for b in circuits.BOARDS if not want or b["name"] in want]
with ThreadPoolExecutor(6) as ex:
    for b, r, dt in ex.map(one, boards):
        fails = [m for m in r["measures"] if m["pass"] is not True]
        stress = [l for l in r["limits"] if l["status"] == "FAIL"]
        bad = bool(fails or stress or r["errors"])
        verdict = ("OK " if not bad else "BAD") if not b["fault"] else ("DETECTED" if bad else "missed(sim)")
        print(f"{verdict:11s} {b['name']:28s} {dt:5.1f}s  " +
              "; ".join([f"{m['id']}={m['value'] if m['value'] is None else round(m['value'],4)}" + ("" if m["pass"] else "!") for m in r["measures"]]) +
              ("  STRESS " + ",".join(f"{l['ref']}.{l['param']}={l['pct']}%" for l in stress) if stress else "") +
              ("  ERR " + r["errors"][0][:80] if r["errors"] else "") +
              ("  WARN " + " | ".join(w[:70] for w in r["warnings"][:2]) if r["warnings"] else ""))
