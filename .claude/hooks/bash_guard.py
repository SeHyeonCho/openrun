"""PreToolUse(Bash) 훅 본체: 작업 규칙(CLAUDE.md)을 어기는 셸 명령을 실행 전에 막는다.

막는 것
1. 커밋하지 않은 작업을 지우는 명령(git clean, git checkout --, git reset --hard, rm -rf 등)
2. 리뷰 스레드를 직접 해결 처리하는 호출(resolveReviewThread)
3. 시간 제한 없이 실행하는 gh. `timeout <0보다 큰 시간> gh …`처럼 timeout 바로 뒤에서만 실행한다
   (which gh, command -v gh, type gh처럼 위치만 찾는 것은 허용한다). 감싸는 명령(env, nohup 등) 뒤의 gh도 본다.
   gh의 하위 명령 앞에 옵션을 두면(gh --repo x pr create) 무엇을 하는지 판정하지 않고 막는다
4. 이름 패턴으로 프로세스를 끄는 pkill, killall. 띄운 프로세스는 PID나 포트로 찾아 끈다
5. 받아 고친 본문 파일을 비었는지 확인하지 않고 올리는 gh pr edit·gh issue edit(--body-file, -F).
   올리는 명령 바로 앞 명령이 그 파일의 `test -s`이고 && 로 이어져 있어야 한다(사이에 다른 명령이 있으면 안 된다)
6. PR 전 검증(scripts/verify-pr.sh)을 지금 커밋에서 통과한 기록이 없거나, 커밋하지 않은 변경이 있을 때의 gh pr create.
   같은 명령 안에 작업 디렉터리나 체크아웃을 바꿀 수 있는 명령(cd, pushd, popd, push·status·log·diff·show·rev-parse 밖의 git)이
   있어도 막는다. 훅은 실행 전 상태만 보므로, 앞 명령이 바꾼 뒤의 커밋을 확인할 수 없다


명령 문자열을 셸처럼 읽어 단어마다 따옴표 안이었는지를 기억하고, 따옴표 밖의 셸 연산자로만 명령을 나눈다.
셸 문법을 모두 해석할 수는 없으므로 "의심되면 막는다"를 원칙으로 한다.
- 명령의 첫 단어만이 아니라 따옴표 밖 단어의 모든 위치에서 위험한 명령이 시작되는지 본다
- 셸이 실행하는 명령 치환($(...), `...`, 산술식 안의 치환, 따옴표 밖의 <(...))은 꺼내서 검사한다
- 파이프로 이어진 명령 묶음에 셸이 있으면, 묶음이 받는 heredoc과 here-string을 모두 명령으로 검사한다
- 셸이 표준 입력에서 명령을 읽으면(파이프 뒤의 bash, bash < 파일) 그 내용을 알 수 없으므로 막는다
- 명령 치환이 너무 깊게 겹쳐 끝까지 보지 못하면 막는다
- env -S·--split-string은 문자열을 다시 명령으로 쪼개는 별도 문법(역슬래시+밑줄 구분, 겹침 등)이라 해석하지 않고 막는다
- gh api가 받는 요청 본문(heredoc, here-string)에 resolveReviewThread가 있으면 막는다.
  파일로 넘기는 요청(--input file.json)은 내용을 볼 수 없어 settings.json의 deny 규칙에 맡긴다
그래서 `echo git clean`처럼 실행되지 않는 명령도 막힐 수 있다. 그럴 때는 스크립트를 파일로 써서 실행한다.
실수 방지 장치이고 보안 경계는 아니다. 변수에 담거나 인코딩한 명령, source로 읽는 파일의 내용은 해석하지 않는다.
"""
import json
import os
import re
import subprocess
import sys

