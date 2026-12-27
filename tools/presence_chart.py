"""Who was on the network when: one row per device, bars for the times it was connected.

Midnight to midnight for one day (default: yesterday). Built from the presence
service's per-scan log (../data/presence.jsonl) and the device registry for names.
A device counts as connected from each scan that saw it; short gaps (a phone
napping through a scan or two, up to GAP_MIN) are bridged so a visit is one bar.

Rows are grouped and colored: household (people's devices), guests (known guests'
devices and unknown phones), unidentified (unknown fixed-address gadgets), and
infrastructure (computers, TV, game console, printer, gateway, Pi, ...); within a
group, by first appearance. Row names use the registry label ("Joe's watch"),
else person + type, else "unknown phone ...ab:cd".

    python presence_chart.py                    # yesterday
    python presence_chart.py --date 2026-12-25
    python presence_chart.py --today            # today so far
    python presence_chart.py --no-infra         # leave out TV, Pi, gateway, ...

Output: ../data/presence_<date>.html (interactive: hover a bar for times; drag to zoom).
Private: it shows names, so view it on your laptop; data/ is never pushed to GitHub.
"""
import argparse
import json
import sys
from datetime import datetime, timedelta
from pathlib import Path

try:
    import plotly.graph_objects as go
except ImportError:
    sys.exit("plotly isn't installed. In the venv:  pip install plotly")

import netscan as ns

HERE = Path(__file__).resolve().parent
SCANS = HERE.parent / "data" / "presence.jsonl"
SCAN_MIN = 5            # the service's scan interval: a sighting covers the next 5 min
GAP_MIN = 15            # gaps up to this long are bridged (phones skip scans)

# Reference palette slots 1-3 (validated as a set) + neutral grays for the background groups
GROUPS = [  # (group, legend name, color)
    ("household", "Household", "#257de0"),
    ("guests", "Guests", "#f47230"),
    ("unidentified", "Unidentified", "#7a7a7a"),
    ("infrastructure", "Infrastructure", "#c2c2c2"),
]
INFRA_TYPES = ns.THING_TYPES | {"computer"}       # for this chart, computers are infrastructure


def chart_group(r):
    t = (r.get("type") or "unknown").lower()
    if t in INFRA_TYPES:
        return "infrastructure"
    cat = ns.category(r)
    if cat == "household":
        return "household"
    if cat in ("guest-known", "likely-guest"):
        return "guests"
    return "unidentified"
INK, MUTED, GRID = "#191919", "#666666", "#e8e8e8"


def device_name(mac, r):
    if r.get("label"):
        return r["label"]
    if r.get("person"):
        typ = r.get("type") or ""
        return f"{r['person']}'s {typ}" if typ and typ != "unknown" else r["person"]
    short = mac[-8:]
    return f"unknown phone …{short}" if r.get("private") == "yes" else f"unknown device …{short}"


