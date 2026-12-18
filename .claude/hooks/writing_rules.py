"""PreToolUse(Bash) 훅 본체: GitHub에 남는 글(이슈, PR, 댓글, 답글, 릴리스)과 커밋을 보내기 전에 글쓰기 규칙(CLAUDE.md)을 검사한다.

막는 것
1. 이슈·PR 번호 뒤에 한글을 바로 붙임(`#12에서`). 링크가 걸리지 않는다
2. 이슈·PR 제목에 단계 코드(P0~P7)만 씀
3. 개인 목적 단어와 가설 꼬리표. 커밋이면 스테이징한 변경의 추가 줄도 저장소 루트 기준으로 본다(이 규칙을 정의한 훅 파일과 그 테스트는 뺀다)
4. 저장소 밖 자료(외부 리뷰 보고서, 개인 노트, AI 메모리)를 가리키는 말. 읽는 사람이 열어 볼 수 없는 근거다
5. CodeRabbit에게 쓰는 답글(리뷰 답글 /replies, @coderabbitai를 부르는 댓글)의 존댓말 어미와 평가하는 첫마디("맞는 지적" 등)
6. 이슈·PR 본문과 댓글의 "때문이다". 결정 문장은 이유를 앞에 두고 "~해서 ~하기로 했다"로 쓴다
7. 템플릿과 이전 PR의 모양을 벗어난 PR 본문(무엇을 보는지는 pr_body.py). gh pr create는 본문을 넘겨야 하고,
   PR 본문은 gh pr edit로만 고친다(gh api로 pulls/<번호>의 body를 바꾸면 검사를 거치지 않는다)

명령을 셸처럼 해석해(bash_guard.lex) 명령마다 그 명령의 옵션만 본다. 글은 명령 문자열과, 쓰기 명령이 넘기는 본문 파일
(--body-file, -F, --input, --notes-file, --file, -F·--field body=@파일, git commit -F)에서 읽는다.
판정할 수 없으면 막는다.
- 쓰기 명령 글자가 있는데 해석한 명령에서 찾지 못함(셸 문자열·heredoc·명령 치환 안). 쓰기 명령은 직접 실행한다
- 명령을 해석하지 못하거나, 본문 파일을 읽지 못하거나, 본문을 표준 입력(-)으로 넘김
- gh 하위 명령 앞의 옵션(gh --repo x pr create)
- cd·pushd·popd 뒤의 상대 경로 본문 파일과 커밋. 훅은 명령을 실행하기 전의 디렉터리에서 읽는다
- 커밋할 내용을 같은 명령에서 바꾸는 커밋: 앞선 git add·rm·mv 등, commit -a·-i·-o·경로 지정. 훅은 실행 전의 인덱스를 읽는다
- git 전역 옵션(-C, --git-dir 등) 뒤의 커밋. 어느 저장소의 인덱스인지 정하지 않는다
실수 방지 장치이고 보안 경계는 아니다. 변수에 담은 본문이나 다른 프로그램이 만들어 넘기는 본문은 보지 못한다.
"""
import json
import os
import re
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from bash_guard import ASSIGNMENT, MESSAGES, Blocked, commands_with_links, gh_args, lex, name  # noqa: E402
import pr_body  # noqa: E402

# 쓰기 명령일 수 있는 글자. 맞으면 명령을 해석해 실제 쓰기 명령을 찾고, 못 찾으면 막는다
GATE = re.compile(
    r'\bgh\b[^\n]*\b(issue|pr)\b[^\n]*\b(create|edit|comment|review)\b'
    r'|\bgh\b[^\n]*\brelease\b[^\n]*\b(create|edit)\b'
    r'|\bgh\b[^\n]*\bapi\b[^\n]*(\s-[fF]|--field|--raw-field|--input|-X\s*(POST|PATCH|PUT)|--method[\s=]+(POST|PATCH|PUT))'
    r'|\bgit\b.*\bcommit\b',
    re.S)
