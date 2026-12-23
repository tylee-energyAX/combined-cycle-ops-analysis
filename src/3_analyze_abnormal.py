from __future__ import annotations
import sys
from pathlib import Path
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common

# ==========================================
# 1. 진단 기준 파라미터 (향후 완화 가능 설정)
# ==========================================
CHATTERING_GAP_SEC = 1.0
CHATTERING_MIN_COUNT = 5
CHRONIC_DURATION_MINUTES = 10.0
WHITELIST_OVERLOAD_LIMIT = 50   # 💡 나중에 이 값을 20이나 30으로 낮추면 더 예민하게 폭주를 잡아냅니다.

# 7단계 정밀 타격(Vital Few) 대상 조건 (시스템 안정화 후 단계적 완화용)
# 현재는 가장 보수적인(타이트한) 세팅입니다. 나중에 리스트에 요소를 추가하여 완화하십시오.
TARGET_SEVERITY = ['High']                     # 완화 예시: ['High', 'Medium']
TARGET_PATTERN = ['Isolated']                  # 완화 예시: ['Isolated', 'Intermittent']
TARGET_OP_STATE = ['starting', 'normal']       # 완화 예시: ['starting', 'normal', 'shutdown']

# 심각도 판정: 태그 속성표(data/reference/tag_attributes.csv)의 조치시급도 등급(Urgency_Rank)이 있으면
# 그것을 최우선으로 쓰고, 없으면 속성표의 기본 심각도(Base_Severity)와 알람 원본의 Severity 값으로 판정한다.
URGENCY_TO_SEVERITY = common.URGENCY_TO_SEVERITY

# ==========================================
# 2. 태그 진단 정보(속성표 + 직접 작성한 원인·조치 예시) 로드
# ==========================================
def load_tag_info() -> dict:
    return common.load_tag_info()

# ==========================================
# 3. 이벤트 분류 통합명부 로드
# ==========================================
# {GT,ST}_Event_Classification.csv 하나가 "정상이벤트/알람이벤트" 1차 분류(Class)와,
# 알람이벤트에 대한 진행상태(Status: 미확인/예정/진행중/추적관찰/완료/부분완료/재발)를 함께 관리한다.
# Status=예정/진행중/완료/부분완료는
# 이미 처리방향이 정해져 일별 화면에서 제외해도 되지만, 추적관찰은 "이미 봤지만 중요해서 계속
# 매일 지켜봐야 하는" 상태라 미확인/재발과 함께 계속 노출시킨다(둘의 차이는 대시보드 참고).
EVENT_CLASSIFICATION_COLS = ["Tag", "Description", "Class", "Status", "Date_Added", "Date_Resolved", "Note"]
ALARM_ACTIVE_STATUSES = {"미확인", "재발", "추적관찰"}  # 이 상태의 알람이벤트만 일별 관리대상/화면에 노출


def load_event_classification(path: Path) -> pd.DataFrame:
    if not path.exists():
        return pd.DataFrame(columns=EVENT_CLASSIFICATION_COLS)
    # dtype=str 필수: 이 스키마는 전부 텍스트 컬럼인데, Date_Resolved처럼 현재 모든 행이 비어있는
    # 컬럼은 dtype 지정 없이 읽으면 pandas가 float64(전부 NaN)로 추론해버려서, 나중에 그 칸에
    # 날짜 문자열을 쓰려고 하면 "TypeError: Invalid value ... for dtype 'float64'"가 남.
    df = pd.read_csv(path, dtype=str)
    for c in EVENT_CLASSIFICATION_COLS:
        if c not in df.columns:
            df[c] = ""
    df["Tag"] = df["Tag"].astype(str).str.strip()
    return df[EVENT_CLASSIFICATION_COLS]


def get_normal_tags(classification_df: pd.DataFrame) -> set:
    return set(classification_df[classification_df["Class"] == "정상이벤트"]["Tag"].astype(str).str.strip().str.upper())


def get_suppressed_tags(classification_df: pd.DataFrame) -> set:
    """기동/정지 알람 목록(목표4)처럼 '이미 트리아지된 건 반복해서 안 보여줘도 되는' 화면에서 쓸
    제외 집합 — 정상이벤트 전체 + Status가 예정/진행중/완료/부분완료인 알람이벤트(이미 처리방향이
    정해짐). 미확인/재발/추적관찰은 계속 사람이 봐야 하니 여기서 빼지 않는다
    (= get_active_alarm_tags와 정확히 상보적)."""
    all_tags = set(classification_df["Tag"].astype(str).str.strip().str.upper())
    return all_tags - get_active_alarm_tags(classification_df)


