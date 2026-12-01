"""
Build a simulated MES (Manufacturing Execution System) export on top of the
public AI4I 2020 Predictive Maintenance dataset (UCI, CC BY 4.0).

AI4I gives us one row per machine cycle with sensor readings and failure labels.
A real MES also has timestamps, shifts, work orders and quality-inspection
records. Those are always internal to a factory, so we simulate them here with
a fixed random seed. Everything simulated is clearly separated into its own
table so the sensor data stays untouched.

Output (data/mes/):
  machine_cycles.csv  one row per cycle: time, shift, work order, sensor values,
                      machine fault flag (what the MES would log)
  inspection.csv      one row per cycle: units produced (machine counter),
                      machine-reported good units, inspector-verified good
                      units, inspector id
"""
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
RAW = ROOT / "data" / "raw" / "ai4i2020.csv"
OUT = ROOT / "data" / "mes"

SEED = 42
START = pd.Timestamp("2025-07-01 06:00")
CYCLE_MINUTES = 10          # one cycle every 10 minutes -> 10,000 cycles ~ 69 days
# Planned output per 10-minute cycle by shift (night shift runs a little slower)
UNITS_PER_CYCLE = {"A": 500, "B": 500, "C": 470}
# Simulated feeding problem: the line runs at ~80% speed for 30 hours in July
SLOWDOWN = ("2025-07-22 06:00", "2025-07-23 12:00")
WORK_ORDER_SIZE = 48        # cycles per work order (~8 hours)


def shift_of(ts: pd.Timestamp) -> str:
    h = ts.hour
    if 6 <= h < 14:
        return "A"
    if 14 <= h < 22:
        return "B"
    return "C"


def main() -> None:
    rng = np.random.default_rng(SEED)
    raw = pd.read_csv(RAW, encoding="utf-8-sig")

    n = len(raw)
    ts = START + pd.to_timedelta(np.arange(n) * CYCLE_MINUTES, unit="min")

    cycles = pd.DataFrame({
        "cycle_id": raw["UDI"],
        "timestamp": ts,
        "shift": [shift_of(t) for t in ts],
        "work_order": ["WO-%04d" % (i // WORK_ORDER_SIZE + 1) for i in range(n)],
        "product_id": raw["Product ID"],
        "product_grade": raw["Type"],
        "air_temp_k": raw["Air temperature [K]"],
        "process_temp_k": raw["Process temperature [K]"],
        "spindle_rpm": raw["Rotational speed [rpm]"],
        "torque_nm": raw["Torque [Nm]"],
        "tool_wear_min": raw["Tool wear [min]"],
        # MES only knows that the machine stopped with a fault, not why.
        "machine_fault": raw["Machine failure"],
    })

    # Ground-truth failure modes are kept in a separate file, used ONLY for
    # evaluation, never by the agent.
    truth = raw[["UDI", "TWF", "HDF", "PWF", "OSF", "RNF"]].rename(columns={"UDI": "cycle_id"})

    # ---- Simulated output and inspection records ---------------------------
    shift = cycles["shift"]
    planned = shift.map(UNITS_PER_CYCLE).to_numpy()
    units = planned * rng.uniform(0.97, 1.03, size=n)
    # A machine stop loses part of the cycle's output
    units = np.where(cycles["machine_fault"] == 1, units * rng.uniform(0.3, 0.7, size=n), units)
    slow = (cycles["timestamp"] >= SLOWDOWN[0]) & (cycles["timestamp"] < SLOWDOWN[1])
    units = np.where(slow, units * 0.8, units)
    units = np.round(units).astype(int)

    # Normal cycles: ~1.5% defects (night shift ~2%). Faulty cycles: 20-40%.
    base_rate = np.where(shift == "C", rng.beta(4, 200, size=n), rng.beta(3, 200, size=n))
    fault_rate = rng.uniform(0.20, 0.40, size=n)
    defect_rate = np.where(cycles["machine_fault"] == 1, fault_rate, base_rate)
    defects = rng.binomial(units, defect_rate)
    inspected_good = units - defects

    # The machine's own counter misses part of the defects (it only catches the
    # obvious ones), so machine-reported good >= inspected good.
    catch = rng.uniform(0.85, 1.0, size=n)
    machine_reported_good = units - np.round(defects * catch).astype(int)

    # Simulated counter fault: for 3 days in August the machine counter stops
    # subtracting rejects. The quality monitor should flag this mismatch.
    drift = (cycles["timestamp"] >= "2025-08-12 06:00") & (cycles["timestamp"] < "2025-08-15 06:00")
    machine_reported_good = np.where(drift, units - np.round(defects * 0.2).astype(int),
                                     machine_reported_good)

    inspection = pd.DataFrame({
        "cycle_id": cycles["cycle_id"],
        "units_produced": units,
        "machine_reported_good": machine_reported_good,
        "inspected_good": inspected_good,
        "inspector_id": rng.choice(["QC-01", "QC-02", "QC-03", "QC-04"], size=n),
    })

    OUT.mkdir(parents=True, exist_ok=True)
    cycles.to_csv(OUT / "machine_cycles.csv", index=False)
    inspection.to_csv(OUT / "inspection.csv", index=False)
    truth.to_csv(OUT / "ground_truth_failure_modes.csv", index=False)
    print(f"Wrote {n} cycles from {ts[0]} to {ts[-1]} into {OUT}")


if __name__ == "__main__":
    main()
