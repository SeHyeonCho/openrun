"""perf/run.py의 판정과 서버 지표 기록을 확인한다. 앱·k6·MySQL·Prometheus 없이 돈다.

실행: python3 -m unittest discover -s perf -p 'test_*.py'
"""
import http.client
import json
import os
import re
import sys
import tempfile
import threading
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import run  # noqa: E402

PRESET = {'seats': 300, 'w': 60}
FULL_SETUP = {'dataset': {'showtimeId': 1}, 'rushStart': 1_000, 'rushEnd': 61_000}


def new_run(server_failures=()):
    return {'id': 'run-1', 'sessions': 6, 'k6_cpu_max_ratio': 0.1, 'invalid': [], 'server_failures': list(server_failures),
            'aggregated_at': '2026-12-03T00:00:00+00:00'}


def summary_with(setup):
    return {'metrics': {'session_steps{step:arrived}': {'values': {'count': 6}}}, 'setup_data': setup}


class JudgeSummaryTest(unittest.TestCase):
    """k6 요약으로 무효를 판정하고 세 불변식을 센다(부하 측정 명세 4절)."""

    def setUp(self):
        patches = [mock.patch.object(run, 'confirmed_duplicates', return_value=0),
                   mock.patch.object(run, 'invariant_counts', return_value=(0, 0, None)),
                   mock.patch.object(run, 'sold_out_seconds', return_value=41.0),
                   mock.patch.object(run, 'record_rush_window',
                                     side_effect=lambda r, *a: r.__setitem__('rush_start', 'recorded'))]
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)

    def judge(self, summary, server_failures=()):
        result = new_run(server_failures)
        run.judge_summary(result, summary, PRESET)
        return result, run.final_verdict(result)

    def test_ok_when_dataset_and_rush_exist(self):
        """측정 데이터와 러시 시각이 모두 있으면 세 불변식을 세고 ok다"""
        result, verdict = self.judge(summary_with(FULL_SETUP))
        self.assertEqual('ok', verdict)
        self.assertEqual(0, result['confirmed_duplicates'])
        self.assertEqual(0, result['hold_overlaps'])
        self.assertEqual(0, result['buyers_over_limit'])
        self.assertEqual('recorded', result['rush_start'])

    def test_invalid_without_showtime_even_with_rush(self):
        """공연 ID가 없으면 러시 시각이 있어도 불변식을 세지 못해 무효다"""
        result, verdict = self.judge(summary_with({'dataset': {}, 'rushStart': 1_000, 'rushEnd': 61_000}))
        self.assertEqual('invalid', verdict)
        self.assertNotIn('confirmed_duplicates', result)
        self.assertNotIn('hold_overlaps', result)
        self.assertEqual('recorded', result['rush_start'])

    def test_server_failure_wins_over_missing_showtime(self):
        """공연 ID가 없어도 서버 실패가 있으면 서버 실패로 판정한다"""
        _, verdict = self.judge(summary_with({'rushStart': 1_000, 'rushEnd': 61_000}), ['서버가 연결을 끊었다'])
        self.assertEqual('server_failure', verdict)

    def test_invalid_without_rush_times(self):
        """공연 ID는 있어도 러시 시각이 없으면 무효다"""
        result, verdict = self.judge(summary_with({'dataset': {'showtimeId': 1}}))
        self.assertEqual('invalid', verdict)
        self.assertEqual(0, result['confirmed_duplicates'])
        self.assertNotIn('rush_start', result)

    def test_invalid_when_setup_data_is_null(self):
        """측정 데이터 준비가 실패해 setup_data가 null이면 무효 사유가 둘 남는다"""
        result, verdict = self.judge(summary_with(None))
        self.assertEqual('invalid', verdict)
        self.assertEqual(2, len(result['invalid']))

    def test_invalid_without_summary(self):
        """k6 요약이 없으면 무효다"""
        _, verdict = self.judge(None)
        self.assertEqual('invalid', verdict)


class LoadTestTokenTest(unittest.TestCase):
    """측정 전용 API 접근 키는 측정마다 만들고, 앱에는 명령 인자가 아니라 환경변수로 넘긴다."""

    def test_generated_when_absent(self):
        """LOADTEST_TOKEN이 없으면 앱이 받아들이는 길이(32자 이상)의 키를 측정마다 새로 만든다"""
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop('LOADTEST_TOKEN', None)
            first, second = run.loadtest_token(), run.loadtest_token()
        self.assertGreaterEqual(len(first), 32)
        self.assertNotEqual(first, second)

    def test_given_token_is_used(self):
        """LOADTEST_TOKEN이 있으면 그 값을 쓴다(원격 서버를 잴 때)"""
        with mock.patch.dict(os.environ, {'LOADTEST_TOKEN': 'given-token'}):
            self.assertEqual('given-token', run.loadtest_token())

    def test_k6_environment_drops_http_debug(self):
        """셸에 K6_HTTP_DEBUG가 켜져 있어도 k6에는 넘기지 않아, 요청 헤더(접근 키)가 k6 로그에 찍히지 않는다"""
        with mock.patch.dict(os.environ, {'K6_HTTP_DEBUG': 'full', 'PATH': os.environ.get('PATH', '')}):
            env = run.k6_environment('secret-token-0123456789abcdef0123')
        self.assertNotIn('K6_HTTP_DEBUG', env)
        self.assertEqual('secret-token-0123456789abcdef0123', env['LOADTEST_TOKEN'])
        self.assertEqual('unix_milli', env['K6_CSV_TIME_FORMAT'])
        self.assertIn('PATH', env)

    def test_k6_ignores_user_config_file(self):
        """사용자 k6 설정 파일(httpDebug 등)을 읽지 않게, 측정 폴더의 빈 설정 파일을 --config로 넘긴다"""
        preset = {'rows': 1, 'columns': 4, 'seats': 4, 'w': 10}
        with tempfile.TemporaryDirectory() as run_dir:
            command = run.k6_command(run_dir, 'RESERVED', preset, 5, 6)
            config = command[command.index('--config') + 1]
            self.assertEqual(os.path.join(run_dir, 'k6-config.json'), config)
            with open(config) as f:
                self.assertEqual({}, json.load(f))
        self.assertFalse(any('http-debug' in part for part in command))
        self.assertEqual(run.SCRIPT, command[-1])

    def start(self, listeners):
        """8080에서 401을 받은 뒤 듣는 프로세스가 listeners인 경우로 앱을 띄운다."""
        app = mock.Mock(pid=4242)
        app.poll.return_value = None
        unauthorized = run.urllib.error.HTTPError('u', 401, 'Unauthorized', {}, None)
        with tempfile.TemporaryDirectory() as run_dir, \
                mock.patch.object(run.subprocess, 'Popen', return_value=app), \
                mock.patch.object(run.urllib.request, 'urlopen', side_effect=unauthorized), \
                mock.patch.object(run, 'listening_pids', return_value=listeners):
            return run.start_app({}, 'app.jar', run_dir, '127.0.0.1', 'secret-token-0123456789abcdef0123'), app

    def test_ready_only_when_listener_is_started_app(self):
        """8080을 듣는 프로세스가 띄운 앱 하나일 때만 준비된 것으로 본다"""
        started, app = self.start({4242})
        self.assertIs(app, started)

    def test_stops_before_sending_key_when_listener_differs(self):
        """다른 프로세스가 8080을 듣거나 확인할 수 없으면 키를 보내기 전에 앱을 끄고 멈춘다"""
        for listeners in [{9999}, {4242, 9999}, set()]:
            with self.assertRaises(SystemExit):
                self.start(listeners)

    def test_app_stopped_when_readiness_check_raises(self):
        """듣는 프로세스를 확인하다 예외가 나도(lsof 없음·시간 초과 등) 앱은 이미 정리 목록에 있어, 정리가 앱을 끈다"""
        for error in [FileNotFoundError('lsof'), run.subprocess.TimeoutExpired('lsof', run.LSOF_TIMEOUT_SECONDS)]:
            app = mock.Mock(pid=4242)
            app.poll.return_value = None
            children = {}
            unauthorized = run.urllib.error.HTTPError('u', 401, 'Unauthorized', {}, None)
            with tempfile.TemporaryDirectory() as run_dir, \
                    mock.patch.object(run.subprocess, 'Popen', return_value=app), \
                    mock.patch.object(run.urllib.request, 'urlopen', side_effect=unauthorized), \
                    mock.patch.object(run, 'listening_pids', side_effect=error):
                with self.assertRaises(type(error)):
                    run.start_app(children, 'app.jar', run_dir, '127.0.0.1', 'secret-token-0123456789abcdef0123')
            self.assertIs(app, children['app'])
            run.stop_children(children)
            app.send_signal.assert_called_once_with(run.signal.SIGTERM)

    def test_app_and_k6_use_one_loopback_address(self):
        """앱은 127.0.0.1에만 열고 k6와 준비 확인도 그 주소로 붙는다. 모든 주소에 열면 다른 프로세스가
        SO_REUSEADDR로 127.0.0.1:8080을 따로 잡아 키를 담은 연결을 받을 수 있다"""
        app = mock.Mock(pid=4242)
        app.poll.return_value = None
        unauthorized = run.urllib.error.HTTPError('u', 401, 'Unauthorized', {}, None)
        with tempfile.TemporaryDirectory() as run_dir, \
                mock.patch.object(run.subprocess, 'Popen', return_value=app) as popen, \
                mock.patch.object(run.urllib.request, 'urlopen', side_effect=unauthorized) as urlopen, \
                mock.patch.object(run, 'listening_pids', return_value={4242}):
            run.start_app({}, 'app.jar', run_dir, '127.0.0.1', 'secret-token-0123456789abcdef0123')
            k6 = run.k6_command(run_dir, 'RESERVED', {'rows': 1, 'columns': 4, 'seats': 4, 'w': 10}, 5, 6)
        self.assertIn('--server.address=127.0.0.1', popen.call_args.args[0])
        self.assertEqual('127.0.0.1', run.urllib.parse.urlparse(urlopen.call_args.args[0]).hostname)
        self.assertEqual('127.0.0.1', run.urllib.parse.urlparse(k6[k6.index('-e') + 1].split('=', 1)[1]).hostname)
        with open(run.SCRIPT) as f:
            self.assertIn("__ENV.BASE_URL || 'http://127.0.0.1:8080'", f.read())

    def test_app_gets_resource_wait_limits(self):
        """앱 실행 명령에 커넥션 대기 상한과 세션 잠금 대기 상한을 넘겨, 측정 조건을 측정 도구가 정한다"""
        app = mock.Mock(pid=4242)
        app.poll.return_value = None
        unauthorized = run.urllib.error.HTTPError('u', 401, 'Unauthorized', {}, None)
        with tempfile.TemporaryDirectory() as run_dir, \
                mock.patch.object(run.subprocess, 'Popen', return_value=app) as popen, \
                mock.patch.object(run.urllib.request, 'urlopen', side_effect=unauthorized), \
                mock.patch.object(run, 'listening_pids', return_value={4242}):
            run.start_app({}, 'app.jar', run_dir, '127.0.0.1', 'secret-token-0123456789abcdef0123')
        command = popen.call_args.args[0]
        self.assertIn(f'--spring.datasource.hikari.connection-timeout={run.CONNECTION_TIMEOUT_MS}', command)
        self.assertIn('--spring.datasource.hikari.connection-init-sql='
                      f'SET SESSION innodb_lock_wait_timeout = {run.LOCK_WAIT_SECONDS}', command)

    def test_app_gets_chosen_seat_lock(self):
        """앱 실행 명령에 고른 좌석 잠금 방식을 그 좌석 종류의 설정으로 넘기고, 고르지 않으면 지정석의 지금 방식을 넘긴다"""
        app = mock.Mock(pid=4242)
        app.poll.return_value = None
        unauthorized = run.urllib.error.HTTPError('u', 401, 'Unauthorized', {}, None)
        for extra, expected in [({}, 'openrun.seat-lock.reserved=for-update'),
                                ({'seat_type': 'RESERVED', 'seat_lock': 'optimistic'}, 'openrun.seat-lock.reserved=optimistic'),
                                ({'seat_type': 'GENERAL', 'seat_lock': 'conditional-update'},
                                 'openrun.seat-lock.general=conditional-update')]:
            with tempfile.TemporaryDirectory() as run_dir, \
                    mock.patch.object(run.subprocess, 'Popen', return_value=app) as popen, \
                    mock.patch.object(run.urllib.request, 'urlopen', side_effect=unauthorized), \
                    mock.patch.object(run, 'listening_pids', return_value={4242}):
                run.start_app({}, 'app.jar', run_dir, '127.0.0.1', 'secret-token-0123456789abcdef0123', **extra)
            self.assertIn(f'--{expected}', popen.call_args.args[0])

    def test_app_gets_token_only_through_environment(self):
        """앱 실행 명령 인자에는 키가 없고 환경변수에만 있다"""
        app = mock.Mock(pid=4242)
        app.poll.return_value = None
        unauthorized = run.urllib.error.HTTPError('u', 401, 'Unauthorized', {}, None)
        with tempfile.TemporaryDirectory() as run_dir, \
                mock.patch.object(run.subprocess, 'Popen', return_value=app) as popen, \
                mock.patch.object(run.urllib.request, 'urlopen', side_effect=unauthorized), \
                mock.patch.object(run, 'listening_pids', return_value={4242}):
            run.start_app({}, 'app.jar', run_dir, '127.0.0.1', 'secret-token-0123456789abcdef0123')
        command, kwargs = popen.call_args.args[0], popen.call_args.kwargs
        self.assertEqual('secret-token-0123456789abcdef0123', kwargs['env']['LOADTEST_TOKEN'])
        self.assertFalse(any('secret-token' in part for part in command))


class BuildJarTest(unittest.TestCase):
    """측정할 jar를 하나로 정할 수 없으면 고르지 않고 측정 전에 멈춘다."""

    def jars(self, names):
        with mock.patch.object(run.subprocess, 'run'), \
                mock.patch.object(run.glob, 'glob', return_value=[os.path.join('build', 'libs', n) for n in names]):
            return run.build_jar()

    def test_single_jar_is_used(self):
        """실행 jar가 하나면 그것을 쓰고 -plain jar는 보지 않는다"""
        self.assertTrue(self.jars(['reservation-0.0.1-SNAPSHOT.jar', 'reservation-0.0.1-SNAPSHOT-plain.jar'])
                        .endswith('reservation-0.0.1-SNAPSHOT.jar'))

    def test_stops_when_ambiguous_or_missing(self):
        """실행 jar가 여럿이거나 없으면 어느 것을 쟀는지 정할 수 없어 멈춘다"""
        for names in [['reservation-0.0.1-SNAPSHOT.jar', 'reservation-0.0.2-SNAPSHOT.jar'], []]:
            with self.assertRaises(SystemExit):
                self.jars(names)