WRAPPERS = {'sudo', 'doas', 'env', 'command', 'builtin', 'exec', 'xargs', 'nohup', 'time', 'nice', 'timeout', 'caffeinate'}
SHELLS = {'bash', 'sh', 'zsh', 'dash', 'ksh'}
GIT_VALUE_OPTIONS = {'-C', '-c', '--git-dir', '--work-tree', '--namespace', '--config-env', '--exec-path', '--super-prefix', '--attr-source'}
ASSIGNMENT = re.compile(r'^[A-Za-z_][A-Za-z0-9_]*=')
# 명령 앞에 오는 셸 예약어(for ... ; do rm ...)는 건너뛰고 그 뒤를 명령으로 본다
KEYWORDS = {'if', 'then', 'else', 'elif', 'while', 'until', 'do', '!', '{', '}'}
OPERATOR_CHARS = ';&|<>'
# 가장 긴 것부터 맞춘다. 목록에 없는 글자 조합(;> 등)은 한 글자씩 나눈다
OPERATORS = sorted(['<<<', '<<-', '&>>', '&&', '||', ';;', ';&', '>>', '<<', '>&', '<&', '&>', '>|', '|&', '<>',
                    ';', '&', '|', '<', '>'], key=len, reverse=True)
WORD_BREAK = ' \t\r\n' + OPERATOR_CHARS + '()'


DURATION = re.compile(r'^([0-9]+(\.[0-9]+)?)[smhd]?$')
SIGNAL = re.compile(r'^(SIG)?[A-Z0-9]+$')
# 받아 고친 본문을 올리는 명령. 비었는지 확인하지 않으면 빈 본문이 올라갈 수 있다(PR #96)
BODY_EDIT = {('pr', 'edit'), ('issue', 'edit')}
# 하위 명령이 두 단계인 gh 명령. 두 번째 자리에 옵션이 오면 무엇을 하는지 판정하지 않는다
GH_GROUPS = {'pr', 'issue', 'release', 'run', 'repo', 'label', 'workflow', 'gist', 'secret', 'variable', 'cache',
             'ruleset', 'project', 'codespace', 'extension', 'alias', 'config', 'search', 'auth'}
# gh pr create와 같은 명령에 있어도 되는 git 하위 명령(작업 디렉터리·체크아웃을 바꾸지 않는다)
GIT_READ_ONLY = {'push', 'status', 'log', 'diff', 'show', 'rev-parse'}
MESSAGES = {
    'destructive': '커밋하지 않은 작업을 지울 수 있는 명령이라 막았습니다: {detail}\n'
                   '필요하면 사용자가 직접 실행하거나, 지울 대상을 사용자에게 보여 주고 다른 방법을 정하세요.',
    'review-thread': '리뷰 스레드는 직접 해결 처리하지 않습니다(CLAUDE.md 코드 리뷰). '
                     'CodeRabbit이 답글과 새 커밋을 보고 해결하게 하세요.',
    'gh-timeout': 'gh는 `timeout 30 gh …`(긴 목록·graphql은 timeout 60)처럼 시간 제한을 붙여 실행합니다. '
                  'GitHub 응답이 멈추면 작업 전체가 기다리게 됩니다. 쓰기 명령이 시간 초과로 끊기면 다시 보내기 전에 결과를 조회하세요.',
    'kill-by-name': 'pkill·killall은 이름이 맞는 모든 프로세스를 끄므로 다른 세션의 서버까지 꺼질 수 있습니다. '
                    '띄울 때 기록한 PID나 `lsof -ti tcp:<포트>`로 찾은 프로세스만 kill로 끄세요.',
    'pr-unverified': 'PR 전 검증 기록이 지금 커밋과 맞지 않습니다({detail}). '
                     '커밋한 뒤 scripts/verify-pr.sh를 실행해 통과시키고 PR을 여세요(빌드 --rerun-tasks와 bootRun 확인).',
    'body-unchecked': '받아 고친 본문 파일을 비었는지 확인하지 않고 올리려 했습니다({detail}). '
                      '받기와 고치기를 먼저 실행하고, 다음 명령에서 '
                      '`test -s <파일> && timeout 30 gh … edit --body-file <파일>`로 올리세요(test -s는 올리는 명령 바로 앞).',
    'gh-option-first': 'gh의 하위 명령 앞에 옵션을 두면 무엇을 하는지 판정할 수 없어 막았습니다({detail}). '
                       '`timeout 30 gh pr view 1 -R o/r`처럼 옵션은 하위 명령 뒤에 두세요.',
    'pr-moving': 'gh pr create와 같은 명령에 작업 디렉터리나 체크아웃을 바꿀 수 있는 명령({detail})이 있어 막았습니다. '
                 '훅은 실행 전 커밋으로 검증 기록을 보므로, 그 명령을 먼저 따로 실행하고 PR을 여세요.',
}


