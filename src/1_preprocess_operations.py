from __future__ import annotations
from pathlib import Path
from typing import Union
import sys
import re
import json

import pandas as pd
import numpy as np
from plotly.subplots import make_subplots
import plotly.graph_objects as go

PathLike = Union[str, Path]

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common

# =========================
# 핵심 컬럼과 판정 기준값 (모두 config/에서 읽음 — 값은 0~100% 표준화 기준)
# =========================
COL_GT_OUTPUT = common.column("gt_output")
COL_GT_SPEED = common.column("gt_speed")
COL_ST_OUTPUT = common.column("st_output")
COL_ST_SPEED = common.column("st_speed")

GT_OUTPUT_OFFLINE_THRESHOLD = common.threshold("gt_output_offline")
GT_SPEED_OFFLINE_THRESHOLD = common.threshold("gt_speed_offline")
GT_SPEED_CRANK_THRESHOLD = common.threshold("gt_speed_crank")

ST_OUTPUT_OFFLINE_THRESHOLD = common.threshold("st_output_offline")
ST_SPEED_OFFLINE_THRESHOLD = common.threshold("st_speed_offline")
ST_SPEED_ROLLING_THRESHOLD = common.threshold("st_speed_rolling")

GT_OUTPUT_NORMAL_THRESHOLD = common.threshold("gt_output_normal")
ST_OUTPUT_NORMAL_THRESHOLD = common.threshold("st_output_normal")

GT_OUTPUT_SHUTDOWN_START_THRESHOLD = common.threshold("gt_output_shutdown_start")
ST_OUTPUT_SHUTDOWN_START_THRESHOLD = common.threshold("st_output_shutdown_start")

# 데이터 품질(고착값) 검출 대상 컬럼과 최소 연속 길이(분, 1분 주기 가정).
# 4시간 이상 완전히 같은 값만 이상으로 본다 — 정지 후 출력 0 유지, 정격속도 유지처럼
# 물리적으로 정상인 짧은/중간 길이의 평탄 구간을 잘못 잡지 않기 위함.
STUCK_CHECK_COLS = common.stuck_check_columns()
STUCK_MIN_RUN = int(common.settings()["stuck_check"]["min_run_minutes"])

# =========================
# 알람 기준 경계 확정용 기준 신호 (Tag, State)
# 태그 이름이 아니라 태그 속성표(data/reference/tag_attributes.csv)의 Roles 칸으로 찾는다.
#   GT_START = 기동 개시 허가 신호, GT_SYNC/ST_SYNC = 발전기 차단기 신호(ALARMED=투입, NORMAL=개방)
#   ST_START = 증기터빈 부하 인계(기동 기준) 신호
# 타이밍 기준 파일(Timing_Checkpoints)도 같은 신호를 기동/정지 기준시점으로 쓴다.
# =========================
GT_START_ANCHOR = (common.role_tag("GT_START"), "ALARMED")
GT_SYNC_ANCHOR = (common.role_tag("GT_SYNC"), "ALARMED")   # 병입(계통연결)
GT_STOP_ANCHOR = (common.role_tag("GT_SYNC"), "NORMAL")    # 분리(정지)
ST_START_ANCHOR = (common.role_tag("ST_START"), "ALARMED")
ST_SYNC_ANCHOR = (common.role_tag("ST_SYNC"), "ALARMED")   # 병입(계통연결)
ST_STOP_ANCHOR = (common.role_tag("ST_SYNC"), "NORMAL")    # 분리(정지)
BOUNDARY_SEARCH_MARGIN = pd.Timedelta(minutes=30)   # 평시 탐색창 여유
BOUNDARY_MAX_STUCK_LOOKBACK = pd.Timedelta(hours=12)  # 고착구간 역추적 최대 한도

# 마스터 보호 트립 신호(속성 MASTER_TRIP)는 '이상 트립'과 '정상 정지 절차' 모두에서 뜨는 집계 신호라
# 트립 여부 자체를 판별하는 데는 못 쓴다. 실제 원인을 구분하려면 세부 원인 신호(속성 TRIP_CAUSE —
# 과속, 진동, 화염 상실 등)가 있는지 봐야 하며, 나타나면 확정적 근거가 된다.
MASTER_TRIP_TAGS = {"GT": common.tags_with_role("MASTER_TRIP", "GT"), "ST": common.tags_with_role("MASTER_TRIP", "ST")}
GT_FAULT_CAUSE_TAGS = dict(common.trip_cause_tags("GT"))
ST_FAULT_CAUSE_TAGS = dict(common.trip_cause_tags("ST"))

# =========================
# Load helpers
# =========================
def normalize_cell(value: object) -> str:
    if pd.isna(value): return ""
    return re.sub(r"\s+", " ", str(value).strip())

def make_unique_columns(columns: list[str]) -> list[str]:
    seen, result = {}, []
    for col in columns:
        if col not in seen:
            seen[col] = 1
            result.append(col)
        else:
            seen[col] += 1
            result.append(f"{col}__{seen[col]}")
    return result

def find_header_row(raw_df: pd.DataFrame) -> int:
    """설정 파일의 header_required_columns 중 2개 이상이 보이는 첫 줄을 헤더로 본다."""
    required = {str(c).strip().lower() for c in common.settings()["header_required_columns"]}
    for idx in range(min(50, len(raw_df))):
        cells = {str(x).strip().lower() for x in raw_df.iloc[idx].tolist()}
        if len(required & cells) >= 2: return idx
    raise ValueError("헤더 행을 찾지 못했습니다.")

