"""PreToolUse(Bash) 훅 본체: GitHub에 남는 글(이슈, PR, 댓글, 답글, 릴리스)과 커밋을 보내기 전에 글쓰기 규칙(CLAUDE.md)을 검사한다.

막는 것
1. 이슈·PR 번호 뒤에 한글을 바로 붙임(`#12에서`). 링크가 걸리지 않는다
2. 이슈·PR 제목에 단계 코드(P0~P7)만 씀
3. 개인 목적 단어와 가설 꼬리표. 커밋이면 스테이징한 변경의 추가 줄도 저장소 루트 기준으로 본다(이 규칙을 정의한 훅 파일과 그 테스트는 뺀다)
4. 저장소 밖 자료(외부 리뷰 보고서, 개인 노트, AI 메모리)를 가리키는 말. 읽는 사람이 열어 볼 수 없는 근거다
5. CodeRabbit에게 쓰는 답글(리뷰 답글 /replies, @coderabbitai를 부르는 댓글)의 존댓말 어미(문장 끝)와 평가하는 첫마디("맞는 지적" 등)
6. 이슈·PR 본문과 댓글의 "때문이다". 결정 문장은 이유를 앞에 두고 "~해서 ~하기로 했다"로 쓴다
7. 템플릿과 이전 PR의 모양을 벗어난 PR 본문(무엇을 보는지는 pr_body.py). gh pr create는 본문을 넘겨야 하고,
   PR 본문은 gh pr edit로만 고친다(gh api로 pulls/<번호>의 body를 바꾸면 검사를 거치지 않는다)
4·5·6은 쓰기 명령마다 그 명령의 글에만 적용한다. 1·3은 명령 전체의 글에 적용한다.

명령을 셸처럼 해석해(bash_guard.lex) 명령마다 인자를 한 번만 읽는다. 값을 받는 옵션은 그 값을 소비해, 값을 옵션으로 다시 읽지 않는다.
글은 명령 문자열과, 쓰기 명령이 넘기는 본문에서 읽는다.
- gh issue·pr·release: --body, --notes(글), --body-file, --notes-file, -F(파일, 이름에 `=`가 있어도 경로)
- gh api: -F·--field(`key=@파일`은 파일, `key=값`은 글), -f·--raw-field(글), --input(파일)
- git commit: -m(글), -F·--file(파일)
판정할 수 없으면 막는다.
- 쓰기 명령 글자가 있는데 해석한 명령에서 찾지 못함(셸 문자열·heredoc·명령 치환 안). 쓰기 명령은 직접 실행한다
- 명령을 해석하지 못하거나, 본문 파일을 읽지 못하거나, 본문을 표준 입력(-)으로 넘김
- gh 하위 명령 앞의 옵션(gh --repo x pr create)
- 글이 아닌 값 옵션이 -로 시작하는 단어를 값으로 먹음(gh pr review 1 -r --body-file b.md). 값 옵션 표는 하위 명령을 가리지 않아,
  그 하위 명령에서 값이 없는 옵션이면 뒤의 본문을 놓친다. 값이 없는 옵션은 긴 이름으로 쓴다.
  같은 까닭으로 글이 아닌 짧은 옵션을 묶거나 값을 붙여 쓴 것(-rFb.md, -lbug)도 막는다. 글 옵션은 붙여 써도 된다(-Fb.md)
- 본문 파일을 올리는 gh 명령과 같은 호출에 리다이렉션이 있거나, 그 파일의 `test -s` 밖의 다른 명령이 있음.
  훅은 실행 전의 파일을 읽으므로, 파일을 만들거나 바꾸는 명령은 먼저 따로 실행한다
- cd·pushd·popd 뒤의 상대 경로 본문 파일과 커밋. 훅은 명령을 실행하기 전의 디렉터리에서 읽는다
- 커밋할 내용을 같은 명령에서 바꾸는 커밋: 앞선 git add·rm·mv 등, commit -a·-i·-o·경로 지정. 훅은 실행 전의 인덱스를 읽는다
- git 전역 옵션(-C, --git-dir 등) 뒤의 커밋. 어느 저장소의 인덱스인지 정하지 않는다
- PR 본문인데 화면(frontend/) 변경 여부를 판정하지 못함. gh pr create는 main 이후 지금 브랜치의 변경으로,
  gh pr edit는 고치는 PR의 바뀐 파일(gh pr diff --name-only)로 판정한다
- PR 본문을 쓰는 gh 앞의 환경 대입(GH_REPO=…)·env, 같은 호출의 다른 명령(올릴 파일의 test -s만 된다), 본문과 함께 바꾸는 --base.
  조회한 저장소나 바뀐 파일이 실제로 고치는 PR과 다를 수 있다
- 커밋 앞의 환경 대입(GIT_INDEX_FILE=…)·env, 같은 명령의 export·source. 훅이 보는 인덱스와 커밋할 인덱스가 다를 수 있다
실수 방지 장치이고 보안 경계는 아니다. 변수에 담은 본문이나 다른 프로그램이 만들어 넘기는 본문은 보지 못한다.
"""
import json
import os
import re
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from bash_guard import (ASSIGNMENT, MESSAGES, Blocked, Word, commands_with_links, gh_args, is_redirect,  # noqa: E402
                        lex, name)
