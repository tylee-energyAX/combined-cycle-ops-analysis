"""
연재용 영문 그림 만들기 — docs/figures_en/ep02_en.png ~ ep10_en.png (1600x900 PNG)

[전체 목적]
  링크드인 영문 연재(2~10회)에 쓰는 그림을 이 저장소의 공개 데이터와 파이프라인 실행 결과만으로 만든다.
  그림마다 메시지는 하나, 제목 한 줄에 그 메시지를 쓴다. 숫자는 모두 실행 결과에서 계산한다.

[먼저 할 일]
  파이프라인을 끝까지 실행해 data/processed/, output/ 이 있어야 한다 (README의 Quick start).
  matplotlib 이 필요하다 (requirements.txt 에 포함).

[실행]
  python scripts/make_figures_en.py            # 9장 모두
  python scripts/make_figures_en.py ep04 ep07  # 일부만
"""
from __future__ import annotations

import glob
import importlib
import os
import sys
import textwrap
import warnings
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.dates as mdates
import matplotlib.pyplot as plt
import pandas as pd
from matplotlib.patches import FancyArrowPatch, FancyBboxPatch, Rectangle

warnings.filterwarnings("ignore")
ROOT = Path(__file__).resolve().parent.parent
os.chdir(ROOT)
sys.path.insert(0, str(ROOT / "src"))
rep = importlib.import_module("5_generate_cycle_report")   # 보고서와 같은 함수로 계산
ab, hm = rep.abnormal_mod, rep.health_mod

OUT = ROOT / "docs" / "figures_en"
OPS = ROOT / "data" / "processed" / "operations"
ALM = ROOT / "data" / "processed" / "alarms"
CFG = ROOT / "output" / "analysis" / "alarms"
REG = ROOT / "output" / "analysis" / "operations" / "Cycle_Registry.csv"
SAMPLE_CYCLE = 7          # 샘플 보고서 회차
SAMPLE_DAY = "310222"     # 2회 그림의 하루

# ------------------------------------------------------------------
# 공통 스타일 (9장 모두 같은 색·글꼴·배치)
# ------------------------------------------------------------------
TEXT, TEXT2, GRID, SURF = "#191919", "#666666", "#e5e5e5", "#ffffff"
BLUE, ORANGE, AQUA = "#257de0", "#f47230", "#00b894"     # 범주색 1~3번 (검증 통과 순서)
GRAY, GRAY_D, PALE = "#d9d9d9", "#8c8c8c", "#f4f4f4"
RAMP = ["#84b9f3", "#519ced", "#257de0", "#2370cd", "#1b64be", "#1757ac", "#0f4a96"]  # 순서형 파랑
plt.rcParams.update({
    "font.family": "DejaVu Sans", "font.size": 18, "text.color": TEXT,
    "axes.edgecolor": GRID, "axes.labelcolor": TEXT2, "xtick.color": TEXT2, "ytick.color": TEXT,
    "axes.spines.top": False, "axes.spines.right": False, "figure.facecolor": SURF, "axes.facecolor": SURF,
})
FOOT = "De-identified demo data · virtual dates · values scaled to 0–100%"


def new_fig(part: int, title: str, subtitle: str):
    fig = plt.figure(figsize=(16, 9), dpi=100)
    fig.text(0.04, 0.925, title, fontsize=28, fontweight="bold", va="center")
    fig.text(0.04, 0.862, subtitle, fontsize=18, color=TEXT2, va="center")
    fig.text(0.04, 0.03, FOOT, fontsize=13, color=TEXT2)
    fig.text(0.96, 0.03, f"Part {part}", fontsize=13, color=TEXT2, ha="right")
    return fig


def save(fig, name: str):
    OUT.mkdir(parents=True, exist_ok=True)
    fig.savefig(OUT / f"{name}.png", dpi=100)
    plt.close(fig)
    print("saved", name)


def runs(values: pd.Series):
    """연속 구간 → [(시작 위치, 길이, 값)]"""
    out, start = [], 0
    vals = list(values)
    for i in range(1, len(vals) + 1):
        if i == len(vals) or vals[i] != vals[start]:
            out.append((start, i - start, vals[start]))
            start = i
    return out


def nice(tag: str) -> str:
    """태그 이름 → 읽기 쉬운 이름 (GT_SPEED_CRANKING → Speed cranking)"""
    t = tag
    for p in ("GT_", "ST_"):
        if t.startswith(p):
            t = t[len(p):]
    words = t.lower().split("_")
    keep = {"hp", "ip", "lp", "gt", "st", "exc1", "exc2", "tc", "pid", "a", "b", "c", "d"}
    words = [w.upper() if w in keep else w for w in words]
    words[0] = words[0][0].upper() + words[0][1:]
    return " ".join(words)


def registry() -> pd.DataFrame:
    return pd.read_csv(REG, parse_dates=["Start_Time", "End_Time"])


def cycle_data(cid: int):
    row = registry().query("Cycle_ID == @cid").iloc[0]
    m, ga, sa = rep.load_cycle_data(row, OPS, ALM)
    return row, m, ga, sa


def alarms_all(system: str) -> pd.DataFrame:
    fs = sorted(glob.glob(str(ALM / f"{system}_Alarm_*_processed.csv")))
    return pd.concat([pd.read_csv(f, parse_dates=["Timestamp"]) for f in fs], ignore_index=True)


def classification(system: str) -> pd.DataFrame:
    return pd.read_csv(CFG / f"{system}_Event_Classification.csv", dtype=str)