def find_timestamp_col_index(raw_df: pd.DataFrame, h_idx: int) -> int:
    keywords = ["timestamp", "time", "date", "시간", "일시"]
    for offset in [1, 0, 2]:
        if 0 <= h_idx + offset < len(raw_df):
            row = [str(v).lower() for v in raw_df.iloc[h_idx + offset].tolist()]
            for i, v in enumerate(row):
                if any(k in v for k in keywords): return i
    # 'Timestamp' 글자가 없는 파일(그 칸에 날짜값이 들어있는 경우) 대비:
    # 헤더 아래 몇 줄에서 날짜로 읽히는 값이 가장 많은 열을 시간 열로 본다.
    sample = raw_df.iloc[h_idx + 1:h_idx + 21]
    best_i, best_n = 0, 0
    for i in range(sample.shape[1]):
        col = sample.iloc[:, i]
        if pd.api.types.is_numeric_dtype(col): continue  # 숫자 열은 날짜로 오인하지 않도록 제외
        n = pd.to_datetime(col, errors="coerce", format="mixed").notna().sum()
        if n > best_n: best_i, best_n = i, n
    return best_i if best_n >= 5 else 0

def load_raw_data(file_path: PathLike) -> pd.DataFrame:
    file_path = Path(file_path)
    if file_path.suffix.lower() == '.csv':
        raw_df = pd.read_csv(file_path, header=None, low_memory=False)
    else:
        raw_df = pd.read_excel(file_path, header=None)
    
    h_idx = find_header_row(raw_df)
    ts_idx = find_timestamp_col_index(raw_df, h_idx)
    
    raw_header = [normalize_cell(v) for v in raw_df.iloc[h_idx].tolist()]
    header = [ "Timestamp" if i == ts_idx else (f"EMPTY_COL_{i}" if col == "" or col.startswith("Unnamed:") else col) for i, col in enumerate(raw_header)]
    
    df = raw_df.iloc[h_idx + 1:].copy()
    df.columns = make_unique_columns(header)
    # 헤더 바로 아래 'Value' 표시 행은 데이터가 아님 → 제거.
    # (시간칸에 날짜가 들어간 파일은 이 행이 데이터로 섞여 엉뚱한 시각의 빈 행이 생길 수 있음)
    if len(df) and any(str(v).strip().lower() == "value" for v in df.iloc[0].tolist()):
        df = df.iloc[1:]
    
    cols_to_drop = [c for c in df.columns if str(c).strip() in ["0", "0.0", "index", "No", "NO"] or str(c).startswith(("EMPTY_COL_", "Unnamed"))]
    df = df.drop(columns=cols_to_drop, errors="ignore")
    
    df["Timestamp"] = pd.to_datetime(df["Timestamp"], errors="coerce", format="mixed")
    df = df.dropna(subset=["Timestamp"])
    
    for col in df.columns:
        if col != "Timestamp": df[col] = pd.to_numeric(df[col], errors="coerce")

    return df.sort_values("Timestamp", kind="stable").reset_index(drop=True)

# =========================
# State classification
# =========================
def add_gt_st_states(df: pd.DataFrame) -> pd.DataFrame:
    df["gt_state"] = np.where(df[COL_GT_OUTPUT] >= GT_OUTPUT_NORMAL_THRESHOLD, "base",
                     np.where(df[COL_GT_OUTPUT] < GT_OUTPUT_OFFLINE_THRESHOLD, 
                              np.where(df[COL_GT_SPEED] >= GT_SPEED_CRANK_THRESHOLD, "cranking", "off"), "loading"))
    
    df["st_state"] = np.where(df[COL_ST_OUTPUT] >= ST_OUTPUT_NORMAL_THRESHOLD, "base",
                     np.where(df[COL_ST_OUTPUT] < ST_OUTPUT_OFFLINE_THRESHOLD, 
                              np.where(df[COL_ST_SPEED] >= ST_SPEED_ROLLING_THRESHOLD, "rolling", "off"), "loading"))
    return df

def _build_off_mask(boundaries: dict | None, timestamps: list[pd.Timestamp], fallback_off: list[bool]) -> list[bool]:
    """확정된 기동/정지 경계 리스트(boundaries={'starts':[...],'stops':[...]})로 각 시각의 '정지 상태' 여부를
    채웁니다. boundaries가 없으면(하위 호환/폴백) 순수 임계값 기반 fallback_off를 그대로 씁니다.
    최초 이벤트 이전 구간은 그 날 첫 행의 순간값(fallback_off[0])을 그대로 가정합니다."""
    if not boundaries or (not boundaries.get("starts") and not boundaries.get("stops")):
        return fallback_off
    events = sorted([(t, "start") for t in boundaries.get("starts", [])] + [(t, "stop") for t in boundaries.get("stops", [])])
    off = [False] * len(timestamps)
    state_off = fallback_off[0] if fallback_off else False
    ei = 0
    for i, ts in enumerate(timestamps):
        while ei < len(events) and events[ei][0] <= ts:
            state_off = (events[ei][1] == "stop")
            ei += 1
        off[i] = state_off
    return off