class StopK6WithAppTest(unittest.TestCase):
    """측정 중 앱이 끝난 것을 확인하거나 측정이 중단되면 k6를 멈춰, 그 뒤로 다른 프로세스가 포트를 잡아도 키를 더 보내지 않는다."""

    def test_watcher_kills_k6_when_app_dies(self):
        """앱 감시가 앱 종료를 보면 기록하고 k6를 한 번 멈춘다"""
        k6, app = mock.Mock(), mock.Mock()
        app.poll.return_value = 1
        watcher = run.AppWatcher(k6, app)
        watcher.check()
        watcher.check()
        self.assertTrue(watcher.app_died)
        k6.kill.assert_called_once()

    def test_watcher_leaves_k6_while_app_runs(self):
        """앱이 살아 있고 8080을 듣고 있으면 k6를 건드리지 않는다"""
        k6, app = mock.Mock(), mock.Mock()
        app.poll.return_value = None
        watcher = run.AppWatcher(k6, app)
        with mock.patch.object(run, 'app_listening', return_value=True):
            watcher.check()
        self.assertFalse(watcher.app_died)
        self.assertFalse(watcher.listener_lost)
        k6.kill.assert_not_called()

    def test_watcher_kills_k6_when_app_stops_listening(self):
        """앱이 살아 있어도 8080을 더 듣지 않으면(그레이스풀 종료 중 등) k6를 한 번 멈춘다"""
        k6, app = mock.Mock(), mock.Mock()
        app.poll.return_value = None
        watcher = run.AppWatcher(k6, app)
        with mock.patch.object(run, 'app_listening', return_value=False):
            watcher.check()
            watcher.check()
        self.assertTrue(watcher.listener_lost)
        k6.kill.assert_called_once()

    def lsof(self, returncode, stdout='', stderr=''):
        return mock.Mock(returncode=returncode, stdout=stdout, stderr=stderr)

    def test_app_listening_three_outcomes(self):
        """lsof 결과를 듣고 있음(PID 있음), 듣지 않음(종료 코드 1·빈 출력), 알 수 없음(그 밖)으로 나눈다"""
        app = mock.Mock(pid=4242)
        with mock.patch.object(run.subprocess, 'run', return_value=self.lsof(0, '4242\n')):
            self.assertTrue(run.app_listening(app))
        with mock.patch.object(run.subprocess, 'run', return_value=self.lsof(1)):
            self.assertFalse(run.app_listening(app))
        for result in [self.lsof(1, '', 'lsof: status error'), self.lsof(2), self.lsof(0, '')]:
            with mock.patch.object(run.subprocess, 'run', return_value=result):
                with self.assertRaises(RuntimeError):
                    run.app_listening(app)

    def test_app_listening_is_bounded(self):
        """lsof에 시간 제한을 두고, 넘기면 예외로 올려 감시를 잃은 것으로 본다"""
        app = mock.Mock(pid=4242)
        timeout = run.subprocess.TimeoutExpired('lsof', run.LSOF_TIMEOUT_SECONDS)
        with mock.patch.object(run.subprocess, 'run', side_effect=timeout) as called:
            with self.assertRaises(run.subprocess.TimeoutExpired):
                run.app_listening(app)
        self.assertEqual(run.LSOF_TIMEOUT_SECONDS, called.call_args.kwargs['timeout'])

    def test_listening_pids_is_bounded(self):
        """준비 확인과 k6 직전 확인이 쓰는 듣는 프로세스 조회에도 같은 시간 제한을 두고, 넘기면 예외로 올린다"""
        timeout = run.subprocess.TimeoutExpired('lsof', run.LSOF_TIMEOUT_SECONDS)
        with mock.patch.object(run.subprocess, 'run', side_effect=timeout) as called:
            with self.assertRaises(run.subprocess.TimeoutExpired):
                run.listening_pids(8080)
        self.assertEqual(run.LSOF_TIMEOUT_SECONDS, called.call_args.kwargs['timeout'])

    def test_watcher_stop_does_not_wait_forever(self):
        """감시가 걸려 있어도 stop()은 시간 제한 뒤 돌아와 앱 정리로 넘어간다"""
        watcher = run.AppWatcher(mock.Mock(), mock.Mock())
        watcher._thread = mock.Mock()
        watcher.stop()
        self.assertIsNotNone(watcher._thread.join.call_args.kwargs.get('timeout'))

    def test_stuck_watcher_leaves_reason(self):
        """멈추라고 한 뒤에도 감시가 걸려 있으면 앱이 살아 있었는지 알 수 없어 이유를 남기고, 제때 끝났으면 남기지 않는다"""
        for stuck in [True, False]:
            with self.subTest(stuck=stuck):
                watcher = run.AppWatcher(mock.Mock(), mock.Mock())
                watcher._thread = mock.Mock()
                watcher._thread.is_alive.return_value = stuck
                watcher.stop()
                self.assertEqual(stuck, watcher.error is not None)

    def test_watcher_checks_right_away(self):
        """감시는 1초를 기다리기 전에 바로 한 번 확인해, k6를 띄운 직후의 틈을 줄인다"""
        k6, app = mock.Mock(), mock.Mock()
        app.poll.return_value = 1
        watcher = run.AppWatcher(k6, app)
        with mock.patch.object(watcher._stop, 'wait', return_value=True):
            watcher._run()
        k6.kill.assert_called_once()

    def test_watcher_kills_k6_when_supervision_is_lost(self):
        """앱 감시가 예외로 끝나면 앱 생존을 더 볼 수 없으므로 k6를 멈추고 이유를 남긴다"""
        k6, app = mock.Mock(), mock.Mock()
        app.poll.side_effect = OSError('poll failed')
        watcher = run.AppWatcher(k6, app)
        with mock.patch.object(watcher._stop, 'wait', return_value=True):
            watcher._run()
        k6.kill.assert_called_once()
        self.assertIn('poll failed', watcher.error)

    def test_monitor_does_not_watch_app(self):
        """지표 수집(Monitor)이 예외로 끝나도 앱 감시는 따로 돌도록, Monitor는 앱을 받지 않는다"""
        monitor = run.Monitor(mock.Mock(), 3072)
        self.assertFalse(hasattr(monitor, 'check_app'))

    def test_termination_signals_run_cleanup(self):
        """SIGTERM·SIGHUP을 받으면 예외로 바꿔 finally의 k6·앱 정리가 돌게 한다"""
        installed = {}
        with mock.patch.object(run.signal, 'getsignal', return_value=run.signal.SIG_DFL), \
                mock.patch.object(run.signal, 'signal', side_effect=lambda sig, handler: installed.__setitem__(sig, handler)):
            run.install_signal_handlers()
        self.assertEqual({run.signal.SIGTERM, run.signal.SIGHUP}, set(installed))
        with self.assertRaises(SystemExit):
            installed[run.signal.SIGTERM](run.signal.SIGTERM, None)

    def test_signal_during_cleanup_is_deferred(self):
        """정리 중에 종료 신호(Ctrl+C 포함)가 와도 정리를 끝까지 하고, 정리가 끝난 뒤 받아 둔 신호로 멈춘다"""
        for signum in [run.signal.SIGTERM, run.signal.SIGHUP, run.signal.SIGINT]:
            installed = {}
            with mock.patch.object(run.signal, 'getsignal', return_value=run.signal.SIG_DFL), \
                    mock.patch.object(run.signal, 'signal',
                                      side_effect=lambda sig, h: installed.__setitem__(sig, h) or None):
                cleaned = []
                with self.assertRaises(SystemExit):
                    with run.signals_deferred():
                        installed[signum](signum, None)
                        cleaned.append('app')
            self.assertEqual(['app'], cleaned)

    def test_ignored_signals_stay_ignored(self):
        """실행할 때 무시하도록 둔 신호(nohup의 SIGHUP, 백그라운드 실행의 SIGINT)는 측정 도구도 그대로 무시한다"""
        ignored = {run.signal.SIGHUP, run.signal.SIGINT}

        def current(sig):
            return run.signal.SIG_IGN if sig in ignored else run.signal.SIG_DFL

        for enter in [run.install_signal_handlers, lambda: run.signals_deferred().__enter__()]:
            installed = {}
            with mock.patch.object(run.signal, 'getsignal', side_effect=current), \
                    mock.patch.object(run.signal, 'signal',
                                      side_effect=lambda sig, h: installed.__setitem__(sig, h) or None):
                enter()
            self.assertEqual({run.signal.SIGTERM}, set(installed))

    def test_cleanup_without_signal_returns_normally(self):
        """정리 중에 신호가 없으면 그대로 끝난다"""
        with mock.patch.object(run.signal, 'signal', return_value=None):
            with run.signals_deferred():
                pass

    def test_child_is_owned_even_if_signal_arrives_while_spawning(self):
        """자식을 띄우는 중이나 정리 목록에 담기 전에 종료 신호가 와도, 담은 뒤에 멈춰 정리가 그 자식을 안다"""
        child = mock.Mock()
        installed = {}

        def popen(*args, **kwargs):
            installed[run.signal.SIGTERM](run.signal.SIGTERM, None)
            return child

        children = {}
        with mock.patch.object(run.signal, 'getsignal', return_value=run.signal.SIG_DFL), \
                mock.patch.object(run.signal, 'signal', side_effect=lambda sig, h: installed.__setitem__(sig, h) or None), \
                mock.patch.object(run.subprocess, 'Popen', side_effect=popen):
            with self.assertRaises(SystemExit):
                run.spawn(children, 'k6', ['k6', 'run'])
        self.assertIs(child, children['k6'])

    def test_stop_children_stops_k6_then_app(self):
        """정리는 목록에 있는 k6를 먼저 끄고 앱에 종료 신호를 보낸다. 목록이 비어 있으면 아무것도 하지 않는다"""
        order = []
        k6, app = mock.Mock(), mock.Mock()
        k6.poll.return_value = None
        app.poll.return_value = None
        k6.kill.side_effect = lambda: order.append('k6')
        app.send_signal.side_effect = lambda sig: order.append('app')
        self.assertIsNotNone(run.stop_children({'app': app, 'k6': k6}))
        self.assertEqual(['k6', 'app'], order)
        self.assertIsNone(run.stop_children({}))

    def test_stop_k6_on_abort(self):
        """측정이 어떤 이유로 끝나든 k6가 돌고 있으면 끄고 기다리고, 이미 끝났으면 그대로 둔다"""
        running, finished = mock.Mock(), mock.Mock()
        running.poll.return_value = None
        finished.poll.return_value = 0
        run.stop_k6(running)
        run.stop_k6(finished)
        run.stop_k6(None)
        running.kill.assert_called_once()
        running.wait.assert_called_once()
        finished.kill.assert_not_called()


AGGREGATED = run.parse_time('2026-12-07 10:10:00')


def order_seat(order_id, buyer_id, status, held_at, seat_id, updated='2026-12-07 10:09:00', held='2026-12-07 10:02:00'):
    return [str(order_id), str(buyer_id), status, f'2026-12-07 {held_at}', updated, held, str(seat_id)]


class InvariantCountTest(unittest.TestCase):
    """보유 구간(부하 측정 명세 5.1절)으로 선점 중첩과 1인 한도 초과를 센다."""

    def count(self, rows, limit=4):
        return run.count_invariant_violations(rows, AGGREGATED, limit)

    def test_overlapping_holds_on_same_seat(self):
        """기한 안 선점과 확정이 같은 좌석을 함께 잡고 있으면 선점 중첩 한 건이다"""
        rows = [order_seat(1, 10, 'HELD', '10:00:00', 7, held='2026-12-07 10:05:00'),
                order_seat(2, 11, 'CONFIRMED', '10:01:00', 7)]
        self.assertEqual((1, 0), self.count(rows))

    def test_overlap_counts_pairs(self):
        """한 좌석을 세 주문이 함께 잡으면 겹친 쌍 세 건이다"""
        rows = [order_seat(n, 10 + n, 'CONFIRMED', f'10:0{n}:00', 7) for n in range(1, 4)]
        self.assertEqual((3, 0), self.count(rows))

    def test_buyer_over_limit(self):
        """한 구매자가 같은 시각에 다섯 좌석(한도 4)을 가지면 그 구매자 한 명이 한도 초과다"""
        rows = ([order_seat(1, 10, 'CONFIRMED', '10:00:00', seat) for seat in [1, 2, 3]]
                + [order_seat(2, 10, 'HELD', '10:01:00', seat, held='2026-12-07 10:03:00') for seat in [4, 5]])
        self.assertEqual((0, 1), self.count(rows))

    def test_buyer_at_limit_is_fine(self):
        """같은 시각에 가진 좌석이 한도와 같으면 초과가 아니다"""
        rows = [order_seat(1, 10, 'CONFIRMED', '10:00:00', seat) for seat in [1, 2, 3, 4]]
        self.assertEqual((0, 0), self.count(rows))

    def test_expired_hold_ends_at_held_until(self):
        """만료된 선점은 updated_at이 늦어도 기한에서 끝나, 기한 뒤 같은 좌석의 선점과 겹치지 않는다"""
        rows = [order_seat(1, 10, 'EXPIRED', '10:00:00', 7, updated='2026-12-07 10:04:00', held='2026-12-07 10:02:00'),
                order_seat(2, 11, 'CONFIRMED', '10:02:30', 7)]
        self.assertEqual((0, 0), self.count(rows))

    def test_cancelled_hold_ends_at_updated_at(self):
        """취소한 선점은 updated_at에서 끝나, 그 뒤 같은 좌석과 같은 구매자의 선점이 겹치지 않는다"""
        rows = ([order_seat(1, 10, 'CANCELLED', '10:00:00', seat, updated='2026-12-07 10:00:30',
                            held='2026-12-07 10:02:00') for seat in [1, 2, 3, 4]]
                + [order_seat(2, 10, 'CONFIRMED', '10:01:00', seat) for seat in [1, 2, 3, 4]])
        self.assertEqual((0, 0), self.count(rows))

    def test_touching_spans_do_not_overlap(self):
        """한 구간이 끝나는 시각에 다른 구간이 시작하면 좌석도 구매자 한도도 겹치지 않는다"""
        rows = ([order_seat(1, 10, 'EXPIRED', '10:00:00', seat, held='2026-12-07 10:02:00') for seat in [1, 2, 3]]
                + [order_seat(2, 10, 'CONFIRMED', '10:02:00', seat) for seat in [3, 4, 5]])
        self.assertEqual((0, 0), self.count(rows))

    def test_hold_still_valid_runs_to_aggregation(self):
        """기한이 집계 시각 뒤인 선점은 집계 시각까지 잡고 있는 것으로 센다"""
        rows = [order_seat(1, 10, 'HELD', '10:09:00', 7, held='2026-12-07 10:11:00'),
                order_seat(2, 11, 'HELD', '10:09:30', 7, held='2026-12-07 10:11:30')]
        self.assertEqual((1, 0), self.count(rows))

    def test_spans_start_when_seat_is_held(self):
        """보유 구간은 주문을 저장한 시각이 아니라 좌석을 잡은 시각에 시작한다. 주문을 먼저 저장하고 좌석을 기다리는 방식에서, 앞 주문의
        취소를 기다렸다가 잡은 좌석을 겹친 것으로 세지 않는다"""
        queries = []

        def mysql(query):
            queries.append(query)
            return [['4']] if 'max_seats_per_user' in query else []

        with tempfile.TemporaryDirectory() as run_dir, mock.patch.object(run, 'mysql', side_effect=mysql):
            run.invariant_counts(1, '2026-12-07T10:10:00+00:00', run_dir)
            run.sold_out_seconds(1, 3, 0, '2026-12-07T10:10:00+00:00')
        spans = [query for query in queries if 'order_seat' in query]
        self.assertEqual(2, len(spans))
        for query in spans:
            self.assertIn('os.created_at', query)
            self.assertNotIn('o.created_at', query)

    def test_no_orders(self):
        """주문이 없으면 0건이다"""
        self.assertEqual((0, 0), self.count([]))

    def test_rows_saved_for_recount(self):
        """측정마다 데이터를 지우므로 센 주문·좌석 행을 측정 폴더에 남긴다"""
        rows = [order_seat(1, 10, 'CONFIRMED', '10:00:00', 7)]
        with tempfile.TemporaryDirectory() as run_dir, \
                mock.patch.object(run, 'mysql', side_effect=[rows, [['4']]]):
            self.assertEqual((0, 0, None), run.invariant_counts(1, '2026-12-07T10:10:00+00:00', run_dir))
            with open(os.path.join(run_dir, 'order_seats.tsv')) as f:
                lines = f.read().splitlines()
        self.assertEqual('\t'.join(run.ORDER_SEAT_COLUMNS), lines[0])
        self.assertEqual('\t'.join(rows[0]), lines[1])


