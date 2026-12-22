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

Secrets are not in the repo: SSH keys are in `C:\Users\joevi\.ssh\`, and the
ntfy topic is in `~/.furnace_ntfy_topic` on the Pi.

## 1. Log in to the Pi

Login uses the SSH key on the laptop, so no password is needed. The Pi
password is still needed for `sudo`.

- **VS Code (preferred):** Remote Explorer → `furnacehub` → connect. The
  bottom-left corner shows **SSH: furnacehub**. Then File → Open Folder →
  `/home/viavattine/furnace`.
- **PowerShell:** `ssh furnacehub`

Then, in each new Pi terminal:
```bash
cd ~/furnace && git pull
source ~/furnace/.venv/bin/activate      # prompt gains (.venv)
```

### Which terminal am I in?
| Prompt | Machine |
|---|---|
| `PS C:\...>` | **Laptop** (PowerShell). Linux commands like `&&`, `source`, `ls /dev/...` fail here |
| `viavattine@furnacehub:~ $` | **Pi** |

- In a VS Code window showing **SSH: furnacehub** in the bottom-left corner,
  every new terminal (**+**) opens on the Pi.
- If a terminal opened on the laptop by mistake, type `ssh furnacehub` in it.

## 2. Run things (on the Pi)

Each program runs in its own Pi terminal. Activate the venv first and
`cd ~/furnace/analysis`.

| Program | Command | Needs |
|---|---|---|
| Vibration logger | `python logger.py --name short_tag` | Feather plugged in |
| Air logger | `python airlogger.py` | KB2040 plugged in |
| Phone dashboard | `python dashboard_lite.py` | either logger running |
| Phone alerts (ntfy) | `python notifier.py` (`--test` sends one test alert) | logger.py running |

- **Vibration logger keys:** `0` off · `1` low · `2` medium · `3` high ·
  `4` oscillate · `c` coastdown · `m` mark · `q` quit
- **Stop anything else:** Ctrl+C.
- **Note:** programs stop when their terminal closes or the laptop sleeps.
  For long runs, use tmux, or set up systemd services (not done yet).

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
3. **Commit and push:**
   ```powershell
   git add .
   git commit -m "Short description of the change"
   git push
   ```
4. **Pull on the Pi**, then restart whatever program changed (Ctrl+C, then
   run it again):
   ```bash
   cd ~/furnace && git pull
   ```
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
4. The dashboard shows CO₂ automatically once the SCD-41 reports. Other new
   sensors need a dashboard code change (section 3).

Check first that the PMSA003I's fan has the 5 V power it needs.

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

## 6. Troubleshooting

| Symptom | Likely cause / fix |
|---|---|
| `'&&' is not a valid statement separator` | You're in PowerShell, not on the Pi. Run `ssh furnacehub` |
| `No module named serial` / `numpy` | venv not active: `source ~/furnace/.venv/bin/activate` |
| `ls /dev/ttyACM*`: no such file | Board not plugged into the Pi (or charge-only cable). Check `lsusb` |
| logger.py can't pick a port | Run with `--port /dev/ttyACM0` (the Feather) |
| Dashboard "No new data" warning | That logger isn't running, or its terminal closed |
| Dashboard won't load on the phone | Phone not on home Wi-Fi, or `dashboard_lite.py` not running |
| Streamlit dashboard stuck loading on the iPhone | Norton Safe Web's VPN breaks it. Use `dashboard_lite.py` |
| KB2040 won't show RPI-RP2 | Charge-only cable, or BOOT not held while plugging in |
| Edited `code.py` but nothing changed | File saved as `code (1).py`. Rename it to exactly `code.py` |
