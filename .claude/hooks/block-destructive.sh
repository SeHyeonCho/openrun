#!/bin/bash
# PreToolUse(Bash) 훅: 커밋하지 않은 작업을 지우는 명령과, 리뷰 스레드를 직접 해결 처리하는 호출을 막는다.
# 판정은 block_destructive.py가 명령을 셸처럼 해석해서 한다(무엇을 막는지는 그 파일에 있다).
# python3가 없으면, 막을 명령 이름이 글자로라도 들어 있을 때 막는 보수적인 방식으로 돌아간다.

dir=$(cd "$(dirname "$0")" && pwd)

if command -v python3 >/dev/null 2>&1; then
    exec python3 "$dir/block_destructive.py"
fi

input=$(cat)
if printf '%s' "$input" | grep -Eq 'git.*(clean|checkout|switch|restore|reset|stash)|(^|[^[:alnum:]_.-])rm[[:space:]]|find.*-delete|resolveReviewThread'; then
    echo "[block-destructive] python3가 없어 명령을 해석하지 못했고, 지울 수 있는 명령 이름이 들어 있어 막았습니다." >&2
    exit 2
fi
exit 0
