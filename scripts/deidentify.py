"""
비식별 처리 스크립트 — 실제 운전·알람 데이터를 공개판 데모 데이터로 바꾼다.

[전체 목적]
  실제 발전소 데이터의 값과 움직임은 최대한 살리고, "어느 설비의 어떤 신호를 언제 기록한 것인지"는
  알 수 없게 만든다. 이 스크립트는 그 '방법'을 보여 주기 위해 공개판에 포함되어 있다.
  실제 실행에 필요한 대응표·시간 간격·표준화 최소/최대값은 공개하지 않는 별도 폴더(--private)에만 있다.

[처리 순서]
  1. 기간 선별   : 트립·비계획정지가 없는 연속 구간만 잘라낸다.
  2. 태그 가명화 : 태그 이름·설명을 대응표의 가명으로 바꾼다(운전데이터 컬럼, 알람, 분류·규칙 파일 모두 같은 표).
  3. 값 표준화   : 아날로그 값은 태그별로 (값-최소)/(최대-최소)×100 → 0~100%. 0/1 디지털 값은 그대로.
  4. 시간 이동   : 모든 시각에 같은 간격(하루의 배수가 아님)을 더한다. 파일은 새 날짜의 자정 기준으로 다시 나눈다.
  5. 속성표 생성 : 이름의 낱말로 판정하던 정보(역할·심각도 등)를 가명화 '전에' 계산해 tag_attributes.csv에 옮긴다.
  6. 기준 파일   : 분류 명부·상관조건·기준 순서·타이밍 기준을 같은 규칙으로 변환해 data/seed/에 둔다(비고 칸은 비움).
  7. 기준값 변환 : 물리 단위 기준값을 같은 표준화 식으로 % 기준값으로 바꿔 config/thresholds.yaml에 쓴다.
                   단, 출력 관련 값은 아래 PUBLIC_OUTPUT_PCT의 정수 %로 바꿔 쓴다(실제 눈금 역산 방지).

[실행]
  python scripts/deidentify.py --source <원본 프로젝트 폴더> --private <비공개 폴더> --out <공개판 폴더>
"""
from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

import numpy as np
import pandas as pd
import yaml

ALARM_RAW_COLUMNS = ["Device Time ( Local Time )", "Device Name", "Alarm Class", "Alarm State",
                     "Variable Name", "Description", "Severity"]
CLASSIFICATION_COLS = ["Tag", "Description", "Class", "Status", "Date_Added", "Date_Resolved", "Note"]


# ------------------------------------------------------------------
# 0. 비공개 입력 읽기
# ------------------------------------------------------------------
def load_private(private_dir: Path) -> dict:
    params = json.loads((private_dir / "deid_params.json").read_text(encoding="utf-8"))
    tag_map = pd.read_csv(private_dir / "tag_map.csv", encoding="utf-8-sig")
    col_map = pd.read_csv(private_dir / "ops_column_map.csv", encoding="utf-8-sig")
    return {"params": params, "tag_map": tag_map, "col_map": col_map}


def date_strings(start: pd.Timestamp, end: pd.Timestamp) -> list[str]:
    return [d.strftime("%y%m%d") for d in pd.date_range(start.normalize() - pd.Timedelta(days=1), end.normalize(), freq="D")]


