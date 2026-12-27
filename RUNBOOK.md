# Runbook

Day-to-day procedures for the bench / furnace monitoring setup. Keep this file
up to date when something changes. It is part of the change path below.

## The setup at a glance

```
LSM6DSOX ──STEMMA QT──► Feather ESP32-S3 ──USB──┐
                                                ├──► Raspberry Pi 5 "furnacehub" ──Wi-Fi──► phone / laptop
SHT45    ──STEMMA QT──► KB2040 (CircuitPython) ─USB─┘
```

| What | Where |
|---|---|
| Pi | hostname `furnacehub`, user `viavattine`, fixed IP `10.0.0.250` (home Wi-Fi only) |
| Laptop copy of the repo (the master; edit here) | `C:\Development\Personal\RaspberryPi\furnace` |
| Pi copy of the repo (pull only, never edit) | `~/furnace` (`/home/viavattine/furnace`) |
| GitHub (public) | `github.com/JoeViavattine/furnace` |
| Python environment on the Pi | `~/furnace/.venv` |
| Logged data on the Pi | `~/furnace/data`, a link to the SSD at `/mnt/ssd/furnace-data` (not in Git) |
| Phone dashboard | `http://10.0.0.250:8502` |
| What each file does | Section 7 |
| Always-on services (start at boot) | `furnace-air` (air logger), `furnace-vib` (purifier vibration), `furnace-dash` (dashboard), `furnace-presence` (network presence): see section 2a |

