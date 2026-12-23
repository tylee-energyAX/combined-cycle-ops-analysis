# 화면 목록 (연재 회차별)

모든 화면은 이 저장소의 공개 데이터로 만든 것이다. 날짜는 가상 기간(2031년 2~3월)이고 값은 0~100%다.

| 회 | 주제 | 화면 |
|---|---|---|
| 1 | 문제 정의와 전체 소개 | [개요 탭](ep01_overview.png) · [파이프라인 한 장 그림](ep01_pipeline.png) |
| 2 | 전처리와 운전 상태 판정, 데이터 품질 | [원본 데이터 상태 탭](ep02_raw_status.png) · [멈춘 값 감지·경계 확정 로그](ep02_preprocess_log.png) · 공백 표시는 [개요 탭](ep01_overview.png)의 "누락 1일" |
| 3 | 하루 단위가 아닌 사이클 단위 | [사이클 목록](ep03_cycles.png) · [자정을 넘는 사이클 개요 차트](ep03_midnight_cycle_overview.png) |
| 4 | 기동·정지 채점 | [GT 다중 태그 기동 차트](ep04_startup_chart_GT.png) · [ST 다중 태그 기동 차트](ep04_startup_chart_ST.png) · [점수표](ep09_report_health.png) |
| 5 | 정상이벤트/알람이벤트 분류와 폭주 예외 | [알람 이벤트 조회 탭](ep05_alarm_lookup.png) |
| 6 | 7단계 걸러내기와 최우선 대상 | [단계별 건수 요약과 최우선 대상](ep06_funnel_summary.png) · [보고서의 최우선 대상 표(원인·조치)](ep06_vital_few_report.png) |
| 7 | 상관조건(조건부 정상) | [상관조건 패널](ep07_corr.png) · [부분완료에서 재발로 바뀐 사례](ep07_recurrence.png) |
| 8 | 조치 상태 추적 | [미확인 목록](ep08_pending.png) · [조치 현황 탭](ep08_action.png) |
| 9 | 사이클 확정보고서 | [보고서 상단](ep09_report_top.png) · [건전성 평가](ep09_report_health.png) · [알람 진단](ep09_report_alarm.png) |
| 10 | 공개 과정과 개발 방식 회고 | [저장소 구조](ep10_repo_structure.png) · [비식별 처리 전후 비교](ep10_before_after.png) |

샘플 보고서 전체는 [../sample_report/](../sample_report/)에 있다.
