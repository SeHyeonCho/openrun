---
name: open-pr
description: 현재 이슈 브랜치의 커밋과 빌드를 점검하고, PR 템플릿을 채워 이슈와 같은 라벨·마일스톤으로 PR을 연다.
disable-model-invocation: true
allowed-tools: Bash(git status *) Bash(git log *) Bash(git diff *) Bash(gh issue view *) Bash(./gradlew *) Bash(scripts/verify-pr.sh *)
---

# PR 열기

## 현재 브랜치

!`git branch --show-current`

## main 이후 커밋

!`git log --oneline main..HEAD`

## 작업 트리

!`git status --short`

## 절차

1. 브랜치 이름이 `<type>/<번호>-<요약>` 형식인지 확인하고, 번호로 이슈를 조회한다: `timeout 30 gh issue view <번호>`. 형식이 다르면 멈춘다.
2. 커밋되지 않은 변경이 있으면 멈추고 알린다.
3. 커밋 목록을 점검한다. 커밋 형식이 틀렸거나 이슈와 무관한 변경이 섞여 있으면 PR을 열지 않고 어떻게 할지 묻는다. 히스토리 재작성은 승인을 받은 뒤에만 한다.
   - 바뀐 파일 목록(`git diff --name-only main...HEAD`)을 이슈 요구사항과 하나씩 대조해, 요구사항에 없는 파일이 섞이지 않았는지 본다
   - 로컬 실행에 필요한 환경변수(`application.yml`, `application-local.yml`, `docker-compose.yml`의 `${...}`)가 새로 생겼으면 `.env.example`에 키가 있는지 본다
4. 앱 확인에 쓸 Compose 서비스를 준비한다. 문서만 바꿨어도 한다.
   - 다른 세션의 확인과 겹치지 않게 `mkdir /tmp/openrun-bootrun.lock`으로 잠금을 잡고 시작한다. `TMPDIR`는 세션마다 다를 수 있어 고정 경로를 쓴다. 이미 있으면 다른 세션이 확인 중이거나 이전 확인이 비정상 종료된 것이라, 지우지 말고 사용자에게 묻는다
   - 잠금을 잡은 뒤에 `docker compose ps --services --status running`으로 이미 켜져 있는 서비스를 기록한다
   - 이미 켜져 있는 서비스는 다른 세션이 쓰고 있을 수 있어 건드리지 않는다
   - 꺼져 있는 서비스는 서비스마다 `docker compose up -d --force-recreate <서비스>`로 지금 설정에 맞게 새로 만들어 띄운다. 꺼져 있던 컨테이너는 예전 설정을 들고 있을 수 있다. 모든 서비스가 healthy가 될 때까지 기다린다
5. PR 전 검증을 실행한다: `scripts/verify-pr.sh --lock-held`
   - 스크립트가 작업 트리가 깨끗한지 확인하고, `frontend/`가 바뀌었으면 `npm ci && npm test && npm run build`, 이어서 `./gradlew build --rerun-tasks`, 마지막으로 `bootRun`(local 프로필)으로 마이그레이션 검증·`Started`와 데이터를 바꾸지 않는 요청 3개(DB에서 고른 회차의 좌석 조회 200, 없는 회차 좌석 조회 404, 없는 주문 조회 404. 샘플 데이터가 늦게 커밋될 수 있어 DB에 회차가 생길 때까지 60초 안에서 기다린다)를 확인한 뒤 자기가 띄운 앱만 끈다
   - 통과하면 `.git/openrun-pr-check`에 커밋 해시와 결과 요약(빌드 출력 줄, 테스트 수, 앱 확인)을 남긴다. `gh pr create`는 이 기록이 지금 커밋일 때만 실행된다(`.claude/hooks/bash_guard.py`). 커밋을 더하면 다시 실행한다
   - 실패하면 PR을 열지 않고 원인을 보고한다. Docker가 꺼져 있어 Testcontainers가 실패하면 Docker를 먼저 켜자고 제안한다. 켜져 있던 서비스의 설정이 지금 설정과 달라 앱 확인이 실패하면, 그 서비스를 다시 만들지 말고 사용자에게 먼저 묻는다
   - 사용자에게 화면 확인을 부탁할 때는 공연 조회 응답으로 판매 기간 안이고 남은 좌석이 있는 회차를 먼저 찾아, 그 공연으로 안내한다
   - 끝나면 4번에서 새로 켠 서비스만 묻지 않고 `docker compose stop <서비스>`로 끈다. 그사이 잠금 밖의 세션이 쓰기 시작했으면 그 세션의 연결이 끊기지만, 데이터는 남아 있어 다시 켜면 된다. 원래 켜져 있던 서비스는 그대로 둔다
   - 마지막에 `rmdir /tmp/openrun-bootrun.lock`으로 잠금을 푼다. 검증이 중간에 실패해도 서비스를 정리한 뒤 잠금을 푼다
