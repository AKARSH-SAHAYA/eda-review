"""Lay out PCBs for the bench boards: footprints from the schematic, grid placement, board outline, optional autoroute.
usage (env.sh sourced): uvx --from mcp-server-kicad python pcbgen.py [--route] [name ...]"""
import os
import sys, math, traceback, json
from pathlib import Path
from mcp_server_kicad.pcb import update_pcb_from_schematic, list_pcb_footprints, move_footprint, add_pcb_line, autoroute_pcb, run_drc
import circuits
ROOT = Path(os.environ.get("EDA_RF_BENCH", Path(__file__).resolve().parent / "boards"))
args = [a for a in sys.argv[1:] if not a.startswith("--")]; route = "--route" in sys.argv
names = args or [b["name"] for b in circuits.BOARDS]
for n in names:
    try:
        d = ROOT / n; sch = d / f"{n}.kicad_sch"; pcb = d / f"{n}.kicad_pcb"
        pcb.unlink(missing_ok=True)                               # always lay out from scratch
        update_pcb_from_schematic(schematic_path=str(sch), pcb_path=str(pcb), project_path=str(d / f"{n}.kicad_pro"))
        fps = sorted(list_pcb_footprints(pcb_path=str(pcb)), key=lambda f: (f.reference.rstrip("0123456789"), int("".join(c for c in f.reference if c.isdigit()) or 0)))
        from mcp_server_kicad.pcb import get_footprint_bounds
        cell = {}
        for f in fps:   # courtyard size + 1.5 mm clearance, offset of the courtyard centre from the anchor
            b = get_footprint_bounds(reference=f.reference, pcb_path=str(pcb)).courtyard
            cell[f.reference] = (b["width"] + 1.5, b["height"] + 1.5, (b["min_x"] + b["max_x"]) / 2 - f.x, (b["min_y"] + b["max_y"]) / 2 - f.y)
        area = sum(w * h for w, h, _, _ in cell.values()); maxw = max(max(c[0] for c in cell.values()), math.sqrt(area) * 1.25)
        x0, y0 = 110.0, 80.0; x = y = rowh = 0.0; cols = 0
        for f in fps:
            w, h, dx, dy = cell[f.reference]
            if x + w > maxw and x > 0: x, y, rowh = 0.0, y + rowh, 0.0
            move_footprint(reference=f.reference, x=round(x0 + x + w / 2 - dx, 2), y=round(y0 + y + h / 2 - dy, 2), pcb_path=str(pcb))
            x += w; rowh = max(rowh, h); cols = max(cols, x)
        W, H = cols + 6, y + rowh + 6
        for (a, b, c, e) in [(0, 0, W, 0), (W, 0, W, H), (W, H, 0, H), (0, H, 0, 0)]:
            add_pcb_line(x1=x0 - 3 + a, y1=y0 - 3 + b, x2=x0 - 3 + c, y2=y0 - 3 + e, layer="Edge.Cuts", pcb_path=str(pcb))
        msg = f"placed {len(fps)} fp, {W:.0f}x{H:.0f} mm"
        if route:
            r = autoroute_pcb(pcb_path=str(pcb), max_passes=15, timeout=300)
            rp = Path(r.routed_path); rp.replace(pcb)          # routed board becomes the board
            for extra in d.glob(f"{n}_routed*"): extra.unlink()
            dr = run_drc(pcb_path=str(pcb), output_dir=str(d / "drc"))
            msg += f" | routed +{r.traces_added} tracks {r.vias_added} vias | DRC {dr.violation_count} viol {dr.unconnected_count} unconnected"
        print("pcb", n, msg, flush=True)
    except Exception as e:
        print("FAIL", n, repr(e)[:300], flush=True); traceback.print_exc()