def environment_values(**values):
    """결과 요약에 넘기는 환경 값. 넘기지 않은 장비 값은 읽지 못한 것(None)이다."""
    env = {key: None for key in ['cpu', 'cores', 'threads', 'performance_cores', 'efficiency_cores', 'max_heap_mb', 'memory_gb',
                                 'docker_cpus', 'docker_memory_gb', 'java', 'k6']}
    env.update(wsl=False, jvm_options=[], pool_size=10, tomcat_threads=200, os='Linux', mysql='8.4',
               innodb_lock_wait_timeout='50', innodb_buffer_pool_mb=128, connection_timeout_ms=2000, lock_wait_seconds=2)
    env.update(values)
    return env


class InvariantVerdictTest(unittest.TestCase):
    """결과 요약의 불변식 3번 판정(부하 측정 명세 5.2절)."""

    def runs(self, *counts, verdicts=None):
        verdicts = verdicts or ['ok'] * len(counts)
        return [dict(zip(run.INVARIANTS, c), n=n, verdict=v) for n, (c, v) in enumerate(zip(counts, verdicts), 1)]

    def test_kept_when_all_zero(self):
        """무효가 아닌 반복이 모두 0건이면 지킨 것이다"""
        self.assertTrue(run.invariant_verdict(self.runs((0, 0, 0), (0, 0, 0), (0, 0, 0))).startswith('지킴'))

    def test_broken_by_any_invariant(self):
        """한 반복에서 하나라도 한 건이 있으면 어긴 것이다"""
        runs = self.runs((0, 0, 0), (0, 1, 0), (0, 0, 2))
        verdict = run.invariant_verdict(runs)
        self.assertTrue(verdict.startswith('어김'), verdict)
        self.assertIn('위반 반복: 2, 3', verdict)

    def test_server_failure_ends_judgement_first(self):
        """서버 실패가 한 번이라도 있으면 3번 판정은 거기서 끝나 불변식을 판정하지 않는다(명세 5.2절).
        그래도 위반한 반복은 그 전략을 비교에서 빼므로 함께 적는다"""
        zero = run.invariant_verdict(self.runs((0, 0, 0), (0, 0, 0), (0, 0, 0), verdicts=['ok', 'server_failure', 'ok']))
        self.assertTrue(zero.startswith('판정 안 함'))
        self.assertIn('서버 실패', zero)
        self.assertNotIn('지킴', zero)
        self.assertNotIn('위반', zero)
        broken = run.invariant_verdict(self.runs((0, 0, 0), (0, 1, 0), (0, 0, 0), verdicts=['ok', 'server_failure', 'ok']))
        self.assertTrue(broken.startswith('판정 안 함'))
        self.assertIn('위반 반복: 2', broken)

    def test_invalid_runs_are_not_judged(self):
        """무효인 반복의 건수는 판정에 넣지 않고, 무효가 아닌 3번으로 판정한다"""
        runs = self.runs((0, 0, 0), (1, 0, 0), (0, 0, 0), (0, 0, 0), verdicts=['ok', 'invalid', 'ok', 'ok'])
        self.assertTrue(run.invariant_verdict(runs).startswith('지킴'))

    def test_fewer_than_three_runs_are_not_kept(self):
        """무효가 아닌 반복이 3번이 안 되면 모두 0건이어도 지켰다고 하지 않는다"""
        for runs in [self.runs((0, 0, 0)), self.runs((0, 0, 0), (1, 0, 0), (0, 0, 0), verdicts=['ok', 'invalid', 'ok'])]:
            verdict = run.invariant_verdict(runs)
            self.assertTrue(verdict.startswith('판정 안 함'), verdict)
            self.assertIn('3번', verdict)
        broken = run.invariant_verdict(self.runs((0, 2, 0)))
        self.assertIn('위반 반복: 1', broken)

    def test_violation_in_invalid_run_is_reported(self):
        """무효인 반복은 3번 판정에서 빼지만, 그 반복에서 센 위반은 전략을 비교에서 빼는 근거라 함께 적는다"""
        runs = self.runs((0, 0, 0), (0, 0, 0), (0, 0, 0), (1, 0, 0), verdicts=['ok', 'ok', 'ok', 'invalid'])
        verdict = run.invariant_verdict(runs)
        self.assertTrue(verdict.startswith('지킴'), verdict)
        self.assertIn('위반 반복: 4(무효)', verdict)

    def test_uncounted_run_is_not_kept(self):
        """세지 못한 반복이 있으면 지켰다고 하지 않는다"""
        runs = self.runs((0, 0, 0), (0, None, 0), (0, 0, 0))
        self.assertIn('세지 못한 반복', run.invariant_verdict(runs))

    def test_invariant_rows_kept_when_all_runs_invalid(self):
        """반복이 모두 무효여도 반복마다 센 불변식 건수와 판정하지 않은 이유는 남긴다"""
        args = mock.Mock(seat_type='RESERVED')
        preset = {'seats': 300, 'r': 1, 'b': 1.2, 'w': 60}
        env = environment_values()
        runs = [{'n': n, 'verdict': 'invalid', 'buyers': 300, 'sessions': 360, 'commit': 'abcdef1234', 'started_at': 's',
                 'aggregated_at': 'e', 'server_failures': [], 'invalid': ['선점 중첩·1인 한도를 세지 못했다(OSError)'],
                 'id': f'r{n}', 'metrics': None, 'confirmed_duplicates': 1 if n == 2 else 0, 'hold_overlaps': None,
                 'buyers_over_limit': None} for n in (1, 2, 3)]
        text = run.render_markdown(args, preset, 'baseline', runs, env)
        self.assertIn('무효가 아닌 반복이 없어 지표를 내지 않는다', text)
        self.assertIn('| 확정 중복 | 0, 1, 0 (반복마다) |', text)
        self.assertIn('위반 반복: 2(무효)', text)


class InvariantCountFailureTest(unittest.TestCase):
    """새로 센 불변식을 세거나 행을 남기다 실패해도 측정 전체는 멈추지 않고, 그 반복을 무효로 남긴다."""

    def setUp(self):
        for patch in [mock.patch.object(run, 'confirmed_duplicates', return_value=0),
                      mock.patch.object(run, 'sold_out_seconds', return_value=41.0),
                      mock.patch.object(run, 'record_rush_window')]:
            patch.start()
            self.addCleanup(patch.stop)

    def judge(self, mysql):
        result = new_run()
        with tempfile.TemporaryDirectory() as out, mock.patch.object(run, 'OUT_DIR', out), \
                mock.patch.object(run, 'mysql', side_effect=mysql):
            run.judge_summary(result, summary_with(FULL_SETUP), PRESET)
        return result

    def test_query_failure_leaves_run_invalid(self):
        """불변식 쿼리가 실패하면 두 불변식은 세지 못함으로 두고 무효로 남기며, 확정 중복은 그대로 둔다"""
        result = self.judge(run.subprocess.CalledProcessError(1, 'docker'))
        self.assertIsNone(result['hold_overlaps'])
        self.assertIsNone(result['buyers_over_limit'])
        self.assertEqual(0, result['confirmed_duplicates'])
        self.assertTrue(any('세지 못했다' in reason for reason in result['invalid']))

    def test_save_failure_leaves_run_invalid(self):
        """센 행을 파일로 남기지 못해도(측정 폴더 없음) 예외로 멈추지 않고, 이미 센 건수는 남긴 채 무효로 남긴다"""
        rows = [['1', '7', 'CONFIRMED', '2026-12-03 00:00:00', '2026-12-03 00:00:00', '2026-12-03 00:02:00', '3']]
        result = new_run()
        result['id'] = 'missing/run'
        with tempfile.TemporaryDirectory() as out, mock.patch.object(run, 'OUT_DIR', out), \
                mock.patch.object(run, 'mysql', side_effect=[rows, [['4']]]):
            run.judge_summary(result, summary_with(FULL_SETUP), PRESET)
        self.assertEqual(0, result['hold_overlaps'])
        self.assertEqual(0, result['buyers_over_limit'])
        self.assertTrue(any('남기지 못했다' in reason for reason in result['invalid']))


class PartialRowsFileTest(unittest.TestCase):
    """센 행을 남기다 실패하면 반쯤 쓴 파일을 남기지 않는다(다시 셀 때 완전한 기록으로 오해하지 않게)."""

    def test_partial_file_removed_on_write_failure(self):
        """행을 쓰다 실패하면 파일을 지우고, 먼저 센 건수와 저장 실패를 함께 돌려준다"""
        good = ['1', '7', 'CONFIRMED', '2026-12-03 00:00:00', '2026-12-03 00:00:00', '2026-12-03 00:02:00', '3']
        broken = ['2', None, 'CONFIRMED', '2026-12-03 00:00:00', '2026-12-03 00:00:00', '2026-12-03 00:02:00', '4']
        with tempfile.TemporaryDirectory() as run_dir, \
                mock.patch.object(run, 'mysql', side_effect=[[good, broken], [['4']]]):
            overlaps, over_limit, save_error = run.invariant_counts(1, '2026-12-03T00:10:00+00:00', run_dir)
            self.assertFalse(os.path.exists(os.path.join(run_dir, 'order_seats.tsv')))
        self.assertEqual((0, 0), (overlaps, over_limit))
        self.assertIsInstance(save_error, TypeError)


class DurationLinesTest(unittest.TestCase):
    """응답 시간 표의 건수와 제한 시간에 걸린 백분위."""

    def stats(self, count, med=40.0, p95=80.0, p99=90.0):
        return {'count': count, 'med': med, 'p(95)': p95, 'p(99)': p99, 'max': p99}

    def test_count_includes_runs_without_requests(self):
        """요청이 없던 반복은 건수 0으로 넣고, 백분위에서만 뺀다"""
        valid = [{'metrics': {'durations_ms': {'poll': self.stats(242)}}}, {'metrics': {'durations_ms': {}}},
                 {'metrics': {'durations_ms': {'poll': self.stats(82)}}}]
        lines, _ = run.duration_lines(valid)
        poll = [line for line in lines if line.startswith('| poll |')][0]
        self.assertTrue(poll.startswith('| poll | 82 (0~242) | 40.0 (40.0~40.0) |'), poll)

    def test_tables_state_their_counting_range(self):
        """응답 시간 표는 측정 전체, 보낸 요청 표는 러시·소진 뒤를 센다고 표 머리와 설명에 밝힌다"""
        lines, _ = run.duration_lines([{'metrics': {'durations_ms': {'hold': self.stats(1)}}}])
        self.assertEqual('| 요청 종류 | 건수(측정 전체) | p50(ms) | p95(ms) | p99(ms) |', lines[0])
        failures = run.failure_lines([{'requests_by_kind': {'hold': {'sent': 1, '5xx': 0, 'no_response': 0}}}])
        self.assertIn('| 요청 종류 | 보낸 요청(러시·소진 뒤) | 5xx | 5xx 비율 | 응답 없음 | 응답 없음 비율 |', failures)
        self.assertIn(run.SENT_RANGE_NOTE, '\n'.join(failures))

    def test_warmup_only_kinds_left_out(self):
        """응답 시간 표는 명세 5.1절의 요청 종류만 적고, 준비 구간의 측정용 로그인과 준비 조회는 넣지 않는다"""
        valid = [{'metrics': {'durations_ms': {'login': self.stats(720), 'warmup': self.stats(61),
                                               'hold': self.stats(5)}}}]
        lines, _ = run.duration_lines(valid)
        self.assertFalse(any(line.startswith('| login |') or line.startswith('| warmup |') for line in lines))
        self.assertTrue(any(line.startswith('| hold |') for line in lines))

    def test_hold_split_by_phase_and_result(self):
        """선점은 전체 다음에 보낸 구간과 결과로 나눠 적고, 나눈 지표가 없던 예전 요약에는 그 줄을 내지 않는다"""
        def rows(extra):
            summary = k6_summary(hold_5xx=0, hold_no_response=0)
            summary['metrics']['http_req_duration{kind:confirm}'] = {'values': self.stats(30)}
            summary['metrics'].update(extra)
            lines, _ = run.duration_lines([{'metrics': run.metrics_of(summary, 60)}])
            return [line.split(' | ')[:2] + [line.split(' | ')[3]] for line in lines[2:]]

        self.assertEqual([['| hold', '100 (100~100)', '82.0 (82.0~82.0)'],
                          ['| hold(러시, 성공)', '60 (60~60)', '15.0 (15.0~15.0)'],
                          ['| hold(러시, 거절)', '10 (10~10)', '11.0 (11.0~11.0)'],
                          ['| hold(소진 뒤, 거절)', '30 (30~30)', '59.0 (59.0~59.0)'],
                          ['| confirm', '30 (30~30)', '80.0 (80.0~80.0)']],
                         rows({'http_req_duration{kind:hold,phase:after,status:409}': {'values': self.stats(30, p95=59.0)},
                               'http_req_duration{kind:hold,phase:rush,status:409}': {'values': self.stats(10, p95=11.0)},
                               'http_req_duration{kind:hold,phase:rush,status:201}': {'values': self.stats(60, p95=15.0)}}))
        self.assertEqual(['| hold', '| confirm'], [name for name, *_ in rows({})])

    def test_timeout_share_fills_percentile(self):
        """제한 시간에 걸린 요청 비율이 백분위 꼬리를 채우면, 기록된 값이 10초보다 짧아도 "10초 이상"으로 적는다"""
        valid = [{'metrics': {'durations_ms': {'hold': self.stats(100, p95=9995.7, p99=9999.0)}},
                  'timeouts_by_kind': {'hold': [10, 100]}}]
        lines, clipped = run.duration_lines(valid)
        hold = [line for line in lines if line.startswith('| hold |')][0]
        self.assertEqual('| hold | 100 (100~100) | 40.0 (40.0~40.0) | 10초 이상 (10초 이상~10초 이상) | '
                         '10초 이상 (10초 이상~10초 이상) |', hold)
        self.assertTrue(clipped)

    def test_small_timeout_share_keeps_lower_percentiles(self):
        """제한 시간에 걸린 요청이 2%면 p99만 "10초 이상"이고 p95는 숫자로 둔다"""
        valid = [{'metrics': {'durations_ms': {'hold': self.stats(100, p95=120.0, p99=9990.0)}},
                  'timeouts_by_kind': {'hold': [2, 100]}}]
        lines, _ = run.duration_lines(valid)
        hold = [line for line in lines if line.startswith('| hold |')][0]
        self.assertIn('| 120.0 (120.0~120.0) | 10초 이상 (10초 이상~10초 이상) |', hold)

    def test_raw_counts_timeouts_per_kind(self):
        """k6 원시 기록에서 요청 종류마다 제한 시간에 걸린 요청과 전체 요청을 센다"""
        rows = [('hold', '200', ''), ('hold', '0', 'request timeout'), ('hold', '0', 'connection reset by peer'),
                ('poll', '200', ''), ('setup', '0', 'request timeout')]
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, 'raw.csv.gz')
            with run.gzip.open(path, 'wt', newline='') as f:
                writer = run.csv.writer(f)
                writer.writerow(['metric_name', 'timestamp', 'metric_value', 'status', 'error', 'extra_tags'])
                for i, (kind, status, error) in enumerate(rows):
                    writer.writerow(['http_req_duration', 1000 + i, 5, status, error, f'kind={kind}'])
            result = run.analyse_raw(path)
        self.assertEqual({'hold': [1, 3], 'poll': [0, 1]}, result['timeouts_by_kind'])


