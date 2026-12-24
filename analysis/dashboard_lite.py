"""Lightweight live fan dashboard - plain HTTP polling, no WebSockets, no extra installs.

Works through phone security filters (e.g. Norton Safe Web) that break Streamlit's
live connection. On the Pi, with logger.py running in another terminal:
    python dashboard_lite.py
Then on any device on the home Wi-Fi:  http://10.0.0.250:8502

The page asks the Pi for the latest numbers every 2 seconds and redraws in place.
Reads ../data/live.jsonl (logger.py), ../data/air.jsonl (airlogger.py) and
../data/vib.jsonl (vibmonitor.py); any of them can be running on its own.
Writes nothing except the SNAPSHOT request flag (the Snapshot button) and
event tags from the "What's happening?" buttons (data/events.jsonl, via events.py).
"""
import json
import math
import time

import events
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

try:
    HERE = Path(__file__).resolve().parent
except NameError:
    HERE = Path.cwd()
LIVE = HERE.parent / "data" / "live.jsonl"
AIR = HERE.parent / "data" / "air.jsonl"
VIB = HERE.parent / "data" / "vib.jsonl"
SNAP_FLAG = HERE.parent / "data" / "SNAPSHOT"          # vibmonitor.py takes a 10-s snapshot when this appears
SNAP_DIR = HERE.parent / "data" / "snapshots"
LOAD_WINDOW_S = 600          # filter loading: median of the last 10 min at one steady setting
PORT = 8502
HISTORY_MIN = 10
AIR_HISTORY_MIN = 60


def read_tail(path, max_bytes=500_000):
    if not path.exists():
        return []
    with open(path, "rb") as f:
        f.seek(0, 2)
        size = f.tell()
        f.seek(max(0, size - max_bytes))
        lines = f.read().decode("utf-8", errors="ignore").splitlines()
    if size > max_bytes:
        lines = lines[1:]                      # first line may be cut in half
    rows = []
    for ln in lines:
        try:
            rows.append(json.loads(ln))
        except json.JSONDecodeError:
            pass
    return rows


def dew_point_c(t, rh):
    """Magnus formula; good to ~0.1 C over normal indoor conditions."""
    if t is None or not rh:
        return None
    g = math.log(rh / 100) + 17.62 * t / (243.12 + t)
    return round(243.12 * g / (17.62 - g), 1)


def air_snapshot():
    rows = [r for r in read_tail(AIR) if "temp_c" in r]
    if not rows:
        return {"last": None, "t": [], "temp": [], "rh": [], "co2": [], "pm1": [], "pm25": [], "pm10": []}
    t_end = rows[-1]["t"]
    rows = [r for r in rows if r["t"] > t_end - AIR_HISTORY_MIN * 60]
    last = dict(rows[-1])
    last["dew_c"] = dew_point_c(last.get("temp_c"), last.get("rh_pct"))
    return {"last": last,
            "t": [r["t"] for r in rows],
            "temp": [r.get("temp_c") for r in rows],
            "rh": [r.get("rh_pct") for r in rows],
            "co2": [r.get("co2_ppm") for r in rows],
            "pm1": [r.get("pm1") for r in rows],
            "pm25": [r.get("pm25") for r in rows],
            "pm10": [r.get("pm10") for r in rows]}