# 훅이 받은 작업 디렉터리. PR 전 검증 기록을 찾을 저장소를 정한다
CWD = None
# 명령 전체에서 본 것. gh pr create와 위치를 바꾸는 명령이 함께 있는지 끝에 판정한다
SEEN = {'pr_create': False, 'moves': []}


class Blocked(Exception):
    def __init__(self, detail, kind='destructive'):
        super().__init__(detail)
        self.kind = kind


class Word:
    def __init__(self, value, quoted, substitutions):
        self.value = value
        self.quoted = quoted
        self.substitutions = substitutions


class Operator:
    def __init__(self, value):
        self.value = value
        self.heredoc = None  # << 연산자면 (본문, 구분자에 따옴표가 있었는지)
        self.herestring = None  # <<< 연산자면 뒤의 문자열


def matching_paren(text, start):
    """text[start]의 '('와 짝인 ')'의 위치. 따옴표 안의 괄호는 세지 않는다."""
    depth = 0
    quote = None
    i = start
    while i < len(text):
        c = text[i]
        if quote:
            if c == quote:
                quote = None
            elif c == '\\' and quote == '"':
                i += 1
        elif c in ('"', "'"):
            quote = c
        elif c == '\\':
            i += 1
        elif c == '(':
            depth += 1
        elif c == ')':
            depth -= 1
            if depth == 0:
                return i
        i += 1
    return len(text)


def closing_backtick(text, start):
    i = start + 1
    while i < len(text):
        if text[i] == '\\':
            i += 2
            continue
        if text[i] == '`':
            return i
        i += 1
    return len(text)


def read_substitution(text, i, found):
    """text[i]에서 시작하는 $(...), $((...)), `...`를 읽어 실행되는 명령은 found에 넣고, 끝난 다음 위치를 돌려준다."""
    if text[i] == '`':
        end = closing_backtick(text, i)
        found.append(text[i + 1:end])
        return end + 1
    end = matching_paren(text, i + 1)
    if text[i + 2:i + 3] == '(':
        # 산술식 안의 $(...)와 `...`는 계산 전에 실행된다. 또 ))로 닫히지 않는 $((는 셸이 명령 치환으로 읽으므로
        # 본문도 명령으로 검사한다. 산술식의 숫자와 연산자는 위험한 명령 이름이 아니라 그대로 허용된다
        found.extend(substitutions_in_text(text[i + 3:end]))
    found.append(text[i + 2:end])
    return end + 1


def read_word(text, i):
    chars = []
    quoted = False
    found = []
    while i < len(text) and text[i] not in WORD_BREAK:
        c = text[i]
        if c == '\\':
            if text[i + 1:i + 2] != '\n':
                chars.append(text[i + 1:i + 2])
                quoted = True
            i += 2
        elif c == "'":
            end = text.find("'", i + 1)
            end = len(text) if end < 0 else end
            chars.append(text[i + 1:end])
            quoted = True
            i = end + 1
        elif c == '"':
            quoted = True
            i += 1
            while i < len(text) and text[i] != '"':
                if text[i] == '\\':
                    if text[i + 1:i + 2] != '\n':
                        chars.append(text[i + 1:i + 2])
                    i += 2
                elif text[i] == '`' or (text[i] == '$' and text[i + 1:i + 2] == '('):
                    start = i
                    i = read_substitution(text, i, found)
                    chars.append(text[start:i])
                else:
                    chars.append(text[i])
                    i += 1
            i += 1
        elif c == '`' or (c == '$' and text[i + 1:i + 2] == '('):
            start = i
            i = read_substitution(text, i, found)
            chars.append(text[start:i])
        else:
            chars.append(c)
            i += 1
    return Word(''.join(chars), quoted, found), i