def add_cc_state(df: pd.DataFrame, prev_state: str | None = None,
                  gt_boundaries: dict | None = None, st_boundaries: dict | None = None) -> pd.DataFrame:
    """GT/ST 확정 경계(gt_boundaries/st_boundaries, build_confirmed_boundaries() 결과 — 운전데이터와 알람을
    독립적으로 판정한 뒤 매칭·확정한 값)로 '지금 GT/ST가 정지 상태인가'를 판정해 cc_state를 매깁니다.
    경계가 없으면(테스트 등) 순수 임계값으로 폴백 — 상태전이 규칙과 normal 진입(정격출력 도달) 판정 자체는
    기존과 동일하게 유지."""
    timestamps = df["Timestamp"].tolist()
    n = len(timestamps)
    gt_out, gt_spd = df[COL_GT_OUTPUT].tolist(), df[COL_GT_SPEED].tolist()
    st_out, st_spd = df[COL_ST_OUTPUT].tolist(), df[COL_ST_SPEED].tolist()

    fallback_gt_off = [bool(not pd.isna(gt_out[i]) and not pd.isna(gt_spd[i]) and gt_out[i] < GT_OUTPUT_OFFLINE_THRESHOLD and gt_spd[i] <= GT_SPEED_CRANK_THRESHOLD) for i in range(n)]
    fallback_st_off = [bool(not pd.isna(st_out[i]) and not pd.isna(st_spd[i]) and st_out[i] < ST_OUTPUT_OFFLINE_THRESHOLD and st_spd[i] <= ST_SPEED_ROLLING_THRESHOLD) for i in range(n)]
    gt_off = _build_off_mask(gt_boundaries, timestamps, fallback_gt_off)
    st_off = _build_off_mask(st_boundaries, timestamps, fallback_st_off)

    cc_states = []
    # 💡 전날 마지막 상태를 이어받음 (자정 경계에서 진행 중이던 기동/정지가
    # 그날 첫 행의 순간값만으로 재추측되어 오분류되는 것을 방지).
    # "unknown"은 상태 머신에 대응 분기가 없으므로 이어받지 않고 휴리스틱으로 대체.
    if prev_state is not None and prev_state in ("normal", "stop", "starting", "shutdown"):
        prev = prev_state
    else:
        g0, s0 = gt_out[0], st_out[0]
        first_normal = not pd.isna(g0) and not pd.isna(s0) and g0 >= GT_OUTPUT_NORMAL_THRESHOLD and s0 >= ST_OUTPUT_NORMAL_THRESHOLD
        prev = "normal" if first_normal else ("stop" if (gt_off[0] and st_off[0]) else "starting")

    for i in range(n):
        g_out, g_spd, s_out, s_spd = gt_out[i], gt_spd[i], st_out[i], st_spd[i]
        if any(pd.isna(v) for v in [g_out, g_spd, s_out, s_spd]):
            cc_states.append("unknown"); continue

        is_stop = gt_off[i] and st_off[i]
        is_normal = (g_out >= GT_OUTPUT_NORMAL_THRESHOLD and s_out >= ST_OUTPUT_NORMAL_THRESHOLD)
        # is_stop을 is_normal보다 먼저 확인 — is_stop은 알람으로 확정된 경계 기반이라 원시 임계값보다
        # 우선한다. 확정된 정지 구간 동안 원시값이 고착돼 is_normal도 계속 True로 나오는 모순이 생기면,
        # is_stop을 우선해 매분 stop↔normal 깜빡임을 방지함.
        if prev == "stop": cc = "stop" if is_stop else ("normal" if is_normal else "starting")
        elif prev == "starting": cc = "stop" if is_stop else ("normal" if is_normal else "starting")
        elif prev == "normal": cc = "stop" if is_stop else ("shutdown" if g_out <= GT_OUTPUT_SHUTDOWN_START_THRESHOLD else "normal")
        elif prev == "shutdown": cc = "stop" if is_stop else "shutdown"

        cc_states.append(cc)
        prev = cc
    df["cc_state"] = cc_states
    return df

def add_cc_events(df: pd.DataFrame) -> pd.DataFrame:
    df["cc_event"] = "none"
    df["segment_id"] = (df["cc_state"] != df["cc_state"].shift(1)).cumsum()
    seg_states = df.groupby("segment_id")["cc_state"].first()
    state_list, seg_idx_list = seg_states.tolist(), seg_states.index.tolist()

    for i in range(1, len(state_list)):
        if state_list[i] == "stop":
            if state_list[i-1] == "starting":
                df.loc[df["segment_id"] == seg_idx_list[i], "cc_event"] = "trip_during_normal" if (i >= 2 and state_list[i-2] == "normal") else "trip_during_start"
            elif state_list[i-1] == "normal":
                df.loc[df["segment_id"] == seg_idx_list[i], "cc_event"] = "trip_during_normal"
    return df

def add_cycle_id(df: pd.DataFrame, prev_cycle_id: int | None = None, prev_broad_state: str | None = None) -> pd.DataFrame:
    """cc_state가 stop -> (starting/normal/shutdown)으로 바뀔 때마다 Cycle_ID를 1씩 증가시켜,
    기동~운전~정지 하나의 사이클에 날짜 경계를 넘어 영속되는 번호를 부여합니다.
    (2_classify_alarms.py의 Broad_State='stop'|'operation' 개념을 날짜 간 이어지도록 확장한 것)
    'unknown'은 직전 broad_state를 그대로 유지해 센서 결측으로 사이클이 끊기지 않게 합니다."""
    cycle_ids = []
    cycle_id = prev_cycle_id if prev_cycle_id is not None else 0
    broad_state = prev_broad_state  # 'stop' | 'operation' | None(이력 없음)

    for state in df["cc_state"]:
        if state == "unknown":
            current_broad = broad_state if broad_state is not None else "stop"
        else:
            current_broad = "stop" if state == "stop" else "operation"

        if broad_state != "operation" and current_broad == "operation":
            cycle_id += 1
        broad_state = current_broad
        cycle_ids.append(cycle_id)

    df["Cycle_ID"] = cycle_ids
    return df

