"""Presence logger: who/what is on the home network, every few minutes (Pi service).

Uses the same scan as netscan.py (ping sweep + ARP table, no root needed) and
the same device registry (devices.csv format). Writes, on the Pi only:

  ../data/presence.jsonl         one line per scan:
      t, present (MACs seen within AWAY_MIN), answered (this scan), counts by
      type, household_people, guests_known, likely_guests, unidentified,
      names (from the registry at the time)
  ../data/presence_events.jsonl  comings and goings, one line per change:
      {"t", "event": "arrive"|"leave", "mac", "label", "category"}
      "leave" is logged only after a device has been missing for AWAY_MIN
      (phones nap and skip scans); its time is the last time it was seen.

MAC addresses are logged, not just names, so labels you add to the registry
later apply to old data too. Nothing here is shown on the dashboard. The data/
folder and the registry are never pushed to GitHub.

    python presence.py --registry ~/.furnace_devices.csv            # what the service runs
    python presence.py --registry ~/.furnace_devices.csv --once     # one scan, then exit (testing)
"""
import argparse
import json
import sys
import time
from datetime import datetime
from pathlib import Path

import netscan as ns

HERE = Path(__file__).resolve().parent
DATA = HERE.parent / "data"
SCAN_LOG = DATA / "presence.jsonl"
EVENT_LOG = DATA / "presence_events.jsonl"
INTERVAL_MIN = 5          # scan every 5 minutes
AWAY_MIN = 15             # missing this long = left
REGISTRY_SAVE_MIN = 60    # write the registry's automatic columns at most hourly (new devices: at once)
AUTO_FIELDS = ["private", "first_seen", "last_seen", "last_ip", "hostname", "times_seen"]


def append(path, row):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a") as f:
        f.write(json.dumps(row) + "\n")


def summarize(macs, reg):
    present = [reg[m] for m in macs if m in reg]
    by_type = {}
    for r in present:
        t = r["type"] or "unknown"
        by_type[t] = by_type.get(t, 0) + 1
    cats = {}
    for r in present:
        cats.setdefault(ns.category(r), []).append(r)

    def people(rows):
        rows = [r for r in rows if r["type"] in ns.PEOPLE_TYPES]
        named = sorted({r["person"] for r in rows if r["person"]})
        return len(named) + sum(1 for r in rows if not r["person"]), named

    n_hh, hh_names = people(cats.get("household", []))
    n_gk, g_names = people(cats.get("guest-known", []))
    n_likely = len(cats.get("likely-guest", []))
    return {"n_devices": len(present), "by_type": by_type,
            "household_people": n_hh, "guests_known": n_gk, "likely_guests": n_likely,
            "guests_total": n_gk + n_likely, "unidentified": len(cats.get("unknown-device", [])),
            "names": {"household": hh_names, "guests": g_names}}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--registry", default=str(ns.REGISTRY_DEFAULT), help="device registry CSV")
    ap.add_argument("--subnet", help="first three numbers of the network, e.g. 10.0.0")
    ap.add_argument("--once", action="store_true", help="one scan, print the summary, exit")
    args = ap.parse_args()

    reg_path = Path(args.registry).expanduser()
    me = ns.local_ip()
    prefix = args.subnet or me.rsplit(".", 1)[0]
    print(f"Presence logger: scanning {prefix}.1-254 every {INTERVAL_MIN} min from {me}; "
          f"registry {reg_path}", flush=True)
    if not args.once:
        append(EVENT_LOG, {"t": round(time.time(), 1), "event": "service_start"})

    last_seen = {}            # mac -> time last answered
    here = set()              # macs currently considered present
    started = False           # first scan of a session: record who's here, but don't log fake "arrivals"
    last_reg_save = 0.0
    pending = {}              # mac -> automatic columns not yet written (sightings between saves)
    while True:
        t0 = time.time()
        reg = ns.load_registry(reg_path)          # fresh read: picks up your edits
        for mac, auto in pending.items():         # re-apply sightings since the last save
            row = reg.setdefault(mac, {**{k: "" for k in ns.REG_FIELDS}, "mac": mac, "type": "unknown"})
            row.update(auto)                      # automatic columns only; your columns untouched
        devices = ns.scan(prefix, me)
        now = time.time()
        new = ns.update_registry(reg, devices, now)
        for d in devices.values():
            pending[d["mac"]] = {k: reg[d["mac"]][k] for k in AUTO_FIELDS}
        if new or now - last_reg_save > REGISTRY_SAVE_MIN * 60:
            try:
                ns.save_registry(reg_path, reg)
                last_reg_save = now
                pending = {}
            except OSError as e:
                print(f"Couldn't save the registry ({e}); will retry", flush=True)

        seen = {d["mac"] for d in devices.values()}
        for mac in seen:
            last_seen[mac] = now
        # comings: newly seen since the last scan
        if started:
            for mac in seen - here:
                r = reg[mac]
                append(EVENT_LOG, {"t": round(now, 1), "event": "arrive", "mac": mac,
                                   "label": r["label"], "category": ns.category(r)})
        elif not args.once:
            append(EVENT_LOG, {"t": round(now, 1), "event": "present_at_start", "macs": sorted(seen)})
        started = True
        here |= seen
        # goings: missing for AWAY_MIN; timestamp = last time seen
        for mac in list(here - seen):
            if now - last_seen.get(mac, now) >= AWAY_MIN * 60:
                r = reg.get(mac, {})
                append(EVENT_LOG, {"t": round(last_seen[mac], 1), "event": "leave", "mac": mac,
                                   "label": r.get("label", ""), "category": ns.category(r) if r else ""})
                here.discard(mac)

        # counts use "here" (seen within AWAY_MIN), so a phone napping through one scan isn't a departure
        summary = summarize(here, reg)
        row = {"t": round(now, 1), **summary, "answered": len(seen), "present": sorted(here),
               "answered_macs": sorted(seen), "new": new}
        if not args.once:
            append(SCAN_LOG, row)
        print(f"{datetime.fromtimestamp(now):%H:%M}  devices {summary['n_devices']}  "
              f"household {summary['household_people']}  guests ~{summary['guests_total']} "
              f"(known {summary['guests_known']}, likely {summary['likely_guests']})  "
              f"unidentified {summary['unidentified']}" + (f"  new {len(new)}" if new else ""), flush=True)
        if args.once:
            break
        time.sleep(max(5.0, INTERVAL_MIN * 60 - (time.time() - t0)))


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\nStopped.")
        sys.exit(0)