def get_active_alarm_tags(classification_df: pd.DataFrame) -> set:
    """Class=알람이벤트이면서 Status가 미확인/재발/추적관찰인 것만 — 예정/진행중/완료/부분완료는 이미 처리방향이 정해져 제외."""
    mask = (classification_df["Class"] == "알람이벤트") & (classification_df["Status"].isin(ALARM_ACTIVE_STATUSES))
    return set(classification_df[mask]["Tag"].astype(str).str.strip().str.upper())


# ==========================================
# 2-1. 상관조건(조건부 완료)
# 완료 처리된 알람이벤트라도 "알려진 정상 원인과 함께 발생했을 때만" 조용히 넘어가고, 그 조건
# 없이 단독으로 발생하면 재발로 노출시키기 위한 규칙. 태그 하나당 여러 행(= OR 조건)을 등록할
# 수 있음(예: 펌프 A든 B든 정지로 인한 것이면 둘 다 정상 원인으로 인정).
# ==========================================
CORRELATION_RULE_COLS = ["Tag", "Correlate_Tag", "Correlate_State", "Window_Before_Sec", "Window_After_Sec", "Note"]


def load_correlation_rules(path: Path) -> pd.DataFrame:
    if not path.exists():
        return pd.DataFrame(columns=CORRELATION_RULE_COLS)
    df = pd.read_csv(path)
    for c in CORRELATION_RULE_COLS:
        if c not in df.columns:
            df[c] = ""
    return df[CORRELATION_RULE_COLS]


def find_unexplained_occurrences(tag: str, alarms_df: pd.DataFrame, rules_df: pd.DataFrame,
                                  after_time: pd.Timestamp) -> list:
    """after_time 이후에 발생한 tag(ALARMED)의 occurrence 중, 등록된 상관조건 어느 것으로도
    설명 안 되는 시각들을 반환. 이 태그에 규칙이 아예 없으면 None(=상관조건 체크 대상 아님,
    호출부가 기존 방식대로 처리하라는 신호)."""
    tag_rules = rules_df[rules_df["Tag"].astype(str).str.strip() == tag]
    if tag_rules.empty:
        return None

    occurrences = alarms_df[
        (alarms_df["Tag"].astype(str).str.strip() == tag) &
        (alarms_df["State"].astype(str).str.upper() == "ALARMED") &
        (alarms_df["Timestamp"] > after_time)
    ]
    unexplained = []
    for occ_time in occurrences["Timestamp"]:
        explained = False
        for _, rule in tag_rules.iterrows():
            win_start = occ_time - pd.Timedelta(seconds=float(rule["Window_Before_Sec"]))
            win_end = occ_time + pd.Timedelta(seconds=float(rule["Window_After_Sec"]))
            match = alarms_df[
                (alarms_df["Tag"].astype(str).str.strip() == str(rule["Correlate_Tag"]).strip()) &
                (alarms_df["State"].astype(str).str.upper() == str(rule["Correlate_State"]).strip().upper()) &
                (alarms_df["Timestamp"] >= win_start) & (alarms_df["Timestamp"] <= win_end)
            ]
            if not match.empty:
                explained = True
                break
        if not explained:
            unexplained.append(occ_time)
    return unexplained


def get_latest_versioned_file(base_path: Path) -> Path:
    """2_classify_alarms.py의 get_versioned_path()는 기존 파일을 덮어쓰지 않고 항상 새 버전
    (_v1, _v2...)을 만들기 때문에, 실제 최신 데이터는 무버전 파일이 아니라 가장 최근에 생성된
    버전 파일일 수 있다. base_path와 그 버전들 중 mtime이 가장 최근인 파일을 반환."""
    candidates = [base_path] if base_path.exists() else []
    v = 1
    while True:
        vp = base_path.with_name(f"{base_path.stem}_v{v}{base_path.suffix}")
        if not vp.exists():
            break
        candidates.append(vp)
        v += 1
    if not candidates:
        return base_path
    return max(candidates, key=lambda p: p.stat().st_mtime)

