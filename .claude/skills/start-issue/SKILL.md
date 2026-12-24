---
name: start-issue
description: GitHub 이슈 번호를 받아 컨벤션에 맞는 브랜치를 최신 main에서 만들고, 이슈 완료 조건 기준으로 구현 계획을 세운다.
argument-hint: <이슈 번호> [추가 요청]
arguments: [issue]
disable-model-invocation: true
allowed-tools: Bash(gh issue view *) Bash(git status *) Bash(git fetch *) Bash(git switch *) Bash(git pull --ff-only *)
---

# 이슈 #$issue 작업 시작

요청: $ARGUMENTS

## 이슈

!`timeout 30 gh issue view $issue || echo "이슈를 조회하지 못했다. 번호 없이 실행했다면 /start-issue <이슈 번호>로 다시 실행한다"`

## 작업 트리

!`git status --short --branch`

## 절차

1. 이슈를 조회하지 못했으면(번호 없이 실행했거나 없는 번호) 멈추고 `/start-issue <이슈 번호>`로 다시 실행하라고 안내한다. 이슈가 닫혀 있거나 라벨·마일스톤이 없어도 멈추고 알린다.
2. 커밋되지 않은 변경이 있으면 멈추고 어떻게 할지 묻는다.
3. 브랜치 이름을 정한다: `<type>/$issue-<영문 kebab-case 2~5단어>`. type은 이슈 제목의 type을 그대로 쓴다.
4. 최신 main에서 분기한다.
   `git switch main && git pull --ff-only && git switch -c <브랜치>`
5. 이슈의 요구사항과 완료 조건을 기준으로 구현 계획을 세운다.
   - 바꿀 파일과 커밋 단위를 순서대로 나열한다. 커밋 메시지 초안도 함께 적는다
   - 이슈 마일스톤의 범위를 넘는 작업은 계획에 넣지 않고 "범위 밖"으로 따로 표시한다
   - 좌석 상태, 락, 트랜잭션에 영향을 주면 어떤 동시성 테스트로 검증할지 적는다
   - 바꿀 코드와 그 테스트를 먼저 읽고, 계획의 각 항목에 근거가 된 파일을 적는다
   - 정한 숫자·규칙은 식과 흐름에 끝까지 대입해 보고, 가정은 지금 코드·설정·문서와 대조하고, 그 방법을 쓰면 실제로 무슨 일이 일어나는지 따진다. 무엇을 확인했는지 계획에 적는다
   - 바꾸는 규칙·용어·이름은 저장소 전체(문서, 코드, 테스트, 스킬, `.coderabbit.yaml`)에서 먼저 검색해, 함께 고칠 곳을 계획에 넣는다
   - 서버와 화면에 걸친 변경은 API 명세(`docs/spec/booking-api.md`)와 서버·화면 코드를 함께 확인한다
   - DB 스키마를 바꾸면 이미 `main`에 있는 마이그레이션은 고치지 않고 새 버전을 더한다. 이 브랜치에서 만든 마이그레이션은 머지 전까지 하나로 두고, 리뷰 수정도 그 파일에 반영한다. 그 파일을 `bootRun`으로 로컬 DB에 적용한 뒤 고쳤으면 Flyway 체크섬 검증으로 다음 `bootRun`이 실패하므로, 로컬 DB를 새로 만든 뒤(`docker compose down -v` 후 `docker compose up -d`) 다시 띄운다. 로컬 데이터가 지워지므로 실행 전에 사용자에게 묻는다
   - 요청에 이슈 번호 외의 말이 있으면 그 요청도 계획에 넣을지 함께 묻는다
6. 계획을 보여주고 승인을 받은 뒤 구현을 시작한다. 이슈 초안과 함께 이미 승인받은 계획이면 다시 묻지 않는다. 커밋은 계획한 단위대로 나눈다. 구현하다 CLAUDE.md "역할"에서 따로 묻기로 한 일이 생기면 멈추고 묻는다. 구현이 끝나면 `/open-pr` 절차로 이어 간다.
