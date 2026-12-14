"""reply_in_korean.py(Stop 훅)가 첫 문장이 한국어가 아닌 응답을 막고, 나머지는 통과시키는지 확인한다.

실행: python3 -m unittest discover -s .claude/hooks -p 'test_*.py'
"""
import json
import os
import subprocess
import unittest

HOOK = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'reply_in_korean.py')


def decision(payload):
    result = subprocess.run(['python3', HOOK], input=payload, capture_output=True, text=True, timeout=30)
    if result.returncode != 0:
        raise AssertionError(result.stderr)
    return json.loads(result.stdout)['decision'] if result.stdout.strip() else None


def stop(message):
    return decision(json.dumps({'hook_event_name': 'Stop', 'stop_hook_active': False, 'last_assistant_message': message}))


class ReplyInKoreanTest(unittest.TestCase):
    def test_blocks_english_first_sentence(self):
        for message in [
            'PR #102 is merged and the build passed.',
            'Now the tests for the PR check.\n\n머지했습니다.',
            '```bash\nls\n```\nDone. Next I will run the build.',
            '| a | b |\n|---|---|\nThe table above shows results.',
            '`scripts/verify-pr.sh` passed on the current commit.',
            '````markdown\n```\n````\nDone.',
            '~~~\n```\n~~~\nDone.',
            'The build passed. 빌드가 통과했습니다.',
            '- Fixed the hook\n- 훅을 고쳤습니다',
        ]:
            with self.subTest(message=message):
                self.assertEqual(stop(message), 'block')

    def test_allows_korean_first_sentence(self):
        for message in [
            'PR #102 를 머지했습니다.',
            '`d2ca850`의 `build`가 통과했습니다. Next is optional.',
            '**남은 일**\n1. #98 측정',
            '```\nBUILD SUCCESSFUL\n```\n빌드가 통과했습니다.',
            '- `foo.py`\n두 파일을 고쳤습니다.',
            '[PR #102](https://github.com/o/r/pull/102)를 열었습니다.',
            'PR #102\n를 머지했습니다.',
            '````\n```\nEnglish inside\n```\n````\n안쪽 코드 블록까지 건너뛰었습니다.',
        ]:
            with self.subTest(message=message):
                self.assertIsNone(stop(message))

    def test_allows_when_it_cannot_judge(self):
        self.assertIsNone(stop(''))
        self.assertIsNone(stop('```\nonly code\n```'))
        self.assertIsNone(decision(json.dumps({'hook_event_name': 'Stop'})))
        self.assertIsNone(decision('not json'))


if __name__ == '__main__':
    unittest.main()
