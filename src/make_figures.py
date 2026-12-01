"""Draw the README figures from the outputs of run.py into docs/."""
import sys
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.dates as mdates
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from agent import load_config          # noqa: E402
from connector import load_cycles      # noqa: E402

DOCS = ROOT / "docs"
TEXT, TEXT2, GRID, SURFACE = "#191919", "#666666", "#e6e6e6", "#ffffff"
BLUE, ORANGE = "#257de0", "#f47230"
WARN, CRIT = "#fbb315", "#dc3c3d"

plt.rcParams.update({
    "font.size": 11, "text.color": TEXT, "axes.labelcolor": TEXT2,
    "xtick.color": TEXT2, "ytick.color": TEXT2, "axes.edgecolor": GRID,
    "axes.spines.top": False, "axes.spines.right": False,
    "figure.facecolor": SURFACE, "axes.facecolor": SURFACE,
})


def style(ax):
    ax.grid(axis="y", color=GRID, linewidth=0.8)
    ax.set_axisbelow(True)
    ax.tick_params(length=0)


def fig_tool_life(df, alerts, tool_life_id=12):
    """One tool's life: wear rises, the agent warns, then the stop."""
    life = df[df["tool_life_id"] == tool_life_id]
    al = alerts[alerts["cycle_id"].isin(life["cycle_id"])].copy()
    al["timestamp"] = pd.to_datetime(al["timestamp"])
    life = life[life["timestamp"] >= life["timestamp"].max() - pd.Timedelta(hours=8)]
    al = al[al["timestamp"] >= life["timestamp"].min()]

    fig, ax = plt.subplots(figsize=(9, 4.2))
    style(ax)
    ax.plot(life["timestamp"], life["tool_wear_min"], color=BLUE, linewidth=2)
    for y, lab, c in [(180, "warning level 180 min", WARN), (200, "service life 200 min", CRIT)]:
        ax.axhline(y, color=c, linewidth=1, linestyle="--")
        ax.text(life["timestamp"].min(), y + 3, lab, color=TEXT2, fontsize=9)

    warn = al[al["rule_ids"] == "TWF_WARN"].head(1)
    stop = al[al["kind"] == "process_fault_diagnosis"].head(1)
    wear = life.set_index("cycle_id")["tool_wear_min"]
    notes = [(warn, "Agent warns maintenance:\n\"prepare a replacement tool\"", WARN, (-210, 25)),
             (stop, "Machine stops. Agent diagnoses:\n\"tool past service life + overstrain\"", CRIT, (-40, -95))]
    for rows, label, c, offset in notes:
        if rows.empty:
            continue
        r = rows.iloc[0]
        y = wear[r["cycle_id"]]
        ax.scatter([r["timestamp"]], [y], s=80, color=c, edgecolor=SURFACE, linewidth=2, zorder=3)
        ax.annotate(label, (r["timestamp"], y), xytext=offset, textcoords="offset points",
                    fontsize=9, color=TEXT, ha="left",
                    arrowprops=dict(arrowstyle="-", color=TEXT2, linewidth=0.8))
    if not warn.empty and not stop.empty:
        lead = (stop.iloc[0]["timestamp"] - warn.iloc[0]["timestamp"]).seconds // 60
        ax.set_title(f"Tool-wear warning came {lead} minutes before the stop ({r['timestamp']:%d %b %Y})",
                     loc="left", fontsize=13, color=TEXT, pad=12)
    ax.set_ylabel("Tool wear (minutes of use)")
    ax.xaxis.set_major_formatter(mdates.DateFormatter("%H:%M"))
    ax.set_ylim(life["tool_wear_min"].min() - 10, 240)
    fig.tight_layout()
    fig.savefig(DOCS / "tool_wear_example.png", dpi=160)
    plt.close(fig)


