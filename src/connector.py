"""
Data interface to the MES.

In the factory this module would query the MES database (read-only account) or
its API. Here it reads the CSV exports in data/mes/. The rest of the code only
calls load_cycles(), so swapping the source later means changing this file only.
"""
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
MES = ROOT / "data" / "mes"


def load_cycles(strain_limits: dict) -> pd.DataFrame:
    cycles = pd.read_csv(MES / "machine_cycles.csv", parse_dates=["timestamp"])
    insp = pd.read_csv(MES / "inspection.csv")

    df = cycles.merge(insp, on="cycle_id", how="left", validate="one_to_one")
    df = df.sort_values("timestamp").reset_index(drop=True)

    # Basic data checks a real MES feed needs
    missing = df[["air_temp_k", "process_temp_k", "spindle_rpm", "torque_nm",
                  "tool_wear_min", "inspected_good"]].isna().sum().sum()
    if missing:
        raise ValueError(f"{missing} missing values in MES feed")

    # Derived indicators the engineers' rules are written in
    df["temp_diff_k"] = df["process_temp_k"] - df["air_temp_k"]
    df["power_w"] = df["torque_nm"] * df["spindle_rpm"] * 2 * np.pi / 60
    df["strain_limit"] = df["product_grade"].map(strain_limits)
    df["strain_ratio"] = df["tool_wear_min"] * df["torque_nm"] / df["strain_limit"]

    # A drop in tool wear means the tool was changed -> new tool life
    df["tool_life_id"] = (df["tool_wear_min"].diff() < 0).cumsum()

    # Quality indicators
    df["machine_yield"] = df["machine_reported_good"] / df["units_produced"]
    df["yield_rate"] = df["inspected_good"] / df["units_produced"]      # inspector-verified
    df["machine_rejects"] = df["units_produced"] - df["machine_reported_good"]
    df["inspected_defects"] = df["units_produced"] - df["inspected_good"]
    return df
