"""Arrivals and departures from the presence service's log, with names, numbers and groups.

Reads ../data/presence_events.jsonl (written by presence.py, which runs all the
time) and the device registry, and prints one block per group of arrivals
(devices that showed up within GROUP_MIN of each other usually came in together),
then the departures. Each device gets a number you can use to label it.

    python presence_log.py                      # last 12 hours
    python presence_log.py --since 16:00        # since 4 pm today
    python presence_log.py --since "2026-12-25 16:00" --until "2026-12-25 23:00"
    python presence_log.py --hours 24 --all     # include household devices and things

Label from the list (same --since/--hours, so the numbers match):
    python presence_log.py --since 16:00 --label 5 Megan          # a guest's phone
    python presence_log.py --since 16:00 --label 5 Megan yes      # household
    python presence_log.py --since 16:00 --label 5 = guest laptop # a thing, label only
"""
import argparse
import json
import sys
from datetime import datetime, timedelta
from pathlib import Path

import netscan as ns
from presence_watch import apply_label

HERE = Path(__file__).resolve().parent
EVENTS = HERE.parent / "data" / "presence_events.jsonl"
REGISTRY = Path("~/.furnace_devices.csv").expanduser()
GROUP_MIN = 6            # arrivals this close together = one group (the service scans every 5 min)


def parse_time(s):
    """'16:00' = today at 16:00; otherwise a full date/time."""
    try:
        t = datetime.strptime(s, "%H:%M")
        now = datetime.now()
        return now.replace(hour=t.hour, minute=t.minute, second=0, microsecond=0).timestamp()
    except ValueError:
        return datetime.fromisoformat(s).timestamp()


def name_of(r):
    if r.get("person"):
        return r["person"] + ("" if r.get("type") == "phone" else f" ({r.get('label') or r.get('type')})")
    if r.get("label"):
        return r["label"]
    return "unknown phone?" if r.get("private") == "yes" else "unknown device"


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--hours", type=float, default=12, help="how far back (default 12)")
    ap.add_argument("--since", help="start: '16:00' (today) or '2026-12-25 16:00'")
    ap.add_argument("--until", help="end (default now)")
    ap.add_argument("--all", action="store_true", help="include household devices and infrastructure")
    ap.add_argument("--label", nargs="+", metavar="ARG", help="label device #: '5 Megan [yes|no] [type]' or '5 = text'")
    ap.add_argument("--registry", default=str(REGISTRY))
    args = ap.parse_args()

    t1 = parse_time(args.until) if args.until else datetime.now().timestamp()
    t0 = parse_time(args.since) if args.since else t1 - args.hours * 3600
    reg_path = Path(args.registry).expanduser()
    reg = ns.load_registry(reg_path)

    rows = []
    if EVENTS.exists():
        for line in EVENTS.read_text().splitlines():
            try:
                e = json.loads(line)
            except json.JSONDecodeError:
                continue
            if e.get("event") in ("arrive", "leave") and t0 <= e["t"] <= t1:
                rows.append(e)
    rows.sort(key=lambda e: e["t"])

    def shown(mac):
        r = reg.get(mac, {})
        if args.all:
            return True
        return ns.category(r) not in ("household", "infrastructure") if r else True

    rows = [e for e in rows if shown(e["mac"])]
    # stable numbering: order of first appearance in this window
    nums = {}
    for e in rows:
        nums.setdefault(e["mac"], len(nums) + 1)
    by_num = {n: m for m, n in nums.items()}

    if args.label:
        n = args.label[0].lstrip("#")
        if not n.isdigit() or int(n) not in by_num:
            sys.exit(f"No device #{args.label[0]} in this window (run without --label to see the numbers)")
        mac = by_num[int(n)]
        if mac not in reg:
            sys.exit(f"{mac} isn't in the registry yet")
        try:
            desc = apply_label(reg, mac, args.label[1:])
        except ValueError as e:
            sys.exit(str(e))
        ns.save_registry(reg_path, reg)
        print(f"Saved #{n} ({mac}): {desc}")
        return

    f = lambda t: datetime.fromtimestamp(t).strftime("%H:%M")
    print(f"Presence log {datetime.fromtimestamp(t0):%a %b %d %H:%M} - {datetime.fromtimestamp(t1):%H:%M}"
          + ("" if args.all else "   (guests and unidentified devices; --all for everything)"))
    if not rows:
        print("  No arrivals or departures in this window.")
        return

    def dev(mac):
        r = reg.get(mac, {})
        host = f"  host {r['hostname']}" if r.get("hostname") else ""
        return (f"#{nums[mac]:<3} {name_of(r):<24} {mac}{'  private' if r.get('private') == 'yes' else ''}"
                f"  ip {r.get('last_ip', '?')}{host}")

    arrivals = [e for e in rows if e["event"] == "arrive"]
    leaves = [e for e in rows if e["event"] == "leave"]
    print("\nARRIVALS (grouped when within %d min of each other)" % GROUP_MIN)
    group, g_no = [], 0
    for i, e in enumerate(arrivals + [None]):
        if e is not None and (not group or e["t"] - group[-1]["t"] <= GROUP_MIN * 60):
            group.append(e)
            continue
        if group:
            g_no += 1
            span = f(group[0]["t"]) + ("" if f(group[0]["t"]) == f(group[-1]["t"]) else "-" + f(group[-1]["t"]))
            print(f"  Group {g_no}  {span}  ({len(group)} device{'s' if len(group) > 1 else ''})")
            for x in group:
                print(f"      {f(x['t'])}  {dev(x['mac'])}")
        group = [e] if e is not None else []
    print("\nDEPARTURES (time = last seen)")
    for e in leaves:
        print(f"      {f(e['t'])}  {dev(e['mac'])}")
    print("\nLabel one:  python presence_log.py " + (f"--since {f(t0)} " if args.since else f"--hours {args.hours:g} ")
          + "--label <#> <name> [yes|no] [type]")


if __name__ == "__main__":
    main()
