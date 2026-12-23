from __future__ import annotations
from pathlib import Path
import sys
import re
import importlib
import pandas as pd
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
abnormal_mod = importlib.import_module("3_analyze_abnormal")
import common

# 기동·정지 기준 신호(태그 속성표의 Roles 칸으로 찾음)
GT_START_TAG = common.role_tag("GT_START")
ST_START_TAG = common.role_tag("ST_START")
ST_BREAKER_TAG = common.role_tag("ST_SYNC")

# ==========================================
# 1. 설정 및 파라미터
# ==========================================
REPEATING_THRESHOLD = 3
COMMON_RATIO = 1.0

# "미확인 알람이벤트" 우선순위 조회 — 태그 속성표의 조치시급도 등급(1=가장 급함) 기준.
URGENCY_LABEL = common.URGENCY_LABEL

def format_offset(seconds: float) -> str:
    if pd.isna(seconds): return ""
    is_negative = seconds < 0
    m, s = divmod(int(abs(seconds)), 60)
    sign = "-" if is_negative else "+"
    return f"{sign}{m:02d}m {s:02d}s"

def get_versioned_path(base_path: Path) -> Path:
    if not base_path.exists():
        return base_path
    v = 1
    while True:
        new_path = base_path.with_name(f"{base_path.stem}_v{v}{base_path.suffix}")
        if not new_path.exists():
            return new_path
        v += 1