BODY_OPTIONS = ['--body-file', '-F', '--input', '--notes-file', '--file', '--field']
ATTACHED_NUMBER = re.compile(r'(?<![\w/])#\d+[가-힣]')
STAGE_CODE = re.compile(r'(?<![A-Za-z0-9])P[0-9](?![A-Za-z0-9])')
PERSONAL_WORDS = ['취업', '포트폴리오', '면접', '이력서', '채용', '(검증하지 않은 가설)']
# "메모리"는 서버 지표(JVM 메모리)에도 쓰여 낱말 하나로는 막지 않고, 저장소 밖 자료를 가리키는 말만 막는다
OUTSIDE_SOURCES = ['리뷰 보고서', '외부 리뷰', 'notes/', '면접 대비 노트', '학습수기', 'AI 메모리', 'Claude 메모리',
                   'MEMORY.md', '세션 메모리']
# 하십시오체(니다·니까)와 해요체(…요, 죠). 반말에도 쓰는 낱말(필요, 중요, 개요)로 끝나는 문장은 뺀다
POLITE_ENDING = re.compile(r'(니다|니까|(?<![필중개])요|죠)(?=[.!?)\s"\']|$)', re.M)
EVALUATIVE = re.compile(r'(맞는|좋은|정확한|타당한|날카로운)\s*(지적|제안|포인트)')
# 규칙을 정의한 파일은 금지 낱말을 담고 있어, 커밋할 때 스테이징한 추가 줄 검사에서 뺀다
RULE_FILES = ['.claude/hooks/writing_rules.py', '.claude/hooks/test_writing_rules.py']
MOVES = {'cd', 'pushd', 'popd'}
# 커밋 앞에 오면 커밋할 내용(인덱스)을 바꿀 수 있는 git 하위 명령
INDEX_CHANGES = {'add', 'rm', 'mv', 'stage', 'apply', 'restore', 'reset', 'checkout', 'switch', 'update-index', 'am',
                 'cherry-pick', 'merge', 'revert', 'stash', 'commit', 'pull', 'rebase'}
COMMIT_VALUE_OPTIONS = {'-m', '--message', '-F', '--file', '-C', '--reuse-message', '-c', '--reedit-message', '--author',
                        '--date', '-t', '--template', '--fixup', '--squash', '--cleanup', '--trailer'}
COMMIT_PATH_OPTIONS = {'--all', '--include', '--only', '--interactive', '--patch'}


class Denied(Exception):
    pass


def option_values(tokens, names):
    values = []
    for i, token in enumerate(tokens):
        for option in names:
            if token == option:
                values.append(tokens[i + 1] if i + 1 < len(tokens) else '-')
            elif token.startswith(option + '=') and option.startswith('--'):
                values.append(token[len(option) + 1:])
            elif option == '-F' and token.startswith('-F') and len(token) > 2:
                values.append(token[2:])
    return values


def read_file(path, cwd, moved):
    if path == '-' or path.startswith('@-'):
        raise Denied('본문을 표준 입력으로 넘기면 글을 검사할 수 없다. 본문을 파일로 쓰고 그 파일을 넘긴다')
    if moved and not os.path.isabs(path):
        raise Denied(f'cd·pushd·popd가 있는 명령에서는 본문 파일({path})을 절대 경로로 넘긴다. '
                     '훅은 명령을 실행하기 전의 디렉터리에서 파일을 읽는다')
    full = path if os.path.isabs(path) else os.path.join(cwd, path)
    try:
        with open(full, encoding='utf-8') as f:
            return f.read()
    except (OSError, UnicodeDecodeError):
        raise Denied(f'본문 파일을 읽지 못해 글을 검사할 수 없다({path}). '
                     '받기·고치기를 먼저 실행해 파일을 만든 뒤, 다음 명령에서 올린다')


def body_texts(args, cwd, moved):
    texts = []
    for path in option_values(args, BODY_OPTIONS):
        if path.startswith('body=@'):
            path = path[len('body=@'):]
        elif '=' in path:
            continue  # gh api -F key=value 는 값이 명령 문자열에 그대로 있다
        texts.append(read_file(path, cwd, moved))
    return texts


def is_gh_write(args):
    if args[:1] in (['issue'], ['pr']):
        return args[1:2] in (['create'], ['edit'], ['comment'], ['review'])
    if args[:1] == ['release']:
        return args[1:2] in (['create'], ['edit'])
    if args[:1] == ['api']:
        rest = args[1:]
        fields = any(a in ('-f', '-F', '--field', '--raw-field', '--input')
                     or a.startswith(('--field=', '--raw-field=', '--input='))
                     or (a[:2] in ('-f', '-F') and len(a) > 2) for a in rest)
        methods = option_values(rest, ['-X', '--method']) + [a[2:] for a in rest if a.startswith('-X') and len(a) > 2]
        return fields or any(m.upper() in ('POST', 'PATCH', 'PUT') for m in methods)
    return False


