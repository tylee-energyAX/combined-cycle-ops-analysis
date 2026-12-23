from __future__ import annotations
from pathlib import Path
import importlib
import os
import re
import base64
import pandas as pd
import sys
import markdown
from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parent.parent / ".env")
sys.path.insert(0, str(Path(__file__).resolve().parent))
import common

# ==========================================
# 1. 기존 스크립트 모듈 재사용 (파일 수정 없이 함수만 import)
# ==========================================
startup_mod = importlib.import_module("2_analyze_startup")
abnormal_mod = importlib.import_module("3_analyze_abnormal")
health_mod = importlib.import_module("3_evaluate_health")
op_mod = importlib.import_module("1_preprocess_operations")

# ==========================================
# 1-1. 리포트 HTML 헬퍼 함수
# ==========================================
def create_standalone_report(original_html: str, project_root: Path) -> str:
    """기존 HTML의 외부 링크 파일들을 읽어들여 Base64로 내장하고 모달 팝업 형태로 변환합니다."""

    modal_assets = """
    <style>
        .modal { display: none; position: fixed; z-index: 1000; left: 0; top: 0; width: 100%; height: 100%; background-color: rgba(0,0,0,0.85); backdrop-filter: blur(5px); }
        .modal-content { background-color: #fff; margin: 2vh auto; padding: 0; width: 96vw; height: 96vh; border-radius: 8px; overflow: hidden; position: relative; box-shadow: 0 4px 20px rgba(0,0,0,0.3); }
        .close-btn { position: absolute; right: 20px; top: 15px; color: #fff; background: #e74c3c; border: none; padding: 10px 20px; font-size: 16px; font-weight: bold; cursor: pointer; border-radius: 5px; z-index: 1001; transition: background 0.3s; box-shadow: 0 2px 5px rgba(0,0,0,0.2); }
        .close-btn:hover { background: #c0392b; }
        iframe.embedded-iframe { width: 100%; height: 100%; border: none; }
    </style>
    <script>
        function openModal(id, b64_content) {
            document.getElementById(id).style.display = "block";
            document.body.style.overflow = "hidden";
            var iframe = document.getElementById('iframe_' + id);
            // 메모리 과부하 방지를 위해 클릭 시점에 렌더링 (지연 로딩)
            if(!iframe.src) { iframe.src = "data:text/html;base64," + b64_content; }
        }
        function closeModal(id) {
            document.getElementById(id).style.display = "none";
            document.body.style.overflow = "auto";
        }
    </script>
    """

    standalone_html = original_html.replace("</head>", modal_assets + "\n</head>")

    modals_html = []
    script_vars = []
    modal_counter = 0

    pattern = re.compile(r'<a\s+href="\.\./([^"]+)"\s+class="btn([^"]*)"([^>]*)>(.*?)</a>')

    def replacer(match):
        nonlocal modal_counter
        rel_path = match.group(1)
        btn_class = match.group(2)
        btn_attrs = match.group(3).replace('target="_blank"', '')
        btn_text = match.group(4)

        file_path = project_root / "output" / rel_path

        if file_path.exists():
            modal_id = f"embedded_modal_{modal_counter}"
            var_name = f"b64_{modal_id}"
            modal_counter += 1

            with open(file_path, "rb") as f:
                b64_data = base64.b64encode(f.read()).decode('utf-8')

            script_vars.append(f'const {var_name} = "{b64_data}";')

            modals_html.append(f"""
            <div id="{modal_id}" class="modal">
                <div class="modal-content">
                    <button class="close-btn" onclick="closeModal('{modal_id}')">✖ 닫기 (Close)</button>
                    <iframe id="iframe_{modal_id}" class="embedded-iframe"></iframe>
                </div>
            </div>
            """)

            return f'<button class="btn{btn_class}"{btn_attrs} onclick="openModal(\'{modal_id}\', {var_name})" style="border:none; cursor:pointer;">{btn_text}</button>'
        else:
            return match.group(0)

    standalone_html = pattern.sub(replacer, standalone_html)

    injection = f"<script>\n{chr(10).join(script_vars)}\n</script>\n" + "\n".join(modals_html)
    standalone_html = standalone_html.replace("</body>", injection + "\n</body>")

    return standalone_html


def generate_filtered_alarm_list_html(alarm_df: pd.DataFrame, noise_tags: set, highlight_tags: set, title: str, output_path: Path) -> str:
    if alarm_df.empty: return "#"
    df = alarm_df.copy()
    df['Tag_upper'] = df['Tag'].astype(str).str.strip().str.upper()
    df_filtered = df[~df['Tag_upper'].isin(noise_tags)].sort_values('Timestamp')
    if df_filtered.empty: return "#"

    html = f"""
    <!DOCTYPE html>
    <html>
    <head>
        <meta charset="utf-8">
        <title>{title} 알람 목록</title>
        <style>
            body {{ font-family: 'Malgun Gothic', sans-serif; background-color: #f4f7f6; padding: 20px; color: #333; }}
            table {{ width: 100%; border-collapse: collapse; background: #fff; box-shadow: 0 2px 5px rgba(0,0,0,0.1); font-size: 13px; }}
            th {{ background-color: #2c3e50; color: white; padding: 10px; border: 1px solid #dcdde1; position: sticky; top: 0; }}
            td {{ padding: 8px; border: 1px solid #dcdde1; text-align: center; }}
            .highlight {{ background-color: #ffeaa7; font-weight: bold; color: #d35400; }}
        </style>
    </head>
    <body>
        <h2 style="color: #2980b9; border-bottom: 2px solid #3498db; padding-bottom: 10px;">🕒 {title} (정상이벤트·이미 관리 중인 항목 제외)</h2>
        <p>총 <b>{len(df_filtered)}</b>개의 유효 알람이 시간순으로 정렬되었습니다. <br>
        <span style="background-color: #ffeaa7; padding: 2px 5px; font-weight: bold; color: #d35400;">음영 처리된 항목</span>은 진단 엔진이 포착한 요주의(Vital Few) 알람입니다.</p>
        <table><tr><th style="width: 15%;">발생 시각</th><th style="width: 25%;">태그 (Tag)</th><th style="width: 15%;">상태 (State)</th><th style="width: 45%;">설명 (Description)</th></tr>
    """
    for _, row in df_filtered.iterrows():
        tag = row['Tag_upper']
        row_class = " class='highlight'" if tag in highlight_tags else ""
        ts_str = row['Timestamp'].strftime('%Y-%m-%d %H:%M:%S')
        html += f"<tr{row_class}><td>{ts_str}</td><td style='text-align: left; padding-left: 10px;'>{row['Tag']}</td><td>{row['State']}</td><td style='text-align: left; padding-left: 10px;'>{row.get('Description', '')}</td></tr>"
    html += "</table></body></html>"

    with open(output_path, "w", encoding="utf-8") as f:
        f.write(html)
    return f"../reports/{output_path.name}"


def generate_timing_table_html(df: pd.DataFrame) -> str:
    if df.empty: return "<p style='color: #7f8c8d;'>해당 구간의 타이밍 데이터가 없습니다.</p>"
    html = "<table style='font-size: 13px; margin-top: 5px; margin-bottom: 15px; width: 100%; border-collapse: collapse;'><tr>"
    for col in df.columns: html += f"<th style='background-color: #ecf0f1; color: #2c3e50; text-align: center; border: 1px solid #dcdde1; padding: 8px;'>{col}</th>"
    html += "</tr>"
    for _, row in df.iterrows():
        html += "<tr>"
        for col in df.columns:
            val = str(row[col])
            style = "text-align: center; border: 1px solid #dcdde1; padding: 6px;"
            if val == "MISSING": style += " color: #e74c3c; font-weight: bold;"
            elif "DELAY" in val: style += " color: #e67e22; font-weight: bold;"
            elif col == "Tag": style += " font-weight: bold; text-align: left; padding-left: 15px;"
            html += f"<td style='{style}'>{val}</td>"
        html += "</tr>"
    html += "</table>"
    return html


def generate_health_block_html(state_ko: str, time_str: str, res_time: dict, res_seq: dict, chart_link: str, btn_label: str, alarm_link: str) -> str:
    time_table_html = generate_timing_table_html(res_time.get('details', pd.DataFrame()))
    no_data = bool(res_time.get('no_data') or res_seq.get('no_data'))

    time_score = res_time.get('score')
    time_score_str = "평가불가" if time_score is None else f"{time_score}점"

    seq_score = res_seq.get('score')
    seq_score_str = "평가불가" if seq_score is None else f"{seq_score}점"

    total_dev = res_seq.get('total_devices', 0)
    if res_seq.get('no_data'):
        seq_missing = "평가불가 (알람데이터 없음)"
        missing_color = "#7f8c8d"
        seq_order = "평가불가 (알람데이터 없음)"
        order_color = "#7f8c8d"
    else:
        seq_missing = ", ".join(res_seq.get('missing', []))
        if not seq_missing: seq_missing = "없음 (완벽함)"
        ooo_count = res_seq.get('out_of_order_count', 0)
        seq_order = f"{ooo_count}개 순서 다름" if ooo_count > 0 else "없음 (완벽함)"
        order_color = "#f39c12" if ooo_count > 0 else "#27ae60"
        missing_color = "#e74c3c" if res_seq.get('missing') else "#27ae60"

    data_warning_html = ""
    if no_data:
        data_warning_html = (
            "<p style='color: #e67e22; font-weight: bold; font-size: 13px; margin: 4px 0 10px;'>"
            "⚠️ 이 구간은 알람데이터 자체가 없어 정량 평가를 수행하지 못했습니다 — 아래는 참고하지 마세요.</p>"
        )

    html = f"""
    <div style="flex: 1; min-width: 45%; margin-bottom: 20px; padding: 15px; border: 1px solid #dcdde1; border-radius: 5px; background-color: #fafbfc;">
        <div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 10px;">
            <h4 style="color: #2980b9; font-size: 16px; margin: 0; border-left: 4px solid #2980b9; padding-left: 10px;">[{state_ko} 구간] {time_str}</h4>
            <div style="display: flex; gap: 8px;">
                <a href="{alarm_link}" class="btn {'btn-disabled' if alarm_link == '#' else ''}" target="_blank" style="margin-right: 0; padding: 4px 10px; font-size: 12px; background-color: #16a085; border-radius: 4px;">📋 알람 목록</a>
                <a href="{chart_link}" class="btn {'btn-disabled' if chart_link == '#' else ''}" target="_blank" style="margin-right: 0; padding: 4px 10px; font-size: 12px; border-radius: 4px;">📈 {btn_label}</a>
            </div>
        </div>
        {data_warning_html}
        <h5 style="color: #34495e; margin-bottom: 5px; font-size: 14px;">⏱️ 구간별 경과시간 비교 : {time_score_str}</h5>
        {time_table_html}
        <h5 style="color: #34495e; margin-bottom: 5px; margin-top: 15px; font-size: 14px;">⚙️ 총 {total_dev}개 정상 동작 여부 점검 : {seq_score_str}</h5>
        <ul style="margin-top: 0; font-size: 13px; background: #fff; padding: 10px 15px 10px 30px; border-radius: 4px; border: 1px solid #ecf0f1; line-height: 1.6;">
            <li><strong>동작 누락 기기:</strong> <span style="color: {missing_color}; font-weight: bold;">{seq_missing}</span></li>
            <li><strong>동작순서 오류 건:</strong> <span style="color: {order_color}; font-weight: bold;">{seq_order}</span></li>
        </ul>
    </div>
    """
    return html