def vib_snapshot():
    rows = read_tail(VIB, max_bytes=1_500_000)          # ~3.5 h of 2-s rows; enough for 60 min + loading
    if not rows:
        return {"last": None, "t": [], "rpm": [], "load": None}
    t_end = rows[-1]["t"]
    recent = [r for r in rows if r["t"] > t_end - AIR_HISTORY_MIN * 60]
    # Filter loading: newest reading with a loading value sets the setting; take the median of
    # that setting's readings over the following LOAD_WINDOW_S before it (steady periods only).
    load = None
    with_load = [r for r in rows if r.get("load_pct") is not None]
    if with_load:
        last = with_load[-1]
        same = [r["load_pct"] for r in with_load
                if r["setting"] == last["setting"] and r["t"] > last["t"] - LOAD_WINDOW_S]
        if len(same) >= 15:                                # at least ~30 s at that setting
            same.sort()
            load = {"pct": round(same[len(same) // 2], 0), "setting": last["setting"],
                    "t": last["t"], "n": len(same)}
    snap = None
    if SNAP_DIR.exists():
        files = sorted(SNAP_DIR.glob("snap_*.bin"), key=lambda p: p.stat().st_mtime)
        if files:
            snap = {"name": files[-1].name, "t": files[-1].stat().st_mtime}
    return {"last": rows[-1],
            "t": [r["t"] for r in recent],
            "rpm": [r.get("rpm") for r in recent],
            "load": load, "snap": snap, "snap_pending": SNAP_FLAG.exists()}


def snapshot():
    rows = read_tail(LIVE)
    air = air_snapshot()
    vib = vib_snapshot()
    if not rows:
        return {"now": time.time(), "last": None, "t": [], "speed": [], "rms": [], "air": air, "vib": vib,
                "events": events.intervals(since=time.time() - AIR_HISTORY_MIN * 60)}
    t_end = rows[-1]["t"]
    rows = [r for r in rows if r["t"] > t_end - HISTORY_MIN * 60]
    evs = events.intervals(since=time.time() - AIR_HISTORY_MIN * 60)
    return {"now": time.time(), "last": rows[-1], "events": evs,
            "t": [r["t"] for r in rows],
            "speed": [r.get("speed_hz") for r in rows],
            "rms": [r.get("rms") for r in rows],
            "air": air, "vib": vib}


PAGE = r"""<!doctype html>
<html lang="en"><head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Bench Monitor</title>
<style>
:root{--bg:#fbfaf7;--card:#ffffff;--ink:#22221f;--muted:#6b6b66;--grid:#e6e4de;--line:#2a78d6;--line2:#eb6834;--warn-bg:#fff4d6;--warn:#8a5a00;--pm1:#9c3a12;--pm25:#e0642c;--pm10:#f2a77a;}
@media (prefers-color-scheme: dark){:root{--bg:#171715;--card:#22221f;--ink:#f1efe9;--muted:#a4a29b;--grid:#3a3934;--line:#3987e5;--line2:#d95926;--warn-bg:#3a3020;--warn:#f0c46a;--pm1:#f7c09c;--pm25:#e66a32;--pm10:#9a4520;}}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--ink);font:16px/1.4 -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif}
main{max-width:720px;margin:0 auto;padding:16px}
h1{font-size:22px;margin:4px 0 12px}
.tiles{display:grid;grid-template-columns:repeat(3,1fr);gap:10px}
.tile{background:var(--card);border-radius:12px;padding:12px;box-shadow:0 1px 2px rgba(0,0,0,.06)}
.lbl{font-size:13px;color:var(--muted)}
.val{font-size:28px;font-weight:650;margin-top:2px;font-variant-numeric:tabular-nums}
.sub{font-size:13px;color:var(--muted);font-variant-numeric:tabular-nums}
.meta{font-size:13px;color:var(--muted);margin:10px 2px}
.warn{display:none;background:var(--warn-bg);color:var(--warn);border-radius:10px;padding:10px 12px;margin-bottom:10px;font-size:14px}
.chart{background:var(--card);border-radius:12px;padding:10px 10px 4px;margin-top:12px;box-shadow:0 1px 2px rgba(0,0,0,.06)}
.chart h2{font-size:15px;margin:2px 4px 6px}
h3{font-size:17px;margin:20px 2px 8px}
.snaprow{display:flex;align-items:center;gap:10px;margin-top:12px;flex-wrap:wrap}
.snaprow .meta{margin:0}
button{font:inherit;font-size:15px;padding:9px 14px;border-radius:10px;border:1px solid var(--grid);background:var(--card);color:var(--ink);cursor:pointer}
button:active{transform:translateY(1px)}
button:disabled{opacity:.55;cursor:default}
svg{width:100%;height:180px;display:block}
.legend{display:flex;gap:14px;font-size:13px;color:var(--muted);margin:0 4px 4px}
.legend i{display:inline-block;width:14px;height:3px;border-radius:2px;vertical-align:middle;margin-right:5px}
@media (max-width:420px){.val{font-size:22px}}
.evgrid{display:grid;grid-template-columns:repeat(2,1fr);gap:10px;margin-top:10px}
.evgrid button{padding:14px 10px;font-weight:600;border-radius:12px}
.active{background:var(--card);border-radius:12px;padding:6px 12px;box-shadow:0 1px 2px rgba(0,0,0,.06)}
.active:empty{display:none}
.arow{display:flex;align-items:center;gap:8px;padding:8px 0;border-bottom:1px solid var(--grid)}
.arow:last-child{border-bottom:none}
.arow .what{flex:1;font-size:15px}
.arow .what small{display:block;color:var(--muted);font-size:13px}
.arow button{padding:6px 10px;font-size:14px}
#sheetbg{display:none;position:fixed;inset:0;background:rgba(0,0,0,.45);z-index:10}
#sheet{position:fixed;left:0;right:0;bottom:0;max-height:88vh;overflow:auto;background:var(--bg);border-radius:16px 16px 0 0;padding:16px;max-width:720px;margin:0 auto}
#sheet h4{font-size:18px;margin:2px 0 6px}
.q{font-size:14px;color:var(--muted);margin:14px 0 6px}
.opts{display:flex;flex-wrap:wrap;gap:8px}
.opts button{padding:9px 12px}
.opts button.on{background:var(--line);border-color:var(--line);color:#fff}
#sheet input[type=text]{width:100%;font:inherit;padding:10px;border-radius:10px;border:1px solid var(--grid);background:var(--card);color:var(--ink)}
.sheetbtns{display:flex;gap:10px;margin-top:18px}
.sheetbtns button{flex:1;padding:12px}
.sheetbtns .save{background:var(--line);border-color:var(--line);color:#fff;font-weight:600}
</style></head><body><main>
<h1>Bench monitor</h1>
<div id="fanbox" style="display:none">
<h3 style="margin-top:4px">Fan (logger.py)</h3>
<div id="warn" class="warn"></div>
<div class="tiles">
 <div class="tile"><div class="lbl">Setting</div><div class="val" id="setting">—</div></div>
 <div class="tile"><div class="lbl">Fan speed</div><div class="val" id="speed">—</div><div class="sub" id="rpm"></div></div>
 <div class="tile"><div class="lbl">Vibration</div><div class="val" id="rms">—</div><div class="sub">m/s²</div></div>
</div>
<div class="meta" id="meta">connecting…</div>
<div class="chart"><h2>Fan speed (Hz), last 10 min</h2><svg id="c1" ></svg></div>
<div class="chart"><h2>Vibration level (m/s²)</h2><svg id="c2" ></svg></div>
</div>
<h3>Air</h3>
<div id="awarn" class="warn"></div>
<div class="tiles">
 <div class="tile"><div class="lbl">Temperature</div><div class="val" id="temp">—</div><div class="sub" id="tempf"></div></div>
 <div class="tile"><div class="lbl">Humidity</div><div class="val" id="rh">—</div><div class="sub">% RH</div></div>
 <div class="tile"><div class="lbl">Dew point</div><div class="val" id="dew">—</div><div class="sub" id="dewf"></div></div>
</div>
<div class="chart"><h2>Temperature (°C), last 60 min</h2><svg id="c3" ></svg></div>
<div class="chart"><h2>Humidity (% RH), last 60 min</h2><svg id="c4" ></svg></div>
<div id="co2box" style="display:none">
<div class="tiles" style="margin-top:12px">
 <div class="tile"><div class="lbl">CO₂</div><div class="val" id="co2">—</div><div class="sub">ppm</div></div>
</div>
<div class="chart"><h2>CO₂ (ppm), last 60 min</h2><svg id="c5" ></svg></div>
</div>
<div id="pmbox" style="display:none">
<div class="tiles" style="margin-top:12px">
 <div class="tile"><div class="lbl">PM2.5</div><div class="val" id="pm25">—</div><div class="sub" id="pmcat">µg/m³</div></div>
 <div class="tile"><div class="lbl">PM10</div><div class="val" id="pm10">—</div><div class="sub">µg/m³</div></div>
 <div class="tile"><div class="lbl">Particles</div><div class="val" id="n03">—</div><div class="sub">&gt;0.3 µm per 0.1 L</div></div>
</div>
<div class="chart"><h2>Particles by size (µg/m³), last 60 min</h2>
 <div class="legend"><span><i style="background:var(--pm1)"></i>PM1</span><span><i style="background:var(--pm25)"></i>PM2.5</span><span><i style="background:var(--pm10)"></i>PM10</span></div>
 <svg id="c6" ></svg></div>
</div>
<div id="vibbox" style="display:none">
<h3>Purifier</h3>
<div id="vwarn" class="warn"></div>
<div class="tiles">
 <div class="tile"><div class="lbl">Setting</div><div class="val" id="vset">—</div><div class="sub" id="vconf"></div></div>
 <div class="tile"><div class="lbl">Fan speed</div><div class="val" id="vrpm">—</div><div class="sub">rpm</div></div>
 <div class="tile"><div class="lbl">Filter loading</div><div class="val" id="vload">—</div><div class="sub" id="vloadsub"></div></div>
</div>
<div class="chart"><h2>Purifier speed (rpm), last 60 min</h2><svg id="c7" ></svg></div>
<div class="snaprow"><button id="snapbtn" type="button">Take 10-s snapshot</button><span id="snapinfo" class="meta"></span></div>
<div class="meta">Filter loading: 0% = new filter, 100% = the filter replaced Dec 22, 2026 (straight line between, from fan speed at the same setting).</div>
</div>
<h3>What's happening?</h3>
<div class="meta" style="margin-top:-4px">Tap when you notice something. It doesn't need to be exact.</div>
<div id="active" class="active"></div>
<div id="evgrid" class="evgrid"></div>
<div class="meta" id="evmsg"></div>
</main>
<div id="sheetbg"><div id="sheet"></div></div>
<script>
const $ = id => document.getElementById(id);
function fmtTime(t){return new Date(t*1000).toLocaleTimeString([], {hour:'2-digit',minute:'2-digit',second:'2-digit'});}
function draw(svg, t, y, color, fromZero=true, win=null){
  const W=Math.max(svg.clientWidth,300),H=180,L=34,R=win?44:6,T=8,B=20;   // windowed charts match drawMulti's right edge
  svg.setAttribute('viewBox',`0 0 ${W} ${H}`);
  const css=getComputedStyle(document.documentElement);
  const grid=css.getPropertyValue('--grid'), muted=css.getPropertyValue('--muted');
  if(win) y=y.map((v,i)=>t[i]<win[0]?null:v);          // fixed window: hide older points
  const pts=t.map((x,i)=>[x,y[i]]).filter(p=>p[1]!==null && p[1]!==undefined);
  let s='';
  if(pts.length<2){svg.innerHTML=`<text x="${W/2}" y="95" text-anchor="middle" fill="${muted}" font-size="14">waiting for data…</text>`;return;}
  const t0=win?win[0]:t[0], t1=win?win[1]:(t[t.length-1]||t0+1);
  let ymin=0, ymax=Math.max(...pts.map(p=>p[1]))*1.1||1;
  if(!fromZero){const lo=Math.min(...pts.map(p=>p[1])), hi=Math.max(...pts.map(p=>p[1]));
    const pad=Math.max((hi-lo)*0.15,0.5); ymin=lo-pad; ymax=hi+pad;}
  const X=x=>L+(x-t0)/Math.max(t1-t0,1)*(W-L-R), Y=v=>H-B-((v-ymin)/(ymax-ymin))*(H-B-T);
  if(win) s+=bands(X,t0,t1,T,H-B);
  for(let k=0;k<=4;k++){const v=ymin+(ymax-ymin)*k/4, yy=Y(v);
    s+=`<line x1="${L}" x2="${W-R}" y1="${yy}" y2="${yy}" stroke="${grid}" stroke-width="1"/>`;
    s+=`<text x="${L-4}" y="${yy+4}" text-anchor="end" fill="${muted}" font-size="11">${Math.abs(ymax-ymin)<20?v.toFixed(1):v.toFixed(0)}</text>`;}
  s+=`<text x="${L}" y="${H-4}" fill="${muted}" font-size="11">${fmtTime(t0)}</text>`;
  s+=`<text x="${W-R}" y="${H-4}" text-anchor="end" fill="${muted}" font-size="11">${fmtTime(t1)}</text>`;
  let d='', pen=false;                      // break the line where data is missing (fan off)
  t.forEach((x,i)=>{const v=y[i]; if(v===null||v===undefined){pen=false;return;}
    d+=(pen?'L':'M')+X(x).toFixed(1)+','+Y(v).toFixed(1); pen=true;});
  s+=`<path d="${d}" fill="none" stroke="${color}" stroke-width="2" stroke-linejoin="round"/>`;
  svg.innerHTML=s;
}
async function tick(){
  try{
    const r=await fetch('/api/live',{cache:'no-store'}); const d=await r.json();
    const css=getComputedStyle(document.documentElement);
    EVENTS=d.events||[]; NOW=d.now; renderActive();
    showAir(d, css);
    showVib(d, css);
    const fanActive = d.last && (d.now-d.last.t) < 600;   // show the fan section only while logger.py runs
    $('fanbox').style.display = fanActive ? 'block' : 'none';
    if(!fanActive) return;
    const L=d.last, age=d.now-L.t;
    $('setting').textContent=L.setting;
    $('speed').textContent=(L.speed_hz!=null)?L.speed_hz.toFixed(2)+' Hz':'—';
    $('rpm').textContent=(L.speed_hz!=null)?Math.round(L.speed_hz*60).toLocaleString()+' rpm':'';
    $('rms').textContent=L.rms.toFixed(2);
    $('meta').textContent=`updated ${fmtTime(L.t)} · run ${L.run}`+(L.ok===false?' · ⚠ data-quality warning':'');
    const w=$('warn'); if(age>5){w.style.display='block';w.textContent=`No new data for ${Math.round(age)} s. Is logger.py running?`;} else w.style.display='none';
    draw($('c1'), d.t, d.speed, css.getPropertyValue('--line'));
    draw($('c2'), d.t, d.rms, css.getPropertyValue('--line2'));
  }catch(e){$('warn').style.display='block';$('warn').textContent='Cannot reach the Pi. Retrying…';}
}
function showAir(d, css){
  const a=d.air, w=$('awarn');
  if(!a||!a.last){w.style.display='block';w.textContent='No air data yet. Start airlogger.py on the Pi.';return;}
  const L=a.last, age=d.now-L.t, f=c=>(c*9/5+32).toFixed(1)+' °F';
  $('temp').textContent=L.temp_c.toFixed(1)+' °C'; $('tempf').textContent=f(L.temp_c);
  $('rh').textContent=L.rh_pct.toFixed(0);
  $('dew').textContent=(L.dew_c!=null)?L.dew_c.toFixed(1)+' °C':'—'; $('dewf').textContent=(L.dew_c!=null)?f(L.dew_c):'';
  if(age>15){w.style.display='block';w.textContent=`No new air data for ${Math.round(age)} s. Is airlogger.py running?`;} else w.style.display='none';
  const win=[d.now-3600, d.now];                       // all 60-min charts share one time axis
  draw($('c3'), a.t, a.temp, css.getPropertyValue('--line'), false, win);
  draw($('c4'), a.t, a.rh, css.getPropertyValue('--line2'), false, win);
  const hasCo2=a.co2 && a.co2.some(v=>v!=null);   // section appears once an SCD-41 reports
  $('co2box').style.display=hasCo2?'block':'none';
  if(hasCo2){$('co2').textContent=(L.co2_ppm!=null)?Math.round(L.co2_ppm).toLocaleString():'—';
    draw($('c5'), a.t, a.co2, css.getPropertyValue('--line'), false, win);}
  const hasPm=a.pm25 && a.pm25.some(v=>v!=null);    // section appears once a PMSA003I reports
  $('pmbox').style.display=hasPm?'block':'none';
  if(hasPm){
    $('pm25').textContent=(L.pm25!=null)?L.pm25:'—';
    $('pm10').textContent=(L.pm10!=null)?L.pm10:'—';
    $('n03').textContent=(L.n03!=null)?L.n03.toLocaleString():'—';
    $('pmcat').textContent=(L.pm25!=null)?'µg/m³ · '+pmCategory(L.pm25):'µg/m³';
    drawMulti($('c6'), a.t, [{y:a.pm10, c:css.getPropertyValue('--pm10'), n:'PM10'},
                             {y:a.pm25, c:css.getPropertyValue('--pm25'), n:'PM2.5'},
                             {y:a.pm1,  c:css.getPropertyValue('--pm1'),  n:'PM1'}], [d.now-3600, d.now]);}
}
// Several series on one axis (same units), zero-based, labelled at the right end.
function drawMulti(svg, t, series, win=null){
  const W=Math.max(svg.clientWidth,300),H=180,L=34,R=44,T=8,B=20;
  svg.setAttribute('viewBox',`0 0 ${W} ${H}`);
  const css=getComputedStyle(document.documentElement);
  const grid=css.getPropertyValue('--grid'), muted=css.getPropertyValue('--muted'), ink=css.getPropertyValue('--ink');
  const all=series.flatMap(s=>s.y.filter(v=>v!=null));
  if(all.length<2){svg.innerHTML=`<text x="${W/2}" y="95" text-anchor="middle" fill="${muted}" font-size="14">waiting for data…</text>`;return;}
  const t0=win?win[0]:t[0], t1=win?win[1]:(t[t.length-1]||t0+1), ymax=Math.max(...all,1)*1.1;
  const X=x=>L+(x-t0)/Math.max(t1-t0,1)*(W-L-R), Y=v=>H-B-(v/ymax)*(H-B-T);
  let s=win?bands(X,t0,t1,T,H-B):'';
  t=t.slice(); series=series.map(se=>({...se, y:se.y.map((v,i)=>t[i]<t0?null:v)}));
  for(let k=0;k<=4;k++){const v=ymax*k/4, yy=Y(v);
    s+=`<line x1="${L}" x2="${W-R}" y1="${yy}" y2="${yy}" stroke="${grid}" stroke-width="1"/>`;
    s+=`<text x="${L-4}" y="${yy+4}" text-anchor="end" fill="${muted}" font-size="11">${ymax<20?v.toFixed(1):v.toFixed(0)}</text>`;}
  s+=`<text x="${L}" y="${H-4}" fill="${muted}" font-size="11">${fmtTime(t0)}</text>`;
  s+=`<text x="${W-R}" y="${H-4}" text-anchor="end" fill="${muted}" font-size="11">${fmtTime(t1)}</text>`;
  const ends=[];
  series.forEach(se=>{
    let d='', pen=false, last=null;
    t.forEach((x,i)=>{const v=se.y[i]; if(v==null){pen=false;return;}
      d+=(pen?'L':'M')+X(x).toFixed(1)+','+Y(v).toFixed(1); pen=true; last=v;});
    s+=`<path d="${d}" fill="none" stroke="${se.c}" stroke-width="2" stroke-linejoin="round"/>`;
    if(last!=null) ends.push({y:Y(last), n:se.n});
  });
  ends.sort((a,b)=>b.y-a.y);                      // bottom first; push labels up so they don't overlap
  ends.forEach((e,i)=>{e.y=Math.min(e.y, i?ends[i-1].y-12:H-B-2);});
  ends.forEach(e=>{s+=`<text x="${W-R+4}" y="${e.y+4}" fill="${ink}" font-size="11">${e.n}</text>`;});
  svg.innerHTML=s;
}
function showVib(d, css){
  const v=d.vib, w=$('vwarn');
  if(!v||!v.last){$('vibbox').style.display='none';return;}
  $('vibbox').style.display='block';
  const L=v.last, age=d.now-L.t;
  $('vset').textContent=L.setting||'—';
  $('vconf').textContent=(L.conf!=null)?`confidence ${L.conf.toFixed(0)} dB`:'';
  $('vrpm').textContent=(L.rpm!=null)?Math.round(L.rpm).toLocaleString():'—';
  if(v.load){
    $('vload').textContent=v.load.pct.toFixed(0)+'%';
    const mins=Math.round((d.now-v.load.t)/60);
    $('vloadsub').textContent=`from ${v.load.setting}`+(mins>=2?` · ${mins} min ago`:'');
  } else { $('vload').textContent='—'; $('vloadsub').textContent='needs ~30 s at low/med/high'; }
  if(age>15){w.style.display='block';w.textContent=`No new purifier data for ${Math.round(age)} s. Is the furnace-vib service running?`;} else w.style.display='none';
  draw($('c7'), v.t, v.rpm, css.getPropertyValue('--line'), false, [d.now-3600, d.now]);
  const si=$('snapinfo'), sb=$('snapbtn');
  if(v.snap_pending){ si.textContent='Snapshot requested…'; sb.disabled=true; }
  else {
    sb.disabled=false;
    if(v.snap){ const ago=d.now-v.snap.t;
      si.textContent = ago<20 ? 'Saving snapshot…' : `Last: ${v.snap.name.replace('snap_','').replace('.bin','')}`; }
    else si.textContent='No snapshots yet';
  }
}
$('snapbtn').addEventListener('click', async ()=>{
  $('snapbtn').disabled=true; $('snapinfo').textContent='Snapshot requested…';
  try{ await fetch('/api/snapshot',{method:'POST'}); }catch(e){ $('snapinfo').textContent='Could not reach the Pi.'; }
});
// US EPA PM2.5 AQI categories (2024 breakpoints). The official AQI uses 24-hour
// averages; applied to a live reading this is only a rough guide.
function pmCategory(v){
  if(v<=9) return 'good'; if(v<=35.4) return 'moderate';
  if(v<=55.4) return 'unhealthy (sensitive)'; if(v<=125.4) return 'unhealthy';
  if(v<=225.4) return 'very unhealthy'; return 'hazardous';
}
// ---------- event tags ----------
let EVENTS=[], EVCFG=null, NOW=Date.now()/1000;
function bands(X,t0,t1,top,bot){
  let s='', k=0;
  for(const e of EVENTS){
    const a=Math.max(e.start,t0), b=Math.min(e.end||NOW,t1);
    if(b<=a) continue;
    const x0=X(a), x1=Math.max(X(b),x0+2);
    s+=`<rect x="${x0}" y="${top}" width="${x1-x0}" height="${bot-top}" fill="var(--line)" opacity="0.10"/>`;
    s+=`<text x="${x0+3}" y="${top+11+12*(k++%3)}" fill="var(--muted)" font-size="10">${esc(e.label)}</text>`;  // stagger labels
  }
  return s;
}
function esc(x){return String(x??'').replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));}
function ago(sec){const m=Math.round(sec/60); return m<1?'just now':(m<60?`${m} min`:`${(m/60).toFixed(1)} h`);}
async function post(url,obj){const r=await fetch(url,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(obj)});return r.json();}
function renderActive(){
  const box=$('active'); let h='';
  for(const e of EVENTS){
    if(e.status!=='active' && !e.can_undo) continue;
    const det=[e.location, ...(Object.values(e.options||{}).flat().filter(Boolean)), e.note].filter(Boolean).join(' · ');
    const state = e.status==='active' ? `active ${ago(NOW-e.start)}` : e.status;
    h+=`<div class="arow"><div class="what">${esc(e.label)}<small>${esc(det)}${det?' · ':''}${state}</small></div>`
      +(e.status==='active' && hasChoice(e.event)?`<button onclick="openUpdate('${e.id}')">Change</button>`:'')
      +(e.status==='active'?`<button onclick="endEv('${e.id}')">End</button>`:'')
      +(e.can_undo?`<button onclick="undoEv('${e.id}')">Undo</button>`:'')+`</div>`;
  }
  box.innerHTML=h;
}
async function endEv(id){await post('/api/event/end',{ref:id}); tick();}
async function undoEv(id){await post('/api/event/undo',{ref:id}); tick();}
async function loadEvCfg(){
  EVCFG=await (await fetch('/api/events/config')).json();
  $('evgrid').innerHTML=EVCFG.events.map(e=>`<button onclick="openSheet('${e.id}')">${esc(e.label)}</button>`).join('');
}
function optsHtml(name, choices, multi){
  return `<div class="opts" data-name="${name}" data-multi="${multi?1:0}">`+
    choices.map(c=>`<button type="button" data-v="${esc(typeof c==='object'?JSON.stringify(c[1]):c)}">${esc(typeof c==='object'?c[0]:c)}</button>`).join('')+`</div>`;
}
function hasChoice(evid){const c=EVCFG&&EVCFG.events.find(x=>x.id===evid); return !!(c&&c.choice);}
function openUpdate(ref){
  const a=EVENTS.find(x=>x.id===ref); if(!a) return;
  const e=EVCFG.events.find(x=>x.id===a.event);
  let h=`<h4>${esc(e.label)}: update</h4><div class="q">${esc(e.choice.label)}</div>`+optsHtml('choice', e.choice.choices, false);
  h+=`<div class="sheetbtns"><button type="button" onclick="closeSheet()">Cancel</button><button type="button" class="save" onclick="saveUpdate('${ref}')">Save</button></div>`;
  const sh=$('sheet'); sh.innerHTML=h;
  const g=sh.querySelector('.opts'), cur=a.options[e.choice.key];
  g.querySelectorAll('button').forEach(b=>{ if(b.dataset.v===cur) b.classList.add('on');
    b.onclick=()=>{g.querySelectorAll('button').forEach(x=>x.classList.remove('on')); b.classList.add('on');}; });
  $('sheetbg').style.display='block';
}
async function saveUpdate(ref){
  const a=EVENTS.find(x=>x.id===ref), e=EVCFG.events.find(x=>x.id===a.event);
  const v=picked('choice')[0]; if(!v){closeSheet();return;}
  const r=await post('/api/event/update',{ref, options:{[e.choice.key]:v}});
  $('evmsg').textContent = r.ok ? `Updated: ${e.label} · ${v}` : 'Not saved';
  closeSheet(); tick();
}
function openSheet(id){
  const e=EVCFG.events.find(x=>x.id===id); if(!e) return;
  // an event with a changeable choice (e.g. party size) that is already active: update it instead
  if(e.choice){const act=EVENTS.find(x=>x.event===id && x.status==='active'); if(act){openUpdate(act.id); return;}}
  let h=`<h4>${esc(e.label)}</h4>`;
  h+=`<div class="q">Started</div>`+optsHtml('started', EVCFG.started_choices, false);
  if(e.location && !e.location.fixed) h+=`<div class="q">${esc(e.location.label)}</div>`+optsHtml('location', e.location.choices, false);
  if(e.location && e.location.fixed) h+=`<div class="q">Where: ${esc(e.location.fixed)}</div>`;
  if(e.choice) h+=`<div class="q">${esc(e.choice.label)}</div>`+optsHtml('choice', e.choice.choices, false);
  if(e.checkboxes) h+=`<div class="q">${esc(e.checkboxes.label)}</div>`+optsHtml('checkboxes', e.checkboxes.choices, true);
  if(e.note) h+=`<div class="q">${esc(e.note.label)}</div><input type="text" id="evnote" maxlength="200">`;
  h+=`<div class="sheetbtns"><button type="button" onclick="closeSheet()">Cancel</button><button type="button" class="save" onclick="saveSheet('${e.id}')">Save</button></div>`;
  const sh=$('sheet'); sh.innerHTML=h;
  sh.querySelectorAll('.opts').forEach(g=>{
    const multi=g.dataset.multi==='1';
    if(g.dataset.name==='started') g.querySelector('button').classList.add('on');   // default: just now
    g.querySelectorAll('button').forEach(b=>b.onclick=()=>{
      if(!multi) g.querySelectorAll('button').forEach(x=>{if(x!==b) x.classList.remove('on');});
      b.classList.toggle('on');
    });
  });
  $('sheetbg').style.display='block';
}
function closeSheet(){$('sheetbg').style.display='none';}
$('sheetbg').addEventListener('click',ev=>{if(ev.target.id==='sheetbg') closeSheet();});
function picked(name){return [...$('sheet').querySelectorAll(`.opts[data-name="${name}"] button.on`)].map(b=>b.dataset.v);}
async function saveSheet(id){
  const e=EVCFG.events.find(x=>x.id===id);
  const st=picked('started')[0]; const req={event:id, started: st===undefined?0:JSON.parse(st), options:{}};
  const loc=picked('location')[0]; if(loc) req.location=loc;
  if(e.choice){const c=picked('choice')[0]; req.options[e.choice.key]=c||null;}
  if(e.checkboxes) req.options[e.checkboxes.key]=picked('checkboxes');
  if(e.note) req.note=$('evnote').value;
  const r=await post('/api/event',req);
  $('evmsg').textContent = r.ok ? `Saved: ${e.label}${req.location?' · '+req.location:''}` : `Not saved (${r.error||'error'})`;
  closeSheet(); tick();
}
loadEvCfg();
tick(); setInterval(tick, 2000);
</script></body></html>"""


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path.startswith("/api/live"):
            body, ctype = json.dumps(snapshot()).encode(), "application/json"
        elif self.path.startswith("/api/events/config"):
            body, ctype = json.dumps(events.load_config()).encode(), "application/json"
        elif self.path in ("/", "/index.html"):
            body, ctype = PAGE.encode(), "text/html; charset=utf-8"
        else:
            self.send_error(404)
            return
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _json_reply(self, obj, code=200):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        try:
            n = min(int(self.headers.get("Content-Length") or 0), 4096)
            req = json.loads(self.rfile.read(n) or b"{}") if n else {}
        except (ValueError, json.JSONDecodeError):
            return self._json_reply({"ok": False, "error": "bad request"}, 400)
        if self.path.startswith("/api/snapshot"):
            SNAP_FLAG.parent.mkdir(parents=True, exist_ok=True)
            SNAP_FLAG.touch()                  # vibmonitor.py picks this up within a second
            self._json_reply({"ok": True})
        elif self.path.startswith("/api/event/end"):
            events.record_end(req.get("ref", ""))
            self._json_reply({"ok": True})
        elif self.path.startswith("/api/event/update"):
            self._json_reply({"ok": events.record_update(req.get("ref", ""), req.get("options"))})
        elif self.path.startswith("/api/event/undo"):
            self._json_reply({"ok": events.record_undo(req.get("ref", ""))})
        elif self.path.startswith("/api/event"):
            try:
                self._json_reply({"ok": True, "row": events.record_start(req)})
            except ValueError as e:
                self._json_reply({"ok": False, "error": str(e)}, 400)
        else:
            self.send_error(404)

    def log_message(self, *args):          # keep the terminal quiet
        pass


if __name__ == "__main__":
    print(f"Fan dashboard on http://0.0.0.0:{PORT}  (phone: http://10.0.0.250:{PORT})  Ctrl+C to stop")
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
