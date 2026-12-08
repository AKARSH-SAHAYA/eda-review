#!/usr/bin/env python3
"""Build dist/eda-review-<version>.mcpb, the Claude Desktop extension (a zip with manifest.json at the root).
The version is taken from pyproject.toml. Optional: `npx @anthropic-ai/mcpb validate desktop/manifest.json`."""
import json, re, zipfile
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
ver = re.search(r'^version = "([^"]+)"', (ROOT / "pyproject.toml").read_text(), re.M).group(1)
man = json.loads((ROOT / "desktop" / "manifest.json").read_text()); man["version"] = ver
for k in ("manifest_version", "name", "version", "description", "author", "server"):
    assert k in man, f"manifest missing {k}"
out = ROOT / "dist" / f"eda-review-{ver}.mcpb"; out.parent.mkdir(exist_ok=True)
with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
    z.writestr("manifest.json", json.dumps(man, indent=2))
    for f in ("pyproject.toml", "README.md", "LICENSE"):
        z.write(ROOT / f, f)
    for f in sorted((ROOT / "src" / "eda_review").rglob("*")):
        if f.is_file() and "__pycache__" not in f.parts and f.suffix != ".pyc":
            z.write(f, f.relative_to(ROOT).as_posix())
print(f"built {out} ({out.stat().st_size // 1024} KB)")