def intervals(times):
    """Sorted sighting times -> merged [start, end] visits."""
    out = []
    for t in times:
        if out and t - out[-1][1] <= GAP_MIN * 60:
            out[-1][1] = t
        else:
            out.append([t, t])
    return [(a, b + SCAN_MIN * 60) for a, b in out]


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--date", help="day to show, YYYY-MM-DD (default: yesterday)")
    ap.add_argument("--today", action="store_true", help="today so far")
    ap.add_argument("--no-infra", action="store_true", help="hide infrastructure (TV, Pi, gateway, ...)")
    ap.add_argument("--registry", default="~/.furnace_devices.csv")
    ap.add_argument("--data", default=str(HERE.parent / "data"))
    ap.add_argument("--out", help="output .html")
    ap.add_argument("--offline", action="store_true", help="embed plotly.js (works without internet)")
    args = ap.parse_args()

    if args.today:
        day = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
    elif args.date:
        day = datetime.fromisoformat(args.date)
    else:
        day = (datetime.now() - timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    t0 = day.timestamp()
    t1 = (day + timedelta(days=1)).timestamp()
    t_end = min(t1, datetime.now().timestamp())

    scans = Path(args.data) / "presence.jsonl"
    seen = {}                                     # mac -> [times]
    if scans.exists():
        for line in scans.read_text().splitlines():
            try:
                r = json.loads(line)
            except json.JSONDecodeError:
                continue
            if not (t0 - GAP_MIN * 60 <= r.get("t", 0) < t1):
                continue
            for mac in r.get("answered_macs", r.get("present", [])):
                seen.setdefault(mac, []).append(r["t"])
    if not seen:
        sys.exit(f"No presence data for {day:%Y-%m-%d} in {scans}")

    reg = ns.load_registry(Path(args.registry).expanduser())
    rows = []                                     # (group index, first start, name, mac, visits, category)
    for mac, times in seen.items():
        r = reg.get(mac, {"mac": mac, "private": "yes" if ns.is_private(mac) else ""})
        cat = chart_group(r)
        if args.no_infra and cat == "infrastructure":
            continue
        visits = [(max(a, t0), min(b, t_end)) for a, b in intervals(sorted(times)) if b > t0 and a < t1]
        if not visits:
            continue
        g = next(i for i, (c, _, _) in enumerate(GROUPS) if c == cat)
        rows.append((g, visits[0][0], device_name(mac, r), mac, visits, cat))
    rows.sort(key=lambda x: (x[0], x[1]))

    fig = go.Figure()
    labels = [f"{name}" for _, _, name, _, _, _ in rows]
    shown = set()
    for g_idx, (cat, legend, color) in enumerate(GROUPS):
        ys, bases, widths, hovers = [], [], [], []
        for (g, _, name, mac, visits, _) in rows:
            if g != g_idx:
                continue
            for a, b in visits:
                ys.append(name)
                bases.append(datetime.fromtimestamp(a))
                widths.append((b - a) * 1000)                     # ms on a date axis
                hovers.append(f"<b>{name}</b><br>{mac}<br>{datetime.fromtimestamp(a):%H:%M} – "
                              f"{datetime.fromtimestamp(b):%H:%M}  ({(b - a) / 3600:.1f} h)")
        if not ys:
            continue
        fig.add_trace(go.Bar(y=ys, base=bases, x=widths, orientation="h", name=legend,
                             marker=dict(color=color, line=dict(color="#ffffff", width=1)),
                             hovertext=hovers, hoverinfo="text", width=0.7))
        shown.add(cat)

    n = len(rows)
    title_day = f"{day:%A %b %d, %Y}" + (" (so far)" if t_end < t1 else "")
    fig.update_layout(
        title=dict(text=f"Devices on the home network: {title_day}", x=0.01, font=dict(size=16, color=INK)),
        template="plotly_white", barmode="overlay", bargap=0.3,
        height=max(380, 140 + 26 * n), margin=dict(l=10, r=30, t=80, b=50),
        legend=dict(orientation="h", y=1.02, yanchor="bottom", x=0.01, font=dict(size=11)),
        font=dict(family="system-ui, sans-serif", color=INK), hoverlabel=dict(bgcolor="#ffffff"))
    fig.update_yaxes(categoryorder="array", categoryarray=list(reversed(labels)), automargin=True,
                     tickfont=dict(size=11, color=INK), gridcolor=GRID)
    fig.update_xaxes(type="date", range=[datetime.fromtimestamp(t0), datetime.fromtimestamp(t1)],
                     dtick=2 * 3600 * 1000, tickformat="%H:%M", gridcolor=GRID,
                     tickfont=dict(size=10, color=MUTED), showspikes=True, spikemode="across",
                     spikethickness=1, spikecolor="#999999")
    if t_end < t1:                                # today: mark "now"
        fig.add_vline(x=datetime.fromtimestamp(t_end), line_width=1, line_dash="dot", line_color="#999999")

    out = Path(args.out) if args.out else Path(args.data) / f"presence_{day:%Y-%m-%d}.html"
    fig.write_html(out, include_plotlyjs=True if args.offline else "cdn", full_html=True,
                   default_width="100%", config={"responsive": True})
    counts = {c: sum(1 for r in rows if r[5] == c) for c, _, _ in GROUPS}
    print(f"Saved {out}  ({n} devices: " + ", ".join(f"{v} {k}" for k, v in counts.items() if v) + ")")


if __name__ == "__main__":
    main()
