# Combined-Cycle Start-up / Shutdown Cycle Analysis

**English** · [한국어](#한국어)

A daily pipeline and Streamlit dashboard for a combined-cycle power plant (gas turbine **GT** + steam turbine **ST**).
It turns raw alarm/event logs and 1-minute operating data into **one report per start-up → operation → shutdown cycle**,
instead of one report per calendar day.

> **About the data in this repository**
> The data is real operating and alarm data from a combined-cycle power plant, de-identified
> (tag names pseudonymised, values rescaled to 0–100 %, timestamps shifted, and a period selected).
> It is not synthetic. The plant is not named.
> See [docs/07_deidentification.md](docs/07_deidentification.md) for the method.

![Overview tab](docs/screenshots/ep01_overview.png)

## What it does

| Step | Script | Output |
|---|---|---|
| Organise inbox | `src/0_organize_raw_data.py` | moves new files from `data/` into `data/raw/{alarms,operations}` |
| Pre-process alarms | `src/1_preprocess_alarms.py` | one clean CSV per system per day |
| Pre-process operations | `src/1_preprocess_operations.py` | per-minute plant state (stop / starting / normal / shutdown), cycle numbers that continue across midnight, stuck-value flags |
| Classify events | `src/2_classify_alarms.py` | normal-event vs alarm-event register, automatic **recurrence** detection, conditional-normal check via correlation rules |
| Cycle reports | `src/5_generate_cycle_report.py` | one HTML report per finished cycle: start-up/shutdown health scores, 7-step alarm funnel, top-priority alarms with cause/action |
| Dashboard | `dashboard.py` | overview, raw-data status, alarm lookup, action tracking, report viewer |

Key ideas:

- **Cycles, not days.** One start-up can begin at 22:00 and finish the next morning. See [docs/01_why_cycles.md](docs/01_why_cycles.md).
- **Classify once, then only look at what matters.** Each tag is reviewed once and kept in a register. Unknown tags are treated as alarm events by default. See [docs/02_classification_and_status.md](docs/02_classification_and_status.md).
- **Conditional normal.** Some alarms are normal only when a partner signal occurs within a time window. Outside that window they are re-opened automatically. See [docs/03_correlation_rules.md](docs/03_correlation_rules.md).
- **7-step funnel → vital few.** High severity + during start-up/normal operation + isolated (1–2 occurrences). See [docs/04_seven_step_funnel.md](docs/04_seven_step_funnel.md).
- **Health scores** for timing and device sequence against a reference. See [docs/05_health_scoring.md](docs/05_health_scoring.md).

## Quick start

Requires Python 3.10+.

```bash
pip install -r requirements.txt

python src/0_organize_raw_data.py
python src/1_preprocess_alarms.py
python src/1_preprocess_operations.py
python src/2_classify_alarms.py
python src/5_generate_cycle_report.py      # about 1–2 minutes per cycle (PNG export)

streamlit run dashboard.py
```

- The demo "today" is fixed in `config/settings.yaml` (`demo.today`) so the dashboard matches the data period.
- AI summaries are **off** by default (`ai.enabled: false`). The sample report uses a hand-written summary marked "예시" (example) from `data/briefings/`.
  To try AI summaries, install `google-genai`, copy `.env.example` to `.env`, add your own key and set `ai.enabled: true`. Each call costs money.
- For a fast smoke test with 3 synthetic days: `python scripts/generate_sample_data.py --out ../quick_test`, then run the same steps inside that folder.
  Add `--open-cycle` to end the data while the plant is still running; this produces an in-progress report (`CycleNNN_진행중.html`). All cycles in the demo data are finished, so this is the way to see one.

## Using your own data

The code does not interpret tag names. Everything plant-specific lives in a few files:

| File | Contents |
|---|---|
| `config/settings.yaml` | column names, chart tags, alarm devices, report title |
| `config/thresholds.yaml` | state thresholds and milestone steps |
| `data/reference/tag_attributes.csv` | per-tag roles (start, breaker, master trip, trip cause), urgency rank, base severity |
| `data/reference/alarm_guide_examples.csv` | cause / operator action text for the vital-few table |
| `data/seed/` | initial register, correlation rules, reference sequences (copied to `output/` once, never overwritten) |

## Repository layout

```
config/        settings and thresholds
data/raw/      de-identified input data (alarms per system per day, operations per day)
data/reference tag attributes and the hand-written alarm guide (10 examples)
data/seed/     initial register, correlation rules, reference sequences
data/briefings hand-written cycle summaries
src/           pipeline scripts and common.py (shared loader)
scripts/       deidentify.py (method only), generate_sample_data.py
docs/          design notes, screenshots, sample report
```

## Screenshots and sample report

- Screenshots for each topic: [docs/screenshots/](docs/screenshots/)
- One finished cycle report: [docs/sample_report/](docs/sample_report/)

## Troubleshooting

- Charts are saved as PNG through `kaleido`, which starts a headless Chrome. On some Windows machines it occasionally fails with
  `Couldn't close or kill browser subprocess` and the Python process stays open. Stop that process and run the same script again.
  Days and cycles that were already finished are skipped, so it continues where it stopped.

## Limitations

- The alarm guide contains only 10 hand-written examples; other tags show "안내 미등록 태그" (no guide registered).
- The UI and reports are in Korean.
- This is a working tool from a single plant, not a general product. Expect to adapt `config/` and `data/reference/` to other plants.

---

# 한국어

복합화력발전소(가스터빈 **GT** + 증기터빈 **ST**)의 알람·운전 데이터를 매일 처리하는 파이프라인과 Streamlit 대시보드입니다.
하루 단위가 아니라 **기동 → 운전 → 정지 한 사이클마다 보고서 한 건**을 만듭니다.

> **데이터 안내**
> 이 저장소의 데이터는 실제 복합화력 발전소의 운전·알람 데이터를 비식별 처리한 것입니다
> (태그 가명화, 값 0~100% 표준화, 시간 이동, 기간 선별). 합성 데이터가 아닙니다. 어느 발전소인지는 밝히지 않습니다.
> 처리 방법은 [docs/07_deidentification.md](docs/07_deidentification.md)에 있습니다.

## 하는 일

| 단계 | 스크립트 | 결과 |
|---|---|---|
| 원본 정리 | `src/0_organize_raw_data.py` | `data/`에 올린 파일을 `data/raw/{alarms,operations}`로 옮김 |
| 알람 전처리 | `src/1_preprocess_alarms.py` | 계통별·날짜별 정리된 CSV |
| 운전데이터 전처리 | `src/1_preprocess_operations.py` | 분 단위 운전 상태(정지/기동/정상/정지중), 자정을 넘어 이어지는 사이클 번호, 멈춘 값 표시 |
| 이벤트 분류 | `src/2_classify_alarms.py` | 정상이벤트/알람이벤트 명부, **재발** 자동 감지, 상관조건(조건부 정상) 확인 |
| 사이클 보고서 | `src/5_generate_cycle_report.py` | 끝난 사이클마다 HTML 보고서: 기동·정지 채점, 7단계 걸러내기, 최우선 대상과 원인·조치 |
| 대시보드 | `dashboard.py` | 개요, 원본 데이터 상태, 알람 이벤트 조회, 알람이벤트 관리, 사이클 보고서 |

설계 설명:

1. [왜 사이클 단위인가](docs/01_why_cycles.md)
2. [분류 체계와 상태 흐름](docs/02_classification_and_status.md)
3. [상관조건 (조건부 정상)](docs/03_correlation_rules.md)
4. [7단계 걸러내기와 최우선 대상](docs/04_seven_step_funnel.md)
5. [기동·정지 채점 방식](docs/05_health_scoring.md)
6. [사이클 확정보고서 구성](docs/06_report_structure.md)
7. [비식별 처리 방법](docs/07_deidentification.md)

## 빠른 시작

Python 3.10 이상이 필요합니다.

```bash
pip install -r requirements.txt

python src/0_organize_raw_data.py
python src/1_preprocess_alarms.py
python src/1_preprocess_operations.py
python src/2_classify_alarms.py
python src/5_generate_cycle_report.py      # 사이클 하나에 1~2분 (차트 PNG 저장)

streamlit run dashboard.py
```

- 대시보드의 "오늘"은 데이터 기간에 맞춰 `config/settings.yaml`의 `demo.today`로 고정되어 있습니다.
- AI 요약은 기본으로 **꺼져** 있습니다. 샘플 보고서에는 `data/briefings/`에 사람이 직접 쓴 요약이 "예시" 표시와 함께 들어갑니다.
  AI 요약을 써 보려면 `google-genai`를 설치하고, `.env.example`을 `.env`로 복사해 본인 키를 넣고, `ai.enabled: true`로 바꿉니다. 호출할 때마다 비용이 듭니다.
- 빠른 시험용으로 합성 데이터 3일치를 만들 수 있습니다: `python scripts/generate_sample_data.py --out ../quick_test` 후 그 폴더에서 같은 순서로 실행.
  `--open-cycle`을 붙이면 운전 중인 상태로 데이터가 끝나서 진행 중 보고서(`CycleNNN_진행중.html`)가 만들어집니다. 공개 데이터의 사이클은 모두 끝난 것이라 진행 중 보고서는 이 방법으로 볼 수 있습니다.

## 자기 데이터에 쓰기

코드는 태그 이름을 해석하지 않습니다. 발전소마다 다른 내용은 아래 파일에만 있습니다.

| 파일 | 내용 |
|---|---|
| `config/settings.yaml` | 열 이름, 차트 태그, 알람 장치, 보고서 제목 |
| `config/thresholds.yaml` | 상태 판정 기준값, 마일스톤 단계 |
| `data/reference/tag_attributes.csv` | 태그별 역할(기동·차단기·마스터트립·트립원인), 조치시급도 등급, 기본 심각도 |
| `data/reference/alarm_guide_examples.csv` | 최우선 대상 표에 붙는 원인·조치 문구 |
| `data/seed/` | 초기 명부, 상관조건, 기준 순서 (처음 한 번 `output/`으로 복사되고 덮어쓰지 않음) |

## 화면과 샘플 보고서

- 주제별 화면: [docs/screenshots/](docs/screenshots/)
- 사이클 확정보고서 1건: [docs/sample_report/](docs/sample_report/)

## 문제 해결

- 차트 PNG는 `kaleido`가 화면 없는 Chrome을 띄워 저장합니다. 일부 Windows 환경에서 가끔 `Couldn't close or kill browser subprocess`
  오류가 나고 Python 프로세스가 끝나지 않습니다. 그 프로세스를 종료하고 같은 스크립트를 다시 실행하면 됩니다.
  이미 끝난 날짜·사이클은 건너뛰고 멈춘 곳부터 이어서 처리합니다.

## 한계

- 원인·조치 안내는 직접 쓴 예시 10건뿐입니다. 나머지 태그는 "안내 미등록 태그"로 나옵니다.
- 한 발전소에서 쓰던 실무 도구입니다. 다른 발전소에 쓰려면 `config/`와 `data/reference/`를 맞춰야 합니다.