def flag_stuck_values(df: pd.DataFrame, prev_tail: pd.DataFrame | None = None,
                       cols: list[str] = STUCK_CHECK_COLS, min_run: int = STUCK_MIN_RUN) -> pd.DataFrame:
    """센서/이력 통신 이상으로 값이 오랫동안 완전히 동일하게 고착된 구간을 태그별로 표시합니다
    (터빈 속도/출력 같은 연속 계측값이 수십 분씩 비트 단위로 동일하면 실제 물리적 정상 상태가 아니라
    계측/통신 이상일 가능성이 높음). prev_tail이 주어지면 전날 말미부터 이어지는 고착 구간도
    자정 경계에서 끊기지 않고 정확히 검출합니다(당일 행만 플래그로 기록)."""
    for col in cols:
        flag_col = f"{col}_STUCK"
        if col not in df.columns:
            df[flag_col] = False
            continue
        prev_vals = prev_tail[col].tolist() if (prev_tail is not None and col in prev_tail.columns) else []
        vals = prev_vals + df[col].tolist()
        offset = len(prev_vals)
        n = len(vals)
        stuck = [False] * n
        run_start = 0
        for i in range(1, n + 1):
            if i == n or vals[i] != vals[i - 1]:
                if i - run_start >= min_run:
                    for j in range(run_start, i):
                        stuck[j] = True
                run_start = i
        df[flag_col] = stuck[offset:]
    return df

def find_preceding_stuck_start(df: pd.DataFrame, seg_start: pd.Timestamp, cols: list[str] = STUCK_CHECK_COLS,
                                max_lookback: pd.Timedelta = BOUNDARY_MAX_STUCK_LOOKBACK) -> pd.Timestamp:
    """seg_start 직전까지 이어지는 STUCK(고착값) 구간이 있으면 그 시작 시각을 반환합니다(없으면 seg_start 그대로).
    운전데이터가 오래 고착돼 있으면 실제 전환 시각이 임계값이 인식한 시각보다 훨씬 이전일 수 있어(데이터는
    늦게 정지를 인식했지만 알람상 실제 트립은 몇 시간 전이었던 사례가 있었음), 알람 검색 창을 이 시각까지
    넓혀서 놓치지 않도록 함. flag_stuck_values()가 이미 계산해 둔 {col}_STUCK 컬럼을 사용."""
    window = df[(df["Timestamp"] < seg_start) & (df["Timestamp"] >= seg_start - max_lookback)].sort_values("Timestamp")
    if window.empty:
        return seg_start
    earliest = seg_start
    for col in cols:
        flag_col = f"{col}_STUCK"
        if flag_col not in window.columns:
            continue
        run_start = seg_start
        for _, row in window[::-1].iterrows():
            if row[flag_col]:
                run_start = row["Timestamp"]
            else:
                break
        earliest = min(earliest, run_start)
    return earliest

def detect_opdata_candidates(df: pd.DataFrame, turbine: str) -> list[dict]:
    """GT 또는 ST 하나만 놓고, 운전데이터(gt_state/st_state)만으로 기동/정지 후보 시각을 산출합니다.
    'off'였다가 벗어나면 기동후보, 'off'가 아니었다가 'off'로 돌아오면 정지후보. gt_state/st_state의 'off' 정의
    (출력<오프라인임계 AND 속도<=크랭킹임계)는 기존 is_stop의 터빈별 절반과 동일 — 값 하나가 결측이면 그 행은 건너뜀
    (전후 값으로 판단, unknown 구간 때문에 후보가 끊기지 않게 함)."""
    state_col = "gt_state" if turbine == "GT" else "st_state"
    stuck_cols = [f"{COL_GT_OUTPUT}_STUCK", f"{COL_GT_SPEED}_STUCK"] if turbine == "GT" else [f"{COL_ST_OUTPUT}_STUCK", f"{COL_ST_SPEED}_STUCK"]
    valid = df[df[state_col].notna()].reset_index(drop=True)
    if valid.empty:
        return []
    states = valid[state_col].tolist()
    timestamps = valid["Timestamp"].tolist()
    stuck_any = None
    if all(c in valid.columns for c in stuck_cols):
        stuck_any = (valid[stuck_cols[0]] | valid[stuck_cols[1]]).tolist()

    candidates = []
    prev_off = states[0] == "off"
    for i in range(1, len(states)):
        cur_off = states[i] == "off"
        if cur_off != prev_off:
            reliable = (not stuck_any[i]) if stuck_any is not None else True
            candidates.append({"time": timestamps[i], "kind": "stop" if cur_off else "start", "reliable": reliable})
        prev_off = cur_off
    return candidates

def had_shutdown_ramp(df: pd.DataFrame, off_time: pd.Timestamp, out_col: str, threshold: float,
                       lookback: pd.Timedelta = pd.Timedelta(minutes=5)) -> bool:
    """off_time(운전데이터가 정지 도달을 인식한 시각) 몇 분 전에 이미 출력이 SHUTDOWN_START_THRESHOLD 밑으로
    내려가 있었는지 확인합니다 — 그렇다면 정상 감속 램프를 거친 것으로, 차단기(분리) 알람 기준 신호를 정지 확정에
    쓰면 안 됩니다(차단기 NORMAL은 램프의 '시작' 신호일 뿐이라 여기 쓰면 정상 감속 구간이 통째로 지워지는
    문제가 생김). False면(급락) 트립 가능성 — 기준 신호 적용 대상."""
    check_time = off_time - lookback
    window = df[(df["Timestamp"] >= check_time - pd.Timedelta(minutes=2)) & (df["Timestamp"] <= check_time)]
    if window.empty or out_col not in window.columns:
        return False
    val = window[out_col].iloc[-1]
    return bool(not pd.isna(val) and val < threshold)

def parse_offset_to_seconds(s: object) -> float:
    s = str(s).strip()
    sign = -1.0 if s.startswith('-') else 1.0
    m = re.search(r'(\d+)m', s)
    sec = re.search(r'(\d+)s', s)
    return sign * ((int(m.group(1)) if m else 0) * 60 + (int(sec.group(1)) if sec else 0))

