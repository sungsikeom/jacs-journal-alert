# Chemistry & Science Journal Alert

JACS, Science Research Articles, Nature, Nature Communications, Nature Machine Intelligence, Nature Chemistry, Journal of Computational Chemistry, JCTC, JCIM, The Journal of Physical Chemistry Letters(JPCL), Angewandte Chemie International Edition, Chemical Science를 DOI 기준으로 확인하는 정적 웹사이트입니다. 공식 인벤토리의 논문 제목·DOI·발행일과 출처가 확인된 한국어 요약을 표시합니다. 요약에 사용한 초록·본문 원문은 공개 파일에 포함하지 않습니다.

사이트에서는 전체 논문과 이번 실행에서 새로 발견된 논문을 구분해 볼 수 있고, 제목·DOI 검색과 50편 단위 더 보기를 지원합니다.

## 동작 방식

1. 한국 시각 기준으로 Angewandte Chemie International Edition은 매일 20:00에, 나머지 저널은 매일 05:00에 수집을 시작합니다. Angewandte의 시각은 2026년 12월 9일과 10일에 공식 RSS에서 새 DOI를 처음 확인한 19시보다 한 시간 늦게 정했습니다.
2. 각 출판사의 공식 검색·Research Articles 페이지에서 제목, DOI, 발행일을 수집합니다.
3. 변경된 인벤토리를 올리면 GitHub Actions가 사이트 데이터를 생성하고 배포합니다.
4. 목록은 출간일 내림차순으로 정렬하여 최신 논문을 맨 위에 표시합니다.
5. `data/seen_dois.json`에 없는 DOI를 신규 논문으로 판정합니다.
6. 신규 DOI가 있으면 사이트의 NEW 표시를 갱신하고 GitHub Issue를 생성합니다.

## GitHub에서 처음 설정하기

1. 이 폴더의 파일을 새 GitHub 저장소에 올립니다.
2. 저장소의 `Settings → Pages → Build and deployment → Source`를 `GitHub Actions`로 설정합니다.
3. `Actions → Daily journal update → Run workflow`를 한 번 실행합니다. 이 실행은 기준선 생성용입니다.
4. GitHub 알림을 받으려면 저장소의 `Watch → Custom → Issues`를 활성화합니다.

Crossref의 polite pool 사용을 위해 저장소의 `Settings → Secrets and variables → Actions → Variables`에 `CROSSREF_MAILTO`를 만들고 본인의 이메일 주소를 입력하는 것을 권장합니다. 입력하지 않아도 실행은 가능하지만 연락 가능한 이메일을 제공하는 것이 Crossref 권장 방식입니다.

## ACS 공식 목록을 사용하는 Windows 로컬 수집

ACS 검색 페이지는 GitHub Actions의 데이터센터 요청을 차단할 수 있습니다. `scripts/collect_acs.mjs`는 사용자 Windows PC의 실제 Google Chrome과 전용 프로필을 사용하여 2026년 1월 1일 경계까지 검색 결과를 순회합니다. ACS DOI 목록과 Crossref DOI 목록의 합집합을 사용하므로 어느 한쪽에만 먼저 등록된 논문도 보존하며, 제목과 날짜는 Crossref 메타데이터로 보완합니다.

최초 1회 PowerShell에서 다음을 실행합니다.

```powershell
Set-ExecutionPolicy -Scope Process Bypass
.\scripts\install_windows_task.ps1
.\scripts\run_local_acs_update.ps1
```

설치 후 Windows 작업 스케줄러가 위의 두 시간대에 해당 저널을 수집합니다. 인자 없이 실행하는 수동 명령은 모든 저널을 수집합니다. PC가 꺼져 있었으면 다음 시작 시 실행됩니다. Chrome에 CAPTCHA나 접근 차단이 나타나거나 2026년 1월 1일까지 도달하지 못하면 데이터 파일과 GitHub 저장소를 변경하지 않습니다. 실패 화면과 HTML은 로컬 `diagnostics` 폴더에만 저장됩니다.

## Science Research Articles 수집

