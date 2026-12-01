"""
Production monitoring agent.

Replays MES cycles in time order, as if they arrived live, and for each cycle:

  1. Process monitor - checks every process indicator against the engineers'
     process parameter limits. When an indicator goes out of range, or the
     machine stops, it runs the engineers' diagnosis rules to find the likely
     cause and notifies the responsible team.
     (Extension: warning-level rules raise early warnings before a limit is hit.)

  2. Quality monitor - combines machine-reported output and yield with the
     inspectors' results and good-unit counts. When output or inspector-verified
     yield falls below the engineers' baseline for the shift, the quality team
     is alerted and asked to tell the shift team.
     (Extension: checks that the machine reject counter agrees with inspectors.)

  3. Router - every alert names the team that acts; critical alerts need
     confirmation on the line and escalate if nobody confirms.
"""
import json
import os
import urllib.request
from collections import deque
from pathlib import Path

import pandas as pd
import yaml

ROOT = Path(__file__).resolve().parents[1]

UNITS = {"air_temp_k": "K", "process_temp_k": "K", "spindle_rpm": "rpm", "torque_nm": "Nm",
         "tool_wear_min": "min", "power_w": "W", "strain_ratio": "x limit"}


def load_config(path=ROOT / "config" / "rules.yaml") -> dict:
    with open(path, encoding="utf-8") as f:
        return yaml.safe_load(f)


def evaluate_rules(df: pd.DataFrame, rules: list) -> pd.DataFrame:
    """Return one boolean column per rule id."""
    return pd.DataFrame({r["id"]: df.eval(r["condition"]).astype(bool) for r in rules},
                        index=df.index)


def limits_for(cfg: dict, grade: str) -> dict:
    lim = {k: dict(v) for k, v in cfg["process_parameter_limits"]["default"].items()}
    for k, v in cfg["process_parameter_limits"].get(grade, {}).items():
        lim.setdefault(k, {}).update(v)
    return lim


def out_of_range(row, limits: dict) -> list:
    """Indicators outside their limits, as readable strings."""
    out = []
    for name, lim in limits.items():
        v = row[name]
        if "min" in lim and v < lim["min"]:
            out.append(f"{name} {v:.4g} {UNITS.get(name, '')} below min {lim['min']}")
        elif "max" in lim and v > lim["max"]:
            out.append(f"{name} {v:.4g} {UNITS.get(name, '')} above max {lim['max']}")
    return out


