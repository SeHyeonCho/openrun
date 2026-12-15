# OpenRun

소규모 공연을 위한 선착순 좌석 예매 서비스다. 어떤 동시 요청에서도 좌석을 초과 판매(oversell)하지 않는 것이 핵심 불변식이다.

## 기술 스택

- Java 21, Spring Boot 4.1, Gradle
- MySQL 8.4. Redis는 쓰는 단계(가상 대기열, 서버 여러 대)에서 그때 맞는 클라이언트와 함께 넣는다
- 로컬 인프라(MySQL)는 Docker Compose로 띄우고, 애플리케이션은 `bootRun`으로 실행한다(IDE에서 실행해도 된다. 아래 "로컬 실행")
- 구매자 화면: TypeScript, React, Vite, React Router, React Query, MSW(목 API), Vitest. `frontend/`에 있다

## 명령어

- 인프라 기동 / 종료: `docker compose up -d` / `docker compose down`
- 빌드: `./gradlew build` (테스트를 포함하므로 아래 테스트와 같은 조건이 필요하다)
- 테스트: `./gradlew test`
  - 테스트는 Testcontainers로 띄운 MySQL에서 실행된다. Docker가 켜져 있어야 하고, `.env`와 Compose 컨테이너는 필요 없다
  - 여러 스레드가 커밋하는 테스트는 끝날 때 `DatabaseCleaner`로 데이터를 지운다
- 로컬 실행: `./gradlew bootRun --args='--spring.profiles.active=local'`
- 구매자 화면(`frontend/`): `npm ci` 후 `npm run dev`(목 API), `npm test`, `npm run build`. 자세한 내용은 `frontend/README.md`
- 훅 활성화 (클론 후 한 번): `git config core.hooksPath .githooks`
- PR 전 검증: `scripts/verify-pr.sh`. 작업 트리가 깨끗한지 보고, 화면이 바뀌었으면 화면 테스트·빌드, `./gradlew build --rerun-tasks`, `bootRun` 확인을 한 뒤 커밋 해시와 결과 요약을 `.git/openrun-pr-check`에 남긴다. MySQL은 켜 두고 실행한다
- Claude Code 훅(`.claude/hooks/`): 아래 규칙 가운데 끝에 "(훅)"을 붙인 것은 훅이 검사해, 어기면 명령이나 응답을 막는다. 무엇을 막는지는 각 파일 머리에 있다. 테스트: `python3 -m unittest discover -s .claude/hooks -p 'test_*.py'`(CI에서도 돈다)

## GitHub Flow

모든 작업은 이슈에서 시작한다. 순서는 이슈 → 브랜치 → 커밋 → PR → CodeRabbit 리뷰 반영 → Squash Merge다. Dependabot이 여는 의존성 갱신 PR만 이슈 없이 시작한다(아래 "의존성 갱신 PR").
반복 작업은 스킬로 처리한다: `/new-issue`, `/start-issue <번호>`, `/open-pr`, `/review-fix`.

### 역할

- 사용자: 무엇을 할지 정하고 승인한다. 이슈 등록, 푸시, PR 생성, 댓글, 머지처럼 GitHub에 남는 행동은 사용자 승인을 받는다
- Claude: 이슈·PR 초안, 구현, 검증, 리뷰 대응을 맡는다. 머지는 사용자가 요청하면 한다
- CodeRabbit: PR을 리뷰하고 사전 병합 체크로 규칙 위반을 검사한다

### type과 라벨

type은 아래 여섯 개만 쓴다. 이슈 제목, 브랜치, 커밋, PR 제목, 라벨이 모두 같은 type을 공유한다.

| type | 라벨 | 용도 |
|---|---|---|
| `feat` | ✨ Feat | 새 기능 |
| `fix` | 🐛 Bug | 의도와 다르게 동작하는 문제 수정 |
| `refactor` | ♻️ Refactor | 동작 변화 없는 구조 개선 |
| `test` | ✅ Test | 테스트 추가·수정 |
| `docs` | 📝 Docs | 문서·주석 |
| `chore` | 🔧 Chore | 빌드·설정·의존성 |