def load_timing_checkpoints(project_root: Path) -> dict:
    """output/analysis/alarms/{GT,ST}_Timing_Checkpoints.csv를 읽어
    {"GT": {"starting": [...], "shutdown": [...]}, "ST": {...}} 형태로 반환합니다(파일 없으면 빈 리스트).
    3_evaluate_health.py의 load_config()와 같은 포맷을 가볍게 재구현."""
    result = {"GT": {"starting": [], "shutdown": []}, "ST": {"starting": [], "shutdown": []}}
    for turbine in ["GT", "ST"]:
        path = project_root / "output" / "analysis" / "alarms" / f"{turbine}_Timing_Checkpoints.csv"
        if not path.exists():
            continue
        cp_df = pd.read_csv(path)
        for _, row in cp_df.iterrows():
            seq = str(row["Sequence_Type"]).strip().lower()
            if seq not in result[turbine]:
                continue
            result[turbine][seq].append({
                "Tag": str(row["Tag"]).strip(),
                "State": str(row["State"]).strip().upper(),
                "Offset_Sec": parse_offset_to_seconds(row["Avg_Time_From_Start"]),
            })
        for seq in ["starting", "shutdown"]:
            result[turbine][seq].sort(key=lambda x: x["Offset_Sec"])
    return result

def detect_alarm_candidates(alarms: pd.DataFrame, checkpoints: list[dict], anchor: tuple[str, str]) -> list[dict]:
    """alarms에서 anchor(태그+상태)가 나타나는 모든 시각을 후보로 삼고, 각 후보를 기준(offset 0)으로 삼아
    checkpoints의 나머지 항목이 목표 오프셋 근방(±목표오프셋의 30%, 최소 ±2분)에서 나타나는 비율(coverage)을
    계산합니다. checkpoints가 비어 있으면(Timing_Checkpoints.csv 없음) coverage=1.0(앵커만으로 신뢰)."""
    if alarms is None or alarms.empty:
        return []
    tag, state = anchor
    hits = alarms[(alarms["Tag"].astype(str).str.strip() == tag) &
                  (alarms["State"].astype(str).str.upper() == state)]
    if hits.empty:
        return []
    candidates = []
    for t0 in sorted(hits["Timestamp"].unique()):
        t0 = pd.Timestamp(t0)
        if not checkpoints:
            candidates.append({"time": t0, "coverage": 1.0, "matched": 0, "total": 0})
            continue
        matched = 0
        for cp in checkpoints:
            target = t0 + pd.Timedelta(seconds=cp["Offset_Sec"])
            tol = max(pd.Timedelta(seconds=abs(cp["Offset_Sec"]) * 0.3), pd.Timedelta(minutes=2))
            win = alarms[(alarms["Timestamp"] >= target - tol) & (alarms["Timestamp"] <= target + tol) &
                         (alarms["Tag"] == cp["Tag"]) & (alarms["State"].astype(str).str.upper() == cp["State"])]
            if not win.empty:
                matched += 1
        candidates.append({"time": t0, "coverage": matched / len(checkpoints), "matched": matched, "total": len(checkpoints)})
    return candidates

def reconcile_boundary(opdata_cand: dict, alarm_candidates: list[dict], df: pd.DataFrame,
                        margin: pd.Timedelta = BOUNDARY_SEARCH_MARGIN, coverage_threshold: float = 0.5) -> dict:
    """운전데이터 후보 하나를 그 주변 알람 후보들과 대조해 최종 확정 시각을 결정합니다.
    탐색창은 기본 ±margin, 단 운전데이터 후보 직전에 고착구간이 있으면 그 시작 시점까지 확장(최대 12시간,
    find_preceding_stuck_start 재사용)."""
    center = opdata_cand["time"]
    stuck_from = find_preceding_stuck_start(df, center)
    w_start = min(center - margin, stuck_from)
    w_end = center + margin
    in_window = [c for c in alarm_candidates if w_start <= c["time"] <= w_end]
    good = [c for c in in_window if c["coverage"] >= coverage_threshold]
    if good:
        best = min(good, key=lambda c: abs((c["time"] - center).total_seconds()))
        return {"time": best["time"], "source": "alarm", "detail": f"커버리지 {best['matched']}/{best['total']}" if best["total"] else "앵커만"}
    if opdata_cand["reliable"]:
        return {"time": center, "source": "opdata", "detail": "알람 커버리지 부족(타이밍체크 미준수)" if in_window else "탐색창 내 알람 없음"}
    return {"time": center, "source": "opdata_low_confidence", "detail": "운전데이터 고착 + 알람 커버리지 부족"}