import pr_body  # noqa: E402

# 쓰기 명령일 수 있는 글자. 맞으면 명령을 해석해 실제 쓰기 명령을 찾고, 못 찾으면 막는다
GATE = re.compile(
    r'\bgh\b[^\n]*\b(issue|pr)\b[^\n]*\b(create|edit|comment|review)\b'
    r'|\bgh\b[^\n]*\brelease\b[^\n]*\b(create|edit)\b'
    r'|\bgh\b[^\n]*\bapi\b[^\n]*(\s-[fF]|--field|--raw-field|--input|-X\s*(POST|PATCH|PUT)|--method[\s=]+(POST|PATCH|PUT))'
    r'|\bgit\b.*\bcommit\b',
    re.S)
# gh 쓰기 명령에서 값을 받는 옵션. 목록에 없는 옵션은 값을 받지 않는 것으로 본다(그 뒤 단어를 옵션으로 읽으면 더 막는 쪽이다)
GH_VALUE_OPTIONS = {'--body', '-b', '--body-file', '-F', '--title', '-t', '--notes', '-n', '--notes-file', '--field', '-f',
                    '--raw-field', '--input', '-X', '--method', '--repo', '-R', '--label', '-l', '--milestone', '-m',
                    '--assignee', '-a', '--base', '-B', '--head', '-H', '--reviewer', '-r', '--jq', '-q', '--template',
                    '-T', '--project', '-p', '--target', '--add-label', '--remove-label', '--add-assignee',
                    '--remove-assignee', '--add-reviewer', '--remove-reviewer', '--add-project', '--remove-project',
                    '--header', '--hostname', '--cache', '--preview', '--discussion-category', '--notes-start-tag',
                    '--subject-template', '--body-template', '--merge-method', '--state', '--limit', '--search'}
# 글(본문·제목)을 받는 옵션. 값이 -로 시작해도 글이다(목록 항목 등). 그 밖의 값 옵션이 -로 시작하는 단어를 값으로 먹으면,
# 하위 명령에서는 값이 없는 옵션(pr review -r, release create -p)일 수 있어 뒤의 본문 옵션을 놓친다. 판정할 수 없으니 막는다
GH_TEXT_OPTIONS = {'--body', '-b', '--body-file', '-F', '--title', '-t', '--notes', '-n', '--notes-file', '--field', '-f',
                   '--raw-field', '--input'}
ATTACHED_NUMBER = re.compile(r'(?<![\w/])#\d+[가-힣]')
STAGE_CODE = re.compile(r'(?<![A-Za-z0-9])P[0-9](?![A-Za-z0-9])')
PERSONAL_WORDS = ['취업', '포트폴리오', '면접', '이력서', '채용', '(검증하지 않은 가설)']
# "메모리"는 서버 지표(JVM 메모리)에도 쓰여 낱말 하나로는 막지 않고, 저장소 밖 자료를 가리키는 말만 막는다
OUTSIDE_SOURCES = ['리뷰 보고서', '외부 리뷰', 'notes/', '면접 대비 노트', '학습수기', 'AI 메모리', 'Claude 메모리',
                   'MEMORY.md', '세션 메모리']
