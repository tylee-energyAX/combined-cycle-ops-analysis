"""
공통 설정·속성 로더 (모든 스크립트와 대시보드가 함께 쓴다)

[목적]
  - 컬럼 이름, 판정 기준값, 차트 태그, 보고서 문구 같은 '바뀔 수 있는 값'을 코드에 직접 적지 않고
    config/settings.yaml, config/thresholds.yaml 에서 읽는다.
  - 태그의 역할(기동 기준 신호, 차단기 신호, 트립 신호 등)과 심각도 등급은 태그 이름의 낱말로 추측하지 않고
    data/reference/tag_attributes.csv 의 칸을 읽어서 판단한다.
  - 사람이 관리하는 기준 파일(분류 명부·상관조건·기준 순서·타이밍 기준)은 data/seed/ 에 원본이 있고,
    처음 실행할 때 output/analysis/alarms/ 로 복사해서 쓴다(이후로는 복사본이 갱신된다).
"""
from __future__ import annotations

import shutil
from functools import lru_cache
from pathlib import Path

import pandas as pd
import yaml

PROJECT_ROOT = Path(__file__).resolve().parent.parent
CONFIG_FILE = PROJECT_ROOT / "config" / "settings.yaml"
THRESHOLD_FILE = PROJECT_ROOT / "config" / "thresholds.yaml"
REFERENCE_DIR = PROJECT_ROOT / "data" / "reference"
SEED_DIR = PROJECT_ROOT / "data" / "seed"
ALARM_CONFIG_DIR = PROJECT_ROOT / "output" / "analysis" / "alarms"

SEED_FILES = [f"{p}_{name}.csv" for p in ("GT", "ST")
              for name in ("Event_Classification", "Correlation_Rules", "Golden_Standard_Sequence_final", "Timing_Checkpoints")]

# 조치시급도 등급(1이 가장 급함) → 화면 표시
URGENCY_LABEL = {1: "🔴 1등급(즉시)", 2: "🟠 2등급(신속)", 3: "🟡 3등급(조속)", 4: "⚪ 4등급(여유)"}
URGENCY_UNKNOWN_LABEL = "⚫ 등급 미지정"
URGENCY_TO_SEVERITY = {1: "High", 2: "High", 3: "Medium", 4: "Low"}


# ------------------------------------------------------------------
# 1. 설정 파일
# ------------------------------------------------------------------
@lru_cache(maxsize=1)
def settings() -> dict:
    cfg = yaml.safe_load(CONFIG_FILE.read_text(encoding="utf-8")) or {}
    if THRESHOLD_FILE.exists():
        cfg.update(yaml.safe_load(THRESHOLD_FILE.read_text(encoding="utf-8")) or {})
    return cfg


def column(role: str) -> str:
    """역할 이름(gt_output 등) → 운전데이터 컬럼 이름. 이미 컬럼 이름이면 그대로 돌려준다."""
    return settings()["columns"].get(role, role)


def threshold(name: str) -> float:
    return float(settings()["thresholds"][name])


def chart_tags(turbine: str) -> dict:
    return dict(settings()["chart_tags"][turbine])


def stuck_check_columns() -> list[str]:
    return [column(c) for c in settings()["stuck_check"]["columns"]]


def output_band_size(turbine: str) -> float:
    return float(settings().get("output_band_size_pct", {}).get(turbine, 10.0))


def _compare(series: pd.Series, op: str, value: float) -> pd.Series:
    return {">": series > value, ">=": series >= value, "<": series < value, "<=": series <= value}[op]


def milestone_specs(turbine: str, kind: str) -> list[tuple]:
    """마일스톤 정의 → (이름, 방식, 컬럼, 목표값, 조건함수) 목록. kind = 'startup' | 'shutdown'."""
    specs = []
    for item in settings()["milestones"][turbine][kind]:
        cond = None
        if item.get("when"):
            rules = [(column(c), op, float(v)) for c, op, v in item["when"]]

            def cond(d, rules=rules):
                mask = pd.Series(True, index=d.index)
                for c, op, v in rules:
                    mask &= _compare(d[c], op, v)
                return mask
        target = item.get("target")
        specs.append((item["label"], item["mode"], column(item["col"]), None if target is None else float(target), cond))
    return specs


def today() -> pd.Timestamp:
    """시연용 '오늘'(settings.yaml의 demo.today). 비어 있으면 실제 오늘."""
    value = str(settings().get("demo", {}).get("today") or "").strip()
    return pd.Timestamp(value).normalize() if value else pd.Timestamp.now().normalize()


