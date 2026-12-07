#!/usr/bin/env python3
"""Install Renode (firmware simulator). Linux: downloads the official portable release into ~/.local/opt and
links ~/.local/bin/renode (no sudo). macOS/Windows: prints the official installer link."""
import io, json, platform, sys, tarfile, urllib.request
from pathlib import Path
def main():
    rel = json.load(urllib.request.urlopen("https://api.github.com/repos/renode/renode/releases/latest", timeout=30))
    if platform.system() != "Linux":
        assets = [a["browser_download_url"] for a in rel["assets"] if a["name"].endswith((".dmg", ".msi", ".zip"))]
        print(json.dumps({"installed": False, "note": "Install Renode with the official installer", "release": rel["tag_name"], "downloads": assets})); return
    asset = next(a for a in rel["assets"] if a["name"].endswith("linux-portable.tar.gz"))
    opt = Path.home() / ".local" / "opt"; opt.mkdir(parents=True, exist_ok=True)
    data = urllib.request.urlopen(asset["browser_download_url"], timeout=600).read()
    with tarfile.open(fileobj=io.BytesIO(data)) as t:
        top = t.getnames()[0].split("/")[0]
        t.extractall(opt, filter="data") if sys.version_info >= (3, 12) else t.extractall(opt)
    bin_ = Path.home() / ".local" / "bin"; bin_.mkdir(parents=True, exist_ok=True)
    link = bin_ / "renode"
    if link.is_symlink() or link.exists(): link.unlink()
    link.symlink_to(opt / top / "renode")
    print(json.dumps({"installed": True, "version": rel["tag_name"], "path": str(opt / top), "binary": str(link)}))
if __name__ == "__main__":
    main()
