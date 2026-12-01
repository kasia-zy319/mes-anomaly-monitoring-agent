"""
Production monitoring agent.

Replays MES cycles in time order, as if they arrived live, and for each cycle:
  1. Process monitor  - runs the engineers' rules; on a machine fault it
                        diagnoses the likely cause, otherwise it raises early
                        warnings when an indicator is drifting out of range.
  2. Quality monitor  - checks inspector-verified yield and whether the machine
                        counter agrees with the inspectors.
  3. Router           - decides who is notified (team + shift lead), whether a
                        human must confirm, and who it escalates to.
"""
import json
import os
import urllib.request
from collections import deque
from pathlib import Path

import pandas as pd
import yaml

ROOT = Path(__file__).resolve().parents[1]


def load_config(path=ROOT / "config" / "rules.yaml") -> dict:
    with open(path, encoding="utf-8") as f:
        return yaml.safe_load(f)


def evaluate_rules(df: pd.DataFrame, rules: list) -> pd.DataFrame:
    """Return one boolean column per rule id."""
    return pd.DataFrame({r["id"]: df.eval(r["condition"]).astype(bool) for r in rules},
                        index=df.index)


class Agent:
    def __init__(self, cfg: dict):
        self.cfg = cfg
        self.rules = {r["id"]: r for r in cfg["process_rules"]}
        self.teams = cfg["routing"]["teams"]
        self.shift_leads = cfg["routing"]["shift_leads"]
        self.esc = cfg["routing"]["escalation"]
        self.cooldown = cfg["alerting"]["cooldown_cycles"]
        self.q = cfg["quality_rules"]
        self.webhook = os.environ.get("ALERT_WEBHOOK_URL")   # e.g. WeCom / DingTalk / Teams bot
        self.alerts = []
        self._last_fired = {}       # (rule_id, tool_life_id) -> cycle index
        self._gaps = deque(maxlen=self.q["mismatch_window"])
        self._mismatch_open = False

    # ------------------------------------------------------------------ helpers
    def _cooling_down(self, key, i) -> bool:
        last = self._last_fired.get(key)
        return last is not None and i - last < self.cooldown

    def _emit(self, row, kind, level, rule_ids, cause, action, owners):
        notify = [self.teams[o] for o in owners]
        if kind.startswith("quality"):
            notify.append(self.shift_leads[row["shift"]])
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
            "likely_cause": cause,
            "action": action,
            "notify": "; ".join(dict.fromkeys(notify)),
            "requires_confirmation": critical,
            "escalate_to": f"{self.esc['to']} after {self.esc['after_minutes']} min" if critical else "",
        }
        alert["message"] = (
            f"[{level.upper()}] {row['timestamp']:%Y-%m-%d %H:%M} | {row['work_order']} | shift {row['shift']}\n"
            f"Likely cause: {cause}\nAction: {action}\nTo: {alert['notify']}"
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

    # ------------------------------------------------------------------ monitors
    def process_monitor(self, i, row, hits):
        matched = [rid for rid, hit in hits.items() if hit]
        crit = [r for r in matched if self.rules[r]["level"] == "critical"]
        warn = [r for r in matched if self.rules[r]["level"] == "warning"]

        if row["machine_fault"] == 1:
            # Diagnosis: the MES logged a stop; explain it with the critical rules.
            if crit:
                rules = [self.rules[r] for r in crit]
                self._emit(row, "process_fault_diagnosis", "critical", crit,
                           " | ".join(r["likely_cause"] for r in rules),
                           " | ".join(r["action"] for r in rules),
                           [r["owner"] for r in rules])
            else:
                self._emit(row, "process_fault_diagnosis", "critical", [],
                           "No rule matches this stop - cause unknown",
                           "On-site engineer to inspect and add a rule if a new pattern is found",
                           ["process_engineering"])
            return

        # No fault yet: preventive alerts (critical risk first, then warnings)
        for rid in crit + warn:
            key = (rid, row["tool_life_id"])
            if self._cooling_down(key, i):
                continue
            r = self.rules[rid]
            kind = "process_risk" if r["level"] == "critical" else "process_warning"
            self._emit(row, kind, r["level"], [rid], r["likely_cause"], r["action"], [r["owner"]])
            self._last_fired[key] = i

    def quality_monitor(self, row):
        y = row["yield_rate"]
        if y < self.q["yield_critical"]:
            self._emit(row, "quality_yield", "critical", ["YIELD_CRIT"],
                       f"Inspector-verified yield {y:.1%} below {self.q['yield_critical']:.0%}",
                       "Hold the batch; shift team to check the line", ["quality"])
        elif y < self.q["yield_warning"]:
            self._emit(row, "quality_yield", "warning", ["YIELD_WARN"],
                       f"Inspector-verified yield {y:.1%} below {self.q['yield_warning']:.0%}",
                       "Quality team to sample the next batch", ["quality"])

        # Machine counter vs inspectors: share of inspector-found defects the
        # machine also counted, over a rolling window. Flag once per episode.
        self._gaps.append((row["machine_rejects"], row["inspected_defects"]))
        full = len(self._gaps) == self._gaps.maxlen
        found = sum(d for _, d in self._gaps)
        capture = sum(m for m, _ in self._gaps) / found if found else 1.0
        if full and capture < self.q["min_capture_ratio"]:
            if not self._mismatch_open:
                self._emit(row, "quality_count_mismatch", "warning", ["COUNT_MISMATCH"],
                           f"Machine counted only {capture:.0%} of the defects inspectors found "
                           f"over the last {len(self._gaps)} cycles (reject counter fault?)",
                           "Check the machine reject counter; use inspector counts until fixed",
                           ["quality", "mes_admin"])
                self._mismatch_open = True
        elif full:
            self._mismatch_open = False

    # ------------------------------------------------------------------ run
    def run(self, df: pd.DataFrame) -> pd.DataFrame:
        hits = evaluate_rules(df, self.cfg["process_rules"])
        for i, row in df.iterrows():
            self.process_monitor(i, row, hits.loc[i])
            self.quality_monitor(row)
        return pd.DataFrame(self.alerts)