# 하십시오체(니다·니까)와 해요체(…요, 죠)를 문장 끝(문장부호나 줄 끝 앞)에서만 본다.
# 존댓말의 니다·니까는 늘 ㅂ 받침 뒤에 온다(합니다, 맞습니까). 반말인 "아니다", "막히니까"와 이것으로 가른다.
# 반말에도 쓰는 낱말(필요, 중요, 개요)로 끝나는 문장은 뺀다
BIEUP_FINAL = ''.join(chr(code) for code in range(ord('가') + 17, ord('힣') + 1, 28))
POLITE_ENDING = re.compile(rf'((?<=[{BIEUP_FINAL}])니다|(?<=[{BIEUP_FINAL}])니까|(?<![필중개])요|죠)(?=[.!?~…)"\']|\s*$)', re.M)
EVALUATIVE = re.compile(r'(맞는|좋은|정확한|타당한|날카로운)\s*(지적|제안|포인트)')
# 규칙을 정의한 파일은 금지 낱말을 담고 있어, 커밋할 때 스테이징한 추가 줄 검사에서 뺀다
RULE_FILES = ['.claude/hooks/writing_rules.py', '.claude/hooks/test_writing_rules.py']
MOVES = {'cd', 'pushd', 'popd'}
# 같은 호출의 뒤 명령에 환경 변수(GIT_INDEX_FILE, GIT_DIR)를 넘길 수 있는 셸 명령
ENVIRONMENT_CHANGES = {'export', 'declare', 'typeset', 'source', '.'}
# 커밋 앞에 오면 커밋할 내용(인덱스)을 바꿀 수 있는 git 하위 명령
INDEX_CHANGES = {'add', 'rm', 'mv', 'stage', 'apply', 'restore', 'reset', 'checkout', 'switch', 'update-index', 'am',
                 'cherry-pick', 'merge', 'revert', 'stash', 'commit', 'pull', 'rebase'}
COMMIT_VALUE_OPTIONS = {'-m', '--message', '-F', '--file', '-C', '--reuse-message', '-c', '--reedit-message', '--author',
                        '--date', '-t', '--template', '--fixup', '--squash', '--cleanup', '--trailer'}
COMMIT_PATH_OPTIONS = {'--all', '--include', '--only', '--interactive', '--patch'}


class Denied(Exception):
    pass


def parse_options(args, value_options, text_options=None):
    """인자를 한 번 읽어 {옵션: [값...]}을 돌려준다. 값을 받는 옵션은 다음 단어(또는 `=` 뒤, 붙여 쓴 짧은 옵션의 나머지)를 소비한다.
    값이 없으면 '-'(표준 입력)로 둔다. `--` 뒤와 옵션이 아닌 단어는 '' 키에 모은다.
    text_options를 주면, 거기 없는 값 옵션이 -로 시작하는 다음 단어를 값으로 먹을 때와
    거기 없는 글자로 시작하는 묶은 짧은 옵션(-rFbody.md)을 막는다."""
    options = {}
    i = 0
    while i < len(args):
        arg = args[i]
        if arg == '--':
            options.setdefault('', []).extend(args[i + 1:])
            break
        if arg.startswith('--') and '=' in arg:
            key, value = arg.split('=', 1)
            options.setdefault(key, []).append(value)
        elif arg in value_options:
            value = args[i + 1] if i + 1 < len(args) else '-'
            if text_options is not None and arg not in text_options and value.startswith('-') and value != '-':
                raise Denied(f'값을 받는 옵션으로 읽은 {arg} 뒤에 옵션({value})이 와서, 하위 명령에서 값이 없는 옵션이면 '
                             '뒤의 본문을 놓친다. 값이 없는 옵션은 긴 이름(--request-changes, --approve, --prerelease)으로 쓴다')
            options.setdefault(arg, []).append(value)
            i += 1
        elif text_options is not None and re.match(r'-[^-].', arg) and arg[:2] not in text_options:
            raise Denied(f'짧은 옵션을 묶은 {arg}는 하위 명령에 따라 뒤에 본문 옵션을 담을 수 있어 막았다. '
                         '옵션을 하나씩 띄어 쓰거나 긴 이름으로 쓴다')
        elif not arg.startswith('--') and arg.startswith('-') and len(arg) > 2 and arg[:2] in value_options:
            # gh는 붙여 쓴 값 앞의 =를 뗀다(-F=b.md). git commit은 떼지 않는다(-m=글)
            value = arg[2:] if text_options is None else arg[2:].removeprefix('=')
            options.setdefault(arg[:2], []).append(value)
        elif arg.startswith('-') and arg != '-':
            options.setdefault(arg, []).append(None)
        else:
            options.setdefault('', []).append(arg)
        i += 1
    return options


