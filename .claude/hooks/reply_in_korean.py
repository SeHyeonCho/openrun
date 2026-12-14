"""Stop 훅: 응답을 끝내기 전에 첫 문장이 한국어인지 본다(CLAUDE.md "응답은 한국어로 한다").

마지막 응답(last_assistant_message)에서 코드 블록, 표, 인용, 인라인 코드, 주소를 뺀 뒤 첫 문장을 본다.
첫 문장은 글자가 있는 첫 문단에서 문장 끝(. ! ? 뒤 공백)까지다. 문단은 빈 줄, 빼는 줄, 목록 항목에서 끊는다.
그 문장에 한글이 없으면 응답을 끝내지 못하게 하고 한국어로 다시 쓰게 한다.
코드 블록은 pr_body.classify로 가른다(여는 구분자와 같은 문자로 같거나 긴 줄에서 닫힌다).

다른 훅과 달리 판정할 수 없으면 통과시킨다(응답이 비었거나, 볼 문장이 없거나, 입력을 읽지 못한 경우).
응답을 끝내지 못하게 하는 훅이 판정 못 하는 입력까지 막으면 같은 응답을 되풀이하게 된다.
Claude Code는 연속으로 막힌 응답이 여덟 번이면 막음을 무시하고 끝낸다.
실수 방지 장치이고, 응답 전체가 한국어인지는 보지 않는다.
"""
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from pr_body import classify  # noqa: E402

INLINE = re.compile(r'`[^`]*`|https?://\S+|\]\([^)]*\)')
LETTER = re.compile(r'[A-Za-z가-힣]')
HANGUL = re.compile(r'[가-힣]')
LIST_ITEM = re.compile(r'^([-*+]|\d+[.)])\s')
SENTENCE_END = re.compile(r'(?<=[.!?])\s+')


def first_sentence(message):
    paragraph = []
    for line in classify(message.splitlines()):
        text = line.text.strip()
        skipped = line.inside or line.opens or line.closes or text.startswith(('|', '>'))
        if paragraph and (skipped or not text or LIST_ITEM.match(text)):
            break
        if skipped:
            continue
        cleaned = INLINE.sub(' ', text)
        if paragraph or LETTER.search(cleaned):
            paragraph.append(cleaned)
    for sentence in SENTENCE_END.split(' '.join(paragraph)):
        if LETTER.search(sentence):
            return sentence
    return None


def main():
    try:
        payload = json.load(sys.stdin)
    except ValueError:
        return 0
    message = payload.get('last_assistant_message')
    if not isinstance(message, str):
        return 0
    sentence = first_sentence(message)
    if sentence is None or HANGUL.search(sentence):
        return 0
    print(json.dumps({
        'decision': 'block',
        'reason': '[한국어 응답] 응답의 첫 문장이 한국어가 아니다(CLAUDE.md "응답은 한국어로 한다"). '
                  '같은 내용을 처음부터 한국어로 다시 쓴다. 코드, 명령, 파일 이름은 그대로 둔다.',
    }, ensure_ascii=False))
    return 0


if __name__ == '__main__':
    sys.exit(main())