def read_heredoc(text, i, delimiter, strip_tabs):
    lines = []
    while i < len(text):
        end = text.find('\n', i)
        end = len(text) if end < 0 else end
        line = text[i:end]
        i = end + 1
        if (line.lstrip('\t') if strip_tabs else line) == delimiter:
            return '\n'.join(lines), i
        lines.append(line)
    return '\n'.join(lines), len(text)


def lex(text):
    items = []
    pending = []  # 줄이 끝나면 본문을 읽을 heredoc: (연산자, 구분자, 탭 제거 여부)
    i = 0
    while i < len(text):
        c = text[i]
        if c in ' \t\r':
            i += 1
        elif c == '\\' and text[i + 1:i + 2] == '\n':
            i += 2
        elif c == '\n':
            items.append(Operator('\n'))
            i += 1
            for operator, delimiter, quoted, strip_tabs in pending:
                body, i = read_heredoc(text, i, delimiter, strip_tabs)
                operator.heredoc = (body, quoted)
            pending = []
        elif c in '<>' and text[i + 1:i + 2] == '(':
            # 따옴표 밖의 프로세스 치환은 실행된다
            end = matching_paren(text, i + 1)
            items.append(Word(text[i:end + 1], False, [text[i + 2:end]]))
            i = end + 1
        elif c in '()':
            items.append(Operator(c))
            i += 1
        elif c in OPERATOR_CHARS:
            value = next(op for op in OPERATORS if text.startswith(op, i))
            operator = Operator(value)
            items.append(operator)
            i += len(value)
            if value in ('<<', '<<-', '<<<'):
                while i < len(text) and text[i] in ' \t':
                    i += 1
                target, i = read_word(text, i)
                items.append(target)
                if value == '<<<':
                    operator.herestring = target.value
                else:
                    pending.append((operator, target.value, target.quoted, value == '<<-'))
        else:
            word, i = read_word(text, i)
            # 리다이렉트 바로 앞의 숫자(2>)는 파일 디스크립터 번호라 단어가 아니다
            if not (word.value.isdigit() and not word.quoted and text[i:i + 1] in ('<', '>')):
                items.append(word)
    return items


def is_redirect(operator):
    return '<' in operator.value or '>' in operator.value


def pipelines(items):
    """따옴표 밖의 연산자로 명령을 나누고, |·|&로 이어진 명령은 한 묶음으로 둔다.
    명령은 (단어 목록, 받는 입력 목록)이고 입력은 (내용, 구분자에 따옴표가 있었는지)다.
    리다이렉트는 뒤의 파일 이름 단어 하나만 건너뛴다."""
    pipeline, words, inputs = [], [], []
    skip_target = False

    def end_command():
        nonlocal words, inputs
        if words or inputs:
            pipeline.append((words, inputs))
        words, inputs = [], []

    for item in items:
        if isinstance(item, Word):
            if skip_target:
                skip_target = False
            else:
                words.append(item)
            continue
        skip_target = False
        if is_redirect(item):
            skip_target = True
            if item.heredoc is not None:
                inputs.append(item.heredoc)
            if item.herestring is not None:
                inputs.append((item.herestring, True))
            if item.value in ('<', '<>'):
                inputs.append((None, True))  # 파일에서 읽는 입력. 내용은 알 수 없다
            continue
        end_command()
        if item.value not in ('|', '|&'):
            if pipeline:
                yield pipeline
            pipeline = []
    end_command()
    if pipeline:
        yield pipeline


def name(word):
    return os.path.basename(word.lstrip('\\$'))


def long_option(arg, full, minimum=3):
    head = arg.split('=', 1)[0]
    return len(head) >= minimum and full.startswith(head)


def short_flags(arg, value_options=''):
    """붙여 쓴 짧은 옵션(-df)을 한 글자씩 읽는다. 값을 받는 옵션을 만나면 그 뒤는 값이라 멈춘다."""
    flags = set()
    if not arg.startswith('-') or arg.startswith('--') or len(arg) < 2:
        return flags
    for flag in arg[1:]:
        flags.add(flag)
        if flag in value_options:
            break
    return flags


