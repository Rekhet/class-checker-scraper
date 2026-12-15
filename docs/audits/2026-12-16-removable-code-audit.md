# 제거 가능 코드 감사 · 2026-12-16

읽기 전용 감사다. 코드는 바꾸지 않았다.

**대상**
- root `main` (`fd21414`)
- web `integrate/web-tests-refactor` (`89ba2c4`): 공통 helper 정리가 이미 들어간 브랜치라 그 작업은 다시 제안하지 않는다.

**기준:** 모든 기능을 유지하고 확장 지점을 없애지 않는 제거만 다룬다.

**근거 수집 방법**
- 저장소 전체를 grep했다. 범위는 scraper, scripts, tests, Makefile, workflows, systemd(저장소와 설치본 모두), docs, web.
- local `data/turso.db`와 cloud Turso schema를 읽기 전용으로 조회했다.
- 이 문서의 굵은 항목은 메인 세션에서 직접 다시 확인했다.

**기준선:** root 테스트 319건, web 테스트 64건 통과(2026-12-15–16 측정).

## 요약

| 번들 | 대상 | 예상 감소 | 위험 |
|---|---|---|---|
| 0. 설치 상태 정리 | 8월 cart window 잔재 3개 파일 | 파일 3 | 낮음 (단, 운영 상태 변경) |
| 1. 확실한 죽은 코드 | server export, parse 구형 필드, crawl 진단 함수, 소소한 import·별칭, web 함수·CSS | 약 260줄 + 테스트 2개 | 낮음 |
| 2. 이미 지난 migration shim | db.py schema 승격 코드 5종 | 약 165줄 + 테스트 일부 | 낮음 (구형 DB를 직접 여는 능력은 잃음) |
| 3. 중복 통합 | 폼 빌더, 학기 코드 검사, 컬럼 목록, web 시간 처리 | 약 120줄 | 낮음–중간 |
| 4. 판단 필요 (기능·경로 은퇴) | 로컬 enrollment window, 구형 CLI 모드, DB 읽기 API, grad_req.py, 검색 기반 시간 보강 | 약 1,200줄 | 결정 필요 |

## 0. 설치 상태 (저장소 밖)

- **`~/.config/systemd/user/class-checker.cart@20260804.timer`, `cart-cleanup@20260804.timer`, `cart-window-20260804.env`**
  - 모두 disabled 상태이고, window 기간도 이미 지났다.
  - `scripts/_window_common.py`의 `install_window`는 id가 다른 window가 남아 있으면 `RuntimeError`를 낸다. 그래서 **다음 `start-cart-window`가 실패한다.**
  - `cleanup_cart_window.py --window-id 20260804`로 정리한다.

## 1. 확실한 죽은 코드

| id | 위치 | 내용 | 줄 | 제거해도 되는 근거 |
|---|---|---|---|---|
| 1a | `scraper/server.py` `/api/export.csv`·`.xlsx` 핸들러, `scraper/export.py` 전체, `db.iter_classes`, `tests/test_changelog_export.py`의 to_csv/to_xlsx 시험 | 서버 쪽 CSV/XLSX 내보내기 | ~140 | **이 경로를 부르는 곳은 server.py 자신뿐이다.** `export.py`를 import하는 곳도 server.py와 그 시험뿐이다. web의 내보내기는 클라이언트에서 처리한다(app.js "client-side: no backend"). |
| 1b | `scraper/parse.py` `TimeSlot`, `_parse_label`, `_query_slot`, `ClassRecord.slots`·`key`, `query_slot` 출력 키, `__main__` | 예전 칸별 검색(cell sweep)의 잔재 | ~50 | 모든 이름이 parse.py 안에서만 쓰인다. 소비자는 이름 있는 키만 읽는다. `__main__`이 여는 `sample_response.txt`는 존재하지 않는다. |
| 1c | `scraper/crawl.py` `fetch_excel_counts`, `excel_count_fields`, `tests/test_excel_counts.py` | Excel 인원 진단 함수 | ~22 + 시험 | **호출자 0건.** 시험만 이 함수를 쓴다. 독스트링에 "진단용으로 보존"이라고 적혀 있다. |
| 1d | `crawl.py` `cart_only` 별칭 kwarg | 호환용 별칭 | ~10 | 운영 코드 호출 0건. 시험 1곳은 `collect_enrollment=False`로 바꾸면 된다. |
| 1e | `server.py` `/api/grades`, `/api/gradings` | 서버 경로 | 2 | web·문서·시험 참조 0건. 아래의 `db.list_*` 함수는 export_json이 쓰므로 유지한다. |
| 1f | `crawl.py` `search_page`·`_search_form`의 `page_size`·`extra` 매개변수 | 쓰이지 않는 매개변수 | ~5 | 넘기는 호출자 0건. 서버는 어차피 10행으로 고정한다. 필터 기반 sweep은 Excel 경로를 쓴다. |
| 1g | `sync_counts.py` `PROJECT_ROOT`·`Path` import, `changelog.py` `logging`·`log`, `db.sample_counts(keep_days=)`, `syllabus_attach._with_remote` 별칭 | 미사용 import·매개변수·별칭 | ~10 | 모듈 안팎 참조 0건. `keep_days`는 문서에 "받지만 무시"라고 적혀 있다. |
| 1h | `scripts/cleanup-cart-window`, `scripts/setup-cron-dispatch`, Makefile `update`·`update-counts` | wrapper와 별칭 target | ~13 | 참조 0건. unit은 `.py`를 직접 실행한다. |
| 1i | web `app.js` `deleteSheetsBulk` | 함수 | 10 | **정의 1건 외 참조 0건**(app.js, partials, index, tests 전체). |
| 1j | web `_EX.version`·`_EX.generated` 복사 | 읽히지 않는 필드 | 2 | 읽는 곳 0건. validator의 검사는 유지한다. |
| 1k | web `styles.css` `--cp-grid` 정의 3곳, `var(--cp-warn-bg, …)` | CSS 변수 | 3 | **`var(--cp-grid)` 사용 0건.** `--cp-warn-bg`는 정의된 적이 없어 항상 fallback 값이 쓰인다. |
| 1l | web `dataIndex()` 호출 4곳의 try/catch | 불필요한 예외 처리 | ~8 | `_cachedJson`에 fallback이 있어서 `dataIndex()`는 reject하지 않는다. |

