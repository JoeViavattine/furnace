# Air station for the Adafruit KB2040 (CircuitPython).
# Reads whichever STEMMA QT sensors are plugged in and prints one JSON line
# every few seconds over USB:
#   SHT45     temperature + humidity           (address 0x44)
#   SCD-41    CO2 (+ its own temp/humidity)    (address 0x62)
#   PMSA003I  particle counts / PM2.5          (address 0x12)
# Plug in more sensors later: they're detected at start-up, no code change needed
# (press the KB2040's reset button, or unplug/replug, after adding one).
#
# Libraries needed in CIRCUITPY/lib (from the CircuitPython library bundle):
#   adafruit_bus_device/   adafruit_sht4x.mpy   adafruit_scd4x.mpy   adafruit_pm25/

import json
import time

import board
import digitalio
import microcontroller

INTERVAL_S = 2.0
ALTITUDE_M = 276            # Vadnais Heights, MN - corrects the SCD-41's CO2 reading
FAILS_BEFORE_RESET = 15     # every sensor failing this many cycles in a row (~30 s) -> reboot


def unstick_i2c():
    """Free a sensor left holding the data line low (e.g. after a glitch mid-transfer):
    pulse the clock line up to 9 times until the sensor lets go - the standard I2C recovery."""
    sda = digitalio.DigitalInOut(board.SDA)
    sda.direction = digitalio.Direction.INPUT
    scl = digitalio.DigitalInOut(board.SCL)
    scl.switch_to_output(value=True, drive_mode=digitalio.DriveMode.OPEN_DRAIN)
    for _ in range(9):
        if sda.value:                     # line released - bus is free
            break
        scl.value = False
        time.sleep(0.0001)
        scl.value = True
        time.sleep(0.0001)
    scl.deinit()
    sda.deinit()


unstick_i2c()
i2c = board.STEMMA_I2C()

sht = scd = pm = None
try:
    import adafruit_sht4x
    sht = adafruit_sht4x.SHT4x(i2c)
    sht.mode = adafruit_sht4x.Mode.NOHEAT_HIGHPRECISION
except Exception:
    sht = None
try:
    import adafruit_scd4x
    scd = adafruit_scd4x.SCD4X(i2c)
    scd.stop_periodic_measurement()        # settings can only change while idle
    scd.altitude = ALTITUDE_M              # pressure compensation for CO2
    scd.start_periodic_measurement()       # new reading every ~5 s
except Exception:
    scd = None
try:
    from adafruit_pm25.i2c import PM25_I2C
    pm = PM25_I2C(i2c, None)
except Exception:
    pm = None

print(json.dumps({"hello": "air-node", "sensors": {
    "sht45": sht is not None, "scd41": scd is not None, "pmsa003i": pm is not None}}))

last_scd = {}
fails = 0
while True:
    row = {"ms": time.monotonic_ns() // 1_000_000}
    if sht:
        try:
            t, rh = sht.measurements
            row["temp_c"] = round(t, 2)
            row["rh_pct"] = round(rh, 1)
        except Exception as e:
            row["sht_err"] = str(e)
    if scd:
        try:
            if scd.data_ready:
                last_scd = {"co2_ppm": scd.CO2,
                            "scd_temp_c": round(scd.temperature, 2),
                            "scd_rh_pct": round(scd.relative_humidity, 1)}
            row.update(last_scd)
        except Exception as e:
            row["scd_err"] = str(e)
    if pm:
        try:
            d = pm.read()
            row["pm1"] = d["pm10 env"]
            row["pm25"] = d["pm25 env"]
            row["pm10"] = d["pm100 env"]
            row["n03"] = d["particles 03um"]       # particles >0.3 um per 0.1 L
        except Exception as e:
            row["pm_err"] = str(e)
    print(json.dumps(row))

    # Self-recovery: if every sensor that was found is failing, the I2C bus is probably
    # stuck. After ~30 s of that, reboot the board (the Pi's airlogger reconnects on its own).
    found = [x for x in (sht, scd, pm) if x]
    errs = sum(k.endswith("_err") for k in row)
    fails = fails + 1 if found and errs == len(found) else 0
    if fails >= FAILS_BEFORE_RESET:
        print(json.dumps({"event": "i2c_stuck_reset"}))
        time.sleep(0.5)
        microcontroller.reset()

    time.sleep(INTERVAL_S)