def values_of(options, *keys):
    return [value for key in keys for value in options.get(key, []) if value is not None]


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


def gh_bodies(args, options):
    """gh 쓰기 명령이 올리는 (글 목록, 파일 경로 목록)."""
    if args[:1] == ['api']:
        texts = values_of(options, '-f', '--raw-field')
        paths = values_of(options, '--input')
        for field in values_of(options, '-F', '--field'):
            key, _, value = field.partition('=')
            if value.startswith('@'):
                paths.append(value[1:] or '-')
            else:
                texts.append(value)
        return texts, paths
    return values_of(options, '--body', '-b', '--notes', '-n'), values_of(options, '--body-file', '--notes-file', '-F')


def is_gh_write(args, options):
    if args[:1] in (['issue'], ['pr']):
        return args[1:2] in (['create'], ['edit'], ['comment'], ['review'])
    if args[:1] == ['release']:
        return args[1:2] in (['create'], ['edit'])
    if args[:1] == ['api']:
        fields = any(options.get(key) for key in ('-f', '-F', '--field', '--raw-field', '--input'))
        methods = values_of(options, '-X', '--method')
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
    """명령마다 쓰기 명령을 찾는다: ('gh', gh 인자, 위치, 그 명령의 단어) 또는 ('commit', git 인자, 위치, 단어)."""
    writes = []
    for position, (values, _) in enumerate(commands):
        for start, value in enumerate(values):
            if name(value) == 'gh':
                try:
                    args = gh_args(values[start + 1:])
                except Blocked as blocked:
                    raise Denied(MESSAGES[blocked.kind].format(detail=blocked))
                if is_gh_write(args, parse_options(args, GH_VALUE_OPTIONS)):
                    writes.append(('gh', args, position, values))
                break
            if name(value) == 'git':
                options, sub, rest = git_global_and_sub(values[start + 1:])
                if sub == 'commit':
                    if options:
                        raise Denied(f'git 전역 옵션({" ".join(options)}) 뒤의 커밋은 어느 저장소의 인덱스인지 정하지 않아 막았다. '
                                     '저장소 안에서 `git commit`을 바로 실행한다')
                    writes.append(('commit', rest, position, values))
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


def added_lines(diff):
    """git diff 출력에서 추가된 줄. 파일 머리(diff --git, index, ---, +++)는 구간(@@) 밖에서만 오므로,
    구간 안의 `+` 줄은 `+++`로 시작해도 추가된 줄이다."""
    lines = []
    in_hunk = False
    for line in diff.splitlines():
        if line.startswith('diff --git '):
            in_hunk = False
        elif line.startswith('@@'):
            in_hunk = True
        elif in_hunk and line.startswith('+'):
            lines.append(line[1:])
    return '\n'.join(lines)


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
    return added_lines(result.stdout)


def pr_frontend_changed(options, cwd):
    """gh pr edit가 고치는 PR이 frontend/를 바꿨는지, 그 PR의 바뀐 파일(gh pr diff --name-only)로 본다.
    지금 브랜치가 아니라 고치는 PR을 본다. PR 번호·주소·브랜치와 --repo는 그대로 넘긴다. 판정할 수 없으면 막는다."""
    selector = options.get('', [])[2:]
    if len(selector) > 1:
        raise Denied(f'gh pr edit의 PR을 하나로 정하지 못해 화면 변경 여부를 판정할 수 없다({" ".join(selector)})')
    command = ['gh', 'pr', 'diff', *selector, '--name-only']
    for repo in values_of(options, '--repo', '-R'):
        command += ['--repo', repo]
    try:
        result = subprocess.run(command, cwd=cwd, capture_output=True, text=True, timeout=20)
    except (OSError, subprocess.SubprocessError):
        result = None
    if result is None or result.returncode != 0:
        raise Denied('고치는 PR의 바뀐 파일을 조회하지 못해 화면 변경 여부를 판정할 수 없다(gh pr diff --name-only). '
                     '네트워크와 PR 번호를 확인하고 다시 올린다')
    return any(line.strip().startswith('frontend/') for line in result.stdout.splitlines())


