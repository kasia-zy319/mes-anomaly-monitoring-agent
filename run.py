"""
Run the whole pipeline:
  python run.py            simulate MES tables, run the agent, evaluate
Outputs go to outputs/.
"""
import json
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "src"))

import simulate_mes                                   # noqa: E402
from agent import Agent, load_config                  # noqa: E402
from connector import load_cycles                     # noqa: E402
from evaluate import evaluate                         # noqa: E402

OUT = ROOT / "outputs"


def main():
    simulate_mes.main()
    cfg = load_config()
    df = load_cycles(cfg["strain_limit_by_grade"])
    alerts = Agent(cfg).run(df)
    truth = pd.read_csv(ROOT / "data" / "mes" / "ground_truth_failure_modes.csv")
    res = evaluate(df, alerts, truth, cfg)

    OUT.mkdir(exist_ok=True)
    alerts.to_csv(OUT / "alerts.csv", index=False)
    with open(OUT / "notifications.log", "w", encoding="utf-8") as f:
        f.write("\n\n".join(alerts["message"]))
    res["diagnosis"].to_csv(OUT / "diagnosis_check.csv", index=False)
    res["early_warning"].to_csv(OUT / "early_warning_check.csv", index=False)

    # Daily series for the dashboard
    daily = df.assign(day=df["timestamp"].dt.date).groupby("day").agg(
        units=("units_produced", "sum"), defects=("inspected_defects", "sum"),
        stops=("machine_fault", "sum")).reset_index()
    daily["defect_rate"] = daily["defects"] / daily["units"]
    a_daily = alerts.assign(day=pd.to_datetime(alerts["timestamp"]).dt.date) \
        .pivot_table(index="day", columns="level", values="alert_id", aggfunc="count", fill_value=0)
    daily = daily.merge(a_daily, on="day", how="left").fillna(0)
    daily.to_csv(OUT / "daily_summary.csv", index=False)

    summary = {k: res[k] for k in ["period", "days", "cycles", "faults", "warning_precision",
                                   "defect_rate_actual", "defect_rate_scenario",
                                   "stops_prevented_scenario", "slowdown_detected_after_min",
                                   "counter_fault_detected_after_min"]}
    summary["total_alerts"] = len(alerts)
    with open(OUT / "summary.json", "w") as f:
        json.dump(summary, f, indent=2, default=str)

    print("\n== Summary ==")
    for k, v in summary.items():
        print(f"{k:28s} {v}")
    print("\n== Diagnosis on machine stops ==\n", res["diagnosis_summary"])
    print("\n== Early warning (2 h look-back) ==\n", res["early_warning_summary"])
    print("\n== Alerts per day ==\n", res["alerts_per_day"])


if __name__ == "__main__":
    main()