로컬 잡파일(커밋 대상 아님): `workflow-drafts/__pycache__`, `scripts/__pycache__`의 account `.pyc`, `data/classes.db-shm`·`-wal`(본체 DB 없음), `web/data/turso.db`(0바이트).

## 2. 이미 지난 migration shim (`scraper/db.py`)

**전제:** local DB와 **cloud DB 모두** 아래 shim이 필요한 상태를 이미 지났다(2026-12-16 `PRAGMA` 직접 확인).
- `class_slots`에 `end_time`·`room` 열이 있다.
- `terms`의 PK가 (term, year)다.
- `idx_samples_key`가 UNIQUE다.
- 표본은 있는데 pass가 없는 학기가 0개다.
- 백업은 3주치만 보관하므로 모두 현재 schema다.

| id | 위치 | 줄 |
|---|---|---|
| 2a | cell-crawl `class_slots` DROP + `_add_slot_room` (+ `import re`, test_slot_rooms 1건) | ~23 |
| 2b | `_COLUMN_MIGRATIONS`와 적용 loop (+ test_cancel_vacancy 1건). 항상 참인 `"term" in table_cols` 조건도 함께 정리 | ~25 |
| 2c | 단일 PK `terms` migration, `_TERM_LABEL_CASE` | ~16 |
| 2d | `ensure_sample_key_unique` (+ 시험 3건) | ~30 |
| 2e | `backfill_delta_tables`, `export_json._load_axis`의 dense fallback (+ 시험 2건) | ~70 |

**잃는 것:** 2026-10-08 이전 형식의 DB(attic의 `classes.db` 등)를 직접 열 수 없게 된다. 이 능력을 남기려면 2a–2e를 일회성 `scripts/upgrade_old_db.py`로 옮긴다.

## 3. 중복 통합 (정본 표시)

**scraper**
- `crawl._search_form` ↔ `excel._excel_form`: HD102 폼 빌더가 두 벌이다. 정본은 `session.py`의 `blank_hd102_fields` 옆.
- 학기 코드 검사(4자리 연도 + 학기명) 3곳과 별칭 해석: `catalog_snapshot.parse_terms`, `syllabus_attach.target_terms`, `export_json.current_term`·`select_term_codes`. 정본은 `db.TERM_CODES` 옆. `sync_counts`가 파서 하나 때문에 export_json 전체를 import하는 문제도 함께 해소된다.
- 컬럼 목록을 문자열로 반복 작성: `catalog_snapshot` 2곳, `syllabus_attach` 1곳. 정본은 `_CATALOG_COLS`·`_SYLLABUS_COLS`.
- `db._slots_by_id(batch=900)`: 정본은 `_MAX_PARAMS_PER_STATEMENT`.
- `crawl` 안의 window wrapper(`_today_iso`, `_in_window(s)`, `_slow_slot_minutes`, `_sample_windows`·`_window_active`): 정본은 `windows.py`. 단, 시험과 `cloud_collect`가 `crawl._window_active`를 부르므로 호출부도 같이 옮긴다.
- 마감 학기 판정이 `crawl`과 `server.py` 두 곳에 있다. db helper 하나로 합친다.
- `live_counts` 플래그는 `collect_cart`·`collect_enrollment`를 중복한다.
- `_check_grading_codes`는 `fetch_terms`가 이미 하는 cc100ajax 요청을 한 번 더 보낸다.
- `excel.weekly_hours`(어제 추가)는 workbook을 다시 연다. `parse_excel` 레코드에 필드로 넣는 편이 낫다. 단, 그러면 snapshot digest가 1회 바뀐다.
- `tests/test_migrate_to_turso.py`는 `db.insert_chunked`를 별칭으로 다시 시험한다. `test_db_batch`로 합친다.
- workflow `collect-counts`·`collect-catalog`의 uv·deps·Playwright 단계가 같다. composite action으로 묶을 수 있다(~20줄). 단, push가 곧 배포다.