def _health_summary_line(turbine: str, state_ko: str, time_str: str, res_time: dict, res_seq: dict) -> str:
    """AI 브리핑 프롬프트에 넣을 한 줄 요약. 알람데이터가 없어 평가 자체를 못 한 구간은 점수 대신
    '평가불가'로 명시해서, AI가 이걸 '완벽한 100점'으로 오인해 서술하지 않도록 한다."""
    if res_time.get("no_data") or res_seq.get("no_data"):
        return f"[{state_ko} {time_str}] {turbine}: 평가불가(이 구간 알람데이터 없음 — 점수는 참고하지 말 것)"
    seq_order_bad = res_seq.get('deductions') and any('순서' in d for d in res_seq['deductions'])
    return (f"[{state_ko} {time_str}] {turbine}: 경과시간 비교 {res_time['score']}점, "
            f"정상동작 여부 점검 {res_seq['score']}점(동작 누락 기기 {len(res_seq['missing'])}건"
            f"{', 순서 오류 있음' if seq_order_bad else ''})")


def generate_stats_html(title: str, res_dict: dict) -> str:
    if not res_dict or "stats" not in res_dict: return f"<h3>{title}</h3><p>✅ 진단된 비정상 알람이 없습니다.</p>"
    stats = res_dict["stats"]
    vital_few = res_dict.get("vital_few", pd.DataFrame())

    html = f"""
    <h3 style="color: #2c3e50; border-bottom: 2px solid #bdc3c7; padding-bottom: 5px; margin-top: 30px;">{title}</h3>
    <div style="background: #fff; border: 1px solid #dcdde1; padding: 20px; border-radius: 8px; margin-bottom: 20px; box-shadow: 0 2px 4px rgba(0,0,0,0.05);">
        <ul style="list-style-type: none; padding-left: 0; line-height: 2.0; margin: 0; font-size: 15px;">
            <li><strong>[1] 당일 총 관리대상 알람이벤트 :</strong> <span style="color: #c0392b; font-weight: bold;">{stats['Total_Alarms']}건 발생</span></li>
            <li><strong>[2] 장기 과거 이력 연계 &nbsp;&nbsp;&nbsp;&nbsp;&nbsp;:</strong> 🆕 신규 돌발 결함 [{stats['Hist_New_Count']}종] &nbsp;|&nbsp; 🔄 기존 고질성 결함 [{stats['Hist_Old_Count']}종]</li>
            <li><strong>[3] 위험도 등급별 분류 &nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;:</strong> 🔴 중대 결함(High) [{stats['Sev_High']}종] &nbsp;|&nbsp; 🟡 일반 경보(Med) [{stats['Sev_Med']}종] &nbsp;|&nbsp; ⚪ 상태 변동 [{stats['Sev_Low']}종]</li>
            <li><strong>[4] 운전 세그먼트별 분포 &nbsp;&nbsp;&nbsp;&nbsp;:</strong> ⚙️ 기동 구간 [{stats['State_Start']}건] &nbsp;|&nbsp; 🛑 정지 구간 [{stats['State_Stop']}건] &nbsp;|&nbsp; 🌙 정지중(유휴) [{stats['State_Idle']}건] &nbsp;|&nbsp; ⚡ 정상 운전 중 [{stats['State_Normal']}건]</li>
            <li><strong>[5] 알람 동작 패턴별 분류 &nbsp;&nbsp;&nbsp;:</strong> 📳 무의미한 채터링 [{stats['Pat_Chattering']}종] &nbsp;|&nbsp; ⏳ 만성 고착 [{stats['Pat_Chronic']}종] &nbsp;|&nbsp; 🎯 돌발성 단발 경보 [{stats['Pat_Isolated']}종]</li>
        </ul>
    </div>
    """
    if not vital_few.empty:
        html += """
        <h4 style="color: #c0392b; margin-top: 20px;">🔥 최우선 현장 정비 대상 (Vital Few)</h4>
        <table style="width: 100%; border-collapse: collapse; box-shadow: 0 1px 3px rgba(0,0,0,0.1);">
            <tr><th style="background-color: #34495e; color: white; padding: 10px; border: 1px solid #ecf0f1; width: 14%;">태그 (Tag)</th><th style="background-color: #34495e; color: white; padding: 10px; border: 1px solid #ecf0f1; width: 23%;">알람 설명</th><th style="background-color: #34495e; color: white; padding: 10px; border: 1px solid #ecf0f1; width: 9%;">발생 구간</th><th style="background-color: #34495e; color: white; padding: 10px; border: 1px solid #ecf0f1; width: 14%;">발생 횟수</th><th style="background-color: #34495e; color: white; padding: 10px; border: 1px solid #ecf0f1; width: 20%;">예상 원인</th><th style="background-color: #34495e; color: white; padding: 10px; border: 1px solid #ecf0f1; width: 20%;">조치 방안</th></tr>
        """
        for _, row in vital_few.iterrows():
            op_state_ko = {"starting": "기동", "shutdown": "정지", "stop": "정지중(유휴)"}.get(row['Op_State'], "정상운전")
            # Hist_Count는 누적발생횟수가 아니라 신규(0)/기존(1) 플래그라 횟수 대신 배지 문구로 표시한다.
            hist_label = "🆕 신규" if row.get('Hist_Count', 0) == 0 else "🔄 기존이력있음"
            html += f"<tr style='background-color: #f9fbfb;'><td style='padding: 10px; border: 1px solid #ecf0f1;'><strong>{row['Tag']}</strong><br><span style='font-size: 12px; color: #7f8c8d;'>({row['State']})</span></td><td style='padding: 10px; border: 1px solid #ecf0f1;'>{row['Description']}</td><td style='text-align: center; padding: 10px; border: 1px solid #ecf0f1;'>{op_state_ko}</td><td style='text-align: center; padding: 10px; border: 1px solid #ecf0f1; font-size: 13px;'>금회: <strong>{row.get('Count', 0)}</strong>회<br>{hist_label}</td><td style='padding: 10px; border: 1px solid #ecf0f1;'>{row['Potential_Cause']}</td><td style='padding: 10px; border: 1px solid #ecf0f1;'>{row['Operator_Action']}</td></tr>"
        html += "</table>"
    else: html += "<p style='padding: 10px; background-color: #e8f8f5; color: #16a085; border-radius: 5px;'>✅ 금일 조치가 필요한 중대 돌발 결함(Vital Few)이 발견되지 않았습니다.</p>"
    return html

# 사이클 번호는 이 날짜를 1회차 기준으로 새로 채번한 것 (config/settings.yaml의 report 항목)
CYCLE_NUMBERING_BASE_DATE = common.report_setting("cycle_numbering_base_date", "")
REPORT_TITLE_PREFIX = common.report_setting("title_prefix", "")

# 정지 차트/마일스톤을 만들 때 'stop' 세그먼트 자체가 며칠씩 이어질 수 있으므로,
# 트립으로 종료된 경우 차트/평가 윈도우를 이 시간만큼으로 제한합니다.
TRIP_WINDOW_CAP = pd.Timedelta(hours=1)

# ==========================================
# 2. 마일스톤 태그/스펙 정의 (2_analyze_startup.py와 같은 설정을 공유)
# ==========================================
GT_TAGS, ST_TAGS = startup_mod.GT_TAGS, startup_mod.ST_TAGS
GT_UP_SPECS, ST_UP_SPECS = startup_mod.GT_UP_SPECS, startup_mod.ST_UP_SPECS
GT_DOWN_SPECS, ST_DOWN_SPECS = startup_mod.GT_DOWN_SPECS, startup_mod.ST_DOWN_SPECS
COL_GT_OUTPUT, COL_ST_OUTPUT = common.column("gt_output"), common.column("st_output")

# ==========================================
# 3. 사이클 레지스트리
# ==========================================
def build_cycle_registry(op_dir: Path) -> pd.DataFrame:
    """모든 CC_*_timeline.csv를 스캔해서 Cycle_ID별 시작/종료/완료여부를 계산합니다."""
    timeline_files = sorted(op_dir.glob("CC_*_timeline.csv"))
    parts = []
    for tf in timeline_files:
        date_str = tf.stem.replace("CC_", "").replace("_timeline", "")
        t = pd.read_csv(tf, parse_dates=["Start_Time", "End_Time"])
        if "Cycle_ID" not in t.columns:
            continue  # Cycle_ID 도입 이전 파일(재처리 전)은 스킵
        t["Date"] = date_str
        parts.append(t)
    if not parts:
        return pd.DataFrame(columns=["Cycle_ID", "Start_Date", "Start_Time", "End_Date", "End_Time", "Status", "Report_Path", "Progress_Path"])

    full = pd.concat(parts, ignore_index=True)
    records = []
    for cid, g in full.groupby("Cycle_ID"):
        g = g.sort_values("Start_Time")
        op_segs = g[g["State"] != "stop"]
        if op_segs.empty:
            continue  # 이 사이클엔 기동/운전/정지 세그먼트가 없음(순수 idle 구간) -> 리포트 대상 아님
        start_row, end_row = op_segs.iloc[0], op_segs.iloc[-1]
        is_closed = (g["State"] == "stop").any()
        records.append({
            "Cycle_ID": int(cid),
            "Start_Date": start_row["Date"], "Start_Time": start_row["Start_Time"],
            "End_Date": end_row["Date"], "End_Time": end_row["End_Time"],
            "Status": "closed" if is_closed else "open",
            "Report_Path": "", "Progress_Path": ""
        })
    return pd.DataFrame(records)

