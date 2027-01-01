---
name: review-fix
description: 현재 브랜치 PR에서 해결되지 않은 CodeRabbit 리뷰를 가져와 항목별로 반영 여부를 판단하고, 반영할 항목을 컨벤션에 맞는 커밋으로 고친 뒤 답글을 단다.
disable-model-invocation: true
allowed-tools: Bash(gh pr view *) Bash(gh api graphql *) Bash(gh run list *) Bash(git status *) Bash(git diff *) Bash(git log *) Bash(./gradlew *)
---

# CodeRabbit 리뷰 반영

## 현재 PR

!`timeout 30 gh pr view --json number,title,url --jq '"#\(.number) \(.title)\n\(.url)"' || echo "현재 PR을 조회하지 못했다(열린 PR이 없거나 조회가 시간 초과로 끊겼다). 다시 실행하거나 PR 번호로 조회한다"`

## 절차

Dependabot이 연 PR은 본문이 템플릿이 아니고 CodeRabbit이 리뷰를 건너뛰기도 해서 아래 세 가지가 다르다.

- 본문을 고치는 6번과 9번은 하지 않는다. 스레드가 없는 지적을 반영하지 않기로 했으면 그 이유는 PR 댓글로 남긴다
- 10번은 PR 마지막 커밋의 CodeRabbit 체크가 끝나면 한다(7번 명령). 봇이 연 PR이라는 이유로 리뷰를 건너뛴 것도 끝난 것으로 본다. 한도에 걸려 건너뛴 것은 맨 아래 "CodeRabbit이 예상과 다르게 동작할 때"를 따른다
- 머지를 묻는 조건은 11번 대신 CLAUDE.md "의존성 갱신 PR"을 따른다

1. 지적을 모은다. 지적은 해결되지 않은 스레드, 리뷰 본문에만 있는 지적, 통과하지 못한 사전 병합 체크를 모두 말한다. 조회 명령이 실패하면 지적이 없는 것으로 보지 않고 다시 실행한다. 스레드는 아래 명령으로 가져온다. `<번호>`는 위 PR 번호다.
   ```
   timeout 60 gh api graphql --paginate -F owner='{owner}' -F name='{repo}' -F number=<번호> -f query='
     query($owner: String!, $name: String!, $number: Int!, $endCursor: String) {
       repository(owner: $owner, name: $name) {
         pullRequest(number: $number) {
           reviewThreads(first: 100, after: $endCursor) {
             pageInfo { hasNextPage endCursor }
             nodes {
               id
               isResolved
               isOutdated
               path
               line
               comments(first: 100) { nodes { databaseId author { login } body } }
             }
           }
         }
       }
     }'
   ```
   - 스레드는 `isResolved`가 false이고, 첫 댓글 작성자 login이 `coderabbitai`로 시작하는 것만 본다
   - CodeRabbit은 diff 범위 밖 지적과 사소한 지적(Nitpick) 등을 스레드 없이 리뷰 본문에 넣는다. 승인과 스레드 답글도 본문이 빈 리뷰로 쌓여 마지막 리뷰만 보면 앞 리뷰의 지적을 놓치므로, 모든 리뷰의 시각, 판정, 커밋, 본문을 출력한다:
     `timeout 60 gh api --paginate 'repos/{owner}/{repo}/pulls/<번호>/reviews?per_page=100' --jq '.[] | select(.user.login | startswith("coderabbitai")) | "== \(.submitted_at) \(.state) \(.commit_id[0:7])", .body'`
   - 사전 병합 체크는 요약 댓글(CodeRabbit이 이 PR에 처음 단 댓글)의 `Pre-merge checks`에서 본다. `Passed`가 아니면(경고, 실패, 결론 없음) 통과하지 못한 것이다. 새 커밋의 리뷰가 끝나기 전에는 이전 커밋의 결과가 남아 있다:
     `timeout 30 gh api 'repos/{owner}/{repo}/issues/<번호>/comments?per_page=100' --jq '[.[] | select(.user.login | startswith("coderabbitai"))] | first | .body'`
