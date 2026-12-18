"""PR 본문 모양 검사(pr_body.py)와, 그 검사를 거치는 글쓰기 규칙 훅을 확인한다.

testdata/의 본문은 이미 머지한 PR(#94, #96, #100, #102)의 본문 그대로다. 이 모양은 통과해야 한다.
실행: python3 -m unittest discover -s .claude/hooks -p 'test_*.py'
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import pr_body  # noqa: E402

HOOK = os.path.join(HERE, 'writing-rules.sh')
MERGED = [94, 96, 100, 102]


def merged_body(number):
    with open(os.path.join(HERE, 'testdata', f'pr-{number}-body.md'), encoding='utf-8') as f:
        return f.read()


def without_section(body, title):
    lines = body.split('\n')
    start = lines.index(f'## {title}')
    end = next(i for i in range(start + 1, len(lines)) if lines[i].startswith('## '))
    return '\n'.join(lines[:start] + lines[end:])


class ShapeTest(unittest.TestCase):
    def test_merged_bodies_pass(self):
        for number in MERGED:
            with self.subTest(pr=number):
                self.assertEqual(pr_body.problems(merged_body(number)), [])

    def assertProblem(self, body, says, frontend_changed=False):
        found = pr_body.problems(body, frontend_changed=frontend_changed)
        self.assertTrue(any(says in problem for problem in found), f'"{says}"가 나와야 하는데: {found}')

    def test_sections(self):
        body = merged_body(102)
        self.assertProblem(without_section(body, '🏁 완성도'), '섹션 제목')
        self.assertProblem(body.replace('## 💭 결정 · 고민 사항', '## 💭 결정 · 고민 사항 (해당 시)'), '섹션 제목')
        swapped = body.replace('## ✨ 변경 사항', '## TMP').replace('## 📌 관련 이슈', '## ✨ 변경 사항').replace('## TMP', '## 📌 관련 이슈')
        self.assertProblem(swapped, '섹션 제목')
        self.assertEqual(pr_body.problems(without_section(merged_body(100), '⚡ 성능 · 동시성')), [])

    def test_build_block(self):
        body = merged_body(102)
        self.assertProblem(body.replace('> Task :bootJar\n', ''), '다섯 단계')
        self.assertProblem(body.replace('8 actionable tasks: 8 executed', '8 actionable tasks: 3 executed'), '작업 수')
        self.assertProblem(body.replace('BUILD SUCCESSFUL in 2m 2s\n', ''), 'BUILD SUCCESSFUL')
        self.assertProblem(body.replace('$ ./gradlew build --rerun-tasks', '$ ./gradlew build'), '빌드 출력 블록이 없다')
        self.assertProblem(body.replace('> Task :test\n', '> Task :test UP-TO-DATE\n'), 'UP-TO-DATE')

    def test_ci_line_right_below_block(self):
        body = merged_body(102)
        lines = body.split('\n')
        ci = next(i for i, line in enumerate(lines) if line.startswith('- CI:'))
        moved = lines[:ci] + lines[ci + 1:ci + 2] + [lines[ci]] + lines[ci + 2:]
        self.assertProblem('\n'.join(moved), 'CI 줄')
        self.assertEqual(pr_body.problems('\n'.join(lines[:ci] + lines[ci + 1:])), [])

    def test_headings_inside_code_blocks_are_not_sections(self):
        body = merged_body(94).replace('## ✨ 변경 사항\n', '## ✨ 변경 사항\n```\n## 재현 절차\n```\n~~~~\n```\n## 안쪽\n~~~~\n')
        self.assertEqual(pr_body.problems(body), [])

    def test_trailing_spaces_in_headings(self):
        body = merged_body(94).replace('## 🧪 테스트 증명\n', '## 🧪 테스트 증명  \n')
        self.assertEqual(pr_body.problems(body), [])

    def test_build_command_must_share_a_block_with_its_output(self):
        body = merged_body(102)
        lines = body.split('\n')
        command = lines.index('$ ./gradlew build --rerun-tasks')
        opening = max(i for i in range(command) if lines[i].startswith('```'))
        outside = lines[:opening] + ['```', '```', '$ ./gradlew build --rerun-tasks', '```'] + lines[command + 1:]
        self.assertProblem('\n'.join(outside), '코드 블록')

    def test_closing_fence_allows_only_ascii_spaces(self):
        body = merged_body(94).replace('8 actionable tasks: 8 executed\n```\n', '8 actionable tasks: 8 executed\n```\u00a0\n')
        # 블록이 닫히지 않아 뒤의 제목이 모두 코드 블록 안으로 들어간다(렌더링과 같다)
        self.assertProblem(body, '섹션 제목')
        self.assertEqual(pr_body.problems(merged_body(94).replace('8 executed\n```\n', '8 executed\n``` \t\n')), [])

    def test_frontend_changes_need_frontend_results(self):
        self.assertEqual(pr_body.problems(merged_body(102), frontend_changed=True), [])
        self.assertProblem(merged_body(100), '화면', frontend_changed=True)
        lines = merged_body(102).split('\n')
        command = lines.index('$ ./gradlew build --rerun-tasks')
        opening = max(i for i in range(command) if lines[i].startswith('```'))
        self.assertProblem('\n'.join(lines[:opening + 1] + lines[command:]), '화면', frontend_changed=True)
        self.assertEqual(pr_body.problems(merged_body(100)), [])

    def test_ci_line_inside_example_block_is_not_the_ci_line(self):
        lines = merged_body(94).split('\n')
        ci = next(i for i, line in enumerate(lines) if line.startswith('- CI:'))
        example = ['```', '- CI: 대기', '```']
        self.assertEqual(pr_body.problems('\n'.join(lines[:ci] + example + lines[ci + 1:])), [])
        self.assertProblem('\n'.join(lines[:ci] + example + lines[ci:]), 'CI 줄')

    def test_template_comment(self):
        self.assertProblem(merged_body(94).replace('## ✨ 변경 사항\n', '## ✨ 변경 사항\n<!-- 무엇을 -->\n'), 'HTML 주석')


class HookTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir)
        for args in (['init', '-q', '-b', 'main'], ['config', 'user.email', 't@example.com'], ['config', 'user.name', 't'],
                     ['commit', '-q', '--allow-empty', '-m', 'first'], ['switch', '-q', '-c', 'chore/1-x']):
            subprocess.run(['git', *args], cwd=self.dir, check=True)

    def commit_frontend_change(self):
        os.makedirs(os.path.join(self.dir, 'frontend'))
        with open(os.path.join(self.dir, 'frontend', 'a.ts'), 'w') as f:
            f.write('export {};\n')
        subprocess.run(['git', 'add', 'frontend'], cwd=self.dir, check=True)
        subprocess.run(['git', 'commit', '-q', '-m', 'frontend'], cwd=self.dir, check=True)

    def test_frontend_change_needs_frontend_results_in_body(self):
        self.commit_frontend_change()
        server_only = self.body_file(merged_body(100))
        self.assertEqual(self.run_hook(f'timeout 30 gh pr create --title t --body-file {server_only}').returncode, 2)
        with_frontend = self.body_file(merged_body(102))
        self.assertEqual(self.run_hook(f'timeout 30 gh pr create --title t --body-file {with_frontend}').returncode, 0)

    def test_denies_pr_body_outside_a_branch_with_main(self):
        outside = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, outside)
        with open(os.path.join(outside, 'b.md'), 'w', encoding='utf-8') as f:
            f.write(merged_body(100))
        payload = json.dumps({'tool_input': {'command': 'timeout 30 gh pr create --title t --body-file b.md'}, 'cwd': outside})
        result = subprocess.run([HOOK], input=payload, capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 2, result.stderr)

    def run_hook(self, command):
        payload = json.dumps({'tool_input': {'command': command}, 'cwd': self.dir})
        return subprocess.run([HOOK], input=payload, capture_output=True, text=True, timeout=30)

    def body_file(self, text):
        with open(os.path.join(self.dir, 'b.md'), 'w', encoding='utf-8') as f:
            f.write(text)
        return 'b.md'

    def test_checks_pr_create_and_body_edit(self):
        bad = self.body_file(without_section(merged_body(102), '🏁 완성도'))
        for command in [f'timeout 30 gh pr create --title t --body-file {bad}',
                        f'test -s {bad} && timeout 30 gh pr edit 1 --body-file {bad}']:
            with self.subTest(command=command):
                result = self.run_hook(command)
                self.assertEqual(result.returncode, 2, result.stderr)
                self.assertIn('모양', result.stderr)
        good = self.body_file(merged_body(100))
        self.assertEqual(self.run_hook(f'timeout 30 gh pr create --title t --body-file {good}').returncode, 0)

    def test_denies_pr_create_without_body_and_api_body_edit(self):
        for command in ['timeout 30 gh pr create --title t --fill',
                        "timeout 30 gh api -X PATCH repos/o/r/pulls/12 -f body='x'"]:
            with self.subTest(command=command):
                self.assertEqual(self.run_hook(command).returncode, 2)

    def test_allows_other_pr_commands(self):
        for command in ['timeout 30 gh pr edit 1 --add-label x',
                        "timeout 30 gh api -X POST 'repos/o/r/pulls/1/comments/2/replies' -f body='고쳤어(abc1234)'",
                        'timeout 30 gh api repos/o/r/pulls/12 --jq .body']:
            with self.subTest(command=command):
                self.assertEqual(self.run_hook(command).returncode, 0, self.run_hook(command).stderr)


if __name__ == '__main__':
    unittest.main()
