"""PreToolUse(Bash) 훅 본체: 커밋하지 않은 작업을 지우는 명령과 리뷰 스레드를 직접 해결 처리하는 호출을 막는다.

판정 기준은 "셸이 실제로 실행할 명령"이다. 작은따옴표 밖의 명령 치환($(...), `...`, <(...))을 먼저 꺼내 검사하고,
명령 문자열을 셸처럼 단어로 나눈 뒤(따옴표, 줄 잇기, 명령 구분자, 리다이렉트),
명령마다 실행 파일 이름과 옵션을 해석해 판정한다. `bash -c`, `eval`, `find -exec`의 안쪽 명령도 같은 방법으로 본다.
실수 방지 장치이고 보안 경계는 아니다. 변수에 담거나 인코딩한 명령은 해석하지 않는다.
"""
import json
import os
import re
import shlex
import sys

SEPARATORS = {';', '&', '|', '(', ')', '`', '\n'}
WRAPPERS = {'sudo', 'doas', 'env', 'command', 'builtin', 'exec', 'xargs', 'nohup', 'time', 'nice', 'timeout', 'caffeinate'}
SHELLS = {'bash', 'sh', 'zsh', 'dash', 'ksh'}
GIT_VALUE_OPTIONS = {'-C', '-c', '--git-dir', '--work-tree', '--namespace', '--config-env', '--exec-path', '--super-prefix', '--attr-source'}
ASSIGNMENT = re.compile(r'^[A-Za-z_][A-Za-z0-9_]*=')
# 명령 앞에 오는 셸 예약어(for ... ; do rm ...)는 건너뛰고 그 뒤를 명령으로 본다
KEYWORDS = {'if', 'then', 'else', 'elif', 'while', 'until', 'do', '!', '{', '}'}


class Blocked(Exception):
    pass


def tokens(text):
    text = text.replace('\\\n', '')
    lexer = shlex.shlex(text, posix=True, punctuation_chars=';&|()`<>\n')
    lexer.whitespace = ' \t\r'
    # 공백과 구분 문자로만 나눈다. 끄면 한글·+·@·: 같은 문자가 든 경로가 여러 단어로 쪼개진다
    lexer.whitespace_split = True
    lexer.commenters = ''
    return list(lexer)


def matching_paren(text, start):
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


def substitutions(text):
    """작은따옴표 밖에 있는 $(...), `...`, <(...), >(...)의 안쪽 명령을 꺼낸다. 큰따옴표 안에서도 셸이 실행하는 부분이다."""
    found = []
    quote = None
    i = 0
    while i < len(text):
        c = text[i]
        if quote == "'":
            if c == "'":
                quote = None
        elif c == '\\':
            i += 1
        elif c == "'" and quote is None:
            quote = "'"
        elif c == '"':
            quote = None if quote == '"' else '"'
        elif c in '$<>' and text[i + 1:i + 2] == '(' and text[i + 2:i + 3] != '(':
            end = matching_paren(text, i + 1)
            found.append(text[i + 2:end])
            i = end
        elif c == '`':
            end = text.find('`', i + 1)
            end = len(text) if end < 0 else end
            found.append(text[i + 1:end])
            i = end
        i += 1
    return found


def is_redirect(token):
    return bool(token) and set(token) <= set('<>&') and ('<' in token or '>' in token)


def commands(text):
    current = []
    skip_target = False
    for token in tokens(text):
        if skip_target:
            # 리다이렉트 뒤의 파일 이름은 명령이나 인자가 아니다
            skip_target = False
            continue
        if is_redirect(token):
            skip_target = True
            continue
        if token and set(token) <= SEPARATORS:
            if current:
                yield current
            current = []
        else:
            current.append(token)
    if current:
        yield current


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


def check_text(text, depth=0):
    if depth > 5:
        return
    for inner in substitutions(text):
        check_text(inner, depth + 1)
    for argv in commands(text):
        check_argv(argv, depth)


def check_argv(argv, depth):
    i = 0
    while i < len(argv) and (ASSIGNMENT.match(argv[i]) or argv[i] in KEYWORDS):
        i += 1
    argv = argv[i:]
    if not argv:
        return
    command = name(argv[0])
    args = argv[1:]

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
    except ValueError:
        # 따옴표가 닫히지 않는 등 해석하지 못하면, 막을 명령 이름이 글자로라도 있을 때 막는다
        if FALLBACK.search(command):
            print('[block-destructive] 명령을 해석하지 못했고, 지울 수 있는 명령 이름이 들어 있어 막았습니다. '
                  '스크립트를 파일로 써서 실행하세요.', file=sys.stderr)
            return 2
    return 0


if __name__ == '__main__':
    sys.exit(main())