class NoResponseTest(unittest.TestCase):
    """서버 실패로 보는 "30초 동안 응답 없음"(부하 측정 명세 4절)은 보낸 요청이 남아 있는 동안만 센다."""

    def test_responses_keep_wait_short(self):
        """요청이 계속 남아 있어도 응답이 이어지면 가장 긴 기다림은 응답 사이 간격이다"""
        requests = [(0, 5, 200), (1, 12, 200), (4, 20, 200)]
        self.assertEqual(8, run.longest_wait_without_response(requests))

    def test_idle_time_without_requests_is_not_counted(self):
        """보낸 요청이 없는 시간(확정 전 기다림)은 세지 않는다"""
        requests = [(0, 1, 200), (100, 101, 200)]
        self.assertEqual(1, run.longest_wait_without_response(requests))

    def test_timed_out_requests_do_not_reset_wait(self):
        """응답 없이 끝난 요청(상태 0)은 기다림을 끊지 않아, 그동안 응답이 없으면 계속 늘어난다"""
        requests = [(0, 10, 0), (5, 15, 0), (12, 40, 200)]
        self.assertEqual(40, run.longest_wait_without_response(requests))
        self.assertGreater(run.longest_wait_without_response(requests), run.NO_RESPONSE_SECONDS)

    def test_no_requests(self):
        """요청이 없으면 0초다"""
        self.assertEqual(0, run.longest_wait_without_response([]))


RUSH_START_MS = int(run.parse_time('2026-12-07 10:00:00').timestamp() * 1000)


class SoldOutTest(unittest.TestCase):
    """매진 시간(부하 측정 명세 5.1절)은 보유 구간으로 셌을 때 잡혀 있는 좌석이 처음 S석이 된 시각이다."""

    def sold_out(self, rows, seats=3):
        with mock.patch.object(run, 'mysql', return_value=rows):
            return run.sold_out_seconds(1, seats, RUSH_START_MS, '2026-12-07T10:10:00+00:00')

    def test_sold_out_when_held_seats_reach_total(self):
        """확정 2석과 선점 1석이 함께 잡혀 있게 된 시각이 매진이다"""
        rows = [['CONFIRMED', '2026-12-07 10:00:05', '2026-12-07 10:00:30', '2026-12-07 10:02:05', '2'],
                ['HELD', '2026-12-07 10:00:10.5', '2026-12-07 10:00:10.5', '2026-12-07 10:02:10.5', '1']]
        self.assertEqual(10.5, self.sold_out(rows))

    def test_expired_and_cancelled_seats_are_released(self):
        """만료(기한)와 취소(updated_at)로 풀린 좌석은 그 뒤에 세지 않아 매진이 늦어진다"""
        rows = [['EXPIRED', '2026-12-07 10:00:01', '2026-12-07 10:05:00', '2026-12-07 10:02:01', '1'],
                ['CANCELLED', '2026-12-07 10:00:02', '2026-12-07 10:00:20', '2026-12-07 10:02:02', '1'],
                ['CONFIRMED', '2026-12-07 10:00:30', '2026-12-07 10:00:40', '2026-12-07 10:02:30', '1'],
                ['CONFIRMED', '2026-12-07 10:02:01', '2026-12-07 10:02:10', '2026-12-07 10:04:01', '1'],
                ['CONFIRMED', '2026-12-07 10:03:00', '2026-12-07 10:03:10', '2026-12-07 10:05:00', '1']]
        self.assertEqual(180.0, self.sold_out(rows))

    def test_not_sold_out(self):
        """끝까지 S석에 닿지 않으면 None(매진 안 됨)이다"""
        rows = [['CONFIRMED', '2026-12-07 10:00:05', '2026-12-07 10:00:30', '2026-12-07 10:02:05', '2']]
        self.assertIsNone(self.sold_out(rows))
        self.assertEqual('매진 안 됨', run.sold_out_text({'sold_out_seconds': None}))


def counter(count):
    return {'values': {'count': count}}


def k6_summary(hold_5xx, hold_no_response, hold_sent=100, poll_sent=50, hold_p99=105.0):
    metrics = {
        'sent_requests{phase:rush,kind:hold}': counter(hold_sent - 10),
        'sent_requests{phase:after,kind:hold}': counter(10),
        'sent_requests{phase:rush,kind:poll}': counter(poll_sent),
        'sent_requests{phase:rush,group:hold}': counter(hold_sent - 10),
        'sent_requests{phase:after,group:hold}': counter(10),
        'sent_requests{phase:rush,group:read}': counter(poll_sent),
        'failed_requests{kind:hold}': counter(hold_5xx + hold_no_response),
        'failed_requests{kind:hold,reason:5xx}': counter(hold_5xx),
        'failed_requests{kind:hold,reason:no_response}': counter(hold_no_response),
        'http_req_duration{kind:hold}': {'values': {'count': hold_sent, 'med': 40.0, 'p(95)': 82.0,
                                                    'p(99)': hold_p99, 'max': hold_p99 + 1}},
    }
    return {'metrics': metrics}


class FailureByKindTest(unittest.TestCase):
    """결과 요약은 5xx와 응답 없음을 전체와 요청 종류마다 따로 적는다(부하 측정 명세 5.1절)."""

    def test_metrics_split_5xx_and_no_response_per_kind(self):
        """k6 요약의 reason 태그로 요청 종류마다 5xx와 응답 없음을 나누고, 보낸 요청은 러시와 소진 뒤를 합친다"""
        metrics = run.metrics_of(k6_summary(hold_5xx=2, hold_no_response=3), 60)
        self.assertEqual({'sent': 100, '5xx': 2, 'no_response': 3}, metrics['requests_by_kind']['hold'])
        self.assertEqual({'sent': 50, '5xx': 0, 'no_response': 0}, metrics['requests_by_kind']['poll'])
        self.assertEqual(5, metrics['failed'])

    def test_failure_table_rows(self):
        """전체 줄과 보낸 요청이 있는 종류만 표에 나오고, 비율은 그 종류의 보낸 요청으로 나눈다"""
        metrics = [run.metrics_of(k6_summary(hold_5xx=2, hold_no_response=3), 60)]
        text = '\n'.join(run.failure_lines(metrics))
        self.assertIn('| 전체 | 150 (150~150) | 2 (2~2) | 1.333 (1.333~1.333)% | 3 (3~3) | 2.0 (2.0~2.0)% |', text)
        self.assertIn('| hold | 100 (100~100) | 2 (2~2) | 2.0 (2.0~2.0)% | 3 (3~3) | 3.0 (3.0~3.0)% |', text)
        self.assertIn('| poll | 50 (50~50) | 0 (0~0) | 0.0 (0.0~0.0)% |', text)
        self.assertNotIn('| confirm |', text)

    def test_old_summary_without_reason_tags(self):
        """reason 태그가 없던 예전 요약에는 종류별 표를 내지 않는다"""
        self.assertEqual([], run.failure_lines([{}]))


class ClippedPercentileTest(unittest.TestCase):
    """요청 제한 시간(10초)에 걸린 백분위는 서버 응답 시간과 구분해 적는다."""

    def render(self, hold_p99):
        args = mock.Mock(seat_type='RESERVED')
        preset = {'seats': 300, 'r': 1, 'b': 1.2, 'w': 60}
        env = environment_values()
        metrics = run.metrics_of(k6_summary(hold_5xx=0, hold_no_response=0, hold_p99=hold_p99), 60)
        runs = [{'n': 1, 'verdict': 'ok', 'buyers': 300, 'sessions': 360, 'commit': 'abcdef1234', 'started_at': 's',
                 'aggregated_at': 'e', 'server_failures': [], 'invalid': [], 'id': 'r1', 'metrics': metrics}]
        return run.render_markdown(args, preset, 'baseline', runs, env)

    def test_timeout_percentile_marked(self):
        """제한 시간 이상인 백분위는 "10초 이상"으로 적고 그 뜻을 표 아래에 밝힌다"""
        text = self.render(10_003.8)
        self.assertIn('| hold | 100 (100~100) | 40.0 (40.0~40.0) | 82.0 (82.0~82.0) | 10초 이상 (10초 이상~10초 이상) |', text)
        self.assertIn(run.TIMEOUT_NOTE, text)

    def test_normal_percentile_kept(self):
        """제한 시간보다 짧으면 숫자 그대로 적고 설명을 붙이지 않는다"""
        text = self.render(9_999.9)
        self.assertIn('9999.9 (9999.9~9999.9) |', text)
        self.assertNotIn(run.TIMEOUT_NOTE, text)


class PeakTextTest(unittest.TestCase):
    """서버 지표 표의 건수는 increase 외삽으로 소수가 나와 반올림하고, 다른 값은 그대로 적는다."""

    def test_counts_rounded(self):
        """새 행 잠금 대기 4.4건은 4로, 1.6건은 2로 적고 라벨에 근삿값이라고 밝힌다"""
        self.assertEqual('4', run.peak_text('mysql_lock_waits', 4.4))
        self.assertEqual('2', run.peak_text('pool_timeouts', 1.6))
        labels = {key: label for key, label, _ in run.RUSH_PEAKS}
        self.assertIn('근삿값', labels['mysql_lock_waits'])
        self.assertIn('근삿값', labels['pool_timeouts'])

    def test_other_values_kept(self):
        """건수가 아닌 값(p99, CPU)은 반올림하지 않는다"""
        self.assertEqual('0.97', run.peak_text('pool_acquire_p99_ms', 0.97))
        self.assertEqual('-', run.peak_text('app_cpu', None))


class CodeTextTest(unittest.TestCase):
    """결과 요약만 보고 측정한 코드를 main에서 찾을 수 있게 브랜치·이슈와 작업 트리 상태를 적는다."""

    def test_branch_issue_and_dirty_runs(self):
        """브랜치 이름의 이슈 번호를 적고, 커밋하지 않은 변경이 있던 반복을 밝힌다"""
        runs = [{'n': 1, 'commit': 'abcdef123', 'branch': 'test/92-invariant-checks', 'dirty': False},
                {'n': 2, 'commit': 'abcdef123', 'branch': 'test/92-invariant-checks', 'dirty': True}]
        self.assertEqual('`abcdef1`(브랜치 `test/92-invariant-checks`, 이슈 #92 를 닫은 PR에서 열린다). '
                         '커밋하지 않은 변경이 있는 작업 트리에서 잰 반복: 2', run.code_text(runs))

    def test_commits_differ_between_runs(self):
        """반복 사이에 커밋이 바뀌면 모두 적는다"""
        runs = [{'n': 1, 'commit': 'bbbbbbb1', 'branch': 'main'}, {'n': 2, 'commit': 'aaaaaaa1', 'branch': 'main'}]
        self.assertEqual('`aaaaaaa`, `bbbbbbb`(브랜치 `main`)', run.code_text(runs))

    def test_old_runs_without_branch(self):
        """브랜치를 기록하지 않은 예전 반복은 커밋만 적는다"""
        self.assertEqual('`abcdef1`', run.code_text([{'n': 1, 'commit': 'abcdef123'}]))


CPUINFO_X86 = 'processor\t: 0\nmodel name\t: AMD EPYC 7B13\nflags\t\t: fpu\n\nprocessor\t: 1\nmodel name\t: AMD EPYC 7B13\n'
CPUINFO_ARM = 'processor\t: 0\nBogoMIPS\t: 50.00\nCPU part\t: 0xd0c\n'


def linux_command(command):
    """Linux에서 sysctl은 없고(앞 단계에서 걸러짐), 나머지 명령은 평소처럼 답한다."""
    joined = ' '.join(command)
    if 'PrintFlagsFinal' in joined:
        return '   size_t MaxHeapSize = 2147483648 {product} {ergonomic}'
    if command[0] == 'docker':
        return '4 8216887296'
    if command[0] == 'k6':
        return 'k6 v2.4.0 (go1.24, linux/amd64)'
    return 'openjdk version "21.0.9" 2025-10-21'


