"""Who's on the home network? A trial scanner (Windows laptop or Raspberry Pi).

Pings every address on the local /24 network so devices announce themselves,
then reads the computer's ARP table (address -> hardware MAC). Devices that
ignore ping still show up if they're awake, because ARP answers come first.

    python netscan.py                     # one scan, print a table
    python netscan.py --watch 60          # rescan every 60 s; Ctrl+C to stop
    python netscan.py --watch 60 --log scan_log.csv   # also append every sighting to a CSV
    python netscan.py --subnet 10.0.0     # if auto-detect picks the wrong network
    python netscan.py --registry ~/.furnace_devices.csv   # registry somewhere else (e.g. on the Pi)

DEVICE REGISTRY (devices.csv next to this script, git-ignored):
Every device ever seen gets a row, added automatically. Open it in Excel or VS
Code and fill in the columns you care about; the scanner keeps your entries and
only updates the automatic columns (first/last seen, last IP, hostname, times seen).
    label      e.g. "Joe's phone", "living room TV"
    person     who it belongs to (blank for shared things). Phones with the same
               person count as ONE person (e.g. someone's personal + work phone)
    type       phone, computer, tablet, watch, tv, streaming, game, speaker, printer,
               iot, infrastructure, unknown   (only "phone" counts as a person)
    household  yes = ours; no = a known guest's device; blank = not decided
Close the file in Excel before the next scan, or the scanner can't save new devices
(it says so and retries next scan).

Report: who/what is present by type, household people present, and LIKELY GUESTS =
known guest devices + unknown devices with a private (randomized) address, which
are almost always phones.
"private" = randomized Wi-Fi address (phones use one by default, fixed per network).
No extra packages needed (standard Python only).
"""
import argparse
import csv
import ipaddress
import json
import platform
import re
import socket
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
REGISTRY_DEFAULT = HERE / "devices.csv"
OLD_KNOWN_FILE = HERE / "devices_known.json"     # simple {"mac": "name"} file, imported once if present
REG_FIELDS = ["mac", "label", "person", "type", "household",            # you fill these in
              "private", "first_seen", "last_seen", "last_ip", "hostname", "times_seen"]   # automatic
USER_FIELDS = ["label", "person", "type", "household"]
PEOPLE_TYPES = {"phone"}                          # device types that stand for a person
THING_TYPES = {"tv", "printer", "infrastructure", "iot", "game", "speaker", "streaming"}   # never people
TYPE_ALIASES = {"iphone": "phone", "android": "phone", "cell": "phone", "mobile": "phone",
                "laptop": "computer", "desktop": "computer", "pc": "computer", "chromebook": "computer",
                "ipad": "tablet", "xbox": "game", "console": "game", "router": "infrastructure",
                "gateway": "infrastructure", "pi": "infrastructure", "smart tv": "tv"}
WINDOWS = platform.system() == "Windows"
MAC_RE = re.compile(r"([0-9a-fA-F]{2}[:-]){5}[0-9a-fA-F]{2}")