# ------------------------------------------------------------------
# 1~4. 운전데이터: 기간 선별 → 가명화 → 표준화 → 시간 이동 → 새 자정 기준 분할
# ------------------------------------------------------------------
def build_operations(src: Path, out: Path, P: dict, private_dir: Path) -> dict:
    p = P["params"]
    w0, w1 = pd.Timestamp(p["window_real_start"]), pd.Timestamp(p["window_real_end"])
    offset = pd.Timedelta(p["time_offset"])
    col_map = dict(zip(P["col_map"]["Original"], P["col_map"]["Pseudonym"]))

    parts = []
    for ds in date_strings(w0, w1):
        f = src / "data" / "processed" / "operations" / f"CC_{ds}_master.csv"
        if f.exists():
            parts.append(pd.read_csv(f, parse_dates=["Timestamp"], usecols=lambda c: c == "Timestamp" or c in col_map))
    df = pd.concat(parts, ignore_index=True).drop_duplicates("Timestamp").sort_values("Timestamp")
    df = df[(df["Timestamp"] >= w0) & (df["Timestamp"] < w1)].reset_index(drop=True)

    scale = {}
    for orig, pseudo in col_map.items():
        if orig not in df.columns:
            continue
        s = df[orig]
        vals = set(pd.unique(s.dropna()))
        if vals and vals <= {0, 1, 0.0, 1.0}:
            scale[pseudo] = {"digital": True}
            continue
        lo, hi = float(s.min()), float(s.max())
        scale[pseudo] = {"digital": False, "lo": lo, "hi": hi}
        df[orig] = (s - lo) / (hi - lo) * 100.0 if hi > lo else 0.0

    df = df.rename(columns=col_map)
    df["Timestamp"] = df["Timestamp"] + offset
    df = df[["Timestamp"] + [c for c in col_map.values() if c in df.columns]]

    op_dir = out / "data" / "raw" / "operations"
    op_dir.mkdir(parents=True, exist_ok=True)
    days = df["Timestamp"].dt.normalize()
    written = []
    for day, g in df.groupby(days):
        name = f"CC_{day.strftime('%y%m%d')}.csv"
        g.to_csv(op_dir / name, index=False, float_format="%.5f", date_format="%Y-%m-%d %H:%M:%S")
        written.append(name)

    # 표준화 최소/최대값은 비공개 폴더에만 저장
    (private_dir / "deid_scale.json").write_text(json.dumps(scale, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"✅ 운전데이터 {len(written)}개 파일 ({written[0]} ~ {written[-1]}), 컬럼 {len(df.columns) - 1}개")
    return scale


def to_pct(value: float, sc: dict) -> float:
    if sc.get("digital"):
        return value
    return (value - sc["lo"]) / (sc["hi"] - sc["lo"]) * 100.0


# ------------------------------------------------------------------
# 1~4. 알람: 기간 선별 → 가명화 → 시간 이동 → 새 자정 기준 분할
# ------------------------------------------------------------------
def variant_label(desc: str, idx: int) -> str:
    d = str(desc).lower()
    if "bad qual" in d or d.endswith(" bad"):
        return "bad quality"
    return f"variant {idx}"


def build_alarms(src: Path, out: Path, P: dict) -> tuple[dict, dict]:
    """반환: (태그별 원본 알람 DataFrame — 속성 계산용, (태그,원설명)->가명설명 사전)"""
    p = P["params"]
    w0, w1 = pd.Timestamp(p["window_real_start"]), pd.Timestamp(p["window_real_end"])
    offset = pd.Timedelta(p["time_offset"])
    tmap = P["tag_map"].set_index("Tag")

    originals, desc_maps = {}, {}
    alarm_dir = out / "data" / "raw" / "alarms"
    alarm_dir.mkdir(parents=True, exist_ok=True)
    for system in ["GT", "ST"]:
        parts = []
        for ds in date_strings(w0, w1):
            f = src / "data" / "processed" / "alarms" / f"{system}_Alarm_{ds}_processed.csv"
            if f.exists():
                parts.append(pd.read_csv(f, parse_dates=["Timestamp"]))
        df = pd.concat(parts, ignore_index=True)
        df = df[(df["Timestamp"] >= w0) & (df["Timestamp"] < w1)].copy()
        n_blank = int(df["Tag"].isna().sum())
        df = df[df["Tag"].notna()]  # 태그 이름이 비어 있는 깨진 행은 버림
        if n_blank:
            print(f"   ↳ {system}: 태그 이름이 빈 행 {n_blank}건 제외")
        df["Tag"] = df["Tag"].astype(str).str.strip()
        unknown = set(df["Tag"]) - set(tmap.index)
        if unknown:
            raise SystemExit(f"대응표에 없는 태그 {len(unknown)}개 — 대응표를 먼저 보완하세요.")
        originals[system] = df.copy()

        # 같은 태그에 설명이 여러 가지면(예: 값 이상/품질 불량) 가명 설명도 구분해서 유지 → 분류 결과 보존
        dmap = {}
        for tag, g in df.groupby("Tag"):
            descs = sorted(g["Description"].fillna("").unique(), key=lambda d: (-(g["Description"] == d).sum(), d))
            base = tmap.at[tag, "New_Description"]
            for i, d in enumerate(descs):
                dmap[(tag, d)] = base if i == 0 else f"{base} ({variant_label(d, i + 1)})"
        desc_maps[system] = dmap

        pub = pd.DataFrame({
            "Device Time ( Local Time )": (df["Timestamp"] + offset).dt.strftime("%Y-%m-%dT%H:%M:%S.%f").str[:-3],
            "Device Name": df["Device"].map(p["device_map"]).fillna("UNKNOWN"),
            "Alarm Class": df["Class"].map(p["class_map"]).fillna("OTHER"),
            "Alarm State": df["State"],
            "Variable Name": df["Tag"].map(tmap["Pseudonym"]),
            "Description": [dmap[(t, d)] for t, d in zip(df["Tag"], df["Description"].fillna(""))],
            "Severity": df["Severity"],
            "_ts": df["Timestamp"] + offset,
        }).sort_values("_ts", kind="stable")

        # 원본에서 하루치가 통째로 빠진 날은, 새 날짜 기준으로 그 공백이 절반 넘게 걸친 날의 파일을 만들지 않는다
        # (원본에 있던 '데이터 공백' 현상을 그대로 재현).
        drop_days = set()
        for md in p["real_missing_days"].get(system, []):
            gap0, gap1 = pd.Timestamp(md) + offset, pd.Timestamp(md) + pd.Timedelta(days=1) + offset
            for day in pd.date_range(gap0.normalize(), gap1.normalize(), freq="D"):
                overlap = min(gap1, day + pd.Timedelta(days=1)) - max(gap0, day)
                if overlap / pd.Timedelta(days=1) > p["missing_drop_ratio"]:
                    drop_days.add(day)

        n_files = 0
        for day, g in pub.groupby(pub["_ts"].dt.normalize()):
            if day in drop_days:
                continue
            nxt = day + pd.Timedelta(days=1)
            name = f"{system} Alarm {day.strftime('%y%m%d')}_0000 ~ {nxt.strftime('%m%d')}_0000.csv"
            g.drop(columns="_ts").to_csv(alarm_dir / name, index=False, encoding="utf-8-sig")
            n_files += 1
        print(f"✅ {system} 알람 {n_files}개 파일, {len(pub)}행 (공백 재현으로 제외한 날 {len(drop_days)}개)")
    return originals, desc_maps


# ------------------------------------------------------------------
# 5. 태그 속성표 — 이름에서 읽던 뜻을 가명화 전에 계산해 별도 칸으로 옮김
# ------------------------------------------------------------------
def load_urgency(src: Path, spec: dict, rank_map: dict) -> dict:
    """알람 설명서(비공개 파라미터가 가리키는 파일)의 조치시급도 → 숫자 등급(1~4)만 추출.
    설명서의 문구(원인·조치 등)는 옮기지 않는다."""
    path = src / spec["path"]
    result = {}
    if not path.exists():
        return result
    for _, sheet in pd.read_excel(path, sheet_name=None, header=spec["header_row"], engine="openpyxl").items():
        sheet.columns = [str(c).strip() for c in sheet.columns]
        if spec["name_col"] not in sheet.columns:
            continue
        for _, row in sheet.iterrows():
            name = str(row.get(spec["name_col"], "")).strip()
            if name and name != "nan":
                # 원래 코드와 같은 방식: 이름 끝부분이 같은 항목은 뒤에 읽은 것이 앞의 것을 덮어쓴다
                # (등급이 비어 있는 항목도 덮어쓴다 → 그 경우 등급 없음으로 처리).
                result[name.split(".")[-1].upper()] = rank_map.get(str(row.get(spec["urgency_col"], "")).strip().upper())
    return {k: v for k, v in result.items() if v}


def build_attributes(src: Path, out: Path, P: dict, originals: dict, desc_maps: dict) -> pd.DataFrame:
    p = P["params"]
    tmap = P["tag_map"].set_index("Tag")
    urgency = load_urgency(src, p["urgency_source"], p["urgency_rank"])
    kw_high, kw_med = p["severity_keywords"]["high"], p["severity_keywords"]["medium"]
    rows = []
    for system in ["GT", "ST"]:
        patterns = p["role_patterns"][system]
        causes = p["trip_cause_patterns"][system]
        for (tag, desc), pseudo_desc in desc_maps[system].items():
            text = f"{tag} {desc}".upper()
            base = "High" if any(k in text for k in kw_high) else ("Medium" if any(k in text for k in kw_med) else "Low")
            roles = [r for r, pat in patterns.items() if pat.lower() in tag.lower()]
            cause_label, cause_order = "", ""
            for i, (pat, label) in enumerate(causes):
                if pat.lower() in tag.lower():
                    roles.append("TRIP_CAUSE")
                    cause_label, cause_order = label, i + 1
                    break
            rows.append({
                "Tag": tmap.at[tag, "Pseudonym"], "Description": pseudo_desc, "System": system,
                "Urgency_Rank": urgency.get(tag.split(".")[-1].upper(), ""), "Base_Severity": base,
                "Roles": ";".join(roles), "Trip_Cause_Label": cause_label, "Trip_Cause_Order": cause_order,
                "Desc_Mentions_Trip": "Y" if "TRIP" in str(desc).upper() else "",
            })
    attr = pd.DataFrame(rows).sort_values(["System", "Tag", "Description"]).reset_index(drop=True)
    ref = out / "data" / "reference"
    ref.mkdir(parents=True, exist_ok=True)
    attr.to_csv(ref / "tag_attributes.csv", index=False, encoding="utf-8-sig")
    print(f"✅ 태그 속성표 {attr['Tag'].nunique()}개 태그 ({len(attr)}행)")
    return attr


# ------------------------------------------------------------------
# 6. 분류 명부·상관조건·기준 순서·타이밍 기준 변환 (data/seed/)
# ------------------------------------------------------------------
def shift_date(s, offset: pd.Timedelta) -> str:
    if s is None or (isinstance(s, float) and np.isnan(s)) or str(s).strip() in ("", "nan"):
        return ""
    return (pd.Timestamp(str(s)).normalize() + offset).strftime("%Y-%m-%d")


def build_seeds(src: Path, out: Path, P: dict, desc_maps: dict) -> None:
    p = P["params"]
    w0, w1 = pd.Timestamp(p["window_real_start"]), pd.Timestamp(p["window_real_end"])
    offset = pd.Timedelta(p["time_offset"])
    tmap = P["tag_map"].set_index("Tag")
    v0 = (w0 + offset).normalize()
    seed_added, seed_resolved = [(v0 + pd.Timedelta(days=d)).strftime("%Y-%m-%d") for d in p["seed_date_offset_days"]]
    cfg = src / "output" / "analysis" / "alarms"
    seed = out / "data" / "seed"
    seed.mkdir(parents=True, exist_ok=True)

    def first_desc(system, tag):
        return next(v for (t, _), v in desc_maps[system].items() if t == tag)

    for system in ["GT", "ST"]:
        known = {t for (t, _) in desc_maps[system]}
        rules = pd.read_csv(cfg / f"{system}_Correlation_Rules.csv", encoding="utf-8-sig")
        rules = rules[rules["Tag"].isin(known) & rules["Correlate_Tag"].isin(known)].copy()
        rule_tags = set(rules["Tag"])

        cls = pd.read_csv(cfg / f"{system}_Event_Classification.csv", dtype=str, encoding="utf-8-sig")
        cls = cls[cls["Tag"].isin(known)].copy()
        out_rows = []
        for _, r in cls.iterrows():
            status = "" if pd.isna(r["Status"]) else r["Status"]
            added = pd.Timestamp(r["Date_Added"]) if isinstance(r["Date_Added"], str) and r["Date_Added"] else None
            resolved = pd.Timestamp(r["Date_Resolved"]) if isinstance(r["Date_Resolved"], str) and r["Date_Resolved"] else None
            # (가) 공개 기간 이후에 내려진 결정은 공개 기간 시점의 상태로 되돌린다
            if resolved is not None and resolved >= w1:
                status, resolved = "미확인", None
            # (나) 재발로 바뀐 항목은 재발 이전 상태(상관조건이 있으면 부분완료, 없으면 완료)로 되돌려,
            #      파이프라인이 공개 데이터에서 스스로 재발을 다시 찾아내게 한다
            if status == "재발":
                status = "부분완료" if r["Tag"] in rule_tags else "완료"
            # (다) 날짜: 공개 기간 이전 날짜는 '기준 명부 작성일'(공개 데이터 시작 1~2일 전)로 모으고,
            #      기간 안의 날짜는 같은 간격만큼 이동한다. 등록일=완료일 관계(즉시 완료 여부)는 그대로 유지.
            def conv(d):
                if d is None:
                    return ""
                return shift_date(d, offset) if d >= w0.normalize() else None
            a, z = conv(added), conv(resolved)
            if a is None and z is None and resolved is not None:
                same = added is not None and added == resolved
                a, z = (seed_resolved, seed_resolved) if same else (seed_added, seed_resolved)
            else:
                a = seed_added if a is None else a
                z = seed_resolved if z is None else z
            if not status or r["Class"] == "정상이벤트":
                z = ""
            out_rows.append({"Tag": tmap.at[r["Tag"], "Pseudonym"], "Description": first_desc(system, r["Tag"]),
                             "Class": r["Class"], "Status": status if r["Class"] == "알람이벤트" else "",
                             "Date_Added": a, "Date_Resolved": z, "Note": ""})
        pd.DataFrame(out_rows, columns=CLASSIFICATION_COLS).to_csv(
            seed / f"{system}_Event_Classification.csv", index=False, encoding="utf-8-sig")

        rules["Tag"] = rules["Tag"].map(tmap["Pseudonym"])
        rules["Correlate_Tag"] = rules["Correlate_Tag"].map(tmap["Pseudonym"])
        rules["Note"] = ""
        rules.to_csv(seed / f"{system}_Correlation_Rules.csv", index=False, encoding="utf-8-sig")

        for name in [f"{system}_Golden_Standard_Sequence_final.csv", f"{system}_Timing_Checkpoints.csv"]:
            seq = pd.read_csv(cfg / name, encoding="utf-8-sig")
            missing = set(seq["Tag"]) - known
            if missing:
                print(f"   ⚠️ {name}: 공개 기간에 안 나타나는 태그 {len(missing)}개 제외")
            seq = seq[seq["Tag"].isin(known)].copy()
            seq["Description"] = [first_desc(system, t) for t in seq["Tag"]]
            seq["Tag"] = seq["Tag"].map(tmap["Pseudonym"])
            seq = seq.drop(columns=[c for c in ["Appearances"] if c in seq.columns])
            seq.to_csv(seed / name, index=False, encoding="utf-8-sig")
        print(f"✅ {system} 기준 파일: 명부 {len(out_rows)}개, 상관조건 {len(rules)}건")


# ------------------------------------------------------------------
# 7. 물리 단위 기준값 → % 기준값 (config/thresholds.yaml)
# ------------------------------------------------------------------
# 출력(GT·ST) 관련 기준값은 그대로 변환하면 소수점 값과 일정한 간격에서 실제 출력 눈금(정격 용량)을
# 거꾸로 계산할 수 있다. 그래서 출력 값만 간격이 일정하지 않은 정수 %로 따로 정해 쓴다.
# 속도 기준값은 변환 결과를 그대로 쓴다.
PUBLIC_OUTPUT_PCT = {
    "thresholds": {
        "gt_output_offline": 3, "st_output_offline": 6,
        "gt_output_normal": 40, "st_output_normal": 55,
        "gt_output_shutdown_start": 8, "st_output_shutdown_start": 17,
    },
    "gt": {"steps": [15, 25, 40, 55, 65, 80], "low_load": 15, "shutdown": 8},
    "st": {"steps": [30, 55, 85], "low_load": 30, "shutdown": 17},
    "output_band_size_pct": {"GT": 15, "ST": 30},
}


def build_thresholds(out: Path, P: dict, scale: dict) -> None:
    p = P["params"]
    col_map = dict(zip(P["col_map"]["Original"], P["col_map"]["Pseudonym"]))
    key = {role: col_map[orig] for role, orig in p["key_columns"].items()}

    def pct(role, value):
        return round(to_pct(value, scale[key[role]]), 4)

    th = {name: pct(role, val) for name, (role, val) in p["physical_thresholds"].items()}
    th.update(PUBLIC_OUTPUT_PCT["thresholds"])
    m = p["milestone_points"]

    def turbine_specs(t):
        spd, out_, vib = f"{t}_speed", f"{t}_output", f"{t}_vibration"
        s_low, s_mid, s_rat, s_near = (pct(spd, m[k]) for k in ["speed_low", "speed_mid", "speed_rated", "speed_near_rated"])
        o = PUBLIC_OUTPUT_PCT[t]
        steps, low_load = o["steps"], o["low_load"]
        up = [
            {"label": "01.<br>저속 회전", "mode": "closest", "col": spd, "target": s_low},
            {"label": "01-1. 최대 진동<br>(저속~중속)", "mode": "max", "col": vib, "when": [[spd, ">=", s_low], [spd, "<=", s_mid]]},
            {"label": "02.<br>중속 회전", "mode": "closest", "col": spd, "target": s_mid},
            {"label": "02-1. 최대 진동<br>(중속~정격)", "mode": "max", "col": vib, "when": [[spd, ">", s_mid], [spd, "<=", s_rat]]},
            {"label": "03.<br>정격 속도", "mode": "closest", "col": spd, "target": s_rat},
            {"label": "03-1. 최대 진동<br>(정격속도·저부하)", "mode": "max", "col": vib, "when": [[spd, ">", s_near], [out_, "<=", low_load]]},
        ]
        for i, v in enumerate(steps):
            up.append({"label": f"{i + 4:02d}.<br>출력 {v}%", "mode": "closest", "col": out_, "target": v})
        up.append({"label": f"{len(steps) + 4:02d}.<br>최대 출력", "mode": "max", "col": out_})
        down = [
            {"label": "01.<br>저부하", "mode": "closest", "col": out_, "target": o["shutdown"]},
            {"label": "02.<br>중속 회전", "mode": "closest", "col": spd, "target": s_mid},
            {"label": "03.<br>저속 회전", "mode": "closest", "col": spd, "target": s_low},
        ]
        return {"startup": up, "shutdown": down}

    doc = {
        "thresholds": th,
        "milestones": {"GT": turbine_specs("gt"), "ST": turbine_specs("st")},
        "output_band_size_pct": dict(PUBLIC_OUTPUT_PCT["output_band_size_pct"]),
    }
    header = ("# 이 파일은 scripts/deidentify.py가 자동으로 만든다 — 직접 고치지 말 것.\n"
              "# 모든 값은 태그별 0~100% 표준화 기준. 마일스톤 'col'은 config/settings.yaml의 columns 역할 이름.\n"
              "# 출력 관련 값은 실제 눈금을 역산할 수 없도록 간격이 일정하지 않은 정수 %로 정했다(PUBLIC_OUTPUT_PCT).\n")
    (out / "config" / "thresholds.yaml").write_text(header + yaml.safe_dump(doc, allow_unicode=True, sort_keys=False), encoding="utf-8")
    print("✅ 기준값(%) → config/thresholds.yaml")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--source", required=True, type=Path)
    ap.add_argument("--private", required=True, type=Path)
    ap.add_argument("--out", required=True, type=Path)
    args = ap.parse_args()
    P = load_private(args.private)
    scale = build_operations(args.source, args.out, P, args.private)
    originals, desc_maps = build_alarms(args.source, args.out, P)
    build_attributes(args.source, args.out, P, originals, desc_maps)
    build_seeds(args.source, args.out, P, desc_maps)
    build_thresholds(args.out, P, scale)


if __name__ == "__main__":
    main()