# ------------------------------------------------------------------
# 2회: 하루치 운전 상태 띠
# ------------------------------------------------------------------
PHASE_COLOR = {"Stopped": GRAY, "Starting": BLUE, "Normal": AQUA, "Shutting down": ORANGE}


def turbine_phase(m: pd.DataFrame, col: str) -> pd.Series:
    def f(r):
        if r["cc_state"] == "shutdown":
            return "Shutting down"
        s = r[col]
        if s == "off":
            return "Stopped"
        return "Normal" if s == "base" else "Starting"
    return m.apply(f, axis=1)


def ep02():
    m = pd.read_csv(OPS / f"CC_{SAMPLE_DAY}_master.csv", parse_dates=["Timestamp"]).sort_values("Timestamp")
    day = m["Timestamp"].iloc[0].normalize()
    m["min"] = (m["Timestamp"] - day).dt.total_seconds() / 60
    rows = {
        "GT phase": turbine_phase(m, "gt_state"),
        "ST phase": turbine_phase(m, "st_state"),
        "GT values frozen": m["GT_OUTPUT_STUCK"].astype(bool) | m["GT_SPEED_STUCK"].astype(bool),
        "ST values frozen": m["ST_OUTPUT_STUCK"].astype(bool) | m["ST_SPEED_STUCK"].astype(bool),
    }
    present = m["Timestamp"].dt.floor("min").nunique()
    fig = new_fig(2, "One day, minute by minute: four phases, frozen data flagged",
                  f"{day:%b %d, %Y} · each turbine gets one of four phases per minute; "
                  "stretches where values stop changing are marked")
    ax = fig.add_axes([0.17, 0.17, 0.79, 0.57])
    ys = {"GT phase": 4, "ST phase": 3, "GT values frozen": 2, "ST values frozen": 1, "Data gaps": 0}
    for name, ser in rows.items():
        y = ys[name]
        for s, n, v in runs(ser.reset_index(drop=True)):
            x0, w = m["min"].iloc[s], n
            if name.endswith("phase"):
                ax.broken_barh([(x0, w)], (y - 0.32, 0.64), facecolors=PHASE_COLOR[v], edgecolor=SURF, linewidth=2)
                if w >= 150:
                    ax.text(x0 + w / 2, y, v, ha="center", va="center", fontsize=17,
                            color=SURF if v == "Starting" else TEXT)
            elif v:
                ax.broken_barh([(x0, w)], (y - 0.25, 0.5), facecolors="#bdbdbd", edgecolor=GRAY_D,
                               hatch="///", linewidth=0)
                if w >= 150:
                    t0 = (day + pd.Timedelta(minutes=x0)).strftime("%H:%M")
                    t1 = (day + pd.Timedelta(minutes=x0 + w - 1)).strftime("%H:%M")
                    ax.text(x0 + w / 2, y, f"frozen {t0}–{t1}", ha="center", va="center", fontsize=16,
                            color=TEXT, bbox=dict(facecolor=SURF, edgecolor="none", pad=2))
    gap_text = ("none on this day" if present == 1440 else f"{1440 - present} minutes missing")
    ax.text(15, 0, f"{gap_text}  ({present:,} of 1,440 minutes present)", va="center", fontsize=17, color=TEXT2)
    # 핵심 설명: 멈춘 값 뒤에 숨은 기동
    first_normal = m.loc[rows["GT phase"].values == "Normal", "min"].iloc[0]
    ax.annotate(f"{(day + pd.Timedelta(minutes=first_normal)):%H:%M}: already at load —\n"
                "the startup sits inside the frozen stretch",
                xy=(first_normal, 4.32), xytext=(first_normal - 590, 5.15), fontsize=16, color=TEXT,
                arrowprops=dict(arrowstyle="->", color=TEXT2, lw=1.5), va="center")
    # 범례(상단 한 줄)
    lx = 0.17
    for v, c in PHASE_COLOR.items():
        fig.patches.append(Rectangle((lx, 0.785), 0.016, 0.028, transform=fig.transFigure, facecolor=c, edgecolor="none"))
        fig.text(lx + 0.021, 0.799, v, fontsize=16, va="center")
        lx += 0.021 + 0.0095 * len(v) + 0.03
    fig.patches.append(Rectangle((lx, 0.785), 0.016, 0.028, transform=fig.transFigure, facecolor="#bdbdbd",
                                 edgecolor=GRAY_D, hatch="///", linewidth=0))
    fig.text(lx + 0.021, 0.799, "Frozen values", fontsize=16, va="center")
    ax.set_yticks(list(ys.values()), list(ys.keys()), fontsize=18)
    ax.set_ylim(-0.6, 5.6)
    ax.set_xlim(0, 1440)
    ax.set_xticks(range(0, 1441, 180), [f"{h:02d}:00" for h in range(0, 25, 3)])
    ax.tick_params(axis="y", length=0)
    ax.spines["left"].set_visible(False)
    for x in range(0, 1441, 180):
        ax.axvline(x, color=GRID, lw=1, zorder=0)
    save(fig, "ep02_en")