# ==========================================
# 4. 7단계 지능형 종합 진단 엔진
# ==========================================
def execute_7step_statistical_funnel(alarm_df: pd.DataFrame, classification_df: pd.DataFrame, tag_info: dict, timeline_df: pd.DataFrame) -> dict:
    if alarm_df.empty: return {}

    # Class=알람이벤트이고 Status가 미확인/재발/추적관찰인 태그만 "관리대상"으로 본다. 이미
    # 예정/진행중/완료로 트리아지된 것은 화면에서 제외(별도 조치현황에서 추적).
    active_alarm_tags = get_active_alarm_tags(classification_df)
    date_added_map = dict(zip(
        classification_df["Tag"].astype(str).str.strip().str.upper(),
        classification_df["Date_Added"]
    ))

    # 1) 불청객(=현재 관리대상 알람이벤트) 추출
    # State=ALARMED(실제 알람 발생)만 센다. NORMAL(해제)은 문제가 아니라 그 해결이라 건수/종수를
    # 부풀리기만 하고(태그 1개가 알람+해제로 "2종" 잡히는 문제 있었음), BAD QLTY(계측/통신 불량)는
    # 애초에 알람이 아니라 데이터 품질 이슈라 제외한다.
    unexpected = []
    for _, row in alarm_df.iterrows():
        tag = str(row['Tag']).strip().upper()
        state = str(row.get('State', '')).strip().upper()
        if tag in active_alarm_tags and state == 'ALARMED':
            unexpected.append({
                "Timestamp": row["Timestamp"], "Tag": row["Tag"], "State": row["State"],
                "Description": str(row.get("Description", "")).strip(),
                "Severity": row.get("Severity", 1)
            })

    if not unexpected: return {}
    unexp_df = pd.DataFrame(unexpected).sort_values(['Tag', 'State', 'Timestamp'])
    unexp_df['Time_Gap'] = unexp_df.groupby(['Tag', 'State'])['Timestamp'].diff().dt.total_seconds()
    
    def get_operating_state(ts):
        for _, seg in timeline_df.iterrows():
            if seg['Start_Time'] <= ts <= seg['End_Time']: return seg['State']
        return 'normal'
    unexp_df['Op_State'] = unexp_df['Timestamp'].apply(get_operating_state)

    agg_df = unexp_df.groupby(['Tag', 'State', 'Description', 'Op_State']).agg(
        Count=('Timestamp', 'size'),
        First_Time=('Timestamp', 'min'),
        Last_Time=('Timestamp', 'max'),
        Chattering_Count=('Time_Gap', lambda x: (x <= CHATTERING_GAP_SEC).sum()),
        Max_Severity=('Severity', 'max')
    ).reset_index()
    agg_df['Duration_Min'] = (agg_df['Last_Time'] - agg_df['First_Time']).dt.total_seconds() / 60.0

    agg_df['Pattern'] = agg_df.apply(lambda r: 'Isolated' if r['Count'] <= 2 else ('Chattering' if r['Chattering_Count'] >= CHATTERING_MIN_COUNT or (r['Chattering_Count'] / r['Count'] > 0.5) else ('Chronic' if r['Duration_Min'] >= CHRONIC_DURATION_MINUTES else 'Intermittent')), axis=1)
    
    def get_severity_class(row):
        info = tag_info.get(str(row['Tag']).strip(), {})
        rank = info.get('urgency_rank')
        if rank is not None:
            return URGENCY_TO_SEVERITY[rank]
        # 조치시급도 등급이 없는 태그: 원본 Severity가 2 이상이면 High, 아니면 속성표의 기본 심각도
        # (설명이 여러 가지인 태그는 그 설명에 해당하는 등급)를 쓴다.
        base = info.get('severity_by_desc', {}).get(str(row['Description']), info.get('base_severity', 'Low'))
        if row['Max_Severity'] >= 2 or base == 'High': return 'High'
        return 'Medium' if base == 'Medium' else 'Low'
    agg_df['Severity_Class'] = agg_df.apply(get_severity_class, axis=1)
    
    # "신규" = 이 태그의 등록일(Date_Added)이 지금 조회 중인 기간의 시작일 이후인 것
    # (=이번에 처음 감지·등록됐다는 뜻). Hist_Count는 0(신규)/1(기존) 두 값만 가진다.
    period_start = alarm_df['Timestamp'].min().normalize()

    def _is_new(tag):
        d = date_added_map.get(str(tag).strip().upper())
        if not d or pd.isna(d):
            return False
        try:
            return pd.to_datetime(d) >= period_start
        except Exception:
            return False
    agg_df['Is_New'] = agg_df['Tag'].apply(_is_new)
    agg_df['Hist_Count'] = agg_df['Is_New'].apply(lambda n: 0 if n else 1)

    stats = {
        "Total_Alarms": len(unexp_df),
        "Hist_New_Count": len(agg_df[agg_df['Is_New'] == True]),
        "Hist_Old_Count": len(agg_df[agg_df['Is_New'] == False]),
        "Sev_High": len(agg_df[agg_df['Severity_Class'] == 'High']),
        "Sev_Med": len(agg_df[agg_df['Severity_Class'] == 'Medium']),
        "Sev_Low": len(agg_df[agg_df['Severity_Class'] == 'Low']),
        "State_Start": len(unexp_df[unexp_df['Op_State'] == 'starting']),
        "State_Stop": len(unexp_df[unexp_df['Op_State'] == 'shutdown']),
        "State_Idle": len(unexp_df[unexp_df['Op_State'] == 'stop']),
        "State_Normal": len(unexp_df[unexp_df['Op_State'] == 'normal']),
        "Pat_Chattering": len(agg_df[agg_df['Pattern'] == 'Chattering']),
        "Pat_Chronic": len(agg_df[agg_df['Pattern'] == 'Chronic']),
        "Pat_Isolated": len(agg_df[agg_df['Pattern'] == 'Isolated']),
        "Pat_Intermittent": len(agg_df[agg_df['Pattern'] == 'Intermittent']),
        "Total_Species": len(agg_df),
    }

    new_alarms_summary = agg_df[agg_df['Is_New'] == True].sort_values(by='Count', ascending=False).head(5).copy()

    # 7번 축: 정밀 타격 대상 (파라미터 기반 유연한 필터링)
    precision_cond = (
        (agg_df['Severity_Class'].isin(TARGET_SEVERITY)) & 
        (agg_df['Op_State'].isin(TARGET_OP_STATE)) & 
        (agg_df['Pattern'].isin(TARGET_PATTERN))
    )
    vital_few = agg_df[precision_cond].copy()

    def map_guide(tag: str):
        info = tag_info.get(str(tag).strip(), {})
        c, a = info.get('cause', ''), info.get('action', '')
        if c or a:
            return (c or "안내 내용 공란", a or "현장 종합 점검 필요")
        return "안내 미등록 태그", "제어 도면 및 내부 인터록 로직 확인 필요"

    if not vital_few.empty:
        vital_few[['Potential_Cause', 'Operator_Action']] = vital_few.apply(lambda r: pd.Series(map_guide(r['Tag'])), axis=1)

    return {"stats": stats, "new_alarms": new_alarms_summary, "vital_few": vital_few}

