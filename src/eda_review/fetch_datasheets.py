#!/usr/bin/env python3
"""Download datasheets for every BOM line that has a part number.
usage: fetch_datasheets.py <bom.json> [--dir datasheets] [--refresh]

Order of sources per part:  1) Datasheet URL from the schematic symbol
                            2) JLCPCB/LCSC catalogue (exact part-number match only, no API key)
Each PDF is converted to text (pdftotext) and VERIFIED: the text must mention the part number.
Parts that stay unresolved are listed under "needs_web_search" for Claude to find with WebSearch,
then save with:  fetch_datasheets.py bom.json --url REF=https://...pdf
"""
import argparse, json, re, subprocess, sys, time
from pathlib import Path
import requests

UA = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126 Safari/537.36",
      "Accept": "application/pdf,text/html;q=0.9,*/*;q=0.8"}
JLC = "https://jlcpcb.com/api/overseas-pcb-order/v1/shoppingCart/smtGood/selectSmtComponentList"

def norm(s): return re.sub(r"[^A-Z0-9]", "", (s or "").upper())

def looks_like_pn(s):
    s = (s or "").strip()
    return bool(s) and " " not in s and re.search(r"[A-Za-z]", s) and re.search(r"\d", s) and len(s) >= 4

def core_tokens(pn):
    """Progressively shorter tokens used to verify a datasheet mentions the part: TMP117AIDRVR -> TMP117AIDRVR, TMP117AIDRV, ... TMP117"""
    n = norm(pn); m = re.match(r"[A-Z]+\d+", n)
    floor = len(m.group(0)) if m else max(4, len(n) - 4)
    return [n[:i] for i in range(len(n), floor - 1, -1)]

def jlc_lookup(key, lcsc=""):
    body = {"keyword": lcsc or key, "currentPage": 1, "pageSize": 25}
    try:
        r = requests.post(JLC, json=body, headers=UA, timeout=25); r.raise_for_status()
        lst = (((r.json() or {}).get("data") or {}).get("componentPageInfo") or {}).get("list") or []
    except Exception as e:
        return None, f"jlc error: {e}"
    k = norm(key)
    for c in lst:
        model = norm(c.get("componentModelEn"))
        exact = (lcsc and c.get("componentCode") == lcsc) or model == k or \
                (min(len(model), len(k)) >= 6 and (model.startswith(k) or k.startswith(model)) and abs(len(model) - len(k)) <= 4)
        if exact and c.get("dataManualUrl"):
            return {"url": c["dataManualUrl"], "lcsc": c.get("componentCode"), "model": c.get("componentModelEn"),
                    "brand": c.get("componentBrandEn"), "package": c.get("componentSpecificationEn"),
                    "stock": c.get("stockCount"), "product_page": c.get("lcscGoodsUrl")}, None
    return None, f"no exact catalogue match (saw: {', '.join(c.get('componentModelEn','?') for c in lst[:5]) or 'nothing'})"

VENDOR_PREFIX = [(r"^(TMP|SN|LM|TPS|TLV|INA|OPA|TXS|TCAN|ISO|DRV|BQ|CC|MSP|ADS|DAC|LP|UCC|TL|TCA|PCA95|TS)\d", "ti"),
                 (r"^(STM32|STM8|LD|L78|LSM|LIS|VL53|STL|ST[A-Z]?\d)", "st"), (r"^(MAX|DS\d|AD[A-Z]?\d|LT[CM]?\d|ADM|ADXL)", "adi"),
                 (r"^(BM[PEAIG]\d|BNO|BHI)", "bosch"), (r"^(MCP|PIC|ATMEGA|ATTINY|ATSAM|SAM[DE]|24[LC]C|25[LA]C)", "microchip"),
                 (r"^(PESD|BAT54|BC8|BSS|PMEG|74(LVC|HC|AHC))", "nexperia"), (r"^(NCP|NCV|MBR|FDN|NTR|MMBT|1N|SS\d|ES\d|S[1-3][A-M])", "onsemi")]
BRAND = {"texas instruments": "ti", "ti": "ti", "stmicroelectronics": "st", "st": "st", "analog devices": "adi",
         "maxim integrated": "adi", "adi": "adi", "bosch": "bosch", "microchip": "microchip", "nexperia": "nexperia", "onsemi": "onsemi"}