class EnvironmentTest(unittest.TestCase):
    """측정 환경 기록(부하 측정 명세 4절)은 macOS가 아니어도 실패하지 않고, 읽지 못한 값은 "확인 못 함"으로 남긴다."""

    def setUp(self):
        patches = [mock.patch.object(run.platform, 'system', return_value='Linux'),
                   mock.patch.object(run.platform, 'mac_ver', return_value=('', ('', '', ''), '')),
                   mock.patch.object(run.platform, 'release', return_value='6.8.0'),
                   mock.patch.object(run, 'command_output', side_effect=linux_command),
                   mock.patch.object(run, 'physical_cores', return_value=None),
                   mock.patch.object(run, 'memory_bytes', return_value=16 * 1024 ** 3),
                   mock.patch.object(run, 'mysql', return_value=[['8.4.7', '50', '134217728']])]
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)

    def environment(self, cpuinfo):
        opener = mock.mock_open(read_data=cpuinfo) if cpuinfo is not None else mock.Mock(side_effect=OSError('none'))
        with mock.patch('builtins.open', opener):
            return run.environment()

    def test_linux_x86_reads_proc_cpuinfo(self):
        """Linux x86은 /proc/cpuinfo의 model name을 쓰고 sysctl 값(성능·효율 코어)은 비워 둔다"""
        env = self.environment(CPUINFO_X86)
        self.assertEqual('AMD EPYC 7B13', env['cpu'])
        self.assertIsNone(env['performance_cores'])
        self.assertEqual('Linux 6.8.0', env['os'])
        self.assertEqual(2048, env['max_heap_mb'])
        self.assertEqual('k6 v2.4.0', env['k6'])
        self.assertEqual(16, env['memory_gb'])
        self.assertFalse(env['wsl'])

    def test_cores_and_threads_recorded_apart(self):
        """물리 코어 수와 스레드 수를 따로 남긴다. 스레드가 더 많은 CPU의 스레드 수를 코어 수로 남기지 않는다"""
        with mock.patch.object(run, 'physical_cores', return_value=6), mock.patch.object(run.os, 'cpu_count', return_value=12):
            env = self.environment(CPUINFO_X86)
        self.assertEqual((6, 12), (env['cores'], env['threads']))

    def test_resource_wait_limits_recorded(self):
        """앱에 넘긴 커넥션 대기·세션 잠금 대기 상한을 환경에 남기고, DB 기본 잠금 대기와 나눠 적는다"""
        env = self.environment(CPUINFO_X86)
        self.assertEqual(run.CONNECTION_TIMEOUT_MS, env['connection_timeout_ms'])
        self.assertEqual(run.LOCK_WAIT_SECONDS, env['lock_wait_seconds'])
        args = mock.Mock(seat_type='RESERVED')
        preset = {'seats': 300, 'r': 1, 'b': 1.2, 'w': 60}
        runs = [{'n': 1, 'verdict': 'invalid', 'buyers': 300, 'sessions': 360, 'commit': 'abcdef1234',
                 'started_at': 's', 'aggregated_at': 'e', 'server_failures': [], 'invalid': ['x'], 'id': 'r1'}]
        text = run.render_markdown(args, preset, 'baseline', runs, env)
        self.assertIn('커넥션 대기 상한 2초, 잠금 대기 상한 2초(앱 세션)', text)
        self.assertIn('DB 기본 잠금 대기(innodb_lock_wait_timeout) 50초', text)

    def test_seat_lock_named_in_results(self):
        """결과 요약 제목에 잰 좌석 잠금 방식을 적고, 지금 방식은 기존 결과와 같은 파일 이름(-current)으로 남긴다"""
        env = self.environment(CPUINFO_X86)
        preset = {'seats': 300, 'r': 1, 'b': 1.2, 'w': 60}
        runs = [{'n': 1, 'verdict': 'invalid', 'buyers': 300, 'sessions': 360, 'commit': 'abcdef1234',
                 'started_at': 's', 'aggregated_at': 'e', 'server_failures': [], 'invalid': ['x'], 'id': 'r1',
                 'seat_lock': 'for-update'}]
        reserved = run.render_markdown(mock.Mock(seat_type='RESERVED'), preset, 'baseline', runs, env)
        self.assertTrue(reserved.startswith('# baseline · RESERVED · 좌석 ID 순 FOR UPDATE(for-update)'), reserved[:80])
        general = run.render_markdown(mock.Mock(seat_type='GENERAL'), preset, 'baseline', runs, env)
        self.assertTrue(general.startswith('# baseline · GENERAL · FOR UPDATE SKIP LOCKED(skip-locked)'), general[:80])
        old_runs = [{k: v for k, v in runs[0].items() if k != 'seat_lock'}]
        self.assertIn('좌석 ID 순 FOR UPDATE(for-update)',
                      run.render_markdown(mock.Mock(seat_type='RESERVED'), preset, 'baseline', old_runs, env))
        with tempfile.TemporaryDirectory() as results, mock.patch.object(run, 'RESULTS_DIR', results):
            run.write_results(mock.Mock(seat_type='RESERVED'), preset, 'baseline', runs, env)
            self.assertTrue(os.listdir(results)[0].endswith('-baseline-reserved-current.md'))

    def test_other_seat_locks_named_in_results(self):
        """지금 방식이 아닌 결과는 제목과 파일 이름에 그 방식이 남아 지금 방식의 결과를 덮어쓰지 않는다"""
        env = self.environment(CPUINFO_X86)
        preset = {'seats': 300, 'r': 1, 'b': 1.2, 'w': 60}
        for seat_type, seat_lock, title in [('RESERVED', 'none', '방어 없음'), ('RESERVED', 'optimistic', '낙관적 락'),
                                            ('GENERAL', 'conditional-update', '조건부 UPDATE')]:
            runs = [{'n': 1, 'verdict': 'invalid', 'buyers': 300, 'sessions': 360, 'commit': 'abcdef1234',
                     'started_at': 's', 'aggregated_at': 'e', 'server_failures': [], 'invalid': ['x'], 'id': 'r1',
                     'seat_lock': seat_lock}]
            with tempfile.TemporaryDirectory() as results, mock.patch.object(run, 'RESULTS_DIR', results):
                run.write_results(mock.Mock(seat_type=seat_type), preset, 'baseline', runs, env)
                name = os.listdir(results)[0]
                with open(os.path.join(results, name)) as f:
                    self.assertEqual(f'# baseline · {seat_type} · {title}({seat_lock})', f.readline().strip())
            self.assertTrue(name.endswith(f'-baseline-{seat_type.lower()}-{seat_lock}.md'), name)

    def test_seat_lock_must_fit_seat_type(self):
        """정하지 않으면 그 좌석 종류의 지금 방식이고, 다른 좌석 종류의 방식이면 재기 전에 멈춘다"""
        def chosen(seat_type, *extra):
            return run.parse_args(['--scenario', 'stress', '--seat-type', seat_type, *extra]).seat_lock

        self.assertEqual('for-update', chosen('RESERVED'))
        self.assertEqual('skip-locked', chosen('GENERAL'))
        self.assertEqual('conditional-update', chosen('GENERAL', '--seat-lock', 'conditional-update'))
        for seat_type, seat_lock in [('GENERAL', 'optimistic'), ('RESERVED', 'skip-locked'), ('RESERVED', 'typo')]:
            with self.assertRaises(SystemExit), mock.patch('sys.stderr'):
                chosen(seat_type, '--seat-lock', seat_lock)

    def test_no_defence_is_not_judged(self):
        """방어 없음은 겹친 건수가 있어도 판정을 어겼다거나 비교에서 뺀다고 적지 않는다"""
        runs = [{'n': n, 'verdict': 'ok', 'seat_lock': 'none', 'confirmed_duplicates': 1, 'hold_overlaps': 30,
                 'buyers_over_limit': 0} for n in (1, 2, 3)]
        verdict = run.invariant_verdict(runs)
        self.assertIn('판정하지 않음', verdict)
        self.assertNotIn('비교에서 뺀다', verdict)
        self.assertIn('어김', run.invariant_verdict([{**r, 'seat_lock': 'optimistic'} for r in runs]))

    def test_memory_shortage_named_in_results(self):
        """장비 메모리가 모자랐던 반복이 있으면 결과 요약에 비교에 쓰지 않는다고 적는다"""
        preset = {'seats': 500, 'r': 10, 'b': 5 / 3, 'w': 10}
        runs = [{'n': 1, 'verdict': 'server_failure', 'buyers': 5000, 'sessions': 8333, 'commit': 'abcdef1234',
                 'started_at': 's', 'aggregated_at': 'e', 'server_failures': ['x'], 'invalid': [], 'id': 'r1',
                 'k6_memory_max_mb': 1500, 'k6_used_memory_max_mb': 3500}]
        text = run.render_markdown(mock.Mock(seat_type='GENERAL'), preset, 'stress', runs, self.environment(CPUINFO_X86))
        self.assertIn('장비 메모리가 모자랐던 반복이 있어(1)', text)
        self.assertNotIn('상대 비교에 쓴다', text)

    def test_unknown_values_rendered_as_unknown(self):
        """CPU 이름이 없는 Arm이나 /proc/cpuinfo를 못 읽어도 결과 요약을 쓰고, 그 칸은 "확인 못 함"이다"""
        for cpuinfo in [CPUINFO_ARM, None]:
            env = self.environment(cpuinfo)
            self.assertIsNone(env['cpu'])
            args = mock.Mock(seat_type='RESERVED')
            preset = {'seats': 300, 'r': 1, 'b': 1.2, 'w': 60}
            runs = [{'n': 1, 'verdict': 'invalid', 'buyers': 300, 'sessions': 360, 'commit': 'abcdef1234',
                     'started_at': 's', 'aggregated_at': 'e', 'server_failures': [], 'invalid': ['x'], 'id': 'r1'}]
            text = run.render_markdown(args, preset, 'baseline', runs, env)
            self.assertIn('- 장비: 확인 못 함, ', text)
            self.assertNotIn('None', text)

    def test_shutdown_over_limit_is_written_out(self):
        """정상 종료가 제한 시간을 넘은 반복은 None이 아니라 넘었다고 적는다"""
        self.assertEqual('60초 넘음', run.shutdown_text({'shutdown_seconds': None}))
        self.assertEqual('3.2초', run.shutdown_text({'shutdown_seconds': 3.2}))
        self.assertEqual('-', run.shutdown_text({}))

    def test_sysctl_not_called_off_macos(self):
        """macOS가 아니면 sysctl을 부르지 않는다"""
        with mock.patch.object(run.subprocess, 'run') as called:
            self.assertIsNone(run.sysctl_value('hw.memsize'))
        called.assert_not_called()


class MachineTextTest(unittest.TestCase):
    """결과 요약의 장비 칸은 코어 수와 스레드 수를 나눠 적고, 가상 머신에서 읽은 값이면 PC 전체가 아니라고 밝힌다(부하 측정 명세 4절)."""

    def machine(self, **values):
        env = environment_values(**{'cpu': 'AMD Ryzen 5 7500F 6-Core Processor', 'cores': 6, 'threads': 12, 'memory_gb': 15.5,
                                    'os': 'Linux 6.8.0', **values})
        runs = [{'n': 1, 'verdict': 'invalid', 'buyers': 1, 'sessions': 1, 'commit': 'abcdef1234', 'started_at': 's',
                 'aggregated_at': 'e', 'server_failures': [], 'invalid': ['x'], 'id': 'r1'}]
        text = run.render_markdown(mock.Mock(seat_type='RESERVED'), {'seats': 1, 'r': 1, 'b': 1, 'w': 1}, 'x', runs, env)
        return next(line for line in text.splitlines() if line.startswith('- 장비: '))

    def test_threads_are_not_cores(self):
        """코어 하나가 스레드 두 개를 돌리면 둘 다 적고, 수가 같으면 코어 수만 적는다"""
        self.assertIn(', 6코어 12스레드, 메모리 15.5GB, Linux 6.8.0. k6와 서버가 같은 장비', self.machine())
        self.assertIn(', 4코어, 메모리 16GB, ', self.machine(cores=4, threads=4, memory_gb=16.0))

    def test_unknown_cores_are_named_as_seen(self):
        """물리 코어 수를 읽지 못하면 코어라고 쓰지 않고 운영체제에 보이는 수라고 적는다. 스레드 수만 읽지 못하면 코어 수만 적는다"""
        self.assertIn(', 운영체제에 보이는 CPU 12개, ', self.machine(cores=None))
        self.assertIn(', 6코어, 메모리 ', self.machine(threads=None))

    def test_wsl_values_are_marked(self):
        """WSL2에서 읽은 메모리, CPU 사용률, 스왑은 가상 머신의 것이라고 적고, 그 밖에서는 적지 않는다"""
        note = '메모리는 PC 전체가 아니라 가상 머신의 몫이고 CPU 사용률과 스왑에도 Windows 쪽은 들어가지 않는다'
        self.assertIn(note, self.machine(wsl=True))
        self.assertNotIn('가상 머신', self.machine())

    def test_mac_line_is_unchanged(self):
        """지금까지 쓴 노트북의 장비 칸은 그대로다"""
        self.assertEqual('- 장비: Apple M1, 8코어(성능 4·효율 4), 메모리 8GB, macOS 27.3.1. k6와 서버가 같은 장비',
                         self.machine(cpu='Apple M1', cores=8, threads=8, performance_cores=4, efficiency_cores=4,
                                      memory_gb=8.0, os='macOS 27.3.1'))

    def test_wsl_kernel_name(self):
        """WSL2인지는 커널 이름으로 본다"""
        for release, wsl in [('6.18.33.1-microsoft-standard-WSL2', True), ('6.8.0-45-generic', False), ('27.3.0', False)]:
            with self.subTest(release), mock.patch.object(run.platform, 'release', return_value=release):
                self.assertEqual(wsl, run.in_wsl())

    def linux_cores(self, siblings):
        """CPU마다 같은 코어를 쓰는 스레드 목록이 siblings인 Linux에서 센 물리 코어 수."""
        with tempfile.TemporaryDirectory() as root:
            for cpu, threads in enumerate(siblings):
                os.makedirs(os.path.join(root, f'cpu{cpu}'))
                with open(os.path.join(root, f'cpu{cpu}', 'core_cpus_list'), 'w') as f:
                    f.write(f'{threads}\n')
            with mock.patch.object(run, 'CORE_SIBLINGS', os.path.join(root, 'cpu[0-9]*', 'core_cpus_list')), \
                    mock.patch.object(run.platform, 'system', return_value='Linux'):
                return run.physical_cores()

    def test_linux_counts_core_siblings(self):
        """스레드 12개가 둘씩 코어를 나눠 쓰면 6코어이고, 목록이 없으면 모르는 것으로 둔다"""
        self.assertEqual(6, self.linux_cores(['0-1', '0-1', '2-3', '2-3', '4-5', '4-5', '6-7', '6-7', '8-9', '8-9', '10-11', '10-11']))
        self.assertEqual(4, self.linux_cores(['0', '1', '2', '3']))
        self.assertIsNone(self.linux_cores([]))

    def test_mac_reads_physical_cpu(self):
        """macOS는 sysctl의 물리 CPU 수를 쓴다"""
        with mock.patch.object(run.platform, 'system', return_value='Darwin'), \
                mock.patch.object(run, 'sysctl_value', return_value='8') as called:
            self.assertEqual(8, run.physical_cores())
        called.assert_called_once_with('hw.physicalcpu')