def substitutions_in_text(body):
    """따옴표가 글자일 뿐인 본문(따옴표 없는 heredoc, 산술식)에서 실행되는 $(...)와 `...`를 꺼낸다."""
    found = []
    i = 0
    while i < len(body):
        if body[i] == '\\':
            i += 2
        elif body[i] == '`' or (body[i] == '$' and body[i + 1:i + 2] == '('):
            i = read_substitution(body, i, found)
        else:
            i += 1
    return found


def check_text(text, depth=0):
    if depth > 5:
        raise Blocked('명령 치환이 너무 깊게 겹쳐 끝까지 확인하지 못함')
    items = lex(text)
    for item in items:
        if isinstance(item, Word):
            for inner in item.substitutions:
                check_text(inner, depth + 1)
    check_body_uploads(items)
    for pipeline in pipelines(items):
        values = [w.value for words, _ in pipeline for w in words]
        has_shell = any(name(v) in SHELLS for v in values)
        to_gh_api = any(name(v) == 'gh' for v in values) and 'api' in values
        for position, (words, inputs) in enumerate(pipeline):
            check_every_position(words, depth)
            stdin_shell = shell_reads_stdin([w.value for w in words])
            if stdin_shell and position > 0:
                raise Blocked('파이프로 셸에 넘기는 명령(내용을 확인할 수 없음)')
            for body, quoted in inputs:
                if body is None:
                    if stdin_shell:
                        raise Blocked('파일을 표준 입력으로 받는 셸(내용을 확인할 수 없음)')
                    continue
                if to_gh_api and 'resolveReviewThread' in body:
                    raise Blocked('resolveReviewThread', 'review-thread')
                if has_shell:
                    # 묶음 안의 셸이 이 입력을 받아 실행할 수 있다
                    check_text(body, depth + 1)
                elif not quoted:
                    for inner in substitutions_in_text(body):
                        check_text(inner, depth + 1)


def commands_with_links(items):
    """명령마다 (단어 값 목록, 앞 명령과 잇는 연산자)를 차례로 돌려준다. 리다이렉트 뒤의 파일 이름은 건너뛴다."""
    words, link, skip_target = [], None, False
    for item in items:
        if isinstance(item, Word):
            if skip_target:
                skip_target = False
            else:
                words.append(item.value)
            continue
        skip_target = False
        if is_redirect(item):
            skip_target = True
            continue
        if words:
            yield words, link
            words = []
        link = item.value
    if words:
        yield words, link


def gh_args(args):
    """gh 뒤의 인자를 돌려준다. 하위 명령 앞이나 두 단계 하위 명령 사이에 옵션이 있으면 판정하지 않고 막는다.
    gh --version, gh --help처럼 옵션 하나만 있는 호출은 허용한다."""
    if args[:1] and args[0].startswith('-'):
        if len(args) == 1 and args[0] in ('--version', '--help', '-h'):
            return args
        raise Blocked(f'gh {args[0]}', 'gh-option-first')
    if args[:1] and args[0] in GH_GROUPS and args[1:2] and args[1].startswith('-') and args[1:] not in (['--help'], ['-h']):
        raise Blocked(f'gh {args[0]} {args[1]}', 'gh-option-first')
    return args


def body_file_of(values):
    """gh pr edit·gh issue edit가 올리는 본문 파일. 명령이 아니면 None, 본문을 파일로 올리지 않으면 ''."""
    for start, value in enumerate(values):
        if name(value) != 'gh':
            continue
        try:
            sub = gh_args(values[start + 1:])
        except Blocked:
            # 명령 위치가 아닌 gh(grep "gh" -r 등)일 수 있다. 실제로 실행되는 gh는 check_argv가 같은 판정으로 막는다
            continue
        if tuple(sub[:2]) not in BODY_EDIT:
            continue
        args = sub[2:]
        for k, arg in enumerate(args):
            if arg in ('--body-file', '-F'):
                return args[k + 1] if k + 1 < len(args) else '-'
            if arg.startswith('--body-file='):
                return arg[len('--body-file='):]
            if arg.startswith('-F') and len(arg) > 2:
                return arg[2:].removeprefix('=')
        return ''
    return None


