#!/usr/bin/env python3
"""Point at every issue: (1) a MARKED COPY of the KiCad project with red numbered circles + labels
(schematic graphics; PCB Cmts.User layer) and (2) an HTML report with zoomed views of each issue.
Original design files are never modified.
usage: mark_issues.py <project dir> [--issues eda_review/issues.json] [--min-severity warning]"""
import argparse, html, json, re, shutil, subprocess, sys, uuid
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
import edaenv, sexpr

SEV = {"error": 0, "warning": 1, "info": 2}
COL = {"error": "#e53935", "warning": "#fb8c00", "info": "#1e88e5"}

def esc_sx(s): return s.replace("\\", "\\\\").replace('"', '\\"')

def mark_schematic(sch_file, items):
    txt = sch_file.read_text(encoding="utf-8").rstrip()
    assert txt.endswith(")")
    add = []
    for it in items:
        r, g, b = {"error": (229, 57, 53), "warning": (251, 140, 0), "info": (30, 136, 229)}[it["severity"]]
        x, y = it["x"], it["y"]
        add.append(f'\t(circle (center {x:.3f} {y:.3f}) (radius 2.5) (stroke (width 0.5) (type default) (color {r} {g} {b} 1)) '
                   f'(fill (type none)) (uuid "{uuid.uuid4()}"))')
        label = esc_sx(f"{it['id']}: {it['message'][:70]}")
        add.append(f'\t(text "{label}" (exclude_from_sim no) (at {x + 3:.3f} {y - 3:.3f} 0) '
                   f'(effects (font (size 1.27 1.27) (thickness 0.254) (bold yes) (color {r} {g} {b} 1)) (justify left bottom)) (uuid "{uuid.uuid4()}"))')
    sch_file.write_text(txt[:-1].rstrip() + "\n" + "\n".join(add) + "\n)\n", encoding="utf-8")

def svg_group(svg_path, gid):
    s = Path(svg_path).read_text(encoding="utf-8", errors="ignore")
    m = re.search(r"<svg[^>]*viewBox=\"([^\"]+)\"[^>]*>", s, re.S)
    body = s[m.end():s.rindex("</svg>")]
    body = re.sub(r"<title>.*?</title>|<desc>.*?</desc>", "", body, flags=re.S)
    return f'<g id="{gid}">{body}</g>', [float(v) for v in m.group(1).split()]

BADGE = {"verified": "#2e7d32", "disputed": "#f9a825", "withdrawn": "#757575", "incomplete": "#90a4ae"}

def verification_html(it):
    v = it.get("verification"); c = it.get("_ledger")
    if not v: return ""
    head = (f'<span class="badge" style="background:{BADGE.get(v["status"], "#999")}">{v["status"].upper()}</span> '
            f'panel {v["confirm"]}✔ {v["challenge"]}? {v["reject"]}✘ of {v["panel"]}'
            + (f' · panel severity: {v["panel_severity"]}' if v.get("panel_severity") else ""))
    rows = ""
    if c:
        ev = sorted([("v", x) for x in c["verdicts"]] + [("j", x) for x in c["justifications"]], key=lambda t: t[1]["at"])
        for kind, x in ev:
            if kind == "v":
                q = f'<br><i>Q: {html.escape(x["question"])}</i>' if x.get("question") else ""
                cit = "".join(f"<li>{html.escape(t)}</li>" for t in (x.get("citations") or [])[:3])
                rows += (f'<div class="vd"><b>R{x["round"]} {html.escape(x["verifier"])}: {x["verdict"]}</b> — {html.escape(x["reasoning"])}{q}'
                         + (f"<ul>{cit}</ul>" if cit else "") + "</div>")
            else:
                rows += (f'<div class="vj"><b>Reviewer → {html.escape(x["verifier"])}{" (conceded)" if x.get("concede") else ""}:</b> '
                         f'{html.escape(x["response"])}</div>')
    return f'<details class="ver"><summary>{head}</summary>{rows}</details>'

def evidence_html(it):
    ev = it.get("datasheet_evidence") or []; miss = it.get("datasheets_missing") or []
    if not ev and not miss: return ""
    body = "".join(f'<div class="ev"><b>{html.escape(e["part"])}</b> (datasheet line {e["line"]})<pre>{html.escape(e["text"])}</pre></div>' for e in ev[:4])
    body += "".join(f'<div class="ev">No datasheet yet for {html.escape(m["ref"])} ({html.escape(str(m["part"]))})</div>' for m in miss)
    return f'<details class="evd"><summary>Datasheet evidence ({len(ev)})</summary>{body}</details>'

