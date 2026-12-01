"""
Replay evaluation. Uses the AI4I ground-truth failure modes, which the agent
never sees, to check:
  1. Diagnosis  - when the machine stopped, did the agent name the right cause?
  2. Early warning - was the responsible team warned before the stop, and how early?
  3. Alert load - how many alerts per day, and how many warnings were followed by a stop?
  4. Scenario   - defect rate if the early-warned stops had been prevented
                  (an upper bound, not a measured result).
"""
import pandas as pd

MODE_TO_FAMILY = {"TWF": "tool_wear", "HDF": "heat", "PWF": "power", "OSF": "strain"}
LOOKBACK = 12   # cycles = 2 hours


def evaluate(df: pd.DataFrame, alerts: pd.DataFrame, truth: pd.DataFrame, cfg: dict) -> dict:
    fam_of_rule = {r["id"]: r["family"] for r in cfg["process_rules"]}
    df = df.merge(truth, on="cycle_id")
    idx_of_cycle = pd.Series(df.index, index=df["cycle_id"])

    al = alerts.copy()
    al["families"] = al["rule_ids"].fillna("").apply(
        lambda s: {fam_of_rule[r] for r in s.split(",") if r in fam_of_rule})
    al["idx"] = al["cycle_id"].map(idx_of_cycle)

    # ---- 1. Diagnosis on fault cycles ---------------------------------------
    diag = al[al["kind"] == "process_fault_diagnosis"].set_index("cycle_id")
    faults = df[df["machine_fault"] == 1]
    diag_rows = []
    for _, f in faults.iterrows():
        true_modes = [m for m in ["TWF", "HDF", "PWF", "OSF", "RNF"] if f[m] == 1]
        true_fams = {MODE_TO_FAMILY[m] for m in true_modes if m in MODE_TO_FAMILY}
        pred = diag.loc[f["cycle_id"], "families"] if f["cycle_id"] in diag.index else set()
        if not true_modes:
            outcome = "no mode labelled"
        elif not true_fams:          # random failure only
            outcome = "correct" if not pred else "wrong"
        else:
            outcome = "correct" if pred & true_fams else ("unexplained" if not pred else "wrong")
        diag_rows.append({"cycle_id": f["cycle_id"], "modes": "+".join(true_modes) or "none",
                          "outcome": outcome})
    diag_df = pd.DataFrame(diag_rows)

    # ---- 2. Early warning before each fault ---------------------------------
    pre = al[al["kind"].isin(["process_warning", "process_out_of_range"])]
    ew_rows = []
    for _, f in faults.iterrows():
        i = idx_of_cycle[f["cycle_id"]]
        for m, fam in MODE_TO_FAMILY.items():
            if f[m] != 1:
                continue
            window = pre[(pre["idx"] >= i - LOOKBACK) & (pre["idx"] < i)]
            window = window[window["families"].apply(lambda s: fam in s)]
            lead = (i - window["idx"].min()) * 10 if len(window) else None
            ew_rows.append({"cycle_id": f["cycle_id"], "mode": m, "warned": len(window) > 0,
                            "lead_minutes": lead})
    ew = pd.DataFrame(ew_rows)

    # ---- 3. Alert load and warning precision --------------------------------
    days = (df["timestamp"].max() - df["timestamp"].min()).days + 1
    fault_idx = set(df.index[df["machine_fault"] == 1])
    followed = pre["idx"].apply(lambda i: any(j in fault_idx for j in range(i + 1, i + LOOKBACK + 1)))

    # ---- 4. Scenario: prevented stops ---------------------------------------
    prevented = set(ew.loc[ew["warned"], "cycle_id"])
    # A stop counts as preventable only if every labelled mode was warned
    for cid, g in ew.groupby("cycle_id"):
        if not g["warned"].all():
            prevented.discard(cid)
    normal = df[df["machine_fault"] == 0]
    normal_rate = 1 - normal["inspected_good"].sum() / normal["units_produced"].sum()
    actual_defects = df["inspected_defects"].sum()
    prev_rows = df[df["cycle_id"].isin(prevented)]
    scenario_defects = actual_defects - prev_rows["inspected_defects"].sum() \
        + prev_rows["units_produced"].sum() * normal_rate
    total_units = df["units_produced"].sum()

    # ---- 5. Output and counter episodes (simulated) -------------------------
    def first_alert(kind, start):
        a = alerts[(alerts["kind"] == kind) & (pd.to_datetime(alerts["timestamp"]) >= start)]
        return pd.to_datetime(a["timestamp"]).min() if len(a) else None

    slow_start = pd.Timestamp("2025-07-22 06:00")
    slow_alert = first_alert("quality_output", slow_start)
    cnt_start = pd.Timestamp("2025-08-12 06:00")
    cnt_alert = first_alert("quality_count_mismatch", cnt_start)

    return {
        "slowdown_detected_after_min": (slow_alert - slow_start).seconds // 60 if slow_alert is not None else None,
        "counter_fault_detected_after_min": (cnt_alert - cnt_start).seconds // 60 if cnt_alert is not None else None,
        "period": f"{df['timestamp'].min():%Y-%m-%d} to {df['timestamp'].max():%Y-%m-%d}",
        "days": days,
        "cycles": len(df),
        "faults": len(faults),
        "diagnosis": diag_df,
        "diagnosis_summary": diag_df.groupby(["modes", "outcome"]).size().unstack(fill_value=0),
        "early_warning": ew,
        "early_warning_summary": ew.groupby("mode").agg(
            stops=("warned", "size"), warned=("warned", "sum"),
            median_lead_min=("lead_minutes", "median")),
        "alerts_per_day": alerts.groupby(["kind", "level"]).size().div(days).round(1),
        "warning_precision": float(followed.mean()) if len(followed) else float("nan"),
        "defect_rate_actual": actual_defects / total_units,
        "defect_rate_scenario": scenario_defects / total_units,
        "stops_prevented_scenario": len(prevented),
    }
