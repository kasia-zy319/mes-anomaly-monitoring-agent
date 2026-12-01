# Production Anomaly-Monitoring Agent (demo on public data)

A rule-based monitoring agent for a production line. It reads MES data, runs the
process engineers' diagnosis rules, monitors finished-goods quality, and sends
each alert to the team that has to act, with a human confirmation step for
critical alerts.

![Tool-wear warning before a stop](docs/tool_wear_example.png)

This is a public rebuild of an internship project. The original ran on a
factory's internal MES data, which cannot be shared, so this version uses a
public dataset plus simulated MES tables.

## Data

- Sensor and failure data: AI4I 2020 Predictive Maintenance Dataset, UCI Machine
  Learning Repository, CC BY 4.0 (https://doi.org/10.24432/C5HS5C). This is
  itself a synthetic dataset modelled on real industrial data. 10,000 cycles:
  air/process temperature, spindle speed, torque, tool wear, and five labelled
  failure modes.
- Simulated by `src/simulate_mes.py` (fixed seed): timestamps (one cycle every
  10 min, 1 Jul to 8 Sep 2025), three shifts, work orders, units produced,
  machine-reported good units, inspector-verified good units, and a three-day
  reject-counter fault in August for the quality monitor to catch.
- The failure-mode labels are kept in a separate file and used only for
  evaluation. The agent only sees that the machine stopped, not why.

## How it works

```
data/mes/*.csv ──> connector.py ──> agent.py ─────────────> outputs/alerts.csv
 (MES export)     join, clean,     process monitor          outputs/notifications.log
                  derive power,    quality monitor          (optional webhook:
                  strain, tool     router + escalation       WeCom / DingTalk / Teams)
                  life                   ^
                                         |
                              config/rules.yaml  (engineers' rules, thresholds, owners)
```

1. Process monitor. When the MES logs a machine stop, the agent diagnoses the
   likely cause from the critical rules. If no rule matches, the stop goes to
   an on-site engineer, who can add a new rule. Before a stop, warning rules
   raise early alerts (tool near end of life, cooling margin shrinking, strain
   above 85% of the limit, power near the edge of its window).
2. Quality monitor. Flags low inspector-verified yield. It also checks that the
   machine's reject counter agrees with the inspectors, so a broken counter
   does not quietly inflate the good-unit count.
3. Router. Each alert names the responsible team. Quality alerts also go to
   the shift lead on duty. Critical alerts need confirmation on the line and
   escalate to the production manager after 30 minutes. A cooldown stops the
   same rule from repeating on the same tool.

All rules, thresholds and owners live in `config/rules.yaml`, so engineers can
change them without touching the code.

## Run

```
pip install -r requirements.txt
python run.py
python src/make_figures.py   # optional: redraw the figures in docs/
```

Needs Python 3.10+. The replay runs in about a second. To push alerts to a
chat group, set `ALERT_WEBHOOK_URL` to a bot webhook.

## Results of the replay (70 days, 10,000 cycles, 339 machine stops)

| Check | Result |
|---|---|
| Stops with a labelled cause, cause correctly diagnosed | 329 of 330 |
| Stops with no labelled cause in the data (9) | 8 sent to an engineer as "unknown", 1 matched the tool-life rule |
| Stops warned at least once in the 2 h before (by mode) | tool wear 46/46, heat 87/115, overstrain 68/98, power 14/95 |
| Median warning lead time (look-back capped at 2 h) | 60-90 min |
| Early alerts followed by a stop within 2 h | 57% |
| Reject-counter fault detected | 20 min after it started |
| Alerts per day | about 22 (12 preventive, 10 on stops or low yield) |
| Scenario: defect rate if every fully warned stop were prevented | 2.48% -> 1.90% (upper bound) |

![Early-warning coverage by failure type](docs/early_warning_coverage.png)

![Counter fault detection](docs/counter_fault_detection.png)

Read these with care:
- AI4I's failures were generated from rules very close to the diagnosis rules
  here, so the diagnosis accuracy mainly shows that the pipeline works. It
  does not show how hard real diagnosis is.
- The early-warning results are more informative. Tool wear builds up
  steadily, so it can be warned about early. Power failures vary from cycle to
  cycle and are hard to predict.
- The defect-rate scenario assumes every warned stop is prevented by a team
  acting on the alert. It is an upper bound, not a measured result.

## Files

```
config/rules.yaml        rules, thresholds, routing, escalation
src/simulate_mes.py      builds the simulated MES tables
src/connector.py         data interface (swap CSV for a database/API here)
src/agent.py             process monitor, quality monitor, router
src/evaluate.py          replay evaluation
src/make_figures.py      draws the README figures into docs/
run.py                   runs everything, writes outputs/
outputs/                 alerts, notification messages, evaluation tables
```

## License

Code: MIT (see `LICENSE`). Data: the AI4I 2020 dataset in `data/raw/` is by
S. Matzka, UCI Machine Learning Repository, licensed under CC BY 4.0
(https://doi.org/10.24432/C5HS5C). The simulated MES tables in `data/mes/` are
generated by `src/simulate_mes.py`.
