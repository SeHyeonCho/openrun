"""PreToolUse(Bash) 훅 본체: GitHub에 남는 글(이슈, PR, 댓글, 답글, 릴리스)과 커밋을 보내기 전에 글쓰기 규칙(CLAUDE.md)을 검사한다.

막는 것
1. 이슈·PR 번호 뒤에 한글을 바로 붙임(`#12에서`). 링크가 걸리지 않는다
2. 이슈·PR 제목에 단계 코드(P0~P7)만 씀
3. 개인 목적 단어와 가설 꼬리표. 커밋이면 스테이징한 변경의 추가 줄도 본다(이 규칙을 정의한 훅 파일과 그 테스트는 뺀다)
4. 저장소 밖 자료(외부 리뷰 보고서, 개인 노트, AI 메모리)를 가리키는 말. 읽는 사람이 열어 볼 수 없는 근거다
5. CodeRabbit에게 쓰는 답글(리뷰 답글 /replies, @coderabbitai를 부르는 댓글)의 존댓말 어미와 평가하는 첫마디("맞는 지적" 등)
6. 이슈·PR 본문과 댓글의 "때문이다". 결정 문장은 이유를 앞에 두고 "~해서 ~하기로 했다"로 쓴다
7. 템플릿과 이전 PR의 모양을 벗어난 PR 본문(무엇을 보는지는 pr_body.py). gh pr create는 본문을 넘겨야 하고,
   PR 본문은 gh pr edit로만 고친다(gh api로 pulls/<번호>의 body를 바꾸면 검사를 거치지 않는다)

글은 명령 문자열과, 명령이 넘기는 본문 파일(--body-file, -F, --input, --notes-file, --file, -F body=@파일)에서 읽는다.
판정할 수 없으면 막는다: 쓰기 명령인데 명령을 해석하지 못하거나, 본문 파일을 읽지 못하거나, 본문을 표준 입력(-)으로 넘기는 경우.
실수 방지 장치이고 보안 경계는 아니다. 변수에 담은 본문이나 다른 프로그램이 만들어 넘기는 본문은 보지 못한다.
"""
import json
import os
import re
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from bash_guard import Word, lex, name  # noqa: E402
import pr_body  # noqa: E402

WRITE_COMMAND = re.compile(
    r'\bgh\s+(issue|pr)\s+(create|edit|comment|review)\b'
    r'|\bgh\s+release\s+(create|edit)\b'
    r'|\bgh\s+api\b.*(\s-f\s|\s-F\s|--field|--raw-field|--input|-X\s*(POST|PATCH|PUT)|--method\s+(POST|PATCH|PUT))'
    r'|\bgit\s+commit\b',
    re.S)
BODY_OPTIONS = ['--body-file', '-F', '--input', '--notes-file', '--file']
ATTACHED_NUMBER = re.compile(r'(?<![\w/])#\d+[가-힣]')
STAGE_CODE = re.compile(r'(?<![A-Za-z0-9])P[0-9](?![A-Za-z0-9])')
PERSONAL_WORDS = ['취업', '포트폴리오', '면접', '이력서', '채용', '(검증하지 않은 가설)']
# "메모리"는 서버 지표(JVM 메모리)에도 쓰여 낱말 하나로는 막지 않고, 저장소 밖 자료를 가리키는 말만 막는다
OUTSIDE_SOURCES = ['리뷰 보고서', '외부 리뷰', 'notes/', '면접 대비 노트', '학습수기', 'AI 메모리', 'Claude 메모리',
                   'MEMORY.md', '세션 메모리']
POLITE_ENDING = re.compile(r'(습니다|습니까|세요|해요|예요|에요)(?=[.!?)\s"\']|$)', re.M)
EVALUATIVE = re.compile(r'(맞는|좋은|정확한|타당한|날카로운)\s*(지적|제안|포인트)')
GITHUB_TEXT = re.compile(r'\bgh\s+(issue|pr|release|api)\b')
# 규칙을 정의한 파일은 금지 낱말을 담고 있어, 커밋할 때 스테이징한 추가 줄 검사에서 뺀다
RULE_FILES = ['.claude/hooks/writing_rules.py', '.claude/hooks/test_writing_rules.py']


class Denied(Exception):
    pass


def words(command):
    try:
        return [item.value for item in lex(command) if isinstance(item, Word)]
    except Exception:
        raise Denied('명령을 해석하지 못해 글을 검사할 수 없다. 본문을 파일로 쓰고 --body-file로 넘긴다')


def option_values(tokens, names):
    values = []
    for i, token in enumerate(tokens):
        for name in names:
            if token == name:
                values.append(tokens[i + 1] if i + 1 < len(tokens) else '-')
            elif token.startswith(name + '=') and name.startswith('--'):
                values.append(token[len(name) + 1:])
            elif name == '-F' and token.startswith('-F') and len(token) > 2:
                values.append(token[2:])
    return values


def body_files(tokens, cwd):
    texts = []
    for path in option_values(tokens, BODY_OPTIONS):
        if path.startswith('body=@'):
            path = path[len('body=@'):]
        elif '=' in path:
            continue  # gh api -F key=value 는 값이 명령 문자열에 그대로 있다
        if path == '-' or path.startswith('@-'):
            raise Denied('본문을 표준 입력으로 넘기면 글을 검사할 수 없다. 본문을 파일로 쓰고 그 파일을 넘긴다')
        full = path if os.path.isabs(path) else os.path.join(cwd, path)
        try:
            with open(full, encoding='utf-8') as f:
                texts.append(f.read())
        except (OSError, UnicodeDecodeError):
            raise Denied(f'본문 파일을 읽지 못해 글을 검사할 수 없다({path}). 파일이 있는지 확인한다')
    return texts