def build_confirmed_boundaries(df: pd.DataFrame, turbine: str, alarms: pd.DataFrame, checkpoints: dict) -> dict:
    """turbine('GT'|'ST')의 확정된 기동/정지 경계 리스트를 반환합니다: {"starts": [...], "stops": [...]}.
    1) 운전데이터만으로 후보 산출(detect_opdata_candidates) 2) 알람만으로 후보+커버리지 산출
    (detect_alarm_candidates) 3) 매칭·확정(reconcile_boundary). 정지 후보 중 이미 정상 감속 램프를 거친
    경우(had_shutdown_ramp)는 알람 대조 없이 운전데이터 판정을 그대로 확정(v1에서 검증된 예외)."""
    start_anchor = GT_START_ANCHOR if turbine == "GT" else ST_START_ANCHOR
    stop_anchor = GT_STOP_ANCHOR if turbine == "GT" else ST_STOP_ANCHOR
    out_col = COL_GT_OUTPUT if turbine == "GT" else COL_ST_OUTPUT
    shutdown_threshold = GT_OUTPUT_SHUTDOWN_START_THRESHOLD if turbine == "GT" else ST_OUTPUT_SHUTDOWN_START_THRESHOLD

    opdata_cands = detect_opdata_candidates(df, turbine)
    alarm_start_cands = detect_alarm_candidates(alarms, checkpoints.get("starting", []), start_anchor)
    alarm_stop_cands = detect_alarm_candidates(alarms, checkpoints.get("shutdown", []), stop_anchor)

    starts, stops = [], []
    last_confirmed = None
    for cand in opdata_cands:
        label = "기동" if cand["kind"] == "start" else "정지"
        if cand["kind"] == "stop" and had_shutdown_ramp(df, cand["time"], out_col, shutdown_threshold):
            confirmed = {"time": cand["time"], "source": "opdata", "detail": "정상 감속램프 경유 - 임계값 판정 유지"}
        else:
            pool = alarm_start_cands if cand["kind"] == "start" else alarm_stop_cands
            # 직전에 확정된 경계보다 앞선 알람은 이번 경계가 될 수 없으므로 후보에서 뺀다.
            # (하루에 기동을 여러 번 시도한 날, 터닝 중 속도가 '고착'으로 보여 탐색창이 크게 늘어나면
            #  뒤의 기동들이 모두 첫 기동 알람에 붙어 회차가 사라지는 문제가 있었음)
            if last_confirmed is not None:
                pool = [c for c in pool if c["time"] > last_confirmed]
            confirmed = reconcile_boundary(cand, pool, df)
        last_confirmed = confirmed["time"]
        marker = "✅" if confirmed["source"] != "opdata_low_confidence" else "⚠️"
        print(f"   {marker} {turbine} {label} 확정: {confirmed['time'].strftime('%H:%M')} ({confirmed['source']}, {confirmed['detail']})")
        (starts if cand["kind"] == "start" else stops).append(confirmed["time"])
    return {"starts": starts, "stops": stops}

def attach_trip_cause_tags(df: pd.DataFrame, gt_alarms: pd.DataFrame, st_alarms: pd.DataFrame) -> pd.DataFrame:
    """cc_event가 trip_during_*로 분류된 세그먼트(add_cc_events 이후 호출)에 한해, 그 정지 구간 부근에서
    GT_FAULT_CAUSE_TAGS/ST_FAULT_CAUSE_TAGS ALARMED를 검색해 trip_cause_tag(순수 추가 컬럼, cc_event 도메인은
    안 바꿈)에 기록합니다. 정상 절차(shutdown 경유)를 거친 정지는 event='none'이라 애초에 탐색 대상이 아님."""
    df["trip_cause_tag"] = ""
    if "cc_event" not in df.columns or "segment_id" not in df.columns:
        return df
    trip_mask = df["cc_event"].astype(str).str.startswith("trip_during")
    if not trip_mask.any():
        return df
    for seg_id in df.loc[trip_mask, "segment_id"].unique():
        seg = df[df["segment_id"] == seg_id]
        start_t, end_t = seg["Timestamp"].min(), seg["Timestamp"].max()
        win_start = start_t - pd.Timedelta(minutes=5)
        win_end = min(end_t, start_t + pd.Timedelta(hours=1)) + pd.Timedelta(minutes=5)
        found = None
        for alarms, cause_tags in [(gt_alarms, GT_FAULT_CAUSE_TAGS), (st_alarms, ST_FAULT_CAUSE_TAGS)]:
            if alarms is None or alarms.empty:
                continue
            win = alarms[(alarms["Timestamp"] >= win_start) & (alarms["Timestamp"] <= win_end) &
                         (alarms["State"].astype(str).str.upper() == "ALARMED")]
            for cause_tag, desc in cause_tags.items():
                hits = win[win["Tag"].astype(str).str.strip() == cause_tag]
                if not hits.empty:
                    found = f"{hits.iloc[0]['Tag']}({desc})"
                    break
            if found:
                break
        if found:
            df.loc[df["segment_id"] == seg_id, "trip_cause_tag"] = found
            print(f"      ↳ 트립 원인 태그 확인: {found}")
    return df

def load_day_alarms(base_name: str, project_root: Path) -> tuple[pd.DataFrame, pd.DataFrame]:
    """당일 GT/ST 알람 처리 파일을 읽습니다(없으면 빈 DataFrame — 경계 보정을 스킵하고 임계값 판정만 사용,
    즉 1_preprocess_alarms.py가 아직 안 돌았어도 에러 없이 하위 호환 동작)."""
    alarms_dir = project_root / "data" / "processed" / "alarms"
    date_str = base_name[-6:]
    empty = pd.DataFrame(columns=["Timestamp", "Tag", "State", "Description"])
    gt_path = alarms_dir / f"GT_Alarm_{date_str}_processed.csv"
    st_path = alarms_dir / f"ST_Alarm_{date_str}_processed.csv"
    gt_alarms = pd.read_csv(gt_path, parse_dates=["Timestamp"]) if gt_path.exists() else empty
    st_alarms = pd.read_csv(st_path, parse_dates=["Timestamp"]) if st_path.exists() else empty
    return gt_alarms, st_alarms

def get_segment_summary(df: pd.DataFrame) -> pd.DataFrame:
    rows = []
    for seg_id, group in df.groupby("segment_id"):
        events = group["cc_event"].unique()
        event_str = ", ".join([e for e in events if e != "none"])
        rows.append({
            "Segment_ID": seg_id,
            "Cycle_ID": group["Cycle_ID"].iloc[0],
            "State": group["cc_state"].iloc[0],
            "Start_Time": group["Timestamp"].min().strftime('%Y-%m-%d %H:%M:%S'),
            "End_Time": group["Timestamp"].max().strftime('%Y-%m-%d %H:%M:%S'),
            "Duration_min": len(group),
            "Event": event_str if event_str else "none"
        })
    return pd.DataFrame(rows)