Secrets are not in the repo: SSH keys are in `C:\Users\joevi\.ssh\`, and the
ntfy topic is in `~/.furnace_ntfy_topic` on the Pi.

## 1. Log in to the Pi

Login uses the SSH key on the laptop, so no password is needed. The Pi
password is still needed for `sudo`.

- **VS Code (preferred):** Remote Explorer → `furnacehub` → connect. The
  bottom-left corner shows **SSH: furnacehub**. Then File → Open Folder →
  `/home/viavattine/furnace`.
- **PowerShell:** `ssh furnacehub`

Then, in each new Pi terminal (a new terminal always starts in your home
folder `~`, with the venv off):
```bash
cd ~/furnace && git pull
source ~/furnace/.venv/bin/activate      # prompt gains (.venv)
cd analysis                              # where the scripts are
```
- **What the venv is:** `.venv` is the project's private Python, holding its
  packages (pyserial, numpy, ...). The Pi's system Python doesn't have them, and
  Pi OS doesn't allow `pip install` into it. `source .../activate` makes
  `python` mean the venv's Python **in that terminal only**, until it closes.
  (Without activating: `~/furnace/.venv/bin/python script.py`.)
- **Where am I?** The prompt shows the folder; `pwd` prints it.

### Which terminal am I in?
| Prompt | Machine |
|---|---|
| `PS C:\...>` | **Laptop** (PowerShell). Linux commands like `&&`, `source`, `ls /dev/...` fail here |
| `viavattine@furnacehub:~ $` | **Pi** |

- In a VS Code window showing **SSH: furnacehub** in the bottom-left corner,
  every new terminal (**+**) opens on the Pi.
- If a terminal opened on the laptop by mistake, type `ssh furnacehub` in it.

## 2. Run things (on the Pi)

**The air logger, the vibration monitor and the dashboard run on their own as
services (section 2a).**
After a power-up, the dashboard is back on the phone within about a minute,
with no laptop needed. Run them by hand only while the services are stopped.

Everything else runs in its own Pi terminal (venv on, in `~/furnace/analysis`).

- **A logger collects, the dashboard only displays.** The dashboard never talks
  to a sensor: it shows what the loggers have saved. For live air data, run
  **both** `airlogger.py` and `dashboard_lite.py`.
- **Start order doesn't matter.** Started first, the dashboard shows the last
  saved data with a yellow "No new data" warning until the logger starts.
- **Keep a spare Pi terminal** open for checks, so you don't stop a running
  program by accident.
- **Is it already running?** `pgrep -af airlogger` (or `logger`, `dashboard`)
  lists each running copy with its process ID. Run only one copy of each. Stop
  an extra one with Ctrl+C in its terminal, or `kill <ID>`.

| Program | Command | Needs |
|---|---|---|
| Vibration monitor | service `furnace-vib` (by hand: `python vibmonitor.py --profile puroair240`) | Feather plugged in. Features only (~1 MB/day) to `vib.jsonl` |
| Vibration logger (experiments) | `python logger.py --name short_tag` | **Stop `furnace-vib` first** (both need the Feather). Raw data, ~1.8 GB/day |
| Air logger | service `furnace-air` (by hand: `python airlogger.py`) | KB2040 plugged in |
| Phone dashboard | service `furnace-dash` (by hand: `python dashboard_lite.py`) | either logger running |

- **Vibration logger keys:** `0` off · `1` low · `2` medium · `3` high ·
  `4` oscillate · `c` coastdown · `m` mark · `q` quit
- **Stop anything else:** Ctrl+C.
- **Note:** programs stop when their terminal closes or the laptop sleeps.
  For long runs, use tmux, or set up systemd services (not done yet).

## 2a. Services (always-on)

systemd starts these at boot and restarts them within 5 s if they crash. They
keep running when the laptop sleeps or VS Code closes. The unit files are in
`systemd/` in the repo.

| Task | Command |
|---|---|
| Are they running? | `systemctl status furnace-air furnace-vib furnace-dash furnace-presence` (q to exit) |
| Watch the air logger's messages | `journalctl -u furnace-air -f` (Ctrl+C stops watching, not the service) |
| Last hour of messages | `journalctl -u furnace-air --since "1 hour ago"` |
| Restart after `git pull` | `sudo systemctl restart furnace-air furnace-vib furnace-dash furnace-presence` |
| Stop (e.g. to run one by hand) | `sudo systemctl stop furnace-air` |
| Start again | `sudo systemctl start furnace-air` |
| Turn off / on at boot | `sudo systemctl disable furnace-air` / `sudo systemctl enable furnace-air` |

**Install (once), or after changing a file in `systemd/`:**
```bash
cd ~/furnace && git pull
sudo cp systemd/*.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now furnace-air furnace-vib furnace-dash furnace-presence
```
First stop any copies running by hand (Ctrl+C), or the hand-run dashboard
blocks port 8502 and two air loggers share the board's data.

### Manual vibration experiments (logger.py)
```bash
sudo systemctl stop furnace-vib          # free the Feather
python logger.py --name purifier_test    # labeled raw run, keys as usual
sudo systemctl start furnace-vib         # back to monitoring
```

### Vibration monitor details
- **Output:** `data/vib.jsonl`, one line every ~2 s: setting, speed (rpm),
  confidence, RMS, motor hum (120 Hz), 1x and blade-pass amplitude, filter loading.
- **Machine profile:** `analysis/profiles.json` (blade count, speed bands per
  setting, filter-loading references). Purifier = `puroair240`, desk fan = `deskfan`.
- **Filter loading** = fan speed vs the new-filter (0%) and replaced-filter
  (100%) speeds at the same setting, from the Dec 22, 2026 A-B-A test. The
  dashboard shows the median of the last 10 min at one setting.
- **Snapshots:** 10 s of raw data to `data/snapshots/` daily at 03:00. For one
  right now (e.g. during a candle test): the **Take 10-s snapshot** button in the
  dashboard's Purifier section, or `touch ~/furnace/data/SNAPSHOT` on the Pi.
  Snapshot files open with `analyze.py`.
- **Test on a saved run:** `python vibmonitor.py --replay ../data/run_X.bin --out /tmp/test.jsonl`

### Event tags ("What's happening?" buttons)
- At the bottom of the dashboard. Each tap = "I notice this now", with an optional
  "started ~N min ago" and, for some events, a room or details.
- **End** closes an event; if nobody does, it **auto-ends** after the event's
  typical duration (marked "auto-ended"). **Undo** works for 5 min after a tap.
- Tagged periods show as shaded bands on all 60-min charts.
- Recorded in `data/events.jsonl` (append-only; end and undo are new lines that
  point at the original tap).
- **Change the buttons** (add, rename, retire, change rooms or auto-end times) in
  `analysis/events.json`, then commit/push, pull, and
  `sudo systemctl restart furnace-dash`. No code changes needed.
- Room names are generic on purpose because the repo is public.

### Network presence (furnace-presence)
- Every 5 min: ping sweep + ARP table, the same method as `tools/netscan.py`.
  Logs to `data/presence.jsonl` (counts + MACs present) and
  `data/presence_events.jsonl` (arrive/leave). **Not shown on the dashboard.**
- A device counts as **left** after 15 min without answering (phones nap); the
  leave time is when it was last seen. Counts use devices seen within 15 min.
- MACs are logged, so labels added later also apply to older data.
- **Device registry on the Pi: `~/.furnace_devices.csv`** (outside the repo,
  never in Git). The service adds new devices to it automatically. **That copy is
  the master:** edit it in VS Code (Remote window: File > Open File >
  `/home/viavattine/.furnace_devices.csv`). Back it up to the laptop now and then:
  `scp furnacehub:.furnace_devices.csv C:\path\to\backup\` (from the laptop).
- First-time setup copies the laptop registry to the Pi (from the laptop):
  `scp tools\devices.csv furnacehub:.furnace_devices.csv`
- Quick look without the service: `cd ~/furnace/tools && python presence.py --registry ~/.furnace_devices.csv --once`
- Watch it: `journalctl -u furnace-presence -f` (one summary line per scan).
- **Live watch + labeling:** `cd ~/furnace/tools && ../.venv/bin/python presence_watch.py`
  scans every 30 s while open and prints `ARRIVED #3 unknown phone? 10.0.0.71 …`.
  Label on the spot: `3 Bob` (a guest's phone), `3 Bob yes` (household),
  `3 Bob computer`, `3 = living room TV` (a thing). `list` shows who's here; `q` quits.
  It edits the registry only; the presence service keeps logging. It stops if
  the SSH connection drops (laptop sleeps): run it inside `tmux` to keep it alive.
- **After the fact:** `cd ~/furnace/tools && ../.venv/bin/python presence_log.py --since 16:00`
  lists arrivals (grouped when they came in together) and departures from the
  service's log, with numbers, MACs, names and hostnames. Label from that list:
  `... presence_log.py --since 16:00 --label 5 Megan` (same window = same numbers).
  `--all` includes household devices; `--hours 24` for a longer look back.
- **Day timeline chart:** `cd ~/furnace/tools && ../.venv/bin/python presence_chart.py`
  makes `data/presence_<date>.html`: one row per device, bars for when it was
  connected, midnight to midnight (default yesterday; `--date 2026-12-25`,
  `--today`, `--no-infra`). Colored by household / guests (known + unknown phones) /
  unidentified / infrastructure (incl. computers). Rows use the registry label.
  Download and open it like the review page.

**Moving the Pi:** `sudo shutdown -h now`, wait for the green LED to stop,
unplug, move, plug in. The services start by themselves.

### Daily review (all the data, one page)
```bash
cd ~/furnace/analysis && source ../.venv/bin/activate
pip install plotly                       # once
python review.py                         # last 24 h  -> ../data/review_<start>_24h.html
python review.py --hours 72              # last 3 days
python review.py --start "2026-12-24 12:00" --end "2026-12-25 12:00"
```
Open the `.html` in a browser: in the VS Code Remote window, right-click it in
`data/` > **Download**, then double-click it on the laptop. Zoom by dragging,
double-click to reset, hover for values, click legend items to hide traces. It
loads the plotting library from the internet; add `--offline` to embed it
(bigger file, works without internet). Names on arrival/departure lines come
from the registry's `person` column.

### Analysis (after a run)
```bash
python analyze.py                 # newest run: RMS, spectrogram, spectra
python compare.py run_X.bin 2     # before/after around mark 2
python campbell.py                # Campbell diagram + virtual tachometer
```
Plots are saved next to the data. To view them, open them from VS Code's file
explorer.

## 3. Make a change (the change path)

**Rule: edit on the laptop, never on the Pi.** The Pi only pulls.

1. **Edit** in `C:\Development\Personal\RaspberryPi\furnace` (laptop).
2. **Check** what changed, in a laptop terminal:
   ```powershell
   cd C:\Development\Personal\RaspberryPi\furnace
   git status
   git diff path\to\file.py      # look at anything you didn't expect
   ```
3. **Commit and push** (from the top-level `furnace` folder):
   ```powershell
   git add -A                    # every change in the repo, from any folder
   git status                    # check: everything intended is green
   git commit -m "Short description of the change"
   git push
   ```
   (`git add .` only adds the **current folder and below**: run from a
   subfolder, it silently leaves other changes out.)
4. **Pull on the Pi**, then **restart** whatever program changed. A running
   program keeps using its old code until restarted. Refresh the phone page
   for dashboard changes.
   ```bash
   cd ~/furnace && git pull
   sudo systemctl restart furnace-air furnace-dash   # services
   ```
   For a program run by hand: Ctrl+C, then Up-arrow and Enter.
5. **Update this runbook** if a procedure changed.

Notes:
- "LF will be replaced by CRLF" warnings are normal. Git handles Windows/Linux
  line endings.
- Never commit secrets. `.gitignore` already excludes `data/`, `.venv/`,
  `secrets.h` and `*.env`.
- **Firmware** (`furnace-node/`): build and upload from PlatformIO on the
  laptop with the Feather plugged into the laptop, then move it back to the Pi.
- **Air-station code** (`air-node/code.py`): edit the repo copy, commit it,
  then copy it onto the board's **CIRCUITPY** drive with the KB2040 plugged
  into the laptop. Eject CIRCUITPY before unplugging.

## 4. Hardware procedures

### Plugging and unplugging
- **USB** is hot-pluggable; there's no need to shut anything down.
- **STEMMA QT sensor cables:** connect or disconnect only with the board's USB
  unplugged.
- **Check what the Pi sees:** `ls /dev/ttyACM*` (one per board), `lsusb`
  (Adafruit = `239a`), `dmesg | tail -5` (right after plugging in).

### Add a sensor to the air station
The KB2040 detects SHT45 (0x44), SCD-41 (0x62) and PMSA003I (0x12) at start-up.

1. Unplug the KB2040's USB.
2. Daisy-chain the new sensor on the STEMMA QT cable.
3. Plug it back in. Its key now shows up in the data and the airlogger prints
   `Sensors found: ...`.
4. The dashboard shows the CO₂ and particle sections automatically once those
   sensors report. A different new sensor needs a dashboard code change
   (section 3).

The PMSA003I breakout has its own 5 V boost for its fan, so it runs from the
KB2040's 3.3 V STEMMA QT port.

### Set up a new KB2040 (or reinstall CircuitPython)
1. Hold **BOOT**, plug into the laptop, release. The **RPI-RP2** drive appears.
2. Drag the KB2040 `.uf2` from circuitpython.org onto it. **CIRCUITPY** appears.
3. Check the version in `boot_out.txt`. Copy from the **matching** library
   bundle (`circuitpython.org/libraries`) into `CIRCUITPY/lib`:
   `adafruit_bus_device/`, `adafruit_sht4x.mpy`, `adafruit_scd4x.mpy`,
   `adafruit_pm25/`.
4. Copy `air-node/code.py` onto CIRCUITPY.
5. Test on the laptop (`pip install pyserial` once):
   ```powershell
   python -m serial.tools.list_ports -v              # find the COM port (239A)
   python -m serial.tools.miniterm COM5 115200       # Ctrl+] to exit
   ```

## 5. Pi health and power

```bash
vcgencmd measure_temp             # CPU temperature
vcgencmd get_throttled            # 0x0 = no power/heat problems
df -h /mnt/ssd                    # SSD space
sudo reboot
sudo shutdown -h now              # wait for the green LED to stop, then unplug
```
Don't just pull the Pi's power. Shut it down first.

**Without a computer:** press the Pi 5's **power button** (board edge, next to the
USB-C power socket) **once, briefly**: a proper shutdown. When the LED is red
it is off and safe to unplug. Press again to power on. Don't hold the button
down: a long press is a forced power-off.

## 6. Troubleshooting

| Symptom | Likely cause / fix |
|---|---|
| Pushed a change but don't see it | On the Pi: `git pull`, restart the program, refresh the phone page |
| Dashboard section missing (CO₂, particles) | Hidden until that sensor reports. Is `airlogger.py` running? Does its terminal show the value? |
| Not sure if a program is running | `pgrep -af <name>`; for services `systemctl status furnace-air furnace-dash` |
| Service won't stay up | `journalctl -u furnace-air -n 50` (or `furnace-vib`, `furnace-dash`) shows its last messages and the error |
| logger.py: "Couldn't pick the Feather's port" or garbled data | `furnace-vib` is using the Feather. `sudo systemctl stop furnace-vib` first |
| Purifier section missing on dashboard | Hidden until `vib.jsonl` has data. Check `systemctl status furnace-vib` |
| Filter loading shows "—" | Needs ~30 s steady at low, medium or high (no reference for sleep) |
| `Address already in use` (dashboard) | A second copy is running: the service is already serving port 8502 |
| `'&&' is not a valid statement separator` | You're in PowerShell, not on the Pi. Run `ssh furnacehub` |
| `No module named serial` / `numpy` | venv not active: `source ~/furnace/.venv/bin/activate` |
| `ls /dev/ttyACM*`: no such file | Board not plugged into the Pi (or charge-only cable). Check `lsusb` |
| logger.py can't pick a port | Run with `--port /dev/ttyACM0` (the Feather) |
| Dashboard "No new data" warning | That logger isn't running (check the service status, or the terminal it ran in) |
| Dashboard won't load on the phone | Phone not on home Wi-Fi, or `dashboard_lite.py` not running |
| Streamlit dashboard stuck loading on the iPhone | Norton Safe Web's VPN breaks it. Use `dashboard_lite.py` |
| KB2040 won't show RPI-RP2 | Charge-only cable, or BOOT not held while plugging in |
| Edited `code.py` but nothing changed | File saved as `code (1).py`. Rename it to exactly `code.py` |

## 7. What each file does

### Always-on services (run by systemd; see 2a)
| File | Service | What it does |
|---|---|---|
| `analysis/airlogger.py` | `furnace-air` | Reads the KB2040 air station over USB; writes temperature, RH, CO₂ and particles to `data/air.jsonl` every 2 s |
| `analysis/vibmonitor.py` | `furnace-vib` | Reads the Feather's raw vibration stream; every 2 s writes purifier speed, setting, motor hum and filter loading to `data/vib.jsonl`; daily and on-demand raw snapshots |
| `analysis/dashboard_lite.py` | `furnace-dash` | The phone dashboard on port 8502: reads the logs, draws the tiles and charts, runs the snapshot and "What's happening?" buttons |
| `tools/presence.py` | `furnace-presence` | Scans the home network every 5 min; logs device counts and arrivals/departures to `data/presence*.jsonl`. Not shown on the dashboard |

### Run by hand (experiments)
| File | What it does |
|---|---|
| `analysis/logger.py` | Records the **raw** vibration stream (~1.8 GB/day) with keypress labels, for experiments like the A-B-A filter test. Stop `furnace-vib` first |
| `tools/netscan.py` | One-off or repeating network scan with a full device table (laptop or Pi); also maintains the device registry |
| `tools/presence_watch.py` | Live arrivals/departures in a Pi terminal (scan every 30 s), with on-the-spot labeling: `3 Bob` |
| `tools/presence_log.py` | Arrivals (grouped) and departures from the service's log for any time window, with labeling by number |
| `tools/presence_chart.py` | Day timeline: one row per device, bars for when it was on the network (interactive HTML) |

### Analysis (after a run or snapshot)
| File | What it does |
|---|---|
| `analysis/analyze.py` | RMS over time, spectrogram and per-condition spectra for a run or snapshot; prints the strongest peaks |
| `analysis/compare.py` | Before/after comparison around a mark (`m` key) in one run: speed and order amplitudes |
| `analysis/campbell.py` | Campbell diagram (spectrum vs shaft speed) with a virtual tachometer, from spin-ups and coast-downs |
| `analysis/review.py` | **The last 24 h (or any range) on one page:** stacked panels sharing one time axis (temperature/dew point, RH, CO₂, particles, purifier speed, filter loading, people on the network), with event bands and "Joe arrived / left" lines. Interactive HTML |

### Shared modules (imported by the programs above, not run directly)
| File | What it does |
|---|---|
| `analysis/rawformat.py` | The Feather's binary packet format: parser and `.bin` file reader |
| `analysis/features.py` | Desk-fan speed estimate and setting classifier, used by `logger.py` |
| `analysis/events.py` | Records and reads event tags (`data/events.jsonl`) for the dashboard |

### Settings you edit (no code changes needed)
| File | What it controls |
|---|---|
| `analysis/profiles.json` | Machine profiles for `vibmonitor.py`: blade count, speed bands per setting, filter-loading references |
| `analysis/events.json` | The "What's happening?" buttons: events, rooms, choices, auto-end times |

### Archived (`analysis/archive/`, kept for reference, not in use)
| File | Why it's retired |
|---|---|
| `dashboard.py` | Original Streamlit dashboard; replaced by `dashboard_lite.py` (Streamlit breaks behind the phone's Norton VPN) |
| `plot_summary.py` | Plots the peak-summary log from the early on-Feather FFT firmware, which was replaced by raw streaming |
| `notifier.py` | ntfy phone alerts for desk-fan setting changes; the starting point for future air-quality alerts |

To use one again, move it back to `analysis/` (they expect `../data` and the shared modules next to them).

### Other folders
| Path | What's there |
|---|---|
| `air-node/code.py` | The KB2040's CircuitPython program (copy onto the CIRCUITPY drive to update the board) |
| `furnace-node/` | The Feather's firmware (PlatformIO; `src/main.cpp`): raw FIFO streaming at ~3.56 kHz |
| `systemd/` | Service definitions; copy to `/etc/systemd/system/` (see 2a) |
| `RUNBOOK.md`, `README.md` | This runbook and the project overview |

### Data (on the Pi's SSD, `~/furnace/data/`, never in Git)
| File | Written by |
|---|---|
| `air.jsonl` | `airlogger.py` |
| `vib.jsonl`, `snapshots/snap_*.bin` | `vibmonitor.py` |
| `events.jsonl` | dashboard event buttons |
| `presence.jsonl`, `presence_events.jsonl` | `presence.py` |
| `review_*.html`, `presence_*.html` | `review.py`, `presence_chart.py` (download to view) |
| `live.jsonl` | `logger.py` (desk-fan live feed) |
| `run_*.bin` + `run_*_labels.csv` | `logger.py` (raw experiment runs; analysis plots are saved next to them) |

### Private files outside the repo (Pi home folder; never in Git)
| File | What it is |
|---|---|
| `~/.furnace_devices.csv` | Device registry for `presence.py` (the master copy; back it up to the laptop) |
| `~/.furnace_ntfy_topic` | The secret ntfy topic for the (archived) `notifier.py` |