2. 항목마다 반영, 보류, 반박 중 하나로 판단한다.
   - 동시성·정합성 지적을 가장 먼저 본다. 재현 테스트로 지적이 맞는지 확인할 수 있으면 확인한 뒤 판단한다
   - CLAUDE.md 원칙과 충돌하는 제안은 반영하지 않는다. 예: 외부 I/O를 트랜잭션 안으로 넣는 제안, 동시성 테스트 없이 락 범위를 바꾸는 제안, 엔티티에 `@Setter`를 추가하는 제안
   - 이슈의 마일스톤 범위를 넘는 개선 제안은 보류하고 별도 이슈 후보로 적는다
   - outdated 스레드는 현재 코드에도 해당하는지 확인한다
   - 문서 지적도 그대로 받지 않는다. 지적이 말하는 모순이나 빈틈이 실제로 있는지 그 문서와 관련 코드·문서를 읽어 먼저 확인한다
3. 판단 결과를 표로 보여준다: 위치 | 지적 요약 | 판단 | 이유. CLAUDE.md "역할"에서 따로 묻기로 한 일에 드는 항목은 답을 받은 뒤 고치고, 나머지는 묻지 않고 이어서 처리한다.
4. 반영하기로 한 항목을 고친다. 커밋은 변경 성격별로 나누고 CLAUDE.md 커밋 규칙을 따른다 (예: `fix: 홀드 만료 시각 비교 경계값 수정`). "리뷰 반영"처럼 무엇을 바꿨는지 드러나지 않는 메시지는 쓰지 않는다.
   - 지적한 줄만 고치지 않는다. 고치기 전에 같은 규칙이 나오는 곳(같은 문서의 다른 절, 기능 명세·API 명세·ADR, 코드와 테스트)을 검색해 함께 맞춘다. 코드라면 고친 메서드를 부르는 곳과 같은 조건을 쓰는 곳, 관련 테스트를 본다
   - 고친 문장을 경우별로 다시 읽는다. 누가(주문을 만든 구매자, 다른 구매자, 로그인하지 않음), 주문 상태(선점, 확정, 취소, 만료), 시점(기한 전후)을 조합해 새 문장이 틀리게 읽히는 경우가 없는지 본다
   - 다른 곳에 이미 있는 규칙은 다시 풀어 쓰지 않고 그곳을 가리킨다. 경우를 하나씩 덧붙이면 덧붙인 문장이 다른 규칙과 부딪친다
   - 지적이 하나여도 고친 뒤 문서·코드 전체를 다시 읽어, 같은 종류의 빈틈(두 가지로 읽히는 규칙, 정해지지 않은 경우)을 함께 고친다. 규칙 문서는 절차를 덧붙이지 않고 결과 조건(정의)을 먼저 쓰고, 절차는 그 조건을 찾는 방법으로 쓴다
   - 3번 판단 표를 보여 줄 때 함께 고칠 곳과 점검했지만 고치지 않은 곳을 같이 적는다