# ==========================================
# 5. 7단계 최종 브리핑 리포터
# ==========================================
def print_7step_diagnostic_report(target_date: str, system_name: str, res: dict):
    if not res:
        print(f"   ✅ {system_name}: 오늘 예기치 않은 결함 알람이 발생하지 않았습니다.")
        return

    stats = res["stats"]
    new_alarms = res["new_alarms"]
    vital_few = res["vital_few"]

    print(f"\n📊 [{target_date}] {system_name} 7단계 지능형 통합 진단 보고서")
    print("=" * 125)
    print(f"   [1] 당일 총 관리대상 알람이벤트 : {stats['Total_Alarms']}건 발생")
    print(f"   [2] 장기 과거 이력 연계     : 🆕 신규 돌발 결함 [{stats['Hist_New_Count']}종]  |  🔄 기존 고질성 결함 [{stats['Hist_Old_Count']}종]")
    print(f"   [3] 위험도 등급별 분류      : 🔴 중대 결함(High) [{stats['Sev_High']}종]  |  🟡 일반 경보(Med) [{stats['Sev_Med']}종]  |  ⚪ 상태 변동 [{stats['Sev_Low']}종]")
    print(f"   [4] 운전 세그먼트별 분포    : ⚙️ 기동 구간 [{stats['State_Start']}건]  |  🛑 정지 구간 [{stats['State_Stop']}건]  |  🌙 정지중(유휴) [{stats['State_Idle']}건]  |  ⚡ 정상 부하 운전 중 [{stats['State_Normal']}건]")
    print(f"   [5] 알람 동작 패턴별 분류   : 📳 무의미한 채터링 [{stats['Pat_Chattering']}종]  |  ⏳ 만성 고착 [{stats['Pat_Chronic']}종]  |  🎯 돌발성 단발 경보 [{stats['Pat_Isolated']}종]")
    print("-" * 125)
    
    print("   [6] 🆕 당일 신규 돌발 경보 요약 (설비의 새로운 거동 관찰 대상)")
    print("-" * 125)
    if new_alarms.empty:
        print("   ✅ 오늘 처음 감지된 새로운 신규 돌발 알람이 없습니다. (특이 동향 없음)")
    else:
        for _, row in new_alarms.iterrows():
            print(f"   • [{row['Count']:>2}회 발생] {row['Tag']} ({row['State']}) -> {row['Description']}")
            
    print("-" * 125)
    print("   [7] 🎯 최우선 현장 정비 대상 (중대 위험 ➕ 운전 중 ➕ 돌발 단발성)")
    print("-" * 125)
    if vital_few.empty:
        print("   ✅ 필터링 결과, 오늘 당장 불시 정지를 유발할 만한 돌발 단발성 중대 알람이 없습니다. (설비 안정)")
    else:
        for idx, row in vital_few.reset_index(drop=True).iterrows():
            op_state_ko = {"starting": "기동 구간", "shutdown": "정지 구간", "stop": "정지중(유휴)"}.get(row['Op_State'], "정상 부하 운전 중")
            
            hist_str = "신규 돌발" if row['Hist_Count'] == 0 else "기존 이력 있음"
            
            print(f"   🔥 [위험 징후 포착] {idx+1}. {row['Tag']} ({row['State']})")
            print(f"   ├─ 발생 현황: 당일 [ {row['Count']}회 ] 발생 / 과거 누적 [ {row['Hist_Count']}회 ] 발생 ({hist_str})")
            print(f"   ├─ 발생 상황: {op_state_ko} 내에서 돌발 단발성(Isolated)으로 포착")
            print(f"   ├─ 알람 설명: {row['Description']}")
            print(f"   ├─ 예상 원인: {row['Potential_Cause']}")
            print(f"   └─ 조치 방안: {row['Operator_Action']}")
            print("   " + "  " + "." * 110)
    print("=" * 125)

