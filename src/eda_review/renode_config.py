#!/usr/bin/env python3
"""Draft a Renode sim.json from the schematic: picks the MCU platform and lists every I2C device with a
suggested model (Renode built-in when one exists, else GenericRegisterI2C to be filled from the datasheet).
usage: renode_config.py <project> [--out eda_review/sim.json]"""
import argparse, json, re, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
import edaenv
BUILTIN = {r"TMP108": "Sensors.TMP108", r"TMP103": "Sensors.TMP103", r"SI70\d\d": "Sensors.SI70xx", r"BMP180": "Sensors.BMP180",
           r"LPS25HB": "Sensors.LPS25HB", r"ADXL345": "Sensors.ADXL345", r"LIS2DW12": "Sensors.LIS2DW12", r"LSM6DSO": "Sensors.LSM6DSO_IMU",
           r"ICM20948": "Sensors.ICM20948", r"VEML7700": "Sensors.VEML7700", r"HS300\d": "Sensors.HS3001", r"INA228": "Sensors.INA228",
           r"MAX30208": "Sensors.MAX30208", r"AK09916": "Sensors.AK09916", r"PAC1934": "Sensors.PAC1934", r"ICP.?101": "Sensors.ICP_101xx"}
def main():
    ap = argparse.ArgumentParser(); ap.add_argument("project"); ap.add_argument("--out"); a = ap.parse_args()
    pj = edaenv.find_project(a.project); nl = edaenv.load_netlist(pj["sch"]); comps = nl["components"]
    mcu = next((c for c in comps.values() if re.search(r"MCU_|STM32|nRF|ATSAM|RP2040|GD32|EFR32", c["lib_id"] + c["value"], re.I)), None)
    devices, buses = [], {}
    for n in nl["nets"]:
        m = re.search(r"(I2C\d+)_?(SCL|SDA)", n["name"], re.I)
        if not m and not re.search(r"(^|/)(SCL|SDA)\d*$", n["name"], re.I): continue
        bus = m.group(1).lower() if m else "i2c?"
        for nd in n["nodes"]:
            c = comps[nd["ref"]]
            if mcu and nd["ref"] == mcu["ref"] or not nd["ref"].startswith(("U", "IC")): continue
            buses.setdefault(nd["ref"], bus)
    for ref, bus in sorted(buses.items()):
        c = comps[ref]; model = next((v for k, v in BUILTIN.items() if re.search(k, c["value"], re.I)), None)
        devices.append({"ref": ref, "value": c["value"], "bus": bus, "address": "TODO from datasheet + strap pins",
                        "model": model or "GenericRegisterI2C", "registers": {} if not model else None})
    draft = {"mcu": mcu and {"ref": mcu["ref"], "value": mcu["value"]}, "uarts": [],
             "i2c_devices": [{"name": d["ref"].lower() + "_" + re.sub(r"\W", "", d["value"]).lower()[:10], "bus": d["bus"], "address": d["address"],
                              "registers": {}, "_part": d["value"], "_ref": d["ref"]} for d in devices if d["model"] == "GenericRegisterI2C"],
             "builtin_devices": [f"{d['ref'].lower()}: {d['model']} @ {d['bus']} <ADDRESS>" for d in devices if d["model"] != "GenericRegisterI2C"],
             "_instructions": "Fill each address (7-bit, from datasheet + strap pins in the schematic) and the identification/default "
                              "registers the firmware reads (e.g. CHIP_ID) from the datasheet, then run renode_sim.py with --config."}
    out = Path(a.out) if a.out else pj["dir"] / "eda_review" / "sim.json"; out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(draft, indent=2)); print(json.dumps(draft, indent=2))
if __name__ == "__main__":
    main()