# ------------------------------------------------------------------
# 3회: 4주 사이클 일정표
# ------------------------------------------------------------------
def ep03():
    reg = registry().sort_values("Cycle_ID")
    reg["cross"] = reg["Start_Time"].dt.date != reg["End_Time"].dt.date
    n_cross, n = int(reg["cross"].sum()), len(reg)
    t0 = reg["Start_Time"].min().normalize() - pd.Timedelta(days=1)
    t1 = reg["End_Time"].max().normalize() + pd.Timedelta(days=10)
    ops_days = sorted(pd.to_datetime([p.name[3:9] for p in OPS.glob("CC_*_master.csv")], format="%y%m%d"))
    t1 = max(t1, ops_days[-1] + pd.Timedelta(days=1))
    fig = new_fig(3, f"{n_cross} of {n} cycles cross midnight: a daily report splits them in two",
                  "Each bar is one start-to-stop cycle over four weeks; thin vertical lines are midnights")
    ax = fig.add_axes([0.11, 0.13, 0.86, 0.63])
    for d in pd.date_range(t0, t1):
        ax.axvline(d, color=GRID, lw=1, zorder=0)
    for i, r in enumerate(reg.itertuples()):
        c = ORANGE if r.cross else BLUE
        ax.barh(i, r.End_Time - r.Start_Time, left=r.Start_Time, height=0.6, color=c, zorder=2)
        hours = (r.End_Time - r.Start_Time).total_seconds() / 3600
        ax.text(r.End_Time + pd.Timedelta(hours=5), i, f"{hours:.0f} h", va="center", fontsize=15, color=TEXT2)
    # 긴 정지 구간 표시
    ends = reg["End_Time"].tolist()
    starts = reg["Start_Time"].tolist()[1:] + [t1]
    for e, s in zip(ends, starts):
        if s - e > pd.Timedelta(days=3):
            ax.text(e + (s - e) / 2, (n - 1) / 2, "Plant\nstopped", ha="center", va="center",
                    fontsize=18, color=TEXT2, style="italic")
    ax.set_yticks(range(n), [f"Cycle {c}" for c in reg["Cycle_ID"]], fontsize=17)
    ax.invert_yaxis()
    ax.set_xlim(t0, t1)
    ax.xaxis.set_major_locator(mdates.DayLocator(interval=4))
    ax.xaxis.set_major_formatter(mdates.DateFormatter("%b %d"))
    ax.tick_params(axis="y", length=0)
    ax.spines["left"].set_visible(False)
    lx = 0.11
    for c, lab in [(ORANGE, f"Crosses midnight ({n_cross})"), (BLUE, f"Within one day ({n - n_cross})")]:
        fig.patches.append(Rectangle((lx, 0.785), 0.016, 0.028, transform=fig.transFigure, facecolor=c))
        fig.text(lx + 0.021, 0.799, lab, fontsize=16, va="center")
        lx += 0.25
    save(fig, "ep03_en")


# ------------------------------------------------------------------
# 4회: 기동 채점 (샘플 사이클 GT 기동)
# ------------------------------------------------------------------
def startup_scoring(cid: int, system: str = "GT"):
    row, m, ga, sa = cycle_data(cid)
    tl = rep.get_cycle_segments(m, cid)
    seg = tl[tl["Report_Class"] == "starting"].iloc[0]
    al = ga if system == "GT" else sa
    s = al[(al["Timestamp"] >= seg["Start_Time"] - rep.SEGMENT_PAD) & (al["Timestamp"] <= seg["End_Time"] + rep.SEGMENT_PAD)]
    cps = hm.load_config(CFG / f"{system}_Timing_Checkpoints.csv")["starting"]
    return seg, cps, hm.evaluate_timing(s, "starting", cps)


