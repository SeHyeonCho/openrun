"""PR 본문이 템플릿(.github/pull_request_template.md)과 이전 PR의 모양을 따르는지 본다. writing_rules.py가 부른다.

보는 것
1. 섹션 제목과 순서. 모든 PR에 6개를 두고, `⚡ 성능 · 동시성`만 락·트랜잭션·공유 자원을 바꿀 때 둔다
2. `🧪 테스트 증명`의 빌드 출력 블록: `$ ./gradlew build --rerun-tasks` 다음에 다섯 단계 줄, BUILD SUCCESSFUL, 실행한 작업 수.
   화면을 바꾼 PR은 같은 블록에서 서버 빌드 앞에 화면 테스트·빌드 결과를 둔다
3. CI 줄(`- CI:`)은 있으면 빌드 출력 블록 바로 아래 첫 줄이다
4. 남은 HTML 주석(템플릿 안내)과 재사용한 빌드 결과(UP-TO-DATE)
"""
import re

SECTIONS = ['📌 관련 이슈', '✨ 변경 사항', '🧪 테스트 증명', '⚡ 성능 · 동시성', '🏁 완성도', '💭 결정 · 고민 사항', '✅ 체크리스트']
OPTIONAL = {'⚡ 성능 · 동시성'}
BUILD_COMMAND = '$ ./gradlew build --rerun-tasks'
BUILD_TASKS = ['> Task :compileJava', '> Task :bootJar', '> Task :compileTestJava', '> Task :test', '> Task :build']
BUILD_DONE = re.compile(r'^BUILD SUCCESSFUL in \S.*$')
TASK_COUNT = re.compile(r'^(\d+) actionable tasks?: (\d+) executed$')


def section_problems(lines):
    found = [line[3:].strip() for line in lines if line.startswith('## ')]
    expected = [name for name in SECTIONS if name not in OPTIONAL or name in found]
    if found != expected:
        return [f'섹션 제목이 템플릿과 다르다. 지금: {" / ".join(found) or "없음"}. '
                f'필요: {" / ".join(name for name in SECTIONS if name not in OPTIONAL)}'
                f'(`⚡ 성능 · 동시성`은 락·트랜잭션을 바꿀 때만 `🧪 테스트 증명` 다음에)']
    return []


def evidence_lines(lines):
    start = lines.index('## 🧪 테스트 증명') + 1
    end = next((i for i in range(start, len(lines)) if lines[i].startswith('## ')), len(lines))
    return lines[start:end]


def build_block_problems(section):
    try:
        command = section.index(BUILD_COMMAND)
    except ValueError:
        return [f'`🧪 테스트 증명`에 `{BUILD_COMMAND}` 빌드 출력 블록이 없다']
    opening = max((i for i in range(command) if section[i].startswith('```')), default=None)
    if opening is None or any(line.startswith('```') for line in section[opening + 1:command]):
        return ['빌드 명령이 코드 블록 안에 있지 않다']
    after = [line for line in section[command + 1:] if line.strip()]
    tail = after[:len(BUILD_TASKS) + 3]
    problems = []
    if tail[:len(BUILD_TASKS)] != BUILD_TASKS:
        problems.append('빌드 명령 다음에 다섯 단계 줄(compileJava, bootJar, compileTestJava, test, build)을 줄이지 않고 둔다')
    rest = tail[len(BUILD_TASKS):]
    if len(rest) < 3 or not BUILD_DONE.match(rest[0]) or not TASK_COUNT.match(rest[1]) or not rest[2].startswith('```'):
        problems.append('단계 줄 다음에 `BUILD SUCCESSFUL in …`, `N actionable tasks: N executed`를 두고 블록을 닫는다')
        return problems
    counts = TASK_COUNT.match(rest[1])
    if counts.group(1) != counts.group(2):
        problems.append('실행한 작업 수가 전체와 다르다. --rerun-tasks로 다시 실행한 결과를 쓴다')
    closing = section.index(rest[2], command + 1)
    below = [line for line in section[closing + 1:] if line.strip()]
    ci = [i for i, line in enumerate(below) if line.startswith('- CI:')]
    if ci and ci[0] != 0:
        problems.append('CI 줄(`- CI:`)은 빌드 출력 블록 바로 아래 첫 줄에 둔다')
    return problems


def problems(body):
    lines = body.replace('\r\n', '\n').split('\n')
    found = []
    if '<!--' in body:
        found.append('템플릿의 HTML 주석(작성 안내)이 남아 있다')
    if 'UP-TO-DATE' in body:
        found.append('재사용한 빌드 결과(UP-TO-DATE)가 있다. --rerun-tasks로 다시 실행한 결과를 쓴다')
    sections = section_problems(lines)
    found += sections
    if not sections:
        found += build_block_problems(evidence_lines(lines))
    return found