def main():
    ap = argparse.ArgumentParser(); ap.add_argument("project"); ap.add_argument("--issues"); ap.add_argument("--min-severity", default="info")
    a = ap.parse_args(); pj = edaenv.find_project(a.project)
    rv = pj["dir"] / "eda_review"; issues_p = Path(a.issues) if a.issues else rv / "issues.json"
    data = json.loads(issues_p.read_text())
    vp = rv / "verification.json"
    ledger = json.loads(vp.read_text())["claims"] if vp.exists() else {}
    for i in data["issues"]:
        c = ledger.get(i.get("uid") or "")
        if c: i["_ledger"] = c; i.setdefault("verification", c.get("final"))
    withdrawn = [i for i in data["issues"] if (i.get("verification") or {}).get("status") == "withdrawn"]
    items = [i for i in data["issues"] if SEV[i["severity"]] <= SEV[a.min_severity] and i not in withdrawn]
    located = [i for i in items if i.get("x") is not None]
    # ---------- 1. marked copy ----------
    mk = rv / "marked"
    if mk.exists(): shutil.rmtree(mk)
    mk.mkdir(parents=True)
    for f in pj["dir"].iterdir():
        if f.name in ("eda_review", "backup") or f.name.startswith(("~", ".")) or "-backups" in f.name: continue
        if f.is_dir(): shutil.copytree(f, mk / f.name)
        elif f.suffix in (".kicad_pro", ".kicad_sch", ".kicad_pcb", ".kicad_prl") or f.name in ("sym-lib-table", "fp-lib-table"):
            if f.stem.endswith("_routed") and f.suffix == ".kicad_pcb": continue
            shutil.copy2(f, mk / f.name)
    syms = sexpr.all_symbols(pj["sch"]) if pj["sch"] else {}
    by_file = {}
    for it in located:
        if it["where"] != "schematic": continue
        if not pj["sch"]: continue
        f = Path(syms[it["refs"][0]]["file"]).name if it["refs"] and it["refs"][0] in syms else pj["sch"].name
        by_file.setdefault(f, []).append(it)
    for f, its in by_file.items(): mark_schematic(mk / f, its)
    ok_sch = pj["sch"] is not None and edaenv.run_cli(["sch", "export", "netlist", "-o", str(edaenv.work_tmp() / "chk.net"),
                                                         str(mk / pj["sch"].name)], check=False).returncode == 0
    pcb_n = 0
    if pj["pcb"]:
        py = edaenv.pcbnew_python()
        if py:
            r = subprocess.run([py, "-I", str(Path(__file__).parent / "pcb_mark.py"), str(mk / pj["pcb"].name), str(issues_p)],
                               capture_output=True, text=True, env=edaenv.kicad_env())
            pcb_n = int(r.stdout.strip() or 0) if r.returncode == 0 else 0
    # ---------- 2. HTML report ----------
    svgdir = edaenv.work_tmp(); defs = []; views = {}
    if pj["sch"]:
        edaenv.run_cli(["sch", "export", "svg", "--exclude-drawing-sheet", "-o", str(svgdir), str(pj["sch"])], check=False)
        for sv in sorted(svgdir.glob("*.svg")):
            gid = "sch_" + re.sub(r"\W", "_", sv.stem); g, vb = svg_group(sv, gid); defs.append(g); views[sv.stem] = (gid, vb)
    if pj["pcb"]:
        pv = svgdir / "pcb.svg"
        edaenv.run_cli(["pcb", "export", "svg", "--layers", "B.Cu,F.Cu,F.Silkscreen,F.Fab,Edge.Cuts", "--mode-single",
                        "--exclude-drawing-sheet", "-o", str(pv), str(pj["pcb"])], check=False)
        if pv.exists(): g, vb = svg_group(pv, "pcb"); defs.append(g); views["__pcb__"] = ("pcb", vb)
    root_sch = pj["sch"].stem if pj["sch"] else None
    def view_for(it):
        if it["where"] == "pcb": return views.get("__pcb__")
        f = Path(syms[it["refs"][0]]["file"]).stem if it["refs"] and it["refs"][0] in syms else root_sch
        return views.get(f) or next((v for k, v in views.items() if k != "__pcb__" and f and f in k), views.get(root_sch))
    cards = []
    for it in items:
        v = view_for(it); img = ""
        if v and it.get("x") is not None:
            gid, _ = v; bg = "#1b1b1b" if gid == "pcb" else "#ffffff"; w, h = (24, 16) if gid == "pcb" else (60, 38)
            img = (f'<svg class="zoom" viewBox="{it["x"]-w/2} {it["y"]-h/2} {w} {h}" style="background:{bg}"><use href="#{gid}"/>'
                   f'<circle cx="{it["x"]}" cy="{it["y"]}" r="{w/14}" fill="none" stroke="{COL[it["severity"]]}" stroke-width="{w/80}"/></svg>')
        loc = f'{it["where"]} @ ({it["x"]:.2f}, {it["y"]:.2f}) mm' if it.get("x") is not None else it["where"]
        cards.append(f'<div class="card {it["severity"]}"><div class="hd"><b>{it["id"]}</b> <span class="cat">{html.escape(it["category"])}</span>'
                     f'<span class="loc">{html.escape(loc)}{" · " + ", ".join(it["refs"]) if it["refs"] else ""}</span></div>'
                     f'<div class="msg">{html.escape(it["message"])}</div>'
                     + (f'<div class="fix">Fix: {html.escape(it["suggestion"])}</div>' if it.get("suggestion") else "")
                     + verification_html(it) + evidence_html(it) + img + "</div>")
    if withdrawn:
        cards.append("<h2>Withdrawn after cross-examination</h2>" + "".join(
            f'<div class="card info"><div class="hd"><b>{i["id"]}</b> <span class="cat">{html.escape(i["category"])}</span></div>'
            f'<div class="msg"><s>{html.escape(i["message"])}</s></div>{verification_html(i)}</div>' for i in withdrawn))
    overview = []
    for name, (gid, vb) in views.items():
        dots = "".join(f'<circle cx="{i["x"]}" cy="{i["y"]}" r="{2 if gid=="pcb" else 4}" fill="none" stroke="{COL[i["severity"]]}" stroke-width="{0.4 if gid=="pcb" else 0.8}"/>'
                       f'<text x="{i["x"]+2.5}" y="{i["y"]-2}" font-size="{2.2 if gid=="pcb" else 3.5}" fill="{COL[i["severity"]]}" font-weight="bold">{i["id"]}</text>'
                       for i in located if view_for(i) == (gid, vb))
        title = "PCB" if gid == "pcb" else f"Schematic: {name}"
        overview.append(f'<h2>{html.escape(title)}</h2><svg class="ov" viewBox="{" ".join(map(str, vb))}" style="background:{"#1b1b1b" if gid=="pcb" else "#fff"}"><use href="#{gid}"/>{dots}</svg>')
    s = data["summary"]
    page = f"""<!DOCTYPE html><html><head><meta charset="utf-8"><title>EDA review — {html.escape(pj['name'])}</title><style>
body{{font:14px system-ui,sans-serif;margin:24px;background:#fafafa;color:#222}} .sum span{{margin-right:18px;font-weight:600}}
.card{{background:#fff;border-left:6px solid;border-radius:6px;padding:10px 14px;margin:10px 0;box-shadow:0 1px 3px #0002}}
.error{{border-color:#e53935}} .warning{{border-color:#fb8c00}} .info{{border-color:#1e88e5}}
.hd{{display:flex;gap:12px;align-items:baseline}} .cat{{color:#666}} .loc{{margin-left:auto;color:#888;font-size:12px}}
.msg{{margin:6px 0}} .fix{{color:#2e7d32}} .zoom{{width:420px;height:280px;border:1px solid #ddd;margin-top:6px}}
.ov{{width:100%;max-height:90vh;border:1px solid #ddd}}
.badge{{color:#fff;border-radius:4px;padding:1px 6px;font-size:12px;font-weight:600}} details{{margin:6px 0}} summary{{cursor:pointer;color:#444}}
.vd{{margin:6px 0 6px 12px;font-size:13px}} .vj{{margin:6px 0 6px 12px;font-size:13px;color:#1565c0}}
.ev pre{{white-space:pre-wrap;background:#f5f5f5;padding:6px;font-size:12px;margin:4px 0}} svg text{{font-family:sans-serif}}</style></head><body>
<h1>EDA review — {html.escape(pj['name'])}</h1>
<div class="sum"><span style="color:#e53935">{s.get('error',0)} errors</span><span style="color:#fb8c00">{s.get('warning',0)} warnings</span><span style="color:#1e88e5">{s.get('info',0)} info</span></div>
<p>Marked KiCad copy: <code>{html.escape(str(mk))}</code> (schematic: red circles + labels; PCB: layer Cmts.User)</p>
<svg width="0" height="0" style="position:absolute"><defs>{''.join(defs)}</defs></svg>
<h2>Issues</h2>{''.join(cards)}{''.join(overview)}</body></html>"""
    rep = rv / "report.html"; rep.write_text(page, encoding="utf-8")
    print(json.dumps({"report": str(rep), "marked_project": str(mk / (pj["name"] + ".kicad_pro")),
                      "schematic_markers": sum(len(v) for v in by_file.values()), "schematic_valid": ok_sch, "pcb_markers": pcb_n}, indent=1))

if __name__ == "__main__":
    main()
