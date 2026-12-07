#!/usr/bin/env python3
"""Check which eda-review capabilities are available on this machine."""
import shutil, subprocess, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
import edaenv
def ver(cmd):
    try: return subprocess.run(cmd, capture_output=True, text=True, timeout=30).stdout.strip().splitlines()[0]
    except Exception as e: return None
rows = []
try: cli = edaenv.kicad_cli(); rows.append(("kicad-cli (ERC/DRC/export)", True, f"{cli} {ver([cli, 'version'])}"))
except SystemExit: rows.append(("kicad-cli (ERC/DRC/export)", False, "install KiCad 9: sudo add-apt-repository ppa:kicad/kicad-9.0-releases && sudo apt install kicad"))
py = edaenv.pcbnew_python(); rows.append(("pcbnew Python (PCB rules, markers)", bool(py), py or "comes with apt KiCad (not the snap)"))
rows.append(("pdftotext (datasheet text)", bool(shutil.which("pdftotext")), shutil.which("pdftotext") or "sudo apt install poppler-utils"))
ng = shutil.which("ngspice"); ngv = next((l.strip("* ") for l in (subprocess.run([ng, "--version"], capture_output=True, text=True).stdout.splitlines() if ng else []) if "ngspice-" in l), ""); rows.append(("ngspice (circuit simulation)", bool(ng), ngv if ng else "sudo apt install ngspice"))
rn = shutil.which("renode") or (str(Path.home() / ".local/bin/renode") if (Path.home() / ".local/bin/renode").exists() else None)
rows.append(("renode (firmware simulation)", bool(rn), ver([rn, "--version"]) if rn else "portable release from github.com/renode/renode/releases -> ~/.local/opt, symlink ~/.local/bin/renode"))
gcc = shutil.which("arm-none-eabi-gcc"); rows.append(("arm-none-eabi-gcc (build test firmware)", bool(gcc), gcc or "optional: sudo apt install gcc-arm-none-eabi"))
try: import requests; rows.append(("python requests (datasheets)", True, requests.__version__))
except ImportError: rows.append(("python requests (datasheets)", False, "pip install requests"))
for name, ok, note in rows: print(f"{'OK ' if ok else 'MISSING'}  {name:42s} {note}")