class Agent:
    def __init__(self, cfg: dict):
        self.cfg = cfg
        self.rules = {r["id"]: r for r in cfg["process_rules"]}
        self.limits = {g: limits_for(cfg, g) for g in cfg["strain_limit_by_grade"]}
        self.teams = cfg["routing"]["teams"]
        self.shift_leads = cfg["routing"]["shift_leads"]
        self.esc = cfg["routing"]["escalation"]
        self.cooldown = cfg["alerting"]["cooldown_cycles"]
        self.q = cfg["quality_rules"]
        self.webhook = os.environ.get("ALERT_WEBHOOK_URL")   # e.g. WeCom / DingTalk / Teams bot
        self.alerts = []
        self._last_fired = {}                                 # alert key -> cycle index
        self._output = deque(maxlen=self.q["output_window"])
        self._output_open = False
        self._gaps = deque(maxlen=self.q["mismatch_window"])
        self._mismatch_open = False

    # ------------------------------------------------------------------ helpers
    def _cooling_down(self, key, i) -> bool:
        last = self._last_fired.get(key)
        return last is not None and i - last < self.cooldown

    def _emit(self, row, kind, level, rule_ids, finding, cause, action, owners, inform=""):
        notify = "; ".join(dict.fromkeys(self.teams[o] for o in owners))
        critical = level == "critical"
        alert = {
            "alert_id": len(self.alerts) + 1,
            "timestamp": row["timestamp"],
            "cycle_id": int(row["cycle_id"]),
            "shift": row["shift"],
            "work_order": row["work_order"],
            "kind": kind,
            "level": level,
            "rule_ids": ",".join(rule_ids),
            "finding": finding,
            "likely_cause": cause,
            "action": action,
            "notify": notify,
            "inform": inform,
            "requires_confirmation": critical,
            "escalate_to": f"{self.esc['to']} after {self.esc['after_minutes']} min" if critical else "",
        }
        alert["message"] = (
            f"[{level.upper()}] {row['timestamp']:%Y-%m-%d %H:%M} | {row['work_order']} | shift {row['shift']}\n"
            f"Finding: {finding}\nLikely cause: {cause}\nAction: {action}\nTo: {notify}"
            + (f"\nPlease inform {inform}." if inform else "")
            + ("\nPlease confirm on the line." if critical else "")
        )
        self.alerts.append(alert)
        if self.webhook:
            self._post(alert["message"])

    def _post(self, text):
        body = json.dumps({"msgtype": "text", "text": {"content": text}}).encode()
        req = urllib.request.Request(self.webhook, data=body,
                                     headers={"Content-Type": "application/json"})
        urllib.request.urlopen(req, timeout=5)

    # ------------------------------------------------------------------ process
    def process_monitor(self, i, row, hits):
        matched = [rid for rid, hit in hits.items() if hit]
        diag = [r for r in matched if self.rules[r]["level"] == "critical"]
        warn = [r for r in matched if self.rules[r]["level"] == "warning"]
        broken = out_of_range(row, self.limits[row["product_grade"]])
        stopped = row["machine_fault"] == 1

        if stopped or broken:
            key = ("limits", tuple(sorted(diag)) or tuple(b.split()[0] for b in broken),
                   row["tool_life_id"])
            finding = ("Machine stopped" + ("; " if broken else "") if stopped else "") + "; ".join(broken)
            if diag:
                rules = [self.rules[r] for r in diag]
                cause = " | ".join(r["likely_cause"] for r in rules)
                action = " | ".join(r["action"] for r in rules)
                owners = [r["owner"] for r in rules]
            else:
                cause = "No diagnosis rule matches - cause unknown"
                action = "On-site engineer to inspect and add a rule if a new pattern is found"
                owners = ["process_engineering"]
            kind = "process_fault_diagnosis" if stopped else "process_out_of_range"
            if stopped or not self._cooling_down(key, i):
                self._emit(row, kind, "critical", diag, finding, cause, action, owners)
                self._last_fired[key] = i
            if stopped:
                return

        # Extension: early warnings for indicators still inside their limits
        covered = {self.rules[r]["family"] for r in diag}
        for rid in warn:
            if self.rules[rid]["family"] in covered:
                continue
            key = (rid, row["tool_life_id"])
            if self._cooling_down(key, i):
                continue
            r = self.rules[rid]
            self._emit(row, "process_warning", "warning", [rid], "Indicator approaching its limit",
                       r["likely_cause"], r["action"], [r["owner"]])
            self._last_fired[key] = i

    # ------------------------------------------------------------------ quality
    def quality_monitor(self, row):
        shift = row["shift"]
        inform = self.shift_leads[shift]

        # Yield: inspector-verified yield vs the shift's baseline, shown next to
        # what the machine reported
        base = self.q["yield_baseline"][shift]
        y, my = row["yield_rate"], row["machine_yield"]
        level = ("critical" if y < base - self.q["yield_critical_drop"]
                 else "warning" if y < base - self.q["yield_warning_drop"] else None)
        if level:
            self._emit(row, "quality_yield", level, ["YIELD_" + level[:4].upper()],
                       f"Inspector-verified yield {y:.1%} vs baseline {base:.1%} "
                       f"(machine reported {my:.1%}; {row['inspected_good']} of "
                       f"{row['units_produced']} units good)",
                       "Yield below the engineers' baseline for this shift",
                       "Hold the batch and check the line" if level == "critical"
                       else "Sample the next batch",
                       ["quality"], inform)

        # Output: machine-reported output over the last 2 hours vs the shift baseline
        self._output.append((row["units_produced"], self.q["output_baseline_per_cycle"][shift],
                             row["machine_fault"]))
        if len(self._output) == self._output.maxlen:
            made = sum(u for u, _, _ in self._output)
            planned = sum(b for _, b, _ in self._output)
            stops = sum(f for _, _, f in self._output)
            if made < planned * self.q["output_alert_below"]:
                if not self._output_open:
                    self._emit(row, "quality_output", "warning", ["OUTPUT_LOW"],
                               f"Output {made} units in the last 2 hours vs baseline {planned} "
                               f"({made / planned:.0%})",
                               (f"{stops} machine stop(s) in the window cost output" if stops
                                else "Line running slow with no machine stop logged"),
                               "Check line speed, material feed and stoppages",
                               ["quality"], inform)
                    self._output_open = True
            elif made >= planned * self.q["output_recover_above"]:
                self._output_open = False

        # Extension: machine reject counter vs inspectors, rolling window
        self._gaps.append((row["machine_rejects"], row["inspected_defects"]))
        if len(self._gaps) == self._gaps.maxlen:
            found = sum(d for _, d in self._gaps)
            capture = sum(m for m, _ in self._gaps) / found if found else 1.0
            if capture < self.q["min_capture_ratio"]:
                if not self._mismatch_open:
                    self._emit(row, "quality_count_mismatch", "warning", ["COUNT_MISMATCH"],
                               f"Machine counted only {capture:.0%} of the defects inspectors "
                               f"found over the last {len(self._gaps)} cycles",
                               "Machine reject counter may be faulty",
                               "Check the reject counter; use inspector counts until fixed",
                               ["quality", "mes_admin"], inform)
                    self._mismatch_open = True
            else:
                self._mismatch_open = False

    # ------------------------------------------------------------------ run
    def run(self, df: pd.DataFrame) -> pd.DataFrame:
        hits = evaluate_rules(df, self.cfg["process_rules"])
        for i, row in df.iterrows():
            self.process_monitor(i, row, hits.loc[i])
            self.quality_monitor(row)
        return pd.DataFrame(self.alerts)
