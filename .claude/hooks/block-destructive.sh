#!/bin/bash
# PreToolUse(Bash) 훅: 커밋하지 않은 작업을 지우는 명령과, 리뷰 스레드를 직접 해결 처리하는 호출을 막는다.
# 권한 규칙은 명령 앞부분만 맞춰 보므로 `bash -c '...'` 안의 명령까지 보려고 훅으로 둔다.
# 막는 것: git clean, git checkout -- / git checkout ., git restore(--staged만 쓴 경우 제외),
#         git reset --hard, git stash drop / clear, rm -rf, find -delete,
#         GraphQL resolveReviewThread·unresolveReviewThread(스레드는 CodeRabbit이 해결한다. CLAUDE.md 코드 리뷰)
# 글자 패턴으로 찾는 실수 방지 장치다. 변수나 인코딩으로 감싼 명령까지 막는 보안 경계는 아니다.
# 명령 안의 문자열에 같은 글자가 있어도 막으므로, 그럴 때는 스크립트를 파일로 써서 실행한다.

input=$(cat)

if command -v jq >/dev/null 2>&1; then
    cmd=$(printf '%s' "$input" | jq -r '.tool_input.command // empty')
elif command -v python3 >/dev/null 2>&1; then
    cmd=$(printf '%s' "$input" | python3 -c 'import json,sys; print(json.load(sys.stdin).get("tool_input",{}).get("command",""))')
else
    cmd=$input
fi

block() {
    echo "[block-destructive] 커밋하지 않은 작업을 지울 수 있는 명령이라 막았습니다: $1" >&2
    echo "필요하면 사용자가 직접 실행하거나, 지울 대상을 사용자에게 보여 주고 다른 방법을 정하세요." >&2
    exit 2
}

has() {
    printf '%s\n' "$cmd" | grep -Eq "$1"
}

# 단어 끝: 공백, 따옴표, 명령 구분자, 닫는 괄호, 줄 끝
end='([[:space:]'"'"'";&|)]|$)'
# 명령 이름 앞: 줄 처음이거나 이름에 쓰지 않는 문자. 경로(/usr/bin/git)로 불러도 잡는다
start='(^|[^[:alnum:]_.-])([^[:space:]'"'"'"]*/)?'
# git 하위 명령 앞의 전역 옵션(-C 경로, -c 키=값, --git-dir=…, --no-pager 등)을 건너뛴다
git_sub="${start}git([[:space:]]+(-C|-c|--git-dir|--work-tree|--namespace|--config-env)[[:space:]]+[^[:space:]]+|[[:space:]]+-[^[:space:]]+)*[[:space:]]+"

if has 'gh[[:space:]]+api' && has 'resolveReviewThread'; then
    echo "[block-destructive] 리뷰 스레드는 직접 해결 처리하지 않습니다(CLAUDE.md 코드 리뷰). CodeRabbit이 답글과 새 커밋을 보고 해결하게 하세요." >&2
    exit 2
fi

has "${git_sub}clean${end}" && block "git clean"
has "${git_sub}checkout([[:space:]]+[^;&|]*)?[[:space:]](--|\.)${end}" && block "git checkout -- / git checkout ."
has "${git_sub}checkout([[:space:]]+[^;&|]*)?[[:space:]]\./" && block "git checkout ./경로"
has "${git_sub}reset([[:space:]]+[^;&|]*)?[[:space:]]--hard${end}" && block "git reset --hard"
has "${git_sub}stash[[:space:]]+(drop|clear)${end}" && block "git stash drop / clear"
has "${start}find[[:space:]][^;&|]*[[:space:]]-delete${end}" && block "find -delete"

while IFS= read -r seg; do
    [ -z "$seg" ] && continue
    worktree=no
    staged=no
    printf '%s\n' "$seg" | grep -Eq "[[:space:]](--worktree|-[[:alpha:]]*W[[:alpha:]]*)${end}" && worktree=yes
    printf '%s\n' "$seg" | grep -Eq "[[:space:]](--staged|-[[:alpha:]]*S[[:alpha:]]*)${end}" && staged=yes
    if [ "$worktree" = yes ] || [ "$staged" = no ]; then
        block "git restore"
    fi
done < <(printf '%s\n' "$cmd" | grep -oE "${git_sub}restore([[:space:]][^;&|]*)?")

while IFS= read -r seg; do
    [ -z "$seg" ] && continue
    if printf '%s\n' "$seg" | grep -Eq "[[:space:]](-[[:alpha:]]*[rR][[:alpha:]]*|--recursive)${end}" \
        && printf '%s\n' "$seg" | grep -Eq "[[:space:]](-[[:alpha:]]*f[[:alpha:]]*|--force)${end}"; then
        block "rm -rf"
    fi
done < <(printf '%s\n' "$cmd" | grep -oE "${start}rm[[:space:]][^;&|]*")

exit 0
