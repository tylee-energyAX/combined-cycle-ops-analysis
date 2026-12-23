from __future__ import annotations
from pathlib import Path
import sys
import re

import pandas as pd
import numpy as np
import plotly.graph_objects as go

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common

# =========================
# 1. HTML Report Generator
# =========================
def save_combined_html_report(tables_html_list: list[str], title: str, filepath: Path):
    combined_html = "\n".join(tables_html_list)
    
    html_content = f"""
    <!DOCTYPE html>
    <html>
    <head>
        <meta charset="utf-8">
        <title>{title}</title>
        <style>
            body {{ font-family: 'Segoe UI', Tahoma, Geneva, Verdana, sans-serif; background-color: #111111; color: #e0e0e0; padding: 20px; }}
            h1 {{ color: #ffffff; text-align: center; border-bottom: 1px solid #333; padding-bottom: 20px; margin-bottom: 30px; font-size: 24px; }}
            .segment-block {{ background-color: #1a1a1a; padding: 20px; border-radius: 8px; margin-bottom: 40px; border: 1px solid #333; }}
            .time-label {{ color: #4db8ff; font-size: 16px; font-weight: bold; margin-bottom: 15px; padding: 8px 12px; background-color: #223344; border-left: 4px solid #4db8ff; display: inline-block; border-radius: 4px; }}
            h3 {{ color: #ffaa00; margin-top: 20px; margin-bottom: 10px; font-size: 15px; }}
            table {{ border-collapse: collapse; width: 100%; table-layout: fixed; font-size: 12px; margin-bottom: 20px; word-break: keep-all; }}
            th, td {{ border: 1px solid #444; padding: 8px 4px; text-align: center; vertical-align: middle; line-height: 1.3; }}
            th {{ background-color: #222222; color: #4db8ff; font-weight: 600; font-size: 12px; }}
            tr:nth-child(even) {{ background-color: #222222; }}
            tr:hover {{ background-color: #2a2a2a; }}
            th:first-child, td:first-child {{ text-align: left; font-weight: bold; background-color: #1e1e1e; color: #b3b3b3; width: 140px; padding-left: 8px; }}
            .container {{ width: 100%; max-width: 100%; margin: auto; }}
            
            .shutdown-container {{ display: flex; gap: 20px; flex-wrap: wrap; margin-bottom: 20px; }}
            .shutdown-table-wrapper {{ flex: 1; min-width: 45%; }}
        </style>
    </head>
    <body>
        <h1>{title}</h1>
        <div class="container">
            {combined_html}
        </div>
    </body>
    </html>
    """
    with open(filepath, "w", encoding="utf-8") as f:
        f.write(html_content)

# =========================
# 2. Milestone Logic
# =========================
def extract_milestones(group: pd.DataFrame, specs: list, tags_dict: dict) -> pd.DataFrame:
    records = {}
    for ms_name, mode, col, target, condition in specs:
        col_data = {}
        row = None
        
        subset = group[condition(group)] if condition is not None else group
        
        if not subset.empty:
            if mode == "max":
                if col in subset.columns and not subset[col].isna().all():
                    idx = subset[col].idxmax()
                    row = subset.loc[idx]
            elif mode == "closest":
                if col in subset.columns and not subset[col].isna().all():
                    idx = (subset[col] - target).abs().idxmin()
                    row = subset.loc[idx]
                
        if row is not None:
            col_data["Timestamp<br>(시간)"] = row["Timestamp"].strftime("%Y-%m-%d<br>%H:%M:%S")
            for t_col, name in tags_dict.items():
                val = row.get(t_col, np.nan)
                col_data[name] = f"{val:.2f}" if pd.notnull(val) else "-"
        else:
            col_data["Timestamp<br>(시간)"] = "Not<br>Reached"
            for t_col, name in tags_dict.items():
                col_data[name] = "-"
                
        records[ms_name] = col_data
    
    df_ms = pd.DataFrame(records)
    desired_order = ["Timestamp<br>(시간)"] + list(tags_dict.values())
    df_ms = df_ms.reindex(desired_order)
    
    return df_ms

# =========================
# 3. Charting Helper 
# =========================
# 공개판의 아날로그 값은 모두 태그별 0~100%로 표준화되어 있으므로 차트 축 범위도 모두 0~100으로 통일한다.
VALUE_RANGE = (0.0, 100.0)
MAJOR_COLUMNS = {common.column(r) for r in ("gt_speed", "gt_output", "st_speed", "st_output")}