def fig_coverage(ew):
    """Share of stops that were warned in the 2 hours before, by failure type."""
    names = {"TWF": "Tool wear", "HDF": "Heat dissipation", "OSF": "Overstrain", "PWF": "Power"}
    s = ew.groupby("mode").agg(n=("warned", "size"), k=("warned", "sum"),
                               lead=("lead_minutes", "median"))
    s["share"] = s["k"] / s["n"]
    s = s.loc[["TWF", "HDF", "OSF", "PWF"]][::-1]

    fig, ax = plt.subplots(figsize=(9, 3.6))
    ax.grid(axis="x", color=GRID, linewidth=0.8)
    ax.set_axisbelow(True)
    ax.tick_params(length=0)
    ax.spines["left"].set_visible(False)
    ax.barh([names[m] for m in s.index], s["share"], color=BLUE, height=0.55)
    for i, (m, r) in enumerate(s.iterrows()):
        lead = f", median {r['lead']:.0f} min ahead" if r["k"] else ""
        ax.text(r["share"] + 0.01, i, f"{r['k']:.0f} of {r['n']:.0f} stops{lead}",
                va="center", fontsize=9.5, color=TEXT)
    ax.set_xlim(0, 1.45)
    ax.set_xticks([0, 0.25, 0.5, 0.75, 1])
    ax.set_xticklabels(["0%", "25%", "50%", "75%", "100%"])
    ax.set_title("Stops warned in the 2 hours before, by failure type",
                 loc="left", fontsize=13, color=TEXT, pad=12)
    fig.tight_layout()
    fig.savefig(DOCS / "early_warning_coverage.png", dpi=160)
    plt.close(fig)


def fig_counter(df, alerts):
    """Machine reject counter vs inspectors around the simulated counter fault."""
    w = df[(df["timestamp"] >= "2025-08-10 06:00") & (df["timestamp"] < "2025-08-17 06:00")]
    h = w.set_index("timestamp")[["machine_rejects", "inspected_defects"]].resample("4h", origin=pd.Timestamp("2025-08-10 06:00")).sum()
    det = alerts[alerts["kind"] == "quality_count_mismatch"].iloc[0]
    det_t = pd.to_datetime(det["timestamp"])

    fig, ax = plt.subplots(figsize=(9, 4.2))
    style(ax)
    ax.axvspan(pd.Timestamp("2025-08-12 06:00"), pd.Timestamp("2025-08-15 06:00"),
               color="#f3f3f3", zorder=0)
    ax.text(pd.Timestamp("2025-08-13 18:00"), h.values.max() * 1.08,
            "simulated counter fault", color=TEXT2, fontsize=9)
    ax.plot(h.index, h["inspected_defects"], color=BLUE, linewidth=2, label="Defects found by inspectors")
    ax.plot(h.index, h["machine_rejects"], color=ORANGE, linewidth=2, label="Rejects counted by machine")
    ax.axvline(det_t, color=TEXT2, linewidth=1)
    ax.annotate(f"Agent alerts quality team\nand MES admin at {det_t:%H:%M},\n"
                f"{int((det_t - pd.Timestamp('2025-08-12 06:00')).total_seconds() // 60)} min after the fault starts",
                (det_t, h.values.max() * 0.82), xytext=(-10, 0), textcoords="offset points",
                fontsize=9, color=TEXT, ha="right", va="center")
    ax.set_ylim(0, h.values.max() * 1.18)
    ax.set_ylabel("Units per 4 hours")
    ax.xaxis.set_major_formatter(mdates.DateFormatter("%d %b"))
    ax.legend(frameon=False, loc="upper right", fontsize=9)
    ax.set_title("Quality monitor catches a broken reject counter",
                 loc="left", fontsize=13, color=TEXT, pad=12)
    fig.tight_layout()
    fig.savefig(DOCS / "counter_fault_detection.png", dpi=160)
    plt.close(fig)


def main():
    DOCS.mkdir(exist_ok=True)
    df = load_cycles(load_config()["strain_limit_by_grade"])
    alerts = pd.read_csv(ROOT / "outputs" / "alerts.csv")
    ew = pd.read_csv(ROOT / "outputs" / "early_warning_check.csv")
    fig_tool_life(df, alerts)
    fig_coverage(ew)
    fig_counter(df, alerts)
    print("Figures written to", DOCS)


if __name__ == "__main__":
    main()
