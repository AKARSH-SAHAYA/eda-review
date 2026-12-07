"""Minimal KiCad S-expression reader + schematic symbol/pin geometry."""
import math, re
from pathlib import Path

def parse(text):
    tok = re.compile(r'\(|\)|"(?:\\.|[^"\\])*"|[^\s()"]+')
    stack = [[]]
    for m in tok.finditer(text):
        t = m.group(0)
        if t == "(": stack.append([])
        elif t == ")":
            e = stack.pop(); stack[-1].append(e)
        else:
            stack[-1].append(t[1:-1].replace('\\"', '"') if t.startswith('"') else t)
    return stack[0][0]

def find(node, name): return [c for c in node if isinstance(c, list) and c and c[0] == name]
def first(node, name):
    r = find(node, name); return r[0] if r else None
def prop(node, key):
    for p in find(node, "property"):
        if len(p) > 2 and p[1] == key: return p[2]
    return None

def _pins_of(libsym):
    pins = {}
    def walk(n):
        for c in n:
            if isinstance(c, list) and c:
                if c[0] == "pin":
                    at = first(c, "at"); num = first(c, "number")
                    if at and num: pins.setdefault(num[1], (float(at[1]), float(at[2])))
                else: walk(c)
    walk(libsym); return pins

def sheet_symbols(sch_path):
    """ref -> {file, x, y, rot, mirror, lib_id, pins:{num:(x,y)}} for every placed symbol in this sheet file."""
    root = parse(Path(sch_path).read_text(encoding="utf-8"))
    libs = {}
    ls = first(root, "lib_symbols")
    if ls:
        for s in find(ls, "symbol"): libs[s[1]] = _pins_of(s)
    out = {}
    for s in find(root, "symbol"):
        lib = first(s, "lib_id"); at = first(s, "at"); ref = prop(s, "Reference")
        if not (lib and at and ref): continue
        x, y = float(at[1]), float(at[2]); rot = float(at[3]) if len(at) > 3 else 0.0
        mir = first(s, "mirror"); mir = mir[1] if mir else ""
        a = math.radians(rot); pins = {}
        for num, (px, py) in libs.get(lib[1], {}).items():
            vx, vy = px, -py
            if mir == "y": vx = -vx
            if mir == "x": vy = -vy
            rx = vx * math.cos(a) + vy * math.sin(a); ry = -vx * math.sin(a) + vy * math.cos(a)
            pins[num] = (round(x + rx, 3), round(y + ry, 3))
        out[ref] = {"file": str(sch_path), "x": x, "y": y, "rot": rot, "mirror": mir, "lib_id": lib[1], "pins": pins}
    subs = []
    for sh in find(root, "sheet"):
        f = prop(sh, "Sheetfile") or prop(sh, "Sheet file")
        if f: subs.append(Path(sch_path).parent / f)
    return out, subs

def all_symbols(root_sch):
    seen, todo, out = set(), [Path(root_sch)], {}
    while todo:
        p = todo.pop()
        if p in seen or not p.exists(): continue
        seen.add(p); syms, subs = sheet_symbols(p); out.update({k: v for k, v in syms.items() if k not in out}); todo += subs
    return out