### 이슈

- 제목: `<type>: <한국어 요약>` (예: `chore: 로컬 개발 환경 세팅`)
- 본문은 `.github/ISSUE_TEMPLATE/`의 템플릿 구조를 따른다
- 라벨 하나와 마일스톤 하나를 반드시 지정한다
- 담당자는 본인으로 지정한다 (`--assignee @me`)

### 브랜치

- `<type>/<이슈번호>-<영문-kebab-요약>` (예: `chore/1-setup-local-dev-env`)
- 항상 최신 `main`에서 분기한다
- `main`에 직접 커밋하거나 푸시하지 않는다. force push를 하지 않는다

### 커밋

- 형식: `<type>: <한국어 요약>`
- 요약은 명사형으로 끝내고 마침표를 찍지 않는다 (예: `chore: 환경변수를 .env로 분리`, `chore: 파일 끝 개행 문자 추가`)
- 커밋 하나에는 논리적 변경 하나만 담는다. 리뷰어가 커밋 단위로 따라갈 수 있게 나눈다
- 형식은 `.githooks/commit-msg`가 검사한다. 훅이 거부하면 메시지를 고쳐서 다시 커밋한다
- `git add`로 스테이징한 뒤 다음 명령에서 `git commit`을 실행한다. 한 명령에 함께 두거나 `commit -a`·경로를 주면, 글쓰기 훅이 실행 전의 인덱스를 읽어 커밋할 줄을 보지 못한다(훅)

### PR

- 제목은 이슈 제목과 같다. Squash Merge 후 이 제목이 `main`의 커밋 메시지가 된다
- 본문은 `.github/pull_request_template.md`를 채운다. 섹션과 순서, 빌드 출력 블록, CI 줄 위치는 이전 PR과 같아야 한다(훅)
  - `Closes #<이슈번호>`는 본문의 `📌 관련 이슈`에 쓴다
  - `🧪 테스트 증명`에는 `--rerun-tasks`로 새로 실행한 명령과 결과를 적고, 출력에서 고르거나 다듬은 부분은 밝힌다. CI가 끝나면 `build` 실행 링크를 덧붙인다. 실행하지 않은 테스트를 통과했다고 쓰지 않는다
  - `🧪 테스트 증명`은 빌드 출력 블록 다음에 이 순서로 쓴다: CI 링크(``- CI: [`<짧은 해시>`의 `build` 성공 실행](<실행 URL>)``, PR 마지막 커밋 기준) → 테스트 수와 이번에 추가한 것 → 테스트별 상세 → `bootRun` 같은 수동 확인 → 출력에서 다듬은 부분
  - 락·트랜잭션·공유 자원과 무관한 변경이면 `⚡ 성능 · 동시성` 섹션을 삭제한다
  - `💭 결정 · 고민 사항`에는 선택한 방식, 이유, 버린 대안을 적는다
- PR을 열기 전에 문서만 바꿨어도 PR 마지막 커밋에서 `scripts/verify-pr.sh`를 통과시킨다. 통과 기록이 지금 커밋의 것이 아니면 `gh pr create`가 막힌다(훅). 꺼져 있는 Compose 서비스는 띄우고, 확인한 뒤 이번 확인에서 새로 켠 서비스만 끈다
- 이슈와 같은 라벨과 마일스톤을 달고, 담당자는 본인으로 지정한다 (`--assignee @me`)
- 머지 조건은 `main` 룰셋이 강제한다: 필수 체크(`build`, `conventional-title`) 통과, 리뷰 스레드 해결
- 머지는 Squash Merge로 하고, 앞뒤로 다음을 확인한다
  - PR 본문을 고친 직후에는 PR 제목 검사가 다시 돌므로 끝날 때까지 기다린다
  - 머지 후 `main` 푸시의 `build`가 통과하는지 확인한다
  - 로컬 브랜치는 내용이 `main`의 머지 커밋과 같은지 확인한 뒤 지운다. Squash Merge라 `git branch -D`로 지운다