# ==========================================
# 6. 메인 제어 블록
# ==========================================
def main():
    if len(sys.argv) < 2:
        print("사용법: python src/3_analyze_abnormal.py [날짜 6자리]")
        sys.exit(1)

    target_date = sys.argv[1]
    project_root = Path(__file__).resolve().parent.parent

    op_dir = project_root / "data" / "processed" / "operations"
    alarms_dir = project_root / "data" / "processed" / "alarms"
    config_dir = project_root / "output" / "analysis" / "alarms"
    common.ensure_seed_files()

    timeline_files = list(op_dir.glob(f"CC_{target_date}_timeline*.csv"))
    if not timeline_files: sys.exit(1)
    timeline_df = pd.read_csv(timeline_files[0], parse_dates=["Start_Time", "End_Time"])
    
    tag_info = load_tag_info()

    def load_processed_alarms(prefix: str) -> pd.DataFrame:
        pattern = f"{prefix}_Alarm_{target_date}_processed.csv"
        matched = list(alarms_dir.glob(pattern))
        return pd.read_csv(matched[0], parse_dates=["Timestamp"]) if matched else pd.DataFrame()

    gt_alarms = load_processed_alarms("GT")
    st_alarms = load_processed_alarms("ST")

    # 1. 가스터빈(GT) 처리 및 출력
    gt_classification = load_event_classification(config_dir / "GT_Event_Classification.csv")
    if not gt_alarms.empty:
        gt_res = execute_7step_statistical_funnel(gt_alarms, gt_classification, tag_info, timeline_df)
        print_7step_diagnostic_report(target_date, "가스터빈(GT)", gt_res)

    # 2. 스팀터빈(ST) 처리 및 출력
    st_classification = load_event_classification(config_dir / "ST_Event_Classification.csv")
    if not st_alarms.empty:
        st_res = execute_7step_statistical_funnel(st_alarms, st_classification, tag_info, timeline_df)
        print_7step_diagnostic_report(target_date, "스팀터빈(ST)", st_res)

if __name__ == "__main__":
    main()