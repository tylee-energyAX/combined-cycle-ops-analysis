"""
합성(가짜) 데이터 생성기 — 빠른 시험용

[목적]
  공개 데모 데이터(data/raw/)와 별개로, 난수로 만든 3일치 운전·알람 원본 파일로 파이프라인이 끝까지 도는지
  몇 분 안에 확인하고 싶을 때 쓴다. 실제 발전소 데이터는 전혀 쓰지 않는다.

[동작]
  1. --out 으로 지정한 새 폴더에 코드(src/, dashboard.py, config/, data/reference/, data/seed/)를 복사한다.
     (공개 데모 데이터와 섞이지 않게 하기 위함)
  2. 그 폴더의 data/raw/ 에 3일치 합성 원본 파일을 만든다.
     시나리오: 1일차 정지 → 2일차 기동·정상운전 → 3일차 정지
     --open-cycle 을 주면 3일차에도 정지하지 않고 운전 중으로 끝난다(→ 진행 중 보고서를 볼 수 있음).
  3. 이후 그 폴더에서 파이프라인을 실행하면 된다.

[실행]
  python scripts/generate_sample_data.py --out ../cc_quicktest
  cd ../cc_quicktest
  python src/1_preprocess_alarms.py && python src/1_preprocess_operations.py
  python src/2_classify_alarms.py && python src/5_generate_cycle_report.py
"""
from __future__ import annotations

import argparse
import shutil
from pathlib import Path

import numpy as np
import pandas as pd
import yaml

ROOT = Path(__file__).resolve().parent.parent
COPY_ITEMS = ["src", "dashboard.py", "requirements.txt", "config", ".streamlit", "data/reference", "data/seed"]
START_DAY = pd.Timestamp("2030-06-01")
rng = np.random.default_rng(7)
OPEN_CYCLE = False  # True면 마지막 날까지 정지하지 않음 (main()에서 --open-cycle로 설정)


def copy_project(out: Path) -> None:
    for item in COPY_ITEMS:
        src, dst = ROOT / item, out / item
        if not src.exists():
            continue
        if src.is_dir():
            shutil.copytree(src, dst, dirs_exist_ok=True, ignore=shutil.ignore_patterns("__pycache__"))
        else:
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)


def load_factor(ts: pd.Timestamp) -> float:
    """0=정지, 1=정상운전. 2일차 06:00~08:00 기동(서서히 증가), 3일차 02:00~03:00 정지(감소)."""
    start, normal = START_DAY + pd.Timedelta(days=1, hours=6), START_DAY + pd.Timedelta(days=1, hours=8)
    stop0, stop1 = START_DAY + pd.Timedelta(days=2, hours=2), START_DAY + pd.Timedelta(days=2, hours=3)
    if OPEN_CYCLE:
        stop0 = stop1 = START_DAY + pd.Timedelta(days=30)
    if ts < start or ts >= stop1:
        return 0.0
    if ts < normal:
        return (ts - start) / (normal - start)
    if ts >= stop0:
        return 1.0 - (ts - stop0) / (stop1 - stop0)
    return 1.0


def make_operations(out: Path, cfg: dict) -> None:
    cols = list(dict.fromkeys(list(cfg["chart_tags"]["GT"]) + list(cfg["chart_tags"]["ST"])))
    key = cfg["columns"]
    op_dir = out / "data" / "raw" / "operations"
    op_dir.mkdir(parents=True, exist_ok=True)
    for d in range(3):
        day = START_DAY + pd.Timedelta(days=d)
        ts = pd.date_range(day, day + pd.Timedelta(hours=23, minutes=59), freq="1min")
        lf = np.array([load_factor(t) for t in ts])
        df = pd.DataFrame({"Timestamp": ts})
        for c in cols:
            df[c] = np.clip(lf * rng.uniform(55, 90) + rng.normal(0, 0.8, len(ts)), 0, 100)
        # 속도는 기동 초반에 먼저 정격 근처까지 오르고, 출력은 그 뒤에 오르는 모양으로
        for t in ("gt", "st"):
            df[key[f"{t}_speed"]] = np.clip(np.minimum(lf * 3.0, 1.0) * 95 + rng.normal(0, 0.2, len(ts)), 0, 100)
            df[key[f"{t}_output"]] = np.clip(np.maximum(lf - 0.3, 0) / 0.7 * 85 + rng.normal(0, 0.5, len(ts)), 0, 100)
        df.to_csv(op_dir / f"CC_{day.strftime('%y%m%d')}.csv", index=False, float_format="%.4f")