# =========================
# Chart (overview 폴더 저장)
# =========================
def plot_overview_timeseries(df: pd.DataFrame, base_name: str) -> Path:
    output_dir = Path("output/overview")
    output_dir.mkdir(parents=True, exist_ok=True)

    fig = make_subplots(
        rows=4, cols=1, shared_xaxes=True, vertical_spacing=0.04,
        subplot_titles=("GT Speed (%)", "GT Output (%)", "ST Speed (%)", "ST Output (%)")
    )

    for row_no, (col, name, color) in enumerate([
        (COL_GT_SPEED, "GT Speed", "#d62728"), (COL_GT_OUTPUT, "GT Output", "#ff7f0e"),
        (COL_ST_SPEED, "ST Speed", "#1f77b4"), (COL_ST_OUTPUT, "ST Output", "#2ca02c")], start=1):
        if col in df.columns:
            fig.add_trace(go.Scatter(x=df["Timestamp"], y=df[col], mode="lines", name=name, line=dict(width=2, color=color)), row=row_no, col=1)

    fig.update_layout(
        title=f"{base_name} - GT/ST Overview Time Chart",
        height=1200, width=1600, template="plotly_white", hovermode="x unified",
        margin=dict(l=70, r=40, t=80, b=50),
    )

    output_path = output_dir / f"{base_name}_overview.html"
    fig.write_html(output_path, include_plotlyjs="cdn")
    # 보고서·AI 요약용 PNG 이미지 동시 저장
    fig.write_image(output_dir / f"{base_name}_overview.png")
    return output_path

# =========================
# Main Processing
# =========================
PREV_DAY_LOOKBACK_MAX = 14  # 원본 파일 손상/누락으로 하루치 master.csv가 비어도 Cycle_ID/상태 연속성이
# 끊기지 않도록, 직전 1일만 보지 않고 최대 이 일수까지 거슬러 올라가며 가장 최근의 실제 처리본을 찾는다.
# (안 그러면 하루가 빠진 다음 날 Cycle_ID가 1부터 다시 시작돼 과거 사이클과 충돌·병합됨)

def get_prev_day_last_state(base_name: str, processed_dir: Path) -> tuple[str | None, int | None]:
    """직전 처리된 날짜의 master.csv에서 마지막 행의 cc_state와 Cycle_ID를 반환합니다.
    바로 전날 파일이 없으면(원본 손상 등) 최대 PREV_DAY_LOOKBACK_MAX일 전까지 거슬러 올라가며 찾습니다."""
    date_str = base_name[-6:]  # "CC_310215" -> "310215"
    try:
        curr_date = pd.to_datetime(date_str, format="%y%m%d")
    except ValueError:
        return None, None
    prev_master_path = None
    for days_back in range(1, PREV_DAY_LOOKBACK_MAX + 1):
        prev_date_str = (curr_date - pd.Timedelta(days=days_back)).strftime("%y%m%d")
        candidate = processed_dir / f"CC_{prev_date_str}_master.csv"
        if candidate.exists():
            prev_master_path = candidate
            break
    if prev_master_path is None:
        return None, None
    try:
        header_cols = pd.read_csv(prev_master_path, nrows=0).columns
        cols = ["cc_state"] + (["Cycle_ID"] if "Cycle_ID" in header_cols else [])
        prev_df = pd.read_csv(prev_master_path, usecols=cols)
    except Exception:
        return None, None
    if prev_df.empty:
        return None, None
    prev_cc_state = prev_df["cc_state"].iloc[-1]
    prev_cycle_id = int(prev_df["Cycle_ID"].iloc[-1]) if "Cycle_ID" in prev_df.columns else None
    return prev_cc_state, prev_cycle_id

def get_prev_day_tail(base_name: str, processed_dir: Path, cols: list[str], n: int = STUCK_MIN_RUN) -> pd.DataFrame | None:
    """전날 master.csv 마지막 n행의 지정 컬럼을 반환합니다(자정 경계를 넘는 고착 구간 검출용)."""
    date_str = base_name[-6:]
    try:
        curr_date = pd.to_datetime(date_str, format="%y%m%d")
    except ValueError:
        return None
    prev_date_str = (curr_date - pd.Timedelta(days=1)).strftime("%y%m%d")
    prev_master_path = processed_dir / f"CC_{prev_date_str}_master.csv"
    if not prev_master_path.exists():
        return None
    try:
        header_cols = pd.read_csv(prev_master_path, nrows=0).columns
        usecols = [c for c in cols if c in header_cols]
        if not usecols:
            return None
        prev_df = pd.read_csv(prev_master_path, usecols=usecols)
    except Exception:
        return None
    return prev_df.tail(n) if not prev_df.empty else None

