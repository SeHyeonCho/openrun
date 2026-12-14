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
        stderr = self.assertBlocked("timeout 60 gh api graphql -f query='mutation { resolveReviewThread(input: {threadId: \"x\"}) { thread { id } } }'")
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


class GhTimeoutTest(HookCase):
    """gh는 시간 제한을 붙여 실행한다. 응답이 멈추면 작업이 끊긴다(PR #77)."""

    def test_blocks_gh_without_timeout(self):
        for command in [
            'gh pr view 1',
            'cd /x && gh issue list',
            'echo $(gh pr view 1 --json body)',
            'bash -c "gh pr checks 1"',
            'GH_PAGER= gh api repos/{owner}/{repo}',
            'nohup gh run watch 1',
            'timeout gh pr view 1',
            'timeout 30 echo x && gh pr view 1',
            'xargs gh pr view',
        ]:
            with self.subTest(command=command):
                self.assertIn('timeout', self.assertBlocked(command))

    def test_allows_gh_with_timeout(self):
        for command in [
            'timeout 30 gh pr view 1',
            'timeout 60 gh api graphql -f query=x',
            'timeout -k 5 30s gh pr checks 1',
            'timeout --signal=KILL 30 gh issue list',
            'GH_PAGER= timeout 30 gh api repos/{owner}/{repo}',
            'cd /x && timeout 30 gh issue view 1 && timeout 30 gh pr list',
            'echo $(timeout 30 gh pr view 1 --json body)',
            'bash -c "timeout 30 gh pr checks 1"',
            'which gh',
            'command -v gh',
            'echo "gh pr view 는 막힌다"',
            'test -s b.md && timeout 30 gh issue edit 1 -F b.md',
        ]:
            with self.subTest(command=command):
                self.assertAllowed(command)


class KillByNameTest(HookCase):
    """이름으로 끄면 다른 세션의 프로세스까지 꺼진다."""

    def test_blocks_kill_by_name(self):
        for command in ['pkill -f vite', 'killall java', 'sudo pkill node', 'bash -c "pkill -f bootRun"']:
            with self.subTest(command=command):
                self.assertIn('PID', self.assertBlocked(command))

    def test_allows_kill_by_pid(self):
        for command in ['kill 1234', 'kill $(lsof -ti tcp:8080)', 'pgrep -f bootRun']:
            with self.subTest(command=command):
                self.assertAllowed(command)


class BodyUploadTest(HookCase):
    """받아 고친 본문을 비었는지 확인하지 않고 올리면 빈 본문이 올라갈 수 있다(PR #96)."""

    def test_blocks_unchecked_body_upload(self):
        for command in [
            'timeout 30 gh pr edit 1 --body-file body.md',
            'timeout 30 gh pr view 1 --json body --jq .body > b.md && timeout 30 gh pr edit 1 --body-file b.md',
            'test -s other.md && timeout 30 gh pr edit 1 --body-file b.md',
            'test -s b.md; timeout 30 gh pr edit 1 --body-file b.md',
            'test -s b.md || timeout 30 gh pr edit 1 --body-file b.md',
            'test -s b.md && echo ok\ntimeout 30 gh pr edit 1 --body-file b.md',
            'test -s a.md && timeout 30 gh issue edit 1 -F b.md',
            'test -s b.md && timeout 30 gh pr edit 1 --body-file=c.md',
            'timeout 30 gh pr edit 1 --body-file -',
        ]:
            with self.subTest(command=command):
                self.assertIn('test -s', self.assertBlocked(command))

    def test_allows_checked_body_upload_and_other_edits(self):
        for command in [
            'timeout 30 gh pr view 1 --json body --jq .body > b.md && python3 fix.py b.md && test -s b.md'
            ' && timeout 30 gh pr edit 1 --body-file b.md',
            '[ -s "$B" ] && timeout 30 gh pr edit 1 --body-file "$B"',
            "python3 - b.md <<'EOF' && test -s b.md && timeout 30 gh issue edit 1 --body-file b.md\nprint(1)\nEOF",
            'timeout 30 gh pr edit 1 --add-label x',
            'timeout 30 gh pr create --body-file b.md --title t',
        ]:
            with self.subTest(command=command):
                self.assertAllowed(command)


if __name__ == '__main__':
    unittest.main()
