"""Review the last 24 hours (or any range): every trend on one page, stacked panels, one time axis.

Panels (only those with data are drawn):
  Temperature & dew point (C) | Humidity (% RH) | CO2 (ppm) | Particles PM1/2.5/10 (ug/m3)
  | Purifier speed (rpm) | Filter loading (%) | People on the network (household / likely guests)
Overlaid on every panel:
  shaded bands = tagged events ("What's happening?" buttons), start to end
  solid line   = someone arrived ("Joe arrived")    dashed line = someone left ("Joe left")
Names come from the device registry's "person" column (else its label; unknown
phones show as "Guest" lines without a name label, to keep parties readable).

Output: an interactive HTML page (zoom, hover, click legend items to hide traces).

    python review.py                                  # last 24 h -> ../data/review_<time>.html
    python review.py --hours 72                       # last 3 days
    python review.py --start "2026-12-24 12:00" --end "2026-12-25 12:00"
    python review.py --bin 60                         # 1-min averages (lighter file; default 20 s)
    python review.py --offline                        # embed the plotting library (no internet needed to view)

Needs plotly in the venv once:  pip install plotly
View it: open the .html in a browser (on the laptop: VS Code Remote > right-click > Download).
"""
import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

import numpy as np

try:
    import plotly.graph_objects as go
    from plotly.subplots import make_subplots
except ImportError:
    sys.exit("plotly isn't installed. In the venv:  pip install plotly")

try:
    HERE = Path(__file__).resolve().parent
except NameError:
    HERE = Path.cwd()
sys.path.insert(0, str(HERE.parent / "tools"))

# Reference palette, light mode: slots 1-3 only per panel (validated all-pairs)
C1, C2, C3 = "#257de0", "#f47230", "#00b894"
INK, MUTED, GRID = "#191919", "#666666", "#e8e8e8"
BAND = "rgba(37,125,224,0.10)"
MARK = "#555555"


def read_jsonl(path, t0, t1):
    rows = []
    if not path.exists():
        return rows
    with open(path) as f:
        for line in f:
            try:
                r = json.loads(line)
            except json.JSONDecodeError:
                continue
            if t0 <= r.get("t", 0) <= t1:
                rows.append(r)
    return rows


def binned(rows, key, t0, t1, bin_s):
    """Average a field into fixed time bins; gaps stay empty (no line drawn across them)."""
    t = np.array([r["t"] for r in rows if r.get(key) is not None], dtype=float)
    v = np.array([r[key] for r in rows if r.get(key) is not None], dtype=float)
    if len(t) == 0:
        return None
    edges = np.arange(t0, t1 + bin_s, bin_s)
    idx = np.digitize(t, edges) - 1
    s = np.bincount(idx, weights=v, minlength=len(edges))
    n = np.bincount(idx, minlength=len(edges))
    with np.errstate(invalid="ignore", divide="ignore"):
        mean = np.where(n > 0, s / np.maximum(n, 1), np.nan)
    keep = slice(0, len(edges) - 1)
    times = [datetime.fromtimestamp(x + bin_s / 2) for x in edges[keep]]
    return times, mean[keep]


def dew_point(temp, rh):
    with np.errstate(invalid="ignore", divide="ignore"):
        g = np.log(np.clip(rh, 0.1, 100) / 100) + 17.62 * temp / (243.12 + temp)
        return 243.12 * g / (17.62 - g)


