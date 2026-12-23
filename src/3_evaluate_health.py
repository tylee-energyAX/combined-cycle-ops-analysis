from __future__ import annotations
import re
import sys
from pathlib import Path
import pandas as pd
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common

# ==========================================
# 1. 시간 파싱 함수
# ==========================================
def parse_time_string_to_seconds(time_str: str | float | int) -> float:
    if pd.isna(time_str): return 0.0
    if isinstance(time_str, (int, float)): return float(time_str)
        
    s = str(time_str).strip()
    try: return float(s)
    except ValueError: pass

    sign = -1.0 if s.startswith('-') else 1.0
    m_match = re.search(r'(\d+)m', s)
    s_match = re.search(r'(\d+)s', s)
    
    minutes = float(m_match.group(1)) if m_match else 0.0
    seconds = float(s_match.group(1)) if s_match else 0.0
    
    return sign * (minutes * 60.0 + seconds)

# ==========================================
# 2. 범용 설정 파일 로더
# ==========================================
def load_config(config_path: Path) -> dict:
    if not config_path.exists(): return {}
        
    df = pd.read_csv(config_path)
    config = {"starting": [], "shutdown": []}
    time_col = 'Avg_Time_From_Start' if 'Avg_Time_From_Start' in df.columns else 'Avg_Offset_Sec'
    
    for _, row in df.iterrows():
        seq_type = str(row['Sequence_Type']).strip().lower()
        if seq_type in config:
            config[seq_type].append({
                "Tag": str(row['Tag']).strip(),
                "State": str(row['State']).strip(),
                "Description": str(row.get('Description', '')).strip(),
                "Target_Cumulative_Sec": parse_time_string_to_seconds(row[time_col])
            })
            
    for seq_type in ["starting", "shutdown"]:
        config[seq_type] = sorted(config[seq_type], key=lambda x: x["Target_Cumulative_Sec"])
        if not config[seq_type]: continue
        
        # 첫 번째 항목의 시간을 기준(0)으로 삼고 전체를 영점 조절
        base_tgt_sec = config[seq_type][0]["Target_Cumulative_Sec"]
        prev_sec = 0.0
        
        for i, item in enumerate(config[seq_type]):
            item["Target_Cumulative_Sec"] -= base_tgt_sec
            item["Target_Delta_Sec"] = 0.0 if i == 0 else (item["Target_Cumulative_Sec"] - prev_sec)
            prev_sec = item["Target_Cumulative_Sec"]
            
    return config