# {GT,ST}_Event_Classification.csv 하나가 "지금까지 본 적 있는 태그 전체(정상이벤트/알람이벤트 +
# 알람이벤트의 진행상태)"를 관리하므로, 여기 없는 태그만 찾아 알람이벤트/미확인으로 등록하면 된다.
def sync_event_classification(seen_tags: dict, output_dir: Path, prefix: str,
                               correlation_rules: pd.DataFrame | None = None,
                               unexplained_map: dict | None = None) -> pd.DataFrame:
    """seen_tags(이번 전체기간 스캔에서 발견된 {Tag: {"desc":..., "last_date": YYMMDD}}) 기준으로
    통합분류 파일을 갱신한다:
      1) 아직 파일에 없는 태그 -> 알람이벤트/미확인으로 신규 등록 (한 번도 안 본 태그는 알람이벤트일
         확률이 높다는 원칙)
      2) Status=완료/부분완료인 태그가 Date_Resolved 이후에도 계속 발생 중이면 -> 재발로 전환(자동
         재오픈). 단, 상관규칙(correlation_rules)이 등록된 태그(=보통 부분완료)는 unexplained_map
         (=상관조건으로 설명 안 되는 발생시각들, main()에서 하루씩 미리 계산해둔 것)에 뭔가 있을
         때만 재발 처리한다 — "알려진 정상 원인과 함께 발생했으면 계속 조용히 부분완료 유지"가 핵심.
         (완료 = 조건 없이 완전히 끝난 것. 부분완료 = 등록된 조건 하에서만 정상인 것 — 상관조건이
         있는 태그는 전부 부분완료로 분류해서 이 그룹을 한눈에 모아볼 수 있게 한다.)
    """
    correlation_rules = correlation_rules if correlation_rules is not None else pd.DataFrame(columns=abnormal_mod.CORRELATION_RULE_COLS)
    unexplained_map = unexplained_map or {}
    rule_tags = set(correlation_rules["Tag"].astype(str).str.strip())

    path = output_dir / f"{prefix}_Event_Classification.csv"
    df = abnormal_mod.load_event_classification(path)
    known = set(df["Tag"].astype(str).str.strip())
    today = common.today_str()

    new_rows = [
        {"Tag": t, "Description": info["desc"], "Class": "알람이벤트", "Status": "미확인",
         "Date_Added": today, "Date_Resolved": "", "Note": ""}
        for t, info in seen_tags.items() if t not in known
    ]
    if new_rows:
        df = pd.concat([df, pd.DataFrame(new_rows)], ignore_index=True)
        print(f"   🆕 {prefix}: 신규 알람이벤트 {len(new_rows)}개 자동등록(미확인 상태)")
    else:
        print(f"   ✅ {prefix}: 신규 알람이벤트 없음(전부 이미 분류된 태그)")

    # 재발 감지: 완료/부분완료 처리된 알람이벤트인데 Date_Resolved 이후 날짜에도 계속 발생한 것.
    # 단, Date_Added == Date_Resolved(등록 즉시 완료 처리된 것 — 채터링/정상신호/진단경보처럼
    # "계속 발생해도 무방하다"고 이미 판단된 것)는 재발 판정에서 제외한다. Date_Added와
    # Date_Resolved가 다르면 실제로 진행중 단계를 거쳐 "조치했더니 멈췄다"고 확인된 것이므로,
    # 그런 태그가 다시 발생하는 것만 진짜 재발로 본다.
    # 상관규칙이 등록된 태그(=부분완료)는 이 즉시완료 예외를 적용하지 않는다 — 상관조건 체크
    # 자체가 이미 "설명되는 발생 vs 안 되는 발생"을 정밀하게 가르므로, 즉시완료냐 아니냐로 미리
    # 걸러낼 필요가 없고 오히려 그러면 상관조건 체크가 아예 실행되지 않는 문제가 생긴다.
    recurred = 0
    protected_by_rule = 0
    resolved_mask = (
        (df["Class"] == "알람이벤트") & (df["Status"].isin(["완료", "부분완료"])) &
        ((df["Date_Added"].astype(str) != df["Date_Resolved"].astype(str)) | (df["Tag"].isin(rule_tags)))
    )
    for idx in df[resolved_mask].index:
        tag = str(df.at[idx, "Tag"]).strip()
        resolved_date = df.at[idx, "Date_Resolved"]
        if not resolved_date or pd.isna(resolved_date):
            continue

        if tag in rule_tags:
            # 상관규칙 있는 태그: unexplained_map에 뭔가 쌓였을 때만 재발
            bad_times = unexplained_map.get(tag, [])
            if bad_times:
                sample = ", ".join(str(t) for t in bad_times[:3])
                today_str = common.today_str()
                existing = df.at[idx, "Note"]
                existing = "" if pd.isna(existing) else str(existing)
                record = f"[재발감지 {today_str}] 상관조건 밖에서 발생({sample}{' 외' if len(bad_times) > 3 else ''})"
                df.at[idx, "Note"] = f"{existing} | {record}" if existing else record
                df.at[idx, "Status"] = "재발"
                recurred += 1
            else:
                protected_by_rule += 1
            continue

        info = seen_tags.get(tag)
        if not info:
            continue
        last_seen = pd.to_datetime("20" + info["last_date"], format="%Y%m%d", errors="coerce")
        resolved_dt = pd.to_datetime(resolved_date, errors="coerce")
        if pd.notna(last_seen) and pd.notna(resolved_dt) and last_seen > resolved_dt:
            df.at[idx, "Status"] = "재발"
            recurred += 1
    if recurred:
        print(f"   🔁 {prefix}: 완료 처리 후 재발 감지 {recurred}건 -> 재발 상태로 전환")
    if protected_by_rule:
        print(f"   🛡️ {prefix}: 상관조건으로 설명되어 부분완료 유지된 항목 {protected_by_rule}건")

    if new_rows or recurred:
        df.to_csv(path, index=False, encoding="utf-8-sig")
    return df

