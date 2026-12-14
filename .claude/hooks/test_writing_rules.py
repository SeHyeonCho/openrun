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


class OutsideSourceTest(WritingCase):
    """저장소 밖 자료를 근거로 쓰지 않는다(#90, #94)."""

    def test_denies_outside_sources(self):
        for body in ['리뷰 보고서의 이슈 초안을 따랐다', 'notes/session-handoff.md 참고', 'AI 메모리에 적어 둔 결정']:
            with self.subTest(body=body):
                self.assertDenied(f'timeout 30 gh pr comment 1 --body "{body}"', '저장소 밖')

    def test_allows_server_memory_metrics(self):
        self.assertAllowed('timeout 30 gh pr comment 1 --body "JVM 메모리 사용량이 늘었다"')

    def test_commit_message_is_not_github_text(self):
        subprocess.run(['git', 'init', '-q'], cwd=self.dir, check=True)
        self.assertAllowed('git commit -m "docs: 리뷰 보고서 형식 정리"')

    def test_denies_commit_outside_a_repository(self):
        self.assertDenied('git commit -m "docs: 소개"', '스테이징')


class ReplyToneTest(WritingCase):
    """CodeRabbit 답글은 반말로, 평가하는 첫마디 없이 쓴다."""

    REPLY = "timeout 30 gh api -X POST 'repos/o/r/pulls/1/comments/2/replies' -f body='{}'"

    def test_denies_polite_or_evaluative_replies(self):
        for body in ['반영했습니다. 커밋 abc', '확인해 주세요', '맞는 지적이야. 고쳤어', '좋은 제안이라 반영했어']:
            with self.subTest(body=body):
                self.assertDenied(self.REPLY.format(body), 'CodeRabbit')
        self.assertDenied('timeout 30 gh pr comment 1 --body "@coderabbitai 다시 확인해 주세요"', '존댓말')

    def test_allows_plain_replies(self):
        self.assertAllowed(self.REPLY.format('같은 규칙이 명세 3절에도 있어서 함께 고쳤어(abc1234)'))
        self.assertAllowed('timeout 30 gh pr comment 1 --body "@coderabbitai review"')
        self.assertAllowed('timeout 30 gh pr comment 1 --body "확인했습니다"')


class DecisionSentenceTest(WritingCase):
    """결정 문장은 이유를 앞에 두고 "~해서 ~하기로 했다"로 쓴다."""

    def test_denies_because_ending(self):
        body = self.write('b.md', '## 💭 결정 · 고민 사항\n- 설정으로 고른다. 같은 빌드에서 비교하기 때문이다\n')
        self.assertDenied(f'timeout 30 gh issue create --title t --body-file {body}', '때문이다')

    def test_allows_reason_first(self):
        body = self.write('b.md', '## 💭 결정 · 고민 사항\n- 같은 빌드에서 비교하려고 설정으로 고르기로 했다\n')
        self.assertAllowed(f'timeout 30 gh issue edit 1 --body-file {body}')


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