def local_ip():
    """This computer's address on the home network (no traffic is actually sent)."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.255.255.255", 1))
        return s.getsockname()[0]
    finally:
        s.close()


def ping(ip):
    cmd = ["ping", "-n", "1", "-w", "400", ip] if WINDOWS else ["ping", "-c", "1", "-W", "1", ip]
    try:
        subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=3,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except subprocess.TimeoutExpired:
        pass


def norm_mac(mac):
    return mac.lower().replace("-", ":")


def is_unicast(mac):
    first = int(mac[:2], 16)
    return not (first & 1) and mac != "ff:ff:ff:ff:ff:ff"


def is_private(mac):
    """Locally administered bit set = randomized/private address (phones, some laptops)."""
    return bool(int(mac[:2], 16) & 2)


def parse_arp_windows(text, prefix):
    """`arp -a` lines:  10.0.0.12            a4-83-e7-12-34-56     dynamic"""
    out = {}
    for line in text.splitlines():
        parts = line.split()
        if len(parts) >= 2 and parts[0].startswith(prefix) and MAC_RE.fullmatch(parts[1]):
            mac = norm_mac(parts[1])
            if is_unicast(mac):
                out[parts[0]] = mac
    return out


def parse_ip_neigh(text, prefix):
    """`ip neigh` lines:  10.0.0.12 dev wlan0 lladdr a4:83:e7:12:34:56 REACHABLE"""
    out = {}
    for line in text.splitlines():
        parts = line.split()
        if parts and parts[0].startswith(prefix) and "lladdr" in parts:
            mac = norm_mac(parts[parts.index("lladdr") + 1])
            state = parts[-1]
            if is_unicast(mac) and state not in ("FAILED", "INCOMPLETE"):
                out[parts[0]] = mac
    return out


def read_arp(prefix):
    if WINDOWS:
        text = subprocess.run(["arp", "-a"], capture_output=True, text=True).stdout
        return parse_arp_windows(text, prefix)
    text = subprocess.run(["ip", "neigh"], capture_output=True, text=True).stdout
    return parse_ip_neigh(text, prefix)


def hostname(ip):
    try:
        name = socket.gethostbyaddr(ip)[0]
        return "" if name == ip else name
    except OSError:
        return ""


def scan(prefix, me):
    with ThreadPoolExecutor(max_workers=64) as pool:
        list(pool.map(ping, [f"{prefix}.{i}" for i in range(1, 255) if f"{prefix}.{i}" != me]))
    found = read_arp(prefix)
    with ThreadPoolExecutor(max_workers=32) as pool:
        names = dict(zip(found, pool.map(hostname, found)))
    return {ip: {"mac": mac, "host": names.get(ip, "")} for ip, mac in found.items()}


# ---------- registry (devices.csv) ----------
def load_registry(path):
    reg = {}
    if path.exists():
        with open(path, newline="", encoding="utf-8-sig") as f:      # utf-8-sig: Excel's BOM
            for row in csv.DictReader(f):
                mac = norm_mac((row.get("mac") or "").strip())
                if MAC_RE.fullmatch(mac):
                    reg[mac] = {k: (row.get(k) or "").strip() for k in REG_FIELDS}
                    reg[mac]["mac"] = mac
                    # forgiving spelling: "Phone", "iPhone", "YES", "Y" all work
                    t = reg[mac]["type"].lower()
                    reg[mac]["type"] = TYPE_ALIASES.get(t, t)
                    hh = reg[mac]["household"].lower()
                    reg[mac]["household"] = {"y": "yes", "true": "yes", "n": "no", "false": "no"}.get(hh, hh)
    elif OLD_KNOWN_FILE.exists():                                     # one-time import of simple labels
        try:
            for mac, label in json.loads(OLD_KNOWN_FILE.read_text()).items():
                reg[norm_mac(mac)] = {**{k: "" for k in REG_FIELDS}, "mac": norm_mac(mac), "label": label}
        except (ValueError, json.JSONDecodeError):
            pass
    return reg


def save_registry(path, reg):
    tmp = path.with_suffix(".tmp")
    with open(tmp, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=REG_FIELDS)
        w.writeheader()
        for mac in sorted(reg, key=lambda m: (reg[m]["household"] != "yes", reg[m]["type"], reg[m]["label"], m)):
            w.writerow(reg[mac])
    tmp.replace(path)


def update_registry(reg, devices, now):
    """Add new devices and refresh the automatic columns. Returns the list of new MACs."""
    stamp = datetime.fromtimestamp(now).isoformat(sep=" ", timespec="minutes")
    new = []
    for ip, d in devices.items():
        r = reg.get(d["mac"])
        if r is None:
            r = reg[d["mac"]] = {**{k: "" for k in REG_FIELDS}, "mac": d["mac"], "type": "unknown",
                                 "first_seen": stamp, "times_seen": "0"}
            new.append(d["mac"])
        r["private"] = "yes" if is_private(d["mac"]) else ""
        r["last_seen"] = stamp
        r["last_ip"] = ip
        if d["host"]:
            r["hostname"] = d["host"]
        r["times_seen"] = str(int(r.get("times_seen") or 0) + 1)
    return new


def category(r):
    """household / guest-known / likely-guest / infrastructure / unknown-device"""
    t = (r.get("type") or "unknown").lower()
    hh = (r.get("household") or "").lower()
    if t in THING_TYPES:
        return "infrastructure"
    if hh == "yes":
        return "household"
    if hh == "no":
        return "guest-known"
    if t in ("unknown", "") and r.get("private") == "yes":
        return "likely-guest"
    return "unknown-device"


def print_report(devices, reg, history, me, new):
    now = time.time()
    rows = sorted(devices.items(), key=lambda kv: ipaddress.ip_address(kv[0]))
    print(f"\n{datetime.now():%Y-%m-%d %H:%M:%S}   {len(rows)} devices answered "
          f"(+ this computer, {me})")
    print(f"{'IP':<15} {'MAC':<17} {'priv':<4} {'type':<14} {'label':<22} {'person':<10} {'hostname':<24}")
    for ip, d in rows:
        r = reg[d["mac"]]
        flag = "  <- NEW" if d["mac"] in new else ""
        print(f"{ip:<15} {d['mac']:<17} {r['private']:<4} {r['type'][:14]:<14} {r['label'][:22]:<22} "
              f"{r['person'][:10]:<10} {d['host'][:24]:<24}{flag}")
    gone = [(m, h) for m, h in history.items() if m not in {d['mac'] for d in devices.values()}]
    if gone:
        print("Not answering this scan (seen earlier this session):")
        for m, h in sorted(gone, key=lambda x: -x[1]["last"]):
            r = reg.get(m, {})
            print(f"  {h['ip']:<15} {m:<17} {r.get('label', ''):<22} last seen {int((now - h['last']) / 60)} min ago")

    present = [reg[d["mac"]] for d in devices.values()]
    by_type = {}
    for r in present:
        by_type[r["type"] or "unknown"] = by_type.get(r["type"] or "unknown", 0) + 1
    cats = {}
    for r in present:
        cats.setdefault(category(r), []).append(r)
    def people(rows):
        """Count people, not phones: phones with the same 'person' count once (e.g. a work phone)."""
        named = {r["person"] for r in rows if r["person"]}
        return len(named) + sum(1 for r in rows if not r["person"]), sorted(named)
    hh_rows = [r for r in cats.get("household", []) if r["type"] in PEOPLE_TYPES]
    g_rows = [r for r in cats.get("guest-known", []) if r["type"] in PEOPLE_TYPES]
    n_hh, hh_people = people(hh_rows)
    n_gk, guest_names = people(g_rows)
    likely = cats.get("likely-guest", [])

    print("\nBy type:   " + "   ".join(f"{t}: {n}" for t, n in sorted(by_type.items())))
    print(f"Household people present (by phone): {n_hh}" + (f"  ({', '.join(hh_people)})" if hh_people else ""))
    print(f"Likely guests: {n_gk + len(likely)}"
          + (f"  = {n_gk} known ({', '.join(guest_names)})" if n_gk else "")
          + (f"{' +' if n_gk else '  ='} {len(likely)} unknown private-address device(s)" if likely else ""))
    if cats.get("unknown-device"):
        print(f"Unidentified fixed-address devices: {len(cats['unknown-device'])} (label them in the registry)")
    if new:
        print(f"New this scan: {len(new)} added to the registry as type 'unknown'")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--watch", type=int, metavar="SECONDS", help="rescan every N seconds")
    ap.add_argument("--log", help="append each sighting to this CSV file")
    ap.add_argument("--subnet", help="first three numbers of the network, e.g. 10.0.0")
    ap.add_argument("--registry", help="device registry CSV (default: devices.csv next to this script)")
    args = ap.parse_args()

    me = local_ip()
    prefix = args.subnet or me.rsplit(".", 1)[0]
    print(f"This computer: {me}   scanning {prefix}.1-254 ...")
    reg_path = Path(args.registry).expanduser() if args.registry else REGISTRY_DEFAULT
    print(f"Device registry: {reg_path}")
    history = {}
    pending = None                                # registry changes not yet saved (file open in Excel)
    while True:
        reg = load_registry(reg_path)             # re-read each scan, so your edits are picked up
        if pending:                               # merge automatic columns we couldn't save last time
            for mac, r in pending.items():
                base = reg.setdefault(mac, r)
                for k in REG_FIELDS:
                    if k not in USER_FIELDS or not base.get(k):
                        base[k] = r[k]
        devices = scan(prefix, me)
        now = time.time()
        for ip, d in devices.items():
            h = history.setdefault(d["mac"], {"first": now})
            h.update(last=now, ip=ip)
        new = update_registry(reg, devices, now)
        try:
            save_registry(reg_path, reg)
            pending = None
        except PermissionError:
            pending = reg
            print(f"\n(!) Couldn't save {reg_path.name}: is it open in Excel? Will retry next scan.")
        print_report(devices, reg, history, me, new)
        if args.log:
            first = not Path(args.log).exists()
            with open(args.log, "a", newline="") as f:
                w = csv.writer(f)
                if first:
                    w.writerow(["time", "ip", "mac", "private", "type", "label", "person", "category", "hostname"])
                for ip, d in devices.items():
                    r = reg[d["mac"]]
                    w.writerow([datetime.fromtimestamp(now).isoformat(timespec="seconds"), ip, d["mac"],
                                r["private"], r["type"], r["label"], r["person"], category(r), d["host"]])
        if not args.watch:
            break
        time.sleep(args.watch)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\nStopped.")
        sys.exit(0)