def print_unconfirmed_report(prefix: str, df: pd.DataFrame, tag_info: dict, top_n: int = 20):
    unconfirmed = df[(df["Class"] == "알람이벤트") & (df["Status"] == "미확인")].copy()
    if unconfirmed.empty:
        print(f"   ✅ {prefix}: 미확인 알람이벤트 없음(전부 트리아지 완료)")
        return
    unconfirmed["Urgency_Rank"] = unconfirmed["Tag"].map(lambda t: tag_info.get(str(t).strip(), {}).get("urgency_rank") or 9).astype(int)
    unconfirmed = unconfirmed.sort_values("Urgency_Rank", kind="stable")

    print(f"\n   📋 {prefix} 미확인 알람이벤트 — 조치시급도 등급 순, 총 {len(unconfirmed)}개")
    for rank_val, label in URGENCY_LABEL.items():
        cnt = (unconfirmed["Urgency_Rank"] == rank_val).sum()
        if cnt: print(f"      {label}: {cnt}개")
    unknown = (unconfirmed["Urgency_Rank"] == 9).sum()
    if unknown: print(f"      {common.URGENCY_UNKNOWN_LABEL}: {unknown}개")
    print(f"      상위 {min(top_n, len(unconfirmed))}개(우선 검토 대상):")
    for _, row in unconfirmed.head(top_n).iterrows():
        label = URGENCY_LABEL.get(row["Urgency_Rank"], common.URGENCY_UNKNOWN_LABEL)
        print(f"      {label}  {row['Tag']:<40} {str(row['Description'])[:45]}")

