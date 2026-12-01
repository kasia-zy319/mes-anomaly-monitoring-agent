# Production Anomaly-Monitoring Agent (demo on public data)

A monitoring agent for a production line. It reads MES data, checks every
process indicator against the engineers' process parameter limits, runs their
diagnosis rules to find the likely cause when something goes out of range or
the machine stops, and monitors finished-goods output and yield against the
engineers' baselines. Every alert goes to the team that has to act, and
critical alerts need human confirmation on the line.

![Tool-wear warning before a stop](docs/tool_wear_example.png)

This is a public rebuild of an internship project (Production Quality Data
Analyst Intern, 2025). The original ran on a factory's internal MES data, which
cannot be shared, so this version uses a public dataset plus simulated MES
tables. The section "How this maps to the original project" says what is
reproduced and what is not.

## Data

- Sensor and failure data: AI4I 2020 Predictive Maintenance Dataset, UCI Machine
  Learning Repository, CC BY 4.0 (https://doi.org/10.24432/C5HS5C). This is
  itself a synthetic dataset modelled on real industrial data: 10,000 machining
  cycles with air/process temperature, spindle speed, torque, tool wear and five
  labelled failure modes.
- Simulated by `src/simulate_mes.py` (fixed seed): timestamps (one cycle every
  10 min, 1 Jul to 8 Sep 2025), three shifts, work orders, units produced,
  machine-reported good units, inspector-verified good units, a 30-hour line
  slowdown in July and a three-day reject-counter fault in August.
- The failure-mode labels are kept in a separate file and used only for
  evaluation. The agent only sees that the machine stopped, not why.

## How it works

```
data/mes/*.csv ──> connector.py ──> agent.py ─────────────────> outputs/alerts.csv
 (MES export)     join, check,     process monitor               outputs/notifications.log
                  derive power,    quality monitor               (optional webhook:
                  strain, tool     router + escalation            WeCom / DingTalk / Teams)
                  life, yields           ^
                                         |
              config/rules.yaml: process parameter limits, diagnosis rules,
                                 output/yield baselines, owners, escalation
```

1. Process monitor. Every indicator (temperatures, spindle speed, torque, tool
   wear, power, tool strain) is checked against its process parameter limits.
   When one goes out of range, or the MES logs a machine stop, the agent runs
   the diagnosis rules to find the likely cause and notifies the responsible
   team. If no rule matches, the case goes to an on-site engineer, who can add
   a rule.
2. Quality monitor. Combines machine-reported output and yield with the
   inspectors' good-unit counts. When 2-hour output or inspector-verified
   yield falls below the engineers' baseline for the shift, the quality team
   is alerted and asked to inform the shift lead on duty.
3. Router. Each alert names the responsible team. Critical alerts need
   confirmation on the line and escalate to the production manager after
   30 minutes. A cooldown stops the same alert from repeating on the same tool.

All limits, rules, baselines and owners live in `config/rules.yaml`, so
engineers can change them without touching the code.

Example alerts (from `outputs/notifications.log`):

```
[CRITICAL] 2025-07-01 14:20 | WO-0002 | shift B
Finding: Machine stopped; spindle_rpm 2861 rpm above max 2500; torque_nm 4.6 Nm below min 15; power_w 1378 W below min 3500
Likely cause: Spindle power outside the 3500-9000 W operating window
Action: Check load and speed set-points; inspect drive
To: Process engineering
Please confirm on the line.

[CRITICAL] 2025-07-01 14:20 | WO-0002 | shift B
Finding: Inspector-verified yield 61.5% vs baseline 98.5% (machine reported 64.9%; 91 of 148 units good)
Likely cause: Yield below the engineers' baseline for this shift
Action: Hold the batch and check the line
To: Quality team
Please inform Shift lead B (14-22).
Please confirm on the line.
```

## How this maps to the original project

| Original project (CV) | This demo | Note |
|---|---|---|
| Data interface to the factory MES | `src/connector.py` reads MES exports | Reads CSV exports instead of a live MES connection; swapping the source only changes this file |
| Collects machine data from the MES | Machine cycle table with sensor readings and stop flags | Machining sensors from AI4I instead of the hotel-supplies line |
| Checks against the engineers' process parameter limits | `process_parameter_limits` in `rules.yaml` | Limit values are simulated stand-ins |
| Engineers' diagnosis rules, encoded | `process_rules` (critical level) in `rules.yaml` | Rules fit the AI4I failure modes, not the original line |
| Indicator out of range: diagnose likely cause, notify responsible team | Process monitor and router | Same logic |
| Combines machine-reported output and yield with inspection results and good-unit counts | Quality monitor | Inspection records are simulated |
| Output or yield below baseline: quality team alerted, tells shift team | Output and yield checks against per-shift baselines; alert to quality team with the shift lead to inform | Baselines are simulated |
| Human-in-the-loop | Critical alerts need confirmation; escalation after 30 min | Escalation is written into the alert; no live timer in a replay |
| Defect rate fell from 15% to 4% in testing | Not reproduced | Needs the real line, real data and a live test period |
| Built with Codex | This rebuild was written with an AI coding assistant | |

Extensions not in the original project: early warnings before a limit is hit
(warning-level rules), and a check that the machine reject counter agrees with
the inspectors.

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
| Simulated line slowdown detected by the output check | 50 min after it started |
| Simulated reject-counter fault detected (extension) | 10 min after it started |
| Stops warned at least once in the 2 h before (extension) | tool wear 46/46, heat 87/115, overstrain 68/98, power 14/95 |
| Median warning lead time (look-back capped at 2 h) | 60-95 min |
| Alerts per day | about 23 |
| Scenario: defect rate if every fully warned stop were prevented | 2.10% -> 1.82% (upper bound) |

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
config/rules.yaml        limits, diagnosis rules, baselines, routing, escalation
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
