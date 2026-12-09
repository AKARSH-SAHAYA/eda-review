#!/usr/bin/env python3
"""Virtual lab GUI for boards without an MCU: oscilloscope, spectrum analyser, Bode plotter, DC operating point, datasheet
stress meters and pass/fail expectations - driven by ngspice through analog_sim.py. Sliders re-simulate live.

usage: analog_lab.py DESIGN [--bench FILE] [--port N] [--no-browser]       live lab (local web server, opens the browser)
       analog_lab.py DESIGN --static OUT.html                               self-contained snapshot (no server needed)
"""
import argparse, hashlib, json, os, subprocess, sys, threading, time, webbrowser
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import edaenv, analog_sim

LOCK = threading.Lock()


def design_info(design, bench):
    pj = edaenv.find_project(design)
    nl = edaenv.netlist(pj)
    nets = sorted({n["name"].lstrip("/") for n in nl["nets"]})
    comps = [{"ref": r, "value": c.get("value"), "mpn": (c.get("fields") or {}).get("MPN", "")}
             for r, c in sorted(nl["components"].items()) if not r.startswith("#")]
    return {"name": pj.get("name") or Path(pj["dir"]).name, "nets": nets, "components": comps, "has_schematic": bool(pj.get("sch"))}


def auto_params(bench):
    return analog_sim.param_defs(bench)


class Lab:
    def __init__(self, design, bench_path=None):
        self.design = design
        self.bench, self.bench_path = analog_sim.load_bench(design, bench_path)
        self.info = design_info(design, self.bench)
        self.params = auto_params(self.bench)
        self.cache = {}
        self.out = Path(self.bench_path).parent / "lab"; self.out.mkdir(parents=True, exist_ok=True)

    def run(self, params):
        key = hashlib.sha1(json.dumps(params, sort_keys=True).encode()).hexdigest()[:16]
        if key in self.cache: return self.cache[key]
        t = time.time()
        with LOCK:
            res = analog_sim.run(self.design, self.bench, self.out / "runs" / key, params)
        res["elapsed"] = round(time.time() - t, 2)
        if len(self.cache) > 40: self.cache.clear()
        self.cache[key] = res
        return res

    def schematic_svg(self):
        pj = edaenv.find_project(self.design)
        if not pj.get("sch"): return None
        d = self.out / "svg"
        svgs = sorted(d.glob("*.svg")) if d.exists() else []
        if not svgs:
            d.mkdir(parents=True, exist_ok=True)
            edaenv.run_cli(["sch", "export", "svg", "--exclude-drawing-sheet", "-o", str(d), str(pj["sch"])], check=False)
            svgs = sorted(d.glob("*.svg"))
        return svgs[0].read_bytes() if svgs else None

    def state(self):
        return {"bench": {k: v for k, v in self.bench.items() if k != "params"}, "params": self.params, "info": self.info,
                "bench_path": str(self.bench_path)}


def make_handler(lab):
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a): pass
        def _send(self, code, body, ctype="application/json"):
            b = body if isinstance(body, bytes) else body.encode()
            self.send_response(code); self.send_header("Content-Type", ctype); self.send_header("Content-Length", str(len(b)))
            self.send_header("Cache-Control", "no-store"); self.end_headers(); self.wfile.write(b)
        def do_GET(self):
            if self.path in ("/", "/index.html"): return self._send(200, PAGE.replace("/*BOOT*/", "window.LIVE=true;"), "text/html; charset=utf-8")
            if self.path == "/api/state": return self._send(200, json.dumps(lab.state()))
            if self.path == "/schematic.svg":
                svg = lab.schematic_svg()
                return self._send(200, svg, "image/svg+xml") if svg else self._send(404, "no schematic", "text/plain")
            if self.path == "/api/ping": return self._send(200, "{}")
            self._send(404, "not found", "text/plain")
        def do_POST(self):
            if self.path != "/api/run": return self._send(404, "not found", "text/plain")
            n = int(self.headers.get("Content-Length", 0))
            try:
                params = json.loads(self.rfile.read(n) or b"{}").get("params", {})
                return self._send(200, json.dumps(lab.run(params)))
            except Exception as e:  # noqa: BLE001 - shown in the UI
                return self._send(500, json.dumps({"errors": [f"{type(e).__name__}: {e}"]}))
    return H