def git_global_and_sub(args):
    """git 뒤의 (전역 옵션 목록, 하위 명령, 하위 명령 인자)."""
    i = 0
    options = []
    while i < len(args) and args[i].startswith('-'):
        options.append(args[i])
        i += 2 if args[i] in ('-C', '-c', '--git-dir', '--work-tree', '--namespace', '--config-env', '--exec-path') else 1
    return options, (args[i] if i < len(args) else None), args[i + 1:]


def find_writes(commands):
    """명령마다 쓰기 명령을 찾는다: ('gh', gh 인자, 위치) 또는 ('commit', git 인자, 위치)."""
    writes = []
    for position, (values, _) in enumerate(commands):
        for start, value in enumerate(values):
            if name(value) == 'gh':
                try:
                    args = gh_args(values[start + 1:])
                except Blocked as blocked:
                    raise Denied(MESSAGES[blocked.kind].format(detail=blocked))
                if is_gh_write(args):
                    writes.append(('gh', args, position))
                break
            if name(value) == 'git':
                options, sub, rest = git_global_and_sub(values[start + 1:])
                if sub == 'commit':
                    if options:
                        raise Denied(f'git 전역 옵션({" ".join(options)}) 뒤의 커밋은 어느 저장소의 인덱스인지 정하지 않아 막았다. '
                                     '저장소 안에서 `git commit`을 바로 실행한다')
                    writes.append(('commit', rest, position))
                break
    return writes


def check_commit(args, position, commands):
    for values, _ in commands[:position]:
        for start, value in enumerate(values):
            if name(value) == 'git':
                _, sub, _ = git_global_and_sub(values[start + 1:])
                if sub in INDEX_CHANGES:
                    raise Denied(f'같은 명령에서 git {sub} 뒤에 커밋하면 훅이 스테이징하기 전의 인덱스를 읽는다. '
                                 'git add 등은 먼저 실행하고, 다음 명령에서 커밋한다')
                break
    i = 0
    while i < len(args):
        arg = args[i]
        if arg == '--':
            raise Denied('경로를 준 커밋은 스테이징하지 않은 내용을 커밋한다. git add로 먼저 스테이징한다')
        if arg.startswith('--'):
            option = arg.split('=', 1)[0]
            if option in COMMIT_PATH_OPTIONS:
                raise Denied(f'{option}는 스테이징하지 않은 내용을 커밋한다. git add로 먼저 스테이징한다')
            i += 2 if option in COMMIT_VALUE_OPTIONS and '=' not in arg else 1
            continue
        if arg.startswith('-') and len(arg) > 1:
            skip = 1
            for k, flag in enumerate(arg[1:]):
                if flag in 'aiop':
                    raise Denied(f'git commit -{flag}는 스테이징하지 않은 내용을 커밋한다. git add로 먼저 스테이징한다')
                if '-' + flag in COMMIT_VALUE_OPTIONS:
                    skip = 2 if k == len(arg) - 2 else 1
                    break
            i += skip
            continue
        raise Denied(f'경로({arg})를 준 커밋은 스테이징하지 않은 내용을 커밋한다. git add로 먼저 스테이징한다')


