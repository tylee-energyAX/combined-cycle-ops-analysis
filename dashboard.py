"""
복합화력발전소 통합운전 사이클 분석 보고서 — 처리현황 종합 대시보드 (공개판)
실행: streamlit run dashboard.py --server.port 8503
"""
from __future__ import annotations
from pathlib import Path
import importlib.util
import subprocess
import shutil
import sys
import os
import re
import pandas as pd
import streamlit as st

PROJECT_ROOT = Path(__file__).resolve().parent
SRC = PROJECT_ROOT / "src"
RAW_ALARM_DIR = PROJECT_ROOT / "data" / "raw" / "alarms"
RAW_OP_DIR = PROJECT_ROOT / "data" / "raw" / "operations"
PROC_ALARM_DIR = PROJECT_ROOT / "data" / "processed" / "alarms"
PROC_OP_DIR = PROJECT_ROOT / "data" / "processed" / "operations"
CONFIG_DIR = PROJECT_ROOT / "output" / "analysis" / "alarms"
REF_DIR = PROJECT_ROOT / "data" / "reference"
REGISTRY_PATH = PROJECT_ROOT / "output" / "analysis" / "operations" / "Cycle_Registry.csv"

sys.path.insert(0, str(SRC))
import common  # noqa: E402  (설정·태그 속성 공통 로더)

# git은 빈 폴더를 추적하지 않아, 파이프라인 스크립트를 한 번도 안 돌린 채(또는 output/ 없이 클론한
# 상태에서) 대시보드에서 먼저 쓰기 동작(태그 분류 반영, 사이클 임의종료 등)을 하면 FileNotFoundError가
# 남을 수 있음 — 대시보드 자체적으로도 쓰기 대상 폴더를 보장해둔다(멱등적이라 매 rerun 호출돼도 무해).
CONFIG_DIR.mkdir(parents=True, exist_ok=True)
REGISTRY_PATH.parent.mkdir(parents=True, exist_ok=True)
common.ensure_seed_files()  # 처음 실행 시 data/seed/의 기준 파일을 output/analysis/alarms/로 복사

URGENCY_LABEL = common.URGENCY_LABEL


def demo_today() -> pd.Timestamp:
    """시연용 '오늘'(config/settings.yaml의 demo.today, 비어 있으면 실제 오늘)."""
    return common.today()

st.set_page_config(page_title="복합화력 통합운전 대시보드", layout="wide")

