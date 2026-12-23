"""Always-on vibration monitor: features only, no raw recording (except snapshots).

Reads the Feather's raw accelerometer stream and every ~2 s writes one line to
../data/vib.jsonl:
    t, setting, speed_hz, rpm, conf (comb score, dB), rms (m/s^2),
    hum (120 Hz, mm/s^2), a1x and abpf (1x and blade-pass amplitude, mm/s^2),
    load_pct (filter loading vs the profile's new/dirty references), ok
Machine details (blade count, speed bands, loading references) come from
profiles.json, so the same program works for the purifier and the desk fan.

Snapshots: 10 s of raw data (same .bin format as logger.py) to ../data/snapshots/
once a day at SNAP_HOUR, or on demand:  touch ~/furnace/data/SNAPSHOT

    python vibmonitor.py                         # purifier profile, auto-detect Feather
    python vibmonitor.py --profile deskfan
    python vibmonitor.py --replay ../data/run_X.bin --out /tmp/test.jsonl   # test on a saved run
Runs as a systemd service (systemd/furnace-vib.service). Reconnects if unplugged.
Stop the service before running logger.py: both need the Feather.
"""
import argparse
import json
import sys
import time
from datetime import datetime
from pathlib import Path

import numpy as np
from scipy.ndimage import median_filter

from rawformat import PacketParser, SCALE, FLAG_OVERRUN, FLAG_I2C

try:
    HERE = Path(__file__).resolve().parent
except NameError:
    HERE = Path.cwd()
DATA = HERE.parent / "data"
SNAPDIR = DATA / "snapshots"
SNAP_FLAG = DATA / "SNAPSHOT"

BLOCK = 16384            # samples per analysis (~4.6 s): 0.22 Hz bins, ~0.007 Hz at 33x
INTERVAL_S = 2.0         # one output line this often
SNAP_S = 10              # snapshot length
SNAP_HOUR = 3            # daily snapshot at 03:00 local
FS_NOMINAL = 3560.0      # until the real rate is measured
STATUS_EVERY_S = 60      # service log: one status line a minute
FEATHER_VIDS = {0x239A, 0x303A}