def update_registry(op_dir: Path, registry_path: Path) -> pd.DataFrame:
    new_reg = build_cycle_registry(op_dir)
    if "Force_Closed" not in new_reg.columns:
        new_reg["Force_Closed"] = ""
    if "Force_Closed_Note" not in new_reg.columns:
        new_reg["Force_Closed_Note"] = ""
    if registry_path.exists() and not new_reg.empty:
        old_reg = pd.read_csv(registry_path)
        old_paths = dict(zip(old_reg["Cycle_ID"], old_reg.get("Report_Path", "")))
        new_reg["Report_Path"] = new_reg["Cycle_ID"].map(lambda c: old_paths.get(c, "")).fillna("")
        # 대시보드에서 데이터 공백 때문에 수동으로 임의종료 처리한 사이클은, timeline 재계산 결과가
        # 여전히 open이어도(=계속 데이터가 안 들어옴) 그 결정을 계속 유지한다 — 안 그러면 매번
        # 재계산할 때마다 open으로 되돌아가서 사용자가 내린 결정이 사라져버림.
        if "Force_Closed" in old_reg.columns:
            old_force = old_reg.set_index("Cycle_ID")[["Force_Closed", "Force_Closed_Note"]].to_dict("index")
            for cid, info in old_force.items():
                if str(info.get("Force_Closed", "")).strip().lower() == "true":
                    mask = new_reg["Cycle_ID"] == cid
                    if mask.any():
                        new_reg.loc[mask, "Force_Closed"] = "True"
                        new_reg.loc[mask, "Force_Closed_Note"] = info.get("Force_Closed_Note", "")
                        new_reg.loc[mask, "Status"] = "closed"
    registry_path.parent.mkdir(parents=True, exist_ok=True)
    new_reg.to_csv(registry_path, index=False, encoding="utf-8-sig")
    return new_reg

# 원본 자체가 영구 손상되어(다시 받아도 동일) 더 이상 기다리지 않기로 확인된 날짜들(config/settings.yaml).
# 이 날짜들은 check_cycle_data_completeness()의 보류 대상에서 제외한다 — 그래도 이 날짜가 걸린
# 사이클의 해당 구간(운전곡선/Op_State)은 데이터가 없는 채로 평가되니 리포트 안에서 계속 참고용으로
# 표시됨(날짜별 결측 자체가 사라지는 게 아니라, "무기한 보류"만 풀어주는 허용목록).
PERMANENTLY_MISSING_DATES = {str(d) for d in (common.report_setting("permanently_missing_dates", []) or [])}

# ==========================================
# 3-1. 사이클 원본 데이터 완비 여부 확인 (운전데이터/GT알람/ST알람 3종 중 하나라도 빠지면 보고서
# 품질이 훼손됨 — 예: 알람데이터가 없는 날은 건전성 점수가 "평가불가" 대신 거짓 만점으로 나올 수 있었음)
# ==========================================
def check_cycle_data_completeness(cycle_row: pd.Series, op_dir: Path, alarms_dir: Path) -> list[str]:
    """이 사이클이 걸쳐있는 모든 날짜에 대해 운전데이터(CC_*_master.csv)/GT알람/ST알람 3종이 다
    있는지 확인합니다. 하나라도 없는 날짜가 있으면 "날짜(빠진 것)" 형태의 문자열 리스트를 반환하고
    (빈 리스트면 데이터 완비), 호출부는 이 리스트가 비어있지 않으면 그 사이클의 리포트 생성을 보류합니다.
    PERMANENTLY_MISSING_DATES에 등록된 날짜는 영원히 보류되는 것을 막기 위해 이 목록에서 제외한다."""
    start_date = pd.to_datetime(cycle_row["Start_Date"], format="%y%m%d")
    end_date = pd.to_datetime(cycle_row["End_Date"], format="%y%m%d")
    date_strs = [d.strftime("%y%m%d") for d in pd.date_range(start_date, end_date, freq="D")]

    missing = []
    for ds in date_strs:
        if ds in PERMANENTLY_MISSING_DATES:
            continue
        lacking = []
        if not (op_dir / f"CC_{ds}_master.csv").exists():
            lacking.append("운전데이터")
        if not (alarms_dir / f"GT_Alarm_{ds}_processed.csv").exists():
            lacking.append("GT알람")
        if not (alarms_dir / f"ST_Alarm_{ds}_processed.csv").exists():
            lacking.append("ST알람")
        if lacking:
            missing.append(f"{ds}({'/'.join(lacking)} 없음)")
    return missing

# ==========================================
# 4. 사이클 데이터 병합 (날짜 경계를 넘는 master/alarm 데이터 합치기)
# ==========================================
SEGMENT_PAD = pd.Timedelta(minutes=30)       # 기동·정지 구간 앞뒤로 함께 보는 시간
PREV_DAY_LOOKBACK = pd.Timedelta(hours=2)     # 기동 전 교차확인이 거슬러 보는 최대 시간

def load_cycle_data(cycle_row: pd.Series, op_dir: Path, alarms_dir: Path):
    start_date = pd.to_datetime(cycle_row["Start_Date"], format="%y%m%d")
    end_date = pd.to_datetime(cycle_row["End_Date"], format="%y%m%d")
    date_strs = [d.strftime("%y%m%d") for d in pd.date_range(start_date, end_date, freq="D")]

    master_parts, gt_parts, st_parts = [], [], []
    for ds in date_strs:
        mp = op_dir / f"CC_{ds}_master.csv"
        if mp.exists():
            master_parts.append(pd.read_csv(mp, parse_dates=["Timestamp"]))
        gp = alarms_dir / f"GT_Alarm_{ds}_processed.csv"
        if gp.exists():
            gt_parts.append(pd.read_csv(gp, parse_dates=["Timestamp"]))
        sp = alarms_dir / f"ST_Alarm_{ds}_processed.csv"
        if sp.exists():
            st_parts.append(pd.read_csv(sp, parse_dates=["Timestamp"]))

    master_df = pd.concat(master_parts, ignore_index=True).sort_values("Timestamp").reset_index(drop=True) if master_parts else pd.DataFrame()
    gt_alarms = pd.concat(gt_parts, ignore_index=True).sort_values("Timestamp").reset_index(drop=True) if gt_parts else pd.DataFrame()
    st_alarms = pd.concat(st_parts, ignore_index=True).sort_values("Timestamp").reset_index(drop=True) if st_parts else pd.DataFrame()

    # 기동 채점은 기동 30분 전부터, 기동 신호 교차확인은 2시간 전부터 본다. 사이클이 자정 직후에
    # 시작하면 그 부분이 전날 파일에 있으므로, 전날 파일에서 그 부분(운전데이터·알람)만 덧붙인다. 운전데이터도 같이 붙여야 그 알람의 운전 상태가
    # 바르게 판정된다(없으면 기본값 '정상운전'으로 잘못 표시됨).
    pad_from = pd.to_datetime(cycle_row["Start_Time"]) - PREV_DAY_LOOKBACK
    if pad_from < start_date:
        prev_ds = (start_date - pd.Timedelta(days=1)).strftime("%y%m%d")
        def _tail(path, df):
            if not path.exists():
                return df
            extra = pd.read_csv(path, parse_dates=["Timestamp"])
            extra = extra[extra["Timestamp"] >= pad_from]
            return pd.concat([extra, df], ignore_index=True).sort_values("Timestamp").reset_index(drop=True) if not df.empty else extra.reset_index(drop=True)
        master_df = _tail(op_dir / f"CC_{prev_ds}_master.csv", master_df)
        gt_alarms = _tail(alarms_dir / f"GT_Alarm_{prev_ds}_processed.csv", gt_alarms)
        st_alarms = _tail(alarms_dir / f"ST_Alarm_{prev_ds}_processed.csv", st_alarms)
    return master_df, gt_alarms, st_alarms

def get_cycle_segments(master_df: pd.DataFrame, cycle_id: int) -> pd.DataFrame:
    """병합된 master_df에서 이 Cycle_ID에 속한 행만 추려, 날짜별로 초기화된 segment_id 대신
    새로 세그먼트를 끊어서 반환합니다 (여러 날짜 파일을 합쳤을 때 segment_id가 중복되는 문제 방지).

    Report_Class: 'starting'|'shutdown'|'trip_shutdown'|None.
    trip_shutdown = 정상 shutdown 절차 없이(starting/normal에서 곧바로) stop으로 트립된 경우.
    이 경우도 GT/ST 정지 챠트·마일스톤을 만들되, 트립 경위를 리포트에 별도로 표시합니다."""
    cyc = master_df[master_df["Cycle_ID"] == cycle_id].copy().reset_index(drop=True)
    cyc["_seg"] = (cyc["cc_state"] != cyc["cc_state"].shift(1)).cumsum()
    rows = []
    for seg_id, g in cyc.groupby("_seg"):
        state = g["cc_state"].iloc[0]
        event = g["cc_event"].iloc[0] if "cc_event" in g.columns else "none"
        if state == "starting":
            report_class = "starting"
        elif state == "shutdown":
            report_class = "shutdown"
        elif state == "stop" and event in ("trip_during_start", "trip_during_normal"):
            report_class = "trip_shutdown"
        else:
            report_class = None
        rows.append({
            "Segment_ID": seg_id,
            "State": state,
            "Event": event,
            "Report_Class": report_class,
            "Start_Time": g["Timestamp"].min(),
            "End_Time": g["Timestamp"].max(),
        })
    return pd.DataFrame(rows)

