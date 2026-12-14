"""writing-rules.sh(글쓰기 규칙 훅)가 규칙을 어긴 글을 막고, 지킨 글은 통과시키는지 확인한다.

실행: python3 -m unittest discover -s .claude/hooks -p 'test_*.py'
"""
import json
import os
import shutil
import subprocess
import tempfile
import unittest

HOOK = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'writing-rules.sh')


class WritingCase(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir)

    def write(self, name, text):
        with open(os.path.join(self.dir, name), 'w', encoding='utf-8') as f:
            f.write(text)
        return name

    def run_hook(self, command):
        payload = json.dumps({'tool_input': {'command': command}, 'cwd': self.dir})
        return subprocess.run([HOOK], input=payload, capture_output=True, text=True, timeout=30)

    def assertDenied(self, command, says=''):
        result = self.run_hook(command)
        self.assertEqual(result.returncode, 2, f'막혀야 하는데 통과했다: {command}\n{result.stderr}')
        self.assertIn(says, result.stderr)

    def assertAllowed(self, command):
        result = self.run_hook(command)
        self.assertEqual(result.returncode, 0, f'통과해야 하는데 막혔다: {command}\n{result.stderr}')


class MovedRulesTest(WritingCase):
    """로컬 설정에서 옮겨 온 규칙: 번호 붙여쓰기, 제목의 단계 코드, 개인 목적 단어와 가설 꼬리표."""

    def test_attached_number(self):
        self.assertDenied('timeout 30 gh pr comment 1 --body "#12에서 고쳤다"', '띄어')
        body = self.write('b.md', 'Closes #12\n#34를 보면 된다\n')
        self.assertDenied(f'test -s {body} && timeout 30 gh pr edit 1 --body-file {body}', '띄어')
        self.assertAllowed('timeout 30 gh pr comment 1 --body "#12 에서 고쳤다"')

    def test_stage_code_in_title(self):
        self.assertDenied('timeout 30 gh issue create --title "feat: P1 측정" --body x', '단계 코드')
        self.assertAllowed('timeout 30 gh issue create --title "feat: 부하 측정" --body "P1 에서 한다"')

    def test_personal_words(self):
        self.assertDenied('timeout 30 gh issue create --title t --body "취업에 도움"', '쓰지 않기로')
        self.assertDenied('timeout 30 gh pr comment 1 --body "(검증하지 않은 가설) 빠를 것"', '쓰지 않기로')

    def test_reads_heredoc_in_command(self):
        self.assertDenied("timeout 30 gh pr comment 1 --body-file - <<'EOF'\n본문\nEOF", '표준 입력')
        self.assertDenied("cat > b.md <<'EOF' && timeout 30 gh pr comment 1 --body-file b.md\n#5에서\nEOF")

    def test_ignores_non_write_commands(self):
        self.assertAllowed('timeout 30 gh pr view 1 --json body')
        self.assertAllowed('echo "#12에서"')


class CannotJudgeTest(WritingCase):
    """판정할 수 없으면 막는다."""

    def test_denies_unreadable_or_stdin_body(self):
        self.assertDenied('timeout 30 gh pr create --title t --body-file missing.md', '읽지 못해')
        self.assertDenied('timeout 30 gh pr create --title t --body-file -', '표준 입력')
        self.assertDenied('timeout 30 gh pr create --title t -F', '표준 입력')
        self.assertDenied('timeout 30 gh api repos/o/r/issues --input missing.json', '읽지 못해')

    def test_reads_api_body_file(self):
        body = self.write('body.md', '#7에서 다룬다')
        self.assertDenied(f'timeout 30 gh api -X POST repos/o/r/issues/1/comments -F body=@{body}', '띄어')
        self.assertAllowed('timeout 30 gh api -X POST repos/o/r/issues/1/comments -F number=3 -f body="좋다"')


class CommitTest(WritingCase):
    """커밋은 메시지와 스테이징한 변경의 추가 줄을 본다. 규칙을 정의한 훅 파일은 뺀다."""

    def setUp(self):
        super().setUp()
        for args in (['init', '-q'], ['config', 'user.email', 't@example.com'], ['config', 'user.name', 't']):
            subprocess.run(['git', *args], cwd=self.dir, check=True)

    def stage(self, path, text):
        full = os.path.join(self.dir, path)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, 'w', encoding='utf-8') as f:
            f.write(text)
        subprocess.run(['git', 'add', path], cwd=self.dir, check=True)

    def test_checks_staged_additions(self):
        self.stage('README.md', '포트폴리오용 프로젝트\n')
        self.assertDenied('git commit -m "docs: 소개 추가"', '쓰지 않기로')

    def test_skips_rule_files(self):
        self.stage('.claude/hooks/writing_rules.py', "WORDS = ['취업']\n")
        self.stage('.claude/hooks/test_writing_rules.py', "'포트폴리오'\n")
        self.assertAllowed('git commit -m "chore: 글쓰기 규칙 추가"')

    def test_checks_message(self):
        self.assertDenied('git commit -m "fix: #3에서 난 오류"', '띄어')


if __name__ == '__main__':
    unittest.main()