def process_operational_file(file_path: Path, processed_dir: Path):
    match = re.search(r'(\d{4})_(\d{2})_(\d{2})', file_path.name)

    # 원본 파일명이 YYYY_MM_DD 형식이면 연도 뒤 2자리만 써서 6자리 날짜(YYMMDD)로, 아니면 파일 이름 그대로("CC_YYMMDD")
    base_name = f"CC_{match.group(1)[-2:]}{match.group(2)}{match.group(3)}" if match else file_path.stem

    master_path = processed_dir / f"{base_name}_master.csv"

    # 품질 요약(quality.json)은 차트까지 다 만든 뒤 마지막에 저장된다. 그래서 둘 다 있어야 '끝난 날'로 본다
    # (차트 저장 중 멈춘 날은 master만 남으므로 다음 실행에서 다시 처리됨).
    if master_path.exists() and (processed_dir / f"{base_name}_quality.json").exists():
        print(f"⏭️ [SKIP] 이미 처리된 파일입니다: {file_path.name}")
        return

    print(f"\n⏳ [처리중] {file_path.name} -> {master_path.name}")

    try:
        df = load_raw_data(file_path)
    except Exception as e:
        print(f"   ❌ 오류: {e}")
        return

    # 원본이 내보내기 실패로 비어 있는 경우(1행뿐이고 시각도 틀린 경우 등).
    # 빈 결과를 저장하면 분류·보고서 단계가 멈추고 다음 날 Cycle_ID 연속성도 끊기므로 저장하지 않고 건너뛴다.
    if df.empty:
        print("   ⚠️ 원본에 유효한 운전데이터가 없어 건너뜁니다(정상 파일을 다시 받아야 함).")
        return

    df = add_gt_st_states(df)
    prev_state, prev_cycle_id = get_prev_day_last_state(base_name, processed_dir)
    if prev_state is not None:
        print(f"   ↳ 전날 마지막 상태({prev_state})를 이어받아 자정 경계 상태를 판정합니다.")

    # 고착값 플래그를 먼저 계산해야 build_confirmed_boundaries()가 신뢰도 판정/고착구간 역추적에 쓸 수 있음
    prev_tail = get_prev_day_tail(base_name, processed_dir, STUCK_CHECK_COLS)
    df = flag_stuck_values(df, prev_tail)
    stuck_summary = {col: int(df[f"{col}_STUCK"].sum()) for col in STUCK_CHECK_COLS if f"{col}_STUCK" in df.columns}
    if any(v > 0 for v in stuck_summary.values()):
        print(f"   ⚠️ 고착값 감지: " + ", ".join(f"{k} {v}분" for k, v in stuck_summary.items() if v > 0))

    project_root = processed_dir.parents[2]
    gt_alarms, st_alarms = load_day_alarms(base_name, project_root)
    if gt_alarms.empty and st_alarms.empty:
        print("   ⚠️ 알람 데이터 없음 — 임계값 판정만 사용(경계 확정 시 알람 대조 스킵)")
    checkpoints = load_timing_checkpoints(project_root)

    # 1~3단계: GT/ST 각각 운전데이터/알람을 독립 판정한 뒤 매칭·확정
    gt_boundaries = build_confirmed_boundaries(df, "GT", gt_alarms, checkpoints["GT"])
    st_boundaries = build_confirmed_boundaries(df, "ST", st_alarms, checkpoints["ST"])

    # 4단계: 확정된 GT/ST 경계로 CC 상태 결정
    df = add_cc_state(df, prev_state, gt_boundaries, st_boundaries)

    # 5단계: 트립 판정(상태 순서 기반) 및 보정(원인 태그 부착)
    df = add_cc_events(df)
    df = attach_trip_cause_tags(df, gt_alarms, st_alarms)

    prev_broad_state = None
    if prev_state == "stop":
        prev_broad_state = "stop"
    elif prev_state in ("normal", "starting", "shutdown"):
        prev_broad_state = "operation"
    df = add_cycle_id(df, prev_cycle_id, prev_broad_state)

    segment_summary = get_segment_summary(df)
    timeline_path = processed_dir / f"{base_name}_timeline.csv"
    quality_path = processed_dir / f"{base_name}_quality.json"

    # 파일 저장
    df.to_csv(master_path, index=False)
    segment_summary.to_csv(timeline_path, index=False)
    plot_overview_timeseries(df, base_name)
    
    quality_info = {
        "n_rows": len(df),
        "timestamp_min": str(df["Timestamp"].min()),
        "timestamp_max": str(df["Timestamp"].max()),
        "state_counts": df["cc_state"].value_counts().to_dict(),
        "stuck_minutes": stuck_summary
    }
    with open(quality_path, 'w', encoding='utf-8') as f:
        json.dump(quality_info, f, ensure_ascii=False, indent=4)

    print(f"   ✅ 완료: 마스터 데이터, 타임라인, 품질 요약 및 차트 생성 완료 ({master_path.name})")

def main():
    # 1. 파일 위치(src)를 기준으로 최상위 프로젝트 폴더 찾기
    project_root = Path(__file__).resolve().parent.parent
    
    # 2. 운전 데이터 전용 경로 설정 (operations 분리)
    raw_dir = project_root / "data" / "raw" / "operations"
    processed_dir = project_root / "data" / "processed" / "operations"
    
    # 3. 폴더 생성 (딱 한 번만 호출)
    raw_dir.mkdir(parents=True, exist_ok=True)
    processed_dir.mkdir(parents=True, exist_ok=True)

    files = list(raw_dir.glob("*.xls*")) + list(raw_dir.glob("*.csv"))
    if not files:
        print("처리할 파일이 없습니다.")
        sys.exit(0)

    # 💡 전날 상태 이어받기가 정확히 동작하려면 날짜 오름차순으로 처리해야 함
    def extract_date_key(f: Path) -> str:
        match = re.search(r'(\d{4})_(\d{2})_(\d{2})', f.name)
        if match:
            return f"{match.group(1)}{match.group(2)}{match.group(3)}"
        match2 = re.search(r'(\d{6})', f.stem)
        return match2.group(1) if match2 else f.name
    files = sorted(files, key=extract_date_key)

    print(f"🚀 배치 프로세스 시작 (총 {len(files)}개 파일)\n" + "="*50)
    for f in files:
        process_operational_file(f, processed_dir)
    print("="*50 + "\n🎉 완료!")

if __name__ == "__main__":
    main()