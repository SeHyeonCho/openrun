#!/bin/bash
# PreToolUse(Bash) 훅: GitHub에 남는 글과 커밋을 보내기 전에 글쓰기 규칙(CLAUDE.md)을 검사한다.
# 판정은 writing_rules.py가 한다(무엇을 막는지는 그 파일에 있다).
# python3가 없으면 글을 검사할 수 없으므로, 글을 남기는 명령 이름이 들어 있을 때 막는다.

dir=$(cd "$(dirname "$0")" && pwd)

if command -v python3 >/dev/null 2>&1; then
    exec python3 "$dir/writing_rules.py"
fi

input=$(cat)
if printf '%s' "$input" | grep -Eq 'gh[[:space:]]+(issue|pr|release|api)|git[[:space:]]+commit'; then
    echo "[글쓰기 규칙] python3가 없어 글을 검사하지 못했고, 글을 남기는 명령이라 막았습니다." >&2
    exit 2
fi
exit 0