def staged_additions(cwd):
    excluded = [f':(exclude){path}' for path in RULE_FILES]
    try:
        top = subprocess.run(['git', 'rev-parse', '--show-toplevel'], cwd=cwd, capture_output=True, text=True, timeout=10)
        if top.returncode != 0:
            raise Denied('스테이징한 변경을 읽지 못해 글을 검사할 수 없다(저장소 밖)')
        result = subprocess.run(['git', 'diff', '--cached', '-U0', '--no-color', '--', '.', *excluded],
                                cwd=top.stdout.strip(), capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        raise Denied('스테이징한 변경을 읽지 못해 글을 검사할 수 없다')
    if result.returncode != 0:
        raise Denied('스테이징한 변경을 읽지 못해 글을 검사할 수 없다')
    return '\n'.join(line[1:] for line in result.stdout.splitlines() if line.startswith('+') and not line.startswith('+++'))


def frontend_changed(cwd):
    """main 이후 frontend/가 바뀌었는지(scripts/verify-pr.sh와 같은 판단). 판정할 수 없으면 막는다."""
    try:
        base = subprocess.run(['git', 'merge-base', 'main', 'HEAD'], cwd=cwd, capture_output=True, text=True, timeout=10)
        if base.returncode != 0:
            raise Denied('main과의 공통 조상을 찾지 못해 화면 변경 여부를 판정할 수 없다. 이슈 브랜치에서 PR 본문을 올린다')
        diff = subprocess.run(['git', 'diff', '--quiet', base.stdout.strip(), 'HEAD', '--', ':(top)frontend'],
                              cwd=cwd, capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        raise Denied('git으로 화면 변경 여부를 판정하지 못했다')
    if diff.returncode not in (0, 1):
        raise Denied('git으로 화면 변경 여부를 판정하지 못했다')
    return diff.returncode == 1


def first_command(values):
    i = 0
    while i < len(values) and ASSIGNMENT.match(values[i]):
        i += 1
    return name(values[i]) if i < len(values) else ''


def check(command, cwd):
    if not GATE.search(command.replace('\\\n', ' ')):
        return
    try:
        commands = list(commands_with_links(lex(command)))
    except Exception:
        raise Denied('명령을 해석하지 못해 글을 검사할 수 없다. 본문을 파일로 쓰고 --body-file로 넘긴다')
    writes = find_writes(commands)
    if not writes:
        raise Denied('쓰기 명령(gh issue·pr·release·api 쓰기, git commit) 글자가 있는데 실행할 명령에서 찾지 못했다'
                     '(셸 문자열·heredoc·명령 치환 안). 쓰기 명령은 직접 실행하고, 그 글자가 든 스크립트는 파일로 써서 실행한다')
    moved = any(first_command(values) in MOVES for values, _ in commands)

    texts = [command]
    for kind, args, position in writes:
        if kind == 'commit':
            if moved:
                raise Denied('cd·pushd·popd가 있는 명령의 커밋은 훅이 다른 저장소의 인덱스를 읽을 수 있어 막았다. 이동은 먼저 따로 실행한다')
            check_commit(args, position, commands)
            texts += [read_file(path, cwd, moved) for path in option_values(args, ['-F', '--file'])]
            texts.append(staged_additions(cwd))
            continue
        texts += body_texts(args, cwd, moved)
        for title in option_values(args, ['--title', '-t']):
            if STAGE_CODE.search(title):
                raise Denied(f'제목에 단계 코드를 그대로 썼다("{title}"). 무엇인지 드러나는 말로 쓴다')
        if args[:1] == ['api'] and any(re.search(r'pulls/\d+(?![\d/])', a) for a in args) \
                and any(re.search(r'(^|=)body=|^body=|--input', a) or a.startswith('body=') for a in args):
            raise Denied('PR 본문은 gh api가 아니라 gh pr edit --body-file로 고친다(본문 모양 검사를 거치게)')
        if args[:2] in (['pr', 'create'], ['pr', 'edit']):
            bodies = option_values(args, ['--body', '-b'])
            bodies += [read_file(path, cwd, moved) for path in option_values(args, ['--body-file', '-F'])]
            if not bodies and args[1] == 'create':
                raise Denied('gh pr create는 본문을 --body-file로 넘긴다. 편집기나 --fill로 쓴 본문은 모양을 검사할 수 없다')
            changed = frontend_changed(cwd) if bodies else False
            for body in bodies:
                shape = pr_body.problems(body, frontend_changed=changed)
                if shape:
                    raise Denied('PR 본문이 템플릿·이전 PR 모양과 다르다: ' + '; '.join(shape))
    text = '\n'.join(texts)

    attached = ATTACHED_NUMBER.findall(text)
    if attached:
        raise Denied(f'번호 뒤에 한글을 붙여 썼다({", ".join(sorted(set(attached)))}). `#12 에서`처럼 띄어 쓴다')

    if any(kind == 'gh' for kind, _, _ in writes):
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
        # 검사하다 예상하지 못한 오류가 나면, 쓰기 명령일 수 있는 명령은 막는다
        if GATE.search(command.replace('\\\n', ' ')):
            print('[글쓰기 규칙] 글을 검사하다 오류가 나 막았다. 본문을 파일로 쓰고 --body-file로 넘긴다', file=sys.stderr)
            return 2
    return 0


if __name__ == '__main__':
    sys.exit(main())