class SwapUsageTest(unittest.TestCase):
    """측정하는 동안 장비의 스왑 사용량을 기록한다(부하 측정 명세 4절). 값이 크다는 것만으로 판정을 바꾸지는 않는다."""

    def used(self, system, sysctl=None, meminfo=None):
        opener = mock.mock_open(read_data=meminfo) if meminfo is not None else mock.Mock(side_effect=OSError('none'))
        with mock.patch.object(run.platform, 'system', return_value=system), \
                mock.patch.object(run, 'sysctl_value', return_value=sysctl), \
                mock.patch('builtins.open', opener):
            return run.swap_used_mb()

    def test_reads_macos_and_linux(self):
        """macOS는 vm.swapusage의 used를, Linux는 SwapTotal에서 SwapFree를 뺀 값을 MB로 읽는다"""
        self.assertEqual(3764.31, self.used(
            'Darwin', sysctl='total = 5120.00M  used = 3764.31M  free = 1355.69M  (encrypted)'))
        self.assertEqual(1024, self.used(
            'Linux', meminfo='MemTotal: 8000000 kB\nSwapTotal:       2097152 kB\nSwapFree:        1048576 kB\n'))

    def test_unreadable_is_none(self):
        """값을 읽지 못하면 None이다"""
        self.assertIsNone(self.used('Darwin'))
        self.assertIsNone(self.used('Linux'))
        self.assertIsNone(self.used('Linux', meminfo='MemTotal: 8000000 kB\n'))

    def test_recorder_keeps_start_end_and_max(self):
        """처음 값, 마지막 값, 그사이 최댓값을 남기고, 읽지 못한 샘플은 건너뛴다"""
        recorder = run.MemoryRecorder(mock.Mock(), mock.Mock(), os.devnull)
        self.assertIsNone(recorder.swap_mb)
        for used in [100, None, 300, 200]:
            recorder._record_swap(used)
        self.assertEqual({'start': 100, 'end': 200, 'max': 300}, recorder.swap_mb)

    def test_written_for_every_run(self):
        """결과 요약에 반복마다 적고, 기록이 없는 반복은 "확인 못 함"이라고 적는다"""
        self.assertEqual('100 → 200MB(300MB)', run.swap_text({'swap_mb': {'start': 100, 'end': 200, 'max': 300}}))
        self.assertEqual('확인 못 함', run.swap_text({'swap_mb': None}))
        self.assertEqual('확인 못 함', run.swap_text({}))


def running_k6():
    """아직 끝나지 않은 k6."""
    return mock.Mock(pid=4242, **{'poll.return_value': None})


class MemoryRecordTest(unittest.TestCase):
    """측정하는 동안 k6가 쓴 메모리와 장비 스왑을 1초마다 남긴다(부하 측정 명세 4절, 7절). 값이 크다는 것만으로 판정을
    바꾸지는 않고, 기록하지 못한 반복은 비교에 쓸 수 있는지 알 수 없어 무효다."""

    def test_reads_running_process(self):
        """지금 장비(macOS, Linux)에서 살아 있는 프로세스는 쓰는 메모리를, 없는 프로세스는 None을 돌려준다"""
        self.assertGreater(run.used_memory_mb(os.getpid()), 0)
        self.assertIsNone(run.used_memory_mb(2 ** 30))

    def test_linux_adds_swapped_part(self):
        """Linux는 실제 메모리에 있는 몫(VmRSS)과 스왑으로 옮겨진 몫(VmSwap)을 더하고, VmRSS가 없으면 None이다"""
        for status, expected in [('VmPeak:\t 9999999 kB\nVmRSS:\t 1048576 kB\nVmSwap:\t 2097152 kB\n', 3072),
                                 ('VmRSS:\t 1048576 kB\n', 1024), ('State:\tZ (zombie)\n', None)]:
            with self.subTest(status=status), mock.patch.object(run.platform, 'system', return_value='Linux'), \
                    mock.patch('builtins.open', mock.mock_open(read_data=status)):
                self.assertEqual(expected, run.used_memory_mb(1))

    def test_one_line_per_sample(self):
        """샘플마다 시각과 세 값을 한 줄로 남기고 읽지 못한 값은 빈칸으로 둔다"""
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, 'k6-memory.tsv')
            recorder = run.MemoryRecorder(mock.Mock(), mock.Mock(), path)
            for values in [(900.4, 1500.6, 100), (800, None, None), (None, 1400, 300)]:
                recorder._record_memory(*values)
            with open(path) as f:
                rows = [line.rstrip('\n').split('\t') for line in f]
        self.assertEqual(run.MEMORY_COLUMNS, rows[0])
        self.assertEqual([['900', '1501', '100'], ['800', '', ''], ['', '1400', '300']], [row[1:] for row in rows[1:]])
        self.assertTrue(all(run.dt.datetime.fromisoformat(row[0]).tzinfo for row in rows[1:]))

    def test_write_failure_leaves_reason(self):
        """한 번이라도 파일로 남기지 못하면 이유를 남기고, 그 뒤로도 기록은 이어서 남긴다"""
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, 'run', 'k6-memory.tsv')
            recorder = run.MemoryRecorder(mock.Mock(), mock.Mock(), path)
            recorder._record_memory(900, 1500, 100)
            os.mkdir(os.path.dirname(path))
            recorder._record_memory(900, 1600, 100)
            with open(path) as f:
                self.assertEqual(['900', '1600', '100'], f.read().splitlines()[1].split('\t')[1:])
        self.assertIn('k6-memory.tsv에 쓰지 못함', recorder.error)
        self.assertNotIn(d, recorder.error)

    def test_resident_size_comes_from_monitor(self):
        """실제 메모리에 올라와 있는 크기는 Monitor가 마지막으로 읽은 값을 적는다"""
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, 'k6-memory.tsv')
            recorder = run.MemoryRecorder(running_k6(), mock.Mock(resident_mb=900), path)
            with mock.patch.object(recorder._stop, 'wait', side_effect=[False, True]), \
                    mock.patch.object(run, 'swap_used_mb', return_value=100), \
                    mock.patch.object(run, 'used_memory_mb', return_value=1500):
                recorder._sample()
            with open(path) as f:
                self.assertEqual(['900', '1500', '100'], f.read().splitlines()[1].split('\t')[1:])
        self.assertEqual({'start': 100, 'end': 100, 'max': 100}, recorder.swap_mb)

    def test_values_read_after_k6_ends_are_dropped(self):
        """k6가 끝난 뒤에 얻은 값은 세지도 쓰지도 않는다. 끝나기 전에 읽은 메모리는 이어지는 스왑 조회를 기다리지 않고 최댓값에
        넣고, 스왑을 읽는 사이 k6가 끝났어도 남긴다"""
        k6, swaps, maxima = running_k6(), [100, 900, 900], []

        def read_swap():
            maxima.append(recorder.used_memory_max_mb)
            if len(swaps) == 2:
                k6.poll.return_value = 0
            return swaps.pop(0)

        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, 'k6-memory.tsv')
            recorder = run.MemoryRecorder(k6, mock.Mock(resident_mb=900), path)
            with mock.patch.object(recorder._stop, 'wait', side_effect=[False, False, False, True]), \
                    mock.patch.object(run, 'swap_used_mb', side_effect=read_swap), \
                    mock.patch.object(run, 'used_memory_mb', side_effect=[1500, 1600, 9000]):
                recorder._run()
            with open(path) as f:
                rows = [line.split('\t')[1:] for line in f.read().splitlines()[1:]]
        self.assertEqual([['900', '1500', '100'], ['900', '1600', '']], rows)
        self.assertEqual({'start': 100, 'end': 100, 'max': 100}, recorder.swap_mb)
        self.assertEqual([1500, 1600, 1600], maxima)
        self.assertIsNone(recorder.error)

    def test_write_failure_counts_only_while_k6_runs(self):
        """k6가 도는 동안 얻은 값을 파일로 남기지 못하면 쓰기 전에 k6가 끝났어도 이유를 남기고, 두 값을 모두 끝난 뒤에 얻은
        샘플은 쓰지 않으므로 남길 이유도 없다. 쓰지 못해도 얻은 메모리는 최댓값에 넣는다"""
        for got_before_end, left in [(2, True), (1, True), (0, False)]:
            k6 = running_k6()
            k6.poll.side_effect = [None] * got_before_end + [0] * 3
            with self.subTest(got_before_end=got_before_end), tempfile.TemporaryDirectory() as d, \
                    mock.patch.object(run, 'swap_used_mb', return_value=100), \
                    mock.patch.object(run, 'used_memory_mb', return_value=1500):
                recorder = run.MemoryRecorder(k6, mock.Mock(resident_mb=900), os.path.join(d, 'run', 'k6-memory.tsv'))
                with mock.patch.object(recorder._stop, 'wait', side_effect=[False, True]):
                    recorder._run()
                self.assertEqual(left, recorder.error is not None)
                self.assertEqual(1500 if got_before_end else None, recorder.used_memory_max_mb)

    def test_written_for_every_run(self):
        """결과 요약에 반복마다 적고, 기록이 없는 반복은 "확인 못 함"이라고 적는다"""
        self.assertEqual('1501MB', run.used_memory_text({'k6_used_memory_max_mb': 1500.6}))
        self.assertEqual('확인 못 함', run.used_memory_text({'k6_used_memory_max_mb': None}))
        self.assertEqual('확인 못 함', run.used_memory_text({}))


class FakeClock:
    """샘플 사이에 seconds초가 지나는 것으로 두고 samples번 읽게 한 뒤, 그다음 때에 k6가 끝난 것으로 한다."""

    def __init__(self, samples, seconds):
        self.at, self.seconds, self.ends = 0, seconds, (samples + 1) * seconds

    def now(self):
        return self.at

    def run(self, sampler):
        with mock.patch.object(sampler._stop, 'wait', side_effect=self.wait):
            sampler._run()
        sampler._thread = mock.Mock()
        sampler.stop(self.ends)

    def wait(self, _):
        self.at += self.seconds
        return self.at >= self.ends


class MemoryLimitTest(unittest.TestCase):
    """k6 메모리가 상한을 넘으면 k6를 멈춘다. 메모리와 스왑을 남기는 기록이 이 검사와 측정 끝 정리를 늦추면 안 된다."""

    def test_stuck_recording_does_not_delay_limit_check(self):
        """스왑 조회가 걸려 있는 동안 메모리가 상한을 넘어도 k6를 멈춘다"""
        recording, stopped, release = threading.Event(), threading.Event(), threading.Event()
        k6 = running_k6()
        k6.send_signal.side_effect = lambda _: stopped.set()
        monitor = run.Monitor(k6, 3072)
        recorder = run.MemoryRecorder(k6, monitor, os.devnull)

        def stuck_swap():
            recording.set()
            release.wait(10)

        def resident(*_, **__):
            return mock.Mock(stdout=f'{(4096 if recording.is_set() else 100) * 1024}\n')

        with mock.patch.object(run, 'SAMPLE_SECONDS', 0.01), \
                mock.patch.object(run.subprocess, 'run', side_effect=resident), \
                mock.patch.object(run, 'cpu_seconds', return_value=1.0), \
                mock.patch.object(run, 'swap_used_mb', side_effect=stuck_swap), \
                mock.patch.object(run, 'used_memory_mb', return_value=100), \
                mock.patch.object(run.threading, 'Timer'):
            monitor.start()
            recorder.start()
            try:
                self.assertTrue(stopped.wait(5))
            finally:
                release.set()
                k6_ended = run.time.monotonic()
                monitor.stop(k6_ended)
                recorder.stop(k6_ended)
        self.assertTrue(monitor.memory_exceeded)

    def test_unreadable_memory_stops_k6(self):
        """k6 메모리를 10초 넘게 읽지 못해 상한을 넘었는지 알 수 없으면 k6를 한 번 멈추고, 그 전에 다시 읽으면 멈추지 않는다"""
        for reads, stopped in [(['102400', None, None, None, None], True), (['102400', None, '102400', None], False)]:
            clock, k6 = FakeClock(samples=len(reads), seconds=4), running_k6()
            with self.subTest(reads=reads), mock.patch.object(run.time, 'monotonic', clock.now), \
                    mock.patch.object(run, 'ps_value', side_effect=reads), \
                    mock.patch.object(run, 'cpu_seconds', return_value=1.0), mock.patch.object(run.threading, 'Timer'):
                monitor = run.Monitor(k6, 3072)
                clock.run(monitor)
                self.assertEqual(int(stopped), k6.send_signal.call_count)
                self.assertFalse(monitor.memory_exceeded)
                self.assertEqual(stopped, monitor.error is not None)

    def test_lost_monitor_stops_k6(self):
        """감시가 예외로 끝나면 상한을 더 볼 수 없으므로 k6를 멈추고 이유를 남긴다"""
        monitor = run.Monitor(running_k6(), 3072)
        with mock.patch.object(monitor, '_sample', side_effect=ValueError('bad output')), \
                mock.patch.object(run.threading, 'Timer'):
            monitor._run()
        monitor.k6.send_signal.assert_called_once()
        self.assertIn('bad output', monitor.error)

    def test_ps_is_bounded(self):
        """k6 CPU·메모리를 읽는 ps에 시간 제한을 두고, 넘기거나 실행하지 못하면 읽지 못한 것으로 보고 다음 샘플로 넘어간다"""
        for error in [run.subprocess.TimeoutExpired('ps', run.PS_TIMEOUT_SECONDS), OSError('fork failed')]:
            with self.subTest(error=error), mock.patch.object(run.subprocess, 'run', side_effect=error) as called:
                self.assertIsNone(run.ps_value('rss', 4242))
                self.assertEqual(run.PS_TIMEOUT_SECONDS, called.call_args.kwargs['timeout'])

    def test_sysctl_is_bounded(self):
        """스왑을 읽는 sysctl에 시간 제한을 두고, 넘기면 읽지 못한 것으로 보고 다음 샘플로 넘어간다"""
        timeout = run.subprocess.TimeoutExpired('sysctl', run.SYSCTL_TIMEOUT_SECONDS)
        with mock.patch.object(run.platform, 'system', return_value='Darwin'), \
                mock.patch.object(run.subprocess, 'run', side_effect=timeout) as called:
            self.assertIsNone(run.swap_used_mb())
        self.assertEqual(run.SYSCTL_TIMEOUT_SECONDS, called.call_args.kwargs['timeout'])


