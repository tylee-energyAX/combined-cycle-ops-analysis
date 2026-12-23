from __future__ import annotations
from pathlib import Path
import sys
import re
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common

# ==========================================
# 1. Column Definition
# ==========================================
EXACT_COLUMNS = [
    "Device Time ( Local Time )", 
    "Device Name", 
    "Alarm Class", 
    "Alarm State", 
    "Variable Name", 
    "Description", 
    "Severity"
]

RENAME_COLUMNS = {
    "Device Time ( Local Time )": "Timestamp",
    "Device Name": "Device",
    "Alarm Class": "Class",
    "Alarm State": "State",
    "Variable Name": "Tag",
    "Description": "Description",
    "Severity": "Severity"
}

# ==========================================
# 2. State Normalization
# ==========================================
def normalize_alarm_state(state: str) -> str:
    """불규칙한 알람 상태값을 ALARMED 또는 NORMAL로 통일합니다."""
    if pd.isna(state):
        return "UNKNOWN"
    
    state_upper = str(state).strip().upper()
    
    alarm_keywords = ["동작", "ALARMED", "ALM", "ACTIVE", "HIGH", "HI", "HI HI", "LOW", "TRIP", "1", "ALARM"]
    if any(k == state_upper for k in alarm_keywords):
        return "ALARMED"
        
    normal_keywords = ["복귀", "NORMAL", "NORM", "INACTIVE", "OK", "RESET", "0", "CLEAR", "CLEARED"]
    if any(k == state_upper for k in normal_keywords):
        return "NORMAL"
        
    return state_upper

# ==========================================
# 3. Main Processing Logic
# ==========================================
def process_alarm_file(file_path: Path, processed_dir: Path):
    # 파일명에서 타입(GT/ST)과 날짜(YYMMDD) 추출
    # 예: "GT Alarm 310215_0000 ~ 0216_0000.csv" -> type_str: "GT", date_str: "310215"
    match = re.search(r'(GT|ST)\s*Alarm\s*(\d{6})', file_path.name, re.IGNORECASE)
    if not match:
        print(f"⏭️ [SKIP] 파일명 형식 불일치 (GT/ST Alarm YYMMDD 필요): {file_path.name}")
        return
        
    type_str = match.group(1).upper()
    date_str = match.group(2)
    
    # 깔끔한 새 파일명 정의 및 기존 처리 여부 검사
    new_filename = f"{type_str}_Alarm_{date_str}_processed.csv"
    output_path = processed_dir / new_filename
    
    if output_path.exists():
        print(f"⏭️ [SKIP] 이미 전처리된 파일입니다: {new_filename}")
        return

    print(f"⏳ [처리중] {file_path.name} -> {new_filename}")
    
    try:
        try:
            raw_df = pd.read_csv(file_path, encoding='utf-8', low_memory=False)
        except UnicodeDecodeError:
            raw_df = pd.read_csv(file_path, encoding='cp949', low_memory=False)
        except pd.errors.ParserError as pe:
            # 원본에 깨진 줄(중간에 끊긴 줄 등)이 섞인 경우 그 줄만 건너뛰고 나머지는 살린다.
            raw_df = pd.read_csv(file_path, encoding='utf-8', engine='python', on_bad_lines='skip')
            print(f"   ⚠️ 원본 파일에 깨진 줄이 있어 그 줄을 건너뛰고 읽었습니다: {str(pe)[:80]}")
    except Exception as e:
        print(f"   ❌ 파일 읽기 오류: {e}")
        return

    # 1. 컬럼 추출 및 이름 변경
    available_cols = [col for col in EXACT_COLUMNS if col in raw_df.columns]
    df = raw_df[available_cols].copy()
    df.rename(columns=RENAME_COLUMNS, inplace=True)
    
    # 2. Timestamp 형변환 및 정렬
    if "Timestamp" in df.columns:
        df["Timestamp"] = pd.to_datetime(df["Timestamp"], errors='coerce')
        df = df.dropna(subset=["Timestamp"]).sort_values(by="Timestamp").reset_index(drop=True)
        
        # [검증 로직 1] 파일명 날짜 vs 데이터 실제 날짜 비교
        if not df.empty:
            min_date_str = df["Timestamp"].min().strftime('%y%m%d')
            if min_date_str != date_str:
                print(f"   ⚠️ 경고: 파일명 날짜({date_str})와 데이터 실제 시작일({min_date_str})이 다릅니다.")
        
    # 3. State 정규화
    if "State" in df.columns:
        df["State"] = df["State"].apply(normalize_alarm_state)

    # 4. Device 검증 — 설정 파일(alarm_devices)에 없는 장치 이름이 나오면 경고만 남긴다
    if "Device" in df.columns:
        unique_devices = set(df["Device"].dropna().unique())
        expected_devices = set(common.settings().get("alarm_devices", {}).get(type_str, []))
        unexpected = unique_devices - expected_devices
        if expected_devices and unexpected:
            print(f"   ⚠️ 경고: 설정에 없는 {type_str} Device 발견 -> {unexpected}")

    # 5. 결과 저장
    df.to_csv(output_path, index=False, encoding='utf-8-sig')
    print(f"   ✅ 완료: 총 {len(df)}행 추출 및 검증됨.")

def main():
    # 이제 특정 파일을 지정할 필요 없이 raw/alarms 폴더를 자동 스캔합니다.
    raw_dir = Path("data/raw/alarms")
    processed_dir = Path("data/processed/alarms")
    
    raw_dir.mkdir(parents=True, exist_ok=True)
    processed_dir.mkdir(parents=True, exist_ok=True)
    
    csv_files = list(raw_dir.glob("*.csv"))
    
    if not csv_files:
        print(f"📂 [{raw_dir.absolute()}] 폴더에 처리할 CSV 파일이 없습니다.")
        print("알람 CSV 파일들을 해당 폴더에 넣어주세요.")
        sys.exit(0)
        
    print(f"🚀 총 {len(csv_files)}개의 알람 파일에 대한 배치 프로세스를 시작합니다...\n" + "="*50)
    
    for file_path in csv_files:
        process_alarm_file(file_path, processed_dir)
        
    print("="*50 + "\n🎉 모든 알람 파일 전처리 배치가 완료되었습니다.")

if __name__ == "__main__":
    main()