def static_html(lab, out):
    res = lab.run({})
    svg = lab.schematic_svg()
    boot = "window.LIVE=false;window.STATE=%s;window.RESULT=%s;window.SVG=%s;" % (
        json.dumps(lab.state()), json.dumps(res), json.dumps(svg.decode(errors="ignore") if svg else None))
    Path(out).write_text(PAGE.replace("/*BOOT*/", boot.replace("</", "<\\/")))
    return out


def main():
    ap = argparse.ArgumentParser(); ap.add_argument("design"); ap.add_argument("--bench"); ap.add_argument("--port", type=int, default=0)
    ap.add_argument("--static"); ap.add_argument("--no-browser", action="store_true")
    a = ap.parse_args()
    lab = Lab(a.design, a.bench)
    if a.static:
        print(json.dumps({"static": static_html(lab, a.static)})); return
    srv = ThreadingHTTPServer(("127.0.0.1", a.port), make_handler(lab))
    url = f"http://127.0.0.1:{srv.server_address[1]}/"
    (lab.out / "url.txt").write_text(url)
    print(json.dumps({"url": url, "pid": os.getpid()}), flush=True)
    if not a.no_browser:
        threading.Thread(target=lambda: (time.sleep(0.5), webbrowser.open(url)), daemon=True).start()
    srv.serve_forever()


def launch(design, bench=None, port=0, browser=True):
    """Start the lab as a detached process; returns {"url", "pid"}."""
    log = Path(analog_sim.load_bench(design, bench)[1]).parent / "lab"; log.mkdir(parents=True, exist_ok=True)
    (log / "url.txt").unlink(missing_ok=True)
    cmd = [sys.executable, str(Path(__file__).resolve()), str(design), "--port", str(port)] + (["--bench", str(bench)] if bench else []) \
        + ([] if browser else ["--no-browser"])
    p = subprocess.Popen(cmd, stdout=open(log / "server.log", "w"), stderr=subprocess.STDOUT, start_new_session=True)
    for _ in range(100):
        if (log / "url.txt").exists(): return {"url": (log / "url.txt").read_text().strip(), "pid": p.pid}
        if p.poll() is not None: break
        time.sleep(0.1)
    return {"error": "lab did not start", "log": (log / "server.log").read_text()[-2000:]}