# ==========================================
# 0. 파이프라인 모듈 로드 (파이프라인 스크립트의 함수를 그대로 재사용)
# ==========================================
def _load_mod(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod

@st.cache_resource
def get_modules():
    sys.path.insert(0, str(SRC))
    abnormal_mod = _load_mod("abnormal_mod", SRC / "3_analyze_abnormal.py")
    health_mod = _load_mod("health_mod", SRC / "3_evaluate_health.py")
    startup_mod = _load_mod("startup_mod", SRC / "2_analyze_startup.py")
    return abnormal_mod, health_mod, startup_mod

abnormal_mod, health_mod, startup_mod = get_modules()


def run_script(script_name: str, extra_args: list[str] | None = None) -> subprocess.CompletedProcess:
    env = os.environ.copy()
    env["PYTHONIOENCODING"] = "utf-8"
    cmd = [sys.executable, str(SRC / script_name)] + (extra_args or [])
    return subprocess.run(cmd, cwd=str(PROJECT_ROOT), capture_output=True, text=True, encoding="utf-8", env=env)


STATIC_OUTPUT_DIR = PROJECT_ROOT / "static" / "output"


def mirror_report_assets(base_name: str) -> str:
    """사이클 리포트를 st.iframe으로 미리보기할 때, 리포트 안의 상대링크(알람 목록/챠트 버튼 등)가
    정상 동작하려면 실제 파일 경로로 서빙해야 한다(st.iframe(Path)는 내용을 srcdoc으로 통째로 삽입해서
    상대링크가 대시보드 자신의 주소를 기준으로 풀려버림).
    Streamlit의 정적 서빙(static/, .streamlit/config.toml의 enableStaticServing)은 보안상 정적
    루트 바깥을 가리키는 심볼릭링크/정션은 거부하므로, 필요한 파일만 골라
    static/output/ 아래로 실제 복사한다(원본이 최신이면만 다시 복사 — mtime 비교, 매 rerun 무해)."""
    base_name_pattern = f"{base_name}*"
    for sub in ["reports", "analysis/operations", "overview"]:
        src_dir = PROJECT_ROOT / "output" / sub
        if not src_dir.exists():
            continue
        dst_dir = STATIC_OUTPUT_DIR / sub
        dst_dir.mkdir(parents=True, exist_ok=True)
        for src_file in src_dir.glob(base_name_pattern):
            if not src_file.is_file():
                continue
            dst_file = dst_dir / src_file.name
            if not dst_file.exists() or src_file.stat().st_mtime > dst_file.stat().st_mtime:
                shutil.copy2(src_file, dst_file)
    return f"reports/{base_name}"  # 호출부가 실제 리포트 파일명을 이어붙여 완성


def clean_str(v) -> str:
    """CSV에서 빈 칸으로 읽힌 값이 pandas에서 NaN(float)이 되는데, str(nan)=='nan'(참으로 평가됨)이라
    그대로 쓰면 '값 있음'으로 오판정됨 — NaN/None은 빈 문자열로 통일."""
    if v is None or (isinstance(v, float) and pd.isna(v)):
        return ""
    return str(v).strip()


def download_csv_button(df: pd.DataFrame, filename: str, label: str = "⬇️ CSV 다운로드", key: str | None = None):
    """목록 표 바로 아래에 붙이는 CSV 다운로드 버튼. utf-8-sig로 인코딩해서 엑셀에서 한글 깨짐 없이 열림."""
    csv_bytes = df.to_csv(index=False).encode("utf-8-sig")
    st.download_button(label, data=csv_bytes, file_name=filename, mime="text/csv", key=key)


# ==========================================
# 1. 데이터 스캔 헬퍼 (모두 읽기 전용)
# ==========================================
@st.cache_data(ttl=30)
def get_processed_dates() -> list[str]:
    dates = set()
    for f in PROC_ALARM_DIR.glob("GT_Alarm_*_processed.csv"):
        m = re.search(r"GT_Alarm_(\d{6})_processed", f.name)
        if m: dates.add(m.group(1))
    for f in PROC_ALARM_DIR.glob("ST_Alarm_*_processed.csv"):
        m = re.search(r"ST_Alarm_(\d{6})_processed", f.name)
        if m: dates.add(m.group(1))
    return sorted(dates, reverse=True)


@st.cache_data(ttl=30)
def scan_raw_status() -> pd.DataFrame:
    rows = []
    for f in sorted(RAW_ALARM_DIR.glob("*.csv")):
        m = re.search(r'(GT|ST)\s*Alarm\s*(\d{6})', f.name, re.IGNORECASE)
        if not m:
            rows.append({"구분": "알람", "원본파일": f.name, "날짜": "?", "전처리상태": "⚠️ 파일명 형식불일치"})
            continue
        type_str, date_str = m.group(1).upper(), m.group(2)
        out = PROC_ALARM_DIR / f"{type_str}_Alarm_{date_str}_processed.csv"
        rows.append({"구분": f"{type_str} 알람", "원본파일": f.name, "날짜": date_str,
                     "전처리상태": "✅ 완료" if out.exists() else "🆕 미처리"})
    for f in sorted(list(RAW_OP_DIR.glob("*.xls*")) + list(RAW_OP_DIR.glob("*.csv"))):
        # 1_preprocess_operations.py의 process_operational_file()과 완전히 동일한 base_name 로직.
        # 파일명에 YYYY_MM_DD 패턴이 있으면 그 날짜를, 이미 "CC_YYMMDD.확장자"로 정리된 파일은
        # 파일 이름(stem)을 그대로 base_name으로 쓴다.
        m = re.search(r'(\d{4})_(\d{2})_(\d{2})', f.name)
        base_name = f"CC_{m.group(1)[-2:]}{m.group(2)}{m.group(3)}" if m else f.stem
        date_str = base_name.replace("CC_", "") if base_name.startswith("CC_") else base_name
        out = PROC_OP_DIR / f"{base_name}_master.csv"
        rows.append({"구분": "운전데이터", "원본파일": f.name, "날짜": date_str,
                     "전처리상태": "✅ 완료" if out.exists() else "🆕 미처리"})
    return pd.DataFrame(rows)


@st.cache_data(ttl=30)
def load_tag_info():
    return abnormal_mod.load_tag_info()


@st.cache_data(ttl=30)
def load_correlation_rules(prefix: str) -> pd.DataFrame:
    return abnormal_mod.load_correlation_rules(CONFIG_DIR / f"{prefix}_Correlation_Rules.csv")


def classification_path(prefix: str) -> Path:
    return CONFIG_DIR / f"{prefix}_Event_Classification.csv"


@st.cache_data(ttl=30)
def load_classification(prefix: str) -> pd.DataFrame:
    return abnormal_mod.load_event_classification(classification_path(prefix))


# {GT,ST}_Event_Classification.csv 하나로 분류와 진행상태를 함께 관리한다.
# 등록 화면에서 고를 수 있는 선택지 -> 실제 Class/Status 매핑.
REGISTER_ACTIONS = {
    "알람이벤트로 등록 - 조치중": ("알람이벤트", "진행중"),
    "알람이벤트로 등록 - 조치예정": ("알람이벤트", "예정"),
    "알람이벤트로 등록 - 추적관찰 지정": ("알람이벤트", "추적관찰"),
    "알람이벤트로 등록 - 검토완료(조치불요)": ("알람이벤트", "완료"),
    "정상이벤트로 전환": ("정상이벤트", ""),
}


def register_or_convert(prefix: str, tags: list[str], descriptions: dict[str, str], action_choice: str, note: str) -> int:
    """미확인 백로그 태그(여러 개 가능)를 검토 결과에 따라 일괄 분류/전환. 이미 알람이벤트/미확인으로
    자동등록돼 있는 태그의 Class/Status를 갱신하는 것이 보통이지만, 혹시 없는 태그를 대비해 신규
    삽입도 처리. 파일을 한 번만 읽고 한 번만 쓴다(reclassify_events와 동일한 이유 — 태그별로
    반복 호출하면 캐시된 옛 DataFrame을 매번 다시 읽어써서 이전 변경이 사라짐)."""
    new_class, new_status = REGISTER_ACTIONS[action_choice]
    today = demo_today().strftime("%Y-%m-%d")
    df = load_classification(prefix)
    new_resolved = today if new_status in ("완료", "부분완료") else ""
    mask = df["Tag"].isin(tags)
    for idx in df[mask].index:
        df.at[idx, "Class"] = new_class
        df.at[idx, "Status"] = new_status
        df.at[idx, "Date_Resolved"] = new_resolved
        if note:
            existing = df.at[idx, "Note"]
            existing = "" if pd.isna(existing) else str(existing)
            df.at[idx, "Note"] = f"{existing} | [{today}] {note}" if existing else f"[{today}] {note}"
    missing = [t for t in tags if t not in set(df.loc[mask, "Tag"])]
    if missing:
        new_rows = [{"Tag": t, "Description": descriptions.get(t, ""), "Class": new_class, "Status": new_status,
                     "Date_Added": today, "Date_Resolved": new_resolved, "Note": note} for t in missing]
        df = pd.concat([df, pd.DataFrame(new_rows)], ignore_index=True)
    df.to_csv(classification_path(prefix), index=False, encoding="utf-8-sig")
    return len(tags)


@st.cache_data(ttl=30)
def get_unconfirmed_with_urgency(prefix: str) -> pd.DataFrame:
    """Class=알람이벤트 & Status=미확인인 것들을 조치시급도 등급(태그 속성표) 순으로 정렬해서 반환."""
    df = load_classification(prefix)
    unconfirmed = df[(df["Class"] == "알람이벤트") & (df["Status"] == "미확인")].copy()
    if unconfirmed.empty:
        return unconfirmed
    tag_info = load_tag_info()
    unconfirmed["Urgency_Rank"] = unconfirmed["Tag"].map(lambda t: tag_info.get(str(t).strip(), {}).get("urgency_rank") or 9).astype(int)
    unconfirmed["Urgency_Label"] = unconfirmed["Urgency_Rank"].map(lambda r: URGENCY_LABEL.get(r, common.URGENCY_UNKNOWN_LABEL))
    return unconfirmed.sort_values("Urgency_Rank", kind="stable")


def mark_resolved(prefix: str, tag: str, resolution_note: str = ""):
    """진행중/재발 상태인 알람이벤트를 완료 처리(재발 -> 완료 전환도 동일 로직으로 처리됨)."""
    df = load_classification(prefix)
    today = demo_today().strftime("%Y-%m-%d")
    mask = df["Tag"] == tag
    df.loc[mask, "Status"] = "완료"
    df.loc[mask, "Date_Resolved"] = today
    if resolution_note:
        existing = df.loc[mask, "Note"].fillna("").iloc[0]
        combined = f"{existing} | [완료 {today}] {resolution_note}" if existing else f"[완료 {today}] {resolution_note}"
        df.loc[mask, "Note"] = combined
    df.to_csv(classification_path(prefix), index=False, encoding="utf-8-sig")


ALARM_STATUS_OPTIONS = ["미확인", "예정", "진행중", "추적관찰", "완료", "부분완료", "재발", "경미"]


def reclassify_events(prefix: str, tags: list[str], new_class: str, new_status: str, note: str) -> int:
    """관리자용 자유 재분류 — 미확인 상태뿐 아니라 이미 진행중/완료/정상으로 확정된 항목도
    포함해서, 정상이벤트<->알람이벤트 어느 방향으로든 옮기고 Status도 직접 지정할 수 있다.
    (register_or_convert는 '미확인 항목을 처음 검토할 때'용, 이건 '이미 분류된 것도 나중에
    잘못된 걸 바로잡을 때'용 — 용도가 달라서 별도 함수로 둠.)
    여러 태그를 한 번에 받아서 파일을 한 번만 읽고 한 번만 쓴다 — 태그별로 반복 호출하면
    load_classification()의 캐시된(@st.cache_data) 옛 DataFrame을 매번 다시 읽어써서,
    먼저 반영한 태그의 변경이 다음 호출에서 덮어써져 사라지는 문제가 생긴다."""
    today = demo_today().strftime("%Y-%m-%d")
    df = load_classification(prefix)
    mask = df["Tag"].isin(tags)
    if not mask.any():
        return 0
    for idx in df[mask].index:
        prev_class = df.at[idx, "Class"]
        prev_status = df.at[idx, "Status"]
        df.at[idx, "Class"] = new_class
        if new_class == "정상이벤트":
            df.at[idx, "Status"] = ""
            df.at[idx, "Date_Resolved"] = ""
        else:
            df.at[idx, "Status"] = new_status
            df.at[idx, "Date_Resolved"] = today if new_status in ("완료", "부분완료") else ""
        record = f"[재분류 {today}] {prev_class}/{clean_str(prev_status) or '-'} -> {new_class}/{new_status or '-'}"
        if note:
            record += f" ({note})"
        existing = df.at[idx, "Note"]
        existing = "" if pd.isna(existing) else str(existing)
        df.at[idx, "Note"] = f"{existing} | {record}" if existing else record
    df.to_csv(classification_path(prefix), index=False, encoding="utf-8-sig")
    return int(mask.sum())


@st.cache_data(ttl=30)
def load_cycle_registry() -> pd.DataFrame:
    if not REGISTRY_PATH.exists():
        return pd.DataFrame()
    return pd.read_csv(REGISTRY_PATH)


DATA_GAP_SOURCES = {
    "운전데이터": (PROC_OP_DIR, "CC_*_master.csv"),
    "GT 알람데이터": (PROC_ALARM_DIR, "GT_Alarm_*_processed.csv"),
    "ST 알람데이터": (PROC_ALARM_DIR, "ST_Alarm_*_processed.csv"),
}


def _compress_date_ranges(date_strs: list[str]) -> str:
    """연속된 날짜들을 "310212~310214"처럼 구간으로 묶어서 읽기 좋게 표시."""
    if not date_strs:
        return ""
    dts = sorted(pd.to_datetime("20" + d, format="%Y%m%d") for d in date_strs)
    ranges = []
    start = prev = dts[0]
    for d in dts[1:]:
        if (d - prev).days == 1:
            prev = d
            continue
        ranges.append((start, prev))
        start = prev = d
    ranges.append((start, prev))
    return ", ".join(
        s.strftime("%y%m%d") if s == e else f"{s.strftime('%y%m%d')}~{e.strftime('%y%m%d')}"
        for s, e in ranges
    )


@st.cache_data(ttl=30)
def check_data_gap() -> dict:
    """운전데이터/GT알람/ST알람은 서로 별도 파이프라인이라 한쪽만(또는 중간 어느 날짜만) 조용히
    빌 수 있음(운전데이터만 중간 며칠이 쏙 빠지는 경우 — 마지막 날짜만 보면 이런 중간 구멍은 못 잡음). 그래서 마지막 날짜 하나만 보는 대신, 보유중인
    첫 날짜~마지막 날짜(또는 어제, 둘 중 늦은 쪽) 전체 구간에서 파일이 없는 날짜를 전부 찾는다.
    '오늘'자 파일이 아직 안 왔다고 공백으로 치지는 않음(아직 도착 안 했을 뿐일 수 있으니)."""
    today = demo_today()
    yesterday = today - pd.Timedelta(days=1)
    result = {}
    for name, (base_dir, pattern) in DATA_GAP_SOURCES.items():
        date_strs = sorted({m.group(1) for f in base_dir.glob(pattern) if (m := re.search(r"(\d{6})", f.name))})
        if not date_strs:
            result[name] = {"last": None, "count": 0, "missing": []}
            continue
        first_dt = pd.to_datetime("20" + date_strs[0], format="%Y%m%d")
        last_dt = pd.to_datetime("20" + date_strs[-1], format="%Y%m%d")
        range_end = max(last_dt, yesterday)
        present = set(date_strs)
        missing = [d.strftime("%y%m%d") for d in pd.date_range(first_dt, range_end, freq="D")
                   if d.strftime("%y%m%d") not in present]
        result[name] = {"last": date_strs[-1], "count": len(date_strs), "missing": missing}
    return result


def render_data_gap_widget(data_gaps: dict, columns) -> None:
    """check_data_gap() 결과를 오늘 날짜 기준 미처리(지연) 여부와 함께 3칼럼에 렌더링.
    개요/사이클 분석 보고서 탭에서 공통으로 사용."""
    today = demo_today()
    for name, col in zip(["운전데이터", "GT 알람데이터", "ST 알람데이터"], columns):
        info = data_gaps.get(name, {"last": None, "count": 0, "missing": []})
        with col:
            st.markdown(f"**{name}**")
            if info["last"] is None:
                st.error("파일 없음")
                continue
            last_dt = pd.to_datetime("20" + info["last"], format="%Y%m%d")
            days_behind = (today - last_dt).days
            st.caption(f"마지막 처리일 {info['last']} · 총 {info['count']}일치 · 오늘 대비 {days_behind}일 전")
            if info["missing"]:
                st.warning(f"⚠️ 누락 {len(info['missing'])}일 (오늘 기준 미처리)\n\n{_compress_date_ranges(info['missing'])}")
            else:
                st.success("공백 없음 — 최신")


def force_close_cycle(cycle_id, note: str):
    """진행중(open) 사이클을 데이터 공백 때문에 수동으로 종료 처리. Cycle_Registry.csv를
    5_generate_cycle_report.py의 update_registry()가 다시 계산해도(여전히 데이터가 없어
    open으로 재계산되더라도) 이 결정을 계속 유지하도록 Force_Closed 컬럼에 기록한다."""
    df = load_cycle_registry()
    if "Force_Closed" not in df.columns:
        df["Force_Closed"] = ""
    if "Force_Closed_Note" not in df.columns:
        df["Force_Closed_Note"] = ""
    today = demo_today().strftime("%Y-%m-%d")
    mask = df["Cycle_ID"] == cycle_id
    df.loc[mask, "Status"] = "closed"
    df.loc[mask, "Force_Closed"] = "True"
    df.loc[mask, "Force_Closed_Note"] = f"[{today}] {note}" if note else f"[{today}] 데이터 공백으로 인한 수동 종료"
    df.to_csv(REGISTRY_PATH, index=False, encoding="utf-8-sig")


def clear_report_path_for_cycle(cycle_id) -> None:
    """AI 요약이 API 오류(과부하 등)로 실패한 리포트를 다시 만들 때 사용. Report_Path/
    Progress_Path를 비우면 5_generate_cycle_report.py의 main()이 이 사이클을 '아직 리포트 없음'으로
    보고 그 사이클만 다시 생성한다 — 다른 사이클은 이미 Report_Path가 채워져 있어 건드리지 않는다
    (open 사이클은 원래 실행마다 항상 갱신되므로 별도 처리 불필요)."""
    df = load_cycle_registry()
    mask = df["Cycle_ID"] == cycle_id
    df.loc[mask, "Report_Path"] = ""
    df.loc[mask, "Progress_Path"] = ""
    df.to_csv(REGISTRY_PATH, index=False, encoding="utf-8-sig")


@st.cache_data(ttl=60)
def report_has_ai_error(path_str: str, mtime: float) -> bool:
    """리포트 HTML 안에 5_generate_cycle_report.py가 AI 호출 실패 시 넣는 에러 메시지가
    있는지 확인. mtime을 캐시 키에 포함시켜 리포트가 재생성되면 캐시가 자동으로 갱신되게 한다."""
    p = Path(path_str)
    if not p.exists():
        return False
    text = p.read_text(encoding="utf-8", errors="ignore")
    return ("AI 요약 생성 중 오류 발생" in text) or ("AI 요약이 켜져 있지만 API 키가 없어" in text)


@st.cache_data(ttl=30)
def load_day_alarms(prefix: str, date_str: str) -> pd.DataFrame:
    p = PROC_ALARM_DIR / f"{prefix}_Alarm_{date_str}_processed.csv"
    return pd.read_csv(p, parse_dates=["Timestamp"]) if p.exists() else pd.DataFrame()


@st.cache_data(ttl=30)
def get_cumulative_alarm_stats(prefix: str) -> pd.DataFrame:
    """보유중인 전체 기간({prefix}_Alarm_*_processed.csv 전부)에서 태그별 ALARMED 누적발생횟수와
    최초발생일을 계산. Event_Classification.csv의 Date_Added는 '명부에 등록된 날'이라 실제
    최초발생일과 다를 수 있음 — 원본 알람데이터를 직접 스캔하면 보유 데이터 범위 안에서는 정확한 값을 얻는다."""
    files = sorted(PROC_ALARM_DIR.glob(f"{prefix}_Alarm_*_processed.csv"))
    parts = []
    for f in files:
        df = pd.read_csv(f, parse_dates=["Timestamp"])
        df = df[df["State"].astype(str).str.strip().str.upper() == "ALARMED"]
        parts.append(df[["Tag", "Timestamp"]])
    if not parts:
        return pd.DataFrame(columns=["Tag", "Cum_Count", "First_Date"])
    all_df = pd.concat(parts, ignore_index=True)
    grouped = all_df.groupby("Tag").agg(Cum_Count=("Timestamp", "size"), First_Date=("Timestamp", "min")).reset_index()
    grouped["First_Date"] = grouped["First_Date"].dt.strftime("%y%m%d")
    return grouped


@st.cache_data(ttl=30)
def load_day_timeline(date_str: str) -> pd.DataFrame:
    files = list(PROC_OP_DIR.glob(f"CC_{date_str}_timeline*.csv"))
    if not files:
        return pd.DataFrame(columns=["Start_Time", "End_Time", "State"])
    return pd.read_csv(files[0], parse_dates=["Start_Time", "End_Time"])


@st.cache_data(ttl=30)
def load_day_master(date_str: str) -> pd.DataFrame:
    files = list(PROC_OP_DIR.glob(f"CC_{date_str}_master*.csv"))
    if not files:
        return pd.DataFrame()
    return pd.read_csv(files[0], parse_dates=["Timestamp"])


def clear_all_cache():
    st.cache_data.clear()


def selectable_table_key(name: str) -> str:
    """선택 가능한(on_select) 표의 위젯 key를 세대(version)별로 발급.
    처리 후 표 선택을 지우려고 같은 key의 session_state를 덮어쓰는 방식(st.session_state[key] =
    {"selection": {...}})을 써봤지만, 처리 대상 태그가 필터 결과에서 아예 사라지는 경우 등
    실제 브라우저에서 체크박스가 안 풀리는 사례가 보고됨 — 프론트엔드 컴포넌트가 이전 렌더의
    선택 상태를 key 기준으로 자체 캐싱하고 있어서로 추정됨. 대신 매 처리 후 이 이름의 세대
    번호를 올려서 위젯 key 자체를 바꿔버리면, 다음 렌더는 완전히 새 위젯이 되어 이전 선택이
    남아있을 여지가 구조적으로 없어진다."""
    version = st.session_state.get(f"{name}_version", 0)
    return f"{name}_{version}"


def bump_table_version(name: str):
    st.session_state[f"{name}_version"] = st.session_state.get(f"{name}_version", 0) + 1


# ==========================================
# 2. 화면 구성
# ==========================================
st.title("🏭 복합화력발전소 통합운전 분석 대시보드")

tab_overview, tab_raw, tab_alarms, tab_backlog, tab_reports = st.tabs(
    ["📊 개요", "📂 원본 데이터 상태", "🚨 알람 이벤트 조회", "📋 알람이벤트 관리", "📑 사이클 분석 보고서"],
    key="main_tabs", on_change="rerun",
)

# ------------------------------------------
# 탭1. 개요
# ------------------------------------------
with tab_overview:
    st.subheader("사이클 분석 보고서 처리 현황 요약")
    raw_df = scan_raw_status()
    dates = get_processed_dates()
    registry = load_cycle_registry()
    data_gaps = check_data_gap()

    col1, col2, col3, col4 = st.columns(4)
    col1.metric("전처리 완료 일자 수", len(dates))
    unprocessed_n = (raw_df["전처리상태"] == "🆕 미처리").sum() if not raw_df.empty else 0
    col2.metric("미처리 원본 파일", unprocessed_n, delta=None if unprocessed_n == 0 else "확인 필요", delta_color="inverse")
    if not registry.empty:
        col3.metric("전체 사이클 수", len(registry))
        open_n = (registry["Status"] == "open").sum()
        col4.metric("진행중(open) 사이클", open_n)
    else:
        col3.metric("전체 사이클 수", "—")
        col4.metric("진행중(open) 사이클", "—")

    st.markdown(f"**데이터 최신성** (오늘 {demo_today().strftime('%Y-%m-%d')} 기준 미처리 여부)")
    render_data_gap_widget(data_gaps, st.columns(3))

    if unprocessed_n > 0:
        st.warning(f"⚠️ raw 폴더에 아직 전처리되지 않은 파일이 {unprocessed_n}건 있습니다 — '원본 데이터 상태' 탭에서 확인하세요.")

    st.divider()
    st.markdown("### 알람이벤트 현황 — 정상/알람 분류부터 조치현황까지")
    summary_rows = []
    for prefix in ["GT", "ST"]:
        cls = load_classification(prefix)
        normal_n = int((cls["Class"] == "정상이벤트").sum())
        alarm = cls[cls["Class"] == "알람이벤트"]
        status_counts = alarm["Status"].value_counts()
        row = {"구분": prefix, "정상이벤트": normal_n, "알람이벤트(전체)": len(alarm)}
        row.update({s: int(status_counts.get(s, 0)) for s in ALARM_STATUS_OPTIONS})
        summary_rows.append(row)
    summary_df = pd.DataFrame(summary_rows)

    def _highlight_unconfirmed(row):
        return ["color: #d32f2f; font-weight: 700" if (col == "미확인" and row["미확인"] > 0) else "" for col in summary_df.columns]

    def _jump_to_unconfirmed(df: pd.DataFrame, table_key: str):
        # st.tabs(key="main_tabs")가 이 콜백보다 먼저(이전 run에서) 인스턴스화돼 있으므로,
        # 메인 스크립트 바디에서 session_state["main_tabs"]를 바꾸면 StreamlitAPIException이 남
        # ("cannot be modified after the widget ... is instantiated"). on_select 콜백은 다음 run이
        # 시작되기 *전에* 실행되므로 여기서 바꾸는 건 안전함 — 다음 run의 st.tabs() 인스턴스화 시점엔
        # 이미 새 값이 반영돼 있어 그 탭이 기본 선택된 상태로 렌더링됨.
        state = st.session_state.get(table_key)
        rows = list(state["selection"]["rows"]) if state and state.get("selection") else []
        if rows:
            prefix = df.iloc[rows[0]]["구분"]
            st.session_state["main_tabs"] = "📋 알람이벤트 관리"
            st.session_state["backlog_prefix"] = prefix
            bump_table_version("overview_summary_table")

    st.caption("👆 미확인 건수가 있는 행 왼쪽의 체크박스를 클릭하면 '알람이벤트 관리 > 미확인 알람이벤트' 화면으로 바로 이동합니다(빨간 숫자를 직접 클릭하는 건 선택되지 않습니다).")
    summary_table_key = selectable_table_key("overview_summary_table")
    st.dataframe(
        summary_df.style.apply(_highlight_unconfirmed, axis=1), width='stretch', hide_index=True,
        on_select=lambda: _jump_to_unconfirmed(summary_df, summary_table_key),
        selection_mode="single-row", key=summary_table_key,
    )
    download_csv_button(summary_df, "알람이벤트_현황_요약.csv", key="dl_overview_summary")
    st.caption("관리대상(매일 확인 필요): 미확인·재발·추적관찰  ｜  관리중(진행 중, 별도 탭에서만 노출): 예정·진행중·부분완료·완료  ｜  경미: 알람은 맞지만 경미해서 한 단계 낮춘 것(관리대상 제외)")

    if st.button("🔄 새로고침", key="refresh_overview"):
        clear_all_cache()
        st.rerun()

# ------------------------------------------
# 탭2. 원본 데이터 상태
# ------------------------------------------
with tab_raw:
    st.subheader("data/raw/ 원본 데이터 vs 전처리 완료 여부")
    raw_df = scan_raw_status()
    if raw_df.empty:
        st.info("data/raw/ 폴더에 파일이 없습니다.")
    else:
        only_unprocessed = st.checkbox("미처리 파일만 보기", value=False)
        show_df = raw_df[raw_df["전처리상태"] != "✅ 완료"] if only_unprocessed else raw_df

        n_unproc = (raw_df["전처리상태"] == "🆕 미처리").sum()
        st.caption(f"미처리 {n_unproc}건 / 전체 {len(raw_df)}건")

        known_sections = ["GT 알람", "ST 알람", "운전데이터"]
        leftover = sorted(set(raw_df["구분"]) - set(known_sections))
        for section in known_sections + leftover:
            sect_df = show_df[show_df["구분"] == section]
            sect_all = raw_df[raw_df["구분"] == section]
            sect_unproc = (sect_all["전처리상태"] == "🆕 미처리").sum()
            label = section if section in known_sections else f"⚠️ {section}(분류 불가)"
            st.markdown(f"**{label}** — 미처리 {sect_unproc}건 / 전체 {len(sect_all)}건")
            if sect_df.empty:
                st.caption("표시할 파일 없음" if only_unprocessed else "파일 없음")
            else:
                sect_df = sect_df.sort_values("날짜", ascending=False)
                st.dataframe(sect_df[["원본파일", "날짜", "전처리상태"]], width='stretch', hide_index=True)

    st.divider()
    inbox_files = [f for sub in ("data", "data/raw") for f in (PROJECT_ROOT / sub).iterdir() if f.is_file()]
    st.markdown(
        f"**신규 원본파일 정리** — `data/` 또는 `data/raw/` 폴더 바로 아래에 올려둔 GT/ST 알람·운전데이터 원본파일을 "
        f"`data/raw/alarms/` · `data/raw/operations/` 로 자동 분류 이동합니다(운전데이터는 필요시 `CC_YYMMDD` 형식으로 리네임). "
        f"현재 인박스에 {len(inbox_files)}개 파일 대기 중."
    )
    if st.button("📥 신규 원본파일 정리 실행", disabled=not inbox_files):
        with st.spinner("원본파일 분류/이동 중..."):
            result = run_script("0_organize_raw_data.py")
        st.code(result.stdout + result.stderr, language="text")
        clear_all_cache()

    st.divider()
    st.markdown("**전처리 실행** — `1_preprocess_alarms.py` / `1_preprocess_operations.py`를 실행합니다(이미 처리된 파일은 자동 건너뜀).")
    pc1, pc2 = st.columns(2)
    if pc1.button("▶️ 알람 전처리 실행"):
        with st.spinner("알람 데이터 전처리 중..."):
            result = run_script("1_preprocess_alarms.py")
        st.code(result.stdout + result.stderr, language="text")
        clear_all_cache()
    if pc2.button("▶️ 운전데이터 전처리 실행"):
        with st.spinner("운전 데이터 전처리 중..."):
            result = run_script("1_preprocess_operations.py")
        st.code(result.stdout + result.stderr, language="text")
        clear_all_cache()

# ------------------------------------------
# 탭3. 알람 이벤트 조회 (날짜 선택)
# ------------------------------------------
with tab_alarms:
    st.subheader("날짜별 알람 이벤트 조회 — 정상이벤트 vs 알람이벤트 분류")
    dates = get_processed_dates()
    if not dates:
        st.info("전처리된 알람 데이터가 없습니다.")
    else:
        acol1, acol2 = st.columns([1, 1])
        sel_date = acol1.selectbox("날짜 선택 (YYMMDD)", dates)
        sel_prefix = acol2.radio("터빈 선택", ["GT", "ST"], horizontal=True)

        alarms = load_day_alarms(sel_prefix, sel_date)
        if alarms.empty:
            st.info(f"{sel_prefix} {sel_date} 알람 데이터가 없습니다.")
        else:
            timeline_df = load_day_timeline(sel_date)
            classification = load_classification(sel_prefix)
            normal_tags = abnormal_mod.get_normal_tags(classification)
            active_alarm_tags = abnormal_mod.get_active_alarm_tags(classification)
            tag_info = load_tag_info()

            res = abnormal_mod.execute_7step_statistical_funnel(alarms, classification, tag_info, timeline_df)
            stats = res.get("stats", {})

            if stats:
                species = stats.get("Total_Species", stats.get("Hist_New_Count", 0) + stats.get("Hist_Old_Count", 0))
                m1, m2, m3 = st.columns(3)
                m1.metric(f"관리대상 알람이벤트 ({species}종)", f"{stats.get('Total_Alarms', 0)}건",
                          help="건수=원본 이벤트 발생 횟수(반복 포함). 종수=태그·상태·운전구간 조합 기준 distinct 개수.")
                m2.metric("신규 돌발", f"{stats.get('Hist_New_Count', 0)}종")
                m3.metric("기존 고질", f"{stats.get('Hist_Old_Count', 0)}종")
                st.caption(
                    f"심각도(별도 축, {species}종을 다른 기준으로 나눈 것): 🔴 중대 {stats.get('Sev_High', 0)}종 · "
                    f"🟡 일반 {stats.get('Sev_Med', 0)}종 · ⚪ 상태변동 {stats.get('Sev_Low', 0)}종  "
                    f"｜  패턴(역시 별도 축): 🎯 돌발단발 {stats.get('Pat_Isolated', 0)}종 · 📳 채터링 {stats.get('Pat_Chattering', 0)}종 · "
                    f"⏳ 만성고착 {stats.get('Pat_Chronic', 0)}종 · 🔁 간헐 {stats.get('Pat_Intermittent', 0)}종"
                )
                st.caption("※ 신규+기존(=총 종수)만 서로 합산되는 짝입니다. 심각도·패턴은 신규/기존과 무관한 별개의 분류축이라 "
                           "다른 지표와 더해도 총 종수가 안 나오는 게 정상입니다 — 각 축 내부에서만 합이 총 종수와 맞습니다.")
            else:
                st.success("이 날짜에는 관리대상(미확인/재발/추적관찰) 알람이벤트가 없습니다.")

            sub_vital, sub_abn, sub_norm = st.tabs(["🔥 요주의(Vital Few)", "🚨 알람이벤트(관리대상)", "✅ 정상이벤트"])

            with sub_vital:
                vital_df = res.get("vital_few", pd.DataFrame())
                if vital_df.empty:
                    st.success("금일 조치가 필요한 돌발 단발성 중대 알람이 없습니다.")
                else:
                    show_cols = [c for c in ["Tag", "State", "Description", "Count", "Hist_Count", "Op_State", "Potential_Cause", "Operator_Action"] if c in vital_df.columns]
                    st.dataframe(vital_df[show_cols], width='stretch', hide_index=True)
                    download_csv_button(vital_df[show_cols], f"{sel_prefix}_{sel_date}_요주의_VitalFew.csv", key="dl_vital")

            with sub_abn:
                clean_tags = alarms["Tag"].astype(str).str.strip().str.upper()
                status_map = dict(zip(classification["Tag"], classification["Status"]))
                class_map = dict(zip(classification["Tag"], classification["Class"]))

                show_normal_context = st.checkbox(
                    "정상이벤트도 함께 보기(전후 맥락 확인용)", value=False, key="abn_show_normal",
                    help="알람이벤트가 어떤 상태 변화 전후에 발생했는지 시간순으로 함께 봅니다.")
                show_partial_context = st.checkbox(
                    "부분완료(조건부 정상)도 함께 보기", value=False, key="abn_show_partial",
                    help="상관조건(등록된 원인태그·시간창)으로 이미 설명된 항목 — 관리대상은 아니지만 "
                         "조회 목적으로 볼 수 있습니다. 알람이벤트 관리 탭에서 항상 보이는 목록과 같은 것입니다.")
                base_mask = clean_tags.isin(active_alarm_tags)
                if show_normal_context:
                    base_mask = base_mask | clean_tags.isin(normal_tags)
                if show_partial_context:
                    partial_tags = set(
                        classification.loc[classification["Status"] == "부분완료", "Tag"]
                        .astype(str).str.strip().str.upper()
                    )
                    base_mask = base_mask | clean_tags.isin(partial_tags)
                combined_df = alarms[base_mask].sort_values("Timestamp").copy()
                combined_df["Class"] = combined_df["Tag"].map(lambda t: class_map.get(t, ""))
                combined_df["Event_Status"] = combined_df["Tag"].map(lambda t: status_map.get(t, ""))

                # 이 태그가 신규 돌발인지 계속 반복되는 고질인지 한눈에 보이도록 참고정보 3종 추가.
                cum_stats = get_cumulative_alarm_stats(sel_prefix)
                cum_count_map = dict(zip(cum_stats["Tag"], cum_stats["Cum_Count"]))
                cum_first_map = dict(zip(cum_stats["Tag"], cum_stats["First_Date"]))
                today_alarmed_counts = alarms[alarms["State"].astype(str).str.strip().str.upper() == "ALARMED"].groupby("Tag").size()
                combined_df["최초발생일"] = combined_df["Tag"].map(cum_first_map).fillna("")
                combined_df["누적발생횟수"] = combined_df["Tag"].map(cum_count_map).fillna(0).astype(int)
                combined_df["당일발생횟수"] = combined_df["Tag"].map(today_alarmed_counts).fillna(0).astype(int)

                # 이 표는 "언제 ALARMED됐고 언제 NORMAL로 풀렸는지" 확인하는 용도라 둘 다 남긴다
                # (위쪽 "관리대상 알람이벤트" 건수/종수는 집계 목적이 달라 ALARMED만 세므로, 이 표의
                # 행 수와 그 숫자가 안 맞는 게 정상 — 아래 캡션에서 이유를 밝혀둠). BAD QLTY(계측/
                # 통신 품질불량)는 알람이 아니라 데이터 품질 이슈라 이건 그대로 제외.
                combined_df = combined_df[(combined_df["Class"] == "정상이벤트") |
                                           (combined_df["State"].astype(str).str.strip().str.upper().isin(["ALARMED", "NORMAL"]))]

                fcol1, fcol2, fcol3 = st.columns([2, 1, 2])
                abn_status_filter = fcol1.multiselect("알람이벤트 Status 필터", ["미확인", "재발", "추적관찰"], default=["미확인", "재발", "추적관찰"], key="abn_status_filter")
                exclude_noisy = fcol2.checkbox("다발 태그 제외", value=False, key="abn_exclude_noisy")
                noisy_threshold = fcol3.number_input("제외 기준(당일 N회 이상)", min_value=1, value=50, step=10,
                                                      key="abn_noisy_threshold", disabled=not exclude_noisy)
                # 정상이벤트/부분완료 행은 Status 필터와 무관하게 항상 통과(맥락 확인용) — 이미 base_mask
                # 단계에서 체크박스로 포함 여부가 결정됐으므로, 여기서 또 걸러지면 체크박스가 무의미해짐.
                combined_df = combined_df[(combined_df["Class"] == "정상이벤트") | (combined_df["Event_Status"] == "부분완료")
                                           | (combined_df["Event_Status"].isin(abn_status_filter))]
                if exclude_noisy:
                    occ_counts = combined_df.groupby("Tag")["Tag"].transform("count")
                    combined_df = combined_df[occ_counts < noisy_threshold]

                search = st.text_input("태그/설명 검색", key="abn_search")
                if search:
                    combined_df = combined_df[combined_df["Tag"].str.contains(search, case=False, na=False) | combined_df["Description"].astype(str).str.contains(search, case=False, na=False)]
                combined_df = combined_df.reset_index(drop=True)
                context_notes = []
                if show_normal_context:
                    context_notes.append("정상이벤트 포함")
                if show_partial_context:
                    context_notes.append("부분완료 포함")
                context_suffix = " — " + ", ".join(context_notes) if context_notes else " — 이미 예정/진행중/완료/부분완료로 트리아지된 것은 제외"
                st.caption(f"필터 적용 후 {len(combined_df)}건 (원본 이벤트 단위, ALARMED·NORMAL 상태전환 모두 포함 — 위 '관리대상' 건수는 ALARMED만 센 것이라 이 표의 행 수와는 다릅니다)"
                           + context_suffix)

                abn_display_cols = ["Timestamp", "Tag", "State", "Description", "최초발생일", "누적발생횟수", "당일발생횟수", "Class", "Event_Status"]
                abn_table = st.dataframe(
                    combined_df[abn_display_cols],
                    width='stretch', hide_index=True, height=400,
                    on_select="rerun", selection_mode="multi-row", key=selectable_table_key("abn_event_table"),
                )
                download_csv_button(combined_df[abn_display_cols], f"{sel_prefix}_{sel_date}_알람이벤트_관리대상.csv", key="dl_abn")

                st.markdown("**선택한 태그 처리** — 위 표에서 선택한 행의 태그를 진행중·완료·정상이벤트 등으로 바로 넘길 수 있습니다.")
                sel_rows = abn_table.selection.rows if abn_table and abn_table.selection else []
                if not sel_rows:
                    st.info("👆 위 표에서 태그 행의 체크박스를 클릭해 선택하세요(여러 행 선택 가능).")
                else:
                    sel_df = combined_df.iloc[sel_rows]
                    actionable = sel_df[sel_df["Event_Status"].isin(["미확인", "재발", "추적관찰"])]
                    context_only_n = sel_df[~sel_df["Event_Status"].isin(["미확인", "재발", "추적관찰"])]["Tag"].nunique()
                    sel_tags = actionable["Tag"].drop_duplicates().tolist()
                    if context_only_n:
                        st.caption(f"⚠️ 선택 중 {context_only_n}개 태그는 정상이벤트/이미 처리된 항목이라 처리 대상에서 제외됩니다(맥락 확인용으로만 선택된 것으로 봄).")
                    if not sel_tags:
                        st.info("선택한 항목 중 처리 가능한(미확인/재발/추적관찰) 태그가 없습니다.")
                    else:
                        st.markdown(f"선택된 태그 **{len(sel_tags)}개**: {', '.join(f'`{t}`' for t in sel_tags)}")
                        acol_a, acol_b = st.columns([2, 3])
                        abn_action_choice = acol_a.selectbox("처리", list(REGISTER_ACTIONS.keys()), key="abn_action_choice")
                        abn_action_note = acol_b.text_input("비고", key="abn_action_note")
                        if st.button(f"➕ {sel_prefix} 반영", key="abn_action_btn"):
                            descs = dict(zip(combined_df["Tag"], combined_df["Description"]))
                            n = register_or_convert(sel_prefix, sel_tags, descs, abn_action_choice, abn_action_note)
                            st.success(f"{n}개 태그 -> {abn_action_choice} 반영 완료")
                            bump_table_version("abn_event_table")
                            clear_all_cache()
                            st.rerun()

            with sub_norm:
                clean_tags = alarms["Tag"].astype(str).str.strip().str.upper()
                norm_df = alarms[clean_tags.isin(normal_tags)].sort_values("Timestamp")

                ncol1, ncol2 = st.columns([1, 2])
                exclude_noisy_n = ncol1.checkbox("다발 태그 제외", value=False, key="norm_exclude_noisy")
                noisy_threshold_n = ncol2.number_input("제외 기준(당일 N회 이상)", min_value=1, value=50, step=10,
                                                        key="norm_noisy_threshold", disabled=not exclude_noisy_n)
                if exclude_noisy_n:
                    occ_counts_n = norm_df.groupby("Tag")["Tag"].transform("count")
                    norm_df = norm_df[occ_counts_n < noisy_threshold_n]

                search2 = st.text_input("태그/설명 검색", key="norm_search")
                if search2:
                    norm_df = norm_df[norm_df["Tag"].str.contains(search2, case=False, na=False) | norm_df["Description"].astype(str).str.contains(search2, case=False, na=False)]
                st.caption(f"정상이벤트로 분류된 태그의 이벤트 — 필터 적용 후 {len(norm_df)}건")
                norm_show_cols = ["Timestamp", "Tag", "State", "Description"]
                st.dataframe(norm_df[norm_show_cols], width='stretch', hide_index=True, height=400)
                download_csv_button(norm_df[norm_show_cols], f"{sel_prefix}_{sel_date}_정상이벤트.csv", key="dl_norm")

            st.divider()
            st.markdown("### ⏱️ 이 날짜의 운전 구간")
            if timeline_df.empty:
                st.info("이 날짜의 운전 세그먼트 정보가 없습니다.")
            else:
                seg_ko = {"starting": "🚀 기동과정", "shutdown": "🛑 정지과정", "normal": "⚡ 정상운전", "stop": "⏹️ 정지 상태"}
                seg_show = timeline_df.reset_index(drop=True).copy()
                seg_show["구분"] = seg_show["State"].map(seg_ko).fillna(seg_show["State"])
                cols = [c for c in ["구분", "Start_Time", "End_Time", "Duration_min"] if c in seg_show.columns]
                st.caption("👆 행을 클릭하면 아래에 타이밍 점수·운전데이터 차트가 표시됩니다(기동과정/정지과정은 타이밍 점수도 함께).")
                seg_table = st.dataframe(
                    seg_show[cols], width='stretch', hide_index=True,
                    on_select="rerun", selection_mode="single-row", key="seg_table",
                )
                sel_rows = seg_table.selection.rows if seg_table and seg_table.selection else []
                if not sel_rows:
                    st.info("👆 위 표에서 구간을 선택하세요.")
                else:
                    seg = seg_show.iloc[sel_rows[0]]
                    state = seg["State"]
                    state_ko = seg["구분"]
                    s_t, e_t = seg["Start_Time"] - pd.Timedelta(minutes=30), seg["End_Time"] + pd.Timedelta(minutes=30)

                    if state in ("starting", "shutdown"):
                        gt_timing = health_mod.load_config(CONFIG_DIR / "GT_Timing_Checkpoints.csv")
                        gt_seq = health_mod.load_config(CONFIG_DIR / "GT_Golden_Standard_Sequence_final.csv")
                        st_timing = health_mod.load_config(CONFIG_DIR / "ST_Timing_Checkpoints.csv")
                        st_seq = health_mod.load_config(CONFIG_DIR / "ST_Golden_Standard_Sequence_final.csv")
                        timing_cfg, seq_cfg = (gt_timing, gt_seq) if sel_prefix == "GT" else (st_timing, st_seq)
                        seg_alrm = alarms[(alarms["Timestamp"] >= s_t) & (alarms["Timestamp"] <= e_t)]
                        res_time = health_mod.evaluate_timing(seg_alrm, state, timing_cfg.get(state, []))
                        res_seq = health_mod.evaluate_sequence(seg_alrm, state, seq_cfg.get(state, []))
                        st.markdown(f"**[{state_ko}] {seg['Start_Time']} ~ {seg['End_Time']}** (소요 {seg.get('Duration_min', '?')}분)"
                                    f" — 타이밍 {res_time['score']}점 / 시퀀스 {res_seq['score']}점"
                                    f"{'  ⚠️ 누락: ' + ', '.join(res_seq['missing']) if res_seq['missing'] else ''}")
                    else:
                        st.markdown(f"**[{state_ko}] {seg['Start_Time']} ~ {seg['End_Time']}** (소요 {seg.get('Duration_min', '?')}분)")

                    master_df = load_day_master(sel_date)
                    if master_df.empty:
                        st.info("이 날짜의 운전데이터 파일(master.csv)이 없습니다.")
                    else:
                        seg_master = master_df[(master_df["Timestamp"] >= s_t) & (master_df["Timestamp"] <= e_t)]
                        if seg_master.empty:
                            st.info("이 구간에 해당하는 운전데이터가 없습니다(자정 경계를 넘는 구간일 수 있어 다음/이전 날짜 파일이 필요할 수 있음).")
                        else:
                            if s_t < master_df["Timestamp"].min() or e_t > master_df["Timestamp"].max():
                                st.caption("⚠️ 요청한 ±30분 범위 중 일부가 이 날짜 파일 밖이라 표시 범위가 잘렸을 수 있습니다(자정 경계 구간).")
                            chart_tags = startup_mod.GT_TAGS if sel_prefix == "GT" else startup_mod.ST_TAGS
                            chart_title = f"{sel_prefix} {state_ko} — {seg['Start_Time'].strftime('%m/%d %H:%M')}~{seg['End_Time'].strftime('%H:%M')}"
                            fig = startup_mod.build_chart_figure(seg_master, chart_tags, chart_title)
                            st.plotly_chart(fig, width='stretch')

# ------------------------------------------
# 탭4. 미확인 백로그
# ------------------------------------------
with tab_backlog:
    sub_pending, sub_action, sub_master = st.tabs(["📋 미확인 알람이벤트", "🔧 조치 현황", "🗂️ 전체 명부 관리"])

    # --- 미확인: Class=알람이벤트 & Status=미확인 (아직 아무도 안 본 것) ---
    with sub_pending:
        st.subheader("미확인 알람이벤트 (조치시급도 등급 우선순위)")
        st.caption("한 번도 검토되지 않은 알람이벤트 — 검토 후 아래에서 분류하면 이 목록에서 빠지고 정상이벤트 또는 조치추적 대상으로 넘어갑니다.")

        only_urgent = st.checkbox("1·2등급(즉시·신속)만 보기", value=False)
        prefix_pick = st.radio("터빈", ["GT", "ST"], horizontal=True, key="backlog_prefix")
        unconfirmed = get_unconfirmed_with_urgency(prefix_pick)
        if unconfirmed.empty:
            st.success("미확인 알람이벤트 없음(전부 트리아지 완료)")
        else:
            show_df = unconfirmed[unconfirmed["Urgency_Rank"] <= 2] if only_urgent else unconfirmed
            show_df = show_df.reset_index(drop=True)
            cols = [c for c in ["Urgency_Label", "Tag", "Description", "Date_Added"] if c in show_df.columns]
            pending_table = st.dataframe(
                show_df[cols], width='stretch', hide_index=True, height=400,
                on_select="rerun", selection_mode="multi-row", key=selectable_table_key("pending_table"),
            )
            download_csv_button(show_df[cols], f"{prefix_pick}_미확인_알람이벤트.csv", key="dl_pending")

            st.markdown("**검토 결과 등록**")
            selected_rows = pending_table.selection.rows if pending_table and pending_table.selection else []
            if not selected_rows:
                st.info("👆 위 표에서 태그 행의 체크박스를 클릭해 선택하세요(여러 행 선택 시 같은 처리를 한 번에 적용합니다).")
            else:
                reg_tags = show_df.iloc[selected_rows]["Tag"].tolist()
                if len(reg_tags) == 1:
                    st.markdown(f"선택된 태그: **`{reg_tags[0]}`**")
                else:
                    st.markdown(f"선택된 태그 **{len(reg_tags)}개**: {', '.join(f'`{t}`' for t in reg_tags)}")

                rc2, rc3 = st.columns([2, 3])
                reg_action = rc2.selectbox("처리", list(REGISTER_ACTIONS.keys()), key="reg_action",
                                            help="'정상이벤트로 전환'을 고르면 애초에 정상 상태표시/조작 신호였다는 뜻 — 앞으로 절대 불청객으로 안 뜹니다. "
                                                 "'예정'은 인지만 하고 매일 다시 볼 필요 없음, '추적관찰'은 중요해서 매일 계속 지켜봐야 함(관리대상에 계속 남음).")
                reg_note = rc3.text_input("비고", key="reg_note")
                btn_label = f"➕ {prefix_pick} 반영" if len(reg_tags) == 1 else f"➕ {prefix_pick} {len(reg_tags)}개 일괄 반영"
                if st.button(btn_label, key="reg_btn"):
                    descriptions = dict(zip(show_df["Tag"], show_df["Description"]))
                    n = register_or_convert(prefix_pick, reg_tags, descriptions, reg_action, reg_note)
                    st.success(f"{n}개 태그 -> {reg_action} 반영 완료")
                    bump_table_version("pending_table")
                    clear_all_cache()
                    st.rerun()

        st.divider()
        st.markdown("**신규 알람이벤트 재스캔** — `2_classify_alarms.py`를 전체 재실행합니다(전체기간 재스캔 + 재발감지, 수 분 소요될 수 있음).")
        if st.button("🔄 2_classify_alarms.py 재실행"):
            with st.spinner("전체기간 재스캔 중..."):
                result = run_script("2_classify_alarms.py")
            st.code(result.stdout[-4000:] + result.stderr[-2000:], language="text")
            clear_all_cache()

    # --- 조치 현황: 알람이벤트 중 예정/진행중/추적관찰/재발/완료 추적 ---
    with sub_action:
        st.subheader("조치 현황 — 예정/진행중/추적관찰/재발/완료 추적")
        st.caption("예정·진행중·추적관찰·재발 상태는 실제 설비 조치가 아직 안 끝난 것 — 완료되면 아래에서 완료 처리하세요. "
                   "예정=인지만 하고 아직 착수 전(매일 다시 볼 필요 없음), 진행중=실제 작업/개선 시행 중, "
                   "추적관찰=중요해서 매일 계속 지켜봐야 함(알람이벤트 조회의 관리대상에도 계속 남음), 재발은 완료됐던 게 다시 발생한 것입니다.")
        acol1, acol2 = st.columns(2)
        for prefix, col in [("GT", acol1), ("ST", acol2)]:
            with col:
                st.markdown(f"### {prefix}")
                classification = load_classification(prefix)
                alarm_rows = classification[classification["Class"] == "알람이벤트"]

                status_counts = alarm_rows["Status"].value_counts()
                status_order = ["미확인", "예정", "진행중", "추적관찰", "완료", "부분완료", "재발"]
                scol = st.columns(len(status_order))
                for sc, status in zip(scol, status_order):
                    sc.metric(status, int(status_counts.get(status, 0)))

                active = alarm_rows[alarm_rows["Status"].isin(["예정", "진행중", "추적관찰", "재발"])].copy()
                if active.empty:
                    st.success("예정/진행중/추적관찰/재발 항목 없음")
                else:
                    active["경과일"] = (demo_today() - pd.to_datetime(active["Date_Added"], errors="coerce")).dt.days
                    active = active.sort_values(["Status", "경과일"], ascending=[True, False])
                    active["표시"] = active["Status"].map({"재발": "🔁 재발", "진행중": "🔧 진행중", "예정": "📅 예정", "추적관찰": "👁️ 추적관찰"})
                    st.dataframe(active[["표시", "Tag", "Date_Added", "경과일", "Note"]],
                                 width='stretch', hide_index=True)
                    download_csv_button(active[["표시", "Tag", "Date_Added", "경과일", "Note"]],
                                         f"{prefix}_조치현황.csv", key=f"dl_active_{prefix}")

                    rc1, rc2, rc3 = st.columns([2, 3, 1])
                    done_tag = rc1.selectbox("완료 처리할 태그", active["Tag"].tolist(), key=f"done_tag_{prefix}")
                    done_note = rc2.text_input("완료 비고 (예: 원인/조치 내용)", key=f"done_note_{prefix}")
                    if rc3.button("✅ 완료 처리", key=f"done_btn_{prefix}"):
                        mark_resolved(prefix, done_tag, done_note)
                        st.success(f"{done_tag} 완료 처리됨")
                        clear_all_cache()
                        st.rerun()

                done_n = int((alarm_rows["Status"] == "완료").sum())
                with st.expander(f"{prefix} 완료 이력 ({done_n}건)"):
                    done_df = alarm_rows[alarm_rows["Status"] == "완료"].sort_values("Date_Resolved", ascending=False)
                    st.dataframe(done_df[["Tag", "Date_Added", "Date_Resolved", "Note"]],
                                 width='stretch', hide_index=True)
                    download_csv_button(done_df[["Tag", "Date_Added", "Date_Resolved", "Note"]],
                                         f"{prefix}_완료이력.csv", key=f"dl_done_{prefix}")

                corr_rules = load_correlation_rules(prefix)

                partial_n = int((alarm_rows["Status"] == "부분완료").sum())
                with st.expander(f"{prefix} 부분완료 — 조건부 정상 항목 ({partial_n}건)"):
                    st.caption("등록된 원인태그·시간창(아래 상관조건 규칙) 안에서 발생할 때만 정상으로 보는 항목들. "
                               "그 조건 밖에서 단독 발생하면 자동으로 재발로 전환되어 위 '조치 현황'에 다시 노출됩니다.")
                    if partial_n == 0:
                        st.info("등록된 부분완료 항목 없음")
                    else:
                        partial_df = alarm_rows[alarm_rows["Status"] == "부분완료"].sort_values("Date_Resolved", ascending=False)
                        st.dataframe(partial_df[["Tag", "Date_Added", "Date_Resolved", "Note"]],
                                     width='stretch', hide_index=True)
                        download_csv_button(partial_df[["Tag", "Date_Added", "Date_Resolved", "Note"]],
                                             f"{prefix}_부분완료.csv", key=f"dl_partial_{prefix}")
                        if not corr_rules.empty:
                            related_rules = corr_rules[corr_rules["Tag"].isin(partial_df["Tag"])]
                            if not related_rules.empty:
                                st.markdown("**적용 중인 상관조건**")
                                st.dataframe(related_rules, width='stretch', hide_index=True)

                with st.expander(f"{prefix} 상관조건 규칙 전체 ({len(corr_rules)}건) — 조건부(부분완료) 판단 기준"):
                    st.caption(f"`{prefix}_Correlation_Rules.csv`를 직접 편집해서 관리하세요. "
                               "부분완료 처리된 알람이벤트가 여기 등록된 원인태그와 시간창 내에 함께 발생하면 재발 처리 없이 부분완료 유지됩니다.")
                    if corr_rules.empty:
                        st.info("등록된 규칙 없음")
                    else:
                        st.dataframe(corr_rules, width='stretch', hide_index=True)

    # --- 전체 명부 관리: 이미 확정된 것도 포함해서 정상<->알람 자유롭게 재분류 ---
    with sub_master:
        st.subheader("전체 명부 관리 — 정상이벤트 ⇄ 알람이벤트 재분류")
        st.caption("미확인 상태가 아니어도(이미 정상/예정/진행중/추적관찰/완료/부분완료/재발로 확정된 것도) 잘못 분류된 게 있으면 여기서 바로잡을 수 있습니다.")

        ccol1, ccol2, ccol3, ccol4 = st.columns(4)
        for prefix, ncol, acol in [("GT", ccol1, ccol2), ("ST", ccol3, ccol4)]:
            cdf = load_classification(prefix)
            ncol.metric(f"{prefix} 정상이벤트", int((cdf["Class"] == "정상이벤트").sum()))
            acol.metric(f"{prefix} 알람이벤트", int((cdf["Class"] == "알람이벤트").sum()))

        mcol1, mcol2 = st.columns([1, 3])
        master_prefix = mcol1.radio("터빈", ["GT", "ST"], horizontal=True, key="master_prefix")
        master_search = mcol2.text_input("태그/설명 검색", key="master_search")

        master_df = load_classification(master_prefix)
        mfcol1, mfcol2 = st.columns(2)
        class_filter = mfcol1.multiselect("Class 필터", ["정상이벤트", "알람이벤트"], default=["정상이벤트", "알람이벤트"], key="master_class_filter")
        if "알람이벤트" in class_filter:
            status_filter = mfcol2.multiselect("Status 필터", ALARM_STATUS_OPTIONS, default=ALARM_STATUS_OPTIONS, key="master_status_filter")
        else:
            status_filter = ALARM_STATUS_OPTIONS  # 알람이벤트가 필터에 없으니 이 값은 실제로 안 쓰임
            mfcol2.caption("정상이벤트만 선택됨 — Status 없음")

        show_master = master_df[master_df["Class"].isin(class_filter)]
        show_master = show_master[(show_master["Class"] == "정상이벤트") | (show_master["Status"].isin(status_filter))]
        if master_search:
            show_master = show_master[show_master["Tag"].str.contains(master_search, case=False, na=False) |
                                       show_master["Description"].astype(str).str.contains(master_search, case=False, na=False)]
        show_master = show_master.reset_index(drop=True)
        st.caption(f"{len(show_master)}개 태그 (전체 {len(master_df)}개 중) — 아래 표에서 태그 왼쪽 체크박스를 눌러 선택하세요(여러 개 선택 가능).")
        master_show_cols = ["Tag", "Description", "Class", "Status", "Date_Added", "Date_Resolved", "Note"]
        table_event = st.dataframe(
            show_master[master_show_cols],
            width='stretch', hide_index=True, height=350,
            on_select="rerun", selection_mode="multi-row", key=selectable_table_key("master_table"),
        )
        download_csv_button(show_master[master_show_cols], f"{master_prefix}_전체명부.csv", key="dl_master")

        st.markdown("**재분류**")
        if show_master.empty:
            st.info("필터 결과가 없습니다.")
        else:
            # 별도 선택박스로 동기화하는 대신, 표 선택 자체를 그대로 재분류 대상으로 씀
            # (selectbox와 동기화하는 방식은 session_state/key 타이밍 문제로 계속 안 맞았음 —
            # 아예 표 선택 하나만 소스로 두면 그 문제 자체가 없어짐).
            selected_rows = table_event.selection.rows if table_event and table_event.selection else []
            if not selected_rows:
                st.info("👆 위 표에서 태그 행의 체크박스를 클릭해 선택하세요(여러 행 선택 시 한 번에 같은 Class/Status로 재분류됩니다).")
            else:
                rt_tags = show_master.iloc[selected_rows]["Tag"].tolist()
                if len(rt_tags) == 1:
                    cur_row = master_df[master_df["Tag"] == rt_tags[0]].iloc[0]
                    st.markdown(f"선택된 태그: **`{rt_tags[0]}`**  (현재: {cur_row['Class']} / {clean_str(cur_row['Status']) or '-'})")
                else:
                    cur_rows = master_df[master_df["Tag"].isin(rt_tags)]
                    st.markdown(f"선택된 태그 **{len(rt_tags)}개**:")
                    st.dataframe(cur_rows[["Tag", "Class", "Status"]], width='stretch', hide_index=True, height=min(38 * len(rt_tags) + 38, 250))

                rc2, rc3 = st.columns([2, 2])
                rt_class = rc2.radio("새 Class", ["정상이벤트", "알람이벤트"], key="reclass_class", horizontal=True)
                rt_status = rc2.selectbox("새 Status(알람이벤트일 때만)", ALARM_STATUS_OPTIONS, key="reclass_status",
                                           disabled=(rt_class == "정상이벤트"))
                rt_note = rc3.text_input("재분류 사유", key="reclass_note")
                btn_label = f"🔄 {master_prefix} 재분류 적용" if len(rt_tags) == 1 else f"🔄 {master_prefix} {len(rt_tags)}개 태그 일괄 재분류 적용"
                if rc3.button(btn_label, key="reclass_btn"):
                    n = reclassify_events(master_prefix, rt_tags, rt_class, rt_status, rt_note)
                    st.success(f"{n}개 태그 -> {rt_class}{'/' + rt_status if rt_class == '알람이벤트' else ''} 반영 완료")
                    bump_table_version("master_table")
                    clear_all_cache()
                    st.rerun()

# ------------------------------------------
# 탭5. 사이클 분석 보고서
# ------------------------------------------
with tab_reports:
    st.subheader("기동~정지 사이클 분석 보고서")

    data_gaps = check_data_gap()
    st.markdown("**데이터 보유 현황** (운전데이터 / GT 알람 / ST 알람)")
    render_data_gap_widget(data_gaps, st.columns(3))

    def _run_report_script():
        with st.spinner("사이클 분석 보고서 생성 중... (차트/AI 브리핑 포함, 수 분 소요될 수 있습니다)"):
            result = run_script("5_generate_cycle_report.py")
        st.code(result.stdout[-6000:] + result.stderr[-3000:], language="text")
        clear_all_cache()

    def _report_file_path(row) -> Path | None:
        path_str = clean_str(row.get("Report_Path")) or clean_str(row.get("Progress_Path"))
        if not path_str:
            return None
        p = Path(path_str)
        return p if p.is_absolute() else PROJECT_ROOT / p

    registry = load_cycle_registry()
    if registry.empty:
        st.info("Cycle_Registry.csv가 없습니다 — 먼저 리포트를 생성하세요.")
    else:
        show_reg = registry.sort_values("Cycle_ID", ascending=False).reset_index(drop=True).copy()
        show_reg["보고서"] = show_reg.apply(
            lambda r: "✅ 확정" if clean_str(r.get("Report_Path")) else ("🔄 진행중" if clean_str(r.get("Progress_Path")) else "❌ 없음"), axis=1)
        if "Force_Closed" in show_reg.columns:
            show_reg["보고서"] = show_reg.apply(
                lambda r: r["보고서"] + " (🔴 임의종료)" if str(r.get("Force_Closed", "")).strip().lower() == "true" else r["보고서"], axis=1)

        def _ai_status(r):
            p = _report_file_path(r)
            if p is None or not p.exists():
                return "—"
            return "⚠️ AI 오류" if report_has_ai_error(str(p), p.stat().st_mtime) else "✅ 정상"
        show_reg["AI상태"] = show_reg.apply(_ai_status, axis=1)
        reg_show_cols = ["Cycle_ID", "Start_Date", "Start_Time", "End_Date", "End_Time", "Status", "보고서", "AI상태"]

        # 표 위젯을 그리기 전에, 직전 런에서 남아있는 선택 상태를 같은 key로 먼저 읽어서 상단에
        # 경고/버튼을 보여준다 — 위젯이 인스턴스화된 뒤 session_state를 "쓰면" StreamlitAPIException이
        # 나지만 "읽기"는 인스턴스화 전이라도 안전하다.
        reg_table_name = "cycle_registry_table"
        reg_table_key = selectable_table_key(reg_table_name)
        prior_state = st.session_state.get(reg_table_key)
        selected_idx = list(prior_state.selection.rows) if prior_state is not None else []
        sel_df = show_reg.iloc[selected_idx]
        selected_ids = sel_df["Cycle_ID"].tolist()

        st.markdown("**선택한 사이클 처리**")
        if not selected_ids:
            st.info("👇 아래 표에서 체크박스로 사이클을 선택하면 여기에 상태와 실행 버튼이 표시됩니다.")
        else:
            id_list = ", ".join(f"#{c}" for c in sorted(selected_ids, reverse=True))
            err_ids = sel_df[sel_df["AI상태"] == "⚠️ AI 오류"]["Cycle_ID"].tolist()
            if err_ids:
                err_list = ", ".join(f"#{c}" for c in sorted(err_ids, reverse=True))
                st.warning(f"선택 {len(selected_ids)}개: {id_list}\n\n⚠️ 이 중 AI 브리핑 생성 실패: {err_list} — 갱신 대상으로 적합합니다.")
            else:
                st.info(f"선택 {len(selected_ids)}개: {id_list}")

        gen_col, upd_col = st.columns(2)
        with gen_col:
            st.caption("**생성** — 아직 리포트가 없는 사이클(신규 closed 확정보고서 + 진행중 open 리포트)을 새로 만듭니다. 선택 여부와 무관하게 항상 동일 동작.")
            ai_on = common.ai_enabled()
            gen_confirm = st.checkbox("API 비용 발생 확인(생성)", key="confirm_gen_cost") if ai_on else True
            gen_clicked = st.button("🆕 생성 실행", disabled=not gen_confirm, key="gen_btn")
        with upd_col:
            st.caption("**갱신** — 위에서 선택한 사이클의 리포트를 지우고 강제로 다시 만듭니다(AI 오류 재시도 등).")
            upd_confirm = (st.checkbox("API 비용 발생 확인(갱신)", key="confirm_upd_cost", disabled=not selected_ids)
                           if ai_on else True)
            upd_label = f"🔄 선택 {len(selected_ids)}개 갱신 실행" if selected_ids else "🔄 갱신 실행"
            upd_clicked = st.button(upd_label, disabled=(not selected_ids or not upd_confirm), key="upd_btn")

        open_cycles_now = registry[registry["Status"] == "open"]
        gap_affects_open = any(info["missing"] for info in data_gaps.values()) and not open_cycles_now.empty

        if gen_clicked:
            if gap_affects_open:
                st.session_state["_pending_gap_decision"] = True
                st.rerun()
            else:
                _run_report_script()

        if upd_clicked:
            for cid in selected_ids:
                clear_report_path_for_cycle(cid)
            bump_table_version(reg_table_name)
            clear_all_cache()
            _run_report_script()

        if st.session_state.get("_pending_gap_decision"):
            cyc_ids = ", ".join(str(c) for c in open_cycles_now["Cycle_ID"])
            st.error(f"⚠️ 진행중 사이클 {cyc_ids}이(가) 데이터 공백 때문에 계속 종료되지 않고 있습니다. 어떻게 하시겠습니까?")
            gcol1, gcol2 = st.columns(2)
            with gcol1:
                st.markdown("**🔴 지금 임의종료**")
                force_note = st.text_input("임의종료 사유", value="데이터 공백으로 인한 수동 종료", key="force_close_note")
                force_confirm = st.checkbox("정상 정지 절차 확인 없이 종료함을 확인합니다", key="force_close_confirm")
                if st.button("🔴 임의종료 후 리포트 생성", disabled=not force_confirm, key="force_close_btn"):
                    for cid in open_cycles_now["Cycle_ID"]:
                        force_close_cycle(cid, force_note)
                    st.session_state["_pending_gap_decision"] = False
                    clear_all_cache()
                    _run_report_script()
            with gcol2:
                st.markdown("**⏳ 데이터 입력 예정**")
                st.caption("사이클은 그대로 진행중으로 두고, 나중에 데이터가 들어오면 이어서 처리합니다. 지금은 이 경고를 넘기고 진행만 합니다.")
                if st.button("⏳ 그대로 진행 — 리포트 생성", key="wait_data_btn"):
                    st.session_state["_pending_gap_decision"] = False
                    _run_report_script()

        st.divider()
        st.dataframe(
            show_reg[reg_show_cols], width='stretch', hide_index=True,
            on_select="rerun", selection_mode="multi-row", key=reg_table_key,
        )
        download_csv_button(show_reg[reg_show_cols], "Cycle_Registry.csv", key="dl_registry")

        st.divider()
        st.markdown("**리포트 열기**")
        oc1, oc2, oc3 = st.columns([1, 2, 3], vertical_alignment="bottom")
        oc1.markdown("Cycle 선택")
        sel_cycle = oc2.selectbox("Cycle 선택", show_reg["Cycle_ID"].tolist(), label_visibility="collapsed")
        row = registry[registry["Cycle_ID"] == sel_cycle].iloc[0]
        report_path = clean_str(row.get("Report_Path"))
        progress_path = clean_str(row.get("Progress_Path"))
        path_str = report_path or progress_path
        report_p = None
        with oc3:
            if not path_str:
                st.info("아직 생성된 리포트가 없습니다.")
            else:
                p = Path(path_str)
                if not p.is_absolute():
                    p = PROJECT_ROOT / p
                label = "확정보고서" if report_path else "진행중 리포트"
                if not p.exists():
                    st.error(f"파일이 없습니다: {p}")
                else:
                    # 로컬 파일 열기(os.startfile, file:// 링크)는 브라우저/OS 정책에 따라 막히므로,
                    # Streamlit 연결로 파일을 직접 내려보내는 다운로드 버튼 + 페이지 내 임베드를 쓴다.
                    report_p = p
                    # 다운로드는 이 파일 하나만 받아지므로, 상대링크로 형제 파일을 참조하는 일반판은 폴더 밖으로
                    # 옮기면 알람/챠트 링크가 깨진다. 5_generate_cycle_report.py가 모든 형제 파일을 Base64로 내장한
                    # "_Standalone.html"을 같이 만들어 두므로, 있으면 그걸 우선 다운로드시킨다.
                    standalone_p = p.with_name(p.stem + "_Standalone.html")
                    if standalone_p.exists():
                        dl_p, dl_label = standalone_p, f"{label} 다운로드 (독립실행형, Cycle {sel_cycle})"
                    else:
                        dl_p, dl_label = p, f"{label} 다운로드 (Cycle {sel_cycle})"
                        if not report_path:
                            st.caption("⚠️ 진행중 리포트는 알람/챠트 링크가 폴더 구조에 의존합니다 — "
                                       "다른 위치로 옮기면 안 열릴 수 있습니다. 사이클이 확정되면 "
                                       "독립실행형(Standalone) 버전이 자동으로 함께 생성됩니다.")
                    st.download_button(
                        f"📥 {dl_label}", data=dl_p.read_bytes(),
                        file_name=dl_p.name, mime="text/html", key="dl_cycle_report",
                    )
        if report_p is not None:
            with st.expander(f"📖 {label} 바로 보기 (Cycle {sel_cycle})", expanded=False):
                # st.iframe(Path)는 파일 내용을 srcdoc으로 통째로 삽입해서 리포트 안의 상대링크가 깨진다.
                # 그래서 mirror_report_assets()로 필요한 파일만 static/output/ 아래 복사해 실제 파일 경로로
                # 서빙한다(Streamlit 정적 서빙은 정적 폴더 바깥을 가리키는 링크를 거부함).
                base_name = f"Cycle{sel_cycle:03d}" if report_path else f"Cycle{sel_cycle:03d}_진행중"
                mirror_report_assets(base_name)
                static_url = "/app/static/output/reports/" + report_p.name
                st.iframe(static_url, height=800)

            if report_has_ai_error(str(report_p), report_p.stat().st_mtime):
                st.warning("⚠️ 이 리포트는 AI 브리핑 생성에 실패한 상태입니다 — 위 표에서 이 사이클을 체크하고 "
                           "**갱신 실행**을 누르면 다시 만들 수 있습니다.")