def add_normalized_trace(fig: go.Figure, df: pd.DataFrame, val_col: str, name: str):
    if val_col not in df.columns: return
    series = df[val_col]
    if series.isna().all(): return
    
    min_v, max_v = VALUE_RANGE
    
    scaled = pd.Series(0.0, index=series.index) if max_v == min_v else (series - min_v) / (max_v - min_v) * 100.0
    customdata = np.stack((series,), axis=-1)
    
    legend_name = name
    is_major = val_col in MAJOR_COLUMNS
    line_format = dict(width=4.0 if is_major else 1.5)
    
    hovertemplate = f"[{val_col}] 값: %{{customdata[0]:.2f}}%<extra></extra>"
    
    fig.add_trace(go.Scatter(
        x=df["Timestamp"], y=scaled, name=legend_name, customdata=customdata, hovertemplate=hovertemplate, mode="lines", line=line_format
    ))

def build_chart_figure(df: pd.DataFrame, tags: dict, title: str) -> go.Figure:
    """정규화된 다중 태그 챠트 Figure 생성 (파일 저장 없이). 대시보드 등 다른 화면에서
    st.plotly_chart()로 바로 띄울 때 create_and_save_chart()의 파일 I/O 없이 재사용."""
    fig = go.Figure()
    for col, display_name in tags.items():
        add_normalized_trace(fig, df, col, display_name)

    fig.update_layout(
        title=title, template="plotly_dark", autosize=True, hovermode="x unified",
        yaxis=dict(title="Relative Scale (%)", range=[-5, 105]),
        margin=dict(l=60, r=200, t=80, b=50), legend=dict(orientation="v", yanchor="top", y=1.0, xanchor="left", x=1.02)
    )
    return fig

def create_and_save_chart(df: pd.DataFrame, tags: dict, title: str, filepath: Path):
    fig = build_chart_figure(df, tags, title)
    fig.write_html(filepath, include_plotlyjs="cdn", full_html=True, default_width="100%", default_height="100vh")
    # 보고서·AI 요약용 PNG 이미지 동시 저장
    fig.write_image(filepath.with_suffix('.png'))

def get_next_analysis_version(output_dir: Path, base_name: str) -> int:
    existing_files = list(output_dir.glob(f"{base_name}_*_v*.*"))
    versions = [int(m.group(1)) for f in existing_files if (m := re.search(r"_v(\d+)\.(csv|html)$", f.name))]
    return max(versions) + 1 if versions else 1

# =========================
# 3-1. 챠트 태그 정의 (다른 모듈에서도 재사용 — dashboard.py, 5_generate_cycle_report.py)
# =========================
GT_TAGS = common.chart_tags("GT")
ST_TAGS = common.chart_tags("ST")

# 마일스톤(기동·정지 중 주요 시점) 정의 — config/thresholds.yaml에서 읽음(값은 % 기준)
GT_UP_SPECS = common.milestone_specs("GT", "startup")
ST_UP_SPECS = common.milestone_specs("ST", "startup")
GT_DOWN_SPECS = common.milestone_specs("GT", "shutdown")
ST_DOWN_SPECS = common.milestone_specs("ST", "shutdown")


