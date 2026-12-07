"""Draw issue markers on a PCB copy (Cmts.User layer). usage: python3 pcb_mark.py board.kicad_pcb issues.json"""
import json, sys
import pcbnew
B = pcbnew.LoadBoard(sys.argv[1]); issues = json.load(open(sys.argv[2])); issues = issues.get("issues", issues) if isinstance(issues, dict) else issues
L = pcbnew.Cmts_User; F = pcbnew.FromMM; n = 0
for it in issues:
    if it.get("where") != "pcb" or it.get("x") is None: continue
    c = pcbnew.VECTOR2I(F(it["x"]), F(it["y"]))
    circ = pcbnew.PCB_SHAPE(B); circ.SetShape(pcbnew.SHAPE_T_CIRCLE); circ.SetLayer(L)
    circ.SetCenter(c); circ.SetEnd(pcbnew.VECTOR2I(c.x + F(1.5), c.y)); circ.SetWidth(F(0.25)); B.Add(circ)
    t = pcbnew.PCB_TEXT(B); t.SetLayer(L); t.SetText(f"{it['id']}: {it['category']}")
    t.SetPosition(pcbnew.VECTOR2I(c.x + F(2.0), c.y - F(1.6))); t.SetTextSize(pcbnew.VECTOR2I(F(0.8), F(0.8)))
    t.SetTextThickness(F(0.12)); t.SetHorizJustify(pcbnew.GR_TEXT_H_ALIGN_LEFT); B.Add(t); n += 1
B.Save(sys.argv[1]); print(n)