def check_body_uploads(items):
    """본문 파일을 올리는 gh … edit 바로 앞 명령이, 같은 파일의 `test -s`이고 && 로 이어져 있는지 본다.
    사이에 다른 명령이 있으면 그 명령이 파일을 비울 수 있어 인정하지 않는다."""
    checked = None
    for values, link in commands_with_links(items):
        path = body_file_of(values)
        if path and (link != '&&' or checked != path):
            raise Blocked(path, 'body-unchecked')
        if values[:2] == ['test', '-s'] and len(values) == 3:
            checked = values[2]
        elif values[:2] == ['[', '-s'] and values[3:] == [']']:
            checked = values[2]
        else:
            checked = None


def shell_reads_stdin(values):
    """셸이 -c 문자열이나 스크립트 파일 없이(또는 -s로) 표준 입력에서 명령을 읽는지 본다.
    값을 받는 셸 옵션(-o errexit, +O 이름, --rcfile 파일)의 값은 스크립트 파일로 보지 않는다."""
    for k, value in enumerate(values):
        if name(value) not in SHELLS:
            continue
        args = values[k + 1:]
        stdin_flag = False
        j = 0
        while j < len(args):
            arg = args[j]
            if arg in ('--', '-'):
                # 단독 -는 --와 같은 옵션 끝 표시다(bash - < script.sh는 표준 입력을 읽는다)
                j += 1
                break
            if arg in ('--rcfile', '--init-file'):
                j += 2
                continue
            if arg.startswith('--'):
                j += 1
                continue
            if arg[:1] in ('-', '+') and len(arg) > 1:
                flags = arg[1:]
                if arg[0] == '-' and 'c' in flags:
                    return False
                if arg[0] == '-' and 's' in flags:
                    stdin_flag = True
                j += 2 if flags[-1] in 'oO' else 1
                continue
            break
        has_script = j < len(args)
        return stdin_flag or not has_script
    return False


def check_every_position(words, depth):
    """첫 단어와 따옴표 밖 단어마다 그 자리에서 명령이 시작된다고 보고 검사한다(의심되면 막는다)."""
    values = [w.value for w in words]
    for start, word in enumerate(words):
        if start == 0 or not word.quoted:
            if name(values[start]) == 'gh' and not gh_has_timeout(values, start):
                raise Blocked('gh', 'gh-timeout')
            check_argv(values[start:], depth)


def gh_has_timeout(values, start):
    """values[start]의 gh가 timeout 바로 뒤에서 실행되는지 본다. 위치만 찾는 명령(which gh 등)의 인자도 허용한다.
    timeout과 gh 사이에는 timeout의 옵션과 그 값, 그리고 마지막에 시간만 올 수 있다."""
    before = values[:start]
    if before[-1:] in (['which'], ['type']) or before[-2:] == ['command', '-v']:
        return True
    if not before or not positive_duration(before[-1]):
        return False
    j = len(before) - 2
    while j >= 0 and name(before[j]) != 'timeout':
        if not (before[j].startswith('-') or DURATION.match(before[j]) or SIGNAL.match(before[j])):
            return False
        j -= 1
    return j >= 0


def positive_duration(value):
    """timeout의 시간 값이 0보다 큰지 본다. 0(0s, 0.0)은 시간 제한을 끈다."""
    match = DURATION.match(value)
    return bool(match) and float(match.group(1)) > 0


