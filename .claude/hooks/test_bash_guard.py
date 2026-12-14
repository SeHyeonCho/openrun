"""bash-guard.sh(셸 명령 검사 훅)가 막을 명령을 막고, 평소 명령은 통과시키는지 확인한다.

훅을 Claude Code가 부르는 것처럼 표준 입력으로 JSON을 넘겨 실행하고 종료 코드를 본다(2: 막음, 0: 통과).
실행: python3 -m unittest discover -s .claude/hooks -p 'test_*.py'
"""
import json
import os
import subprocess
import unittest

HOOK = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'bash-guard.sh')


def run_hook(command, cwd=None):
    payload = json.dumps({'tool_input': {'command': command}, 'cwd': cwd or os.getcwd()})
    return subprocess.run([HOOK], input=payload, capture_output=True, text=True, cwd=cwd, timeout=30)


class HookCase(unittest.TestCase):
    def assertBlocked(self, command, cwd=None):
        result = run_hook(command, cwd)
        self.assertEqual(result.returncode, 2, f'막혀야 하는데 통과했다: {command}\n{result.stderr}')
        return result.stderr

    def assertAllowed(self, command, cwd=None):
        result = run_hook(command, cwd)
        self.assertEqual(result.returncode, 0, f'통과해야 하는데 막혔다: {command}\n{result.stderr}')


class DestructiveCommandTest(HookCase):
    """커밋하지 않은 작업을 지우는 명령과 리뷰 스레드 해결 호출(PR #79)."""

    def test_blocks_commands_that_discard_work(self):
        for command in [
            'git clean -fd',
            'git checkout -- src',
            'git checkout .',
            'git checkout -f main',
            'git switch --discard-changes main',
            'git restore src/Foo.java',
            'git reset --hard HEAD~1',
            'git stash drop',
            'rm -rf build',
            'rm -r -f build',
            'find . -name "*.tmp" -delete',
            'find . -exec rm -rf {} +',
        ]:
            with self.subTest(command=command):
                self.assertBlocked(command)

    def test_looks_inside_wrappers_substitutions_and_shells(self):
        for command in [
            'bash -c "git clean -fd"',
            'echo $(git reset --hard)',
            'cd /tmp && rm -rf x',
            'sudo rm -rf /x',
            'env -S "git clean -fd"',
            'cat script.sh | bash',
            'bash <<EOF\ngit clean -fd\nEOF',
        ]:
            with self.subTest(command=command):
                self.assertBlocked(command)

    def test_blocks_resolving_review_threads(self):
        stderr = self.assertBlocked("gh api graphql -f query='mutation { resolveReviewThread(input: {threadId: \"x\"}) { thread { id } } }'")
        self.assertIn('리뷰 스레드', stderr)

    def test_allows_everyday_commands(self):
        for command in [
            'ls -la',
            'git status --short',
            'git diff main...HEAD',
            'git switch -c chore/1-x',
            'git restore --staged src/Foo.java',
            'rm build/tmp.txt',
            './gradlew build --rerun-tasks',
            'echo "git clean 은 막힌다"',
        ]:
            with self.subTest(command=command):
                self.assertAllowed(command)


if __name__ == '__main__':
    unittest.main()