class MemoryLimitDefaultTest(unittest.TestCase):
    """k6 메모리 상한의 기본값은 장비 메모리의 3/8이다. 메모리가 작은 장비에 맞춘 값으로 고정하면, 넉넉한 장비에서 정상으로 도는
    k6가 상한에 걸려 무효가 된다."""

    def limit(self, memory, *options):
        command = ['run.py', '--scenario', 'stress', '--seat-type', 'RESERVED', *options]
        with mock.patch.object(run, 'memory_bytes', return_value=memory), mock.patch.object(run.sys, 'argv', command):
            return run.parse_args().k6_memory_limit_mb

    def test_three_eighths_of_memory(self):
        """메모리 8GB면 3,072MB, 15.5GB면 5,952MB, 16GB면 6,144MB다"""
        for gigabytes, limit in [(8, 3072), (15.5, 5952), (16, 6144)]:
            with self.subTest(gigabytes):
                self.assertEqual(limit, self.limit(gigabytes * 1024 ** 3))

    def test_unknown_memory(self):
        """운영체제가 메모리 크기를 알려 주지 않으면 3,072MB를 쓴다"""
        for error in [ValueError('unknown name'), OSError('not available'), AttributeError('sysconf')]:
            with self.subTest(error=error), mock.patch.object(run.os, 'sysconf', side_effect=error):
                self.assertIsNone(run.memory_bytes())
        self.assertEqual(3072, self.limit(None))

    def test_limit_is_written_in_results(self):
        """상한은 장비와 옵션에 따라 달라지므로 결과 요약에 적는다. 기록하지 않던 예전 반복은 확인하지 못했다고 적는다"""
        for recorded, text in [({'k6_memory_limit_mb': 8192}, '- k6: k6 v2.4.0, 메모리 상한 8192MB'),
                               ({}, '- k6: k6 v2.4.0, 메모리 상한 확인 못 함')]:
            runs = [{'n': 1, 'verdict': 'invalid', 'buyers': 1, 'sessions': 1, 'commit': 'abcdef1234', 'started_at': 's',
                     'aggregated_at': 'e', 'server_failures': [], 'invalid': ['x'], 'id': 'r1', **recorded}]
            with self.subTest(text):
                self.assertIn(text, run.render_markdown(
                    mock.Mock(seat_type='RESERVED'), {'seats': 1, 'r': 1, 'b': 1, 'w': 1}, 'x', runs,
                    environment_values(k6='k6 v2.4.0')).splitlines())

    def test_option_overrides_default(self):
        """값을 직접 넘기면 장비 메모리와 상관없이 그 값을 쓴다"""
        self.assertEqual(8192, self.limit(8 * 1024 ** 3, '--k6-memory-limit-mb', '8192'))


class SampleGapTest(unittest.TestCase):
    """1초마다 읽는 값이 k6가 도는 동안 10초 넘게 비면 끝까지 얻지 못한 것이라 무효다(부하 측정 명세 4절)."""

    def samplers(self):
        return [run.Monitor(running_k6(), 3072), run.MemoryRecorder(running_k6(), mock.Mock(), os.devnull)]

    def test_longest_gap_until_k6_ends(self):
        """처음, 가운데, 끝 가운데 가장 길게 빈 시간을 재고, k6가 끝난 뒤는 세지 않는다"""
        for case, times, ended, expected in [('한 번도 얻지 못함', [0], 300, 300), ('처음', [0, 12, 13], 14, 12),
                                             ('가운데', [0, 1, 14, 15], 16, 13), ('끝', [0, 1, 2], 14, 12),
                                             ('비지 않음', [0, 1, 2], 3, 1), ('k6가 끝난 뒤에 얻음', [0, 1, 2, 14], 3, 1)]:
            with self.subTest(case):
                self.assertEqual(expected, run.longest_gap(times, ended))

    def test_each_value_is_checked(self):
        """감시와 기록이 읽는 값마다 10초까지 빈 것은 넘어가고, 10초 넘게 비면 그 값의 이름을 이유로 남긴다"""
        for sampler in self.samplers():
            sampler._thread = mock.Mock()
            for empty in sampler.values:
                for seconds, error in [(10, None), (11, f'{empty}: 11초 동안 얻지 못함')]:
                    with self.subTest(value=empty, seconds=seconds):
                        sampler.error, sampler.lost = None, {}
                        sampler._times = {value: list(range(101 - (seconds if value == empty else 1)))
                                          for value in sampler.values}
                        sampler.stop(100)
                        self.assertEqual(error, sampler.error)

    def test_swap_lost_before_k6_ends(self):
        """스왑을 처음에 읽었어도 k6가 끝날 때까지 이어서 읽지 못하면 이유를 남기고, 10초 안에 다시 읽으면 남기지 않는다"""
        for swaps, error in [([100, None, None, None], '장비 스왑: 16초 동안 얻지 못함'), ([100, None, 200, None], None)]:
            clock = FakeClock(samples=len(swaps), seconds=4)
            with self.subTest(swaps=swaps), mock.patch.object(run.time, 'monotonic', clock.now), \
                    mock.patch.object(run, 'used_memory_mb', return_value=1500), \
                    mock.patch.object(run, 'swap_used_mb', side_effect=swaps):
                recorder = run.MemoryRecorder(running_k6(), mock.Mock(resident_mb=900), os.devnull)
                clock.run(recorder)
                self.assertEqual(error, recorder.error)

    def test_slow_swap_read_does_not_hide_gap(self):
        """쓴 메모리를 읽은 뒤 스왑 조회가 늦어져도, 쓴 메모리가 빈 시간은 그 메모리를 읽은 때부터 잰다"""
        clock, swap_seconds = FakeClock(samples=4, seconds=1), iter([4, 0, 4, 0])
        clock.ends = 13

        def slow_swap():
            clock.at += next(swap_seconds)
            return 100

        with mock.patch.object(run.time, 'monotonic', clock.now), \
                mock.patch.object(run, 'used_memory_mb', side_effect=[1500, None, None, 1500]), \
                mock.patch.object(run, 'swap_used_mb', side_effect=slow_swap):
            recorder = run.MemoryRecorder(running_k6(), mock.Mock(resident_mb=900), os.devnull)
            clock.run(recorder)
        self.assertEqual('k6가 쓴 메모리: 11초 동안 얻지 못함', recorder.error)

    def test_never_read_while_k6_runs(self):
        """k6가 곧바로 끝나 한 번도 읽지 못했거나 끝난 뒤에야 읽은 값은, 10초가 지나지 않았어도 이유를 남긴다"""
        for sampler in self.samplers():
            sampler._thread = mock.Mock()
            for missing in sampler.values:
                for got in [[], [1.2]]:
                    with self.subTest(value=missing, got=got):
                        sampler.error, sampler.lost = None, {}
                        sampler._times = {value: [0] + (got if value == missing else [0.5]) for value in sampler.values}
                        sampler.stop(0.6)
                        self.assertEqual(f'{missing}: 한 번도 얻지 못함', sampler.error)
                        self.assertEqual([missing], list(sampler.lost))

    def test_stop_does_not_wait_forever(self):
        """감시나 기록이 걸려 있어도 stop()은 시간 제한 뒤 돌아와 앱 정리로 넘어간다"""
        for sampler in self.samplers():
            with self.subTest(sampler=type(sampler).__name__):
                sampler._thread = mock.Mock()
                for value in sampler.values:
                    sampler._got(value, 1)
                sampler.stop(run.time.monotonic())
                self.assertIsNotNone(sampler._thread.join.call_args.kwargs.get('timeout'))
                self.assertIsNone(sampler.error)

    def test_unexpected_error_is_left(self):
        """k6가 도는 동안 예외로 끝난 감시와 기록은 이유를 남기고, k6가 끝난 뒤의 예외는 남기지 않는다"""
        for sampler in self.samplers():
            with self.subTest(sampler=type(sampler).__name__), mock.patch.object(run.threading, 'Timer'), \
                    mock.patch.object(sampler, '_sample', side_effect=RuntimeError('read failed')):
                sampler._run()
                self.assertIn('read failed', sampler.error)
                sampler.error, sampler.k6.poll.return_value = None, 0
                sampler._run()
                self.assertIsNone(sampler.error)


class LostValueVerdictTest(unittest.TestCase):
    """감시나 기록이 이유를 남긴 반복은 판정하거나 비교에 쓸 수 없어 무효다(부하 측정 명세 4절)."""

    def run_once(self, server_failures=(), lost=None, **errors):
        watched = {'Monitor': {'cpu_max_ratio': 0.1, 'memory_max_mb': 100, 'memory_exceeded': False,
                               'lost': lost or {}},
                   'MemoryRecorder': {'used_memory_max_mb': 100, 'swap_mb': None},
                   'AppWatcher': {'app_died': False, 'listener_lost': False}}
        replaced = {name: mock.Mock(return_value=mock.Mock(error=errors.get(name), **values))
                    for name, values in watched.items()}
        for name in ['require_port_free', 'loadtest_token', 'start_app', 'k6_command', 'k6_environment',
                     'require_started_app_listening', 'judge_summary']:
            replaced[name] = mock.Mock()
        preset = {'seats': 4, 'rows': 1, 'columns': 4, 'r': 1, 'b': 1.2, 'w': 10}
        args = mock.Mock(seat_type='RESERVED', seat_lock='for-update', k6_memory_limit_mb=3072)
        with tempfile.TemporaryDirectory() as out, mock.patch.multiple(
                run, OUT_DIR=out, git_head=mock.Mock(return_value='abc'), git_branch=mock.Mock(return_value='b'),
                git_dirty=mock.Mock(return_value=False), spawn=mock.Mock(return_value=mock.Mock(returncode=0)),
                stop_children=mock.Mock(return_value=1.0), load_json=mock.Mock(return_value=None),
                analyse_raw=mock.Mock(return_value={'server_failures': list(server_failures), 'invalid': []}),
                **replaced):
            return run.run_once(args, preset, 'app.jar', 'baseline', 1)

    def test_lost_value_makes_run_invalid(self):
        """k6 감시, 메모리 기록, 앱 감시 가운데 하나라도 이유를 남기면 무효이고 그 이유를 적는다. 없으면 무효가 아니다"""
        self.assertEqual('ok', self.run_once()['verdict'])
        for name in ['Monitor', 'MemoryRecorder', 'AppWatcher']:
            with self.subTest(name):
                result = self.run_once(**{name: '이유'})
                self.assertEqual('invalid', result['verdict'])
                self.assertEqual(1, len(result['invalid']))
                self.assertIn('(이유)', result['invalid'][0])

    def test_server_failure_without_record_is_not_for_comparison(self):
        """서버 실패를 먼저 보므로 메모리 기록이 빠져도 서버 실패로 남고, 결과 요약에는 비교에 쓰지 않는다고 적는다. 메모리가
        모자랐는지 보는 데 쓰지 않는 k6 CPU만 빠진 것은 상관없다"""
        for missing, usable in [({'MemoryRecorder': '이유'}, False), ({'Monitor': '이유', 'lost': {'k6 메모리': '이유'}}, False),
                                ({'Monitor': '이유', 'lost': {'k6 CPU': '이유'}}, True)]:
            with self.subTest(missing=missing):
                result = self.run_once(server_failures=['서버가 연결을 끊었다'], **missing)
                self.assertEqual('server_failure', result['verdict'])
                self.assertEqual(usable, '상대 비교에 쓴다' in run.comparison_use_line([result]))


class ComparisonUseTest(unittest.TestCase):
    """장비 메모리가 모자랐던 결과는 전략 비교에 쓰지 않는다(부하 측정 명세 4절). 결과 요약만 읽는 사람도 알 수 있게 적는다."""

    def usage(self, *runs):
        return run.comparison_use_line([{'n': n, 'k6_memory_max_mb': resident, 'k6_used_memory_max_mb': used,
                                         'swap_mb': swap} for n, (resident, used, swap) in enumerate(runs, 1)])

    def test_enough_memory_is_for_comparison(self):
        """차이가 300MB, 스왑 증가가 200MB까지면 전략끼리의 상대 비교에 쓴다고 적는다"""
        line = self.usage((290, 270, {'start': 1900, 'end': 1900, 'max': 1900}),
                          (1000, 1300, {'start': 100, 'end': 100, 'max': 300}))
        self.assertIn('전략끼리의 상대 비교에 쓴다', line)
        self.assertNotIn('모자', line)

    def test_shortage_in_one_run_rules_out_comparison(self):
        """한 번이라도 넘으면 모자란 반복을 밝히고 비교와 출발점에 쓰지 않는다고 적는다"""
        enough = (290, 270, {'start': 0, 'end': 0, 'max': 0})
        for short in [(1000, 1301, {'start': 0, 'end': 0, 'max': 0}), (290, 270, {'start': 100, 'end': 100, 'max': 301})]:
            with self.subTest(short=short):
                line = self.usage(enough, short, enough)
                self.assertIn('장비 메모리가 모자랐던 반복이 있어(2)', line)
                self.assertIn('쓰지 않는다', line)
                self.assertNotIn('상대 비교에 쓴다', line)

    def test_unknown_in_server_failure_rules_out_comparison(self):
        """기록이 빠진 서버 실패가 있으면 그 반복을 밝히고 비교와 출발점에 쓰지 않는다고 적는다. 무효인 반복은 결과에 들어가지 않아
        기록이 빠져도 상관없다"""
        for verdict, usable in [('server_failure', False), ('invalid', True)]:
            with self.subTest(verdict):
                line = run.comparison_use_line([{'n': 1, 'verdict': 'server_failure', 'memory_record_error': None},
                                                {'n': 2, 'verdict': verdict, 'memory_record_error': '이유'}])
                self.assertEqual(usable, '상대 비교에 쓴다' in line)
                self.assertEqual(not usable, '모자랐는지 알 수 없는 반복이 있어(2)' in line)

    def test_runs_without_records_keep_sentence(self):
        """메모리를 기록하지 않던 때의 반복은 모자랐다고 보지 않는다"""
        self.assertIn('상대 비교에 쓴다', self.usage((1000, None, None)))
        self.assertIn('상대 비교에 쓴다', run.comparison_use_line([{'n': 1}]))


def fake_prometheus(up, app=2.0, mysql=0.0):
    def value(query, at_ms, deadline=None):
        if 'sum_over_time(up' in query:
            return up
        return mysql if 'job="mysql"' in query else app
    return value