class Analyzer:
    """Speed (order comb), setting and features from one block of samples."""

    def __init__(self, profile, fs):
        self.p = profile
        self.orders = np.array(profile["orders"], dtype=float)
        lo, hi = profile["speed_range"]
        self.cands = np.arange(lo, hi, 0.005)
        self.win = np.hanning(BLOCK)[:, None]
        self.wnorm = BLOCK * float((self.win ** 2).sum())
        self.set_fs(fs)

    def set_fs(self, fs):
        self.fs = fs
        self.df = fs / BLOCK
        F = self.cands[:, None] * self.orders[None, :]
        self.valid = F < fs / 2 - 3 * self.df
        self.idx = np.clip(np.floor(F / self.df).astype(int), 0, BLOCK // 2 - 1)

    def _amp(self, P, f0):
        """RMS amplitude (mm/s^2) of a tone at f0, summed over +-3 bins."""
        i = int(round(f0 / self.df))
        if i < 4 or i > len(P) - 4:
            return None
        return float(np.sqrt(2 * P[i - 3:i + 4].sum() / self.wnorm)) * 1000

    def features(self, xyz):
        x = xyz - xyz.mean(axis=0)
        rms = float(np.sqrt(x.var(axis=0).sum()))
        P = (np.abs(np.fft.rfft(x * self.win, axis=0)) ** 2).sum(axis=1)
        L = 10 * np.log10(P + 1e-20)
        Lp = L - median_filter(L, size=61)                      # dB above the local floor
        near = np.maximum(Lp[self.idx], Lp[self.idx + 1])
        n = self.valid.sum(axis=1)
        score = np.where(n >= 2, (near * self.valid).sum(axis=1) / np.maximum(n, 1), -np.inf)
        b = int(np.argmax(score))
        conf = float(score[b])
        speed = float(self.cands[b]) if conf >= self.p["min_score_db"] else None

        row = {"setting": None, "speed_hz": None, "rpm": None, "conf": round(conf, 1),
               "rms": round(rms, 4), "hum": None, "a1x": None, "abpf": None, "load_pct": None}
        h = self._amp(P, 120.0)
        row["hum"] = None if h is None else round(h, 1)
        if speed is None:
            row["setting"] = "off" if rms < self.p["off_rms"] else "unknown"
            return row
        row["speed_hz"] = round(speed, 3)
        row["rpm"] = round(speed * 60, 1)
        a1 = self._amp(P, speed)
        ab = self._amp(P, speed * self.p["bpf_order"])
        row["a1x"] = None if a1 is None else round(a1, 1)
        row["abpf"] = None if ab is None else round(ab, 1)
        setting = "changing"
        for name, (lo, hi) in self.p["settings"].items():
            if lo <= speed < hi:
                setting = name
                break
        row["setting"] = setting
        ref = self.p["loading_ref"].get(setting)
        if ref:
            clean, dirty = ref
            row["load_pct"] = round((speed - clean) / (dirty - clean) * 100, 1)
        return row


def find_port():
    from serial.tools import list_ports
    for p in list_ports.comports():
        if p.vid in FEATHER_VIDS and "KB2040" not in (p.product or ""):
            return p.device
    return None


class Monitor:
    """Turns raw bytes into packets, keeps the last BLOCK samples, emits rows."""

    def __init__(self, profile, out_path, live_status):
        self.an = Analyzer(profile, FS_NOMINAL)
        self.out = open(out_path, "a", buffering=1)              # line-buffered
        self.live_status = live_status
        self.reset()
        self.snap = None
        self.snap_end = 0.0
        self.last_daily = None
        self.last_status = 0.0
        self.snapshots = True

    def reset(self):
        self.parser = PacketParser()
        self.ring = np.zeros((BLOCK, 3))
        self.pos = 0
        self.filled = 0
        self.since_emit = 0
        self.flags = 0
        self.fs_ref = None
        self.t_unwrap = None
        self.last_t = None
        self.total = 0

    def start_snapshot(self, reason, now):
        SNAPDIR.mkdir(parents=True, exist_ok=True)
        name = datetime.fromtimestamp(now).strftime(f"snap_%Y%m%d_%H%M%S_{reason}.bin")
        self.snap = open(SNAPDIR / name, "wb")
        self.snap_end = now + SNAP_S
        print(f"\nSnapshot started: {name}", flush=True)

    def feed(self, data, now):
        """Process raw bytes received at wall time `now` (or simulated time in replay)."""
        if self.snap:
            self.snap.write(data)
            if now >= self.snap_end:
                self.snap.close()
                self.snap = None
        elif self.snapshots:
            day = datetime.fromtimestamp(now).date()
            if SNAP_FLAG.exists():
                SNAP_FLAG.unlink(missing_ok=True)
                self.start_snapshot("manual", now)
            elif datetime.fromtimestamp(now).hour == SNAP_HOUR and self.last_daily != day:
                self.last_daily = day
                self.start_snapshot("daily", now)

        for n, flags, t_us, first_idx, xyz in self.parser.feed(data):
            self.flags |= flags
            self.t_unwrap = t_us if self.last_t is None else self.t_unwrap + ((t_us - self.last_t) % 2**32)
            self.last_t = t_us
            self.total += n
            if self.fs_ref is None:
                self.fs_ref = (self.total, self.t_unwrap)
            s = xyz * SCALE
            k = len(s)
            end = self.pos + k
            if end <= BLOCK:
                self.ring[self.pos:end] = s
            else:
                cut = BLOCK - self.pos
                self.ring[self.pos:] = s[:cut]
                self.ring[:k - cut] = s[cut:]
            self.pos = end % BLOCK
            self.filled = min(BLOCK, self.filled + k)
            self.since_emit += k
            if self.filled == BLOCK and self.since_emit >= INTERVAL_S * self.an.fs:
                self.since_emit = 0
                self.emit(now)

    def emit(self, now):
        # measured sample rate (long baseline) once >10 s of data
        if self.fs_ref and self.t_unwrap - self.fs_ref[1] > 10e6:
            fs = (self.total - self.fs_ref[0]) / ((self.t_unwrap - self.fs_ref[1]) / 1e6)
            if 3000 < fs < 4000 and abs(fs - self.an.fs) > 0.5:
                self.an.set_fs(fs)
        block = np.concatenate((self.ring[self.pos:], self.ring[:self.pos]))
        row = self.an.features(block)
        ok = not (self.flags & (FLAG_OVERRUN | FLAG_I2C))
        self.flags = 0
        row = {"t": round(now, 2), **row, "ok": ok}
        self.out.write(json.dumps(row) + "\n")
        show = (f"{row['setting']:>8}  {row['rpm'] or 0:7.1f} rpm  conf {row['conf']:5.1f}  "
                f"rms {row['rms']:.3f}  load {row['load_pct'] if row['load_pct'] is not None else '--'}%"
                + ("" if ok else "  (data warning)"))
        if self.live_status:
            print(f"\r{time.strftime('%H:%M:%S', time.localtime(now))}  {show}      ", end="", flush=True)
        elif now - self.last_status >= STATUS_EVERY_S:
            print(show, flush=True)
            self.last_status = now


def run_live(mon, port_arg):
    import serial
    while True:
        port = port_arg or find_port()
        if not port:
            print("Feather not found - is it plugged in? retrying in 5 s", flush=True)
            time.sleep(5)
            continue
        try:
            with serial.Serial(port, 115200, timeout=0.1) as ser:
                ser.reset_input_buffer()
                mon.reset()
                print(f"Connected on {port}", flush=True)
                settle_until = time.time() + 1.5          # drop the burst queued before we connected
                while True:
                    data = ser.read(ser.in_waiting or 1)
                    if not data:
                        continue
                    if time.time() < settle_until:
                        continue
                    mon.feed(data, time.time())
        except serial.SerialException as e:
            print(f"\nLost the Feather ({e}); retrying in 5 s", flush=True)
            time.sleep(5)


def run_replay(mon, path):
    """Feed a saved .bin through the same code, with a clock driven by the data."""
    raw = Path(path).read_bytes()
    chunk = 4096
    t0 = time.time()
    mon.snapshots = False
    for i in range(0, len(raw), chunk):
        mon.feed(raw[i:i + chunk], t0 + mon.total / FS_NOMINAL)
    print(f"\nReplayed {len(raw):,} bytes", flush=True)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--profile", default="puroair240", help="machine profile in profiles.json")
    ap.add_argument("--port", help="serial port (default: auto-detect the Feather)")
    ap.add_argument("--out", default=str(DATA / "vib.jsonl"), help="output file")
    ap.add_argument("--replay", help="process a saved run .bin instead of the live Feather")
    args = ap.parse_args()

    profiles = json.loads((HERE / "profiles.json").read_text())
    if args.profile not in profiles:
        sys.exit(f"Unknown profile {args.profile!r}; choose from {[k for k in profiles if not k.startswith('_')]}")
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    mon = Monitor(profiles[args.profile], args.out, live_status=sys.stdout.isatty() and not args.replay)
    print(f"Profile {args.profile}: {profiles[args.profile]['description']}\nWriting to {args.out}   Ctrl+C to stop",
          flush=True)
    if args.replay:
        run_replay(mon, args.replay)
    else:
        run_live(mon, args.port)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\nStopped.")