def main():
    project_root = Path(__file__).resolve().parent.parent
    
    processed_op_dir = project_root / "data" / "processed" / "operations"
    alarms_dir = project_root / "data" / "processed" / "alarms"
    output_dir = project_root / "output" / "analysis" / "alarms"

    output_dir.mkdir(parents=True, exist_ok=True)
    common.ensure_seed_files()

    # 날짜순 정렬 필수 — [C]에서 "이 태그를 마지막으로 본 날짜"를 추적할 때, 순회 순서가
    # 날짜순이어야 last_date가 실제로 가장 최근 날짜가 됨(glob 자체는 순서를 보장 안 함).
    timeline_files = sorted(processed_op_dir.glob("CC_*_timeline*.csv"))
    if not timeline_files:
        print(f"📂 [{processed_op_dir.absolute()}] 폴더에 처리할 타임라인 파일이 없습니다.")
        sys.exit(0)

    print(f"\n🚀 총 {len(timeline_files)}일 치 데이터 통합 분석을 시작합니다...\n" + "="*50)

    # 상관조건(조건부 완료) 규칙 로드 — 완료된 알람이벤트라도 등록된 원인
    # 태그와 함께 발생했을 때만 조용히 넘어가고, 그 조건 없이 단독 발생하면 재발로 노출시킴.
    gt_correlation_rules = abnormal_mod.load_correlation_rules(output_dir / "GT_Correlation_Rules.csv")
    st_correlation_rules = abnormal_mod.load_correlation_rules(output_dir / "ST_Correlation_Rules.csv")
    gt_rule_targets = set(gt_correlation_rules["Tag"].astype(str).str.strip())
    st_rule_targets = set(st_correlation_rules["Tag"].astype(str).str.strip())

    def _resolved_dates_for(prefix: str, rule_targets: set) -> dict:
        cls_df = abnormal_mod.load_event_classification(output_dir / f"{prefix}_Event_Classification.csv")
        mask = (cls_df["Class"] == "알람이벤트") & (cls_df["Status"].isin(["완료", "부분완료"])) & (cls_df["Tag"].isin(rule_targets))
        return {row["Tag"]: pd.to_datetime(row["Date_Resolved"], errors="coerce") for _, row in cls_df[mask].iterrows()}

    gt_resolved_dates = _resolved_dates_for("GT", gt_rule_targets)
    st_resolved_dates = _resolved_dates_for("ST", st_rule_targets)
    gt_unexplained_map, st_unexplained_map = {}, {}

    gt_segment_normal_candidates, st_segment_normal_candidates = [], []

    # 기동/정지 구간의 '모든 이벤트'를 빠짐없이 담는 목록(수동 검토용)
    gt_all_segment_events, st_all_segment_events = [], []

    gt_total_starting_segments, gt_total_shutdown_segments = 0, 0
    st_total_starting_segments, st_total_shutdown_segments = 0, 0

    # 전체기간에서 본 적 있는 모든 태그(Tag: Description) 수집 — 세그먼트/구간
    # 구분 없이 하루 전체 알람을 다 봄. 여기 없는 태그만 나중에 알람이벤트/미확인으로 신규등록.
    gt_seen_tags, st_seen_tags = {}, {}

    for t_file in timeline_files:
        match = re.search(r'CC_(\d{6,8})_timeline', t_file.name)
        if not match: continue
            
        full_date_str = match.group(1)       
        short_date_str = full_date_str[-6:]  
        
        master_file = processed_op_dir / f"CC_{full_date_str}_master.csv"
        if not master_file.exists(): continue
        master_df = pd.read_csv(master_file, parse_dates=['Timestamp'])
        
        print(f"⏳ 데이터 스캔 중: {full_date_str}...")
        timeline_df = pd.read_csv(t_file, parse_dates=['Start_Time', 'End_Time'])
        target_segments = timeline_df[timeline_df['State'].isin(['starting', 'shutdown'])]

        gt_start_map, st_start_map = {}, {}

        # ----------------------------------------------------
        # [A] 가스터빈(GT)
        # ----------------------------------------------------
        gt_alarm_file = alarms_dir / f"GT_Alarm_{short_date_str}_master.csv"
        if not gt_alarm_file.exists(): gt_alarm_file = alarms_dir / f"GT_Alarm_{short_date_str}_processed.csv"
        gt_alarms_df = pd.read_csv(gt_alarm_file, parse_dates=['Timestamp']) if gt_alarm_file.exists() else None
        
        if gt_alarms_df is not None:
            for _, seg in target_segments.iterrows():
                state, original_start, end = seg['State'], seg['Start_Time'], seg['End_Time']
                if state == 'starting':
                    start_mask = (gt_alarms_df['Timestamp'] >= original_start - pd.Timedelta(hours=2)) & \
                               (gt_alarms_df['Timestamp'] <= original_start + pd.Timedelta(minutes=30)) & \
                               (gt_alarms_df['Tag'].astype(str).str.strip() == GT_START_TAG) & \
                               (gt_alarms_df['State'] == 'ALARMED')
                    start_events = gt_alarms_df[start_mask]
                    true_start_time = start_events['Timestamp'].max() if not start_events.empty else original_start - pd.Timedelta(minutes=2)
                    scan_start, reference_time = true_start_time, true_start_time
                    gt_start_map[original_start] = true_start_time
                    gt_total_starting_segments += 1
                else: 
                    scan_start, reference_time = original_start - pd.Timedelta(minutes=2), original_start
                    gt_total_shutdown_segments += 1
                
                seg_alarms = gt_alarms_df[(gt_alarms_df['Timestamp'] >= scan_start) & (gt_alarms_df['Timestamp'] <= end)].copy()
                if seg_alarms.empty: continue
                seg_alarms['Offset_Seconds'] = (seg_alarms['Timestamp'] - reference_time).dt.total_seconds()
                
                # 기존 100% 골든 스탠다드용 (채터링 노이즈 제외)
                tag_counts = seg_alarms['Tag'].value_counts()
                normal_tags = tag_counts[tag_counts < REPEATING_THRESHOLD].index
                for _, row in seg_alarms[seg_alarms['Tag'].isin(normal_tags)].drop_duplicates(subset=['Tag', 'State']).iterrows():
                    gt_segment_normal_candidates.append({
                        'Segment_State': state, 'Tag': row['Tag'], 'State': row['State'], 
                        'Description': row['Description'], 'Offset_Seconds': row['Offset_Seconds']
                    })
                    
                # 수동 필터링을 위한 '모든 알람' 수집 (노이즈 필터링 없이 전부 포함)
                for _, row in seg_alarms.drop_duplicates(subset=['Tag', 'State']).iterrows():
                    gt_all_segment_events.append({
                        'Segment_State': state, 'Tag': row['Tag'], 'State': row['State'], 
                        'Description': row['Description'], 'Offset_Seconds': row['Offset_Seconds']
                    })

        # ----------------------------------------------------
        # [B] 스팀터빈(ST)
        # ----------------------------------------------------
        st_alarm_file = alarms_dir / f"ST_Alarm_{short_date_str}_master.csv"
        if not st_alarm_file.exists(): st_alarm_file = alarms_dir / f"ST_Alarm_{short_date_str}_processed.csv"
        st_alarms_df = pd.read_csv(st_alarm_file, parse_dates=['Timestamp']) if st_alarm_file.exists() else None
            
        if st_alarms_df is not None:
            for _, seg in target_segments.iterrows():
                state, original_start, end = seg['State'], seg['Start_Time'], seg['End_Time']
                seg_master = master_df[(master_df['Timestamp'] >= original_start) & (master_df['Timestamp'] <= end)]
                has_st_state = 'st_state' in master_df.columns
                
                if state == 'starting':
                    if has_st_state:
                        st_active = seg_master[seg_master['st_state'].isin(['rolling', 'loading', 'base'])]
                        analog_st_start = st_active['Timestamp'].min() if not st_active.empty else original_start
                    else:
                        analog_st_start = original_start

                    st_start_mask = (st_alarms_df['Timestamp'] >= analog_st_start - pd.Timedelta(hours=2)) & \
                               (st_alarms_df['Timestamp'] <= analog_st_start + pd.Timedelta(minutes=30)) & \
                               (st_alarms_df['Tag'].astype(str).str.strip() == ST_START_TAG) & \
                               (st_alarms_df['State'] == 'ALARMED')
                    st_start_events = st_alarms_df[st_start_mask]
                    true_st_start = st_start_events['Timestamp'].max() if not st_start_events.empty else analog_st_start - pd.Timedelta(minutes=2)
                    scan_start, reference_time, st_start_map[original_start] = true_st_start, true_st_start, true_st_start
                    st_total_starting_segments += 1
                else:
                    if has_st_state:
                        st_off = seg_master[seg_master['st_state'] == 'off']
                        analog_off_time = st_off['Timestamp'].min() if not st_off.empty else original_start
                    else:
                        analog_off_time = original_start

                    breaker_mask = (st_alarms_df['Timestamp'] >= analog_off_time - pd.Timedelta(hours=2)) & \
                                   (st_alarms_df['Timestamp'] <= analog_off_time) & \
                                   (st_alarms_df['Tag'].astype(str).str.strip() == ST_BREAKER_TAG) & \
                                   (st_alarms_df['State'].str.upper() == 'NORMAL')
                    breaker_events = st_alarms_df[breaker_mask]
                    true_st_shut = breaker_events['Timestamp'].max() if not breaker_events.empty else analog_off_time
                    scan_start, reference_time = true_st_shut - pd.Timedelta(minutes=2), true_st_shut
                    st_total_shutdown_segments += 1
                
                seg_alarms = st_alarms_df[(st_alarms_df['Timestamp'] >= scan_start) & (st_alarms_df['Timestamp'] <= end)].copy()
                if seg_alarms.empty: continue
                seg_alarms['Offset_Seconds'] = (seg_alarms['Timestamp'] - reference_time).dt.total_seconds()
                
                # 기존 100% 골든 스탠다드용
                tag_counts = seg_alarms['Tag'].value_counts()
                normal_tags = tag_counts[tag_counts < REPEATING_THRESHOLD].index
                for _, row in seg_alarms[seg_alarms['Tag'].isin(normal_tags)].drop_duplicates(subset=['Tag', 'State']).iterrows():
                    st_segment_normal_candidates.append({
                        'Segment_State': state, 'Tag': row['Tag'], 'State': row['State'], 
                        'Description': row['Description'], 'Offset_Seconds': row['Offset_Seconds']
                    })
                    
                # 수동 필터링을 위한 '모든 알람' 수집
                for _, row in seg_alarms.drop_duplicates(subset=['Tag', 'State']).iterrows():
                    st_all_segment_events.append({
                        'Segment_State': state, 'Tag': row['Tag'], 'State': row['State'], 
                        'Description': row['Description'], 'Offset_Seconds': row['Offset_Seconds']
                    })

        # ----------------------------------------------------
        # [C] 하루 전체 알람에서 본 적 있는 태그 수집(신규 알람이벤트 자동감지 + 재발감지용)
        # 날짜별로 순서대로 도는 루프라 last_date는 계속 최신 날짜로 덮어써짐 = 자연히 "이 태그를
        # 마지막으로 본 날짜"가 됨.
        # ----------------------------------------------------
        if gt_alarms_df is not None:
            for t, d in zip(gt_alarms_df['Tag'].astype(str).str.strip(), gt_alarms_df['Description']):
                if t not in gt_seen_tags: gt_seen_tags[t] = {"desc": d, "last_date": short_date_str}
                else: gt_seen_tags[t]["last_date"] = short_date_str
        if st_alarms_df is not None:
            for t, d in zip(st_alarms_df['Tag'].astype(str).str.strip(), st_alarms_df['Description']):
                if t not in st_seen_tags: st_seen_tags[t] = {"desc": d, "last_date": short_date_str}
                else: st_seen_tags[t]["last_date"] = short_date_str

        # [C-1] 상관규칙 있는 완료 태그들, 이 날짜의 발생이 등록된 원인으로 설명되는지 체크
        # (하루치 alarms_df가 있어야 시각 단위 대조가 가능해서, 여기 날짜루프 안에서 처리)
        if gt_alarms_df is not None:
            for tag, resolved_dt in gt_resolved_dates.items():
                if pd.isna(resolved_dt): continue
                bad = abnormal_mod.find_unexplained_occurrences(tag, gt_alarms_df, gt_correlation_rules, resolved_dt)
                if bad: gt_unexplained_map.setdefault(tag, []).extend(bad)
        if st_alarms_df is not None:
            for tag, resolved_dt in st_resolved_dates.items():
                if pd.isna(resolved_dt): continue
                bad = abnormal_mod.find_unexplained_occurrences(tag, st_alarms_df, st_correlation_rules, resolved_dt)
                if bad: st_unexplained_map.setdefault(tag, []).extend(bad)


    print("\n" + "="*50)
    
    # ----------------------------------------------------
    # [저장 1] 기존 100% 골든 스탠다드 (영향 없음)
    # ----------------------------------------------------
    def save_golden_sequence(candidates, total_start, total_shut, prefix):
        df = pd.DataFrame(candidates)
        golden_seq = []
        if not df.empty:
            for state, total in [('starting', total_start), ('shutdown', total_shut)]:
                state_df = df[df['Segment_State'] == state]
                if total > 0 and not state_df.empty:
                    tag_app = state_df.groupby(['Tag', 'State', 'Description']).agg(Appearances=('Tag', 'size'), Avg_Offset_Sec=('Offset_Seconds', 'mean')).reset_index()
                    valid_tags = tag_app[tag_app['Appearances'] / total >= COMMON_RATIO].copy()
                    valid_tags['Sequence_Type'] = state
                    golden_seq.append(valid_tags)
        if golden_seq:
            final = pd.concat(golden_seq)
            final['Type_Order'] = final['Sequence_Type'].map({'starting': 1, 'shutdown': 2})
            final = final.sort_values(['Type_Order', 'Avg_Offset_Sec']).drop(columns=['Type_Order'])
            final['Avg_Time_From_Start'] = final['Avg_Offset_Sec'].apply(format_offset)
            final = final[['Sequence_Type', 'Avg_Time_From_Start', 'Tag', 'State', 'Description', 'Appearances']]
            out_path = get_versioned_path(output_dir / f"{prefix}_Golden_Standard_Sequence.csv")
            final.to_csv(out_path, index=False, encoding='utf-8-sig')
            print(f"   ✅ {prefix} 정상 시퀀스 추출 완료: {out_path.name}")

    save_golden_sequence(gt_segment_normal_candidates, gt_total_starting_segments, gt_total_shutdown_segments, "GT")
    save_golden_sequence(st_segment_normal_candidates, st_total_starting_segments, st_total_shutdown_segments, "ST")

    # ----------------------------------------------------
    # [저장 2] 모든 이벤트 빈도수 목록 (수동 필터링용)
    # ----------------------------------------------------
    def save_all_events_list(candidates, total_start, total_shut, prefix):
        df = pd.DataFrame(candidates)
        all_events = []
        if not df.empty:
            for state, total in [('starting', total_start), ('shutdown', total_shut)]:
                state_df = df[df['Segment_State'] == state]
                if total > 0 and not state_df.empty:
                    tag_app = state_df.groupby(['Tag', 'State', 'Description']).agg(
                        Appearances=('Tag', 'size'), 
                        Avg_Offset_Sec=('Offset_Seconds', 'mean')
                    ).reset_index()
                    
                    tag_app['Sequence_Type'] = state
                    tag_app['Total_Segments'] = total
                    tag_app['Appearance_Ratio(%)'] = (tag_app['Appearances'] / total * 100).round(1)
                    all_events.append(tag_app)
                    
        if all_events:
            final = pd.concat(all_events)
            final['Type_Order'] = final['Sequence_Type'].map({'starting': 1, 'shutdown': 2})
            # 빈도수(%)가 높은 순으로 정렬하여 위에서부터 검토하기 편하게 구성
            final = final.sort_values(['Type_Order', 'Appearance_Ratio(%)', 'Avg_Offset_Sec'], ascending=[True, False, True]).drop(columns=['Type_Order'])
            final['Avg_Time_From_Start'] = final['Avg_Offset_Sec'].apply(format_offset)
            final = final[['Sequence_Type', 'Appearance_Ratio(%)', 'Appearances', 'Total_Segments', 'Tag', 'State', 'Description', 'Avg_Time_From_Start']]
            out_path = get_versioned_path(output_dir / f"{prefix}_All_Events_List.csv")
            final.to_csv(out_path, index=False, encoding='utf-8-sig')
            print(f"   ✅ {prefix} 수동 필터링용 전체 이벤트 목록 추출 완료: {out_path.name}")

    save_all_events_list(gt_all_segment_events, gt_total_starting_segments, gt_total_shutdown_segments, "GT")
    save_all_events_list(st_all_segment_events, st_total_starting_segments, st_total_shutdown_segments, "ST")

    # ----------------------------------------------------
    # [저장 3] 신규 알람이벤트 자동감지 + 통합 이벤트분류 갱신
    # ----------------------------------------------------
    print("\n🔄 이벤트 분류 동기화 (신규 알람이벤트 자동감지)")
    print("="*50)
    gt_classification = sync_event_classification(gt_seen_tags, output_dir, "GT", gt_correlation_rules, gt_unexplained_map)
    st_classification = sync_event_classification(st_seen_tags, output_dir, "ST", st_correlation_rules, st_unexplained_map)
    print("="*50)

    # ----------------------------------------------------
    # [저장 4] 우선순위 — 아직 미확인인 알람이벤트를 조치시급도 등급 순으로 표시
    # ----------------------------------------------------
    print("\n🎯 미확인 알람이벤트 (조치시급도 등급 우선순위)")
    print("="*50)
    tag_info = abnormal_mod.load_tag_info()
    print_unconfirmed_report("GT", gt_classification, tag_info)
    print_unconfirmed_report("ST", st_classification, tag_info)
    print("="*50)

if __name__ == "__main__":
    main()