# =========================
# 4. 단일 파일 분석 코어 로직 (함수화)
# =========================
def analyze_single_file(master_path: Path, output_dir: Path):
    base_name = master_path.name.replace("_master", "").replace(".csv", "")
    version_str = f"v{get_next_analysis_version(output_dir, base_name)}"

    df = pd.read_csv(master_path, parse_dates=["Timestamp"])

    gt_tags = GT_TAGS
    st_tags = ST_TAGS

    gt_up_specs, st_up_specs = GT_UP_SPECS, ST_UP_SPECS
    gt_down_specs, st_down_specs = GT_DOWN_SPECS, ST_DOWN_SPECS

    html_sections = []

    for seg_id, group in df.groupby("segment_id"):
        state = group["cc_state"].iloc[0]
        if state not in ["starting", "shutdown"]: continue

        start_time = group["Timestamp"].min()
        end_time = group["Timestamp"].max()
        time_label = f"{start_time.strftime('%m/%d %H:%M')} ~ {end_time.strftime('%H:%M')} {'기동' if state == 'starting' else '정지'} 구간"
        
        print(f"   -> [Segment {seg_id}] {time_label} 생성 중...")

        chart_start = start_time - pd.Timedelta(minutes=30)
        chart_end = end_time + pd.Timedelta(minutes=60)
        chart_df = df[(df["Timestamp"] >= chart_start) & (df["Timestamp"] <= chart_end)]

        html_sections.append(f"<div class='segment-block'>")
        html_sections.append(f"<div class='time-label'>⏱️ {time_label} (Segment {seg_id})</div>")

        if state == "starting":
            df_gt_ms = extract_milestones(group, gt_up_specs, gt_tags)
            df_st_ms = extract_milestones(group, st_up_specs, st_tags)
            
            html_sections.append(f"<h3>🔥 가스터빈 (GT) 기동 마일스톤</h3>\n{df_gt_ms.to_html(border=0, escape=False)}")
            html_sections.append(f"<h3>💨 증기터빈 (ST) 기동 마일스톤</h3>\n{df_st_ms.to_html(border=0, escape=False)}")
            
            create_and_save_chart(chart_df, gt_tags, f"Segment {seg_id} - GT Startup Profile [Run {version_str}]", output_dir / f"{base_name}_seg{seg_id}_GT_Startup_Chart_{version_str}.html")
            create_and_save_chart(chart_df, st_tags, f"Segment {seg_id} - ST Startup Profile [Run {version_str}]", output_dir / f"{base_name}_seg{seg_id}_ST_Startup_Chart_{version_str}.html")

        elif state == "shutdown":
            df_gt_ms = extract_milestones(group, gt_down_specs, gt_tags)
            df_st_ms = extract_milestones(group, st_down_specs, st_tags)
            
            shutdown_html = f"""
            <div class='shutdown-container'>
                <div class='shutdown-table-wrapper'>
                    <h3>🔥 가스터빈 (GT) 정지 마일스톤</h3>
                    {df_gt_ms.to_html(border=0, escape=False)}
                </div>
                <div class='shutdown-table-wrapper'>
                    <h3>💨 증기터빈 (ST) 정지 마일스톤</h3>
                    {df_st_ms.to_html(border=0, escape=False)}
                </div>
            </div>
            """
            html_sections.append(shutdown_html)

            create_and_save_chart(chart_df, gt_tags, f"Segment {seg_id} - GT Shutdown Profile [Run {version_str}]", output_dir / f"{base_name}_seg{seg_id}_GT_Shutdown_Chart_{version_str}.html")
            create_and_save_chart(chart_df, st_tags, f"Segment {seg_id} - ST Shutdown Profile [Run {version_str}]", output_dir / f"{base_name}_seg{seg_id}_ST_Shutdown_Chart_{version_str}.html")

        html_sections.append("</div>")

    report_filename = output_dir / f"{base_name}_All_Milestones_{version_str}.html"
    save_combined_html_report(html_sections, f"{base_name} - 통합 운전 마일스톤 리포트 [Run {version_str}]", report_filename)

# =========================
# 5. Main: 모드 분기 (자동 스캔 vs 수동 입력)
# =========================
def main():
    project_root = Path(__file__).resolve().parent.parent
    processed_dir = project_root / "data" / "processed" / "operations"
    output_dir = project_root / "output" / "analysis" / "operations"
    output_dir.mkdir(parents=True, exist_ok=True)

    # 모드 1: 수동 분석 (터미널에 파일명을 입력한 경우)
    if len(sys.argv) >= 2:
        arg_path = Path(sys.argv[1])
        master_path = arg_path if arg_path.is_absolute() else project_root / arg_path
        if not master_path.exists():
            print(f"❌ 파일이 존재하지 않습니다: {master_path}")
            sys.exit(1)
        print(f"🔍 [수동 분석 모드] {master_path.name} 파일 분석을 강제로 시작합니다.")
        analyze_single_file(master_path, output_dir)
        print("✅ 개별 분석이 완료되었습니다.")
        return

    # 모드 2: 자동 일괄 분석 (명령어만 입력한 경우)
    print("🔍 [자동 분석 모드] 분석되지 않은 신규 마스터 파일을 탐색합니다...")
    master_files = list(processed_dir.glob("CC_*_master.csv"))

    if not master_files:
        print(f"📂 [{processed_dir.absolute()}] 폴더에 처리할 마스터 파일이 없습니다.")
        return

    todo_list = []
    for m_file in master_files:
        base_name = m_file.name.replace("_master", "").replace(".csv", "")
        # _All_Milestones_ 로 시작하는 결과물이 하나라도 있는지 검사
        existing_reports = list(output_dir.glob(f"{base_name}_All_Milestones_v*.html"))
        if not existing_reports:
            todo_list.append(m_file)

    if not todo_list:
        print("✅ 모든 파일이 이미 분석되어 있습니다. 새로 분석할 데이터가 없습니다.")
        return

    print(f"🚀 총 {len(todo_list)}개의 신규 파일을 일괄 분석합니다.\n" + "="*50)
    for i, m_file in enumerate(todo_list, 1):
        print(f"\n▶️ [{i}/{len(todo_list)}] {m_file.name} 분석 시작...")
        analyze_single_file(m_file, output_dir)

    print("\n🎉 모든 자동 일괄 분석이 완료되었습니다!")

if __name__ == "__main__":
    main()