def frontend_changed(cwd):
    """gh pr create: main 이후 지금 브랜치에서 frontend/가 바뀌었는지(scripts/verify-pr.sh와 같은 판단). 판정할 수 없으면 막는다."""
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


def check_upload_alone(items, commands, writes, paths):
    """본문 파일을 올리는 호출에는 리다이렉션이 없고, 다른 명령은 그 파일의 test -s뿐이어야 한다."""
    if any(not isinstance(item, Word) and is_redirect(item) for item in items):
        raise Denied('본문 파일을 올리는 명령에 리다이렉션이 있어 막았다. 훅은 실행 전의 파일을 읽으므로, '
                     '파일을 만들거나 바꾸는 명령은 먼저 따로 실행하고 다음 명령에서 올린다')
    other = other_command(commands, {position for _, _, position, _ in writes}, paths)
    if other:
        raise Denied(f'본문 파일을 올리는 명령과 같은 호출에 다른 명령({" ".join(other[:3])})이 있어 막았다. '
                     '훅은 실행 전의 파일을 읽으므로, 파일을 만들거나 바꾸는 명령은 먼저 따로 실행하고 '
                     '다음 명령에서 `test -s <파일> && timeout 30 gh … --body-file <파일>`로 올린다')


def other_command(commands, allowed, paths):
    """allowed 위치의 명령과 올릴 파일의 test -s가 아닌 첫 명령의 단어. 없으면 None."""
    for position, (values, _) in enumerate(commands):
        if position in allowed:
            continue
        if (values[:2] == ['test', '-s'] and len(values) == 3 and values[2] in paths) or \
                (values[:2] == ['[', '-s'] and values[3:] == [']'] and values[2] in paths):
            continue
        return values
    return None


def environment_prefix(values, program):
    """program 앞의 환경 대입이나 env. 없으면 None."""
    before = values[:[name(v) for v in values].index(program)]
    return next((v for v in before if ASSIGNMENT.match(v) or name(v) == 'env'), None)


def check_pr_write_alone(commands, position, options):
    """PR 본문을 쓰는 gh는 올릴 파일의 test -s 말고는 혼자 실행한다. 훅은 실행 전에 이 저장소에서 바뀐 파일을 조회하는데,
    환경 대입(GH_REPO=…)·cd·export는 저장소를, git push와 --base는 바뀐 파일을 바꿀 수 있다."""
    values = commands[position][0]
    prefix = environment_prefix(values, 'gh')
    paths = [v[2] for v, _ in commands if v[:1] in (['test'], ['[']) and len(v) > 2]
    other = [prefix] if prefix else other_command(commands, {position}, paths)
    if other:
        raise Denied(f'PR 본문을 쓰는 명령과 같은 호출에 {" ".join(other[:3])}가 있어, 훅이 조회하는 저장소나 바뀐 파일이 '
                     '실제로 고치는 PR과 다를 수 있다. 다른 명령은 먼저 따로 실행하고, 다른 저장소는 --repo로 지정한다')
    if values_of(options, '--base', '-B') and 'edit' in options.get('', [])[:2]:
        raise Denied('PR 본문과 --base를 함께 바꾸면 훅이 이전 기준의 바뀐 파일을 본다. --base를 먼저 따로 바꾼다')


def check_write_text(text, args):
    """쓰기 명령 하나의 글에 적용하는 규칙(저장소 밖 자료, 결정 문장, CodeRabbit 답글 말투)."""
    outside = [word for word in OUTSIDE_SOURCES if word in text]
    if outside:
        raise Denied(f'저장소 밖 자료를 가리키는 말이 있다({", ".join(outside)}). '
                     '읽는 사람이 열어 볼 수 없으니 저장소 안의 근거(코드, 명세 절, PR·이슈 번호, 측정 결과 파일)로 쓴다')
    if '때문이다' in text:
        raise Denied('"때문이다"로 끝내는 문장이 있다. 이유를 앞에 두고 "~해서 ~하기로 했다"로 쓴다')
    if any('/replies' in arg for arg in args) or '@coderabbitai' in text:
        polite = sorted(set(POLITE_ENDING.findall(text)))
        if polite:
            raise Denied(f'CodeRabbit에게 쓰는 답글에 존댓말 어미가 있다({", ".join(polite)}). 반말로 "~해서 ~했어"처럼 쓴다')
        evaluative = EVALUATIVE.search(text)
        if evaluative:
            raise Denied(f'CodeRabbit에게 쓰는 답글이 평가하는 말("{evaluative.group(0)}")을 쓴다. '
                         '평가 없이 이유부터 "~해서 ~했어"로 쓴다')