def ep04():
    seg, cps, res = startup_scoring(SAMPLE_CYCLE)
    d = res["details"].iloc[1:].copy()          # 첫 줄은 기준점(0초)
    d["tgt"] = d["목표(누적/구간)"].str.extract(r"/ (\d+)s").astype(int)
    d["act"] = d["실제(누적/구간)"].str.extract(r"/ (\d+)s").astype(int)
    d["pct"] = (d["act"] - d["tgt"]) / d["tgt"] * 100
    d["late"] = d["pct"] > 5
    d["pen"] = ((d["pct"] / 100) // 0.05 * 3).where(d["late"], 0).astype(int)
    lost = int(d["pen"].sum())
    fig = new_fig(4, f"Cycle {SAMPLE_CYCLE} GT startup scored {res['score']}: "
                     f"{int(d['late'].sum())} late steps cost {lost} points",
                  "Each step's duration vs its reference (shaded: within +5%); every 5% over costs 3 points")
    ax = fig.add_axes([0.30, 0.15, 0.50, 0.63])
    y = range(len(d))
    lo = min(-30, d["pct"].min() - 3)
    ax.axvspan(-100, 5, color=PALE, zorder=0)
    ax.barh(list(y), d["pct"], color=[ORANGE if l else GRAY_D for l in d["late"]], height=0.62, zorder=2)
    ax.axvline(0, color=TEXT2, lw=1.2, zorder=3)
    for i, r in enumerate(d.itertuples()):
        if r.late:
            ax.text(r.pct + 1, i, f"+{r.act - r.tgt} s  →  −{r.pen} pts", va="center", fontsize=16,
                    fontweight="bold")
    ax.set_yticks(list(y), [nice(t) for t in d["Tag"]], fontsize=15)
    ax.invert_yaxis()
    ax.set_xlim(lo, max(45, d["pct"].max() + 22))
    ax.set_ylim(len(d) - 0.4, -0.8)
    ax.set_xlabel("Step duration vs reference (%)", fontsize=16)
    ax.tick_params(axis="y", length=0)
    ax.spines["left"].set_visible(False)
    # 점수 카드
    fig.patches.append(FancyBboxPatch((0.83, 0.48), 0.13, 0.25, boxstyle="round,pad=0.005,rounding_size=0.01",
                                      transform=fig.transFigure, facecolor=PALE, edgecolor="none"))
    fig.text(0.895, 0.67, "Timing score", ha="center", fontsize=17, color=TEXT2)
    fig.text(0.895, 0.585, f"{res['score']}", ha="center", fontsize=54, fontweight="bold")
    fig.text(0.895, 0.51, f"100 − {lost}", ha="center", fontsize=17, color=TEXT2)
    fig.text(0.83, 0.40, f"{seg['Start_Time']:%b %d %H:%M} →\n{seg['End_Time']:%b %d %H:%M}",
             fontsize=15, color=TEXT2, va="top")
    save(fig, "ep04_en")


# ------------------------------------------------------------------
# 5회: 날짜별 정상이벤트/알람이벤트
# ------------------------------------------------------------------
def ep05():
    rows = []
    for s in ["GT", "ST"]:
        c = classification(s)
        cls = dict(zip(c["Tag"].str.strip().str.upper(), c["Class"]))
        for f in sorted(ALM.glob(f"{s}_Alarm_*_processed.csv")):
            a = pd.read_csv(f)
            a = a[a["State"].astype(str).str.upper() == "ALARMED"]
            k = a["Tag"].astype(str).str.strip().str.upper().map(cls)
            rows.append({"date": f.name.split("_")[2], "sys": s,
                         "routine": int((k == "정상이벤트").sum()), "alarm": int((k == "알람이벤트").sum())})
    df = pd.DataFrame(rows)
    days = sorted(p.name[3:9] for p in OPS.glob("CC_*_master.csv"))
    g = df.groupby("date")[["routine", "alarm"]].sum().reindex(days, fill_value=0)
    gt_missing = [d for d in days if d not in set(df.loc[df["sys"] == "GT", "date"])]
    stopped = []
    for d in days:
        st = pd.read_csv(OPS / f"CC_{d}_master.csv", usecols=["cc_state"])["cc_state"]
        stopped.append(bool((st == "stop").all()))
    dates = pd.to_datetime(days, format="%y%m%d")
    cap = 8000
    flood_days = [d for d, t in zip(days, g.sum(axis=1)) if t > cap]
    on_stop = sum(stopped[days.index(d)] for d in flood_days)
    fig = new_fig(5, "Floods come on stopped days; routine events follow operation",
                  "Alarm occurrences per day (GT + ST), split by the classification list"
                  + (f"; GT log missing on {pd.to_datetime(gt_missing[0], format='%y%m%d'):%b %d}" if gt_missing else ""))
    ax = fig.add_axes([0.08, 0.14, 0.89, 0.62])
    x = range(len(days))
    for i, s in enumerate(stopped):
        if s:
            ax.axvspan(i - 0.5, i + 0.5, color=PALE, zorder=0)
    r = g["routine"].clip(upper=cap)
    a = (g["alarm"]).clip(upper=cap - r)
    ax.bar(x, r, color=GRAY_D, width=0.72, zorder=2, edgecolor=SURF, linewidth=1)
    ax.bar(x, a, bottom=r, color=BLUE, width=0.72, zorder=2, edgecolor=SURF, linewidth=1)
    prev, lift_prev = -9, 0
    for i, t in enumerate(g.sum(axis=1)):
        if t > cap:
            lift = 550 if i - prev == 1 and lift_prev == 0 else 0
            lift_prev, prev = lift, i
            ax.text(i, cap + 120 + lift, f"{t:,}", ha="center", va="bottom", fontsize=15, fontweight="bold")
            ax.plot([i - 0.36, i + 0.36], [cap - 380, cap - 180], color=SURF, lw=4, zorder=3)
    ax.set_ylim(0, cap * 1.17)
    ax.set_xlim(-0.6, len(days) - 0.4)
    ax.set_xticks(list(x)[::3], [f"{d:%b %d}" for d in dates][::3], fontsize=16)
    ax.yaxis.set_major_formatter(matplotlib.ticker.FuncFormatter(lambda v, _: f"{v:,.0f}"))
    ax.grid(axis="y", color=GRID, zorder=0)
    ax.set_axisbelow(True)
    ax.spines["left"].set_visible(False)
    ax.tick_params(axis="y", length=0)
    lx = 0.08
    for c, lab, kw in [(GRAY_D, "Routine events", {}), (BLUE, "Alarm events", {}),
                       (PALE, f"Plant stopped all day · bars over {cap:,} are cut, total on top", {})]:
        fig.patches.append(Rectangle((lx, 0.785), 0.016, 0.028, transform=fig.transFigure, facecolor=c,
                                     edgecolor=GRID if c == PALE else "none"))
        fig.text(lx + 0.021, 0.799, lab, fontsize=16, va="center")
        lx += 0.021 + 0.0092 * len(lab) + 0.035
    save(fig, "ep05_en")


# ------------------------------------------------------------------
# 6회: 7단계 걸러내기 (샘플 사이클 보고서 범위)
# ------------------------------------------------------------------
def funnel_counts(cid: int):
    row, m, ga, sa = cycle_data(cid)
    full = rep.build_full_timeline(m)
    ti = ab.load_tag_info()
    all_p = ["Isolated", "Chattering", "Chronic", "Intermittent"]
    all_o = ["starting", "normal", "shutdown", "stop"]
    c = dict.fromkeys(["all", "alarm", "open", "kinds", "high", "phase", "vital"], 0)

    def vital(a, cl, op, pat):
        keep = ab.TARGET_OP_STATE, ab.TARGET_PATTERN
        ab.TARGET_OP_STATE, ab.TARGET_PATTERN = op, pat
        try:
            return len(ab.execute_7step_statistical_funnel(a, cl, ti, full).get("vital_few", []))
        finally:
            ab.TARGET_OP_STATE, ab.TARGET_PATTERN = keep

    for s, a in [("GT", ga), ("ST", sa)]:
        cl = ab.load_event_classification(CFG / f"{s}_Event_Classification.csv")
        al = a[a["State"].astype(str).str.upper() == "ALARMED"]
        tags = al["Tag"].astype(str).str.strip().str.upper()
        ev = set(cl.loc[cl["Class"] == "알람이벤트", "Tag"].astype(str).str.strip().str.upper())
        c["all"] += len(al)
        c["alarm"] += int(tags.isin(ev).sum())
        c["open"] += int(tags.isin(ab.get_active_alarm_tags(cl)).sum())
        res = ab.execute_7step_statistical_funnel(a, cl, ti, full)
        c["kinds"] += res["stats"]["Total_Species"] if res else 0
        c["high"] += vital(a, cl, all_o, all_p)
        c["phase"] += vital(a, cl, ab.TARGET_OP_STATE, all_p)
        c["vital"] += vital(a, cl, ab.TARGET_OP_STATE, ab.TARGET_PATTERN)
    return row, c


def ep06():
    row, c = funnel_counts(SAMPLE_CYCLE)
    fig = new_fig(6, f"Cycle {SAMPLE_CYCLE}: {c['all']:,} alarm records narrow to {c['vital']} to act on first",
                  f"Report window {row['Start_Time']:%b %d}–{row['End_Time']:%b %d}, GT + ST · "
                  "each step keeps only what passes the filter above it")
    left = [("All alarm occurrences", c["all"]),
            ("Alarm events (routine events removed)", c["alarm"]),
            ("Still open (unconfirmed, recurred, watch)", c["open"])]
    right = [("Grouped into kinds (tag × phase)", c["kinds"]),
             ("High severity", c["high"]),
             ("During startup or normal operation", c["phase"]),
             ("Isolated, 1–2 times → act first", c["vital"])]
    for k, (stages, x0, unit, cols) in enumerate([(left, 0.04, "occurrences", RAMP[:3]),
                                                  (right, 0.53, "kinds", RAMP[3:6] + [ORANGE])]):
        ax = fig.add_axes([x0, 0.12, 0.40, 0.64])
        mx = stages[0][1]
        for i, ((lab, v), col) in enumerate(zip(stages, cols)):
            yy = -i * 1.0
            ax.barh(yy, v, height=0.42, color=col, left=0)
            ax.text(0, yy + 0.38, f"{k * 3 + i + 1}. {lab}", fontsize=17, va="center")
            ax.text(v + mx * 0.02, yy, f"{v:,}", fontsize=19, fontweight="bold", va="center")
        ax.set_xlim(0, mx * 1.25)
        ax.set_ylim(-len(stages) + 0.4, 0.8)
        ax.axis("off")
        fig.text(x0, 0.785, f"Counted as {unit}", fontsize=16, color=TEXT2)
    fig.patches.append(FancyArrowPatch((0.455, 0.45), (0.515, 0.45), transform=fig.transFigure,
                                       arrowstyle="-|>", mutation_scale=28, color=TEXT2, lw=2))
    fig.text(0.485, 0.475, "group", ha="center", fontsize=15, color=TEXT2)
    save(fig, "ep06_en")


# ------------------------------------------------------------------
# 7회: 상관조건 예 (같은 알람, 원인 신호 유무)
# ------------------------------------------------------------------
def correlation_example():
    """규칙이 있고 재발 처리된 태그 중, 설명된 발생과 설명 안 된 발생이 모두 있는 것을 고른다."""
    for s in ["ST", "GT"]:
        cl = classification(s)
        rules = ab.load_correlation_rules(CFG / f"{s}_Correlation_Rules.csv")
        al = alarms_all(s)
        for tag in sorted(cl.loc[cl["Status"] == "재발", "Tag"]):
            tr = rules[rules["Tag"].astype(str).str.strip() == tag]
            if tr.empty:
                continue
            bad = ab.find_unexplained_occurrences(tag, al, rules, al["Timestamp"].min() - pd.Timedelta(days=1)) or []
            occ = al[(al["Tag"] == tag) & (al["State"].str.upper() == "ALARMED")]["Timestamp"]
            good = [t for t in occ if t not in set(bad)]
            main = tr.iloc[0]
            if bad and good and float(main["Window_Before_Sec"]) <= 30:
                return s, tag, main, al, max(t for t in good if t < bad[0]), bad[0]
    raise RuntimeError("example not found")


def ep07():
    s, tag, rule, al, t_ok, t_bad = correlation_example()
    cause = str(rule["Correlate_Tag"])
    wb, wa = float(rule["Window_Before_Sec"]), float(rule["Window_After_Sec"])
    m_all = pd.concat([pd.read_csv(f, usecols=["Timestamp", "cc_state", "cc_event"], parse_dates=["Timestamp"])
                       for f in sorted(OPS.glob("CC_*_master.csv"))]).set_index("Timestamp").sort_index()
    phase_name = {"stop": "plant stopped", "shutdown": "during shutdown", "starting": "during startup", "normal": "in normal operation"}
    fig = new_fig(7, "With its cause the alarm is expected; alone, it reopens",
                  f"Rule: '{nice(tag)}' is expected if '{nice(cause)}' appears within "
                  f"−{wb:g} s / +{wa:g} s of it")
    span = 12
    for k, (t, verdict, col) in enumerate([(t_ok, "Inside the window → stays conditionally done", AQUA),
                                           (t_bad, "Alone → status set to recurred", ORANGE)]):
        ax = fig.add_axes([0.06 + k * 0.48, 0.25, 0.41, 0.46])
        ax.axvspan(-wb, wa, color="#cce3fd", zorder=0)
        ax.text(0, 1.62, "rule window", ha="center", fontsize=15, color=TEXT2)
        ax.axhline(1, color=GRID, lw=1, zorder=0)
        ax.axhline(0, color=GRID, lw=1, zorder=0)
        ax.scatter([0], [0], marker="D", s=260, color=TEXT, zorder=3)
        near = al[(al["Tag"] == cause) & (al["State"].str.upper() == str(rule["Correlate_State"]).upper()) &
                  (al["Timestamp"] >= t - pd.Timedelta(seconds=span)) & (al["Timestamp"] <= t + pd.Timedelta(seconds=span))]
        rel = [(x - t).total_seconds() for x in near["Timestamp"]]
        if rel:
            ax.scatter(rel, [1] * len(rel), marker="o", s=260, color=BLUE, zorder=3)
            ax.text(rel[0], 1.28, f"cause {rel[0]:+.2f} s", ha="center", fontsize=16, fontweight="bold")
        else:
            ax.text(0, 1.28, f"no cause signal within ±{span} s", ha="center", fontsize=16, fontweight="bold")
        ax.set_yticks([0, 1], ["Alarm", "Cause"], fontsize=18)
        ax.set_ylim(-0.6, 1.9)
        ax.set_xlim(-span, span)
        ax.set_xlabel("seconds from the alarm", fontsize=16)
        ax.tick_params(axis="y", length=0)
        ax.spines["left"].set_visible(False)
        st = m_all["cc_state"].asof(t.floor("min")) if len(m_all) else ""
        label = phase_name.get(st, st)
        # 원인 신호(차단기 개방) 뒤 30분 안에 트립 표시 없는 정지 과정이 시작되면 계획 정지로 표시
        nxt = m_all[(m_all.index >= t.floor("min")) & (m_all.index <= t + pd.Timedelta(minutes=30))]
        if rel and (nxt["cc_state"] == "shutdown").any() and nxt["cc_event"].astype(str).isin(["none", "nan"]).all():
            label = "planned shutdown (breaker opening)"
        fig.text(0.06 + k * 0.48, 0.80, f"{t:%b %d %H:%M:%S}", fontsize=18, fontweight="bold", va="top")
        fig.text(0.06 + k * 0.48, 0.755, label, fontsize=17, color=TEXT2, va="top")
        fig.patches.append(FancyBboxPatch((0.06 + k * 0.48, 0.085), 0.41, 0.065, boxstyle="round,pad=0.004,rounding_size=0.008",
                                          transform=fig.transFigure, facecolor=SURF, edgecolor=col, linewidth=3))
        fig.text(0.265 + k * 0.48, 0.1175, verdict, ha="center", va="center", fontsize=18)
    save(fig, "ep07_en")


# ------------------------------------------------------------------
# 8회: 조치 상태 흐름과 상태별 건수
# ------------------------------------------------------------------
STATUS_EN = {"미확인": "Unconfirmed", "예정": "Planned", "진행중": "In progress", "추적관찰": "Watch",
             "완료": "Done", "부분완료": "Conditionally done", "재발": "Recurred", "경미": "Minor"}


def ep08():
    cnt = dict.fromkeys(STATUS_EN, 0)
    routine = 0
    for s in ["GT", "ST"]:
        c = classification(s)
        routine += int((c["Class"] == "정상이벤트").sum())
        for k, v in c.loc[c["Class"] == "알람이벤트", "Status"].value_counts().items():
            cnt[k] = cnt.get(k, 0) + int(v)
    fig = new_fig(8, "Every alarm event carries a status, and 'done' can reopen",
                  "Alarm-event kinds by status, GT + ST, at the end of the demo period")

    def box(x, y, w, h, key, color):
        fig.patches.append(FancyBboxPatch((x, y), w, h, boxstyle="round,pad=0.004,rounding_size=0.012",
                                          transform=fig.transFigure, facecolor=SURF, edgecolor=GRID, linewidth=2))
        fig.patches.append(Rectangle((x, y + h - 0.012), w, 0.012, transform=fig.transFigure, facecolor=color, edgecolor="none"))
        fig.text(x + w / 2, y + h * 0.62, STATUS_EN[key], ha="center", va="center", fontsize=19)
        fig.text(x + w / 2, y + h * 0.27, f"{cnt[key]:,}", ha="center", va="center", fontsize=30, fontweight="bold")

    def arrow(p, q, rad=0.0, col=TEXT2):
        fig.patches.append(FancyArrowPatch(p, q, transform=fig.transFigure, arrowstyle="-|>", mutation_scale=26,
                                           color=col, lw=2.2, connectionstyle=f"arc3,rad={rad}"))
    w, h = 0.17, 0.15
    box(0.04, 0.42, w, h, "미확인", GRAY_D)
    for i, k in enumerate(["예정", "진행중", "추적관찰"]):
        box(0.29, 0.60 - i * 0.18, w, h, k, BLUE)
        arrow((0.04 + w + 0.005, 0.495), (0.29 - 0.005, 0.675 - i * 0.18))
    box(0.54, 0.51, w, h, "완료", AQUA)
    box(0.54, 0.29, w, h, "부분완료", AQUA)
    for i in range(3):
        arrow((0.29 + w + 0.005, 0.675 - i * 0.18), (0.54 - 0.005, 0.50 - 0.0))
    box(0.79, 0.42, w, h, "재발", ORANGE)
    arrow((0.54 + w + 0.005, 0.585), (0.79 - 0.005, 0.52))
    arrow((0.54 + w + 0.005, 0.365), (0.79 - 0.005, 0.46))
    arrow((0.875, 0.42 - 0.005), (0.375, 0.24), rad=-0.3, col=ORANGE)
    fig.text(0.80, 0.22, "reviewed again", fontsize=16, color=ORANGE, ha="left")
    fig.text(0.04, 0.70, "Conditionally done:\nnormal only when its\nknown cause is present", fontsize=15, color=TEXT2, va="top")
    fig.text(0.04, 0.10, f"Not in the flow: {cnt['경미']} minor kinds (downgraded) and "
                         f"{routine} routine-event kinds (not alarms)", fontsize=16, color=TEXT2)
    save(fig, "ep08_en")


# ------------------------------------------------------------------
# 9회: 사이클 보고서 한 장 요약
# ------------------------------------------------------------------
def ep09():
    row, m, ga, sa = cycle_data(SAMPLE_CYCLE)
    tl = rep.get_cycle_segments(m, SAMPLE_CYCLE)
    full = rep.build_full_timeline(m)
    ti = ab.load_tag_info()
    scores, cfg = {}, {s: (hm.load_config(CFG / f"{s}_Timing_Checkpoints.csv"),
                           hm.load_config(CFG / f"{s}_Golden_Standard_Sequence_final.csv")) for s in ["GT", "ST"]}
    for _, seg in tl[tl["Report_Class"].notna()].iterrows():
        state = "starting" if seg["Report_Class"] == "starting" else "shutdown"
        for s, al in [("GT", ga), ("ST", sa)]:
            part = al[(al["Timestamp"] >= seg["Start_Time"] - rep.SEGMENT_PAD) & (al["Timestamp"] <= seg["End_Time"] + rep.SEGMENT_PAD)]
            t = hm.evaluate_timing(part, state, cfg[s][0].get(state, []))["score"]
            q = hm.evaluate_sequence(part, state, cfg[s][1].get(state, []))["score"]
            scores[(s, state)] = (t, q)
    diag = {}
    for s, al in [("GT", ga), ("ST", sa)]:
        cl = ab.load_event_classification(CFG / f"{s}_Event_Classification.csv")
        res = ab.execute_7step_statistical_funnel(al, cl, ti, full)
        diag[s] = (res["stats"]["Total_Alarms"], res["stats"]["Total_Species"], len(res["vital_few"]))
    has_brief = (ROOT / "data" / "briefings" / f"Cycle{SAMPLE_CYCLE:03d}.md").exists()
    low = [(s, st) for (s, st), (t, q) in scores.items() if min(t, q) < 100]
    fig = new_fig(9, "One report per cycle: four scored phases, then what to act on first",
                  f"Sample report, cycle {SAMPLE_CYCLE}: {row['Start_Time']:%b %d %H:%M} → {row['End_Time']:%b %d %H:%M} "
                  f"({(row['End_Time'] - row['Start_Time']).total_seconds() / 3600:.0f} h)")

    def panel(x, y, w, h, head, num):
        fig.patches.append(FancyBboxPatch((x, y), w, h, boxstyle="round,pad=0.004,rounding_size=0.012",
                                          transform=fig.transFigure, facecolor=PALE, edgecolor="none"))
        fig.text(x + 0.015, y + h - 0.045, f"{num}  {head}", fontsize=20, fontweight="bold")
    panel(0.04, 0.12, 0.25, 0.66, "Briefing", "0")
    fig.text(0.055, 0.66, textwrap.fill(
        "A short summary written on top: what happened, which steps were late, what to check next start."
        + (" The sample uses a hand-written example." if has_brief else ""), 26), fontsize=16, va="top", color=TEXT)
    for i, wl in enumerate([0.20, 0.17, 0.21, 0.12, 0.19, 0.21, 0.15, 0.20, 0.09]):
        fig.patches.append(FancyBboxPatch((0.055, 0.39 - i * 0.026), wl, 0.011, boxstyle="round,pad=0,rounding_size=0.004",
                                          transform=fig.transFigure, facecolor="#c8c8c8", edgecolor="none"))
    panel(0.31, 0.12, 0.38, 0.66, "Start/stop health check", "1")
    fig.text(0.325, 0.685, "timing score · equipment-check score", fontsize=15, color=TEXT2)
    cx = {"starting": 0.45, "shutdown": 0.60}
    ry = {"GT": 0.50, "ST": 0.29}
    for st, x in cx.items():
        fig.text(x, 0.635, "Startup" if st == "starting" else "Shutdown", ha="center", fontsize=17, color=TEXT2)
    for s, yv in ry.items():
        fig.text(0.33, yv + 0.04, s, fontsize=22, fontweight="bold", va="center")
        for st, x in cx.items():
            t, q = scores.get((s, st), (None, None))
            col = ORANGE if (s, st) in low else AQUA
            fig.patches.append(FancyBboxPatch((x - 0.065, yv - 0.02), 0.13, 0.13, boxstyle="round,pad=0.003,rounding_size=0.01",
                                              transform=fig.transFigure, facecolor=SURF, edgecolor=col, linewidth=3))
            fig.text(x, yv + 0.045, f"{t} · {q}", ha="center", va="center", fontsize=24, fontweight="bold")
    fig.text(0.325, 0.16, textwrap.fill("Orange: below 100 — the report lists each late step and missing signal.", 44),
             fontsize=14, color=TEXT2)
    panel(0.71, 0.12, 0.25, 0.66, "Alarm diagnosis", "2")
    yy = 0.64
    for s in ["GT", "ST"]:
        occ, kinds, vital = diag[s]
        fig.text(0.725, yy, s, fontsize=22, fontweight="bold")
        fig.text(0.725, yy - 0.06, f"{occ} open alarm occurrences", fontsize=16)
        fig.text(0.725, yy - 0.105, f"{kinds} kinds", fontsize=16)
        fig.text(0.725, yy - 0.15, f"{vital} to act on first", fontsize=16, fontweight="bold")
        yy -= 0.24
    fig.text(0.725, 0.16, textwrap.fill("Each act-first item comes with a cause and action guide when one exists.", 30),
             fontsize=14, color=TEXT2)
    save(fig, "ep09_en")


# ------------------------------------------------------------------
# 10회: 비식별 처리 전후 비교표 (영문)
# ------------------------------------------------------------------
def ep10():
    tag = "GT_LUBE_OIL_TEMP_CTRL_VALVE_DEVIATION_HIGH"
    raw = sorted((ROOT / "data" / "raw" / "alarms").glob("GT Alarm *.csv"))
    r = None
    for f in raw:
        a = pd.read_csv(f)
        hit = a[(a["Variable Name"] == tag) & (a["Alarm State"] == "ALARMED")]
        if not hit.empty:
            r = hit.iloc[0]
            break
    ts = pd.to_datetime(r["Device Time ( Local Time )"])
    ops = pd.read_csv(ROOT / "data" / "raw" / "operations" / f"CC_{ts:%y%m%d}.csv", parse_dates=["Timestamp"])
    col = "GT_EXHAUST_TEMP"
    val = ops.loc[ops["Timestamp"] == ts.floor("min"), col].iloc[0]
    rows = [
        ("Timestamp", "20██-██-██ ██:██:██.███", f"{ts:%Y-%m-%d %H:%M:%S}.{ts.microsecond // 1000:03d}",
         "One shift added to every time (not a whole number of days)"),
        ("Device", "███", r["Device Name"], "Replaced with a generic name"),
        ("Alarm class", "█████", r["Alarm Class"], "Replaced with a generic name"),
        ("Tag", "█████████████", tag, "Functional pseudonym; A/B and 1/2 kept consistent per equipment"),
        ("Description", "██ ███ ████ ██████ ███", r["Description"], "Rewritten in plain English"),
        ("Operating value", "███.█ (eng. units)", f"{col} = {val:.5f} %",
         "Each column scaled to 0–100%; output thresholds set as uneven whole %"),
        ("Classification note", "█████████████", "(blank)", "All notes cleared"),
        ("Cause & action guide", "Manufacturer manual", "10 hand-written examples", "No manual text copied"),
    ]
    fig = new_fig(10, "De-identification keeps the structure, replaces what identifies",
                  "Left: only the shape of the original is shown. Right: what is actually in the public repository.")
    xs = [0.04, 0.20, 0.40, 0.69, 0.96]
    heads = ["Field", "Before (masked)", "After (public data)", "How"]
    wraps = [16, 12, 33, 34]
    top, hh = 0.80, 0.055
    fig.patches.append(Rectangle((xs[0], top - hh), xs[-1] - xs[0], hh, transform=fig.transFigure, facecolor="#34495e"))
    for i, hd in enumerate(heads):
        fig.text(xs[i] + 0.008, top - hh / 2, hd, fontsize=17, fontweight="bold", color=SURF, va="center")
    y = top - hh
    rh = (y - 0.07) / len(rows)
    for j, rr in enumerate(rows):
        if j % 2 == 0:
            fig.patches.append(Rectangle((xs[0], y - rh), xs[-1] - xs[0], rh, transform=fig.transFigure, facecolor=PALE))
        for i, cell in enumerate(rr):
            txt = str(cell)
            if i == 2 and len(txt) > wraps[i] and " " not in txt:      # 긴 태그는 _ 에서 끊기
                cut = txt.rfind("_", 0, wraps[i])
                txt = txt[:cut + 1] + "\n" + txt[cut + 1:]
            else:
                txt = textwrap.fill(txt, wraps[i])
            fig.text(xs[i] + 0.008, y - rh / 2, txt, va="center", fontsize=15,
                     color=TEXT2 if i == 1 else TEXT, fontweight="bold" if i == 0 else "normal",
                     family="DejaVu Sans Mono" if i == 2 else "DejaVu Sans")
        y -= rh
    save(fig, "ep10_en")


FIGS = {"ep02": ep02, "ep03": ep03, "ep04": ep04, "ep05": ep05, "ep06": ep06,
        "ep07": ep07, "ep08": ep08, "ep09": ep09, "ep10": ep10}

if __name__ == "__main__":
    if not REG.exists():
        sys.exit("output/ 이 없습니다. 먼저 파이프라인을 실행하세요 (README Quick start).")
    for k in (sys.argv[1:] or FIGS):
        FIGS[k]()
