"""
data/ 폴더 바로 아래(인박스)에 떨궈진 원본파일을 종류별로 분류해서
data/raw/alarms/ 또는 data/raw/operations/ 로 옮긴다.

사용자가 매번 GT/ST 알람과 운전데이터를 각각 올바른 폴더에 직접 넣는 대신,
data/ 루트에 한꺼번에 올려두면 이 스크립트가 파일명을 보고 알아서 분류/이동(+필요시 리네임)한다.
1_preprocess_alarms.py / 1_preprocess_operations.py보다 먼저 실행한다.
"""
from __future__ import annotations
from pathlib import Path
import re
import shutil

# ==========================================
# 1. 파일명 패턴 -> 분류 규칙
# ==========================================
ALARM_PATTERN = re.compile(r'(GT|ST)\s*Alarm\s*(\d{6})', re.IGNORECASE)
OPERATIONS_RENAMED_PATTERN = re.compile(r'^CC_(\d{6})', re.IGNORECASE)
OPERATIONS_RAW_DATE_PATTERN = re.compile(r'(\d{4})_(\d{2})_(\d{2})')


def classify_file(file_path: Path) -> tuple[str, Path] | None:
    """(분류, 이동후목적지경로) 반환. 분류 불가면 None.
    - GT/ST 알람 CSV: 원본파일명 그대로 data/raw/alarms/ 로 이동
    - 운전데이터 xls(x)/csv: "CC_YYMMDD.확장자" 형식으로 리네임(필요시) 후 data/raw/operations/ 로 이동
      이미 CC_YYMMDD 형식이면 리네임 없이 그대로 이동"""
    name = file_path.name

    m = ALARM_PATTERN.search(name)
    if m:
        dest_dir = Path("data/raw/alarms")
        return "알람", dest_dir / name

    if file_path.suffix.lower() in (".xls", ".xlsx", ".csv"):
        dest_dir = Path("data/raw/operations")
        if OPERATIONS_RENAMED_PATTERN.search(name):
            return "운전데이터", dest_dir / name
        m2 = OPERATIONS_RAW_DATE_PATTERN.search(name)
        if m2:
            date_str = f"{m2.group(1)[-2:]}{m2.group(2)}{m2.group(3)}"
            new_name = f"CC_{date_str}{file_path.suffix.lower()}"
            return "운전데이터(리네임)", dest_dir / new_name

    return None


# ==========================================
# 2. Main Processing Logic
# ==========================================
def main():
    # 파일을 data/ 바로 아래 또는 data/raw/ 바로 아래 어디에 올려도 되도록 두 곳을 모두 스캔한다.
    # data/raw/alarms 같은 하위 폴더는 is_file() 필터로 자연히 제외된다.
    inbox_dirs = [Path("data"), Path("data/raw")]
    for d in inbox_dirs:
        d.mkdir(parents=True, exist_ok=True)

    candidates = [f for d in inbox_dirs for f in d.iterdir() if f.is_file()]

    if not candidates:
        print(f"📂 {', '.join(str(d) for d in inbox_dirs)} 폴더 바로 아래에 정리할 신규 원본파일이 없습니다.")
        return

    print(f"🚀 data/ 인박스에서 {len(candidates)}개 파일을 확인합니다...\n" + "=" * 50)

    moved, skipped_exists, skipped_unknown = 0, 0, 0
    for file_path in candidates:
        result = classify_file(file_path)
        if result is None:
            print(f"⏭️ [SKIP] 분류 불가(파일명 형식 불일치): {file_path.name}")
            skipped_unknown += 1
            continue

        label, dest_path = result
        dest_path.parent.mkdir(parents=True, exist_ok=True)

        if dest_path.exists():
            print(f"⚠️ [SKIP] 이미 존재하는 파일이라 덮어쓰지 않음: {dest_path} (원본은 data/에 그대로 둠: {file_path.name})")
            skipped_exists += 1
            continue

        shutil.move(str(file_path), str(dest_path))
        if label == "운전데이터(리네임)":
            print(f"📦 [{label}] {file_path.name} -> {dest_path}")
        else:
            print(f"📦 [{label}] {file_path.name} -> {dest_path.parent}/")
        moved += 1

    print("=" * 50)
    print(f"🎉 정리 완료 — 이동 {moved}건 / 중복스킵 {skipped_exists}건 / 분류불가 {skipped_unknown}건")
    if skipped_unknown:
        print("   ⚠️ 분류 불가 파일은 data/ 에 그대로 남아있습니다. 파일명을 확인해주세요.")


if __name__ == "__main__":
    main()