def check(command, cwd):
    if not GATE.search(command.replace('\\\n', ' ')):
        return
    try:
        items = lex(command)
        commands = list(commands_with_links(items))
    except Exception:
        raise Denied('명령을 해석하지 못해 글을 검사할 수 없다. 본문을 파일로 쓰고 --body-file로 넘긴다')
    writes = find_writes(commands)
    if not writes:
        raise Denied('쓰기 명령(gh issue·pr·release·api 쓰기, git commit) 글자가 있는데 실행할 명령에서 찾지 못했다'
                     '(셸 문자열·heredoc·명령 치환 안). 쓰기 명령은 직접 실행하고, 그 글자가 든 스크립트는 파일로 써서 실행한다')
    moved = any(first_command(values) in MOVES for values, _ in commands)

    texts = []
    uploaded = []
    for kind, args, position, values in writes:
        if kind == 'commit':
            if moved:
                raise Denied('cd·pushd·popd가 있는 명령의 커밋은 훅이 다른 저장소의 인덱스를 읽을 수 있어 막았다. 이동은 먼저 따로 실행한다')
            changed_by = environment_prefix(values, 'git') or next(
                (first_command(v) for v, _ in commands if first_command(v) in ENVIRONMENT_CHANGES), None)
            if changed_by:
                raise Denied(f'커밋하는 명령에 환경을 바꾸는 {changed_by}가 있어, 훅이 보는 인덱스와 커밋할 인덱스가 다를 수 있다. '
                             'git commit만 따로 실행한다')
            check_commit(args, position, commands)
            options = parse_options(args, COMMIT_VALUE_OPTIONS)
            texts += values_of(options, '-m', '--message')
            texts += [read_file(path, cwd, moved) for path in values_of(options, '-F', '--file')]
            texts.append(staged_additions(cwd))
            continue
        options = parse_options(args, GH_VALUE_OPTIONS, GH_TEXT_OPTIONS)
        bodies, paths = gh_bodies(args, options)
        files = [read_file(path, cwd, moved) for path in paths]
        uploaded += paths
        for title in values_of(options, '--title', '-t'):
            if STAGE_CODE.search(title):
                raise Denied(f'제목에 단계 코드를 그대로 썼다("{title}"). 무엇인지 드러나는 말로 쓴다')
        if args[:1] == ['api'] and any(re.search(r'pulls/\d+(?![\d/])', a) for a in args) \
                and (any(f.partition('=')[0] == 'body' for f in values_of(options, '-f', '-F', '--field', '--raw-field'))
                     or values_of(options, '--input')):
            raise Denied('PR 본문은 gh api가 아니라 gh pr edit --body-file로 고친다(본문 모양 검사를 거치게)')
        if args[:2] in (['pr', 'create'], ['pr', 'edit']):
            pr_texts = bodies + files
            if not pr_texts and args[1] == 'create':
                raise Denied('gh pr create는 본문을 --body-file로 넘긴다. 편집기나 --fill로 쓴 본문은 모양을 검사할 수 없다')
            if pr_texts:
                check_pr_write_alone(commands, position, options)
            if not pr_texts:
                changed = False
            elif args[1] == 'create':
                changed = frontend_changed(cwd)
            else:
                changed = pr_frontend_changed(options, cwd)
            for body in pr_texts:
                shape = pr_body.problems(body, frontend_changed=changed)
                if shape:
                    raise Denied('PR 본문이 템플릿·이전 PR 모양과 다르다: ' + '; '.join(shape))
        own = '\n'.join([' '.join(values)] + bodies + files)
        check_write_text(own, args)
        texts.append(own)
    if uploaded:
        check_upload_alone(items, commands, writes, uploaded)
    text = '\n'.join([command] + texts)

    attached = ATTACHED_NUMBER.findall(text)
    if attached:
        raise Denied(f'번호 뒤에 한글을 붙여 썼다({", ".join(sorted(set(attached)))}). `#12 에서`처럼 띄어 쓴다')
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