def today_str() -> str:
    return today().strftime("%Y-%m-%d")


def report_setting(key: str, default=None):
    return settings().get("report", {}).get(key, default)


def ai_enabled() -> bool:
    return bool(settings().get("ai", {}).get("enabled", False))


# ------------------------------------------------------------------
# 2. 태그 속성표 (이름 대신 이 칸으로 역할·심각도를 판단)
# ------------------------------------------------------------------
@lru_cache(maxsize=1)
def tag_attributes() -> pd.DataFrame:
    path = REFERENCE_DIR / "tag_attributes.csv"
    if not path.exists():
        return pd.DataFrame(columns=["Tag", "Description", "System", "Urgency_Rank", "Base_Severity", "Roles",
                                     "Trip_Cause_Label", "Trip_Cause_Order", "Desc_Mentions_Trip"])
    df = pd.read_csv(path, dtype=str, encoding="utf-8-sig").fillna("")
    df["Tag"] = df["Tag"].str.strip()
    return df


def tags_with_role(role: str, system: str | None = None) -> set:
    df = tag_attributes()
    if system:
        df = df[df["System"] == system]
    return set(df.loc[df["Roles"].str.split(";").apply(lambda r: role in r), "Tag"])


def role_tag(role: str) -> str:
    """역할이 하나뿐인 기준 신호(기동 개시, 차단기 등)의 태그 이름."""
    tags = sorted(tags_with_role(role))
    return tags[0] if tags else ""


def trip_cause_tags(system: str) -> list[tuple[str, str]]:
    """세부 트립 원인 신호 목록 [(태그, 원인 설명)] — 우선순위 순."""
    df = tag_attributes()
    df = df[(df["System"] == system) & (df["Trip_Cause_Label"] != "")].drop_duplicates("Tag")
    df = df.assign(_o=pd.to_numeric(df["Trip_Cause_Order"], errors="coerce")).sort_values("_o")
    return list(zip(df["Tag"], df["Trip_Cause_Label"]))


@lru_cache(maxsize=1)
def trip_description_pairs() -> frozenset:
    """설명에 '트립'이 언급된 (태그, 설명) 쌍 — 트립 근거가 약할 때의 보조 확인용."""
    df = tag_attributes()
    df = df[df["Desc_Mentions_Trip"] == "Y"]
    return frozenset(zip(df["Tag"], df["Description"]))


def load_alarm_guide() -> dict:
    """직접 작성한 예시 원인·조치 안내 (data/reference/alarm_guide_examples.csv)."""
    path = REFERENCE_DIR / "alarm_guide_examples.csv"
    if not path.exists():
        return {}
    df = pd.read_csv(path, dtype=str, encoding="utf-8-sig").fillna("")
    return {r["Tag"].strip(): {"cause": r["Potential_Cause"], "action": r["Operator_Action"]} for _, r in df.iterrows()}


def load_tag_info() -> dict:
    """태그별 진단 정보 사전 — 7단계 걸러내기·미확인 우선순위에서 사용.
    {태그: {"urgency_rank": int|None, "severity_by_desc": {설명: 등급}, "base_severity": 등급, "cause": .., "action": ..}}"""
    info = {}
    for _, r in tag_attributes().iterrows():
        d = info.setdefault(r["Tag"], {"urgency_rank": None, "severity_by_desc": {}, "base_severity": r["Base_Severity"]})
        rank = pd.to_numeric(r["Urgency_Rank"], errors="coerce")
        if pd.notna(rank):
            d["urgency_rank"] = int(rank)
        d["severity_by_desc"][r["Description"]] = r["Base_Severity"]
    for tag, g in load_alarm_guide().items():
        info.setdefault(tag, {"urgency_rank": None, "severity_by_desc": {}, "base_severity": "Low"}).update(g)
    return info


# ------------------------------------------------------------------
# 3. 기준 파일 준비 (data/seed → output/analysis/alarms)
# ------------------------------------------------------------------
def ensure_seed_files() -> None:
    """사람이 관리하는 기준 파일이 output/analysis/alarms/에 아직 없으면 data/seed/에서 복사한다.
    이미 있으면 절대 덮어쓰지 않는다(사용자가 대시보드에서 바꾼 분류 결과를 보존)."""
    ALARM_CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    for name in SEED_FILES:
        src, dst = SEED_DIR / name, ALARM_CONFIG_DIR / name
        if src.exists() and not dst.exists():
            shutil.copy2(src, dst)
