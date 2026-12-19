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
        self.assertDenied(f'test -s {body} && timeout 30 gh issue edit 1 --body-file {body}', '띄어')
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
        for body in ['반영했습니다. 커밋 abc', '확인해 주세요', '맞는 지적이야. 고쳤어', '좋은 제안이라 반영했어',
                     '수정했어요.', '누락입니다.', '다시 볼까요?', '이게 맞습니까?']:
            with self.subTest(body=body):
                self.assertDenied(self.REPLY.format(body), 'CodeRabbit')
        self.assertDenied('timeout 30 gh pr comment 1 --body "@coderabbitai 다시 확인해 주세요"', '존댓말')

    def test_allows_plain_replies(self):
        self.assertAllowed(self.REPLY.format('같은 규칙이 명세 3절에도 있어서 함께 고쳤어(abc1234)'))
        self.assertAllowed('timeout 30 gh pr comment 1 --body "@coderabbitai review"')
        self.assertAllowed('timeout 30 gh pr comment 1 --body "확인했습니다"')
        self.assertAllowed(self.REPLY.format('순서를 바꾸는 건 범위 밖이라 필요. 이슈로 남겼어'))
        self.assertAllowed('timeout 30 gh pr comment 1 --body "@coderabbitai 수요 예측을 추가했어."')
        self.assertAllowed(self.REPLY.format('이 훅은 보안 경계가 아니다. 값은 여러 곳을 지나다니다. 안 막히니까.'))

    def test_applies_tone_rules_to_each_comment(self):
        self.assertAllowed('timeout 30 gh pr comment 1 --body "@coderabbitai review" && '
                           'timeout 30 gh issue comment 2 --body "확인했습니다."')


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

    def test_denies_git_global_options_before_commit(self):
        self.assertDenied('git -C . commit -m "fix: #12에서 수정"', '전역 옵션')
        self.assertDenied('git --git-dir=.git commit -m "fix: 수정"', '전역 옵션')

    def test_reads_staged_changes_from_repository_root(self):
        self.stage('README.md', '포트폴리오용 프로젝트\n')
        os.makedirs(os.path.join(self.dir, 'frontend'))
        payload = json.dumps({'tool_input': {'command': 'git commit -m "docs: 소개"'}, 'cwd': os.path.join(self.dir, 'frontend')})
        result = subprocess.run([HOOK], input=payload, capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn('쓰지 않기로', result.stderr)
        self.stage('README.md', '소규모 공연 예매 서비스\n')
        result = subprocess.run([HOOK], input=payload, capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_reads_added_lines_that_look_like_diff_headers(self):
        self.stage('README.md', '++ 포트폴리오\n')
        self.assertDenied('git commit -m "docs: 소개"', '쓰지 않기로')

    def test_denies_staging_and_committing_in_one_command(self):
        with open(os.path.join(self.dir, 'README.md'), 'w', encoding='utf-8') as f:
            f.write('포트폴리오용 프로젝트\n')
        for command in ['git add README.md && git commit -m "docs: 소개"',
                        'git rm -q old.md && git commit -m "docs: 정리"',
                        'git commit -am "docs: 소개"',
                        'git commit --all -m "docs: 소개"',
                        'git commit -m "docs: 소개" README.md',
                        'git commit -m "docs: 소개" -- README.md',
                        'git commit -i README.md -m "docs: 소개"']:
            with self.subTest(command=command):
                self.assertDenied(command, '스테이징')
        self.assertAllowed('git status --short && git commit -q -m "docs: 소개"')

    def test_denies_moving_before_commit(self):
        self.assertDenied('cd frontend && git commit -m "fix: 수정"', 'cd')

    def test_denies_environment_that_can_change_the_index(self):
        for command in ['GIT_INDEX_FILE=/tmp/alt.index git commit -m "docs: 소개"',
                        'env GIT_DIR=/tmp/other git commit -m "docs: 소개"',
                        'export GIT_INDEX_FILE=/tmp/alt.index && git commit -m "docs: 소개"',
                        'source env.sh && git commit -m "docs: 소개"']:
            with self.subTest(command=command):
                self.assertDenied(command, '환경')


class OptionParsingTest(WritingCase):
    """명령마다 인자를 한 번만 해석하고, 값을 받는 옵션은 그 값을 소비한다."""

    def test_option_value_is_not_read_as_option(self):
        self.assertAllowed('timeout 30 gh issue comment 1 --body "--body-file"')
        self.assertDenied('timeout 30 gh issue comment 1 --body-file -', '표준 입력')

    def test_body_file_name_with_equals_sign(self):
        self.write('draft=v2.md', '#12에서 다룬다')
        self.assertDenied('timeout 30 gh issue comment 1 --body-file ./draft=v2.md', '띄어')

    def test_denies_value_option_followed_by_option(self):
        # 하위 명령마다 값이 없는 짧은 옵션(pr review -r·-a, release create -p)이 공통 표에서는 값 옵션이라
        # 뒤의 본문 옵션을 값으로 먹을 수 있다. 판정할 수 없으니 막는다
        self.write('body.md', '#12에서 다룬다')
        for command in ['timeout 30 gh pr review 1 -r --body-file body.md',
                        'timeout 30 gh pr review 1 -a -F body.md',
                        'timeout 30 gh pr review 1 -r --body-file=body.md',
                        'timeout 30 gh release create v1 -p --notes-file body.md']:
            with self.subTest(command=command):
                self.assertDenied(command, '긴 이름')

    def test_denies_grouped_short_options(self):
        # 붙여 쓴 짧은 옵션은 값인지, 값이 없는 옵션을 묶은 것인지 하위 명령마다 다르다. gh는 -rFbody.md를 -r과 -F body.md로 읽는다
        self.write('body.md', '#12에서 다룬다')
        for command in ['timeout 30 gh pr review 1 -rFbody.md',
                        'timeout 30 gh pr review 1 -rF body.md',
                        'timeout 30 gh pr review 1 -cFbody.md',
                        'timeout 30 gh issue edit 1 -lbug --body "고쳤다"']:
            with self.subTest(command=command):
                self.assertDenied(command, '묶은')

    def test_attached_body_option_is_checked(self):
        self.write('body.md', '#12에서 다룬다')
        self.assertDenied('timeout 30 gh issue comment 1 -Fbody.md', '띄어')
        self.assertAllowed('timeout 30 gh issue comment 1 -b고쳤다')

    def test_attached_body_option_with_equals_sign(self):
        # gh는 -F=body.md의 =를 떼고 body.md를 읽는다
        self.write('body.md', '고쳤다')
        self.assertAllowed('timeout 30 gh issue comment 1 -F=body.md')
        self.write('body.md', '#12에서 다룬다')
        self.assertDenied('timeout 30 gh issue comment 1 -F=body.md', '띄어')

    def test_long_boolean_option_keeps_body_checked(self):
        self.write('body.md', '#12에서 다룬다')
        self.assertDenied('timeout 30 gh pr review 1 --request-changes --body-file body.md', '띄어')

    def test_text_values_may_start_with_dash(self):
        self.assertAllowed('timeout 30 gh pr comment 1 -b "- 목록 항목으로 쓴 본문"')
        self.assertAllowed('timeout 30 gh issue edit 1 -l bug --body "고쳤다"')


class BodyFileUploadTest(WritingCase):
    """본문 파일을 올리는 호출에는 그 파일의 test -s만 둔다. 훅은 실행 전 파일을 읽는다."""

    def test_denies_commands_that_can_change_the_file(self):
        self.write('body.md', '본문')
        for command in ['cp revised.md body.md && test -s body.md && timeout 30 gh issue edit 1 --body-file body.md',
                        'test -s body.md && timeout 30 gh issue edit 1 -F body.md > body.md',
                        'python3 fix.py body.md && timeout 30 gh issue comment 1 --body-file body.md',
                        'timeout 30 gh issue comment 1 --body-file body.md 2> body.md',
                        'git push && test -s body.md && timeout 30 gh issue edit 1 --body-file body.md']:
            with self.subTest(command=command):
                self.assertDenied(command, '따로')

    def test_allows_test_only(self):
        self.write('body.md', '본문')
        self.assertAllowed('test -s body.md && timeout 30 gh issue edit 1 --body-file body.md')
        self.assertAllowed('timeout 30 gh issue comment 1 --body-file body.md')


class CommandBoundaryTest(WritingCase):
    """명령마다 그 명령의 옵션만 본다. 쓰기 명령은 셸 문자열·heredoc 안에 두지 않는다."""

    def test_reads_options_of_each_command(self):
        self.assertAllowed('timeout 30 gh pr edit 1 --add-label x && timeout 30 gh pr comment 1 --body "고쳤다"')

    def test_denies_write_commands_inside_strings(self):
        for command in ['bash -c "timeout 30 gh pr comment 1 --body 고쳤다"',
                        "python3 - <<'EOF'\nprint('gh pr create 예시')\nEOF",
                        'echo $(timeout 30 gh issue comment 1 --body x)']:
            with self.subTest(command=command):
                self.assertDenied(command, '직접')

    def test_reads_field_body_file(self):
        body = self.write('body.md', '#12에서 다룬다')
        for option in ['--field body=@body.md', '--field=body=@body.md']:
            with self.subTest(option=option):
                self.assertDenied(f'timeout 30 gh api -X POST repos/o/r/issues/1/comments {option}', '띄어')

    def test_denies_relative_body_file_after_cd(self):
        self.write('body.md', '본문')
        self.assertDenied('cd sub && test -s body.md && timeout 30 gh pr comment 1 --body-file body.md', '절대 경로')
        path = os.path.join(self.dir, 'body.md')
        self.assertDenied(f'cd sub && timeout 30 gh pr comment 1 --body-file {path}', '따로')
        self.assertAllowed(f'timeout 30 gh pr comment 1 --body-file {path}')

    def test_denies_options_before_gh_subcommand(self):
        self.assertDenied('timeout 30 gh --repo o/r pr comment 1 --body "고쳤다"', '하위 명령')


if __name__ == '__main__':
    unittest.main()