**web**
- 시간 있는 slot을 `{day,a,b}`로 바꾸는 코드가 6곳(745, 754, 2126, 2139, 2570, 4267)에 있다. `_meetings(c)` 하나로 합친다(15–25줄).
- slot 필터와 `"start~end"` 포맷이 3가지 형태로 있다. `slotSummary`와 `_slotTime(s)`로 정리한다.
- `_fetchJson`이 있는데도 직접 fetch하는 곳이 3곳이다. explore 로더는 진행 중인 promise 공유가 필요하다.
- 그 밖에 작은 중복: prof 정규화 2곳, `exSearch`·`exSearchProfs`의 꼬리 코드, `#refreshTerm`·`#cntTerm` 채우기, localStorage JSON 읽기 4곳, 학기 코드 표 3개.

## 4. 판단 필요 (기능·경로 은퇴)

| id | 대상 | 줄 | 얻는 것 / 잃는 것 |
|---|---|---|---|
| 4a | 로컬 enrollment window 스택: `start_enrollment_window.py`, wrapper, `enrollment@`·`enrollment-cleanup@` unit, `test_enrollment_window.py`, `_window_common`의 enrollment spec, `cleanup --kind enrollment`, 관련 문서 | ~720 + 문서 ~90 | 2026-09-01부터 `collect-counts`가 `ENROLL_WINDOWS` 수강신청을 수집한다. 설치된 enrollment window는 없다. **잃는 것:** 5분 burst 수집, cloud 장애 시 로컬 대체 경로. cart window(로컬 전용)는 유지해야 한다. |
| 4b | 구형 CLI 모드 `--cart-only`, `--no-counts`, `--grading-only`와 `refresh.sh` 별칭, `CART_START`·`CART_END`·`ENROLL_START`·`ENROLL_END` 단일 window env fallback | ~45 | 호출자 0건. `--counts-only`는 Makefile 3곳이 쓰므로 유지하거나 `--collect`로 바꾼다. 다른 호스트에 남은 구형 env 파일은 깨진다. |
| 4c | 서버 DB 읽기 API: `/api/search`, `lookup`, `terms`, `departments`, `classifications` (+ `docs/api.html`, `test_server_api` 일부) | ~70 | web은 0회 호출한다(정적 JSON 사용). curl로 쓰는 개발 API라는 기능은 잃는다. 참고로 `maintenance.html`은 reconciliation이 `/api/lookup`을 쓴다고 하는데 사실과 다르다. |
| 4d | `scraper/grad_req.py` 전체 | 327 | 참조 0건. 첫 commit 이후 손대지 않았다. 출력 schema가 지금의 curated JSON과 어긋나 있어서 다시 실행하면 오히려 덮어쓸 위험이 있다. 데이터는 JSON에 이미 있다. |
| 4e | 검색 결과 기반 시간 보강: `_search_times`, `--no-search-timing`, parse `time_blocks` | ~55 | 2027 1학기 사례에서는 Excel이 늦을 때 검색 결과도 비어 있었다. 대체 경로는 `time_cells`다. **같은 함수에 `page > 200` 상한이 있어서 약 2,000행에서 잘리는 잠재 버그가 있다.** 제거 대신 `time_cells`로 교체하는 방향을 권한다. Excel만 늦고 검색 결과에는 시간이 있는 학기는 실측하지 못했다. |
| 4f | `audit_cart_counts.py`와 wrapper | 260 | 문서화된 진단 절차다. cart NULL 조사가 끝났을 때만 제거한다. |
| 4g | 임베디드 replica(`TURSO_SYNC_PATH`)와 `_Conn.sync` | ~12 | 어떤 스크립트·unit도 쓰지 않는다. 다만 setup·database 문서에 설정 옵션으로 나와 있다. |
| 4h | web localStorage 구형 키(`snu_sheets_v1`, `snu_tt_v1`, 2026-06 이전)와 `_gradState.sheets` | ~23 | 6월 이후 접속하지 않은 사용자의 시간표가 조용히 사라진다. **유지를 권한다.** |
| 4i | web 학기 index의 `trendArchiveStarts` 없는 형식 처리(2026-09-28 이전 데이터) | ~6 | 지금 배포된 index와 exporter에는 해당 형식이 없다. |
| 4j | web `getGoogleClientId` prompt fallback | ~8 | config.js에 값이 있어서 실행되지 않는다. fork 지원을 포기할지의 문제다. |

