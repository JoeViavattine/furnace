"""Event tags for the dashboard: config, recording and the list of active events.

Append-only log, data/events.jsonl. One line per tap:
  start: {"id", "t", "action": "start", "event", "t_start", "started", "location",
          "options", "note", "auto_end_min"}
  end:   {"t", "action": "end",  "ref": <id>}
  undo:  {"t", "action": "undo", "ref": <id>}
  update:{"t", "action": "update", "ref": <id>, "options": {...}}   e.g. party head count changes
t is when the button was pressed; t_start is the estimated start (t minus the
"started ~N min ago" choice; equal to t if "don't know", with started="unknown").
Nothing is ever rewritten: an undo or end is a new line pointing at the start.
"""
import json
import secrets
import time
from pathlib import Path

try:
    HERE = Path(__file__).resolve().parent
except NameError:
    HERE = Path.cwd()
CONFIG = HERE / "events.json"
LOG = HERE.parent / "data" / "events.jsonl"
UNDO_WINDOW_S = 300
MAX_NOTE = 200


def load_config():
    cfg = json.loads(CONFIG.read_text())
    cfg.pop("_comment", None)
    return cfg


def _read_log():
    if not LOG.exists():
        return []
    rows = []
    for line in LOG.read_text().splitlines():
        try:
            rows.append(json.loads(line))
        except json.JSONDecodeError:
            pass
    return rows


def _append(row):
    LOG.parent.mkdir(parents=True, exist_ok=True)
    with open(LOG, "a") as f:
        f.write(json.dumps(row) + "\n")


def record_start(req):
    """Validate a button press against the config and log it. Returns the stored row."""
    cfg = load_config()
    ev = next((e for e in cfg["events"] if e["id"] == req.get("event")), None)
    if ev is None:
        raise ValueError("unknown event")
    now = time.time()

    started = req.get("started")                       # minutes ago, or None = don't know
    valid_started = [c[1] for c in cfg["started_choices"]]
    if started not in valid_started:
        started = 0
    loc_cfg = ev.get("location", {})
    if "fixed" in loc_cfg:
        location = loc_cfg["fixed"]
    else:
        location = req.get("location")
        if location not in loc_cfg.get("choices", []):
            location = None                            # skipped / unknown
    options = {}
    if "checkboxes" in ev:
        key, allowed = ev["checkboxes"]["key"], ev["checkboxes"]["choices"]
        options[key] = [c for c in (req.get("options", {}).get(key) or []) if c in allowed]
    if "choice" in ev:
        key, allowed = ev["choice"]["key"], ev["choice"]["choices"]
        val = req.get("options", {}).get(key)
        options[key] = val if val in allowed else None
    note = None
    if "note" in ev:
        note = (str(req.get("note") or "").strip()[:MAX_NOTE]) or None

    row = {"id": secrets.token_hex(4), "t": round(now, 1), "action": "start", "event": ev["id"],
           "t_start": round(now - 60 * started, 1) if started is not None else round(now, 1),
           "started": "unknown" if started is None else f"{started} min ago",
           "location": location, "options": options, "note": note,
           "auto_end_min": ev["auto_end_min"]}
    _append(row)
    return row


def record_end(ref):
    _append({"t": round(time.time(), 1), "action": "end", "ref": str(ref)[:16]})


def record_update(ref, opts):
    """Change the 'choice' option (e.g. party head count) of an active event."""
    cfg = load_config()
    starts = {r["id"]: r for r in _read_log() if r.get("action") == "start"}
    r = starts.get(ref)
    if not r:
        return False
    ev = next((e for e in cfg["events"] if e["id"] == r["event"]), None)
    if not ev or "choice" not in ev:
        return False
    key, allowed = ev["choice"]["key"], ev["choice"]["choices"]
    val = (opts or {}).get(key)
    if val not in allowed:
        return False
    _append({"t": round(time.time(), 1), "action": "update", "ref": ref, "options": {key: val}})
    return True


def record_undo(ref):
    """Undo only a recent start (within UNDO_WINDOW_S of pressing it)."""
    starts = {r["id"]: r for r in _read_log() if r.get("action") == "start"}
    r = starts.get(ref)
    if r and time.time() - r["t"] <= UNDO_WINDOW_S:
        _append({"t": round(time.time(), 1), "action": "undo", "ref": ref})
        return True
    return False


def intervals(since, now=None):
    """All tagged intervals overlapping [since, now]: list of dicts with start/end/active."""
    now = now or time.time()
    rows = _read_log()
    ended = {r["ref"]: r["t"] for r in rows if r.get("action") == "end"}
    undone = {r["ref"] for r in rows if r.get("action") == "undo"}
    labels = {e["id"]: e["label"] for e in load_config()["events"]}
    updates = {}
    for r in rows:
        if r.get("action") == "update":
            updates.setdefault(r["ref"], []).append({"t": r["t"], "options": r.get("options") or {}})
    out = []
    for r in rows:
        if r.get("action") != "start" or r["id"] in undone:
            continue
        auto_end = r["t"] + 60 * r["auto_end_min"]
        if r["id"] in ended:
            end, how = ended[r["id"]], "ended"
        elif now < auto_end:
            end, how = None, "active"
        else:
            end, how = auto_end, "auto-ended"
        if (end or now) < since:
            continue
        opts = dict(r.get("options") or {})
        for u in updates.get(r["id"], []):              # latest update wins
            opts.update(u["options"])
        out.append({"id": r["id"], "event": r["event"], "label": labels.get(r["event"], r["event"]),
                    "start": r["t_start"], "pressed": r["t"], "end": end, "status": how,
                    "location": r.get("location"), "options": opts,
                    "updates": updates.get(r["id"], []),
                    "note": r.get("note"), "can_undo": now - r["t"] <= UNDO_WINDOW_S})
    return out