`extension` 폴더를 Chrome 확장 프로그램으로 한 번 로드한 뒤 다음 명령을 실행하면 Science 목차를 순회하고 `data/science_articles.json`을 갱신합니다.

```powershell
npm run collect:science
```

사이트 데이터는 다음 명령으로 JACS와 Science 목록을 함께 생성합니다.

```powershell
py -3 scripts\update_journals.py --acs-file data\acs_articles.json --science-file data\science_articles.json
```

## 공식 출판사 목록 수집

Chrome 확장 프로그램을 새로고침한 뒤 아래 명령을 한 번에 하나씩 실행합니다. 각 명령은 일반 Chrome에서 공식 결과 페이지를 열고 2026년 1월 1일까지 순회합니다.

```powershell
npm run collect:nature
npm run collect:nature-main
npm run collect:nature-machine-intelligence
npm run collect:nature-chemistry
npm run collect:jctc
npm run collect:jcim
npm run collect:jpcl
npm run collect:jcc
npm run collect:angew
```

공식 인벤토리가 준비되면 사이트 생성기는 Crossref을 사용하지 않는 `publisher-only` 모드로 전환합니다. Nature와 Nature Machine Intelligence는 공식 Research Articles의 2026년 필터를, Nature Chemistry는 Article 필터를 사용해 2009년 창간 이후 전체 기록을 저장합니다. JCIM과 JPCL은 2026년 공식 ACS 검색 결과를 기준선으로 저장합니다. 이후 각 저널은 최신 페이지에서 기존 DOI가 확인될 때까지 증분 수집합니다.

## 로컬 점검

```bash
python -m unittest discover -s tests
node tests/ai-policy.test.cjs
node --test tests/data-client.test.cjs
python scripts/build_site.py --output diagnostics/site
python -m http.server 8000 --directory diagnostics/site
```

브라우저에서 `http://localhost:8000`을 엽니다. 사이트 빌드는 기존 논문 목록과 기준선을 수정하지 않습니다. 브라우저 회귀 검증은 `tests/browser-loading.mjs`에서 수행하며, 모든 외부 API를 시험용 응답으로 바꾸므로 실제 댓글이나 사용자 설정을 변경하지 않습니다. 실행 가능한 Chrome 경로는 `CHROMIUM_EXECUTABLE`, Playwright 모듈 경로는 `PLAYWRIGHT_MODULE`로 지정할 수 있습니다.

## 빠른 로딩과 연결 복구

첫 화면은 `data/bootstrap.json`의 최신 100편과 전체 통계만 받고 50편을 표시합니다. 제목·DOI 전체 검색, 기간 또는 범위 필터, 추가 목록 요청 때 필요한 목록을 받으며, 저널을 선택하면 해당 저널과 연도의 파일을 받습니다. 일부 목록만 받은 상태에서는 전체 검색이 끝난 것처럼 표시하지 않습니다.

배포용 목록은 `scripts/build_site.py`가 생성합니다. 콘텐츠 해시가 붙은 파일은 브라우저 캐시를 재사용하고, 최초 목록은 접속할 때 최신 정보를 확인합니다. 마지막으로 확인한 공개 목록은 Cache Storage에 보관하며 연결 실패 시 저장된 목록과 확인 시각을 표시합니다. 캐시는 최대 40MiB, 180개 파일로 제한합니다. 처음 방문한 페이지나 아직 받지 않은 논문 데이터까지 오프라인으로 사용할 수 있는 것은 아닙니다.

정적 데이터와 GET 요청은 제한 시간과 최대 한 번의 재시도를 적용합니다. 댓글·관심·저장 등의 변경 요청은 자동으로 중복 전송하지 않습니다. 댓글은 해당 논문의 댓글 버튼을 열 때 `?doi=`로 조회하며, 다른 아이디의 뒤늦은 댓글 응답은 반영하지 않습니다. 개인 프로필 상태와 댓글은 공개 데이터 캐시에 저장하지 않습니다.