### 의존성 갱신 PR

- GitHub Actions 버전은 Dependabot이 매달 확인하고, 바뀐 액션을 PR 하나로 묶어 연다. Gradle(`/`)과 npm(`/frontend`)은 버전 갱신을 받지 않고(`open-pull-requests-limit: 0`), 알려진 취약점을 고치는 보안 갱신만 생태계마다 PR 하나로 묶어 연다(`.github/dependabot.yml`). 라벨(🔧 Chore)과 담당자는 설정이 붙인다
- 취약점 알림은 저장소 설정의 Dependabot alerts, Dependabot security updates, 그리고 Gradle 의존성을 빌드해 올리는 Automatic dependency submission이 켜져 있어야 온다. Spring Boot가 버전을 정하는 Gradle 간접 의존성(Tomcat, Jackson 등)의 알림에는 Dependabot이 PR을 열지 못하므로, 알림을 보면 이슈를 만들어 Spring Boot 패치 버전을 올린다. 이때 Dependabot이 보안 갱신을 시도한 실행은 Actions에 실패로 남는다. 알림이 없다는 것만으로는 확인한 것이 아니다. 의존성 그래프가 지금 `main`의 Gradle 의존성을 담고 있어야 알림이 그 상태를 검사한 것이다. `timeout 30 gh api 'repos/{owner}/{repo}/dependency-graph/sbom'`에 나온 `tomcat-embed-core` 같은 Spring Boot 관리 의존성의 버전이 `main`에서 `./gradlew dependencies`로 푼 버전과 같은지 본다. 다르면 Automatic dependency submission이 아직 반영되지 않은 것이라, Actions의 "Automatic Dependency Submission (Gradle)" 실행을 확인하고 반영될 때까지 알림을 믿지 않는다
- 앱에 들어가지 않는 빌드 도구의 의존성(Gradle 플러그인이 끌어오는 라이브러리 등)에만 걸린 알림은, 그 기능을 쓰지 않으면 버전을 강제로 올리지 않고 "취약한 코드를 쓰지 않음"으로 닫는다. 닫기 전에 어느 경로로 들어왔는지와 그 기능을 쓰지 않는다는 근거를 보여 주고 사용자 승인을 받는다
- Dependabot PR 제목은 영어라 `conventional-title` 검사를 통과하지 못한다. 머지 전에 제목을 `chore: GitHub Actions 버전 갱신 (<바뀐 액션 요약>)`, `chore: <패키지> 보안 갱신 (<권고 요약>)`처럼 한국어로 고치고, 진행 중인 마일스톤을 단다
- CodeRabbit은 봇이 연 PR을 리뷰하지 않으므로 사람이 확인한다. 릴리스 노트에 깨지는 변경이 있는지, `build`가 통과하는지 확인하고 사용자 승인을 받아 Squash Merge한다. 액션은 바뀐 커밋 해시가 버전 주석의 태그 커밋과 같은지, 보안 갱신은 올린 버전이 PR이 가리키는 권고를 고친 버전인지도 본다. 서버 의존성이 바뀌면 부하 측정 조건이 바뀌므로(`docs/perf/load-test.md` 4절), 전후를 비교하는 동안에는 머지를 미룰 수 있다
- 나온 지 2주가 안 된 릴리스로 올리는 PR은 릴리스 뒤 2주가 지날 때까지 머지를 미룬다(#12 에서 정한 기준). 보안 갱신은 이 기준보다 먼저 판단해 사용자에게 묻는다
- 리뷰 스레드가 생기면 다른 PR처럼 `/review-fix`로 처리한다

### GitHub에 쓰는 글

- 이슈에는 문제와 요구사항만 쓴다. 해결 방법, 선택한 방식, 검증 결과는 PR에 쓴다
- 이슈의 `📋 상세 내용 & 요구사항`에는 할 일을, `✅ 완료 조건`에는 다 됐는지 확인하는 방법을 쓴다
- `💭 결정 · 고민 사항`은 이유를 앞에 두고 "~해서 ~하기로 했다"로 쓴다. "~때문이다"로 끝내지 않는다(훅)
- 이슈·PR 번호 뒤에 한글을 바로 붙이지 않고 `#12 에서`처럼 띄어 쓴다. 붙이면 링크가 걸리지 않는다(훅)
- 이슈·PR 제목에는 `P0` 같은 단계 코드나 약어를 단독으로 쓰지 않고 무엇인지 드러나는 말로 쓴다. 본문에서는 처음 나올 때 `기본 예약 흐름(P0)`처럼 이름을 붙이고, 그 뒤로는 코드만 써도 된다. 마일스톤 필드와 `🗂 로드맵 단계`에는 마일스톤 제목을 그대로 쓴다(제목의 단계 코드는 훅)
- 저장소에 남는 글에는 개발자 개인의 목적을 쓰지 않는다. 결정 이유는 고객, 문제, 운영 같은 기술과 제품 근거로 쓴다. 없는 고객이나 판매를 있는 것처럼 쓰지 않고, 검증하지 않은 가설은 가설로 적는다(개인 목적 낱말은 훅)
- 저장소에 없는 자료(외부 리뷰 보고서, 개인 노트, AI 메모리)를 근거나 출처로 쓰지 않는다. 읽는 사람이 열어 볼 수 없다. 그 자료에서 온 사실은 저장소 안의 근거(코드, 명세 절, PR·이슈 번호, 측정 결과 파일)로 다시 대고 쓴다(훅)

### 코드 리뷰 (CodeRabbit)

- PR을 열면 CodeRabbit이 리뷰한다. 리뷰는 `/review-fix`로 처리한다
- 리뷰 설정은 `.coderabbit.yaml`에 있다. CodeRabbit은 이 파일도 리뷰 기준으로 읽으므로, 컨벤션은 여기에만 적고 `.coderabbit.yaml`에는 여기에 없는 리뷰 지침만 둔다
- 지적을 그대로 받아들이지 않는다. 이 파일의 원칙에 비춰 반영, 보류, 반박 중 하나로 판단하고 이유를 남긴다
- 반영 커밋도 일반 커밋과 같은 규칙을 따른다. 무엇을 바꿨는지 드러나게 쓴다
- CodeRabbit에게 쓰는 답글과 댓글은 반말로 쓴다. 이유를 앞에 두고 "~해서 ~했어", "~하다고 판단해서 ~로 결정했어"로 쓴다. "맞는 지적이야" 같은 평가로 시작하지 않고, 한 답글 안에서 "~했다"와 "~했어"를 섞지 않는다(존댓말 어미와 평가하는 첫마디는 훅)
- 반영한 지적에도 무엇을 고쳤는지 커밋 해시와 함께 답글로 남긴다. 반박·보류한 지적에는 이유를 남긴다
- 리뷰 스레드는 직접 해결 처리하지 않는다. CodeRabbit이 답글과 새 커밋을 확인해 해결하게 한다. 해결되지 않으면 그 스레드에서 `@coderabbitai`로 다시 확인해 달라고 요청한다
- CodeRabbit은 자기 스레드가 모두 해결되면 자동으로 승인한다. 바뀌지 않은 줄에 대한 지적은 스레드가 생기지 않고 리뷰 본문에 접혀 들어가며(Outside diff range comments), 사전 병합 체크 경고와 함께 승인을 막지 않는다. 그래서 승인 뒤에도 마지막 리뷰 본문과 사전 병합 체크를 따로 확인한다

## 마일스톤

- GitHub 마일스톤(P0~P7)이 로드맵의 진실의 원천이다. 각 단계의 범위와 릴리스 버전은 마일스톤 설명에 있다. 이 파일에 복사하지 않고 필요할 때 조회한다:
  `timeout 30 gh api 'repos/{owner}/{repo}/milestones' --jq '.[] | "\(.title)\n  \(.description)"'`
- 모든 이슈와 PR은 마일스톤 하나에 속한다
- 작업 중인 이슈의 마일스톤 범위를 넘는 구현을 하지 않는다. 다음 단계에 필요한 기능이나 인프라(메시지 브로커, 서비스 분리 등)를 미리 넣지 않고, 필요하면 별도 이슈로 제안한다
- P0~P6은 모듈러 모놀리스로 진행하고, 서비스 분리는 P7에서 측정으로 필요할 때만 한다. 분리하면 전후를 같은 조건의 수치로 비교한다

### 마일스톤 완료 기준

마일스톤은 아래 다섯 가지를 모두 채워야 닫는다. 마일스톤 설명의 `제외`에 다음 단계로 넘긴다고 적은 기준만 예외로 그 단계에서 채우고, 릴리스 노트에 어떤 기준을 어느 단계로 넘겼는지 적는다(예: v0.1.0은 측정과 관측을 P1로 넘겼다). 각 PR은 자신에게 해당하는 항목을 PR 본문의 `🏁 완성도` 섹션에 적는다.

1. 테스트: 동시성 테스트와 실제 MySQL(그 단계에서 쓰는 다른 저장소 포함)을 띄운 통합 테스트
2. 측정: 같은 조건의 k6 부하 테스트로 적용 전후 수치 비교
3. 실패 시나리오: 정상 경로뿐 아니라 실패할 때의 동작(만료 경합, 타임아웃, Redis 장애 등)
4. 관측: 그 현상이 메트릭·대시보드에서 보인다
5. 기록: 선택한 방식, 이유, 버린 대안. 마일스톤을 대표하는 결정은 `docs/adr/NNNN-<제목>.md`로 남긴다

마일스톤을 닫을 때는 README의 수치와 설명을 그 시점 기준으로 갱신하고, 마일스톤 설명의 버전으로 GitHub 릴리스(태그 포함)를 만든다. 릴리스 노트에는 그 단계의 측정 수치(TPS, p99, 초과 판매 건수)를 적는다. 측정을 다음 단계로 넘긴 마일스톤은 잰 수치만 적고, 재지 않은 수치에는 어느 단계에서 재는지 적는다(v0.1.0은 초과 판매 0건을 동시성 테스트 결과로 적고 TPS·p99는 P1에서 잰다고 적었다):
`timeout 30 gh release create <버전> --title "<버전> · <마일스톤 제목>" --generate-notes`

측정 원본(k6 요약 JSON)은 저장소에 커밋하지 않으므로(`docs/perf/load-test.md` 7절), 그 단계에서 커밋한 결과 요약이 가리키는 측정 폴더의 `summary.json`을 측정 ID 폴더째 묶어 같은 릴리스에 올린다:
`tar czf <버전>-k6-summaries.tar.gz -C perf/out <측정 ID>/summary.json ...` 후 `timeout 30 gh release upload <버전> <버전>-k6-summaries.tar.gz`

## 동시성 · 설계 원칙

- 초과 판매 방지는 처리량이나 응답 속도와 맞바꾸지 않는다. 좌석 상태를 바꾸는 코드에는 동시성 테스트가 함께 있어야 한다
- 좌석 선점은 `AVAILABLE → HELD` 상태 전이로 표현하고, 만료는 `held_until`로 판단한다. 락은 이 전이를 보호하는 수단이다
- 외부 I/O(결제 등)를 락 구간이나 DB 트랜잭션 안에 두지 않는다
- 도메인(queue, booking, payment) 간에 테이블을 조인하지 않는다. 다른 도메인은 인터페이스나 이벤트로만 호출한다. 이후 서비스 분리를 위한 경계다
- 성능 관련 변경은 수치(TPS, p99, 초과 판매 건수)로 전후를 비교한다. 측정 없이 "빨라졌다"고 쓰지 않는다

## 코드 컨벤션

- 들여쓰기는 공백 4칸, YAML은 2칸이다. `.editorconfig`를 따른다
- 패키지 루트는 `com.openrun.reservation`이다
- 엔티티
  - `BaseEntity`를 상속하고 생성·수정 시각은 JPA Auditing으로 채운다
  - `@Setter`, `@Data`를 쓰지 않는다. 상태 변경은 의도가 드러나는 도메인 메서드로 한다 (예: `seat.hold(userId, heldUntil)`)
  - 기본 생성자는 `@NoArgsConstructor(access = AccessLevel.PROTECTED)`로 둔다
- 의존성 주입은 생성자 주입(`@RequiredArgsConstructor`)만 쓴다
- `@Transactional`은 서비스 계층에 두고, 조회 전용 메서드는 `readOnly = true`로 둔다
- `open-in-view: false`가 전제다. 지연 로딩은 트랜잭션 안에서 끝낸다
- 요청·응답 DTO는 `record`로 만든다
- 불필요한 주석, 주석 처리된 코드, 디버깅용 출력을 남기지 않는다

## 테스트

- 동시성 테스트는 `ExecutorService`와 `CountDownLatch`로 N개 스레드를 동시에 출발시키고, 성공 건수와 최종 좌석 상태를 함께 검증한다
- 테스트 메서드에는 한국어 `@DisplayName`으로 검증하는 행위를 적는다
- 버그를 고칠 때는 재현 테스트를 먼저 작성해 실패를 확인한 뒤 수정한다
- 테스트를 통과시키려고 단언을 지우거나 약하게 하거나 테스트를 건너뛰게(`@Disabled`, `it.skip`) 하지 않는다. 기존 테스트를 바꿀 때는 이유를 PR 본문에 적는다

## 설정 · 보안

- 프로필은 `application.yml`(공통), `application-local.yml`, `application-prod.yml`로 나뉜다. 베이스 설정에 `spring.profiles.active`를 넣지 않는다
- `.env`는 필수이며 커밋하지 않는다. 새 환경변수를 추가하면 `.env.example`에 키를 함께 추가한다
- Claude Code의 `.env` 읽기 차단은 파일 도구와 `cat` 같은 주요 명령에만 적용되고 모든 접근을 막지는 못한다. `.env`에는 로컬 개발용 값만 둔다
- 새 의존성을 추가할 때는 이유를 먼저 설명하고 확인을 받는다

## 작업 방식

- 응답은 한국어로 한다(첫 문장은 훅)
- `gh` 명령은 `timeout 30`(긴 목록·graphql은 `timeout 60`)을 붙여 실행한다. GitHub에 쓰는 명령이 시간 초과로 끊기면 다시 보내기 전에 결과를 조회한다. 받아 고친 본문은 받기·고치기를 먼저 실행하고, 다음 명령에서 `test -s <파일> && timeout 30 gh … edit --body-file <파일>`로 올린다. 글쓰기 훅이 올릴 본문을 실행 전에 읽어야 해서 받기와 올리기를 한 명령에 두지 않는다(훅)
- 직접 띄운 프로세스만 PID나 포트로 끈다. `pkill`, `killall`처럼 이름으로 끄지 않는다(훅)
- 문서와 PR 본문은 `~한다` 체로 쓰고 마케팅성 문구를 쓰지 않는다
- 여러 파일에 걸친 변경은 구현 전에 계획을 먼저 보여준다
- 숫자, 파일, 설정, 라이브러리 API·버전과 동작은 기억에 기대지 않고 코드, 문서, 명령으로 확인한 뒤 쓴다. 라이브러리 문서는 Context7 같은 공식 문서 조회로 확인한다