def make_alarms(out: Path) -> None:
    attr = pd.read_csv(ROOT / "data" / "reference" / "tag_attributes.csv", dtype=str).fillna("")
    alarm_dir = out / "data" / "raw" / "alarms"
    alarm_dir.mkdir(parents=True, exist_ok=True)
    roles = {r: attr.loc[attr["Roles"].str.contains(r), "Tag"].iloc[0] for r in ["GT_START", "GT_SYNC", "ST_START", "ST_SYNC"]}
    start, stop = START_DAY + pd.Timedelta(days=1, hours=6), START_DAY + pd.Timedelta(days=2, hours=2)
    events = {"GT": [], "ST": []}
    # 기동·정지 기준 신호(속성표 Roles 칸으로 찾은 태그)
    events["GT"] += [(start - pd.Timedelta(minutes=2), roles["GT_START"], "ALARMED"),
                     (start + pd.Timedelta(minutes=40), roles["GT_SYNC"], "ALARMED")]
    events["ST"] += [(start + pd.Timedelta(minutes=70), roles["ST_START"], "ALARMED"),
                     (start + pd.Timedelta(minutes=60), roles["ST_SYNC"], "ALARMED")]
    if not OPEN_CYCLE:
        events["GT"].append((stop + pd.Timedelta(minutes=50), roles["GT_SYNC"], "NORMAL"))
        events["ST"].append((stop + pd.Timedelta(minutes=45), roles["ST_SYNC"], "NORMAL"))
    # 그 밖의 알람: 속성표에서 임의로 고른 태그가 하루 중 무작위 시각에 발생/복귀
    for system in ["GT", "ST"]:
        pool = attr[(attr["System"] == system) & (attr["Roles"] == "")]["Tag"].drop_duplicates().sample(12, random_state=3).tolist()
        for _ in range(90):
            t = START_DAY + pd.Timedelta(seconds=int(rng.integers(0, 3 * 86400)))
            tag = pool[rng.integers(0, len(pool))]
            events[system] += [(t, tag, "ALARMED"), (t + pd.Timedelta(seconds=int(rng.integers(5, 600))), tag, "NORMAL")]
    desc = attr.drop_duplicates("Tag").set_index("Tag")["Description"]
    device = {"GT": "GT", "ST": "ST"}
    for system, rows in events.items():
        df = pd.DataFrame(rows, columns=["ts", "tag", "state"]).sort_values("ts")
        for d in range(3):
            day = START_DAY + pd.Timedelta(days=d)
            g = df[(df["ts"] >= day) & (df["ts"] < day + pd.Timedelta(days=1))]
            pd.DataFrame({
                "Device Time ( Local Time )": g["ts"].dt.strftime("%Y-%m-%dT%H:%M:%S.%f").str[:-3],
                "Device Name": device[system], "Alarm Class": "ALERT", "Alarm State": g["state"],
                "Variable Name": g["tag"], "Description": g["tag"].map(desc), "Severity": 1,
            }).to_csv(alarm_dir / f"{system} Alarm {day.strftime('%y%m%d')}_0000 ~ {(day + pd.Timedelta(days=1)).strftime('%m%d')}_0000.csv",
                      index=False, encoding="utf-8-sig")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", required=True, type=Path, help="새로 만들 시험용 폴더(이미 있으면 중단)")
    ap.add_argument("--open-cycle", action="store_true", help="마지막 날까지 운전 중으로 끝냄(진행 중 보고서 확인용)")
    args = ap.parse_args()
    global OPEN_CYCLE
    OPEN_CYCLE = args.open_cycle
    out = args.out.resolve()
    if out.exists() and any(out.iterdir()):
        raise SystemExit(f"{out} 폴더가 이미 있고 비어 있지 않습니다 — 다른 이름을 지정하세요.")
    copy_project(out)
    cfg = yaml.safe_load((ROOT / "config" / "settings.yaml").read_text(encoding="utf-8"))
    cfg["demo"]["today"] = (START_DAY + pd.Timedelta(days=3)).strftime("%Y-%m-%d")
    cfg["report"]["cycle_numbering_base_date"] = START_DAY.strftime("%Y-%m-%d")
    (out / "config" / "settings.yaml").write_text(yaml.safe_dump(cfg, allow_unicode=True, sort_keys=False), encoding="utf-8")
    make_operations(out, cfg)
    make_alarms(out)
    print(f"✅ 합성 데이터 3일치 생성 완료: {out}")
    print("   (난수로 만든 가짜 데이터입니다 — 화면·흐름 확인용이며 분석 결과에 의미는 없습니다)")


if __name__ == "__main__":
    main()
