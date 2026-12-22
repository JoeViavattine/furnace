"""Log the air station (KB2040 + SHT45, later SCD-41 / PMSA003I) to disk.

The KB2040 prints one JSON line every ~2 s (see air-node/code.py). This script
stamps each line with the Pi's clock and appends it to ../data/air.jsonl,
which dashboard_lite.py reads. Runs alongside logger.py (separate USB port).
    python airlogger.py              # auto-detects the KB2040
    python airlogger.py --port /dev/ttyACM1
Ctrl+C to stop. If the board is unplugged it waits and reconnects.
Also runs as a systemd service (systemd/furnace-air.service); there, with no
terminal attached, it logs one status line a minute instead of a live line.
"""
import argparse
import json
import sys
import time
from pathlib import Path

import serial
from serial.tools import list_ports

try:
    HERE = Path(__file__).resolve().parent
except NameError:
    HERE = Path.cwd()
OUT = HERE.parent / "data" / "air.jsonl"
LIVE_LINE = sys.stdout.isatty()          # terminal: live line; service: once a minute
STATUS_EVERY_S = 60


def find_port():
    for p in list_ports.comports():
        if "KB2040" in (p.product or "") or "KB2040" in (p.description or ""):
            return p.device
    return None


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--port", help="serial port (default: auto-detect the KB2040)")
    args = ap.parse_args()
    OUT.parent.mkdir(parents=True, exist_ok=True)
    print(f"Writing to {OUT}   Ctrl+C to stop")

    while True:
        port = args.port or find_port()
        if not port:
            print("KB2040 not found - is it plugged in? retrying in 5 s", flush=True)
            time.sleep(5)
            continue
        try:
            with serial.Serial(port, 115200, timeout=5) as ser, open(OUT, "a") as f:
                print(f"Connected on {port}", flush=True)
                last_status = 0.0
                while True:
                    line = ser.readline().decode("utf-8", errors="ignore").strip()
                    if not line.startswith("{"):
                        continue                       # skip CircuitPython's own messages
                    try:
                        row = json.loads(line)
                    except json.JSONDecodeError:
                        continue                       # half a line after a reset
                    if "hello" in row:
                        print("Sensors found:", row.get("sensors"), flush=True)
                        continue
                    row.pop("ms", None)
                    row = {"t": round(time.time(), 2), **row}
                    f.write(json.dumps(row) + "\n")
                    f.flush()
                    show = "  ".join(f"{k}={v}" for k, v in row.items() if k != "t")
                    if LIVE_LINE:
                        print(f"\r{time.strftime('%H:%M:%S')}  {show}      ", end="", flush=True)
                    elif time.time() - last_status >= STATUS_EVERY_S:
                        print(show, flush=True)
                        last_status = time.time()
        except serial.SerialException as e:
            print(f"\nLost the board ({e}); retrying in 5 s", flush=True)
            time.sleep(5)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\nStopped.")
        sys.exit(0)