페이지를 열어 둔 동안 새 배포로 이전 목록 파일이 바뀌어 404가 발생하면, 최신 목록 정보를 한 번 확인하고 같은 저널·연도·검색 조건의 조회를 다시 시도합니다. 여러 요청이 동시에 실패해도 최신 정보 확인은 한 번으로 합칩니다. 두 번째 조회도 실패하면 기존 화면과 재연결 버튼을 유지하며, 선택한 필터나 개인 상태를 초기화하지 않습니다.

원본 `data/articles.json`과 `data/ai_reviews.json`은 기존 수집·검증 도구의 호환성을 위해 계속 제공합니다. 새 화면에서는 이 두 파일을 첫 접속 때 내려받지 않습니다.

## 저널 추가 위치

Crossref 기반 저널은 `scripts/update_journals.py`의 `JOURNALS` 목록에 저널명, 약칭, ISSN을 추가합니다. 출판사 페이지로 검증하는 저널은 해당 로더와 수집기를 함께 추가합니다.

## 데이터 출처와 고지

Article inclusion and displayed metadata are collected from official publisher result pages in a user's local Chrome. This is an independent literature alert service and is not affiliated with or endorsed by the monitored publishers. Journal names and article titles belong to their respective owners.

## 논문 요약과 AI 관심 분류

상단 설정에서 현재 아이디의 요약 및 AI 관심 분류 표시를 각각 켜거나 끌 수 있습니다. 저장된 설정이 없는 경우 요약은 ON, AI 관심 분류는 OFF입니다. 기존에 명시적으로 저장한 OFF 설정은 유지합니다. 설정은 현재 브라우저의 아이디별로 보관합니다.

논문 카드에는 출처가 확인된 초록에 기반한 한국어 요약과 출처 링크를 표시합니다. 상세 항목은 펼칠 때 받습니다. 댓글 서버가 느리거나 일반 댓글이 있어도 요약을 표시하며, 같은 AI 리뷰 댓글의 중복 표시는 줄입니다. `요약 있는 논문` 필터로 제공 중인 요약을 모아 볼 수 있습니다. 요약이 없는 논문은 내용이나 연구 결과를 추측하여 채우지 않습니다.

Desktop01의 `scripts/run_ai_reviews.ps1` 예약 작업은 Nature 계열·JCIM과 관심 분야의 신규 논문·미처리 대기열에 대한 리뷰를 생성합니다. **JCIM은 관심 분야 분류와 관계없이 전체 논문을 요약 대상으로 삼습니다.** 같은 작업의 별도 요약 단계가 기존 JCIM 목록까지 확인하므로, 과거 리뷰 기준선이나 기존 댓글 때문에 빠진 논문도 보완합니다. 검증할 자료를 확보하지 못한 항목은 내용을 추정하지 않고 대기 상태로 유지합니다.

공식 PMC 또는 출판사 원문을 확인한 정정·철회 공지, 사설, 답변 글은 **원문 기반**으로 표시합니다. 문서 유형에 맞는 세 항목으로 내용과 해석 범위를 설명하고 출처를 제공합니다. 대상 논문의 DOI는 출처에서 관계를 확인한 경우에만 연결합니다. 일반 논문은 검증된 초록을 바탕으로 기존 다섯 항목을 제공합니다.

2026년 12월 14일 기존 JCIM 1,138편에 대한 처리 결과와 원문 접근 대기 항목은 [JCIM 전체 요약 보고서](reports/jcim-summary-backfill-2026-12-14.md)에 기록했습니다.

대량의 기존 JCIM 요약은 `scripts/run_journal_summary_backfill.ps1`로 재개할 수 있습니다. 논문마다 결과를 저장하고 최대 50편씩 공개 저장소에 반영하며, 일상 리뷰 작업과 같은 실행 잠금을 사용합니다. 요약용 원본 초록과 중간 기록은 비공개 `diagnostics/`에 남습니다. 사이트에는 검증된 요약과 출처만 반영됩니다. 실행 방법과 출처 검증, 재개 정책은 [REVIEW_PIPELINE.md](REVIEW_PIPELINE.md)에 기록되어 있습니다.
