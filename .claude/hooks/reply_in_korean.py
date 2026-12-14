"""Stop 훅: 응답을 끝내기 전에 첫 문장이 한국어인지 본다(CLAUDE.md "응답은 한국어로 한다").

마지막 응답(last_assistant_message)에서 코드 블록, 표, 인용, 인라인 코드, 주소를 빼고 글자가 있는 첫 줄을 본다.
그 줄에 한글이 없으면 응답을 끝내지 못하게 하고 한국어로 다시 쓰게 한다.

다른 훅과 달리 판정할 수 없으면 통과시킨다(응답이 비었거나, 볼 줄이 없거나, 입력을 읽지 못한 경우).
응답을 끝내지 못하게 하는 훅이 판정 못 하는 입력까지 막으면 같은 응답을 되풀이하게 된다.
Claude Code는 연속으로 막힌 응답이 여덟 번이면 막음을 무시하고 끝낸다.
실수 방지 장치이고, 응답 전체가 한국어인지는 보지 않는다.
"""
import json
import re
import sys

FENCE = re.compile(r'^\s*(```|~~~)')
INLINE = re.compile(r'`[^`]*`|https?://\S+|\]\([^)]*\)')
LETTER = re.compile(r'[A-Za-z가-힣]')
HANGUL = re.compile(r'[가-힣]')


def first_line(message):
    in_fence = False
    for raw in message.splitlines():
        if FENCE.match(raw):
            in_fence = not in_fence
            continue
        line = raw.strip()
        if in_fence or not line or line.startswith(('|', '>')):
            continue
        text = INLINE.sub(' ', line)
        if LETTER.search(text):
            return text
    return None


def main():
    try:
        payload = json.load(sys.stdin)
    except ValueError:
        return 0
    message = payload.get('last_assistant_message')
    if not isinstance(message, str):
        return 0
    line = first_line(message)
    if line is None or HANGUL.search(line):
        return 0
    print(json.dumps({
        'decision': 'block',
        'reason': '[한국어 응답] 응답의 첫 문장이 한국어가 아니다(CLAUDE.md "응답은 한국어로 한다"). '
                  '같은 내용을 처음부터 한국어로 다시 쓴다. 코드, 명령, 파일 이름은 그대로 둔다.',
    }, ensure_ascii=False))
    return 0


if __name__ == '__main__':
    sys.exit(main())
