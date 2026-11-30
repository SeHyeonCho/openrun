#!/bin/bash
# PreToolUse(Bash) 훅: 커밋하지 않은 작업을 지우는 명령과, 리뷰 스레드를 직접 해결 처리하는 호출을 막는다.
# 권한 규칙은 명령 앞부분만 맞춰 보므로 `bash -c '...'` 안의 명령까지 보려고 훅으로 둔다.
# 막는 것: git clean, git checkout -- / git checkout ., git restore(--staged만 쓴 경우 제외), rm -rf,
#         GraphQL resolveReviewThread·unresolveReviewThread(스레드는 CodeRabbit이 해결한다. CLAUDE.md 코드 리뷰)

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

if printf '%s\n' "$cmd" | grep -q 'gh api' && printf '%s\n' "$cmd" | grep -q 'resolveReviewThread'; then
    echo "[block-destructive] 리뷰 스레드는 직접 해결 처리하지 않습니다(CLAUDE.md 코드 리뷰). CodeRabbit이 답글과 새 커밋을 보고 해결하게 하세요." >&2
    exit 2
fi

git_sub='git([[:space:]]+-C[[:space:]]+[^[:space:]]+)?[[:space:]]+'

if printf '%s\n' "$cmd" | grep -Eq "${git_sub}clean([[:space:]]|$)"; then
    block "git clean"
fi

if printf '%s\n' "$cmd" | grep -Eq "${git_sub}checkout([[:space:]]+[^;&|]*)?[[:space:]](--|\.)([[:space:]]|$)"; then
    block "git checkout -- / git checkout ."
fi

while IFS= read -r seg; do
    [ -z "$seg" ] && continue
    if printf '%s\n' "$seg" | grep -Eq '(--worktree|[[:space:]]-W([[:space:]]|$))' \
        || ! printf '%s\n' "$seg" | grep -Eq '(--staged|[[:space:]]-S([[:space:]]|$))'; then
        block "git restore"
    fi
done < <(printf '%s\n' "$cmd" | grep -oE "${git_sub}restore([[:space:]][^;&|]*)?")

while IFS= read -r seg; do
    [ -z "$seg" ] && continue
    if printf '%s\n' "$seg" | grep -Eq '[[:space:]](-[[:alpha:]]*[rR][[:alpha:]]*|--recursive)([[:space:]]|$)' \
        && printf '%s\n' "$seg" | grep -Eq '[[:space:]](-[[:alpha:]]*f[[:alpha:]]*|--force)([[:space:]]|$)'; then
        block "rm -rf"
    fi
done < <(printf '%s\n' "$cmd" | grep -oE '(^|[^[:alnum:]_./-])rm[[:space:]][^;&|]*')

exit 0