PAGE = r"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>eda-review virtual lab</title>
<style>
:root{--bg:#f6f7f9;--panel:#fff;--ink:#1d2430;--mute:#6b7380;--line:#e3e6eb;--ok:#1f8f4e;--warn:#c27c0e;--bad:#c62f2f;--acc:#2f5fd0;
--scope:#0f1720;--grid:#233040}
*{box-sizing:border-box}body{margin:0;font:13px/1.45 system-ui,-apple-system,Segoe UI,Roboto,sans-serif;background:var(--bg);color:var(--ink)}
header{display:flex;align-items:center;gap:14px;padding:10px 18px;background:var(--panel);border-bottom:1px solid var(--line);position:sticky;top:0;z-index:5}
header h1{font-size:15px;margin:0;font-weight:650}header .sub{color:var(--mute);font-size:12px}
.status{margin-left:auto;font-size:12px;color:var(--mute);display:flex;gap:8px;align-items:center}
.dot{width:9px;height:9px;border-radius:50%;background:var(--ok)}.dot.busy{background:var(--warn);animation:p 1s infinite}@keyframes p{50%{opacity:.3}}
main{display:grid;grid-template-columns:330px 1fr;gap:14px;padding:14px 18px}
.card{background:var(--panel);border:1px solid var(--line);border-radius:10px;padding:12px 14px;margin-bottom:14px}
.card h2{font-size:12px;text-transform:uppercase;letter-spacing:.06em;color:var(--mute);margin:0 0 8px;font-weight:600}
.slider{margin:8px 0}.slider label{display:flex;justify-content:space-between;font-size:12px}.slider label b{font-variant-numeric:tabular-nums}
input[type=range]{width:100%}
table{width:100%;border-collapse:collapse;font-size:12px}td,th{padding:4px 4px;border-bottom:1px solid var(--line);text-align:left;vertical-align:top}
th{color:var(--mute);font-weight:500}td.num{font-variant-numeric:tabular-nums;text-align:right;white-space:nowrap}
.badge{display:inline-block;padding:1px 6px;border-radius:9px;font-size:11px;font-weight:600}
.b-ok{background:#e3f4ea;color:var(--ok)}.b-warn{background:#fbf0dc;color:var(--warn)}.b-bad{background:#fbe4e4;color:var(--bad)}.b-mute{background:#eef0f3;color:var(--mute)}
.bar{height:6px;background:#eef0f3;border-radius:3px;overflow:hidden;margin-top:3px}.bar i{display:block;height:100%}
.tabs{display:flex;gap:4px;margin-bottom:10px;flex-wrap:wrap}.tabs button{border:1px solid var(--line);background:var(--panel);padding:6px 12px;border-radius:7px;cursor:pointer;font:inherit}
.tabs button.on{background:var(--ink);color:#fff;border-color:var(--ink)}
.inst{background:var(--scope);border-radius:10px;padding:10px;position:relative}
canvas{width:100%;display:block}
.probes{display:flex;gap:6px;flex-wrap:wrap;margin:8px 0 0}.probes label{display:flex;gap:4px;align-items:center;background:var(--panel);border:1px solid var(--line);padding:3px 8px;border-radius:7px;cursor:pointer}
.sw{width:10px;height:10px;border-radius:2px;display:inline-block}
.readout{position:absolute;right:16px;top:12px;color:#cfe3ff;font:12px ui-monospace,monospace;text-align:right;pointer-events:none;white-space:pre}
.msg{padding:8px 10px;border-radius:7px;margin:4px 0;font-size:12px}.msg.e{background:#fbe4e4;color:#8a1f1f}.msg.w{background:#fbf0dc;color:#7a4e08}
#sch{background:#fff;border-radius:8px;overflow:auto;max-height:70vh}#sch svg{width:100%;height:auto}
.kv{display:grid;grid-template-columns:auto 1fr;gap:2px 10px;font-size:12px}.kv span:nth-child(odd){color:var(--mute)}
select,button.small{font:inherit;padding:3px 6px;border:1px solid var(--line);border-radius:6px;background:var(--panel)}
.note{color:var(--mute);font-size:11px}
@media (max-width:900px){main{grid-template-columns:1fr}}
</style></head><body>
<header><div><h1 id="title">Virtual lab</h1><div class="sub" id="sub"></div></div>
<div class="status"><span id="stxt">loading…</span><span class="dot" id="sdot"></span></div></header>
<main>
<aside>
 <div class="card"><h2>Controls</h2><div id="ctl"></div><div class="note" id="ctlnote"></div></div>
 <div class="card"><h2>Expectations (from datasheets / intent)</h2><table id="exp"></table></div>
 <div class="card"><h2>Datasheet stress (worst case in transient)</h2><table id="lim"></table></div>
 <div class="card"><h2>Operating point</h2><table id="op"></table></div>
 <div class="card"><h2>Power</h2><div class="kv" id="pwr"></div></div>
 <div class="card" id="msgcard"><h2>Simulator messages</h2><div id="msgs"></div></div>
</aside>
<section>
 <div class="tabs" id="tabs"></div>
 <div id="view"></div>
 <div class="probes" id="probes"></div>
 <div class="card" style="margin-top:14px"><h2>Models used</h2><table id="mods"></table>
  <div class="note">vendor = manufacturer SPICE model; derived = fitted to datasheet figures; substitute = no model found (indicative only).</div></div>
</section>
</main>
<script>
/*BOOT*/
const COLORS=["#ffd166","#4cc9f0","#f72585","#90be6d","#f8961e","#b388ff","#43aa8b","#ff6b6b"];
let S=null,R=null,vals={},tab="scope",shown={},timer=null,trig=true;
const $=id=>document.getElementById(id);
function si(v,u=""){if(v===null||v===undefined||isNaN(v))return"–";const a=Math.abs(v);const P=[[1e9,"G"],[1e6,"M"],[1e3,"k"],[1,""],[1e-3,"m"],[1e-6,"µ"],[1e-9,"n"],[1e-12,"p"]];
 if(a===0)return"0 "+u;for(const[k,s]of P)if(a>=k*0.9999)return(+(v/k).toPrecision(4))+" "+s+u;return v.toExponential(2)+" "+u}
function busy(b,t){$("sdot").className="dot"+(b?" busy":"");$("stxt").textContent=t}
async function boot(){
 if(window.LIVE){S=await (await fetch("/api/state")).json()}else{S=window.STATE}
 $("title").textContent=(S.bench.title||S.info.name);$("sub").textContent=(S.bench.intent||"")+"  ·  "+S.info.name+"  ·  bench: "+S.bench_path;
 S.params.forEach(p=>vals[p.name]=p.value);buildControls();buildTabs();
 if(window.LIVE)await run();else{R=window.RESULT;render();busy(false,"static snapshot — run the live lab for sliders")}
}
function buildControls(){
 const c=$("ctl");c.innerHTML="";
 S.params.forEach(p=>{const d=document.createElement("div");d.className="slider";
  d.innerHTML=`<label><span>${p.label||p.name}</span><b id="v_${p.name}">${si(+p.value)}</b></label><input type="range" min="${p.min}" max="${p.max}" step="${p.step||((p.max-p.min)/100)}" value="${p.value}" ${window.LIVE?"":"disabled"}>`;
  const r=d.querySelector("input");r.oninput=()=>{vals[p.name]=+r.value;$("v_"+p.name).textContent=si(+r.value);clearTimeout(timer);timer=setTimeout(run,350)};c.appendChild(d)});
 const pr=document.createElement("div");pr.className="slider";
 pr.innerHTML=`<label><span>Add probe on any net</span></label><select id="addp"><option value="">— net —</option>${S.info.nets.map(n=>`<option>${n}</option>`).join("")}</select>`;
 if(window.LIVE)c.appendChild(pr);
 const sel=pr.querySelector("select");if(sel)sel.onchange=()=>{if(!sel.value)return;const pb=(vals.probes||S.bench.probes||[]).slice();if(!pb.includes(sel.value))pb.push(sel.value);vals.probes=pb;shown[sel.value]=true;run()};
 $("ctlnote").textContent=window.LIVE?"Every change re-runs ngspice on the board netlist.":"Snapshot: sliders disabled.";
}
function buildTabs(){const T=[["scope","Oscilloscope"],["spec","Spectrum analyser"],["bode","Bode plot"],["sch","Schematic"]];
 $("tabs").innerHTML=T.map(([k,l])=>`<button data-k="${k}" class="${k===tab?"on":""}">${l}</button>`).join("");
 $("tabs").querySelectorAll("button").forEach(b=>b.onclick=()=>{tab=b.dataset.k;buildTabs();render()})}
async function run(){busy(true,"simulating…");
 const params={};S.params.forEach(p=>{if(vals[p.name]!==p.value)params[p.name]=vals[p.name]});if(vals.probes)params.probes=vals.probes;
 try{const r=await fetch("/api/run",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({params})});R=await r.json()}
 catch(e){R={errors:[String(e)]}}
 render();busy(false,(R.errors&&R.errors.length?"errors — see messages":"done")+(R.elapsed?` · ${R.elapsed}s`:""))}
function probeList(){const t=R.tran&&R.tran.v?Object.keys(R.tran.v):[];return t}
function render(){if(!R)return;renderSide();
 const v=$("view");const probes=probeList();probes.forEach((p,i)=>{if(shown[p]===undefined)shown[p]=true});
 $("probes").innerHTML=(tab==="sch"?"":probes.map((p,i)=>`<label><input type="checkbox" ${shown[p]?"checked":""} data-p="${p}"><span class="sw" style="background:${COLORS[i%8]}"></span>${p}</label>`).join(""));
 if(tab==="scope"&&R.tran&&R.tran.zoom)$("probes").innerHTML+=`<label style="margin-left:auto"><input type="checkbox" id="trg" ${trig?"checked":""}>triggered view (last cycles)</label>`;
 $("probes").querySelectorAll("input[data-p]").forEach(c=>c.onchange=()=>{shown[c.dataset.p]=c.checked;render()});
 if($("trg"))$("trg").onchange=()=>{trig=$("trg").checked;render()};
 if(tab==="sch"){v.innerHTML=`<div class="card"><div id="sch">loading schematic…</div><div class="note">Node voltages at the DC operating point are listed under Operating point.</div></div>`;
  if(window.LIVE)fetch("/schematic.svg").then(r=>r.ok?r.text():null).then(t=>$("sch").innerHTML=t||"No KiCad schematic (imported netlist).");
  else $("sch").innerHTML=window.SVG||"No schematic in snapshot.";return}
 v.innerHTML=`<div class="inst"><canvas id="cv" height="430"></canvas><div class="readout" id="ro"></div></div>`;
 const cv=$("cv");const W=cv.clientWidth;cv.width=W*devicePixelRatio;cv.height=430*devicePixelRatio;const g=cv.getContext("2d");g.scale(devicePixelRatio,devicePixelRatio);
 if(tab==="scope")scope(g,W,430,probes);else if(tab==="spec")spec(g,W,430,probes);else bode(g,W,430)}
function axes(g,W,H,x0,x1,y0,y1,xl,yl,logx){const L=58,B=30,T=12,Rr=12;g.fillStyle="#0f1720";g.fillRect(0,0,W,H);g.strokeStyle="#233040";g.lineWidth=1;g.fillStyle="#8aa0b8";g.font="11px ui-monospace,monospace";
 const X=v=>L+(W-L-Rr)*((logx?Math.log10(v)-Math.log10(x0):v-x0)/((logx?Math.log10(x1)-Math.log10(x0):x1-x0)||1)),Y=v=>T+(H-T-B)*(1-(v-y0)/((y1-y0)||1));
 for(let i=0;i<=10;i++){const xv=logx?Math.pow(10,Math.log10(x0)+i*(Math.log10(x1)-Math.log10(x0))/10):x0+i*(x1-x0)/10;const x=X(xv);g.beginPath();g.moveTo(x,T);g.lineTo(x,H-B);g.stroke();if(i%2==0)g.fillText(si(xv,xl),x-18,H-10)}
 for(let i=0;i<=8;i++){const yv=y0+i*(y1-y0)/8;const y=Y(yv);g.beginPath();g.moveTo(L,y);g.lineTo(W-Rr,y);g.stroke();g.fillText(yl==="dB"||yl==="dBV"||yl==="°"?yv.toFixed(1):si(yv,yl),2,y+4)}
 return{X,Y,L,B,T,Rr}}
function rng(arrs){let a=Infinity,b=-Infinity;arrs.forEach(v=>v.forEach(x=>{if(x<a)a=x;if(x>b)b=x}));if(!isFinite(a))return[0,1];if(b-a<1e-9){a-=0.5;b+=0.5}const m=(b-a)*0.08;return[a-m,b+m]}
function scope(g,W,H,probes){if(!R.tran||!R.tran.time){g.fillStyle="#cfe3ff";g.fillText("No transient analysis in the bench.",20,40);return}
 const Z=trig&&R.tran.zoom?R.tran.zoom:R.tran;const t=Z.time;
 const on=probes.filter(p=>shown[p]&&Z.v[p]);const[y0,y1]=rng(on.map(p=>Z.v[p]));const A=axes(g,W,H,t[0],t[t.length-1],y0,y1,"s","V");
 on.forEach(p=>{const i=probes.indexOf(p);g.strokeStyle=COLORS[i%8];g.lineWidth=1.3;g.beginPath();Z.v[p].forEach((v,k)=>{const x=A.X(t[k]),y=A.Y(v);k?g.lineTo(x,y):g.moveTo(x,y)});g.stroke()});
 const st=R.tran.steady||{};$("ro").textContent=on.map(p=>`${p}: ${si(st[p]?.vpp,"Vpp")}  f=${si(st[p]?.freq,"Hz")}  avg=${si(st[p]?.vavg,"V")}`).join("\n");
 g.fillStyle="#8aa0b8";
 if(!(trig&&R.tran.zoom)){g.strokeStyle="#ffffff33";g.setLineDash([4,4]);const xs=A.X(R.tran.start);g.beginPath();g.moveTo(xs,A.T);g.lineTo(xs,H-A.B);g.stroke();g.setLineDash([]);
  g.fillText("start-up | steady-state window (used for measurements)",Math.max(A.L+4,xs-150),H-A.B-8)}
 else g.fillText(`triggered: last ${si(t[t.length-1]-t[0],"s")} (${(R.tran.zoom.f*(t[t.length-1]-t[0])).toFixed(1)} periods)`,A.L+6,H-A.B-8)}
function spec(g,W,H,probes){const sp=R.spectrum||{};const on=probes.filter(p=>shown[p]&&sp[p]);if(!on.length){g.fillStyle="#cfe3ff";g.fillText("No spectrum (needs a transient analysis).",20,40);return}
 const f=sp[on[0]].f;let lo=Infinity,hi=-Infinity;on.forEach(p=>sp[p].dbv.forEach(d=>{if(d>hi)hi=d}));lo=hi-100;
 const A=axes(g,W,H,0,f[f.length-1],lo,hi+5,"Hz","dBV");
 on.forEach(p=>{const i=probes.indexOf(p);g.strokeStyle=COLORS[i%8];g.lineWidth=1.1;g.beginPath();sp[p].f.forEach((x,k)=>{const y=A.Y(Math.max(lo,sp[p].dbv[k]));k?g.lineTo(A.X(x),y):g.moveTo(A.X(x),y)});g.stroke();
  const d=sp[p].dbv,ff=sp[p].f;const pk=[];for(let k=1;k<d.length-1;k++)if(d[k]>d[k-1]&&d[k]>=d[k+1]&&d[k]>hi-60)pk.push([d[k],ff[k]]);pk.sort((a,b)=>b[0]-a[0]);
  g.fillStyle=COLORS[i%8];pk.slice(0,4).forEach(([dd,fx])=>{g.fillText(`${si(fx,"Hz")} ${dd.toFixed(1)}dBV`,A.X(fx)+3,A.Y(dd)-3)})});
 $("ro").textContent="Hann window, steady-state part of the transient"}
function bode(g,W,H){const ac=R.ac;if(!ac||!ac.f||!ac.f.length){g.fillStyle="#cfe3ff";g.fillText("No AC analysis in the bench.",20,40);return}
 const src=Object.values(S.bench.sources||{}).find(s=>s.ac!==undefined&&s.ac!==null);const refn=src?src.net:null;
 const nets=Object.keys(ac.nets).filter(n=>n!==refn&&shown[n]!==false);
 const gain=n=>ac.nets[n].db.map((d,k)=>refn&&ac.nets[refn]?d-ac.nets[refn].db[k]:d);
 const[y0,y1]=rng(nets.map(gain));const A=axes(g,W,H,ac.f[0],ac.f[ac.f.length-1],y0,y1,"Hz","dB",true);
 nets.forEach((n,i)=>{g.strokeStyle=COLORS[(probeList().indexOf(n)+8)%8];g.lineWidth=1.4;g.beginPath();gain(n).forEach((d,k)=>{const x=A.X(ac.f[k]),y=A.Y(d);k?g.lineTo(x,y):g.moveTo(x,y)});g.stroke()});
 $("ro").textContent=refn?`gain relative to ${refn} (input pin)`:"node voltage per 1 V AC source"}
function renderSide(){
 $("exp").innerHTML="<tr><th></th><th>check</th><th class=num>value</th><th class=num>limits</th></tr>"+(R.measures||[]).map(m=>{const b=m.pass===true?"b-ok":m.pass===false?"b-bad":"b-mute";
  return`<tr title="${(m.source||"").replace(/"/g,"'")}"><td><span class="badge ${b}">${m.pass===true?"PASS":m.pass===false?"FAIL":"n/a"}</span></td><td>${m.id} ${m.what||""}</td><td class=num>${m.value==null?"–":si(m.value)}</td><td class=num>${m.min!=null?si(m.min):""}…${m.max!=null?si(m.max):""}</td></tr>`}).join("");
 $("lim").innerHTML="<tr><th>part</th><th>rating</th><th class=num>worst</th><th style='width:38%'>% of max</th></tr>"+(R.limits||[]).sort((a,b)=>b.pct-a.pct).map(l=>{
  const c=l.status==="FAIL"?"var(--bad)":l.status==="WARN"?"var(--warn)":"var(--ok)";
  return`<tr title="${(l.source||"").replace(/"/g,"'")}"><td>${l.ref}</td><td>${l.param.replace("_max","")} ≤ ${si(l.limit,l.unit)}</td><td class=num>${si(l.value,l.unit)}</td><td><b style="color:${c}">${l.pct}%</b><div class="bar"><i style="width:${Math.min(100,l.pct)}%;background:${c}"></i></div></td></tr>`}).join("");
 const dv=R.devices||{};$("op").innerHTML="<tr><th>part</th><th>region</th><th class=num>bias</th></tr>"+Object.entries(dv).map(([r,d])=>{
  const reg=d.region||"";const b=/active|saturation$/.test(reg)&&!/triode/.test(reg)?"b-ok":/cut|off/.test(reg)?"b-mute":"b-warn";
  const bias=d.ic!==undefined?`Ic ${si(d.ic,"A")} · Vce ${si(d.vce,"V")} · Vbe ${si(d.vbe,"V")}`:d.vds!==undefined?`Id ${si(d.id,"A")} · Vds ${si(d.vds,"V")} · Vgs ${si(d.vgs,"V")}`:`If ${si(d.id,"A")} · Vf ${si(d.vf,"V")}`;
  return`<tr><td>${r}<div class="note">${d.model}</div></td><td>${reg?`<span class="badge ${b}">${reg}</span>`:""}</td><td class=num>${bias}</td></tr>`}).join("")+
  (R.op?`<tr><td colspan=3 class="note">${Object.entries(R.op).slice(0,40).map(([k,v])=>`${k}=${si(v,"V")}`).join(" · ")}</td></tr>`:"");
 const pw=R.power||{};$("pwr").innerHTML=Object.entries(pw).filter(([k])=>!k.startsWith("_")).map(([k,v])=>`<span>${k}</span><span>${Object.entries(v).map(([a,b])=>a.includes("dbm")?`${b.toFixed(1)} dBm`:si(b,a.includes("_a")?"A":"W")).join(" · ")}</span>`).join("")||"<span>–</span>";
 const ms=[...(R.errors||[]).map(e=>`<div class="msg e">${e}</div>`),...(R.warnings||[]).map(w=>`<div class="msg w">${w}</div>`)];$("msgs").innerHTML=ms.join("")||"<div class=note>none</div>";
 $("mods").innerHTML=Object.entries(R.models||{}).map(([r,m])=>`<tr><td>${r}</td><td>${m.model}</td><td><span class="badge ${m.fidelity==="vendor"||m.fidelity==="user"?"b-ok":m.fidelity==="derived"?"b-warn":"b-bad"}">${m.fidelity}</span></td></tr>`).join("");
}
window.addEventListener("resize",()=>render());boot();
</script></body></html>"""

if __name__ == "__main__":
    main()