# ==========================================
# 3. [엔진 1] 정밀 타이밍(속도) 체크 (5% 기준 적용)
# ==========================================
def evaluate_timing(alarm_df: pd.DataFrame, state: str, checkpoints: list[dict]) -> dict:
    if not checkpoints:
        return {"score": 100, "deductions": [], "details": pd.DataFrame(), "missing": [], "delayed": [], "no_data": False}
    if alarm_df.empty:
        # 체크포인트는 정의돼 있는데 이 구간에 알람데이터 자체가 없는 경우 — "기준 대비 완벽함(100점)"과
        # 전혀 다른 상황이므로 구분해서 반환한다(no_data=True). 호출부가 "평가불가"로 표시해야 함.
        return {"score": None, "deductions": ["⚠️ 평가 불가: 이 구간에 알람데이터 자체가 없음"],
                "details": pd.DataFrame(), "missing": [], "delayed": [], "no_data": True}

    score = 100
    deductions = []
    details_list = []
    missing_tags = []
    delayed_tags = []
    matched = []
    
    for cp in checkpoints:
        hits = alarm_df[(alarm_df['Tag'] == cp["Tag"]) & (alarm_df['State'].str.upper() == cp["State"].upper())]
        if not hits.empty:
            matched.append({**cp, "Actual_Time": hits.sort_values("Timestamp").iloc[0]["Timestamp"], "Reached": True})
        else:
            matched.append({**cp, "Actual_Time": None, "Reached": False})

    reached = [e for e in matched if e["Reached"]]
    if not reached:
        return {"score": 0, "deductions": ["⚠️ 타이밍 평가 불가: 기준 속도 신호 미감지"], "details": pd.DataFrame(), "missing": [], "delayed": [], "no_data": False}

    base_time = reached[0]["Actual_Time"]
    prev_time = base_time
    
    for i, item in enumerate(matched):
        tag = item["Tag"]
        tgt_cum, tgt_delta = int(item["Target_Cumulative_Sec"]), int(item["Target_Delta_Sec"])
        
        if not item["Reached"]:
            score -= 15
            deductions.append(f"❌ [속도 누락] {tag} 신호 미발생 (-15점)")
            missing_tags.append(tag)
            details_list.append({"Tag": tag, "목표(누적/구간)": f"{tgt_cum}s / {tgt_delta}s", "실제(누적/구간)": "미발생", "상태": "MISSING"})
            continue
            
        act_cum = int((item["Actual_Time"] - base_time).total_seconds())
        act_delta = 0 if i == 0 else int((item["Actual_Time"] - prev_time).total_seconds())
        
        status = "GOOD"
        if i == 0:
            status = "BASE (0s)"
        elif tgt_delta > 0 and (act_delta - tgt_delta) / tgt_delta > 0.05:
            delay_ratio = (act_delta - tgt_delta) / tgt_delta
            penalty = int(delay_ratio // 0.05) * 3
            score -= penalty
            delay_str = f"+{act_delta - tgt_delta}s"
            deductions.append(f"⏱️ [구간 지연] {tag}: 기준({tgt_delta}s) 대비 {delay_str} 지연 (-{penalty}점)")
            delayed_tags.append(f"{tag} ({delay_str})")
            status = f"DELAY ({delay_str})"
                
        prev_time = item["Actual_Time"]
        details_list.append({"Tag": tag, "목표(누적/구간)": f"{tgt_cum}s / {tgt_delta}s", "실제(누적/구간)": f"{act_cum}s / {act_delta}s", "상태": status})
        
    return {"score": max(0, score), "deductions": deductions, "details": pd.DataFrame(details_list), "missing": missing_tags, "delayed": delayed_tags, "no_data": False}

# ==========================================
# 4. [엔진 2] 기기 시퀀스 건전성 체크 (동시 발생 꼬임 제외)
# ==========================================
def evaluate_sequence(alarm_df: pd.DataFrame, state: str, golden_seq: list[dict]) -> dict:
    if not golden_seq:
        return {"score": 100, "deductions": [], "details": pd.DataFrame(), "missing": [], "order_summary": "",
                "total_devices": 0, "out_of_order_count": 0, "no_data": False}
    if alarm_df.empty:
        # golden_seq는 정의돼 있는데 이 구간에 알람데이터 자체가 없는 경우 — evaluate_timing과 동일하게
        # "완벽함(100점)"이 아니라 "평가불가"로 구분해서 반환한다.
        return {"score": None, "deductions": ["⚠️ 평가 불가: 이 구간에 알람데이터 자체가 없음"],
                "details": pd.DataFrame(), "missing": [], "order_summary": "",
                "total_devices": len(golden_seq), "out_of_order_count": 0, "no_data": True}

    score = 100
    deductions = []
    details_list = []
    missing_tags = []
    matched = []

    for cp in golden_seq:
        hits = alarm_df[(alarm_df['Tag'] == cp["Tag"]) & (alarm_df['State'].str.upper() == cp["State"].upper())]
        if not hits.empty:
            first_t = hits.sort_values("Timestamp").iloc[0]["Timestamp"]
            matched.append({**cp, "Actual_Time": first_t, "Reached": True})
        else:
            score -= 5
            deductions.append(f"🔌 [기기 누락] {cp['Tag']} 동작 안 함 (-5점)")
            missing_tags.append(cp["Tag"])
            matched.append({**cp, "Actual_Time": None, "Reached": False})

    # 동시 발생(같은 목표시각 그룹) 꼬임 예외 처리
    # 같은 명령으로 동시에 시작되는 항목들도 통신/스캔주기 지연 때문에 실제로는 수십~수백ms씩 어긋나 발생한다.
    # 그래서 "실제 발생시각이 같은가"가 아니라 "기준 순서상 같은 목표시각(Target_Cumulative_Sec) 그룹인가"로
    # 판정해서, 애초에 순서를 보장할 수 없는(동시발생) 항목끼리는 순서 비교 자체를 하지 않는다.
    # 또 같은 태그가 상태만 다르게(ALARMED 한 번, NORMAL 한 번) 여러 번 등장할 수 있으므로
    # Tag만이 아니라 Tag+State 조합을 키로 쓴다(Tag만 쓰면 오류 하나가 가짜 순서꼬임 수십 개로 번짐).
    reached_items = [m for m in matched if m["Reached"]]
    reached_dict = {(m["Tag"], m["State"]): m for m in reached_items}

    expected_keys = [(item["Tag"], item["State"]) for item in reached_items]
    actual_order_items = sorted(reached_items, key=lambda x: x["Actual_Time"])
    actual_keys = [(item["Tag"], item["State"]) for item in actual_order_items]

    out_of_order_dict = {}
    for i, act_key in enumerate(actual_keys):
        exp_idx = expected_keys.index(act_key)
        if i != exp_idx:
            # i번째 자리에 원래 있어야 할 목표 태그
            exp_key_at_this_pos = expected_keys[i]

            target_act = reached_dict[act_key]["Target_Cumulative_Sec"]
            target_exp = reached_dict[exp_key_at_this_pos]["Target_Cumulative_Sec"]

            # 같은 목표시각 그룹(동시발생으로 설계된 항목들)끼리는 순서 비교 안 함 — 목표초 반올림 오차를
            # 감안해 완전 동일이 아니라 ±2초 이내면 같은 그룹으로 봄
            if abs(target_act - target_exp) > 2:
                out_of_order_dict[act_key] = f"순서 꼬임 (목표 {exp_idx + 1}번 ➡️ 실제 {i + 1}번)"

    order_summary = ""
    if out_of_order_dict:
        order_summary = f"총 {len(actual_keys)}개 기기 동작 중 {len(out_of_order_dict)}개 순서 다름 (동시발생 제외, 참고용)"

    # 테이블 구성을 위한 시간 계산
    base_time = reached_items[0]["Actual_Time"] if reached_items else None
    prev_time = base_time

    for i, item in enumerate(matched):
        tag = item["Tag"]
        tgt_cum, tgt_delta = int(item["Target_Cumulative_Sec"]), int(item["Target_Delta_Sec"])

        if not item["Reached"]:
            details_list.append({"Tag": tag, "목표(누적/구간)": f"{tgt_cum}s / {tgt_delta}s", "실제(누적/구간)": "미발생", "상태": "MISSING"})
            continue
            
        act_cum = int((item["Actual_Time"] - base_time).total_seconds())
        act_delta = 0 if item["Actual_Time"] == base_time else int((item["Actual_Time"] - prev_time).total_seconds())

        if item["Actual_Time"] == base_time:
            status = "BASE (0s)"
        elif (tag, item["State"]) in out_of_order_dict:
            status = out_of_order_dict[(tag, item["State"])]
        else:
            status = "GOOD"
            
        prev_time = item["Actual_Time"]
        
        details_list.append({"Tag": tag, "목표(누적/구간)": f"{tgt_cum}s / {tgt_delta}s", "실제(누적/구간)": f"{act_cum}s / {act_delta}s", "상태": status})

    return {
        "score": max(0, score),
        "deductions": deductions,
        "details": pd.DataFrame(details_list),
        "missing": missing_tags,
        "order_summary": order_summary,
        "total_devices": len(matched),                  # 전체 점검 기기 수
        "out_of_order_count": len(out_of_order_dict),   # 순서 꼬임 발생 건수
        "no_data": False,
    }
# ==========================================
# 5. 출력 헬퍼 함수
# ==========================================
def print_detailed_table(title: str, df: pd.DataFrame):
    if df.empty: return
    print(f"\n   🔍 {title}")
    print("   " + "-" * 75)
    table_str = df.to_string(index=False, justify='left')
    for line in table_str.split('\n'): print(f"   {line}")
    print("   " + "-" * 75)

# ==========================================
# 6. 메인 테스트 루프
# ==========================================
def main():
    if len(sys.argv) < 2:
        print("사용법: python src/3_evaluate_health.py [날짜 6자리]")
        sys.exit(1)

    target_date = sys.argv[1]
    project_root = Path(__file__).resolve().parent.parent

    op_dir = project_root / "data" / "processed" / "operations"
    alarms_dir = project_root / "data" / "processed" / "alarms"
    config_dir = project_root / "output" / "analysis" / "alarms"
    common.ensure_seed_files()

    timeline_files = list(op_dir.glob(f"CC_{target_date}_timeline*.csv"))
    if not timeline_files:
        print(f"❌ {target_date} 일자의 타임라인 파일을 찾을 수 없습니다.")
        sys.exit(1)
        
    timeline_df = pd.read_csv(timeline_files[0], parse_dates=["Start_Time", "End_Time"])
    
    gt_alarms = pd.read_csv(next(alarms_dir.glob(f"GT_Alarm_{target_date}*.csv")), parse_dates=["Timestamp"]) if list(alarms_dir.glob(f"GT_Alarm_{target_date}*.csv")) else pd.DataFrame()
    st_alarms = pd.read_csv(next(alarms_dir.glob(f"ST_Alarm_{target_date}*.csv")), parse_dates=["Timestamp"]) if list(alarms_dir.glob(f"ST_Alarm_{target_date}*.csv")) else pd.DataFrame()

    gt_timing = load_config(config_dir / "GT_Timing_Checkpoints.csv")
    st_timing = load_config(config_dir / "ST_Timing_Checkpoints.csv")
    gt_seq = load_config(config_dir / "GT_Golden_Standard_Sequence_final.csv")
    st_seq = load_config(config_dir / "ST_Golden_Standard_Sequence_final.csv")

    print(f"\n🚀 [{target_date}] 건전성 평가 및 상세 데이터 검증 (동시발생 꼬임 무시 적용)\n" + "="*80)

    target_segments = timeline_df[timeline_df['State'].isin(['starting', 'shutdown'])]
    
    for _, seg in target_segments.iterrows():
        seg_id = seg.get('Segment_ID', '?')
        state = seg['State']
        state_ko = "기동" if state == "starting" else "정지"
        
        start_t = seg['Start_Time'] - pd.Timedelta(minutes=30)
        end_t = seg['End_Time'] + pd.Timedelta(minutes=30)
        
        print(f"\n▶️ [Segment {seg_id}] {seg['Start_Time'].strftime('%H:%M')} ~ {seg['End_Time'].strftime('%H:%M')} ({state_ko} 구간)")
        print("=" * 80)

        # ----------------- GT -----------------
        if not gt_alarms.empty:
            seg_gt_alrm = gt_alarms[(gt_alarms['Timestamp'] >= start_t) & (gt_alarms['Timestamp'] <= end_t)]
            res_gt_time = evaluate_timing(seg_gt_alrm, state, gt_timing.get(state, []))
            res_gt_seq = evaluate_sequence(seg_gt_alrm, state, gt_seq.get(state, []))
            
            print(f"🔥 [GT 타이밍 점수]: {res_gt_time['score']}점")
            if res_gt_time['missing']: print(f"    🚨 [누락 항목]: {', '.join(res_gt_time['missing'])}")
            if res_gt_time['delayed']: print(f"    ⚠️ [지연 항목]: {', '.join(res_gt_time['delayed'])}")
            if not res_gt_time['deductions']: print("    ✅ 완벽함 (감점 없음)")
            
            print_detailed_table("GT 타이밍(속도) 목표 vs 실제 상세 비교", res_gt_time['details'])
            
            print(f"⚙️ [GT 기기 시퀀스 점수]: {res_gt_seq['score']}점")
            if res_gt_seq['missing']: print(f"    🚨 [동작 누락]: {', '.join(res_gt_seq['missing'])}")
            if res_gt_seq['order_summary']: print(f"    🔄 [순서 꼬임]: {res_gt_seq['order_summary']}")
            if not res_gt_seq['deductions']: print("    ✅ 완벽함 (누락 없음)")
            
            print_detailed_table("GT 기기 시퀀스 목표 vs 실제 상세 비교", res_gt_seq['details'])
        
        # ----------------- ST -----------------
        if not st_alarms.empty:
            seg_st_alrm = st_alarms[(st_alarms['Timestamp'] >= start_t) & (st_alarms['Timestamp'] <= end_t)]
            res_st_time = evaluate_timing(seg_st_alrm, state, st_timing.get(state, []))
            res_st_seq = evaluate_sequence(seg_st_alrm, state, st_seq.get(state, []))
            
            print(f"\n💨 [ST 타이밍 점수]: {res_st_time['score']}점")
            if res_st_time['missing']: print(f"    🚨 [누락 항목]: {', '.join(res_st_time['missing'])}")
            if res_st_time['delayed']: print(f"    ⚠️ [지연 항목]: {', '.join(res_st_time['delayed'])}")
            if not res_st_time['deductions']: print("    ✅ 완벽함 (감점 없음)")
            
            print_detailed_table("ST 타이밍(속도) 목표 vs 실제 상세 비교", res_st_time['details'])
            
            print(f"⚙️ [ST 기기 시퀀스 점수]: {res_st_seq['score']}점")
            if res_st_seq['missing']: print(f"    🚨 [동작 누락]: {', '.join(res_st_seq['missing'])}")
            if res_st_seq['order_summary']: print(f"    🔄 [순서 꼬임]: {res_st_seq['order_summary']}")
            if not res_st_seq['deductions']: print("    ✅ 완벽함 (누락 없음)")
            
            print_detailed_table("ST 기기 시퀀스 목표 vs 실제 상세 비교", res_st_seq['details'])

if __name__ == "__main__":
    main()