6. `.github/pull_request_template.md`를 읽고 본문을 채운다.
   - 쓰기 전에 직전에 머지한 PR 본문을 `timeout 30 gh pr view <번호> --json body --jq .body`로 꺼내 섹션 모양을 맞춘다. 본문을 고치거나 줄인 뒤에도 다시 대조한다
   - `📌 관련 이슈`: `Closes #<번호>`
   - `✨ 변경 사항`: `git diff main...HEAD`를 기준으로 무엇이 바뀌었는지 요약한다. 커밋 목록을 그대로 옮기지 않는다
   - `🧪 테스트 증명`: 5번 검증 기록(`.git/openrun-pr-check`)에 남은 명령과 결과만 적는다. 빌드 출력 블록 다음은 CLAUDE.md의 순서를 따른다(CI 링크 → 테스트 수와 이번에 추가한 것 → 테스트별 상세 → `bootRun` 같은 수동 확인 → 출력에서 다듬은 부분). 테스트 수는 검증 기록의 집계(테스트 결과 XML)를 쓴다. CI 링크는 PR을 연 뒤 빌드가 끝나면 넣는다. CodeRabbit이 리뷰하는 중이면 리뷰가 끝난 뒤에 넣는다(`/review-fix` 6번)
     - 빌드 출력 블록은 `$ ./gradlew build --rerun-tasks` 다음에 `> Task :compileJava`, `:bootJar`, `:compileTestJava`, `:test`, `:build` 다섯 줄과 `BUILD SUCCESSFUL in Ns`, `N actionable tasks: N executed`를 둔다. 줄이지 않는다
     - `frontend/`를 바꾼 PR은 같은 블록에서 서버 빌드 앞에 `$ (cd frontend && npm ci && npm test && npm run build)`의 테스트 수와 빌드 결과를 둔다
   - `⚡ 성능 · 동시성`: 락·트랜잭션·공유 자원 변경이 없으면 섹션을 삭제한다. 있으면 실제로 확인한 항목만 체크하고, 측정하지 않은 수치 칸은 비워 둔다
     - 체크 세 개 다음에 지표 표를 두고, 처리량·p99 칸은 측정하기 전까지 비운다. 초과 판매의 After 칸은 이 브랜치의 동시성 테스트가 실제로 0을 확인했을 때만 0으로 적는다. Before 칸은 기준 브랜치(`main`)에서 같은 동시성 테스트로 0을 확인했을 때만 0으로 적고, 그 테스트가 이번에 새로 생겨 기준 브랜치에 없으면 비운다. 처리량·p99를 모두 비웠으면 표 아래에 "처리량과 지연은 이 PR에서 측정하지 않았다."를 두고, 하나라도 채웠으면 어떤 측정의 값인지와 결과 파일(`docs/perf/results/`), 비운 칸의 이유를 적는다. After 칸을 0으로 적었을 때만 "초과 판매 0은 동시성 테스트 결과다."를 덧붙인다. 동시성 테스트를 돌리지 않았으면 이 문장을 넣지 않는다. After(이 브랜치)가 0이 아니면 이 변경에서 초과 판매가 일어난 것이라 PR을 열지 않고 원인을 보고한다. Before(기준 브랜치)만 0이 아니면 이 PR이 고치려는 문제일 수 있어 멈추지 않고 그 값을 적는다
   - 본문을 줄여 달라는 요청은 상세 목록과 결정 개수 같은 내용을 줄이라는 뜻이다. 빌드 블록, 테스트 증명 순서, 성능 표 같은 고정된 모양은 그대로 둔다
   - `🏁 완성도`: CLAUDE.md의 마일스톤 완료 기준 중 이 PR이 실제로 채운 항목만 남긴다. 실패 시나리오는 어떤 경우를 검증했는지 구체적으로 적는다. `💭 결정 · 고민 사항`을 쓰므로 `- [x] 기록: 아래 결정 사항`은 늘 해당해, 섹션은 지우지 않는다(훅이 검사)
   - `💭 결정 · 고민 사항`: 선택한 방식, 이유, 버린 대안
   - `✅ 체크리스트`: 실제로 확인한 항목만 체크한다
   - 다 쓴 뒤 본문의 수치(테스트 수, 빌드 시간, 측정값)와 "확인했다"고 쓴 주장을 5번 검증 기록과 하나씩 다시 대조한다
   - HTML 주석은 지운다
7. PR 제목은 이슈 제목을 그대로 쓰고, 라벨과 마일스톤은 이슈에서 복사한다. 담당자는 본인으로 지정한다.
8. 푸시하고 PR을 연다. 묻는 때는 CLAUDE.md "역할"을 따른다.
   `git push -u origin <브랜치>`
   `timeout 30 gh pr create --base main --title "<제목>" --body-file <임시 파일> --label "<라벨>" --milestone "<마일스톤 제목>" --assignee @me`
9. PR URL과 본문 요약(바꾼 것, 테스트 결과, 결정 사항)을 알려주고, 쓸 수 있는 환경이면 PR의 자동 수정(Auto-fix)을 켜 CI와 리뷰 결과를 이 세션이 받게 한다. CI와 CodeRabbit 리뷰가 끝나면 `/review-fix` 절차로 이어 간다.