def build_full_timeline(master_df: pd.DataFrame) -> pd.DataFrame:
    """get_cycle_segments()와 달리 Cycle_ID로 자르지 않고 master_df 전체(=이 사이클이 걸친 날짜
    전체)를 cc_state 연속구간으로 나눈다. execute_7step_statistical_funnel()의 Op_State 판정용
    — cyc_timeline(현재 사이클 구간만)을 그대로 쓰면, 사이클 경계에 걸친 알람(예: 정지 후 다음
    사이클 기동 전까지의 유휴/'stop' 구간에서 발생한 알람)이 어느 구간에도 안 걸려서 get_operating_state()가
    기본값 'normal'(정상운전)로 잘못 표시하는 문제가 있었음(완전 정지 상태에서 발생한 알람이
    "정상운전 중 발생"으로 보고되던 문제)."""
    full = master_df.sort_values("Timestamp").reset_index(drop=True)
    full["_seg"] = (full["cc_state"] != full["cc_state"].shift(1)).cumsum()
    rows = [
        {"Segment_ID": seg_id, "State": g["cc_state"].iloc[0],
         "Start_Time": g["Timestamp"].min(), "End_Time": g["Timestamp"].max()}
        for seg_id, g in full.groupby("_seg")
    ]
    return pd.DataFrame(rows)