def check_argv(argv, depth):
    i = 0
    while i < len(argv) and (ASSIGNMENT.match(argv[i]) or argv[i] in KEYWORDS):
        i += 1
    argv = argv[i:]
    if not argv:
        return
    command = name(argv[0])
    args = argv[1:]

    if command == 'env':
        check_env_split(args)
    if command in WRAPPERS:
        # 감싸는 명령의 옵션 값까지 정확히 알 수 없으므로, 뒤의 모든 위치를 명령의 시작으로 보고 검사한다.
        # 따옴표로 쓴 gh도 감싸는 명령이 실행하므로 시간 제한을 본다
        for start in range(1, len(argv)):
            if name(argv[start]) == 'gh' and not gh_has_timeout(argv, start):
                raise Blocked('gh', 'gh-timeout')
            check_argv(argv[start:], depth)
        return
    if command in SHELLS:
        for k, arg in enumerate(args):
            if arg.startswith('-') and not arg.startswith('--') and 'c' in arg[1:] and k + 1 < len(args):
                check_text(args[k + 1], depth + 1)
                break
        return
    if command == 'eval':
        check_text(' '.join(args), depth + 1)
        return
    if command in ('cd', 'pushd', 'popd'):
        SEEN['moves'].append(command)
    if command == 'git':
        check_git(args)
        sub = git_subcommand(args)
        if sub is None or sub not in GIT_READ_ONLY:
            SEEN['moves'].append(f'git {sub or ""}'.strip())
    elif command == 'rm':
        check_rm(args)
    elif command == 'find':
        check_find(args, depth)
    elif command in ('pkill', 'killall'):
        raise Blocked(command, 'kill-by-name')
    elif command == 'gh':
        args = gh_args(args)
        if args[:1] == ['api'] and any('resolveReviewThread' in a for a in args):
            raise Blocked('resolveReviewThread', 'review-thread')
        if args[:2] == ['pr', 'create']:
            SEEN['pr_create'] = True
            check_pr_verified()


def git_subcommand(args):
    """git 전역 옵션(-C 경로, -c 설정 등) 뒤의 하위 명령. 없으면 None."""
    i = 0
    while i < len(args) and args[i].startswith('-'):
        i += 2 if args[i] in GIT_VALUE_OPTIONS else 1
    return args[i] if i < len(args) else None


