"""PreToolUse(Bash) 훅 본체: 커밋하지 않은 작업을 지우는 명령과 리뷰 스레드를 직접 해결 처리하는 호출을 막는다.

명령 문자열을 셸처럼 읽어 단어마다 따옴표 안이었는지를 기억하고, 따옴표 밖의 셸 연산자로만 명령을 나눈다.
셸 문법을 모두 해석할 수는 없으므로 "의심되면 막는다"를 원칙으로 한다.
- 명령의 첫 단어만이 아니라 따옴표 밖 단어의 모든 위치에서 위험한 명령이 시작되는지 본다
- 셸이 실행하는 명령 치환($(...), `...`, 산술식 안의 치환, 따옴표 밖의 <(...))은 꺼내서 검사한다
- 파이프로 이어진 명령 묶음에 셸이 있으면, 묶음이 받는 heredoc과 here-string을 모두 명령으로 검사한다
- 셸이 표준 입력에서 명령을 읽으면(파이프 뒤의 bash, bash < 파일) 그 내용을 알 수 없으므로 막는다
- 명령 치환이 너무 깊게 겹쳐 끝까지 보지 못하면 막는다
- gh api가 받는 요청 본문(heredoc, here-string)에 resolveReviewThread가 있으면 막는다.
  파일로 넘기는 요청(--input file.json)은 내용을 볼 수 없어 settings.json의 deny 규칙에 맡긴다
그래서 `echo git clean`처럼 실행되지 않는 명령도 막힐 수 있다. 그럴 때는 스크립트를 파일로 써서 실행한다.
실수 방지 장치이고 보안 경계는 아니다. 변수에 담거나 인코딩한 명령, source로 읽는 파일의 내용은 해석하지 않는다.
"""
import json
import os
import re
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


class Blocked(Exception):
    pass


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
                    raise Blocked('resolveReviewThread')
                if has_shell:
                    # 묶음 안의 셸이 이 입력을 받아 실행할 수 있다
                    check_text(body, depth + 1)
                elif not quoted:
                    for inner in substitutions_in_text(body):
                        check_text(inner, depth + 1)


def words_of(text):
    return [item.value for item in lex(text) if isinstance(item, Word)]


def split_env_strings(values):
    """env -S·--split-string의 문자열을 단어로 풀어 그 자리에 넣는다. 바깥 명령의 입력 정보와 함께 판정하려는 것이다."""
    out = []
    seen_env = False
    k = 0
    while k < len(values):
        value = values[k]
        if name(value) == 'env':
            seen_env = True
        if seen_env and value == '--split-string' and k + 1 < len(values):
            out.extend(words_of(values[k + 1]))
            k += 2
            continue
        if seen_env and value.startswith('--split-string='):
            out.extend(words_of(value.split('=', 1)[1]))
            k += 1
            continue
        if seen_env and value.startswith('-') and not value.startswith('--') and 'S' in value:
            rest = value[value.index('S') + 1:]
            if rest:
                out.extend(words_of(rest))
                k += 1
                continue
            if k + 1 < len(values):
                out.extend(words_of(values[k + 1]))
                k += 2
                continue
        out.append(value)
        k += 1
    return out


def shell_reads_stdin(values):
    """셸이 -c 문자열이나 스크립트 파일 없이(또는 -s로) 표준 입력에서 명령을 읽는지 본다.
    값을 받는 셸 옵션(-o errexit, +O 이름, --rcfile 파일)의 값은 스크립트 파일로 보지 않는다."""
    values = split_env_strings(values)
    for k, value in enumerate(values):
        if name(value) not in SHELLS:
            continue
        args = values[k + 1:]
        stdin_flag = False
        j = 0
        while j < len(args):
            arg = args[j]
            if arg == '--':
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
            check_argv(values[start:], depth)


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
        # env -S(--split-string)는 문자열을 다시 단어로 나눠 실행한다
        for k, arg in enumerate(args):
            if arg.startswith('--split-string='):
                check_text(arg.split('=', 1)[1], depth + 1)
            elif arg == '--split-string' and k + 1 < len(args):
                check_text(args[k + 1], depth + 1)
            elif arg.startswith('-') and not arg.startswith('--') and 'S' in arg:
                value = arg[arg.index('S') + 1:]
                if value:
                    check_text(value, depth + 1)
                elif k + 1 < len(args):
                    check_text(args[k + 1], depth + 1)
    if command in WRAPPERS:
        # 감싸는 명령의 옵션 값까지 정확히 알 수 없으므로, 뒤의 모든 위치를 명령의 시작으로 보고 검사한다
        for start in range(1, len(argv)):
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
    if command == 'git':
        check_git(args)
    elif command == 'rm':
        check_rm(args)
    elif command == 'find':
        check_find(args, depth)
    elif command == 'gh':
        if args[:1] == ['api'] and any('resolveReviewThread' in a for a in args):
            raise Blocked('resolveReviewThread')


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
)


def main():
    try:
        command = json.load(sys.stdin).get('tool_input', {}).get('command', '')
    except ValueError:
        return 0
    try:
        check_text(command)
    except Blocked as blocked:
        if str(blocked) == 'resolveReviewThread':
            print('[block-destructive] 리뷰 스레드는 직접 해결 처리하지 않습니다(CLAUDE.md 코드 리뷰). '
                  'CodeRabbit이 답글과 새 커밋을 보고 해결하게 하세요.', file=sys.stderr)
        else:
            print(f'[block-destructive] 커밋하지 않은 작업을 지울 수 있는 명령이라 막았습니다: {blocked}', file=sys.stderr)
            print('필요하면 사용자가 직접 실행하거나, 지울 대상을 사용자에게 보여 주고 다른 방법을 정하세요.', file=sys.stderr)
        return 2
    except Exception:
        # 해석하다 예상하지 못한 오류가 나면, 막을 명령 이름이 글자로라도 있을 때 막는다
        if FALLBACK.search(command):
            print('[block-destructive] 명령을 해석하지 못했고, 지울 수 있는 명령 이름이 들어 있어 막았습니다. '
                  '스크립트를 파일로 써서 실행하세요.', file=sys.stderr)
            return 2
    return 0


if __name__ == '__main__':
    sys.exit(main())