def summarize_by_output_band(df: pd.DataFrame, out_col: str, tags_dict: dict, band_size: float = 10.0) -> pd.DataFrame:
    """정상운전 구간 데이터를 출력(out_col) band_size(%) 간격으로 나눠 각 태그의 최소/평균/최대를 요약합니다."""
    d = df[df[out_col].notna()].copy()
    if d.empty:
        return pd.DataFrame()
    d["_band"] = (d[out_col] // band_size * band_size).clip(lower=0)
    rows = []
    for band, g in d.groupby("_band"):
        row = {"_band": band, "출력 구간": f"{band:.0f}~{band + band_size:.0f}%", "체류시간(분)": len(g)}
        for col, name in tags_dict.items():
            if col == out_col or col not in g.columns or not g[col].notna().any():
                continue
            row[f"{name}<br>(Min/Mean/Max)"] = f"{g[col].min():.1f} / {g[col].mean():.1f} / {g[col].max():.1f}"
        rows.append(row)
    return pd.DataFrame(rows).sort_values("_band").drop(columns=["_band"]).reset_index(drop=True)

# ==========================================
# 4-1. 데이터 품질 검증 — 고착값(stuck value) 검출 + 알람 교차검증
# (운전데이터만으로 내린 기동/정지/트립 진단이 실제로 신뢰할 만한지 알람이벤트로 크로스체크)
# ==========================================
def latest_chart_versions(paths: list[Path]) -> list[Path]:
    """{...}_v{N}.png 패턴에서 같은 챠트(버전 제외 동일 이름)의 최신 버전(가장 큰 N)만 남깁니다.
    재생성을 반복하면 get_next_analysis_version()이 기존 파일을 지우지 않고 계속 새 버전을 쌓는데,
    glob으로 모으면 예전 버전까지 전부 포함돼(예: v1~v5) AI에 같은 챠트를 중복 전송하게 되는 문제를 막음."""
    latest: dict[str, tuple[int, Path]] = {}
    for p in paths:
        m = re.match(r"(.+)_v(\d+)\.png$", p.name)
        if not m:
            continue
        key, ver = m.group(1), int(m.group(2))
        if key not in latest or ver > latest[key][0]:
            latest[key] = (ver, p)
    return sorted((p for _, p in latest.values()), key=lambda p: p.name)

STUCK_CHECK_COLS = op_mod.STUCK_CHECK_COLS

# 정지(stop) 상태에서는 출력이 0 근접값에 오래 머무는 게 물리적으로 당연함(설비가 꺼져있으니 낼 출력이 없음).
# 이 경우까지 "고착값"으로 보고하면, 정지 이후 대기시간이 길수록(4시간 임계값을 자연히 넘김) 매번 오탐이 남으므로
# 출력 컬럼은 고착값이 오프라인 기준값 이내(=0 근접)면 경고에서 제외.
# 속도 컬럼은 부하가 실제로 변하는 중에도 고착되면 진짜 센서/통신 이상일 수 있어 제외하지 않음.
NEAR_ZERO_EXCLUDE_COLS = {COL_GT_OUTPUT: op_mod.GT_OUTPUT_OFFLINE_THRESHOLD, COL_ST_OUTPUT: op_mod.ST_OUTPUT_OFFLINE_THRESHOLD}

def check_segment_stuck_data(seg_group: pd.DataFrame, min_ratio: float = 0.5) -> list[str]:
    """1_preprocess_operations.py가 미리 계산해 둔 {col}_STUCK 플래그(자정 경계 이월 반영)를 기반으로,
    세그먼트 구간의 상당 비율(min_ratio)이 고착돼 있으면 경고 문구를 반환합니다."""
    warnings = []
    n = len(seg_group)
    if n == 0:
        return warnings
    for col in STUCK_CHECK_COLS:
        flag_col = f"{col}_STUCK"
        if flag_col not in seg_group.columns:
            continue
        stuck_mask = seg_group[flag_col]
        stuck_minutes = int(stuck_mask.sum())
        ratio = stuck_minutes / n
        if ratio < min_ratio:
            continue
        threshold = NEAR_ZERO_EXCLUDE_COLS.get(col)
        if threshold is not None:
            stuck_vals = seg_group.loc[stuck_mask, col]
            if not stuck_vals.empty and abs(stuck_vals.iloc[0]) < threshold:
                continue
        warnings.append(f"<code>{col}</code> 값이 이 구간의 {int(round(ratio*100))}%({stuck_minutes}분) 동안 완전히 동일하게 고착됨")
    return warnings

# 마스터 보호 트립 신호(속성 MASTER_TRIP)는 정상 정지 절차에서도 함께 뜨는 공용 신호라 트립 여부 자체를
# 판별하는 데는 못 쓴다 — 세부 원인 신호(속성 TRIP_CAUSE) 목록은 1_preprocess_operations.py(op_mod)가 정본이며
# 여기서는 그대로 참조만 한다.
MASTER_TRIP_TAGS = op_mod.MASTER_TRIP_TAGS
GT_FAULT_CAUSE_TAGS = op_mod.GT_FAULT_CAUSE_TAGS
ST_FAULT_CAUSE_TAGS = op_mod.ST_FAULT_CAUSE_TAGS
find_preceding_stuck_start = op_mod.find_preceding_stuck_start
GT_START_TAG, ST_START_TAG = common.role_tag("GT_START"), common.role_tag("ST_START")
BREAKER_TAGS = {"GT": common.tags_with_role("BREAKER", "GT"), "ST": common.tags_with_role("BREAKER", "ST")}

def check_segment_alarm_crosscheck(seg: pd.Series, gt_alarms: pd.DataFrame, st_alarms: pd.DataFrame, master_df: pd.DataFrame | None = None) -> list[str]:
    """기동/정지/트립 진단을 뒷받침하는 알람이 실제로 있는지 교차검증합니다.
    - 기동: GT/ST 기동 기준 신호(속성 GT_START / ST_START) ALARMED 존재 여부
    - 정상 정지: GT/ST 차단기 계열 신호(속성 BREAKER) NORMAL 알람 존재 여부
    - 트립: 세부 원인 신호(속성 TRIP_CAUSE) ALARMED 여부를 우선 확인(확정적 근거), 없으면 마스터 보호 트립 신호
      (속성 MASTER_TRIP — 정상정지와 공용 신호라 근거로 약함), 그마저 없으면 알람 자체가 없는 것 — 각각 다른 신뢰도로
      보고. 직전에 STUCK 구간이 있으면 검색 창을 그 시작 시각까지 넓힘."""
    report_class, start_time = seg["Report_Class"], seg["Start_Time"]
    warnings = []

    def has_tag(alarms, tags, state, w_start, w_end):
        if alarms.empty:
            return False
        tags = {tags} if isinstance(tags, str) else set(tags)
        win = alarms[(alarms["Timestamp"] >= w_start) & (alarms["Timestamp"] <= w_end)]
        win = win[win["Tag"].astype(str).str.strip().isin(tags)]
        if state:
            win = win[win["State"].astype(str).str.upper() == state]
        return not win.empty

    if report_class == "starting":
        w_start, w_end = start_time - pd.Timedelta(hours=2), start_time + pd.Timedelta(minutes=30)
        if not has_tag(gt_alarms, GT_START_TAG, "ALARMED", w_start, w_end):
            warnings.append(f"기동(GT)으로 진단됐지만 <code>{GT_START_TAG}</code>(ALARMED) 알람을 {w_start.strftime('%m/%d %H:%M')}~{w_end.strftime('%H:%M')} 사이에서 찾지 못함 — 기동 기준시점 신뢰도 낮음")
        # ST는 GT보다 늦게(증기 확보 후) 기동 구간 중반~후반에 계통 병입되는 경우가 많아, GT 기동 신호 기준의
        # 좁은 창(+30분)으로는 놓치기 쉬움 — 기동 구간 종료 시점까지 넓혀서 확인.
        st_w_end = max(w_end, seg["End_Time"] + pd.Timedelta(minutes=15))
        if not has_tag(st_alarms, ST_START_TAG, "ALARMED", w_start, st_w_end):
            warnings.append(f"기동(ST)으로 진단됐지만 <code>{ST_START_TAG}</code>(ALARMED) 알람을 {w_start.strftime('%m/%d %H:%M')}~{st_w_end.strftime('%H:%M')} 사이에서 찾지 못함 — 기동 기준시점 신뢰도 낮음")

    elif report_class == "shutdown":
        w_start, w_end = start_time - pd.Timedelta(minutes=5), start_time + pd.Timedelta(minutes=15)
        if not has_tag(gt_alarms, BREAKER_TAGS["GT"], "NORMAL", w_start, w_end):
            warnings.append(f"정지(GT)로 진단됐지만 차단기 개방 확인 알람(차단기 계열, NORMAL)을 {w_start.strftime('%m/%d %H:%M')}~{w_end.strftime('%H:%M')} 사이에서 찾지 못함")
        if not has_tag(st_alarms, BREAKER_TAGS["ST"], "NORMAL", w_start, w_end):
            warnings.append(f"정지(ST)로 진단됐지만 차단기 개방 확인 알람(차단기 계열, NORMAL)을 {w_start.strftime('%m/%d %H:%M')}~{w_end.strftime('%H:%M')} 사이에서 찾지 못함")

    elif report_class == "trip_shutdown":
        # 운전데이터가 정지 인식 직전까지 오래 고착돼 있었다면, 실제 이상 발생 시각은 그보다 훨씬 이전일 수 있음
        # (데이터상 정지 인식보다 알람상 실제 트립이 몇 시간 앞선 사례가 있었음) — 검색창을 넓힘.
        search_from = start_time - pd.Timedelta(minutes=5)
        if master_df is not None:
            stuck_from = find_preceding_stuck_start(master_df, start_time)
            if stuck_from < search_from:
                search_from = stuck_from
        w_start = search_from
        w_end = min(seg["End_Time"], start_time + TRIP_WINDOW_CAP) + pd.Timedelta(minutes=5)
        widened = w_start < start_time - pd.Timedelta(minutes=5)

        cause_hits, master_hits, weak_hits = [], [], []
        for alarms, label, cause_tags in [(gt_alarms, "GT", GT_FAULT_CAUSE_TAGS), (st_alarms, "ST", ST_FAULT_CAUSE_TAGS)]:
            if alarms.empty:
                continue
            win = alarms[(alarms["Timestamp"] >= w_start) & (alarms["Timestamp"] <= w_end) & (alarms["State"].astype(str).str.upper() == "ALARMED")]
            for cause_tag, desc in cause_tags.items():
                hits = win[win["Tag"].astype(str).str.strip() == cause_tag]
                if not hits.empty:
                    first_t = hits.sort_values("Timestamp").iloc[0]["Timestamp"]
                    cause_hits.append(f"{label} <code>{hits.iloc[0]['Tag']}</code>({desc}, {first_t.strftime('%m/%d %H:%M:%S')})")
            master = win[win["Tag"].astype(str).str.strip().isin(MASTER_TRIP_TAGS[label])]
            if not master.empty:
                first_t = master.sort_values("Timestamp").iloc[0]["Timestamp"]
                master_hits.append(f"{label} {len(master)}건(첫 발생 {first_t.strftime('%m/%d %H:%M:%S')})")
                continue
            trip_pairs = common.trip_description_pairs()
            weak = win[[(str(t).strip(), str(d)) in trip_pairs for t, d in zip(win["Tag"], win["Description"].fillna(""))]]
            if not weak.empty:
                weak_hits.append(f"{label} {len(weak)}건")

        time_note = f" (운전데이터가 {w_start.strftime('%m/%d %H:%M')}부터 정지 인식 시각({start_time.strftime('%H:%M')})까지 고착돼 있어 검색창을 넓힘)" if widened else ""
        if cause_hits:
            warnings.append(f"트립(정지 인식 {start_time.strftime('%m/%d %H:%M')})의 구체적 원인 태그 확인됨: {', '.join(cause_hits)} — 실제 이상 발생 시각은 정지 인식 시각보다 이를 수 있음{time_note}")
        elif master_hits:
            warnings.append(f"트립(정지 인식 {start_time.strftime('%m/%d %H:%M')}) 관련 마스터 보호 트립 신호 확인됨: {', '.join(master_hits)}. 단 이 신호는 정상 정지 절차에서도 함께 뜨는 공용 신호라 이것만으로 '이상 트립'인지 '정상 정지'인지는 판정 불가 — 세부 원인 태그는 미확인{time_note}")
        elif weak_hits:
            warnings.append(f"트립(정지 인식 {start_time.strftime('%m/%d %H:%M')})으로 진단됐지만 마스터 보호 트립 신호는 없고 설명에 트립이 언급된 알람만 있음({', '.join(weak_hits)}) — 근거가 약해 실제 트립 여부 판정 불가{time_note}")
        else:
            warnings.append(f"트립(정지 인식 {start_time.strftime('%m/%d %H:%M')})으로 진단됐지만 이 구간에 정지/트립 관련 알람이 전혀 없음 — 데이터 이상(계측/통신) 가능성 있음{time_note}")

    return warnings

# ==========================================
# 5. 마일스톤/챠트 생성 (2_analyze_startup.py 함수 재사용)
# ==========================================
def generate_cycle_milestones_and_charts(base_name: str, master_df: pd.DataFrame, cyc_timeline: pd.DataFrame, cycle_id: int, output_dir: Path):
    version_str = f"v{startup_mod.get_next_analysis_version(output_dir, base_name)}"
    html_sections = []

    for _, seg in cyc_timeline.iterrows():
        report_class, seg_id, event = seg["Report_Class"], seg["Segment_ID"], seg["Event"]
        if pd.isna(report_class):
            continue
        start_time = seg["Start_Time"]
        # 트립 정지는 'stop' 세그먼트 자체가 며칠씩 이어질 수 있어 창을 제한함
        end_time = min(seg["End_Time"], start_time + TRIP_WINDOW_CAP) if report_class == "trip_shutdown" else seg["End_Time"]
        state_ko = "기동" if report_class == "starting" else "정지"
        time_label = f"{start_time.strftime('%m/%d %H:%M')} ~ {end_time.strftime('%m/%d %H:%M')} {state_ko} 구간"
        print(f"   -> [Segment {seg_id}] {time_label} 생성 중...")

        chart_df = master_df[(master_df["Timestamp"] >= start_time - pd.Timedelta(minutes=30)) & (master_df["Timestamp"] <= end_time + pd.Timedelta(minutes=60))]
        seg_group = master_df[(master_df["Timestamp"] >= start_time) & (master_df["Timestamp"] <= end_time)]

        html_sections.append("<div class='segment-block'>")
        html_sections.append(f"<div class='time-label'>⏱️ {time_label} (Segment {seg_id})</div>")
        if report_class == "trip_shutdown":
            html_sections.append(f"<p style='color:#e74c3c; font-weight:bold;'>⚠️ 정상 정지 절차 없이 트립으로 종료됨 (event: {event}). 아래 마일스톤은 정상 정지 골든 스탠다드 대비 참고용입니다.</p>")

        state_en = "Startup" if report_class == "starting" else "Shutdown"
        if report_class == "starting":
            df_gt_ms = startup_mod.extract_milestones(seg_group, GT_UP_SPECS, GT_TAGS)
            df_st_ms = startup_mod.extract_milestones(seg_group, ST_UP_SPECS, ST_TAGS)
            html_sections.append(f"<h3>🔥 가스터빈(GT) 기동 마일스톤</h3>\n{df_gt_ms.to_html(border=0, escape=False)}")
            html_sections.append(f"<h3>💨 증기터빈(ST) 기동 마일스톤</h3>\n{df_st_ms.to_html(border=0, escape=False)}")
        else:
            df_gt_ms = startup_mod.extract_milestones(seg_group, GT_DOWN_SPECS, GT_TAGS)
            df_st_ms = startup_mod.extract_milestones(seg_group, ST_DOWN_SPECS, ST_TAGS)
            html_sections.append(f"""
            <div class='shutdown-container'>
                <div class='shutdown-table-wrapper'><h3>🔥 가스터빈(GT) 정지 마일스톤</h3>{df_gt_ms.to_html(border=0, escape=False)}</div>
                <div class='shutdown-table-wrapper'><h3>💨 증기터빈(ST) 정지 마일스톤</h3>{df_st_ms.to_html(border=0, escape=False)}</div>
            </div>
            """)

        gt_chart_path = output_dir / f"{base_name}_seg{seg_id}_GT_{state_en}_Chart_{version_str}.html"
        st_chart_path = output_dir / f"{base_name}_seg{seg_id}_ST_{state_en}_Chart_{version_str}.html"
        startup_mod.create_and_save_chart(chart_df, GT_TAGS, f"{base_name} Segment {seg_id} - GT {state_en} Profile [{version_str}]", gt_chart_path)
        startup_mod.create_and_save_chart(chart_df, ST_TAGS, f"{base_name} Segment {seg_id} - ST {state_en} Profile [{version_str}]", st_chart_path)

        html_sections.append("</div>")

    # 정상운전 구간 출력대별 통계 (챠트 없이 표만, 출력 % 구간별)
    normal_rows = master_df[(master_df["Cycle_ID"] == cycle_id) & (master_df["cc_state"] == "normal")]
    if not normal_rows.empty:
        gt_band = summarize_by_output_band(normal_rows, COL_GT_OUTPUT, GT_TAGS, common.output_band_size("GT"))
        st_band = summarize_by_output_band(normal_rows, COL_ST_OUTPUT, ST_TAGS, common.output_band_size("ST"))
        html_sections.append("<div class='segment-block'>")
        html_sections.append("<div class='time-label'>⚡ 정상운전 구간 출력대별 통계 (출력 % 구간별)</div>")
        if not gt_band.empty:
            html_sections.append(f"<h3>🔥 가스터빈(GT) 출력대별 통계</h3>\n{gt_band.to_html(border=0, escape=False, index=False)}")
        if not st_band.empty:
            html_sections.append(f"<h3>💨 증기터빈(ST) 출력대별 통계</h3>\n{st_band.to_html(border=0, escape=False, index=False)}")
        html_sections.append("</div>")

    milestone_path = output_dir / f"{base_name}_All_Milestones_{version_str}.html"
    startup_mod.save_combined_html_report(html_sections, f"{base_name} - 통합 운전 마일스톤 리포트 [{version_str}]", milestone_path)
    return milestone_path, version_str

PROGRESS_SUFFIX = "_진행중"

def cleanup_progress_artifacts(cycle_id: int, project_root: Path) -> None:
    """해당 사이클의 '진행중' 산출물(리포트/챠트/마일스톤/알람목록/오버뷰)을 전부 삭제합니다.
    매일 진행중 리포트를 재생성하기 전, 그리고 사이클이 닫혀 확정보고서로 넘어갈 때 호출합니다."""
    pattern = f"Cycle{cycle_id:03d}{PROGRESS_SUFFIX}*"
    for d in [project_root / "output" / "reports", project_root / "output" / "analysis" / "operations", project_root / "output" / "overview"]:
        for f in d.glob(pattern):
            f.unlink()

# ==========================================
# 5-1. 운전 종합 브리핑 — (1) 사람이 쓴 요약 파일이 있으면 그것을, (2) 없으면 AI 요약(설정에서 켠 경우)을 넣는다
# ==========================================
BRIEFING_DIR = common.PROJECT_ROOT / "data" / "briefings"
AI_KEY_MISSING_TEXT = "AI 요약이 켜져 있지만 API 키가 없어"
AI_ERROR_TEXT = "AI 요약 생성 중 오류 발생"


def load_manual_briefing(cycle_id: int) -> str | None:
    """data/briefings/Cycle{번호}.md 가 있으면 HTML로 바꿔 돌려준다(사람이 직접 쓴 요약)."""
    path = BRIEFING_DIR / f"Cycle{cycle_id:03d}.md"
    if not path.exists():
        return None
    body = markdown.markdown(path.read_text(encoding="utf-8"))
    return ("<div style='display:inline-block; padding:3px 10px; border-radius:12px; font-size:13px; font-weight:bold; "
            "background:#fdebd0; color:#af601a; margin-bottom:10px;'>✍️ 예시 — 사람이 직접 작성한 요약</div>"
            f"<div style='font-size: 15px; line-height: 1.8; color: #2c3e50;'>{body}</div>")


def generate_cycle_ai_summary(cycle_id: int, start_date_fmt: str, end_date_fmt: str, is_final: bool, gt_res: dict, st_res: dict,
                               chart_png_paths: list[Path], health_summary_lines: list[str] | None = None,
                               trip_notices: list[str] | None = None, data_quality_notices: list[str] | None = None) -> str:
    if not common.ai_enabled():
        return ("<p style='color: #7f8c8d;'>ℹ️ AI 요약 기능이 꺼져 있습니다(config/settings.yaml → ai.enabled). "
                f"담당자가 직접 쓴 요약을 <code>data/briefings/Cycle{cycle_id:03d}.md</code>로 넣으면 이 칸에 표시됩니다.</p>")
    ai_key = os.getenv("GEMINI_API_KEY", "")
    if not ai_key:
        return f"<p style='color: #e74c3c; font-weight: bold;'>⚠️ {AI_KEY_MISSING_TEXT} 요약을 만들지 못했습니다(.env 확인).</p>"
    from google import genai          # AI를 켠 경우에만 필요한 패키지
    from google.genai import types

    gt_stats = gt_res.get('stats', {})
    st_stats = st_res.get('stats', {})
    gt_vital = gt_res.get('vital_few', pd.DataFrame())
    st_vital = st_res.get('vital_few', pd.DataFrame())

    gt_vital_info = gt_vital[['Tag', 'Description']].to_dict('records') if not gt_vital.empty else "특이사항 없음"
    st_vital_info = st_vital[['Tag', 'Description']].to_dict('records') if not st_vital.empty else "특이사항 없음"

    period_desc = start_date_fmt if start_date_fmt == end_date_fmt else f"{start_date_fmt} ~ {end_date_fmt}"
    progress_note = "" if is_final else f" 아직 정지 전 진행중인 사이클이며, {end_date_fmt} 기준까지의 데이터입니다."

    health_text = "\n      ".join(health_summary_lines) if health_summary_lines else "해당 구간 없음"
    trip_text = "\n      ".join(trip_notices) if trip_notices else "없음"
    dq_text = "\n      ".join(data_quality_notices) if data_quality_notices else "없음"

    prompt = f"""
    당신은 30년 경력의 복합화력발전소 수석 운영 엔지니어입니다.
    {cycle_id}회차 기동정지사이클({period_desc})의 운전 데이터와 첨부된 기동/정지 트렌드 차트를 분석하여 현장 소장님께 보고할 'AI 운전 종합 브리핑'을 작성해 주십시오.

    [정량적 진단 데이터]
    - 가스터빈(GT) 관리대상 알람이벤트: 총 {gt_stats.get('Total_Alarms', 0)}건 중 요주의(Vital Few) 중대 알람 {len(gt_vital)}건
      (GT 요주의 내역: {gt_vital_info})
    - 증기터빈(ST) 관리대상 알람이벤트: 총 {st_stats.get('Total_Alarms', 0)}건 중 요주의(Vital Few) 중대 알람 {len(st_vital)}건
      (ST 요주의 내역: {st_vital_info})

    [구간별 건전성 진단 결과 — 골든 스탠다드(정상 기동/정지 절차) 대비 타이밍/정상동작 점수]
      {health_text}

    [트립(비정상 정지) 여부]
      {trip_text}

    [데이터 품질 경고 — 운전데이터 고착값 또는 알람이벤트 교차검증 불일치]
      {dq_text}

    [작성 가이드]
    1. 운전 개요: "{cycle_id}회차({period_desc}) 기동정지사이클 운전 종합 요약입니다."로 시작하십시오.{progress_note} 첨부된 차트의 시간축을 참조하여 대략적인 기동/정지 흐름을 언급하십시오.
    2. 알람 발생 현황: 상기 제공된 요주의 알람 내역을 바탕으로 제어 계통의 안정성을 평가하고, 주요 위험 요소를 브리핑하십시오.
    3. 건전성 진단: [구간별 건전성 진단 결과]의 점수와 누락 기기 건수를 반드시 반영하여 서술하십시오. 단, 트립 구간은 정상 정지 절차 자체가 없어 골든 스탠다드 대비 점수가 낮게(0점 등) 나오는 게 당연하므로, 트립 구간의 낮은 점수를 "정상 정지 대비 이상"으로 서술하지 말고 트립 사실 자체만 언급하십시오.
    4. 운전 챠트 시각 분석: 첨부된 트렌드 차트(PNG, 값은 0~100% 표준화)에서 속도 승속 곡선의 안정성, 출력 변동의 선형성, 헌팅(Hunting) 등 시각적 특이점이 있다면 전문가의 시선으로 짚어주십시오. **단, [데이터 품질 경고]에 해당 구간이 언급되어 있다면, 차트에 보이는 급격한 변화나 평탄한 구간을 실제 설비 이상(트립/고장)으로 단정하지 마십시오 — 센서/통신 고착 등 데이터 신뢰도 문제일 가능성이 높으므로 "데이터 신뢰도 확인이 필요하다"는 취지로만 언급하고, 연료계통·제어시스템 등 구체적인 설비 원인을 추정하여 서술하지 마십시오.**

    문체는 정중하고 간결한 엔지니어링 보고서 톤(~하였습니다, ~판단됩니다)을 유지하십시오.
    """

    client = genai.Client(**{"api_key": ai_key})
    contents = [prompt]
    for png_path in chart_png_paths:
        if png_path.exists():
            with open(png_path, "rb") as f:
                contents.append(types.Part.from_bytes(data=f.read(), mime_type="image/png"))

    try:
        response = client.models.generate_content(
            model=common.settings().get("ai", {}).get("model", "gemini-2.5-pro"),
            contents=contents,
            config=types.GenerateContentConfig(temperature=0.2)
        )
        html_result = markdown.markdown(response.text)
        return f"<div style='font-size: 15px; line-height: 1.8; color: #2c3e50;'>{html_result}</div>"
    except Exception as e:
        return f"<p style='color: #e74c3c;'>⚠️ {AI_ERROR_TEXT}: {e}</p>"

# ==========================================
# 6. 확정보고서/진행중 리포트 HTML 조립
# ==========================================
def generate_cycle_report(cycle_row: pd.Series, project_root: Path, is_final: bool, output_root: Path | None = None) -> Path | None:
    """output_root를 지정하면 산출물(리포트/챠트/오버뷰)만 그 경로 아래에 쓰고,
    원본 데이터(data/, output/analysis/alarms 설정파일)는 project_root에서 그대로 읽습니다.
    (테스트용 별도 폴더 재생성 등에 사용 — 지정 안 하면 project_root와 동일하게 기존과 동일 동작)"""
    if output_root is None:
        output_root = project_root
    cycle_id = int(cycle_row["Cycle_ID"])
    base_name = f"Cycle{cycle_id:03d}" if is_final else f"Cycle{cycle_id:03d}{PROGRESS_SUFFIX}"

    op_dir = project_root / "data" / "processed" / "operations"
    alarms_dir = project_root / "data" / "processed" / "alarms"
    config_dir = project_root / "output" / "analysis" / "alarms"
    common.ensure_seed_files()
    chart_dir = output_root / "output" / "analysis" / "operations"
    report_dir = output_root / "output" / "reports"
    overview_dir = output_root / "output" / "overview"
    chart_dir.mkdir(parents=True, exist_ok=True)
    report_dir.mkdir(parents=True, exist_ok=True)
    overview_dir.mkdir(parents=True, exist_ok=True)

    master_df, gt_alarms, st_alarms = load_cycle_data(cycle_row, op_dir, alarms_dir)
    if master_df.empty:
        print(f"   ⚠️ Cycle {cycle_id}: 병합할 master 데이터가 없어 스킵합니다.")
        return None

    cyc_timeline = get_cycle_segments(master_df, cycle_id)
    full_timeline = build_full_timeline(master_df)
    milestone_path, _ = generate_cycle_milestones_and_charts(base_name, master_df, cyc_timeline, cycle_id, chart_dir)

    # plot_overview_timeseries는 "output/overview"를 CWD 기준 상대경로로 고정 사용하므로,
    # output_root가 project_root와 다르면 호출 동안만 작업 디렉토리를 옮겼다가 되돌림
    prev_cwd = Path.cwd()
    try:
        if output_root != project_root:
            os.chdir(output_root)
        overview_path = op_mod.plot_overview_timeseries(master_df, base_name)
    finally:
        os.chdir(prev_cwd)
    overview_link = f"../overview/{overview_path.name}"

    tag_info = abnormal_mod.load_tag_info()

    gt_classification = abnormal_mod.load_event_classification(config_dir / "GT_Event_Classification.csv")
    gt_noise_tags = abnormal_mod.get_suppressed_tags(gt_classification)  # 목표4 알람목록 제외집합
    gt_abnormal_res = abnormal_mod.execute_7step_statistical_funnel(gt_alarms, gt_classification, tag_info, full_timeline) if not gt_alarms.empty else {}
    gt_vital_df = gt_abnormal_res.get("vital_few", pd.DataFrame())
    gt_highlight_tags = set(gt_vital_df["Tag"].astype(str).str.strip().str.upper()) if not gt_vital_df.empty else set()

    st_classification = abnormal_mod.load_event_classification(config_dir / "ST_Event_Classification.csv")
    st_noise_tags = abnormal_mod.get_suppressed_tags(st_classification)
    st_abnormal_res = abnormal_mod.execute_7step_statistical_funnel(st_alarms, st_classification, tag_info, full_timeline) if not st_alarms.empty else {}
    st_vital_df = st_abnormal_res.get("vital_few", pd.DataFrame())
    st_highlight_tags = set(st_vital_df["Tag"].astype(str).str.strip().str.upper()) if not st_vital_df.empty else set()

    gt_timing = health_mod.load_config(config_dir / "GT_Timing_Checkpoints.csv")
    gt_seq = health_mod.load_config(config_dir / "GT_Golden_Standard_Sequence_final.csv")
    st_timing = health_mod.load_config(config_dir / "ST_Timing_Checkpoints.csv")
    st_seq = health_mod.load_config(config_dir / "ST_Golden_Standard_Sequence_final.csv")

    gt_health_blocks, st_health_blocks = [], []
    trip_notices = []
    data_quality_notices = []
    if str(cycle_row.get("Force_Closed", "")).strip().lower() == "true":
        fc_note_raw = cycle_row.get("Force_Closed_Note", "")
        fc_note = "" if pd.isna(fc_note_raw) else str(fc_note_raw).strip()
        data_quality_notices.append(
            f"⚠️ 이 사이클은 후속 운전/알람데이터 공백으로 정상 정지 절차 확인 없이 수동 종료 처리되었습니다"
            f"{f'({fc_note})' if fc_note else ''} — 마지막으로 확인 가능한 데이터까지만 반영되어 있습니다.")
    health_summary_lines = []  # AI 브리핑용 정량 진단 결과 요약(타이밍/순서 점수 + 누락기기) — 차트만으론 알 수 없는 정보
    target_segments = cyc_timeline[cyc_timeline["Report_Class"].notna()]

    for _, seg in target_segments.iterrows():
        seg_id, report_class, event = seg["Segment_ID"], seg["Report_Class"], seg["Event"]
        is_trip = report_class == "trip_shutdown"
        seg_end = min(seg["End_Time"], seg["Start_Time"] + TRIP_WINDOW_CAP) if is_trip else seg["End_Time"]
        start_t, end_t = seg["Start_Time"] - SEGMENT_PAD, seg_end + SEGMENT_PAD
        state_ko = "기동" if report_class == "starting" else "정지"
        state_en = "Startup" if report_class == "starting" else "Shutdown"
        state = "starting" if report_class == "starting" else "shutdown"  # 골든 스탠다드/체크포인트 조회용 키
        time_str = f"{seg['Start_Time'].strftime('%m/%d %H:%M')} ~ {seg_end.strftime('%m/%d %H:%M')}"
        if is_trip:
            trip_notices.append(f"⚠️ <strong>{seg['Start_Time'].strftime('%m/%d %H:%M')}</strong> 트립 발생 (event: {event}) — 정상 정지 절차 없이 종료됨. 아래 {state_ko} 항목은 정상 정지 골든 스탠다드 대비 참고용입니다.")

        # 데이터 품질 검증: 고착값 + 알람 교차검증 (세그먼트 본연 구간 기준, 패딩 제외)
        seg_group = master_df[(master_df["Timestamp"] >= seg["Start_Time"]) & (master_df["Timestamp"] <= seg_end)]
        for w in check_segment_stuck_data(seg_group):
            data_quality_notices.append(f"[{state_ko} {time_str}] {w}")
        for w in check_segment_alarm_crosscheck(seg, gt_alarms, st_alarms, master_df):
            data_quality_notices.append(f"[{state_ko} {time_str}] {w}")

        def get_chart_link(turbine_type):
            pattern = f"{base_name}_seg{seg_id}_{turbine_type}_{state_en}_Chart_v*.html"
            matched = chart_dir.glob(pattern)
            # 파일명 문자열 정렬은 v10이 v2보다 앞에 오는 오류가 있어(버전이 2자리 이상일 때) 버전 숫자로 정렬
            matched = sorted(matched, key=lambda p: int(re.search(r"_v(\d+)\.html$", p.name).group(1)))
            return f"../analysis/operations/{matched[-1].name}" if matched else "#"

        if not gt_alarms.empty:
            seg_gt_alrm = gt_alarms[(gt_alarms["Timestamp"] >= start_t) & (gt_alarms["Timestamp"] <= end_t)]
            alarm_link_gt = generate_filtered_alarm_list_html(seg_gt_alrm, gt_noise_tags, gt_highlight_tags, f"가스터빈(GT) {state_ko} 구간 ({time_str})", report_dir / f"{base_name}_seg{seg_id}_GT_Timeline_Alarms.html")
            res_time_gt = health_mod.evaluate_timing(seg_gt_alrm, state, gt_timing.get(state, []))
            res_seq_gt = health_mod.evaluate_sequence(seg_gt_alrm, state, gt_seq.get(state, []))
            gt_health_blocks.append(generate_health_block_html(state_ko, time_str, res_time_gt, res_seq_gt, get_chart_link("GT"), f"GT {state_ko}챠트", alarm_link_gt))
            health_summary_lines.append(_health_summary_line("GT", state_ko, time_str, res_time_gt, res_seq_gt))

        if not st_alarms.empty:
            seg_st_alrm = st_alarms[(st_alarms["Timestamp"] >= start_t) & (st_alarms["Timestamp"] <= end_t)]
            alarm_link_st = generate_filtered_alarm_list_html(seg_st_alrm, st_noise_tags, st_highlight_tags, f"스팀터빈(ST) {state_ko} 구간 ({time_str})", report_dir / f"{base_name}_seg{seg_id}_ST_Timeline_Alarms.html")
            res_time_st = health_mod.evaluate_timing(seg_st_alrm, state, st_timing.get(state, []))
            res_seq_st = health_mod.evaluate_sequence(seg_st_alrm, state, st_seq.get(state, []))
            st_health_blocks.append(generate_health_block_html(state_ko, time_str, res_time_st, res_seq_st, get_chart_link("ST"), f"ST {state_ko}챠트", alarm_link_st))
            health_summary_lines.append(_health_summary_line("ST", state_ko, time_str, res_time_st, res_seq_st))

    gt_health_content = f"<div style='display: flex; flex-wrap: wrap; gap: 20px;'>{''.join(gt_health_blocks)}</div>" if gt_health_blocks else "<p>진단된 구간이 없습니다.</p>"
    st_health_content = f"<div style='display: flex; flex-wrap: wrap; gap: 20px;'>{''.join(st_health_blocks)}</div>" if st_health_blocks else "<p>진단된 구간이 없습니다.</p>"

    status_badge = "✅ 확정" if is_final else "🔶 진행중"
    doc_type = "확정보고서" if is_final else "진행중 리포트"
    title = f"{REPORT_TITLE_PREFIX} {cycle_id}회차 기동정지사이클 {doc_type}".strip()
    milestone_link = f"../analysis/operations/{milestone_path.name}"

    start_date_fmt = pd.to_datetime(str(cycle_row["Start_Date"]), format="%y%m%d").strftime("%Y-%m-%d")
    end_date_fmt = pd.to_datetime(str(cycle_row["End_Date"]), format="%y%m%d").strftime("%Y-%m-%d")

    overview_png = overview_path.with_suffix(".png")
    detail_pngs = latest_chart_versions(list(chart_dir.glob(f"{base_name}_seg*_Chart_v*.png")))
    all_chart_pngs = ([overview_png] if overview_png.exists() else []) + detail_pngs
    manual_briefing = load_manual_briefing(cycle_id) if is_final else None
    if manual_briefing:
        ai_summary_html, briefing_title = manual_briefing, "📝 운전 종합 브리핑"
    else:
        if common.ai_enabled():
            print(f"   ⏳ AI에게 총 {len(all_chart_pngs)}장의 차트 이미지를 전송합니다...")
        ai_summary_html = generate_cycle_ai_summary(cycle_id, start_date_fmt, end_date_fmt, is_final, gt_abnormal_res, st_abnormal_res, all_chart_pngs,
                                                     health_summary_lines, trip_notices, data_quality_notices)
        briefing_title = "🤖 AI 운전 종합 브리핑"

    # 데이터 수집 시작 시점에 이미 가동 중이었던 상태라 이 사이클엔 기동 기록이 전혀 없는 예외 케이스
    # (첫 사이클이 이미 정상운전 중에 시작해 정지만 기록된 경우). 이런 사이클은 [정지]만 담긴 채로
    # 별도 회차로 두고 안내 문구만 추가한다.
    boundary_notice_html = ""
    if is_final and not target_segments.empty and not (target_segments["Report_Class"] == "starting").any():
        boundary_notice_html = """
        <div style="background: #eaf2f8; border-left: 4px solid #5dade2; padding: 12px 20px; border-radius: 6px; margin-bottom: 20px; color: #21618c; font-size: 14px;">
            ℹ️ 이 사이클은 데이터 수집 시작 시점에 이미 가동 중이었던 상태의 정지 과정만 포함합니다(직전 기동 기록 없음 — 데이터 수집 이전에 기동한 것으로 추정). 완전한 기동~정지 사이클이 아닌 예외 케이스입니다.
        </div>
        """

    trip_banner_html = ""
    if trip_notices:
        items = "".join(f"<li>{n}</li>" for n in trip_notices)
        trip_banner_html = f"""
        <div style="background: #fdecea; border-left: 4px solid #e74c3c; padding: 15px 20px; border-radius: 6px; margin-bottom: 20px;">
            <ul style="margin: 0; padding-left: 20px; color: #c0392b; font-size: 14px; line-height: 1.8;">{items}</ul>
        </div>
        """

    data_quality_banner_html = ""
    if data_quality_notices:
        items = "".join(f"<li>{n}</li>" for n in data_quality_notices)
        data_quality_banner_html = f"""
        <div style="background: #fff3cd; border: 2px solid #e67e22; padding: 15px 20px; border-radius: 6px; margin-bottom: 20px;">
            <div style="font-weight: bold; color: #a04000; margin-bottom: 8px;">⚠️ 데이터 오류 가능성 — 아래 기동/정지/트립 진단이 알람 또는 센서 데이터로 충분히 뒷받침되지 않습니다. 실제 설비 상태가 아니라 계측/통신 이상일 수 있으니 원본 알람·차트를 함께 확인하십시오.</div>
            <ul style="margin: 0; padding-left: 20px; color: #a04000; font-size: 14px; line-height: 1.8;">{items}</ul>
        </div>
        """

    html_content = f"""
    <!DOCTYPE html>
    <html>
    <head>
        <meta charset="utf-8">
        <title>{title}</title>
        <style>
            body {{ font-family: 'Malgun Gothic', sans-serif; background-color: #f4f7f6; color: #333; line-height: 1.6; padding: 20px; }}
            .container {{ max-width: 1100px; margin: auto; background: #fff; padding: 40px; border-radius: 8px; box-shadow: 0 4px 15px rgba(0,0,0,0.05); }}
            h1 {{ color: #2c3e50; border-bottom: 3px solid #3498db; padding-bottom: 15px; text-align: center; font-size: 26px; }}
            h2 {{ color: #2980b9; margin-top: 40px; margin-bottom: 20px; border-left: 5px solid #2980b9; padding-left: 15px; font-size: 22px; }}
            .summary-box {{ background: #e8f4f8; padding: 20px; border-radius: 8px; margin-bottom: 30px; font-size: 16px; border-left: 4px solid #3498db; }}
            .btn {{ display: inline-block; padding: 12px 20px; background-color: #3498db; color: white; text-decoration: none; border-radius: 5px; margin-right: 15px; font-weight: bold; transition: background 0.3s; white-space: nowrap; flex-shrink: 0; }}
            .btn:hover {{ background-color: #2980b9; box-shadow: 0 2px 5px rgba(0,0,0,0.2); }}
            .btn-disabled {{ background-color: #bdc3c7; cursor: not-allowed; }}
        </style>
    </head>
    <body>
        <div class="container">
            <h1>📊 {title}</h1>
            <div class="summary-box" style="padding: 15px; margin-bottom: 20px;">
                <span style="display:inline-block; padding:3px 10px; border-radius:12px; font-size:13px; font-weight:bold; background:{'#d4efdf' if is_final else '#fdebd0'}; color:{'#1e8449' if is_final else '#af601a'};">{status_badge}</span>
                &nbsp;<strong>사이클 번호:</strong> {cycle_id}회차 (기산일: {CYCLE_NUMBERING_BASE_DATE}) &nbsp;|&nbsp;
                <strong>기간:</strong> {cycle_row['Start_Time']} ~ {cycle_row['End_Time']}
            </div>

            {boundary_notice_html}
            {data_quality_banner_html}
            {trip_banner_html}

            <h2 style="margin-top: 20px;">{briefing_title}</h2>
            <div style="background: #fdfefe; border: 2px solid #3498db; padding: 25px; border-radius: 8px; margin-bottom: 30px; box-shadow: 0 4px 6px rgba(52, 152, 219, 0.1);">
                {ai_summary_html}
            </div>

            <div style="display: flex; justify-content: space-between; align-items: center; margin-top: 40px; margin-bottom: 20px;">
                <h2 style="margin: 0;">1. 기동/정지 건전성 평가 상세 (Health Check)</h2>
                <div>
                    <a href="{milestone_link}" class="btn" target="_blank" style="margin-right: 5px; padding: 8px 15px; font-size: 15px; background-color: #16a085;">🎯 통합 마일스톤 리포트</a>
                    <a href="{overview_link}" class="btn" target="_blank" style="margin-right: 0; padding: 8px 15px; font-size: 15px;">📈 사이클 오버뷰 챠트</a>
                </div>
            </div>

            <h3 style="color: #2c3e50; border-bottom: 2px solid #bdc3c7; padding-bottom: 5px; margin-top: 0;">🔥 가스터빈 (GT) 건전성 진단</h3>
            <div style="background: #fff; border: 1px solid #dcdde1; padding: 20px; border-radius: 8px; margin-bottom: 30px; box-shadow: 0 2px 4px rgba(0,0,0,0.05);">
                {gt_health_content}
            </div>

            <h3 style="color: #2c3e50; border-bottom: 2px solid #bdc3c7; padding-bottom: 5px;">💨 증기터빈 (ST) 건전성 진단</h3>
            <div style="background: #fff; border: 1px solid #dcdde1; padding: 20px; border-radius: 8px; margin-bottom: 20px; box-shadow: 0 2px 4px rgba(0,0,0,0.05);">
                {st_health_content}
            </div>

            <h2>2. 지능형 알람 진단 상세 (Abnormal Check)</h2>
            {generate_stats_html("🔥 가스터빈 (GT) 진단 내역", gt_abnormal_res)}
            {generate_stats_html("💨 증기터빈 (ST) 진단 내역", st_abnormal_res)}
        </div>
    </body>
    </html>
    """

    if is_final:
        output_path = report_dir / f"Cycle{cycle_id:03d}_확정보고서.html"
        standalone_output_path = report_dir / f"Cycle{cycle_id:03d}_확정보고서_Standalone.html"
    else:
        output_path = report_dir / f"Cycle{cycle_id:03d}{PROGRESS_SUFFIX}.html"
        standalone_output_path = report_dir / f"Cycle{cycle_id:03d}{PROGRESS_SUFFIX}_Standalone.html"
    with open(output_path, "w", encoding="utf-8") as f:
        f.write(html_content)

    # 단독 실행형(Standalone): 링크된 알람 목록·차트 파일을 Base64로 내장한 사본. 순수 로컬 작업이라
    # 비용이 없고 빠르므로 진행중 리포트도 매번 만든다. 리포트 파일을 폴더 밖으로 옮겨도(상대링크가
    # 끊겨도) 알람/챠트를 계속 열어볼 수 있게 하기 위함.
    standalone_html = create_standalone_report(html_content, output_root)
    with open(standalone_output_path, "w", encoding="utf-8") as f:
        f.write(standalone_html)

    print(f"   ✅ Cycle {cycle_id} {doc_type} 생성 완료: {output_path.name}")
    return output_path

# ==========================================
# 7. 메인
# ==========================================
def main():
    project_root = Path(__file__).resolve().parent.parent
    op_dir = project_root / "data" / "processed" / "operations"
    alarms_dir = project_root / "data" / "processed" / "alarms"
    registry_path = project_root / "output" / "analysis" / "operations" / "Cycle_Registry.csv"

    print("🔍 사이클 레지스트리 갱신 중...")
    registry = update_registry(op_dir, registry_path)
    if registry.empty:
        print("📂 처리할 사이클 데이터가 없습니다 (Cycle_ID가 있는 timeline 파일 필요).")
        return

    closed_todo = registry[(registry["Status"] == "closed") & (registry["Report_Path"].fillna("") == "")]
    open_cycles = registry[registry["Status"] == "open"]
    print(f"📋 전체 사이클 {len(registry)}개 중 완료(closed) {int((registry['Status']=='closed').sum())}개(신규 확정보고서 대상 {len(closed_todo)}개), 진행중(open) {len(open_cycles)}개\n" + "=" * 50)

    held_cycles = []
    for _, cycle_row in closed_todo.iterrows():
        cycle_id = int(cycle_row["Cycle_ID"])
        missing = check_cycle_data_completeness(cycle_row, op_dir, alarms_dir)
        if missing:
            print(f"\n⏸️ Cycle {cycle_id} 확정보고서 보류 — 원본 데이터 누락: {', '.join(missing)}"
                  f"\n   (해당 날짜 데이터가 채워지면 다음 실행 때 자동으로 생성됩니다)")
            held_cycles.append(cycle_id)
            continue
        print(f"\n▶️ Cycle {cycle_id} ({cycle_row['Start_Date']} ~ {cycle_row['End_Date']}) 확정보고서 생성 중...")
        cleanup_progress_artifacts(cycle_id, project_root)  # 진행중이었다면 잔재 제거 후 확정으로 전환
        out_path = generate_cycle_report(cycle_row, project_root, is_final=True)
        if out_path is not None:
            registry.loc[registry["Cycle_ID"] == cycle_id, "Report_Path"] = str(out_path.relative_to(project_root))
            registry.loc[registry["Cycle_ID"] == cycle_id, "Progress_Path"] = ""

    for _, cycle_row in open_cycles.iterrows():
        cycle_id = int(cycle_row["Cycle_ID"])
        missing = check_cycle_data_completeness(cycle_row, op_dir, alarms_dir)
        if missing:
            print(f"\n⏸️ Cycle {cycle_id} 진행중 리포트 보류 — 원본 데이터 누락: {', '.join(missing)}")
            held_cycles.append(cycle_id)
            continue
        print(f"\n▶️ Cycle {cycle_id} ({cycle_row['Start_Date']} ~ 진행중) 진행중 리포트 갱신 중...")
        cleanup_progress_artifacts(cycle_id, project_root)  # 어제자 스냅샷 제거 후 최신으로 재생성
        out_path = generate_cycle_report(cycle_row, project_root, is_final=False)
        if out_path is not None:
            registry.loc[registry["Cycle_ID"] == cycle_id, "Progress_Path"] = str(out_path.relative_to(project_root))

    registry.to_csv(registry_path, index=False, encoding="utf-8-sig")
    tail = f" (보류 {len(held_cycles)}건: {', '.join(str(c) for c in held_cycles)})" if held_cycles else ""
    print("\n" + "=" * 50 + f"\n🎉 확정보고서/진행중 리포트 배치 생성 완료!{tail}")

if __name__ == "__main__":
    main()