5. 반영한 커밋을 `/open-pr` 4·5번대로 검증한다(`scripts/verify-pr.sh`). 서버 빌드만 따로 돌리면 화면 테스트와 앱 실행 확인이 이전 커밋의 결과로 남는다. 통과하지 못하면 push하지 않고 보고한다.
6. push하기 전에 PR 본문을 로컬 `HEAD`에 맞춰 올린다. push하면 이 커밋이 PR 마지막 커밋이 된다. 리뷰가 도는 동안에는 본문을 고치지 않는다. 고치면 사전 병합 체크가 결론 없음(`Inconclusive`)이 되어 승인이 막힐 수 있다(#123).
   - 먼저 로컬 브랜치가 PR 마지막 커밋을 담고 있는지 본다. `git fetch` 뒤 `git status -sb`에 `behind`가 나오면 다른 곳에서 push한 커밋이 빠진 것이라, 그 커밋을 합치고 5번부터 다시 한다
   - 변경 내용은 리뷰를 반영한 지금의 변경(`git diff main...HEAD`)에 맞춘다. 섹션마다 쓰는 법은 `/open-pr` 6번과 같다. 반영하지 않은 주요 지적과 그 이유는 `💭 결정 · 고민 사항`에 추가한다
   - `🧪 테스트 증명`의 빌드 출력 블록, 테스트 수, `bootRun` 확인에는 로컬 `HEAD`에서 `scripts/verify-pr.sh`를 통과한 결과를 둔다. 그런 결과가 없으면 5번부터 한다. 이전 커밋의 CI 줄은 지운다
   - 본문은 로컬에 남은 초안이 아니라 `timeout 30 gh pr view <번호> --json body --jq .body`로 받은 지금 본문을 고친다. 받은 파일은 남겨 두고 새 파일에 고친다. 받기·고치기를 먼저 실행하고, 다음 명령에서 `test -s <파일> && timeout 30 gh pr edit <번호> --body-file <파일>`로 올린다(글쓰기 훅이 올릴 본문을 읽을 수 있게)
7. PR에 아직 없는 커밋이 로컬 브랜치에 있으면 push한다. CodeRabbit이 새 커밋을 다시 리뷰한다.
   - push가 실패하면 원인을 고치고 6번부터 다시 한다. 고치지 못해 멈출 때는 6번에서 받아 둔 본문을 다시 올려, 본문이 PR에 없는 커밋을 설명한 채로 남지 않게 한다. 성공했는지 알 수 없으면 PR 마지막 커밋(`headRefOid`)이 로컬 `HEAD`와 같은지로 본다
   - 리뷰가 끝났는지는 리뷰 본문 문구가 아니라, PR 마지막 커밋의 CodeRabbit 체크가 `completed success`이고 새 리뷰의 커밋(1번 리뷰 명령)이 PR 마지막 커밋과 같은지로 판단한다:
     `head=$(timeout 30 gh pr view <번호> --json headRefOid --jq .headRefOid) && test -n "$head" && timeout 30 gh api "repos/{owner}/{repo}/commits/$head/check-runs" --jq '.check_runs[] | select(.name == "CodeRabbit") | "\(.status) \(.conclusion) \(.output.title)"'`
   - `completed neutral`이나 `completed skipped`면 리뷰를 건너뛴 것이고, 까닭은 뒤에 나오는 체크 제목에 있다. `Review rate limited`는 한도, `bot user not eligible for review`는 봇이 연 PR, `Already reviewed the last commit`은 이미 리뷰한 커밋이라 건너뛴 것이다(그 커밋의 리뷰는 끝나 있다)
   - 푸시 직후에는 체크가 아직 없어 명령이 성공하고 아무것도 출력하지 않는다. 이때나 `completed`가 아닐 때는 나중에 다시 본다. 명령이 실패하면 판단하지 말고 다시 실행한다
8. 모든 스레드에 답글을 달고 무엇을 썼는지 알린다. 말투는 CLAUDE.md의 CodeRabbit 답글 규칙(반말, 이유를 앞에, 평가로 시작하지 않음)을 따른다:
   `timeout 30 gh api -X POST 'repos/{owner}/{repo}/pulls/<번호>/comments/<databaseId>/replies' -f body='<답글>'`
   - 반영한 스레드에는 무엇을 고쳤는지 커밋 해시와 함께 쓴다
   - 반박·보류한 스레드에는 이유를 쓴다. 보류 항목은 `/new-issue`로 이슈를 만들자고 제안한다
   - 스레드는 직접 해결 처리하지 않는다. CodeRabbit이 답글과 새 커밋을 확인해 해결한다
9. 리뷰가 끝나면 PR 마지막 커밋의 CI 줄 ``- CI: [`<짧은 해시>`의 `build` 성공 실행](<실행 URL>)``를 본문의 빌드 출력 블록 바로 아래에 넣는다. CI 줄은 이것 하나만 둔다. 본문을 받아서 고치고 올리는 방법은 6번과 같다.
   - 실행 URL은 아래 명령으로 찾는다. 명령이 성공하고 아무것도 출력하지 않으면 성공한 실행이 아직 없는 것이라, 빌드가 끝난 뒤 다시 찾는다. 명령이 실패하면(PR 마지막 커밋 해시를 받지 못함) 판단하지 말고 다시 실행한다:
     `head=$(timeout 30 gh pr view <번호> --json headRefOid --jq .headRefOid) && test -n "$head" && timeout 30 gh run list --workflow build.yml --commit "$head" --status success --limit 1 --json url --jq '.[].url'`
10. 1번대로 지적을 다시 모아, 아직 판단하지 않은 것이 있는지 확인한다. 푸시했으면 새 커밋의 리뷰가 끝난 뒤에 한다. 바뀌지 않은 줄에 대한 지적(Outside diff range comments)과 사전 병합 체크 경고는 스레드가 없고 승인을 막지도 않으므로, CodeRabbit이 승인했어도 확인한다.
   - 판단하지 않은 지적이 있으면 2번부터 다시 한다. 답글을 단 스레드에 CodeRabbit이 새로 단 반론도 판단하지 않은 지적이다
   - 반영, 보류, 반박 가운데 하나로 정해 처리까지 마친 지적은 리뷰 본문이나 스레드에 남아 있어도 다시 하지 않는다
11. PR 마지막 커밋이 아래를 모두 채우면 그 커밋의 해시와 결과 요약을 보여 주고 머지할지 묻는다. 승인을 받으면 CLAUDE.md의 머지 절차대로 한다.
   - 판단하지 않은 지적이 없다(10번)
   - 필수 체크가 통과했다. 실패했으면 원인을 알리고, 고칠 것이 있으면 4번부터 다시 한다
   - PR 본문의 `🧪 테스트 증명`이 이 커밋의 것이다(6번, 9번)
   - CodeRabbit이 이 커밋을 승인했다. 1번 리뷰 명령에서 마지막 판정이 이 커밋의 `APPROVED`인지로 본다(`COMMENTED`는 판정이 아니다)

## CodeRabbit이 예상과 다르게 동작할 때

- 답글에 동의하고도 스레드를 해결하지 않으면, 직접 해결하지 않고 그 스레드에 `@coderabbitai`로 다시 확인해 달라는 답글을 단다
- `@coderabbitai review`는 새 커밋이 없으면 이미 리뷰한 커밋이라며 실행되지 않는다. 판정이 `CHANGES_REQUESTED`로 남아 있으면 미해결 스레드부터 확인한다. CodeRabbit은 자기 스레드가 모두 해결되고 PR 마지막 커밋까지 리뷰했으면 자동으로 승인한다. 이 저장소의 사전 병합 체크 가운데 `적용된 마이그레이션 불변`은 `error` 모드라 실패하거나 결론을 내지 못하면 승인하지 않고, 나머지는 `warning` 모드라 실패해도 승인을 막지 않는다
- 자동 승인이 "이 커밋 리뷰가 경로 필터에 드는 파일을 모두 봤는지 확인하지 못했다"는 이유로 보류되면, 증분 리뷰만 한 경우라 PR에 `@coderabbitai full review`를 요청한다. `@coderabbitai approve`와 `@coderabbitai resolve`는 스레드 답글로도 쓰지 않는다. `.coderabbit.yaml`의 `allow_author_approval: false`는 PR 작성자가 PR 댓글로 쓴 명령만 막고, 스레드 하나를 닫는 답글의 `@coderabbitai resolve`는 막지 않는다
- 스레드가 모두 해결되고 마지막 커밋까지 리뷰했는데 승인하지 않으면 사전 병합 체크부터 본다. 결론 없음인 체크가 있으면, 본문까지 더 고칠 것이 없을 때 PR에 `@coderabbitai run pre-merge checks`를 요청한다. `error` 모드 체크가 통과로 바뀌면 승인이 이어서 나온다(#123)
- 사전 병합 체크가 막는 것도 아니면, 리뷰 본문에만 적은 지적이 승인을 막고 있는지 본다(#121). 작은 수정으로 풀리면 고쳐서 새 커밋으로 다시 리뷰받는다. 고칠 것이 크게 늘거나 이미 정한 결정을 바꿔야 하면 까닭을 알리고 어떻게 할지 묻는다
- 리뷰나 사전 병합 체크를 직접 요청했으면, 끝난 뒤(리뷰는 체크 완료와 새 리뷰가 그 커밋인지로, 사전 병합 체크는 요약 댓글의 결과로 본다) 묻지 않고 요청 댓글과 CodeRabbit이 그 요청에 단 답("Action performed" 등)을 GitHub에서 숨기고, 숨겼다고 알린다(`minimizeComment`, `OUTDATED`). 리뷰 본문, 스레드, 요약 댓글은 숨기지 않는다
- CodeRabbit 체크 제목이 `Review rate limited`이면(7번 명령) 리뷰 한도(시간당 1회)에 걸려 그 커밋을 건너뛴 것이다. 남은 시간은 요약 댓글의 `Next included review available in`에 나온다. 한도가 풀린 뒤 PR에 `@coderabbitai review`를 요청한다
- 위 방법으로도 리뷰나 승인을 받을 수 없으면(리뷰에서 빠지는 파일만 바꿨거나, 반박한 스레드를 CodeRabbit이 계속 열어 두는 경우 등) 계속 기다리지 않고 까닭을 알리고 어떻게 할지 묻는다. PR 작성자는 자기 PR을 승인할 수 없어, 승인 없이 머지하려면 룰셋의 승인 조건을 잠시 풀어야 한다. 저장소 설정이라 사용자가 정한다
