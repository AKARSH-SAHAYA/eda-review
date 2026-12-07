#!/usr/bin/env python3
"""Run firmware on a simulated board in Renode (headless), Proteus-style.

usage: renode_sim.py --firmware fw.elf|.hex|.bin --mcu STM32H743VIT6 [--config sim.json] [--seconds 2] [--out DIR]

sim.json (optional) describes the board around the MCU, usually derived from the schematic:
{
  "platform": "platforms/cpus/stm32h743.repl",      # optional override of the auto-picked platform
  "uarts": ["usart1"],                               # UARTs to capture (default: all usart*/uart* found)
  "i2c_devices": [                                   # generic register-map devices (renode/models/GenericRegisterI2C.cs)
     {"name": "bmp581", "bus": "i2c1", "address": "0x46", "registers": {"0x01": "0x50"}}],
  "builtin_devices": [                               # Renode's own models, raw .repl lines
     "tmp108: Sensors.TMP108 @ i2c1 0x48"],
  "monitor": ["sysbus.gpioPortE OnGPIO 3 true"]      # extra monitor commands before start
}
Outputs in --out: sim.resc, renode.log, <uart>.log, summary.json
"""
import argparse, json, os, re, shutil, subprocess, sys, time
from pathlib import Path

SKILL = Path(__file__).resolve().parent
RENODE = os.environ.get("RENODE") or shutil.which("renode") or str(Path.home() / ".local/bin/renode")

def renode_root():
    real = Path(os.path.realpath(RENODE))
    return real.parent

def pick_platform(mcu: str) -> str:
    m = mcu.upper().replace("-", "")
    cpus = renode_root() / "platforms" / "cpus"
    avail = {p.stem.upper(): p for p in cpus.glob("*.repl")}
    # longest-prefix match: STM32H743VIT6 -> STM32H743 ; STM32F407VG -> STM32F4
    for n in range(len(m), 4, -1):
        key = m[:n]
        if key in avail:
            return str(avail[key].relative_to(renode_root()))
    raise SystemExit(f"No Renode platform for {mcu}. Available: {', '.join(sorted(avail))}")

def load_cmd(fw: Path) -> str:
    ext = fw.suffix.lower()
    if ext in (".elf", ".axf", ".out", ""):
        return f"sysbus LoadELF @{fw}"
    if ext in (".hex", ".ihex"):
        return f"sysbus LoadHEX @{fw}"
    if ext == ".bin":
        return f"sysbus LoadBinary @{fw} 0x08000000\ncpu VectorTableOffset 0x08000000"
    raise SystemExit(f"Unsupported firmware type {ext}")

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--firmware", required=True)
    ap.add_argument("--mcu", required=True)
    ap.add_argument("--config")
    ap.add_argument("--seconds", type=float, default=2.0, help="emulated time to run")
    ap.add_argument("--out", default="sim_out")
    ap.add_argument("--timeout", type=int, default=300, help="wall-clock limit")
    a = ap.parse_args()
    fw = Path(a.firmware).resolve(); out = Path(a.out).resolve(); out.mkdir(parents=True, exist_ok=True)
    cfg = json.loads(Path(a.config).read_text()) if a.config else {}
    platform = cfg.get("platform") or pick_platform(a.mcu)
    repl_text = (renode_root() / platform).read_text(errors="ignore")
    # collect UART names from the platform (and its includes)
    uart_names = set(re.findall(r"^(u?s?art\d+|lpuart\d+|uart\d+):", repl_text, re.M))
    for inc in re.findall(r'using "([^"]+)"', repl_text):
        p = renode_root() / inc
        if p.exists(): uart_names |= set(re.findall(r"^(u?s?art\d+|lpuart\d+|uart\d+):", p.read_text(errors="ignore"), re.M))
    uarts = cfg.get("uarts") or sorted(uart_names)
    L = ["using sysbus", 'mach create "board"', f"machine LoadPlatformDescription @{platform}"]
    if cfg.get("i2c_devices"):
        L.append(f"include @{SKILL/'renode/models/GenericRegisterI2C.cs'}")
    for d in cfg.get("i2c_devices", []):
        L.append(f'machine LoadPlatformDescriptionFromString "{d["name"]}: I2C.GenericRegisterI2C @ {d["bus"]} {d["address"]}"')
    for line in cfg.get("builtin_devices", []):
        L.append(f'machine LoadPlatformDescriptionFromString "{line}"')
    for d in cfg.get("i2c_devices", []):
        for reg, val in d.get("registers", {}).items():
            L.append(f'sysbus.{d["bus"]}.{d["name"]} SetRegister {reg} {val}')
    for u in uarts:
        L.append(f"sysbus.{u} CreateFileBackend @{out/(u+'.log')} true")
    L += [f"logFile @{out/'renode.log'} true", "logLevel 2", load_cmd(fw)]
    L += cfg.get("monitor", [])
    L += [f'emulation RunFor "{a.seconds}"', "quit"]
    resc = out / "sim.resc"; resc.write_text("\n".join(L) + "\n")
    t0 = time.time()
    p = subprocess.run([RENODE, "--disable-gui", "--plain", "--console", str(resc)],
                       capture_output=True, text=True, timeout=a.timeout, cwd=str(renode_root()))
    console = p.stdout + p.stderr
    (out / "console.log").write_text(console)
    log = (out / "renode.log").read_text(errors="ignore") if (out / "renode.log").exists() else ""
    errors = [l for l in (console + "\n" + log).splitlines() if re.search(r"\[ERROR\]|error:|Exception|Could not", l)]
    unimpl = sorted(set(re.findall(r"(?:Unhandled|unimplemented|non existing)[^\n]{0,160}", log, re.I)))[:50]
    uart_out = {u: (out / (u + ".log")).read_text(errors="ignore") for u in uarts if (out / (u + ".log")).exists()}
    summary = {"platform": platform, "firmware": str(fw), "emulated_seconds": a.seconds,
               "wall_seconds": round(time.time() - t0, 1), "exit_code": p.returncode,
               "uart_output": {k: v for k, v in uart_out.items() if v.strip()},
               "errors": errors[:50], "unimplemented_accesses": unimpl, "out_dir": str(out)}
    (out / "summary.json").write_text(json.dumps(summary, indent=2))
    print(json.dumps(summary, indent=2))

if __name__ == "__main__":
    main()