def vendor_urls(key, brand=""):
    """Predictable manufacturer datasheet URLs (no API key). Tries progressively shorter base part numbers."""
    k = norm(key); v = BRAND.get((brand or "").lower())
    if not v:
        v = next((vv for rx, vv in VENDOR_PREFIX if re.match(rx, k)), None)
    if not v: return []
    toks = core_tokens(key)
    if v in ('ti', 'adi', 'microchip'): toks = toks[::-1]   # these vendors name files by the base part
    out = []
    for t in toks:
        lo = t.lower()
        if v == "ti": out.append(f"https://www.ti.com/lit/ds/symlink/{lo}.pdf")
        elif v == "st": out.append(f"https://www.st.com/resource/en/datasheet/{lo}.pdf")
        elif v == "adi": out.append(f"https://www.analog.com/media/en/technical-documentation/data-sheets/{t}.pdf")
        elif v == "nexperia": out.append(f"https://assets.nexperia.com/documents/data-sheet/{t}.pdf")
        elif v == "onsemi": out.append(f"https://www.onsemi.com/download/data-sheet/pdf/{lo}-d.pdf")
        elif v == "microchip": out.append(f"https://ww1.microchip.com/downloads/en/DeviceDoc/{t}.pdf")
    return out[:10]

def download(url, dest):
    try:
        r = requests.get(url, headers=UA, timeout=(10, 40), allow_redirects=True)
    except Exception as e:
        return False, f"download error: {e}"
    data = r.content
    if data[:4] != b"%PDF":
        # Some vendors serve an HTML landing page: follow the first .pdf link on it
        m = re.search(rb'href="([^"]+\.pdf[^"]*)"', data, re.I)
        if m:
            link = requests.compat.urljoin(r.url, m.group(1).decode(errors="ignore"))
            try:
                data = requests.get(link, headers=UA, timeout=60).content
            except Exception as e:
                return False, f"pdf link error: {e}"
        if data[:4] != b"%PDF":
            return False, f"not a PDF (HTTP {r.status_code}, {r.headers.get('content-type')})"
    dest.write_bytes(data)
    return True, f"{len(data)//1024} KB"

def verify(pdf, key):
    txt = pdf.with_suffix(".txt")
    subprocess.run(["pdftotext", "-layout", str(pdf), str(txt)], capture_output=True)
    text = norm(txt.read_text(errors="ignore")[:400000]) if txt.exists() else ""
    for t in core_tokens(key):
        if t in text:
            return True, t
    return False, None

def main():
    ap = argparse.ArgumentParser(); ap.add_argument("bom"); ap.add_argument("--dir")
    ap.add_argument("--refresh", action="store_true"); ap.add_argument("--url", action="append", default=[], help="REF=URL manual override")
    a = ap.parse_args()
    bomp = Path(a.bom); bom = json.loads(bomp.read_text())
    ddir = Path(a.dir) if a.dir else bomp.parent / "datasheets"; ddir.mkdir(parents=True, exist_ok=True)
    idxp = ddir / "index.json"; index = json.loads(idxp.read_text()) if idxp.exists() and not a.refresh else {}
    manual = dict(u.split("=", 1) for u in a.url)
    for it in bom["items"]:
        key = it.get("mpn") or it["value"]
        refs = ",".join(it["refs"])
        if not it.get("needs_datasheet"): continue
        if not looks_like_pn(key) and not it.get("lcsc") and not any(r in manual for r in it["refs"]):
            index[refs] = {"key": key, "status": "no_part_number", "note": "add an MPN field to the symbol"}; continue
        if refs in index and index[refs].get("status") == "ok" and not any(r in manual for r in it["refs"]): continue
        entry = {"key": key, "refs": it["refs"], "tried": []}
        cands = [manual[r] for r in it["refs"] if r in manual]
        if it.get("datasheet_url", "").startswith("http"): cands.append(it["datasheet_url"])
        info, why = jlc_lookup(key, it.get("lcsc", ""))
        if info: cands.append(info["url"]); entry["catalogue"] = info
        else: entry["tried"].append(why)
        cands += vendor_urls(key, (info or {}).get("brand") or it.get("manufacturer", ""))
        dest = ddir / (re.sub(r"[^A-Za-z0-9._-]", "_", key) + ".pdf")
        for url in dict.fromkeys(cands):
            ok, msg = download(url, dest)
            if not ok: entry["tried"].append(f"{url}: {msg}"); continue
            good, token = verify(dest, key)
            if good:
                entry.update(status="ok", url=url, pdf=str(dest), text=str(dest.with_suffix(".txt")), verified_token=token); break
            entry["tried"].append(f"{url}: PDF does not mention {key} (wrong datasheet?)")
            dest.unlink(missing_ok=True); dest.with_suffix(".txt").unlink(missing_ok=True)
        else:
            entry["status"] = "needs_web_search"
        index[refs] = entry; time.sleep(0.3)
        print(f"{entry['status']:16s} {refs[:30]:30s} {key}  {entry.get('url','') or (entry['tried'][-1] if entry['tried'] else '')[:110]}")
    idxp.write_text(json.dumps(index, indent=2))
    st = {}
    for v in index.values(): st[v["status"]] = st.get(v["status"], 0) + 1
    print("summary:", st, "->", idxp)
    todo = [f"{k}: {v['key']}" for k, v in index.items() if v["status"] == "needs_web_search"]
    if todo: print("needs_web_search:\n  " + "\n  ".join(todo))

if __name__ == "__main__":
    main()