class LoginRetryTest(unittest.TestCase):
    """측정용 로그인은 k6가 다시 시도하는 준비 작업이라, 끝내 실패했을 때만 판정에 넣는다(부하 측정 명세 2.4절, 4절)."""

    def analyse(self, *rows):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, 'raw.csv.gz')
            with run.gzip.open(path, 'wt', newline='') as f:
                writer = run.csv.writer(f)
                writer.writerow(['metric_name', 'timestamp', 'metric_value', 'status', 'error', 'extra_tags'])
                for i, (kind, error) in enumerate(rows):
                    writer.writerow(['http_req_duration', 1000 + i, 5, '0', error, f'kind={kind}'])
            return run.analyse_raw(path)

    def test_login_connection_errors_are_not_server_failure(self):
        """측정용 로그인의 연결이 끊기거나 거부돼도 서버 실패로 세지 않고, k6 쪽 오류로 잘못 세지도 않는다"""
        result = self.analyse(('login', 'read: connection reset by peer'), ('login', 'EOF'),
                              ('login', 'connect: connection refused'))
        self.assertEqual([], result['server_failures'])
        self.assertEqual([], result['invalid'])

    def test_other_requests_are_still_server_failure(self):
        """준비용 공연 조회나 러시 요청의 연결이 끊기거나 거부되면 그대로 서버 실패다"""
        result = self.analyse(('login', 'read: connection reset by peer'), ('warmup', 'read: connection reset by peer'),
                              ('hold', 'EOF'), ('refresh', 'connect: connection refused'))
        self.assertEqual(2, len(result['server_failures']))
        self.assertTrue(any('거부했다(1건' in reason for reason in result['server_failures']))
        self.assertTrue(any('끊었다(2건' in reason for reason in result['server_failures']))

    def test_client_side_login_errors_are_invalid(self):
        """k6 쪽 오류(로컬 포트 고갈 등)는 측정용 로그인에서 나도 무효다"""
        result = self.analyse(('login', "connect: can't assign requested address"))
        self.assertEqual([], result['server_failures'])
        self.assertTrue(any('k6 쪽 오류' in reason for reason in result['invalid']))

    def judge(self, **counts):
        result = new_run()
        summary = {'metrics': {name.replace('step_', 'session_steps{step:') + ('}' if name.startswith('step_') else ''):
                               {'values': {'count': count}} for name, count in counts.items()}}
        run.judge_invalid(result, summary)
        return result

    def test_retried_login_is_recorded_only(self):
        """다시 시도해 모두 로그인했으면 횟수만 남기고 무효로 보지 않는다"""
        result = self.judge(step_arrived=6, login_retries=3)
        self.assertEqual(3, result['login_retries'])
        self.assertEqual([], result['invalid'])

    def test_login_that_never_succeeds_is_invalid(self):
        """러시 10초 전까지 다시 시도해도 실패한 로그인이 있으면 무효다"""
        result = self.judge(step_arrived=5, step_login_failed=1, login_retries=9)
        self.assertEqual(['측정용 로그인 1건이 실패했다(측정 준비 실패)'], result['invalid'])

    def test_old_summary_without_retries(self):
        """다시 시도한 횟수를 세지 않던 예전 요약은 None으로 남긴다"""
        self.assertIsNone(self.judge(step_arrived=6)['login_retries'])


class PhaseLengthTest(unittest.TestCase):
    """구간 길이는 k6 스크립트와 run.py에 따로 있다. 한쪽만 바뀌면 결과에 남긴 대시보드 주소가 다른 구간을 연다."""

    def test_same_as_k6_script(self):
        """준비 구간과 소진 뒤 구간의 길이가 k6 스크립트와 같다"""
        with open(run.SCRIPT, encoding='utf-8') as f:
            seconds = dict(re.findall(r'^const (SETTLE|WARMUP|AFTER)_SECONDS = (\d+);$', f.read(), re.MULTILINE))
        self.assertEqual(run.PREPARE_SECONDS, int(seconds['SETTLE']) + int(seconds['WARMUP']))
        self.assertEqual(run.AFTER_SECONDS, int(seconds['AFTER']))

    def test_dashboard_covers_whole_run(self):
        """대시보드 주소는 준비 구간 시작(러시 2분 전)부터 측정 끝(러시가 끝나고 3분 뒤)까지를 연다"""
        result = {}
        with mock.patch.object(run, 'collect_rush_peaks', return_value=({}, None)):
            run.record_rush_window(result, 1_000_000, 1_010_000, 10)
        self.assertTrue(result['dashboard_url'].endswith('from=880000&to=1190000'), result['dashboard_url'])


class RushPeaksTest(unittest.TestCase):
    """러시 구간 서버 지표는 러시 안에서 수집된 샘플로 세고, 재지 못하면 이유를 남긴다."""

    def peaks(self, prometheus, ready=True):
        with mock.patch.object(run, 'prometheus_ready', return_value=ready), \
                mock.patch.object(run, 'prometheus_value', side_effect=prometheus):
            return run.rush_peaks(61_000, 10)

    def test_prometheus_unreachable(self):
        """Prometheus에 연결하지 못하면 값 없이 이유만 남긴다"""
        peaks, missing = self.peaks(fake_prometheus(10.0), ready=False)
        self.assertIsNone(peaks)
        self.assertIn('Prometheus에 연결하지 못했다', missing)

    def test_scrape_count_query_failed(self):
        """수집 횟수를 조회하지 못하면 앱 수집 실패와 구분해 조회 실패로 남긴다"""
        peaks, missing = self.peaks(fake_prometheus(None))
        self.assertIsNone(peaks)
        self.assertIn('조회하지 못했다', missing)

    def test_never_scraped(self):
        """러시 동안 한 번도 긁지 못하면 앱 수집 실패로 남긴다"""
        peaks, missing = self.peaks(fake_prometheus(0.0))
        self.assertIsNone(peaks)
        self.assertIn('한 번도 긁지 못했다', missing)

    def test_partial_and_full_collection(self):
        """수집 성공이 기대 횟수의 90%보다 적을 때만 부분 수집이고, 기대보다 많으면 기대 횟수로 자른다"""
        for scraped, expected_success, partial in [(5.0, 5, True), (8.0, 8, True), (9.0, 9, False),
                                                   (10.0, 10, False), (11.0, 10, False)]:
            with self.subTest(scraped=scraped):
                peaks, missing = self.peaks(fake_prometheus(scraped))
                self.assertIsNone(missing)
                self.assertEqual((expected_success, 10), run.scrape_coverage(peaks))
                self.assertEqual(partial, run.partial_collection(peaks))

    def test_app_metrics_all_failed_despite_mysql_values(self):
        """앱 지표가 모두 비면 MySQL 값이 있어도 수집하지 못한 반복이다"""
        peaks, missing = self.peaks(fake_prometheus(10.0, app=None, mysql=0.0))
        self.assertIsNone(peaks)
        self.assertIn('앱 지표를 하나도 조회하지 못했다', missing)

    def test_deadline_exceeded(self):
        """지표 조회가 마감 시각을 넘기면 남은 조회를 그만두고 시간 초과를 이유로 남긴다"""
        clock = iter([0.0, 1.0, 1.0] + [run.COLLECTION_DEADLINE_SECONDS + 1.0] * 50)
        with mock.patch.object(run.time, 'monotonic', side_effect=lambda: next(clock)):
            peaks, missing = self.peaks(fake_prometheus(10.0))
        self.assertIsNone(peaks)
        self.assertIn('초 안에 끝나지 않았다', missing)

    def test_unexpected_exception_does_not_stop_measurement(self):
        """지표를 재다 예상하지 못한 예외가 나도 러시 시각은 남고 예외 이름을 이유로 남긴다"""
        result = {'n': 1}
        with mock.patch.object(run, 'prometheus_ready', return_value=True), \
                mock.patch.object(run, 'prometheus_value', side_effect=RecursionError):
            run.record_rush_window(result, 1_000, 11_000, 10)
        self.assertIsNone(result['server_peaks'])
        self.assertIn('RecursionError', result['server_peaks_missing'])
        self.assertIn('rush_start', result)
        self.assertNotIn('dashboard_url', result)

    def test_stuck_collection_is_abandoned(self):
        """지표 조회가 멈춰 있어도 마감에 여유를 더한 시간 안에 이유를 남기고 측정으로 돌아온다"""
        import threading
        release = threading.Event()
        result = {'n': 1}
        with mock.patch.object(run, 'COLLECTION_DEADLINE_SECONDS', 0.1), \
                mock.patch.object(run, 'COLLECTION_GRACE_SECONDS', 0.1), \
                mock.patch.object(run, 'rush_peaks', side_effect=lambda *a: release.wait(5)):
            run.record_rush_window(result, 1_000, 11_000, 10)
        release.set()
        self.assertIsNone(result['server_peaks'])
        self.assertIn('기다리지 않았다', result['server_peaks_missing'])
        self.assertIn('rush_start', result)

    def test_zero_values_are_measurements(self):
        """0은 실패가 아니라 측정값이다"""
        peaks, missing = self.peaks(fake_prometheus(10.0, app=0.0, mysql=0.0))
        self.assertIsNone(missing)
        self.assertEqual(0.0, peaks['pool_pending'])


class FakeResponse:
    def __init__(self, body=b'', error=None):
        self.body, self.error = body, error

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self, size=-1):
        if self.error:
            raise self.error
        chunk, self.body = (self.body, b'') if size < 0 else (self.body[:size], self.body[size:])
        return chunk

    read1 = read


class TricklingResponse(FakeResponse):
    """한 번 읽을 때마다 1바이트만 주고 시간이 흐르는 응답"""

    def __init__(self, clock):
        super().__init__(b'{' * 1000)
        self.clock = clock

    def read1(self, size=-1):
        self.clock['now'] += 4.0
        return super().read(1)

    def read(self, size=-1):
        chunk = super().read(size)
        self.clock['now'] += 4.0 * len(chunk)
        return chunk


def query_body(result):
    return json.dumps({'data': {'result': result}}).encode()


class PrometheusValueTest(unittest.TestCase):
    """Prometheus 응답이 끊기거나 이상해도 예외 없이 조회 실패(None)로 넘어간다."""

    def value(self, response):
        with mock.patch.object(run.urllib.request, 'urlopen', return_value=response):
            return run.prometheus_value('q', 0)

    def test_unusable_responses_become_none(self):
        """끊긴 응답, 빈 결과, null·빈·문자 값, 무한대와 NaN, float로 바꿀 수 없는 아주 큰 정수, 1MB를 넘는 응답은 None이다"""
        cases = {
            'IncompleteRead': FakeResponse(error=http.client.IncompleteRead(b'{"da')),
            '빈 결과': FakeResponse(query_body([])),
            '결과가 객체': FakeResponse(query_body({'x': 1})),
            'value가 null': FakeResponse(query_body([{'value': None}])),
            'value가 비었음': FakeResponse(query_body([{'value': []}])),
            '값이 문자': FakeResponse(query_body([{'value': [1, 'abc']}])),
            '+Inf': FakeResponse(query_body([{'value': [1, '+Inf']}])),
            '-Inf': FakeResponse(query_body([{'value': [1, '-Inf']}])),
            'NaN': FakeResponse(query_body([{'value': [1, 'NaN']}])),
            '아주 큰 정수': FakeResponse(json.dumps({'data': {'result': [{'value': [1, 10 ** 400]}]}}).encode()),
            '1MB를 넘는 응답': FakeResponse(b' ' * (run.MAX_PROMETHEUS_RESPONSE_BYTES + 1) + query_body([{'value': [1, '1']}])),
        }
        for name, response in cases.items():
            with self.subTest(name):
                self.assertIsNone(self.value(response))

    def test_trickling_response_stops_at_deadline(self):
        """조금씩 흘려보내는 응답도 한 번 읽을 때마다 마감을 확인해 마감 뒤 곧 조회 실패가 된다"""
        clock = {'now': 0.0}
        response = TricklingResponse(clock)
        with mock.patch.object(run.urllib.request, 'urlopen', return_value=response), \
                mock.patch.object(run.time, 'monotonic', side_effect=lambda: clock['now']):
            self.assertIsNone(run.prometheus_value('q', 0, deadline=10.0))
        self.assertLessEqual(clock['now'], 14.0)

    def test_finite_numbers_are_kept(self):
        """0과 유한한 숫자는 소수 첫째 자리로 남긴다"""
        self.assertEqual(0.0, self.value(FakeResponse(query_body([{'value': [1, '0']}]))))
        self.assertEqual(3.1, self.value(FakeResponse(query_body([{'value': [1, '3.14']}]))))

    def test_connection_reset_while_checking_ready(self):
        """준비 상태 확인 중 연결이 끊기면 연결 실패로 본다"""
        with mock.patch.object(run.urllib.request, 'urlopen', side_effect=http.client.RemoteDisconnected('x')):
            self.assertFalse(run.prometheus_ready())


class RushLinesTest(unittest.TestCase):
    """결과 요약은 지표를 재지 못한 반복도 러시 시각과 이유를 남긴다."""

    def peaks(self, success):
        values = {key: 1.0 for key, _, _ in run.RUSH_PEAKS}
        return dict(values, scrape_success=success, scrape_expected=10)

    def test_rush_times_listed_for_every_run(self):
        """수집, 부분 수집, 연결 실패, 러시 시각 없음이 섞여도 모든 반복이 러시 표에 나온다"""
        runs = [{'n': 1, 'rush_start': 'a', 'rush_end': 'b', 'server_peaks': self.peaks(10), 'dashboard_url': 'u1'},
                {'n': 2, 'rush_start': 'c', 'rush_end': 'd', 'server_peaks': self.peaks(5), 'dashboard_url': 'u2'},
                {'n': 3, 'rush_start': 'e', 'rush_end': 'f', 'server_peaks': None,
                 'server_peaks_missing': 'Prometheus에 연결하지 못했다'},
                {'n': 4, 'server_peaks': None}]
        text = '\n'.join(run.rush_peak_lines(runs))
        self.assertIn('| 1 | a ~ b | 수집(10/10) |', text)
        self.assertIn('| 2 | c ~ d | 부분 수집(5/10) |', text)
        self.assertIn('| 3 | e ~ f | 재지 못함: Prometheus에 연결하지 못했다 |', text)
        self.assertIn('| 4 | -(k6 요약에 러시 시각이 없다) |', text)
        self.assertIn('반복 2(부분 수집)', text)
        self.assertIn('부분 수집): 반복 2', run.metrics_collection_text(runs))

    def test_rush_table_kept_when_no_run_collected(self):
        """모든 반복이 수집에 실패해도 러시 시각 표는 남고 지표 표만 빠진다"""
        runs = [{'n': 1, 'rush_start': 'a', 'rush_end': 'b', 'server_peaks': None,
                 'server_peaks_missing': 'Prometheus에 연결하지 못했다'}]
        text = '\n'.join(run.rush_peak_lines(runs))
        self.assertIn('| 1 | a ~ b | 재지 못함', text)
        self.assertNotIn('## 러시 구간 서버 지표', text)
        self.assertTrue(run.metrics_collection_text(runs).startswith('수집하지 못함'))


if __name__ == '__main__':
    unittest.main()