def git_output(*args):
    try:
        result = subprocess.run(['git', *args], cwd=CWD, capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        raise Blocked('git을 실행하지 못함', 'pr-unverified')
    if result.returncode != 0:
        raise Blocked('git으로 저장소를 확인하지 못함', 'pr-unverified')
    return result.stdout


def check_pr_verified():
    """scripts/verify-pr.sh가 남긴 기록의 커밋이 지금 커밋이고, 작업 트리가 깨끗해야 PR을 연다.
    기록을 읽지 못하는 등 판정할 수 없으면 막는다."""
    head = git_output('rev-parse', 'HEAD').strip()
    if git_output('status', '--porcelain').strip():
        raise Blocked('커밋하지 않은 변경이 있음', 'pr-unverified')
    record = os.path.join(git_output('rev-parse', '--absolute-git-dir').strip(), 'openrun-pr-check')
    try:
        with open(record, encoding='utf-8') as f:
            first = f.readline().strip()
    except OSError:
        raise Blocked('검증 기록이 없음', 'pr-unverified')
    if first != f'commit {head}':
        raise Blocked(f'기록 {first[7:14] or "없음"}, 지금 {head[:7]}', 'pr-unverified')


def check_env_split(args):
    """env의 인자 가운데 S가 든 짧은 옵션 묶음(-S, -iS)이나 --s로 시작하는 긴 옵션(--split-string과 그 축약형)이 있으면 막는다.
    env가 실행할 명령이 어디서 시작하는지는 옵션 문법(축약형, 값을 받는 옵션)을 다시 읽어야 알 수 있으므로,
    위치를 가리지 않고 모든 인자를 본다. 그래서 env로 감싼 명령의 -S(env git commit -S)도 막힌다."""
    for arg in args:
        if arg.startswith('--s'):
            raise Blocked('env -S / --split-string')
        if arg.startswith('-') and not arg.startswith('--') and 'S' in arg[1:]:
            raise Blocked('env -S / --split-string')


def check_git(args):
    i = 0
    while i < len(args) and args[i].startswith('-'):
        i += 2 if args[i] in GIT_VALUE_OPTIONS else 1
    if i >= len(args):
        return
    sub, rest = args[i], args[i + 1:]
    if sub == 'clean':
        raise Blocked('git clean')
    if sub == 'checkout':
        if any(a == '--' or a == '.' or a.startswith('./') for a in rest):
            raise Blocked('git checkout -- / . / ./경로')
        # -b, -B는 브랜치 이름을 값으로 받는다(-bfoo의 f는 옵션이 아니다)
        if any(long_option(a, '--force') or 'f' in short_flags(a, 'bB') for a in rest):
            raise Blocked('git checkout -f')
    if sub == 'switch':
        # -c, -C는 브랜치 이름을 값으로 받는다
        if any(long_option(a, '--discard-changes') or long_option(a, '--force') or 'f' in short_flags(a, 'cC') for a in rest):
            raise Blocked('git switch --discard-changes / -f')
    if sub == 'restore':
        check_restore(rest)
    if sub == 'reset':
        if any(long_option(a, '--hard', minimum=4) for a in rest):
            raise Blocked('git reset --hard')
    if sub == 'stash' and rest[:1] and rest[0] in ('drop', 'clear'):
        raise Blocked('git stash drop / clear')


def check_restore(args):
    staged = worktree = False
    j = 0
    while j < len(args):
        arg = args[j]
        if arg == '--':
            break
        if arg.startswith('--'):
            if long_option(arg, '--worktree'):
                worktree = True
            elif long_option(arg, '--staged', minimum=4):
                staged = True
            elif (long_option(arg, '--source', minimum=4) or long_option(arg, '--pathspec-from-file')) and '=' not in arg:
                j += 1
        elif arg.startswith('-') and len(arg) > 1:
            # -s는 소스를 값으로 받는다(-sTEST의 S는 --staged가 아니다)
            flags = short_flags(arg, 's')
            staged = staged or 'S' in flags
            worktree = worktree or 'W' in flags
            if arg[1:].find('s') == len(arg) - 2:
                j += 1
        j += 1
    if worktree or not staged:
        raise Blocked('git restore')


def check_rm(args):
    recursive = force = False
    for arg in args:
        if arg == '--':
            break
        if arg.startswith('--'):
            recursive = recursive or long_option(arg, '--recursive')
            force = force or long_option(arg, '--force')
        else:
            flags = short_flags(arg)
            recursive = recursive or 'r' in flags or 'R' in flags
            force = force or 'f' in flags
    if recursive and force:
        raise Blocked('rm -rf')


def check_find(args, depth):
    if '-delete' in args:
        raise Blocked('find -delete')
    for k, arg in enumerate(args):
        if arg in ('-exec', '-execdir', '-ok', '-okdir'):
            inner = []
            for word in args[k + 1:]:
                if word in (';', '+', '{}+'):
                    break
                inner.append(word)
            check_argv(inner, depth + 1)


FALLBACK = re.compile(
    r'\bgit\b.*\b(clean|checkout|switch|restore|reset|stash)\b|(^|[\s/\\`\'"(;&|])rm\s|\bfind\b.*-delete|resolveReviewThread'
    r'|\bgh\b|\bpkill\b|\bkillall\b'
)


def main():
    global CWD
    try:
        payload = json.load(sys.stdin)
        command = payload.get('tool_input', {}).get('command', '')
    except ValueError:
        return 0
    CWD = payload.get('cwd') or None
    try:
        check_text(command)
        if SEEN['pr_create'] and SEEN['moves']:
            raise Blocked(', '.join(sorted(set(SEEN['moves']))), 'pr-moving')
    except Blocked as blocked:
        print('[bash-guard] ' + MESSAGES[blocked.kind].format(detail=blocked), file=sys.stderr)
        return 2
    except Exception:
        # 해석하다 예상하지 못한 오류가 나면, 막을 명령 이름이 글자로라도 있을 때 막는다
        if FALLBACK.search(command):
            print('[bash-guard] 명령을 해석하지 못했고, 막는 명령 이름(git, rm, find, gh, pkill, killall 등)이 들어 있어 막았습니다. '
                  '스크립트를 파일로 써서 실행하세요.', file=sys.stderr)
            return 2
    return 0


if __name__ == '__main__':
    sys.exit(main())
