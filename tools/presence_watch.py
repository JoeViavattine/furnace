"""Live presence watch: see devices arrive and leave, and label them on the spot.

Runs in a Pi terminal (Linux). While open it scans the network every 30 s (the
same scan as netscan.py / presence.py), so a phone shows up within ~30 s of its
owner walking in. Each device gets a short number; type a command to label it in
the device registry right away (the presence service picks the label up at its
next scan, and old data gets the name too, since logs store MACs).

    cd ~/furnace/tools && ../.venv/bin/python presence_watch.py

Commands (type, then Enter):
    3 Bob               device #3 is Bob's: person=Bob, label "Bob's phone", type phone
                        (for a private address), household=no (a guest)
    3 Bob yes           ... and he lives here (household=yes)
    3 Bob computer      ... it's his laptop (any type: phone, computer, tablet, ...)
    3 = living room TV  label a thing (no person): label only
    list                show everyone/everything present now
    q                   quit (the presence service keeps running)

This only reads the network and edits the registry; it writes no logs.
"""
import select
import sys
import time
from datetime import datetime
from pathlib import Path

import netscan as ns

SCAN_S = 30
AWAY_MIN = 15
REGISTRY = Path("~/.furnace_devices.csv").expanduser()
KNOWN_TYPES = {"phone", "computer", "tablet", "watch", "tv", "streaming", "game", "speaker",
               "printer", "iot", "infrastructure", "unknown"}


def who(r):
    """How a device reads in the feed: 'Mary' / 'living room TV' / 'unknown phone?'."""
    if r.get("person"):
        return r["person"] + ("" if r.get("type") == "phone" else f" ({r.get('label') or r.get('type')})")
    if r.get("label"):
        return r["label"]
    return "unknown phone?" if r.get("private") == "yes" else "unknown device"


def line(num, mac, info, r):
    host = f"  host {info['host']}" if info.get("host") else ""
    return f"#{num:<3} {who(r):<26} {info['ip']:<15} {mac}{'  private' if r.get('private') == 'yes' else ''}{host}"


def apply_label(reg, mac, words):
    """'Bob' | 'Bob yes' | 'Bob computer no' | '= living room TV'. Returns a description or raises ValueError."""
    r = reg[mac]
    if words and words[0] == "=":
        label = " ".join(words[1:]).strip()
        if not label:
            raise ValueError("give a label after '='")
        r["label"] = label
        if r.get("type") in ("", "unknown"):
            r["type"] = "unknown"
        return f"label = {label}"
    if not words:
        raise ValueError("give a name, e.g. '3 Bob'")
    person, rest = words[0], [w.lower() for w in words[1:]]
    household = next((w for w in rest if w in ("yes", "no")), "no")
    typ = next((ns.TYPE_ALIASES.get(w, w) for w in rest if ns.TYPE_ALIASES.get(w, w) in KNOWN_TYPES), None)
    if typ is None:
        typ = "phone" if r.get("private") == "yes" else (r.get("type") or "unknown")
    r.update(person=person, household=household, type=typ,
             label=f"{person}'s {typ}" if typ not in ("unknown", "") else person)
    return f"{r['label']}, household={household}"


def save(reg):
    for attempt in range(3):
        try:
            ns.save_registry(REGISTRY, reg)
            return True
        except OSError:
            time.sleep(1)
    return False


def main():
    me = ns.local_ip()
    prefix = me.rsplit(".", 1)[0]
    interactive = sys.stdin.isatty()
    print(f"Presence watch: scanning {prefix}.1-254 every {SCAN_S} s. Registry: {REGISTRY}")
    print("Type '<#> <name>' to label a device (e.g. '3 Bob'), 'list', or 'q'.\n")

    nums, by_num = {}, {}          # mac <-> short number (stable for this session)
    last_seen, here = {}, {}       # mac -> time; mac -> latest {ip, host}
    first = True
    next_scan = 0.0
    while True:
        now = time.time()
        if now >= next_scan:
            reg = ns.load_registry(REGISTRY)
            devices = ns.scan(prefix, me)
            now = time.time()
            ns.update_registry(reg, devices, now)       # adds new devices; keeps your labels
            save(reg)
            stamp = datetime.fromtimestamp(now).strftime("%H:%M:%S")
            seen = {}
            for ip, d in devices.items():
                seen[d["mac"]] = {"ip": ip, "host": d["host"]}
            for mac in seen:
                if mac not in nums:
                    nums[mac] = len(nums) + 1
                    by_num[nums[mac]] = mac
            if first:
                print(f"{stamp}  Present now ({len(seen)}):")
                for mac in sorted(seen, key=lambda m: nums[m]):
                    print("   " + line(nums[mac], mac, seen[mac], reg[mac]))
                print()
                first = False
            else:
                for mac in sorted(set(seen) - set(here), key=lambda m: nums[m]):
                    r = reg[mac]
                    tag = "" if (r.get("person") or r.get("label")) else "   <- label it?"
                    print(f"{stamp}  ARRIVED  " + line(nums[mac], mac, seen[mac], r) + tag)
            for mac in seen:
                last_seen[mac] = now
            here.update(seen)
            for mac in [m for m in here if m not in seen and now - last_seen[m] >= AWAY_MIN * 60]:
                left_at = datetime.fromtimestamp(last_seen[mac]).strftime("%H:%M")
                print(f"{stamp}  LEFT     #{nums[mac]:<3} {who(reg.get(mac, {}))}  (last seen {left_at})")
                del here[mac]
            next_scan = now + SCAN_S

        # wait for the next scan, but react to typed commands right away
        if not interactive:
            time.sleep(max(0.0, next_scan - time.time()))
            continue
        ready, _, _ = select.select([sys.stdin], [], [], max(0.0, next_scan - time.time()))
        if not ready:
            continue
        cmd = sys.stdin.readline().strip()
        if not cmd:
            continue
        if cmd.lower() in ("q", "quit", "exit"):
            break
        reg = ns.load_registry(REGISTRY)
        if cmd.lower() == "list":
            print(f"Present now ({len(here)}):")
            for mac in sorted(here, key=lambda m: nums[m]):
                print("   " + line(nums[mac], mac, here[mac], reg.get(mac, {})))
            continue
        parts = cmd.split()
        if not parts[0].lstrip("#").isdigit() or int(parts[0].lstrip("#")) not in by_num:
            print("  ? Use '<#> <name> [yes|no] [type]', '<#> = <label>', 'list' or 'q'")
            continue
        mac = by_num[int(parts[0].lstrip("#"))]
        if mac not in reg:
            print("  ? That device isn't in the registry yet; wait for the next scan")
            continue
        try:
            desc = apply_label(reg, mac, parts[1:])
        except ValueError as e:
            print(f"  ? {e}")
            continue
        print(f"  Saved #{nums[mac]} ({mac}): {desc}" if save(reg) else "  ! Couldn't save the registry; try again")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\nStopped.")
