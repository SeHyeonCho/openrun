"""PR 본문이 템플릿(.github/pull_request_template.md)과 이전 PR의 모양을 따르는지 본다. writing_rules.py가 부른다.

보는 것
1. 섹션 제목과 순서. 모든 PR에 6개를 두고, `⚡ 성능 · 동시성`만 락·트랜잭션·공유 자원을 바꿀 때 둔다.
   코드 블록 안의 `## …` 줄은 제목이 아니다. 제목 끝 공백은 무시한다
2. `🧪 테스트 증명`의 빌드 출력 블록: 한 코드 블록 안에 `$ ./gradlew build --rerun-tasks`, 다섯 단계 줄, BUILD SUCCESSFUL,
   실행한 작업 수가 차례로 오고 블록이 닫힌다. 화면을 바꾼 PR(frontend_changed)은 같은 블록에서 서버 빌드 앞에
   화면 명령, 테스트 수(Test Files, Tests), 빌드 결과(built in)를 둔다
3. CI 줄(`- CI:`)은 있으면 빌드 출력 블록 바로 아래 첫 줄이다. 코드 블록 안의 `- CI:`는 CI 줄이 아니다
4. 남은 HTML 주석(템플릿 안내)과 재사용한 빌드 결과 표시
코드 블록은 CommonMark처럼 ``` 또는 ~~~ 세 개 이상으로 열고, 같은 문자로 같거나 긴 줄에서 닫는다.
닫는 줄의 구분자 뒤에는 ASCII 공백과 탭만 올 수 있다(줄바꿈 없는 공백 등이 있으면 블록이 이어진다).
"""
import re

SECTIONS = ['📌 관련 이슈', '✨ 변경 사항', '🧪 테스트 증명', '⚡ 성능 · 동시성', '🏁 완성도', '💭 결정 · 고민 사항', '✅ 체크리스트']
OPTIONAL = {'⚡ 성능 · 동시성'}
EVIDENCE = '🧪 테스트 증명'
BUILD_COMMAND = '$ ./gradlew build --rerun-tasks'
FRONTEND_COMMAND = '$ (cd frontend && npm ci && npm test && npm run build)'
FRONTEND_RESULTS = [re.compile(r'^Test Files\s'), re.compile(r'^Tests\s'), re.compile(r'built in')]
BUILD_TASKS = ['> Task :compileJava', '> Task :bootJar', '> Task :compileTestJava', '> Task :test', '> Task :build']
BUILD_DONE = re.compile(r'^BUILD SUCCESSFUL in \S.*$')
TASK_COUNT = re.compile(r'^(\d+) actionable tasks?: (\d+) executed$')
FENCE = re.compile(r'^ {0,3}(`{3,}|~{3,})(.*)$')
HEADING = re.compile(r'^## +(.*?)\s*$')


class Line:
    def __init__(self, text, inside, opens, closes):
        self.text = text
        self.inside = inside  # 코드 블록 안의 내용 줄
        self.opens = opens
        self.closes = closes


def classify(lines):
    """줄마다 코드 블록 안인지, 블록을 여는지 닫는지 표시한다."""
    result = []
    fence = None
    for text in lines:
        match = FENCE.match(text)
        if fence is None:
            if match and not (match.group(1)[0] == '`' and '`' in match.group(2)):
                fence = match.group(1)
                result.append(Line(text, False, True, False))
            else:
                result.append(Line(text, False, False, False))
        elif match and match.group(1)[0] == fence[0] and len(match.group(1)) >= len(fence) \
                and not match.group(2).strip(' \t'):
            fence = None
            result.append(Line(text, False, False, True))
        else:
            result.append(Line(text, True, False, False))
    return result


def headings(lines):
    """코드 블록 밖의 `## ` 제목과 그 위치."""
    found = []
    for index, line in enumerate(lines):
        if line.inside or line.opens or line.closes:
            continue
        match = HEADING.match(line.text)
        if match:
            found.append((match.group(1), index))
    return found


def section_problems(found):
    names = [title for title, _ in found]
    expected = [title for title in SECTIONS if title not in OPTIONAL or title in names]
    if names != expected:
        return [f'섹션 제목이 템플릿과 다르다. 지금: {" / ".join(names) or "없음"}. '
                f'필요: {" / ".join(title for title in SECTIONS if title not in OPTIONAL)}'
                f'(`⚡ 성능 · 동시성`은 락·트랜잭션을 바꿀 때만 `🧪 테스트 증명` 다음에)']
    return []


def build_block_problems(section, frontend_changed):
    commands = [i for i, line in enumerate(section) if line.text.strip() == BUILD_COMMAND]
    if not commands:
        return [f'`🧪 테스트 증명`에 `{BUILD_COMMAND}` 빌드 출력 블록이 없다']
    command = commands[0]
    if not section[command].inside:
        return ['빌드 명령이 출력과 같은 코드 블록 안에 있지 않다']
    problems = []
    if frontend_changed:
        opening = max(i for i in range(command) if section[i].opens)
        before = [line.text.strip() for line in section[opening + 1:command] if line.text.strip()]
        if FRONTEND_COMMAND not in before or not all(any(p.search(t) for t in before) for p in FRONTEND_RESULTS):
            problems.append(f'화면(frontend/)을 바꾼 PR이다. 빌드 출력 블록에서 서버 빌드 앞에 `{FRONTEND_COMMAND}`와 '
                            '테스트 수(Test Files, Tests), 빌드 결과(built in)를 둔다')
    output = []
    closing = None
    for i in range(command + 1, len(section)):
        if section[i].closes:
            closing = i
            break
        if section[i].text.strip():
            output.append(section[i].text.strip())
    if output[:len(BUILD_TASKS)] != BUILD_TASKS:
        problems.append('빌드 명령 다음에 다섯 단계 줄(compileJava, bootJar, compileTestJava, test, build)을 줄이지 않고 둔다')
    rest = output[len(BUILD_TASKS):]
    if closing is None or len(rest) != 2 or not BUILD_DONE.match(rest[0]) or not TASK_COUNT.match(rest[1]):
        problems.append('단계 줄 다음에 `BUILD SUCCESSFUL in …`, `N actionable tasks: N executed`만 두고 코드 블록을 닫는다')
        return problems
    counts = TASK_COUNT.match(rest[1])
    if counts.group(1) != counts.group(2):
        problems.append('실행한 작업 수가 전체와 다르다. --rerun-tasks로 다시 실행한 결과를 쓴다')
    below = [line for line in section[closing + 1:] if line.text.strip()]
    ci = [i for i, line in enumerate(below) if not line.inside and line.text.startswith('- CI:')]
    if ci and ci[0] != 0:
        problems.append('CI 줄(`- CI:`)은 빌드 출력 블록 바로 아래 첫 줄에 둔다')
    return problems


def problems(body, frontend_changed=False):
    lines = classify(body.replace('\r\n', '\n').split('\n'))
    found = []
    if '<!--' in body:
        found.append('템플릿의 HTML 주석(작성 안내)이 남아 있다')
    if 'UP-TO-DATE' in body:
        found.append('재사용한 빌드 결과(UP-TO-DATE)가 있다. --rerun-tasks로 다시 실행한 결과를 쓴다')
    titles = headings(lines)
    sections = section_problems(titles)
    found += sections
    if not sections:
        positions = [index for _, index in titles]
        start = positions[[title for title, _ in titles].index(EVIDENCE)]
        end = next((p for p in positions if p > start), len(lines))
        found += build_block_problems(lines[start + 1:end], frontend_changed)
    return found