def load_names(registry):
    try:
        import netscan
        reg = netscan.load_registry(Path(registry).expanduser())
    except Exception:
        return {}
    out = {}
    for mac, r in reg.items():
        if r.get("person"):
            out[mac] = r["person"]
        elif r.get("label"):
            out[mac] = r["label"]
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--hours", type=float, default=24, help="how far back from now (default 24)")
    ap.add_argument("--start", help='start time, e.g. "2026-12-24 12:00" (overrides --hours)')
    ap.add_argument("--end", help='end time (default: now)')
    ap.add_argument("--bin", type=float, default=20, help="averaging bin in seconds (default 20)")
    ap.add_argument("--data", default=str(HERE.parent / "data"), help="data folder")
    ap.add_argument("--registry", default="~/.furnace_devices.csv", help="device registry for names")
    ap.add_argument("--out", help="output .html (default ../data/review_<start>_<hours>h.html)")
    ap.add_argument("--offline", action="store_true", help="embed plotly.js (~4 MB) instead of loading it online")
    args = ap.parse_args()

    data = Path(args.data)
    t1 = datetime.fromisoformat(args.end).timestamp() if args.end else datetime.now().timestamp()
    t0 = datetime.fromisoformat(args.start).timestamp() if args.start else t1 - args.hours * 3600
    hours = (t1 - t0) / 3600

    air = read_jsonl(data / "air.jsonl", t0, t1)
    vib = read_jsonl(data / "vib.jsonl", t0, t1)
    pres = read_jsonl(data / "presence.jsonl", t0, t1)
    pev = read_jsonl(data / "presence_events.jsonl", t0, t1)

    # event intervals overlapping the window (same logic as the dashboard)
    try:
        import events as ev_mod
        ev_mod.LOG = data / "events.jsonl"
        evs = [e for e in ev_mod.intervals(since=t0, now=t1) if e["start"] <= t1]
    except Exception:
        evs = []
    names = load_names(args.registry)

    # ---- assemble panels: (title, y label, [(name, times, values, color, dash)])
    panels = []
    T = binned(air, "temp_c", t0, t1, args.bin)
    RH = binned(air, "rh_pct", t0, t1, args.bin)
    if T:
        series = [("Temperature", T[0], T[1], C1, "solid")]
        if RH:
            series.append(("Dew point", T[0], dew_point(T[1], RH[1]), C2, "solid"))
        panels.append(("Temperature & dew point", "°C", series))
    if RH:
        panels.append(("Humidity", "% RH", [("Humidity", RH[0], RH[1], C1, "solid")]))
    CO2 = binned(air, "co2_ppm", t0, t1, args.bin)
    if CO2:
        panels.append(("CO₂", "ppm", [("CO₂", CO2[0], CO2[1], C1, "solid")]))
    pm = [(lab, binned(air, k, t0, t1, args.bin), c) for lab, k, c in
          (("PM1", "pm1", C1), ("PM2.5", "pm25", C2), ("PM10", "pm10", C3))]
    if any(p[1] for p in pm):
        panels.append(("Particles", "µg/m³", [(lab, b[0], b[1], c, "solid") for lab, b, c in pm if b]))
    RPM = binned(vib, "rpm", t0, t1, args.bin)
    if RPM:
        panels.append(("Purifier speed", "rpm", [("Purifier speed", RPM[0], RPM[1], C1, "solid")]))
    LOAD = binned(vib, "load_pct", t0, t1, max(args.bin, 300))      # loading is slow: 5-min bins
    if LOAD:
        panels.append(("Filter loading", "%", [("Filter loading", LOAD[0], LOAD[1], C1, "solid")]))
    if pres:
        pt = [datetime.fromtimestamp(r["t"]) for r in pres]
        panels.append(("People on the network", "count", [
            ("Household", pt, [r.get("household_people", 0) for r in pres], C1, "solid"),
            ("Likely guests", pt, [r.get("guests_total", 0) for r in pres], C2, "solid")]))
    if not panels:
        sys.exit(f"No data in {data} between {datetime.fromtimestamp(t0)} and {datetime.fromtimestamp(t1)}")

    n = len(panels)
    fig = make_subplots(rows=n, cols=1, shared_xaxes=True, vertical_spacing=0.035 if n > 4 else 0.05,
                        subplot_titles=[p[0] for p in panels])
    for i, (title, ylab, series) in enumerate(panels, start=1):
        step = title == "People on the network"
        for name, x, y, color, dash in series:
            fig.add_trace(go.Scatter(
                x=x, y=y, name=name, mode="lines", connectgaps=False,
                line=dict(color=color, width=2, dash=dash, shape="hv" if step else "linear"),
                legendgroup=title, legendgrouptitle_text=title if series.index((name, x, y, color, dash)) == 0 else None,
                hovertemplate=f"{name}: %{{y:.1f}} {ylab}<extra></extra>"), row=i, col=1)
        fig.update_yaxes(title_text=ylab, row=i, col=1, gridcolor=GRID, zeroline=False,
                         title_font=dict(color=MUTED, size=11), tickfont=dict(color=MUTED, size=10))

    # Bands and lines are built as plain lists and added to the layout ONCE at the end.
    # (add_vrect/add_vline with row="all" rebuild the layout for every call and every
    # panel, which took minutes with a couple of hundred arrivals.) One shape spanning
    # the full figure height (yref="paper") covers all panels, since they share the x axis.
    shapes, notes = [], []

    # ---- event bands across all panels, labelled in the top panel
    for k, e in enumerate(evs):
        a = datetime.fromtimestamp(max(e["start"], t0))
        b = datetime.fromtimestamp(min(e["end"] or t1, t1))
        shapes.append(dict(type="rect", xref="x", yref="paper", x0=a, x1=b, y0=0, y1=1,
                           fillcolor=BAND, line_width=0, layer="below"))
        detail = " · ".join([x for x in [e.get("location")] +
                             [", ".join(v) if isinstance(v, list) else v for v in (e.get("options") or {}).values()] +
                             [e.get("note")] if x])
        notes.append(dict(x=a, y=1.0, xref="x", yref="paper", yanchor="bottom", xanchor="left",
                          yshift=8 + 13 * (k % 3), showarrow=False, font=dict(size=10, color=INK),
                          text=(e["note"] if e["event"] == "other" and e.get("note") else e["label"])
                               + (" (auto-ended)" if e["status"] == "auto-ended" else ""),
                          hovertext=detail or None))

    # ---- arrivals (solid) and departures (dashed)
    for p in pev:
        if p.get("event") not in ("arrive", "leave"):
            continue
        who = names.get(p.get("mac")) or ("Guest" if p.get("category") == "likely-guest" else p.get("label") or "Unknown device")
        if p.get("category") == "infrastructure":
            continue
        x = datetime.fromtimestamp(p["t"])
        named = who not in ("Guest", "Unknown device")
        shapes.append(dict(type="line", xref="x", yref="paper", x0=x, x1=x, y0=0, y1=1,
                           line=dict(width=1 if named else 0.7, color=MARK if named else "#aaaaaa",
                                     dash="solid" if p["event"] == "arrive" else "dash")))
        if named:
            notes.append(dict(x=x, y=0, xref="x", yref="paper", yanchor="top", textangle=-90,
                              xanchor="right", yshift=-34, showarrow=False, font=dict(size=10, color=INK),
                              text=f"{who} {'arrived' if p['event'] == 'arrive' else 'left'}"))

    start_s = datetime.fromtimestamp(t0)
    fig.update_layout(
        title=dict(text=f"House review: {start_s:%a %b %d %H:%M} – {datetime.fromtimestamp(t1):%a %b %d %H:%M} "
                        f"({hours:.0f} h)", x=0.01, font=dict(size=16, color=INK)),
        template="plotly_white", hovermode="x unified", font=dict(family="system-ui, sans-serif"),
        margin=dict(l=70, r=30, t=110, b=150), legend=dict(groupclick="toggleitem", font=dict(size=11)),
        paper_bgcolor="#ffffff", plot_bgcolor="#ffffff")
    fig.update_xaxes(gridcolor=GRID, showspikes=True, spikemode="across", spikethickness=1,
                     spikecolor="#999999", tickfont=dict(color=MUTED, size=10))
    for a in fig.layout.annotations[:n]:                     # panel titles: left, quieter
        a.update(x=0, xanchor="left", font=dict(size=12, color=INK))
    fig.update_layout(shapes=shapes, annotations=list(fig.layout.annotations) + notes)

    out = Path(args.out) if args.out else data / f"review_{start_s:%Y%m%d_%H%M}_{hours:.0f}h.html"
    fig.write_html(out, include_plotlyjs=True if args.offline else "cdn", full_html=True,
                   default_width="100%", default_height="100vh", config={"responsive": True})
    print(f"Saved {out}  ({len(panels)} panels, {len(evs)} events, "
          f"{sum(1 for p in pev if p.get('event') in ('arrive', 'leave'))} arrivals/departures)")


if __name__ == "__main__":
    main()