def staged_additions(cwd):
    excluded = [f':(exclude){path}' for path in RULE_FILES]
    try:
        result = subprocess.run(['git', 'diff', '--cached', '-U0', '--no-color', '--', '.', *excluded], cwd=cwd,
                                capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        raise Denied('스테이징한 변경을 읽지 못해 글을 검사할 수 없다')
    if result.returncode != 0:
        raise Denied('스테이징한 변경을 읽지 못해 글을 검사할 수 없다')
    return '\n'.join(line[1:] for line in result.stdout.splitlines() if line.startswith('+') and not line.startswith('+++'))


def read_file(path, cwd):
    if path == '-':
        raise Denied('본문을 표준 입력으로 넘기면 글을 검사할 수 없다. 본문을 파일로 쓰고 그 파일을 넘긴다')
    full = path if os.path.isabs(path) else os.path.join(cwd, path)
    try:
        with open(full, encoding='utf-8') as f:
            return f.read()
    except (OSError, UnicodeDecodeError):
        raise Denied(f'본문 파일을 읽지 못해 글을 검사할 수 없다({path}). 파일이 있는지 확인한다')


def pr_bodies(tokens, cwd):
    """gh pr create·gh pr edit가 올리는 PR 본문. 본문을 바꾸지 않는 gh pr edit는 건너뛴다."""
    bodies = []
    for i, token in enumerate(tokens):
        if name(token) != 'gh' or tokens[i + 1:i + 2] != ['pr'] or tokens[i + 2:i + 3] not in (['create'], ['edit']):
            continue
        args = tokens[i + 3:]
        texts = option_values(args, ['--body', '-b'])
        texts += [read_file(path, cwd) for path in option_values(args, ['--body-file', '-F'])]
        if not texts and tokens[i + 2] == 'create':
            raise Denied('gh pr create는 본문을 --body-file로 넘긴다. 편집기나 --fill로 쓴 본문은 모양을 검사할 수 없다')
        bodies += texts
    return bodies


def check(command, cwd):
    if not WRITE_COMMAND.search(command):
        return
    tokens = words(command)
    text = '\n'.join([command] + body_files(tokens, cwd))

    attached = ATTACHED_NUMBER.findall(text)
    if attached:
        raise Denied(f'번호 뒤에 한글을 붙여 썼다({", ".join(sorted(set(attached)))}). `#12 에서`처럼 띄어 쓴다')

    for title in option_values(tokens, ['--title', '-t']):
        if STAGE_CODE.search(title):
            raise Denied(f'제목에 단계 코드를 그대로 썼다("{title}"). 무엇인지 드러나는 말로 쓴다')

    if re.search(r'\bgh\s+api\b', command) and re.search(r'pulls/\d+(?![\d/])', command) \
            and re.search(r'body=|--input', command):
        raise Denied('PR 본문은 gh api가 아니라 gh pr edit --body-file로 고친다(본문 모양 검사를 거치게)')
    for body in pr_bodies(tokens, cwd):
        shape = pr_body.problems(body)
        if shape:
            raise Denied('PR 본문이 템플릿·이전 PR 모양과 다르다: ' + '; '.join(shape))

    if GITHUB_TEXT.search(command):
        outside = [word for word in OUTSIDE_SOURCES if word in text]
        if outside:
            raise Denied(f'저장소 밖 자료를 가리키는 말이 있다({", ".join(outside)}). '
                         '읽는 사람이 열어 볼 수 없으니 저장소 안의 근거(코드, 명세 절, PR·이슈 번호, 측정 결과 파일)로 쓴다')
        if '때문이다' in text:
            raise Denied('"때문이다"로 끝내는 문장이 있다. 이유를 앞에 두고 "~해서 ~하기로 했다"로 쓴다')
        if '/replies' in command or '@coderabbitai' in text:
            polite = sorted(set(POLITE_ENDING.findall(text)))
            if polite:
                raise Denied(f'CodeRabbit에게 쓰는 답글에 존댓말 어미가 있다({", ".join(polite)}). '
                             '반말로 "~해서 ~했어"처럼 쓴다')
            evaluative = EVALUATIVE.search(text)
            if evaluative:
                raise Denied(f'CodeRabbit에게 쓰는 답글이 평가하는 말("{evaluative.group(0)}")을 쓴다. '
                             '평가 없이 이유부터 "~해서 ~했어"로 쓴다')

    if re.search(r'\bgit\s+commit\b', command):
        text += '\n' + staged_additions(cwd)
    found = [word for word in PERSONAL_WORDS if word in text]
    if found:
        raise Denied(f'저장소에 남는 글에 쓰지 않기로 한 말이 있다({", ".join(found)}). '
                     '결정 이유는 기술·제품 근거로 쓰고, 가설은 꼬리표 없이 문장으로 쓴다')


def main():
    try:
        payload = json.load(sys.stdin)
    except ValueError:
        return 0
    command = (payload.get('tool_input') or {}).get('command') or ''
    cwd = payload.get('cwd') or os.getcwd()
    try:
        check(command, cwd)
    except Denied as denied:
        print(f'[글쓰기 규칙] {denied}', file=sys.stderr)
        return 2
    except Exception:
        # 검사하다 예상하지 못한 오류가 나면, 쓰기 명령은 막는다
        if WRITE_COMMAND.search(command):
            print('[글쓰기 규칙] 글을 검사하다 오류가 나 막았다. 본문을 파일로 쓰고 --body-file로 넘긴다', file=sys.stderr)
            return 2
    return 0


if __name__ == '__main__':
    sys.exit(main())