## 오인하기 쉬운 "사용 중" 항목 (재제안 금지)

**scraper·운영**
- sqlite backend(시험·flush.sh 기본값)
- `DB_PATH=data/classes.db` 기본값
- `backfill_rooms.py`, `backfill_rep_email.py`(유일한 writer)
- `setup_cron_dispatch.py`(cron-job.org 설정기)
- `collect-counts`의 `schedule` 백업 트리거
- cart window 스택(로컬 전용)
- `update-counts.sh`(cart@·enrollment@의 ExecStart)
- `/api/refresh*`, `status`, `timestats`, `prof-merge`, `code-link`(dev 패널)
- `tests/fixtures` 6개 전부

**web**
- `tr.choose`: grad_req 파일 7개가 아직 쓴다.
- `exProfs`의 int-or-array 처리: 현재 exporter schema다.
- `SYLLABUS_PROXY` 꺼짐 경로: 시험이 사용한다.

## 부수 발견 (제거 대상 아님)

- **대표 담당교수 이메일 미갱신:** `backfill_rep_email`은 자동화되지 않았다. 마지막 실행이 2026-07-01이라 2026 겨울학기와 2027 1학기 행이 없다. 이 학기들의 교수 식별은 uuid5(name|dept) fallback을 쓴다.
- **문서 드리프트**
  - `maintenance.html` #cadence: 예약 crawl을 안내하는데, 정책과 반대다.
  - `maintenance.html`, `systemd/README`, `winter-rollover.md`: "11-02 확인 대기"라는 문구가 남아 있다.
  - `crawl.html:190-195`: 8월 일정을 현재 동작처럼 설명한다.
  - "hourly" 표현이 남아 있다.
  - `collect.env.example`에 `ENROLL_SLOW_*`가 빠져 있다.
  - `reseed_roster.py:52`의 주석이 실제 동작과 다르다.

## 실행 결과 · 2026-12-16

사용자가 번들 0·1·3과 은퇴 후보 4b·4d·4e를 승인했다. 2(migration shim)·4a(enrollment window)·4c·4f–4j는 유지한다.

**설치 상태:** 8월 cart window 잔재 3개 파일을 삭제했다. `cleanup_cart_window.py`는 수집 서비스가 한 번도 실행되지 않은 window라며 정리를 거부해서, 같은 파일을 손으로 지우고 `daemon-reload`했다. 이후 남은 cart window는 0개다.

**root `refactor/remove-dead-code` (커밋 10개):** 39개 파일, +287 / −1,074줄. 원래 계획에서 바뀐 점은 다음과 같다.
- 4b: 구형 단일 window 변수를 지우면 "목록이 비어 있으면 매 pass 수집"이라는 기본값이 함께 사라지는 문제가 있었다. 그래서 이 기본값은 남겼다(`windows.sample_windows`).
- 4e: 검색 기반 시간 보강을 `time_cells`로 교체했다. 약 2,000행에서 잘리던 문제도 함께 사라졌다.
- 1h: Makefile `update`·`update-counts`는 `make help`에 나오는 사용자 명령이라 남겼다.
- 1f: `search_page`의 `page_size`·`extra`는 필터용 확장 지점이라 남겼다.
- 3: 마감 학기 판정은 두 곳 모두 이미 `db.is_closed`를 쓰고 있어 합치지 않았다. workflow 공통 단계는 push 전에 검증할 방법이 없어 보류했다.
- 수집 경로 실측(2027 1학기): 학기 목록, 평가방식 코드 점검(cc100ajax 1회로 감소), 검색 1페이지, 필터 Excel이 모두 정상이었다.

**web `refactor/web-remove-dead-code` (통합 브랜치 위 커밋 1개):** `app.js`·`styles.css` −45줄.
- `dataIndex()` 로더의 try/catch는 그대로 지우지 않았다. `#deptList`가 JS로 생성되므로, `loadDepartments`에는 null 검사를 남겼다.
- localStorage JSON 읽기 4곳과 학기 코드 표 3개는 검증 방식이 서로 달라서 합치지 않았다.

**검증:** root 314 passed(기준선 319에서 지운 테스트만큼 감소), ruff F 계열 통과, 셸 문법 검사 통과, `uv lock --check` 통과. web 64 passed.
