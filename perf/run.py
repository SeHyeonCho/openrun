"""부하 측정 한 번(또는 반복)을 처음부터 끝까지 실행하고 판정·집계한다. 표준 라이브러리만 쓴다.

순서(부하 측정 명세 2.3절): 앱을 측정 전용 프로필로 새로 띄운다 → k6(perf/k6/hold-session.js)가 측정 데이터를
준비하고 부하를 넣는다 → 측정 끝 뒤 앱에 종료 신호를 보내 정상 종료를 기다린다 → 앱이 끝난 시각(집계 시각)에
DB로 세 불변식(확정 중복, 선점 중첩, 1인 한도 초과)과 매진 시간을 센다 → 서버 실패·무효를 판정하고(4절)
결과를 남긴다(7절).

예: python3 perf/run.py --scenario baseline --seat-type RESERVED --repeat 3
"""
import argparse
import contextlib
import csv
import ctypes
import datetime as dt
import glob
import gzip
import http.client
import json
import math
import os
import platform
import re
import resource
import secrets
import signal
import statistics
import subprocess
import sys
import threading
import time
import zlib
import urllib.error
import urllib.parse
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPT = os.path.join(ROOT, 'perf', 'k6', 'hold-session.js')
OUT_DIR = os.path.join(ROOT, 'perf', 'out')
RESULTS_DIR = os.path.join(ROOT, 'docs', 'perf', 'results')
# 앱을 이 주소에만 열고 k6도 이 주소로 붙는다. 모든 주소에 열면 다른 프로세스가 SO_REUSEADDR로 127.0.0.1:8080을
# 따로 잡아 키를 담은 연결을 받을 수 있다
APP_ADDRESS = '127.0.0.1'
BASE_URL = f'http://{APP_ADDRESS}:8080'
PROMETHEUS_URL = 'http://localhost:9090'
GRAFANA_DASHBOARD_URL = 'http://localhost:3000/d/openrun-load'
# perf/k6/hold-session.js의 구간 길이. 준비 구간은 SETTLE_SECONDS와 WARMUP_SECONDS를 더한 값이다
PREPARE_SECONDS = 120
AFTER_SECONDS = 180
MYSQL_CONTAINER = 'openrun-mysql'
# 좌석 종류마다 고를 수 있는 좌석 잠금 방식(부하 측정 명세 2.1절). 앱 설정값: (결과 파일 이름 끝, 결과 요약 제목)
SEAT_LOCKS = {
    'RESERVED': {
        'for-update': ('current', '좌석 ID 순 FOR UPDATE'),
        'none': ('none', '방어 없음'),
        'conditional-update': ('conditional-update', '조건부 UPDATE'),
        'optimistic': ('optimistic', '낙관적 락'),
    },
    'GENERAL': {
        'skip-locked': ('current', 'FOR UPDATE SKIP LOCKED'),
        'conditional-update': ('conditional-update', '조건부 UPDATE'),
    },
}
DEFAULT_SEAT_LOCKS = {'RESERVED': 'for-update', 'GENERAL': 'skip-locked'}
SEAT_LOCK_PROPERTIES = {'RESERVED': 'openrun.seat-lock.reserved', 'GENERAL': 'openrun.seat-lock.general'}
UNJUDGED_SEAT_LOCK = 'none'
SHUTDOWN_LIMIT_SECONDS = 60
JAVA_MAJOR = 21
JVM_OPTIONS = []
POOL_SIZE = 10
TOMCAT_THREADS = 200
# 앱 기본 설정(application.yml)과 같은 값을 명시해 넘겨, 측정 조건을 측정 도구가 정하고 결과에 남긴다
CONNECTION_TIMEOUT_MS = 2000
LOCK_WAIT_SECONDS = 2
NO_RESPONSE_SECONDS = 30
REQUEST_TIMEOUT_MS = 10_000  # perf/k6/hold-session.js의 REQUEST_TIMEOUT
MEASURED_GROUPS = ['read', 'hold', 'write']
SERVER_CLOSED_ERRORS = ['connection reset by peer', 'broken pipe', 'eof']
K6_CPU_LIMIT = 0.8
# k6 메모리 상한의 기본값은 장비 메모리에 이 비율을 곱한 값이다(8GB 장비에서 3,072MB). 나머지는 앱, MySQL, 운영체제가 쓴다
K6_MEMORY_SHARE = 3 / 8
K6_MEMORY_LIMIT_WHEN_UNKNOWN_MB = 3072
REFRESH_KINDS = ['entry_me', 'entry_performance', 'entry_seats', 'entry_availability', 'refresh', 'reread', 'poll',
                 'order']
KINDS = ['login', 'warmup'] + REFRESH_KINDS + ['hold', 'confirm', 'cancel']
MEASURED_KINDS = REFRESH_KINDS + ['hold', 'confirm', 'cancel']
# 응답 시간 표에서 선점을 보낸 구간과 결과로 나눈 줄의 이름과 k6 태그. 5xx와 응답 없음은 어느 줄에도 들지 않는다
HOLD_PARTS = {f'hold({phase_name}, {result})': f'kind:hold,phase:{phase},status:{status}'
              for phase, phase_name in [('rush', '러시'), ('after', '소진 뒤')]
              for status, result in [('201', '성공'), ('409', '거절')]}

# 러시 구간(W초)의 서버 지표. {w}는 러시 길이다. Prometheus가 켜져 있을 때만 잰다(perf/metrics).
# 타이머의 _max는 러시 전 몇 분의 최댓값까지 남기므로 쓰지 않고, 러시 안에서 늘어난 히스토그램·합계로 센다
APP = 'job="openrun"'
SCRAPE_SECONDS = 1  # perf/metrics/prometheus.yml의 scrape_interval
FULL_COVERAGE = 0.9
# 지표 수집은 선택 기능이라 어떤 이유로 실패해도 측정과 판정 저장을 멈추지 않는다. 응답 크기와 조회 시간에 상한을 둔다
MAX_PROMETHEUS_RESPONSE_BYTES = 1_000_000
COLLECTION_DEADLINE_SECONDS = 60
COLLECTION_GRACE_SECONDS = 5
RUSH_PEAKS = [
    ('pool_active', '커넥션 풀 사용 중 최대(10개 중)', f'max(max_over_time(hikaricp_connections_active{{{APP}}}[{{w}}s]))'),
    ('pool_pending', '커넥션 풀 연결을 기다린 요청 최대', f'max(max_over_time(hikaricp_connections_pending{{{APP}}}[{{w}}s]))'),
    ('pool_acquire_p99_ms', '연결 획득 시간 p99(ms)',
     f'histogram_quantile(0.99, sum by (le) (increase(hikaricp_connections_acquire_seconds_bucket{{{APP}}}[{{w}}s]))) * 1000'),
    ('pool_timeouts', '연결 획득 시간 초과(건, 근삿값)',
     f'sum(increase(hikaricp_connections_timeout_total{{{APP}}}[{{w}}s]))'),
    ('tomcat_busy', 'Tomcat 사용 중 스레드 최대(200개 중)', f'max(max_over_time(tomcat_threads_busy_threads{{{APP}}}[{{w}}s]))'),
    ('tomcat_connections', 'Tomcat 열린 연결 최대(8,192개 중)',
     f'max(max_over_time(tomcat_connections_current_connections{{{APP}}}[{{w}}s]))'),
    ('app_cpu', '앱 프로세스 CPU 최대(%)', f'max(max_over_time(process_cpu_usage{{{APP}}}[{{w}}s])) * 100'),
    ('system_cpu', '장비 전체 CPU 최대(%)', f'max(max_over_time(system_cpu_usage{{{APP}}}[{{w}}s])) * 100'),
    ('gc_pause_total_ms', 'GC 멈춤 합계(ms)', f'sum(increase(jvm_gc_pause_seconds_sum{{{APP}}}[{{w}}s])) * 1000'),
    ('mysql_threads_running', 'MySQL 실행 중 스레드 최대',
     'max(max_over_time(mysql_global_status_threads_running{job="mysql"}[{w}s]))'),
    ('mysql_lock_waiting', 'MySQL 기다리는 행 잠금 최대',
     'max(max_over_time(mysql_global_status_innodb_row_lock_current_waits{job="mysql"}[{w}s]))'),
    ('mysql_lock_waits', 'MySQL 새 행 잠금 대기(건, 근삿값)',
     'sum(increase(mysql_global_status_innodb_row_lock_waits{job="mysql"}[{w}s]))'),
]
# increase는 구간 끝까지 늘려 계산해 정수 카운터도 소수가 나온다. 건수는 반올림해 적고 근삿값이라고 밝힌다
COUNT_PEAK_KEYS = {'pool_timeouts', 'mysql_lock_waits'}
APP_PEAK_KEYS = [key for key, _, query in RUSH_PEAKS if APP in query]

# 부하 측정 명세 1.2절·2.2절의 시나리오 값. b(세션 배수)는 스트레스 부하에서 5/3이다
PRESETS = {
    'baseline': {'seats': 300, 'rows': 15, 'columns': 20, 'r': 1, 'b': 1.2, 'w': 60},
    'stress': {'seats': 500, 'rows': 20, 'columns': 25, 'r': 10, 'b': 5 / 3, 'w': 10},
    'boundary': {'seats': 300, 'rows': 15, 'columns': 20, 'r': None, 'b': 1.2, 'w': 60},
    'sensitivity': {'seats': 300, 'rows': 15, 'columns': 20, 'r': None, 'b': 1.2, 'w': None},
}


def handled_signals(signums):
    """실행할 때 무시하도록 둔 신호(nohup의 SIGHUP, 백그라운드 실행의 SIGINT)는 빼, 측정 도구도 그대로 무시하게 한다."""
    return [signum for signum in signums if signal.getsignal(signum) is not signal.SIG_IGN]


def install_signal_handlers():
    """측정 도구가 SIGTERM·SIGHUP으로 끝나도 run_once의 finally가 k6와 앱을 끄게, 신호를 예외로 바꾼다.
    SIGKILL처럼 잡을 수 없는 종료에서는 k6와 앱이 남을 수 있다."""
    def stop(signum, frame):
        sys.exit(f'종료 신호({signal.Signals(signum).name})를 받아 k6와 앱을 정리하고 멈춘다')
    for signum in handled_signals((signal.SIGTERM, signal.SIGHUP)):
        signal.signal(signum, stop)


DEFERRED_SIGNALS = (signal.SIGTERM, signal.SIGHUP, signal.SIGINT)


@contextlib.contextmanager
def signals_deferred():
    """이 구간에서 받은 종료 신호(Ctrl+C 포함)는 기록만 해 두고, 구간을 마친 뒤 멈춘다. 자식을 띄워 정리 목록에 담을 때와
    k6·앱을 정리할 때 쓴다. 그 도중 신호가 예외로 바뀌면 접근 키를 가진 자식을 정리 코드가 모르거나 끄기 전에 빠져나간다."""
    received = []

    def defer(signum, frame):
        received.append(signum)

    previous = {signum: signal.signal(signum, defer) for signum in handled_signals(DEFERRED_SIGNALS)}
    try:
        yield
    finally:
        for signum, handler in previous.items():
            signal.signal(signum, handler if handler is not None else signal.SIG_DFL)
    if received:
        sys.exit(f'종료 신호({signal.Signals(received[0]).name})를 받아, 하던 일을 마치고 멈춘다')


def spawn(children, name, command, **kwargs):
    """자식 프로세스를 띄워 run_once의 정리 목록(children)에 담는다. 띄우는 중이나 담기 전에 받은 종료 신호는 담은 뒤에
    처리해, 키를 받은 자식이 정리 범위 밖에 남지 않게 한다."""
    with signals_deferred():
        children[name] = subprocess.Popen(command, **kwargs)
    return children[name]


def main():
    install_signal_handlers()
    args = parse_args()
    raise_open_file_limit()
    preset = dict(PRESETS[args.scenario])
    if args.r is not None:
        preset['r'] = args.r
    if args.w is not None:
        preset['w'] = args.w
    if args.rows is not None:
        preset['rows'], preset['columns'] = args.rows, args.columns
        preset['seats'] = args.rows * args.columns
    if args.seats is not None:
        preset['seats'] = args.seats
    if args.buyers is not None:
        preset['buyers_override'] = args.buyers
    if preset['r'] is None or preset['w'] is None:
        sys.exit('경계 탐색은 --r, 민감도는 --r와 --w가 필요하다')
    require_java()
    require_mysql()
    env = environment() if args.record else None
    jar = build_jar()
    label = args.label or f'{args.scenario}-r{preset["r"]}-w{preset["w"]}'
    runs = []
    for n in range(1, args.repeat + 1):
        print(f'== {label} {args.seat_type} {n}/{args.repeat}', flush=True)
        runs.append(run_once(args, preset, jar, label, n))
    if args.record:
        write_results(args, preset, label, runs, env)
    print(json.dumps([summary_line(run) for run in runs], ensure_ascii=False, indent=2))


def parse_args(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument('--scenario', choices=PRESETS.keys(), required=True)
    parser.add_argument('--seat-type', choices=['RESERVED', 'GENERAL'], required=True)
    parser.add_argument('--seat-lock', help='좌석 잠금 방식. 정하지 않으면 지금 방식이다. '
                        + ', '.join(f'{seat_type}: {"·".join(locks)}' for seat_type, locks in SEAT_LOCKS.items()))
    parser.add_argument('--repeat', type=int, default=1)
    parser.add_argument('--r', type=float)
    parser.add_argument('--w', type=int)
    parser.add_argument('--rows', type=int, help='작은 값으로 흐름을 확인할 때만 쓴다')
    parser.add_argument('--columns', type=int)
    parser.add_argument('--seats', type=int)
    parser.add_argument('--buyers', type=int, help='작은 값으로 흐름을 확인할 때만 쓴다')
    parser.add_argument('--label', help='결과 파일 이름에 쓸 시나리오 이름')
    parser.add_argument('--record', action='store_true', help='docs/perf/results/에 결과를 남긴다')
    parser.add_argument('--management-address', default='127.0.0.1',
                        help='서버 지표를 내보내는 관리 포트 8081을 열 주소. Linux에서는 Docker 브리지 주소(예: 172.17.0.1)')
    parser.add_argument('--k6-memory-limit-mb', type=int, default=default_k6_memory_limit_mb(),
                        help='k6 메모리가 이 값을 넘으면 k6를 멈추고 무효로 기록한다(장비가 스왑에 빠지지 않게). '
                             f'기본값은 장비 메모리의 3/8이고, 크기를 읽지 못하면 {K6_MEMORY_LIMIT_WHEN_UNKNOWN_MB}을 쓴다')
    args = parser.parse_args(argv)
    args.seat_lock = args.seat_lock or DEFAULT_SEAT_LOCKS[args.seat_type]
    if args.seat_lock not in SEAT_LOCKS[args.seat_type]:
        parser.error(f'{args.seat_type}에서 고를 수 있는 좌석 잠금 방식: {", ".join(SEAT_LOCKS[args.seat_type])}')
    return args


def default_k6_memory_limit_mb():
    memory = memory_bytes()
    return K6_MEMORY_LIMIT_WHEN_UNKNOWN_MB if memory is None else int(memory * K6_MEMORY_SHARE / 1024 ** 2)


def raise_open_file_limit():
    soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
    target = 65536 if hard == resource.RLIM_INFINITY else min(65536, hard)
    if soft < target:
        resource.setrlimit(resource.RLIMIT_NOFILE, (target, hard))


def java_command():
    home = os.environ.get('JAVA_HOME')
    return os.path.join(home, 'bin', 'java') if home else 'java'


def require_java():
    try:
        out = subprocess.run([java_command(), '-version'], capture_output=True, text=True).stderr
    except OSError:
        out = ''
    match = re.search(r'version "(\d+)(?:\.(\d+))?', out)
    major = None
    if match:
        major = int(match.group(2)) if match.group(1) == '1' and match.group(2) else int(match.group(1))
    if major != JAVA_MAJOR:
        sys.exit(f'앱을 Java {JAVA_MAJOR}로 띄워야 한다(지금 {java_command()}: {major or "확인 못 함"}). '
                 f'JAVA_HOME을 Java {JAVA_MAJOR}로 두고 다시 실행한다')


def require_mysql():
    running = subprocess.run(['docker', 'compose', 'ps', '--services', '--status', 'running'], cwd=ROOT,
                             capture_output=True, text=True).stdout.split()
    if 'mysql' not in running:
        sys.exit('MySQL이 꺼져 있다. docker compose up -d로 띄운 뒤 다시 실행한다')


def require_port_free():
    for port in [8080, 8081]:
        pids = listening_pids(port)
        if pids:
            sys.exit(f'{port} 포트를 다른 프로세스(PID {", ".join(map(str, sorted(pids)))})가 쓰고 있다. '
                     '그 프로세스를 직접 정리한 뒤 다시 실행한다')


def build_jar():
    """bootJar가 만든 실행 jar. 여럿이거나 없으면 어느 코드를 재는지 정할 수 없어 고르지 않고 멈춘다."""
    subprocess.run(['./gradlew', 'bootJar', '-q'], cwd=ROOT, check=True)
    jars = [j for j in glob.glob(os.path.join(ROOT, 'build', 'libs', '*.jar')) if not j.endswith('-plain.jar')]
    if len(jars) != 1:
        found = ', '.join(os.path.basename(j) for j in jars) or '없음'
        sys.exit(f'build/libs의 실행 jar를 하나로 정할 수 없다({found}). ./gradlew clean bootJar 뒤 다시 실행한다')
    return jars[0]


def run_once(args, preset, jar, label, n):
    run_id = f'{dt.datetime.now().strftime("%Y%m%d-%H%M%S")}-{label}-{args.seat_type.lower()}-{n}'
    run_dir = os.path.join(OUT_DIR, run_id)
    os.makedirs(run_dir, exist_ok=True)
    buyers = preset.get('buyers_override') or round(preset['seats'] * preset['r'])
    sessions = round(preset['seats'] * preset['r'] * preset['b'])
    if preset.get('buyers_override'):
        sessions = max(buyers, round(buyers * preset['b']))
    run = {'id': run_id, 'n': n, 'started_at': iso_now(), 'seat_lock': args.seat_lock,
           'commit': git_head(), 'branch': git_branch(),
           'dirty': git_dirty(), 'seats': preset['seats'],
           'rows': preset['rows'], 'columns': preset['columns'], 'r': preset['r'], 'b': preset['b'],
           'w': preset['w'], 'buyers': buyers, 'sessions': sessions, 'k6_memory_limit_mb': args.k6_memory_limit_mb,
           'server_failures': [], 'invalid': []}

    require_port_free()
    token = loadtest_token()
    # 앱과 k6는 띄우는 순간 이 목록에 담겨, 그 뒤 어디서 예외·중단이 나도 finally가 끈다
    children = {}
    try:
        app = start_app(children, jar, run_dir, args.management_address, token, args.seat_type, args.seat_lock)
        k6_cmd = k6_command(run_dir, args.seat_type, preset, buyers, sessions)
        with open(os.path.join(run_dir, 'k6.log'), 'w') as k6_log:
            # 준비 확인 뒤 k6를 띄우기까지의 틈을 줄이려고 띄우기 직전에 다시 보고, 감시는 띄우자마자 시작한다
            require_started_app_listening(app)
            k6 = spawn(children, 'k6', k6_cmd, cwd=ROOT, stdout=k6_log, stderr=subprocess.STDOUT,
                       env=k6_environment(token))
            watcher = AppWatcher(k6, app)
            watcher.start()
            monitor = Monitor(k6, args.k6_memory_limit_mb)
            monitor.start()
            recorder = MemoryRecorder(k6, monitor, os.path.join(run_dir, 'k6-memory.tsv'))
            recorder.start()
            k6.wait()
            k6_ended = time.monotonic()
            monitor.stop(k6_ended)
            recorder.stop(k6_ended)
            watcher.stop()
        run['k6_exit_code'] = k6.returncode
        run['k6_cpu_max_ratio'] = monitor.cpu_max_ratio
        run['k6_memory_max_mb'] = monitor.memory_max_mb
        run['k6_used_memory_max_mb'] = recorder.used_memory_max_mb
        run['swap_mb'] = recorder.swap_mb
        # 장비 메모리가 모자랐는지 보는 세 값(short_of_memory) 가운데 하나라도 끝까지 얻지 못한 이유
        run['memory_record_error'] = recorder.error or monitor.lost.get('k6 메모리')
        if monitor.memory_exceeded:
            run['invalid'].append(f'k6 메모리가 {args.k6_memory_limit_mb}MB를 넘어 k6를 멈췄다(부하 발생기 한계)')
        if monitor.error:
            run['invalid'].append(f'k6 CPU·메모리를 읽지 못해 부하 발생기 한계를 판정할 수 없다({monitor.error})')
        if recorder.error:
            run['invalid'].append(f'k6가 쓴 메모리와 장비 스왑을 기록하지 못해 비교에 쓸 수 있는 결과인지 알 수 없다({recorder.error})')
        if watcher.app_died:
            run['server_failures'].append('측정 중 앱 프로세스가 종료됐다(확인한 뒤 k6도 멈췄다)')
        if watcher.listener_lost:
            run['server_failures'].append('측정 중 앱이 8080을 더 듣지 않았다(확인한 뒤 k6도 멈췄다)')
        if watcher.error:
            run['invalid'].append(f'앱 감시가 끝까지 돌지 못했다({watcher.error})')
    finally:
        shutdown_seconds = stop_children(children)
    run['aggregated_at'] = iso_now()
    run['shutdown_seconds'] = shutdown_seconds
    if shutdown_seconds is None:
        run['server_failures'].append(f'측정 끝 뒤 앱 정상 종료가 {SHUTDOWN_LIMIT_SECONDS}초 안에 끝나지 않았다')

    summary = load_json(os.path.join(run_dir, 'summary.json'))
    run['metrics'] = metrics_of(summary, preset['w']) if summary else None
    raw = analyse_raw(os.path.join(run_dir, 'raw.csv.gz'))
    run['timeouts_by_kind'] = raw.get('timeouts_by_kind')
    run['server_failures'] += raw['server_failures']
    run['invalid'] += raw['invalid']
    judge_summary(run, summary, preset)
    if run['k6_exit_code'] != 0:
        run['invalid'].append(f'k6가 종료 코드 {run["k6_exit_code"]}로 끝났다')
    run['verdict'] = final_verdict(run)
    with open(os.path.join(run_dir, 'run.json'), 'w') as f:
        json.dump(run, f, ensure_ascii=False, indent=2)
    return run


def judge_summary(run, summary, preset):
    """k6 요약으로 무효를 판정하고 세 불변식·매진 시간·러시 구간을 센다. 측정 데이터 준비 결과(공연 ID)와
    러시 시각은 따로 본다. 어느 하나라도 없으면 측정 준비가 명세대로 되지 않은 것이라 무효다."""
    if not summary:
        run['invalid'].append('k6 요약이 없거나 읽지 못했다(k6가 끝까지 돌지 못했다)')
        return
    judge_invalid(run, summary)
    setup = summary.get('setup_data') or {}
    showtime_id = (setup.get('dataset') or {}).get('showtimeId')
    has_rush = bool(setup.get('rushStart') and setup.get('rushEnd'))
    if showtime_id:
        run['showtime_id'] = showtime_id
        run['confirmed_duplicates'] = confirmed_duplicates(showtime_id)
        try:
            run['hold_overlaps'], run['buyers_over_limit'], save_error = invariant_counts(
                showtime_id, run['aggregated_at'], os.path.join(OUT_DIR, run['id']))
            if save_error:
                # 건수는 믿을 수 있지만 다시 셀 근거가 없어 판정에는 쓰지 않는다. 위반이 있으면 그래도 남는다
                run['invalid'].append(f'센 주문·좌석 행을 파일로 남기지 못했다({type(save_error).__name__}). '
                                      '건수는 센 대로 남긴다')
        except Exception as e:
            # 세거나 센 행을 남기지 못해도 이미 얻은 결과와 다음 반복은 지킨다. 판정할 수 없으니 이 반복은 무효다
            run['hold_overlaps'] = run['buyers_over_limit'] = None
            run['invalid'].append(f'선점 중첩·1인 한도를 세지 못했다({type(e).__name__})')
        if has_rush:
            run['sold_out_seconds'] = sold_out_seconds(showtime_id, preset['seats'], setup['rushStart'],
                                                       run['aggregated_at'])
    else:
        run['invalid'].append('k6 요약에 측정 데이터 준비 결과(공연 ID)가 없어 불변식을 세지 못했다(측정 데이터 준비 실패)')
    if has_rush:
        record_rush_window(run, setup['rushStart'], setup['rushEnd'], preset['w'])
    else:
        run['invalid'].append('k6 요약에 러시 시각이 없다(측정 데이터 준비 실패)')


def final_verdict(run):
    return 'server_failure' if run['server_failures'] else 'invalid' if run['invalid'] else 'ok'


def record_rush_window(run, rush_start_ms, rush_end_ms, rush_seconds):
    run['rush_start'] = local_iso(rush_start_ms)
    run['rush_end'] = local_iso(rush_end_ms)
    run['server_peaks'], missing = collect_rush_peaks(rush_end_ms, rush_seconds)
    if missing:
        run['server_peaks_missing'] = missing
    if run['server_peaks'] is not None:
        start = rush_start_ms - PREPARE_SECONDS * 1000
        end = rush_end_ms + AFTER_SECONDS * 1000
        run['dashboard_url'] = f'{GRAFANA_DASHBOARD_URL}?orgId=1&from={start}&to={end}'


def collect_rush_peaks(rush_end_ms, rush_seconds):
    """rush_peaks를 따로 돌려, 무슨 일이 있어도 마감에 여유를 더한 시간 안에 돌아온다."""
    outcome = {}

    def target():
        try:
            outcome['value'] = rush_peaks(rush_end_ms, rush_seconds)
        except Exception as e:
            outcome['value'] = (None, f'러시 구간 지표를 재다 예외가 났다({type(e).__name__})')

    worker = threading.Thread(target=target, daemon=True)
    worker.start()
    worker.join(COLLECTION_DEADLINE_SECONDS + COLLECTION_GRACE_SECONDS)
    if 'value' not in outcome:
        return None, (f'러시 구간 지표 조회가 {COLLECTION_DEADLINE_SECONDS + COLLECTION_GRACE_SECONDS}초 안에 '
                      '끝나지 않아 기다리지 않았다')
    return outcome['value']


def rush_peaks(rush_end_ms, rush_seconds):
    """러시 구간의 서버 지표와, 재지 못했으면 그 이유. 둘 중 하나는 None이다."""
    deadline = time.monotonic() + COLLECTION_DEADLINE_SECONDS
    late = f'러시 구간 지표 조회가 {COLLECTION_DEADLINE_SECONDS}초 안에 끝나지 않았다'
    if not prometheus_ready():
        return None, 'Prometheus에 연결하지 못했다'
    window = max(1, round(rush_seconds))
    expected = max(1, round(window / SCRAPE_SECONDS))
    scraped = prometheus_value(f'sum(sum_over_time(up{{{APP}}}[{window}s]))', rush_end_ms, deadline)
    if time.monotonic() > deadline:
        return None, late
    if scraped is None:
        return None, '러시 구간 지표를 조회하지 못했다(Prometheus 응답 실패 또는 앱 수집 기록 없음)'
    if scraped == 0:
        return None, f'Prometheus는 켜져 있었지만 러시 동안 앱 지표를 한 번도 긁지 못했다(성공 0/{expected})'
    peaks = {}
    for key, _, query in RUSH_PEAKS:
        if time.monotonic() > deadline:
            return None, late
        peaks[key] = prometheus_value(query.replace('{w}', str(window)), rush_end_ms, deadline)
    if all(peaks[key] is None for key in APP_PEAK_KEYS):
        return None, '러시 구간 앱 지표를 하나도 조회하지 못했다(Prometheus 응답 실패 또는 앱 지표 기록 없음)'
    peaks['scrape_success'] = int(min(scraped, expected))
    peaks['scrape_expected'] = expected
    return peaks, None


def prometheus_ready():
    try:
        with urllib.request.urlopen(f'{PROMETHEUS_URL}/-/ready', timeout=5) as response:
            return response.status == 200
    except (OSError, http.client.HTTPException):
        return False


def prometheus_value(query, at_ms, deadline=None):
    """쿼리 하나의 값. 응답이 상한(크기, 마감 시각)을 넘거나 숫자로 읽을 수 없으면 None(조회 실패)이다."""
    url = f'{PROMETHEUS_URL}/api/v1/query?' + urllib.parse.urlencode({'query': query, 'time': at_ms / 1000})
    try:
        body = b''
        with urllib.request.urlopen(url, timeout=5) as response:
            while True:
                chunk = response.read1(64 * 1024)
                if not chunk:
                    break
                body += chunk
                if len(body) > MAX_PROMETHEUS_RESPONSE_BYTES or (deadline is not None and time.monotonic() > deadline):
                    return None
        result = json.loads(body)['data']['result']
        if not result:
            return None
        value = float(result[0]['value'][1])
    except (OSError, http.client.HTTPException, ValueError, KeyError, IndexError, TypeError, OverflowError):
        return None
    return round(value, 1) if math.isfinite(value) else None


def local_iso(epoch_ms):
    return dt.datetime.fromtimestamp(epoch_ms / 1000).astimezone().isoformat(timespec='seconds')


def loadtest_token():
    """측정 전용 API 접근 키. LOADTEST_TOKEN이 있으면 그 값을, 없으면 측정마다 새로 만든다.
    앱과 k6에 환경변수로만 넘겨 명령 인자(ps)와 결과 기록에 남지 않게 한다."""
    return os.environ.get('LOADTEST_TOKEN') or secrets.token_urlsafe(32)


def k6_command(run_dir, seat_type, preset, buyers, sessions):
    """k6 실행 명령. k6는 --config가 없으면 사용자 설정 파일(OS 설정 폴더의 k6/config.json)을 읽어 httpDebug 같은
    값을 적용하므로, 측정 폴더에 빈 설정 파일을 만들어 넘겨 그 파일을 읽지 않게 한다."""
    config = os.path.join(run_dir, 'k6-config.json')
    with open(config, 'w') as f:
        f.write('{}\n')
    return ['k6', 'run', '--quiet', '--config', config,
            '-e', f'BASE_URL={BASE_URL}', '-e', f'SEAT_TYPE={seat_type}',
            '-e', f'ROWS={preset["rows"]}', '-e', f'COLUMNS={preset["columns"]}',
            '-e', f'SEATS={preset["seats"]}', '-e', f'BUYERS={buyers}', '-e', f'SESSIONS={sessions}',
            '-e', f'RUSH_SECONDS={preset["w"]}', '-e', f'SUMMARY_PATH={os.path.join(run_dir, "summary.json")}',
            '--out', f'csv={os.path.join(run_dir, "raw.csv.gz")}', SCRIPT]


def k6_environment(token):
    """k6에 넘길 환경. 셸의 K6_HTTP_DEBUG는 요청 헤더(접근 키)를 k6 로그에 찍으므로 빼고 넘긴다.
    사용자 설정 파일의 httpDebug는 k6_command가 빈 설정 파일을 넘겨 막는다."""
    env = {key: value for key, value in os.environ.items() if key != 'K6_HTTP_DEBUG'}
    env.update(K6_CSV_TIME_FORMAT='unix_milli', LOADTEST_TOKEN=token)
    return env


def start_app(children, jar, run_dir, management_address, token, seat_type='RESERVED', seat_lock='for-update'):
    """앱을 띄워 정리 목록에 담고 준비될 때까지 기다린다. 준비 확인이 어떤 예외나 중단으로 끝나도 앱은 이미 목록에 있어
    run_once의 정리가 끈다."""
    with open(os.path.join(run_dir, 'app.log'), 'w') as log:
        app = spawn(children, 'app',
                    [java_command(), *JVM_OPTIONS, '-jar', jar, '--spring.profiles.active=local,loadtest',
                     f'--spring.datasource.hikari.maximum-pool-size={POOL_SIZE}',
                     f'--server.tomcat.threads.max={TOMCAT_THREADS}', f'--server.address={APP_ADDRESS}',
                     f'--spring.datasource.hikari.connection-timeout={CONNECTION_TIMEOUT_MS}',
                     f'--spring.datasource.hikari.connection-init-sql=SET SESSION innodb_lock_wait_timeout = {LOCK_WAIT_SECONDS}',
                     f'--management.server.address={management_address}',
                     f'--{SEAT_LOCK_PROPERTIES[seat_type]}={seat_lock}'], cwd=ROOT,
                    stdout=log, stderr=subprocess.STDOUT, env=dict(os.environ, LOADTEST_TOKEN=token))
    return wait_until_ready(app, run_dir)


def wait_until_ready(app, run_dir):
    deadline = time.time() + 120
    while time.time() < deadline:
        if app.poll() is not None:
            sys.exit(f'앱이 시작하지 못했다. {run_dir}/app.log를 본다')
        try:
            urllib.request.urlopen(f'{BASE_URL}/api/me', timeout=2)
        except urllib.error.HTTPError as e:
            if e.code == 401:
                require_started_app_listening(app)
                return app
        except OSError:
            pass
        time.sleep(1)
    sys.exit('앱이 120초 안에 응답하지 않았다')


LSOF_TIMEOUT_SECONDS = 5
WATCHER_STOP_SECONDS = LSOF_TIMEOUT_SECONDS + 5
PS_TIMEOUT_SECONDS = 5
SYSCTL_TIMEOUT_SECONDS = 5
SAMPLE_SECONDS = 1
SAMPLE_GAP_LIMIT_SECONDS = 10  # 1초마다 읽는 값이 이보다 길게 비면 끝까지 얻지 못한 것이다(부하 측정 명세 4절)
SAMPLER_STOP_SECONDS = SYSCTL_TIMEOUT_SECONDS + 5


def app_listening(app):
    """띄운 앱이 아직 8080을 듣고 있는지. 그 프로세스의 소켓만 본다(측정 중 다른 프로세스를 다 훑지 않게).
    듣고 있으면 True, 듣지 않으면(lsof가 종료 코드 1에 출력이 없음) False다. 조회가 시간을 넘기거나 그 밖의 결과면
    알 수 없으므로 예외로 올려, 감시를 잃은 것(측정 무효)으로 다루게 한다."""
    result = subprocess.run(['lsof', '-a', '-p', str(app.pid), '-iTCP:8080', '-sTCP:LISTEN', '-t'],
                            capture_output=True, text=True, timeout=LSOF_TIMEOUT_SECONDS)
    if result.returncode == 0 and str(app.pid) in result.stdout.split():
        return True
    if result.returncode == 1 and not result.stdout.strip() and not result.stderr.strip():
        return False
    raise RuntimeError(f'앱의 8080 포트를 확인하지 못했다(lsof 종료 코드 {result.returncode}, {result.stderr.strip()[:80]})')


def listening_pids(port):
    """port를 듣는 프로세스들. 조회가 시간 제한을 넘기면 예외로 올려, 준비 확인이 끝없이 기다리지 않고 앱을 끄게 한다."""
    out = subprocess.run(['lsof', '-ti', f'tcp:{port}', '-sTCP:LISTEN'], capture_output=True, text=True,
                         timeout=LSOF_TIMEOUT_SECONDS).stdout
    return {int(pid) for pid in out.split() if pid.isdigit()}


def require_started_app_listening(app):
    """401을 준 쪽이 띄운 앱인지 확인한다. 포트 검사와 앱 시작 사이에 다른 프로세스가 8080을 잡았으면
    키를 담은 요청이 그쪽으로 가므로, 듣는 프로세스가 띄운 앱 하나가 아니거나 확인할 수 없으면 멈춘다."""
    listeners = listening_pids(8080)
    if listeners != {app.pid}:
        sys.exit(f'8080을 듣는 프로세스({sorted(listeners) or "확인 못 함"})가 띄운 앱(PID {app.pid})이 아니다. '
                 '접근 키를 보내지 않고 멈춘다')


def stop_children(children):
    """정리 목록의 k6를 먼저 끄고 앱에 종료 신호를 보내 정상 종료 시간을 돌려준다(앱이 없거나 정상 종료가 늦으면 None).
    정리하는 동안 받은 종료 신호는 정리를 마친 뒤 처리한다."""
    shutdown_seconds = None
    with signals_deferred():
        stop_k6(children.get('k6'))
        if children.get('app') is not None:
            shutdown_seconds = stop_app(children['app'])
    return shutdown_seconds


def stop_k6(k6):
    """측정이 예외나 중단으로 끝나도 k6가 앱 없이 키를 담은 요청을 계속 보내지 않게 끈다."""
    if k6 is not None and k6.poll() is None:
        k6.kill()
        k6.wait()


def stop_app(app):
    if app.poll() is not None:
        return 0.0
    started = time.time()
    app.send_signal(signal.SIGTERM)
    try:
        app.wait(timeout=SHUTDOWN_LIMIT_SECONDS + 5)
    except subprocess.TimeoutExpired:
        app.kill()
        app.wait()
        return None
    elapsed = time.time() - started
    return None if elapsed > SHUTDOWN_LIMIT_SECONDS else round(elapsed, 1)


def ps_value(column, pid):
    """ps가 알려 주는 프로세스의 값. 프로세스가 없거나 시간 안에 읽지 못하면 None."""
    try:
        result = subprocess.run(['ps', '-o', f'{column}=', '-p', str(pid)], capture_output=True, text=True,
                                timeout=PS_TIMEOUT_SECONDS)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return result.stdout.strip() or None


def cpu_seconds(pid):
    """프로세스가 지금까지 쓴 CPU 시간(사용자 + 시스템, 초). 읽지 못하면 None.
    Linux는 /proc/<pid>/stat, macOS는 ps의 time(1/100초 단위)에서 읽는다."""
    stat = f'/proc/{pid}/stat'
    if os.path.exists(stat):
        try:
            with open(stat) as f:
                fields = f.read().rsplit(')', 1)[1].split()
        except OSError:
            return None
        return (int(fields[11]) + int(fields[12])) / os.sysconf('SC_CLK_TCK')
    out = ps_value('time', pid)
    if out is None:
        return None
    days, _, clock = out.rpartition('-')
    seconds = 0.0
    for part in clock.split(':'):
        seconds = seconds * 60 + float(part)
    return seconds + (int(days) * 86400 if days else 0)


class AppWatcher:
    """측정 중 띄운 앱이 살아 있고 8080을 듣고 있는지 지표 수집과 따로 본다. 시작하자마자 한 번, 그 뒤로는 확인을 마칠 때마다 1초 쉬고 본다.
    앱이 끝났거나 8080을 더 듣지 않으면(그레이스풀 종료 중 등) k6를 멈추고, 감시가 예외로 끝나 더 볼 수 없게 돼도
    k6를 멈춘다. 확인 한 번은 lsof 시간 제한(LSOF_TIMEOUT_SECONDS)까지 걸릴 수 있어, 그런 일이 생긴 뒤 k6를 멈추기까지
    (진행 중인 확인 + 간격 1초 + 다음 확인, 최대 11초쯤) k6가 보낸 요청은 막지 못한다."""

    def __init__(self, k6, app):
        self.k6, self.app = k6, app
        self.app_died = False
        self.listener_lost = False
        self.error = None
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)

    def start(self):
        self._thread.start()

    def stop(self):
        # 감시가 조회에 걸려 있어도 앱 정리로 넘어가게 끝없이 기다리지 않는다. 걸려 있으면 앱이 살아 있었는지 알 수 없다
        self._stop.set()
        self._thread.join(timeout=WATCHER_STOP_SECONDS)
        if self._thread.is_alive():
            self.error = self.error or f'{WATCHER_STOP_SECONDS}초를 기다려도 끝나지 않음'

    def check(self):
        if self.app_died or self.listener_lost:
            return
        if self.app.poll() is not None:
            self.app_died = True
            self.k6.kill()
        elif not app_listening(self.app):
            self.listener_lost = True
            self.k6.kill()

    def _run(self):
        try:
            self.check()
            while not self._stop.wait(1):
                self.check()
        except Exception as e:
            self.error = f'{e!r}, k6를 멈춤'
            self.k6.kill()


def longest_gap(times, ended):
    """times는 읽기 시작한 시각과 그 뒤 값을 얻은 시각들이다. ended까지 값을 얻지 못한 가장 긴 시간(초)을 돌려준다."""
    points = [at for at in times if at < ended] + [ended]
    return max(later - earlier for earlier, later in zip(points, points[1:]))


class Sampler:
    """k6가 도는 동안 따로 도는 스레드에서 1초마다 값(values)을 읽는다. 읽는 일은 하위 클래스의 _sample이 하고, 읽은 결과는
    바로 _got을 거친다. 예외로 끝났거나, k6가 도는 동안 한 값이라도 한 번도 얻지 못하거나 SAMPLE_GAP_LIMIT_SECONDS 넘게 비면
    (조회가 이어서 실패함, 조회나 파일 쓰기에 걸려 있음) error에 이유를 남긴다. 끝까지 얻지 못한 값과 그 이유는 lost에 남긴다.
    k6가 끝난 뒤에 얻은 값과 예외는 끝난 측정의 판정을 바꾸지 않게 버린다."""

    values = ()

    def __init__(self, k6):
        self.k6 = k6
        self.error = None
        self.lost = {}
        self._times = {value: [time.monotonic()] for value in self.values}
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)

    def start(self):
        self._thread.start()

    def stop(self, k6_ended):
        # 조회나 파일 쓰기가 걸려 있어도 앱 정리로 넘어가게 끝없이 기다리지 않는다
        self._stop.set()
        self._thread.join(timeout=SAMPLER_STOP_SECONDS)
        for value, times in self._times.items():
            gap = longest_gap(times, k6_ended)
            if not any(at < k6_ended for at in times[1:]):
                self.lost[value] = f'{value}: 한 번도 얻지 못함'
            elif gap > SAMPLE_GAP_LIMIT_SECONDS:
                self.lost[value] = f'{value}: {gap:.0f}초 동안 얻지 못함'
        self.error = self.error or next(iter(self.lost.values()), None)

    def _got(self, value, read):
        """읽은 결과를 돌려주고 얻은 시각을 남긴다. 읽지 못했거나 읽고 보니 k6가 끝났으면 None이다."""
        if read is None or self.k6.poll() is not None:
            return None
        self._times[value].append(time.monotonic())
        return read

    def _run(self):
        try:
            self._sample()
        except Exception as e:
            if self.k6.poll() is None:
                self.error = repr(e)


class Monitor(Sampler):
    """k6의 CPU와 메모리를 보고, 메모리가 상한을 넘으면 k6를 멈춘다. 메모리를 SAMPLE_GAP_LIMIT_SECONDS 넘게 읽지 못하거나 감시가
    예외로 끝나 상한을 넘었는지 알 수 없게 돼도 멈춘다. CPU는 직전 샘플 뒤 늘어난 CPU 시간을 지난 시간으로 나눈다. 메모리는 실제
    메모리에 올라와 있는 크기를 본다."""

    values = ('k6 메모리', 'k6 CPU')

    def __init__(self, k6, memory_limit_mb):
        super().__init__(k6)
        self.memory_limit_mb = memory_limit_mb
        self.cpu_max_ratio = 0.0
        self.resident_mb = None
        self.memory_max_mb = 0.0
        self.memory_exceeded = False
        self.cores = os.cpu_count() or 1
        self._stopped_k6 = False

    def _run(self):
        super()._run()
        if self.error:
            self.error = f'{self.error}, k6를 멈춤'
            self._stop_k6()

    def _sample(self):
        last = None
        while not self._stop.wait(SAMPLE_SECONDS):
            self._check_memory()
            before = time.monotonic()
            cpu = self._got('k6 CPU', cpu_seconds(self.k6.pid))
            now = (before + time.monotonic()) / 2
            if cpu is not None:
                if last is not None and now > last[0]:
                    self.cpu_max_ratio = max(self.cpu_max_ratio, (cpu - last[1]) / (now - last[0]) / self.cores)
                last = (now, cpu)

    def _check_memory(self):
        resident = self._got('k6 메모리', ps_value('rss', self.k6.pid))
        self.resident_mb = float(resident) / 1024 if resident else None
        if self.resident_mb is not None:
            self.memory_max_mb = max(self.memory_max_mb, self.resident_mb)
            if self.resident_mb > self.memory_limit_mb:
                self.memory_exceeded = True
                self._stop_k6()
        elif time.monotonic() - self._times['k6 메모리'][-1] > SAMPLE_GAP_LIMIT_SECONDS:
            raise RuntimeError(f'k6 메모리를 {SAMPLE_GAP_LIMIT_SECONDS}초 넘게 읽지 못함')

    def _stop_k6(self):
        if not self._stopped_k6:
            self._stopped_k6 = True
            self.k6.send_signal(signal.SIGINT)
            threading.Timer(15, lambda: self.k6.poll() is None and self.k6.kill()).start()


MEMORY_COLUMNS = ['time', 'k6_resident_mb', 'k6_used_mb', 'swap_used_mb']


class MemoryRecorder(Sampler):
    """k6가 쓴 메모리와 장비의 스왑 사용량을 남긴다. k6가 쓴 메모리는 압축되거나 스왑으로 옮겨진 몫까지 센다. 장비 메모리가
    모자라면 실제 메모리에 올라와 있는 크기(Monitor)는 오히려 줄어, k6가 쓰는 양이 드러나지 않는다.
    비교에 쓸 수 있는 결과인지 보려는 값이다(short_of_memory). 스왑 조회와 파일 쓰기가 늦어져도 메모리 상한 검사가 밀리지 않게
    Monitor와 다른 스레드에서 돈다. 샘플마다 memory_log에 한 줄을 남기고, 읽지 못한 값은 빈칸으로 둔다."""

    values = ('k6가 쓴 메모리', '장비 스왑')

    def __init__(self, k6, monitor, memory_log):
        super().__init__(k6)
        self.monitor, self.memory_log = monitor, memory_log
        self.used_memory_max_mb = None
        self.swap_mb = None

    def _sample(self):
        while not self._stop.wait(SAMPLE_SECONDS):
            used = self._got('k6가 쓴 메모리', used_memory_mb(self.k6.pid))
            if used is not None:
                # 이어지는 스왑 조회가 걸려 stop()이 기다리다 돌아와도, 이미 읽은 값은 판정에 들어가게 바로 넣는다
                self.used_memory_max_mb = max(self.used_memory_max_mb or 0, used)
            swap = self._got('장비 스왑', swap_used_mb())
            if used is None and swap is None and self.k6.poll() is not None:
                return
            self._record_swap(swap)
            self._record_memory(self.monitor.resident_mb, used, swap)

    def _record_swap(self, used):
        if used is None:
            return
        first = self.swap_mb or {'start': used, 'max': used}
        self.swap_mb = {'start': first['start'], 'end': used, 'max': max(first['max'], used)}

    def _record_memory(self, resident, used, swap):
        try:
            new = not os.path.exists(self.memory_log)
            with open(self.memory_log, 'a') as f:
                if new:
                    f.write('\t'.join(MEMORY_COLUMNS) + '\n')
                values = ['' if value is None else f'{value:.0f}' for value in (resident, used, swap)]
                f.write('\t'.join([local_iso(time.time() * 1000)] + values) + '\n')
        except OSError as e:
            # 디스크 부족 등으로 한 줄이라도 남기지 못하면 무효지만, 결과 요약에 적을 최댓값은 이어서 본다
            self.error = self.error or f'{os.path.basename(self.memory_log)}에 쓰지 못함({e!r})'


def analyse_raw(path):
    """k6 원시 기록에서 서버 실패(30초 동안 응답 없음, 연결 거부·끊김)와 k6 쪽 오류를 찾는다. 측정용 로그인의 연결
    거부·끊김은 세지 않는다. 재려는 부하가 아니라 k6가 다시 시도하는 준비 작업이다(부하 측정 명세 2.4절, 4절)."""
    result = {'server_failures': [], 'invalid': []}
    if not os.path.exists(path):
        result['invalid'].append('k6 원시 기록이 없어 응답 없음·연결 거부를 판정할 수 없다')
        return result
    requests, connection_refused, connection_closed, client_errors, read_error = [], 0, 0, {}, None
    timeouts_by_kind = {}
    try:
        with gzip.open(path, 'rt', newline='') as f:
            for row in csv.DictReader(f):
                if row['metric_name'] != 'http_req_duration' or 'kind=setup' in (row.get('extra_tags') or ''):
                    continue
                end = float(row['timestamp']) / 1000
                start = end - float(row['metric_value']) / 1000
                status = int(row['status'] or 0)
                requests.append((start, end, status))
                error = (row.get('error') or '').lower()
                kind = dict(urllib.parse.parse_qsl(row.get('extra_tags') or '')).get('kind')
                if kind:
                    counted = timeouts_by_kind.setdefault(kind, [0, 0])
                    counted[0] += status == 0 and ('timeout' in error or 'deadline' in error)
                    counted[1] += 1
                if 'connection refused' in error:
                    connection_refused += kind != 'login'
                elif any(closed in error for closed in SERVER_CLOSED_ERRORS):
                    connection_closed += kind != 'login'
                elif status == 0 and error and 'timeout' not in error and 'deadline' not in error:
                    client_errors[error[:80]] = client_errors.get(error[:80], 0) + 1
    except (OSError, EOFError, zlib.error, csv.Error, ValueError, KeyError, TypeError) as e:
        read_error = e
    if connection_refused:
        result['server_failures'].append(f'서버가 연결을 거부했다({connection_refused}건)')
    if connection_closed:
        result['server_failures'].append(f'서버가 연결을 끊었다({connection_closed}건, reset·broken pipe·EOF)')
    if client_errors:
        result['invalid'].append(f'k6 쪽 오류: {client_errors}')
    if read_error:
        result['invalid'].append(
            f'k6 원시 기록을 끝까지 읽지 못해 응답 없음을 판정할 수 없다({type(read_error).__name__}: {read_error})')
        return result
    result['timeouts_by_kind'] = timeouts_by_kind
    longest = longest_wait_without_response(requests)
    if longest > NO_RESPONSE_SECONDS:
        result['server_failures'].append(
            f'보낸 요청이 남아 있는데 {NO_RESPONSE_SECONDS}초 넘게 어느 요청도 응답을 받지 못했다({longest:.0f}초)')
    return result


def longest_wait_without_response(requests):
    """보낸 요청이 하나라도 남아 있는 동안, 마지막 응답(또는 기다림이 시작된 때)부터 지난 가장 긴 시간.
    보낸 요청이 없는 시간은 세지 않는다(부하 측정 명세 4절)."""
    events = []
    for start, end, status in requests:
        events.append((start, 1, True))
        events.append((end, -1, status != 0))
    events.sort(key=lambda event: (event[0], -event[1]))
    outstanding, since, longest = 0, None, 0.0
    for at, delta, responded in events:
        if outstanding > 0 and since is not None:
            longest = max(longest, at - since)
        if delta == 1:
            if outstanding == 0:
                since = at
            outstanding += 1
        else:
            outstanding -= 1
            if responded:
                since = at
            if outstanding == 0:
                since = None
    return longest


def judge_invalid(run, summary):
    metrics = summary['metrics']
    dropped = metrics.get('dropped_iterations', {}).get('values', {}).get('count', 0)
    if dropped:
        run['invalid'].append(f'k6가 준비 구간 조회를 정한 속도로 보내지 못했다(dropped_iterations {dropped})')
    if run['k6_cpu_max_ratio'] > K6_CPU_LIMIT:
        run['invalid'].append(f'k6 CPU 사용률 {run["k6_cpu_max_ratio"]:.0%}가 {K6_CPU_LIMIT:.0%}를 넘었다')
    unexpected = metrics.get('unexpected_responses', {}).get('values', {}).get('count', 0)
    if unexpected:
        run['invalid'].append(f'예상 밖 응답 {unexpected}건')
    run['login_retries'] = metrics.get('login_retries', {}).get('values', {}).get('count')
    login_failed = metrics.get('session_steps{step:login_failed}', {}).get('values', {}).get('count', 0)
    if login_failed:
        run['invalid'].append(f'측정용 로그인 {login_failed}건이 실패했다(측정 준비 실패)')
    late_logins = metrics.get('late_logins', {}).get('values', {}).get('count', 0)
    if late_logins:
        run['invalid'].append(f'측정용 로그인 {late_logins}건이 러시 시작 뒤에 끝났다(측정 준비 지연)')
    arrived = metrics.get('session_steps{step:arrived}', {}).get('values', {}).get('count', 0)
    if arrived != run['sessions'] - login_failed:
        run['invalid'].append(f'로그인한 세션 {run["sessions"] - login_failed}개 가운데 {arrived}개가 도착했다(부하 발생기 한계)')
    late = metrics.get('late_arrivals', {}).get('values', {}).get('count', 0)
    if late:
        run['invalid'].append(f'세션 {late}개가 정한 도착 시각보다 1초 넘게 늦게 들어왔다(부하 발생기 한계)')


def metrics_of(summary, rush_seconds):
    metrics = summary['metrics']

    def value(name, key='count'):
        return metrics.get(name, {}).get('values', {}).get(key, 0)

    sent = {f'{phase}_{group}': value(f'sent_requests{{phase:{phase},group:{group}}}')
            for phase in ['rush', 'after'] for group in ['warmup', 'read', 'hold', 'write', 'login']}
    total_sent = sum(count for key, count in sent.items() if key.split('_', 1)[1] in MEASURED_GROUPS)
    failed = sum(value(f'failed_requests{{kind:{kind}}}') for kind in KINDS if kind not in ('login', 'warmup'))
    durations = {}
    for name, tags in [(kind, f'kind:{kind}') for kind in KINDS] + list(HOLD_PARTS.items()):
        values = metrics.get(f'http_req_duration{{{tags}}}', {}).get('values')
        if values and values.get('count'):
            durations[name] = {k: round(values[k], 1) for k in ['count', 'med', 'p(95)', 'p(99)', 'max']}
    failures_by_kind = {kind: value(f'failed_requests{{kind:{kind}}}') for kind in KINDS
                        if value(f'failed_requests{{kind:{kind}}}')}
    requests_by_kind = {kind: {'sent': sum(value(f'sent_requests{{phase:{phase},kind:{kind}}}')
                                           for phase in ['rush', 'after']),
                               '5xx': value(f'failed_requests{{kind:{kind},reason:5xx}}'),
                               'no_response': value(f'failed_requests{{kind:{kind},reason:no_response}}')}
                        for kind in MEASURED_KINDS}
    return {
        'durations_ms': durations,
        'sent': sent,
        'total_sent': total_sent,
        'failed': failed,
        'failure_ratio': failed / total_sent if total_sent else 0,
        'failures_by_kind': failures_by_kind,
        'requests_by_kind': requests_by_kind,
        'unexpected': value('unexpected_responses'),
        'hold_results': {result: value(f'hold_results{{result:{result}}}') for result in
                         ['201', 'SEAT_NOT_AVAILABLE', 'SEAT_LIMIT_EXCEEDED', 'failed', 'unexpected']},
        'actual_load': {
            'rush_read_rps': round(sent['rush_read'] / rush_seconds, 1),
            'rush_hold_per_second': round(sent['rush_hold'] / rush_seconds, 1),
            'after_read_rps': round(sent['after_read'] / 180, 1),
            'after_hold_per_second': round(sent['after_hold'] / 180, 2),
        },
        'session_steps': {key.split(':', 1)[1].rstrip('}'): value(key) for key in metrics
                          if key.startswith('session_steps{')},
        'dropped_iterations': value('dropped_iterations'),
    }


def mysql(sql):
    command = ['docker', 'exec', MYSQL_CONTAINER, 'sh', '-c',
               'mysql -N -B -uroot -p"$MYSQL_ROOT_PASSWORD" "$MYSQL_DATABASE" -e "$0" 2>/dev/null', sql]
    out = subprocess.run(command, capture_output=True, text=True, check=True).stdout
    return [line.split('\t') for line in out.strip().splitlines() if line]


def confirmed_duplicates(showtime_id):
    rows = mysql(f"""
        SELECT COUNT(*) FROM (
            SELECT os.seat_id FROM order_seat os JOIN orders o ON o.id = os.order_id
            WHERE o.showtime_id = {int(showtime_id)} AND o.status = 'CONFIRMED'
            GROUP BY os.seat_id HAVING COUNT(*) > 1) duplicated""")
    return int(rows[0][0])


def hold_end(status, updated_at, held_until, aggregated):
    """부하 측정 명세 5.1절의 보유 구간이 끝나는 시각. 확정은 집계 시각, 취소는 updated_at(취소 뒤 고치지 않음),
    만료와 선점은 기한(기한 안 선점은 집계 시각)이다."""
    if status == 'CONFIRMED':
        return aggregated
    if status == 'CANCELLED':
        return parse_time(updated_at)
    return min(parse_time(held_until), aggregated)


# seat_held_at은 좌석을 잡은 시각(order_seat.created_at)이다. 주문의 created_at은 좌석을 잡기 전일 수 있다(부하 측정 명세 5.1절)
ORDER_SEAT_COLUMNS = ['order_id', 'buyer_id', 'status', 'seat_held_at', 'updated_at', 'held_until', 'seat_id']


def invariant_counts(showtime_id, aggregated_at, run_dir):
    """(선점 중첩 건수, 1인 한도를 넘은 구매자 수, 행 저장 실패 예외 또는 None). 측정마다 측정 데이터를 지우므로
    주문·좌석 행을 run_dir/order_seats.tsv로 남겨, 세는 방식을 바꿨을 때 다시 셀 수 있게 한다. 먼저 세고 나서
    저장하므로, 저장만 실패해도 이미 센 건수는 돌려준다."""
    rows = mysql(f"""
        SELECT o.id, o.buyer_id, o.status, os.created_at, o.updated_at, o.held_until, os.seat_id
        FROM orders o JOIN order_seat os ON os.order_id = o.id
        WHERE o.showtime_id = {int(showtime_id)}""")
    limit = int(mysql(f'SELECT max_seats_per_user FROM showtime WHERE id = {int(showtime_id)}')[0][0])
    overlaps, over_limit = count_invariant_violations(rows, parse_time(aggregated_at), limit)
    path = os.path.join(run_dir, 'order_seats.tsv')
    save_error = None
    try:
        with open(path, 'w') as f:
            f.write('\t'.join(ORDER_SEAT_COLUMNS) + '\n')
            f.writelines('\t'.join(row) + '\n' for row in rows)
    except BaseException as e:
        # 반쯤 쓴 파일은 다시 셀 때 완전한 기록으로 읽히고 디스크 공간도 차지하므로 지운다
        with contextlib.suppress(OSError):
            os.remove(path)
        if not isinstance(e, Exception):
            raise
        save_error = e
    return overlaps, over_limit, save_error


def count_invariant_violations(rows, aggregated, limit):
    """rows는 ORDER_SEAT_COLUMNS 순서의 (주문, 구매자, 상태, 좌석을 잡은 시각, updated_at, held_until, 좌석)이다.
    선점 중첩은 같은 좌석에서 보유 구간이 겹친 주문 쌍의 수, 1인 한도 초과는 같은 시각에 가진 좌석 수가
    한도를 넘은 적이 있는 구매자 수다. 한 구간이 끝나는 시각에 다른 구간이 시작하면 겹치지 않는다."""
    by_seat, by_buyer = {}, {}
    for order_id, buyer_id, status, seat_held_at, updated_at, held_until, seat_id in rows:
        span = (parse_time(seat_held_at), hold_end(status, updated_at, held_until, aggregated))
        by_seat.setdefault(seat_id, []).append(span)
        orders = by_buyer.setdefault(buyer_id, {})
        orders[order_id] = (span, orders.get(order_id, (span, 0))[1] + 1)
    overlaps = sum(1 for spans in by_seat.values() for i, a in enumerate(spans) for b in spans[i + 1:]
                   if a[0] < b[1] and b[0] < a[1])
    over_limit = sum(1 for orders in by_buyer.values() if peak_held(orders.values()) > limit)
    return overlaps, over_limit


def peak_held(spans_with_counts):
    """((시작, 끝), 좌석 수) 목록에서 같은 시각에 잡혀 있던 좌석 수의 최댓값. 같은 시각이면 끝을 먼저 센다."""
    events = sorted([(start, count) for (start, _), count in spans_with_counts]
                    + [(end, -count) for (_, end), count in spans_with_counts])
    held = peak = 0
    for _, delta in events:
        held += delta
        peak = max(peak, held)
    return peak


def sold_out_seconds(showtime_id, seats, rush_start_ms, aggregated_at):
    """부하 측정 명세 5.1절의 보유 구간으로 셌을 때 잡혀 있는 좌석이 처음 S석이 된 시각(러시 시작 기준)."""
    rows = mysql(f"""
        SELECT o.status, MAX(os.created_at), o.updated_at, o.held_until, COUNT(os.seat_id)
        FROM orders o JOIN order_seat os ON os.order_id = o.id
        WHERE o.showtime_id = {int(showtime_id)}
        GROUP BY o.id, o.status, o.updated_at, o.held_until""")
    aggregated = parse_time(aggregated_at)
    events = []
    for status, seats_held_at, updated, held_until, count in rows:
        start, end = parse_time(seats_held_at), hold_end(status, updated, held_until, aggregated)
        events.append((start, int(count)))
        events.append((end, -int(count)))
    held_now = 0
    for at, delta in sorted(events, key=lambda e: (e[0], e[1])):
        held_now += delta
        if held_now >= seats:
            return round((at - dt.datetime.fromtimestamp(rush_start_ms / 1000, dt.timezone.utc)).total_seconds(), 1)
    return None


def parse_time(value):
    if isinstance(value, dt.datetime):
        return value
    text = value.replace('Z', '+00:00')
    if 'T' in text:
        parsed = dt.datetime.fromisoformat(text)
    else:
        parsed = dt.datetime.strptime(text, '%Y-%m-%d %H:%M:%S.%f' if '.' in text else '%Y-%m-%d %H:%M:%S')
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=dt.timezone.utc)


UNKNOWN = '확인 못 함'


def command_output(command):
    try:
        result = subprocess.run(command, capture_output=True, text=True)
    except OSError:
        return ''
    return result.stdout.strip() or result.stderr.strip()


def sysctl_value(key):
    """macOS sysctl 값. macOS가 아니거나 시간 안에 읽지 못하면 None."""
    if platform.system() != 'Darwin':
        return None
    try:
        result = subprocess.run(['sysctl', '-n', key], capture_output=True, text=True,
                                timeout=SYSCTL_TIMEOUT_SECONDS)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return result.stdout.strip() if result.returncode == 0 and result.stdout.strip() else None


# 같은 코어를 쓰는 스레드 목록(예: 0-1). 코어마다 내용이 하나다
CORE_SIBLINGS = '/sys/devices/system/cpu/cpu[0-9]*/topology/core_cpus_list'


def cpu_model():
    """macOS는 sysctl, Linux는 /proc/cpuinfo의 model name(Arm은 Hardware·Model)에서 읽는다."""
    if platform.system() == 'Darwin':
        return sysctl_value('machdep.cpu.brand_string')
    try:
        with open('/proc/cpuinfo') as f:
            found = {}
            for line in f:
                key, _, value = line.partition(':')
                if value.strip():
                    found.setdefault(key.strip(), value.strip())
    except OSError:
        return None
    return found.get('model name') or found.get('Hardware') or found.get('Model')


def physical_cores():
    """물리 코어 수. 코어 하나가 스레드 두 개를 돌리는 CPU에서는 os.cpu_count()가 스레드 수라 따로 센다. 읽지 못하면 None."""
    if platform.system() == 'Darwin':
        return as_int(sysctl_value('hw.physicalcpu'))
    cores = set()
    for siblings in glob.glob(CORE_SIBLINGS):
        try:
            with open(siblings) as f:
                cores.add(f.read().strip())
        except OSError:
            return None
    return len(cores) or None


def in_wsl():
    """Windows가 띄운 가상 머신(WSL2)의 Linux인지. WSL2의 커널 이름에는 microsoft가 들어간다."""
    return 'microsoft' in platform.release().lower()


def memory_bytes():
    try:
        return os.sysconf('SC_PAGE_SIZE') * os.sysconf('SC_PHYS_PAGES')
    except (ValueError, OSError, AttributeError):
        return None


def memory_gb():
    memory = memory_bytes()
    return None if memory is None else round(memory / 1024 ** 3, 1)


class ResourceUsage(ctypes.Structure):
    """macOS sys/resource.h의 rusage_info_v0."""
    _fields_ = [('uuid', ctypes.c_uint8 * 16)] + [(name, ctypes.c_uint64) for name in (
        'user_time', 'system_time', 'pkg_idle_wkups', 'interrupt_wkups', 'pageins', 'wired_size', 'resident_size',
        'phys_footprint', 'proc_start_abstime', 'proc_exit_abstime')]


def used_memory_mb(pid):
    """프로세스가 쓰는 메모리(MB). 압축되거나 스왑으로 옮겨진 몫까지 센다. macOS는 libproc의 phys_footprint, Linux는
    /proc/<pid>/status의 VmRSS와 VmSwap을 더한 값이고, 읽지 못하면 None."""
    if platform.system() == 'Darwin':
        usage = ResourceUsage()
        try:
            failed = ctypes.CDLL('/usr/lib/libproc.dylib').proc_pid_rusage(pid, 0, ctypes.byref(usage))
        except (OSError, AttributeError):
            return None
        return None if failed else usage.phys_footprint / 1024 ** 2
    try:
        with open(f'/proc/{pid}/status') as f:
            sizes = dict(re.findall(r'^(VmRSS|VmSwap):\s+(\d+) kB$', f.read(), re.MULTILINE))
    except OSError:
        return None
    return sum(int(size) for size in sizes.values()) / 1024 if 'VmRSS' in sizes else None


def swap_used_mb():
    """장비의 스왑 사용량(MB). macOS는 sysctl vm.swapusage, Linux는 /proc/meminfo에서 읽고, 읽지 못하면 None."""
    if platform.system() == 'Darwin':
        used = re.search(r'used = ([\d.]+)M', sysctl_value('vm.swapusage') or '')
        return float(used.group(1)) if used else None
    try:
        with open('/proc/meminfo') as f:
            sizes = dict(re.findall(r'^(SwapTotal|SwapFree):\s+(\d+) kB$', f.read(), re.MULTILINE))
    except OSError:
        return None
    if len(sizes) != 2:
        return None
    return (int(sizes['SwapTotal']) - int(sizes['SwapFree'])) / 1024


def as_int(text):
    try:
        return int(text)
    except (TypeError, ValueError):
        return None


def environment():
    """부하 측정 명세 4절의 기록할 환경. 측정을 시작하기 전에 한 번 읽어, 읽는 데 실패하면 측정 전에 드러나게 한다.
    장비 값은 읽지 못하면 None으로 두고 결과 요약에 "확인 못 함"으로 적는다."""
    mysql_settings = mysql('SELECT VERSION(), @@innodb_lock_wait_timeout, @@innodb_buffer_pool_size')[0]
    flags = command_output([java_command(), *JVM_OPTIONS, '-XX:+PrintFlagsFinal', '-version'])
    heap = re.search(r'\bMaxHeapSize\s*=\s*(\d+)', flags)
    docker = command_output(['docker', 'info', '--format', '{{.NCPU}} {{.MemTotal}}']).split()
    docker_memory = as_int(docker[1]) if len(docker) == 2 else None
    java = command_output([java_command(), '-version']).splitlines()
    return {
        'cpu': cpu_model(),
        'cores': physical_cores(),
        'threads': os.cpu_count(),
        'performance_cores': as_int(sysctl_value('hw.perflevel0.physicalcpu')),
        'efficiency_cores': as_int(sysctl_value('hw.perflevel1.physicalcpu')),
        'k6_and_server_same_machine': True,
        'jvm_options': JVM_OPTIONS,
        'max_heap_mb': int(heap.group(1)) // 1024 // 1024 if heap else None,
        'pool_size': POOL_SIZE,
        'tomcat_threads': TOMCAT_THREADS,
        'connection_timeout_ms': CONNECTION_TIMEOUT_MS,
        'lock_wait_seconds': LOCK_WAIT_SECONDS,
        'docker_cpus': as_int(docker[0]) if len(docker) == 2 else None,
        'docker_memory_gb': round(docker_memory / 1024 ** 3, 1) if docker_memory else None,
        'memory_gb': memory_gb(),
        'wsl': in_wsl(),
        'os': f'macOS {platform.mac_ver()[0]}' if platform.mac_ver()[0] else f'{platform.system()} {platform.release()}',
        'java': java[0] if java else None,
        'k6': command_output(['k6', 'version']).split(' (')[0] or None,
        'mysql': mysql_settings[0],
        'innodb_lock_wait_timeout': mysql_settings[1],
        'innodb_buffer_pool_mb': int(mysql_settings[2]) // 1024 // 1024,
    }


def known(value, suffix=''):
    return UNKNOWN if value is None else f'{value}{suffix}'


def cores_text(env):
    """코어 수와, 그보다 많으면 스레드 수. 물리 코어를 읽지 못하면 운영체제에 보이는 수라고 밝힌다."""
    if env['cores'] is None:
        return f'운영체제에 보이는 CPU {known(env["threads"], "개")}'
    detail = (f'(성능 {env["performance_cores"]}·효율 {env["efficiency_cores"]})'
              if env['performance_cores'] and env['efficiency_cores'] else '')
    threads = f' {env["threads"]}스레드' if env['threads'] not in (None, env['cores']) else ''
    return f'{env["cores"]}코어{detail}{threads}'


def gigabytes(value):
    return UNKNOWN if value is None else f'{value:g}GB'


WSL_NOTE = ('. Windows의 가상 머신(WSL2)에서 읽은 값이라, 메모리는 PC 전체가 아니라 가상 머신의 몫이고 CPU 사용률과 스왑에도 '
            'Windows 쪽은 들어가지 않는다(PC 사양은 부하 측정 명세 4절)')


def strategy_of(seat_type, runs):
    """(앱 설정값, 결과 파일 이름 끝, 제목). 좌석 잠금을 기록하지 않았거나, 자유석인데 지정석 방식을 적어 둔 예전 반복은 지금 방식이다."""
    name = runs[0].get('seat_lock')
    if name not in SEAT_LOCKS[seat_type]:
        name = DEFAULT_SEAT_LOCKS[seat_type]
    return (name, *SEAT_LOCKS[seat_type][name])


def strategy_title(seat_type, runs):
    name, _, title = strategy_of(seat_type, runs)
    return f'{title}({name})'


# 장비 메모리가 모자랐다고 보는 기준(부하 측정 명세 4절)
K6_MEMORY_PUSHED_OUT_LIMIT_MB = 300
SWAP_GROWTH_LIMIT_MB = 200


def short_of_memory(run):
    """k6가 도는 동안 장비 메모리가 모자랐는지 본다. k6 메모리가 많이 압축·스왑으로 밀려났거나 장비 스왑이 많이 늘었으면
    모자란 것이다. 기록이 없거나 읽지 못한 값으로는 모자랐다고 보지 않는다."""
    resident, used, swap = run.get('k6_memory_max_mb'), run.get('k6_used_memory_max_mb'), run.get('swap_mb')
    pushed_out = used - resident if used is not None and resident is not None else 0
    swap_growth = swap['max'] - swap['start'] if swap else 0
    return pushed_out > K6_MEMORY_PUSHED_OUT_LIMIT_MB or swap_growth > SWAP_GROWTH_LIMIT_MB


def comparison_use_line(runs):
    """이 결과를 어디에 쓸 수 있는지 적는 줄. 메모리가 모자랐던 반복이나, 서버 실패인데 메모리 기록이 빠져 모자랐는지 알 수 없는 반복이
    하나라도 있으면 비교에 쓰지 않는다. 서버 실패가 아닌 반복은 기록이 빠지면 무효라 결과에 들어가지 않는다."""
    short = [str(run['n']) for run in runs if short_of_memory(run)]
    unknown = [str(run['n']) for run in runs if run.get('verdict') == 'server_failure' and run.get('memory_record_error')]
    if short:
        reason = f'k6가 도는 동안 장비 메모리가 모자랐던 반복이 있어({", ".join(short)})'
        again = '메모리가 모자라지 않는 장비에서 다시 잰다'
    elif unknown:
        reason = f'메모리 기록이 빠져 장비 메모리가 모자랐는지 알 수 없는 반복이 있어({", ".join(unknown)})'
        again = '다시 잰다'
    else:
        return ('- 합성 부하다. k6와 앱·DB가 같은 장비에서 CPU를 나눠 쓰므로 절대값이 아니라 전략끼리의 '
                '상대 비교에 쓴다')
    return (f'- 합성 부하다. {reason} 전략끼리의 상대 비교에도, 다음 비교의 출발점으로도 쓰지 않는다. '
            f'{again}(부하 측정 명세 4절)')


def write_results(args, preset, label, runs, env):
    os.makedirs(RESULTS_DIR, exist_ok=True)
    date = dt.date.today().isoformat()
    base = f'{date}-{label}-{args.seat_type.lower()}-{strategy_of(args.seat_type, runs)[1]}'
    text = render_markdown(args, preset, label, runs, env)
    with open(os.path.join(RESULTS_DIR, f'{base}.md'), 'w') as f:
        f.write(text)
    print(f'결과: docs/perf/results/{base}.md')


def render_markdown(args, preset, label, runs, env):
    valid = [run for run in runs if run['verdict'] != 'invalid' and run.get('metrics')]
    lines = [f'# {label} · {args.seat_type} · {strategy_title(args.seat_type, runs)}', '',
             f'- 시나리오: S {preset["seats"]}, r {preset["r"]}, b {round(preset["b"], 3)}, W {preset["w"]}초, '
             f'구매자 {runs[0]["buyers"]}명, 세션 {runs[0]["sessions"]}개',
             f'- 커밋: {code_text(runs)}, 측정 시각: {runs[0]["started_at"]} ~ {runs[-1]["aggregated_at"]}',
             comparison_use_line(runs), '', '## 환경', '',
             f'- 장비: {known(env["cpu"])}, {cores_text(env)}, 메모리 {gigabytes(env["memory_gb"])}, {env["os"]}. '
             f'k6와 서버가 같은 장비{WSL_NOTE if env["wsl"] else ""}',
             f'- 앱: {known(env["java"])}, JVM 옵션 {" ".join(env["jvm_options"]) or "없음"}(최대 힙 {known(env["max_heap_mb"], "MB")}), '
             f'커넥션 풀 최대 {env["pool_size"]}, 커넥션 대기 상한 {env["connection_timeout_ms"] / 1000:g}초, '
             f'잠금 대기 상한 {env["lock_wait_seconds"]}초(앱 세션), Tomcat 최대 스레드 {env["tomcat_threads"]}, '
             'SQL 로그 끔(측정 전용 프로필)',
             f'- DB: MySQL {env["mysql"]}(Docker가 쓸 수 있는 CPU {known(env["docker_cpus"], "개")}·'
             f'메모리 {gigabytes(env["docker_memory_gb"])}), '
             f'DB 기본 잠금 대기(innodb_lock_wait_timeout) {env["innodb_lock_wait_timeout"]}초, 버퍼 풀 {env["innodb_buffer_pool_mb"]}MB',
             f'- k6: {known(env["k6"])}, 메모리 상한 {known(runs[0].get("k6_memory_limit_mb"), "MB")}',
             f'- 서버 지표: {metrics_collection_text(runs)}', '', '## 반복별 판정', '',
             '| 반복 | 판정 | 서버 실패 | 무효 사유 | k6 CPU 최대 | k6 메모리 최대 | 정상 종료 |',
             '|---|---|---|---|---|---|---|']
    for run in runs:
        lines.append(f'| {run["n"]} | {run["verdict"]} | {"; ".join(run["server_failures"]) or "-"} | '
                     f'{"; ".join(run["invalid"]) or "-"} | {run.get("k6_cpu_max_ratio", 0):.0%} | '
                     f'{run.get("k6_memory_max_mb", 0):.0f}MB | {shutdown_text(run)} |')
    lines += ['', '장비 스왑 사용량(k6가 도는 동안 시작 → 끝, 괄호는 최대): '
              + ', '.join(f'반복 {run["n"]} {swap_text(run)}' for run in runs)]
    lines += ['', 'k6가 쓴 메모리 최대(압축되거나 스왑으로 옮겨진 몫까지 센 크기. 위 표의 k6 메모리 최대는 실제 메모리에 '
                  '올라와 있던 크기다): ' + ', '.join(f'반복 {run["n"]} {used_memory_text(run)}' for run in runs)]
    lines += ['', '측정용 로그인을 다시 시도한 횟수(판정에는 쓰지 않는다): '
              + ', '.join(f'반복 {run["n"]} {known(run.get("login_retries"), "번")}' for run in runs)]
    lines += ['', '## 지표 (무효가 아닌 반복의 중앙값, 괄호는 최솟값~최댓값. 서버 실패한 반복도 넣는다)', '']
    if not valid:
        lines.append('무효가 아닌 반복이 없어 지표를 내지 않는다.')
        lines += ['', '| 지표 | 값 |', '|---|---|'] + invariant_lines(runs)
    else:
        table, clipped = duration_lines(valid)
        lines += table
        if clipped:
            lines.append(f'\n{TIMEOUT_NOTE}')
        m = [run['metrics'] for run in valid]
        lines += failure_lines(m)
        lines += ['', '| 지표 | 값 |', '|---|---|',
                  f'| 실패 비율(5xx + 응답 없음) | {spread([x["failure_ratio"] * 100 for x in m], 3)}% |',
                  f'| 예상 밖 응답 | {spread([x["unexpected"] for x in m], 0)} |',
                  f'| 실제 부하: 러시 조회 RPS | {spread([x["actual_load"]["rush_read_rps"] for x in m])} |',
                  f'| 실제 부하: 러시 선점 요청/초 | {spread([x["actual_load"]["rush_hold_per_second"] for x in m])} |',
                  f'| 실제 부하: 소진 뒤 조회 RPS | {spread([x["actual_load"]["after_read_rps"] for x in m])} |',
                  f'| 실제 부하: 소진 뒤 선점 요청/초 | {spread([x["actual_load"]["after_hold_per_second"] for x in m], 2)} |',
                  f'| 매진 시간(초) | {", ".join(sold_out_text(run) for run in valid)} (반복마다) |']
        lines += invariant_lines(runs)
        lines += ['', '| 선점 결과 | 건수(중앙값) |', '|---|---|']
        for result in ['201', 'SEAT_NOT_AVAILABLE', 'SEAT_LIMIT_EXCEEDED', 'failed', 'unexpected']:
            lines.append(f'| {result} | {spread([x["hold_results"][result] for x in m], 0)} |')
        lines.append(f'\n측정용 로그인 요청(세션마다 2건)은 명세 부하에 없는 측정 도구 요청이라 조회 RPS에 넣지 않았다.')
    lines += rush_peak_lines(runs)
    lines += ['', RAW_RESULTS_NOTE, ''] + [f'- 반복 {run["n"]}: `perf/out/{run["id"]}/`' for run in runs] + ['']
    return '\n'.join(lines)


RAW_RESULTS_NOTE = ('원시 결과(k6 요약 `summary.json`, 요청별 기록, k6 메모리·스왑 기록, 앱·k6 로그)는 측정한 장비의 아래 폴더에 있고 '
                    '커밋하지 않는다.')


def scrape_coverage(peaks):
    """러시 동안 앱 지표 수집에 성공한 횟수와 기대 횟수. 기록이 없는 예전 결과는 None이다."""
    if peaks.get('scrape_expected') is None:
        return None
    return peaks['scrape_success'], peaks['scrape_expected']


def partial_collection(peaks):
    coverage = scrape_coverage(peaks)
    return coverage is not None and coverage[0] < FULL_COVERAGE * coverage[1]


def metrics_collection_text(runs):
    collected = [run for run in runs if run.get('server_peaks') is not None]
    missing = '; '.join(f'반복 {run["n"]}: {run.get("server_peaks_missing", "재지 않음")}'
                        for run in runs if run.get('server_peaks') is None)
    if not collected:
        return f'수집하지 못함({missing})'
    text = (f'Prometheus가 {SCRAPE_SECONDS}초마다 수집(perf/metrics), {len(collected)}/{len(runs)}번 반복에서 수집. '
            '러시 구간 값은 아래 표에 있다')
    partial = [run for run in collected if partial_collection(run['server_peaks'])]
    if partial:
        text += ('. 러시 동안 수집 성공이 기대 횟수의 '
                 f'{FULL_COVERAGE:.0%}보다 적어 일부 샘플로 센 반복(부분 수집): '
                 + ', '.join(f'반복 {run["n"]}' for run in partial))
    return f'{text}. 수집하지 못한 반복: {missing}' if missing else text


def rush_peak_lines(runs):
    lines = ['', '## 러시 구간', '', '| 반복 | 러시 구간 | 서버 지표 | 대시보드(준비 구간부터 측정 끝까지) |',
             '|---|---|---|---|']
    for run in runs:
        rush = f'{run["rush_start"]} ~ {run["rush_end"]}' if run.get('rush_start') else '-(k6 요약에 러시 시각이 없다)'
        lines.append(f'| {run["n"]} | {rush} | {collection_status(run)} | '
                     + (f'[Grafana]({run["dashboard_url"]})' if run.get('dashboard_url') else '-') + ' |')
    if any(run.get('dashboard_url') for run in runs):
        lines.append('\nGrafana 주소는 그 측정의 Prometheus 데이터(`perf/out/prometheus/`, 1년 보관)가 있는 장비에서만 열린다.')
    collected = [run for run in runs if run.get('server_peaks') is not None]
    if not collected:
        return lines

    def column(run):
        return f'반복 {run["n"]}(부분 수집)' if partial_collection(run['server_peaks']) else f'반복 {run["n"]}'

    def coverage_cell(run):
        coverage = scrape_coverage(run['server_peaks'])
        return '-' if coverage is None else f'{coverage[0]}/{coverage[1]}'

    lines += ['', '## 러시 구간 서버 지표 (반복마다. 최대·합계·p99 모두 러시 W초 안에서 수집된 샘플로 센다)', '',
              '| 지표 | ' + ' | '.join(column(run) for run in collected) + ' |',
              '|---|' + '---|' * len(collected),
              '| 앱 지표 수집 성공(러시 동안 / 기대 횟수) | ' + ' | '.join(coverage_cell(run) for run in collected) + ' |']
    for key, label, _ in RUSH_PEAKS:
        values = [run['server_peaks'].get(key) for run in collected]
        lines.append(f'| {label} | ' + ' | '.join(peak_text(key, v) for v in values) + ' |')
    return lines


def collection_status(run):
    if run.get('server_peaks') is None:
        return f'재지 못함: {run.get("server_peaks_missing", "러시 시각이 없어 재지 않았다")}'
    coverage = scrape_coverage(run['server_peaks'])
    if partial_collection(run['server_peaks']):
        return f'부분 수집({coverage[0]}/{coverage[1]})'
    return '수집' if coverage is None else f'수집({coverage[0]}/{coverage[1]})'


INVARIANTS = ['confirmed_duplicates', 'hold_overlaps', 'buyers_over_limit']
REQUIRED_RUNS = 3  # 부하 측정 명세 5.2절의 3번 판정


def per_run(runs, key):
    return ', '.join('-' if run.get(key) is None else str(run[key]) for run in runs)


def invariant_verdict(runs):
    """부하 측정 명세 5.2절의 3번 판정 2단계. 무효가 아닌 3번으로 판정하고, 1단계(서버 실패)에서 어겼으면 판정하지
    않는다. 위반은 무효인 반복까지 모든 반복에서 찾아 함께 적는다. 한 번이라도 있으면 그 전략은 비교에서 빼기 때문이다."""
    if runs[0].get('seat_lock') == UNJUDGED_SEAT_LOCK:
        return '판정하지 않음(방어 없음은 겹친 선점과 확정 중복이 얼마나 나오는지 보는 기준선이다)'
    judged = [run for run in runs if run['verdict'] != 'invalid']
    broken = [run for run in runs if any(run.get(key) for key in INVARIANTS)]
    violations = ('. 위반 반복: ' + ', '.join(f'{run["n"]}(무효)' if run['verdict'] == 'invalid' else str(run['n'])
                                          for run in broken)
                  + '(위반이 한 번이라도 있으면 그 전략은 비교에서 뺀다)') if broken else ''
    if len(judged) != REQUIRED_RUNS:
        return f'판정 안 함(무효가 아닌 반복 {len(judged)}번, {REQUIRED_RUNS}번 필요){violations}'
    failed = [run['n'] for run in judged if run['verdict'] == 'server_failure']
    if failed:
        return (f'판정 안 함(서버 실패에서 3번 판정이 끝남, 반복 {", ".join(str(n) for n in failed)}). '
                f'반복마다 센 건수는 위에 있다{violations}')
    if any(run in broken for run in judged):
        return f'어김{violations}'
    uncounted = [run['n'] for run in judged if any(run.get(key) is None for key in INVARIANTS)]
    if uncounted:
        return '세지 못한 반복이 있어 판정하지 않는다(반복 ' + ', '.join(str(n) for n in uncounted) + f'){violations}'
    return f'지킴(무효가 아닌 {REQUIRED_RUNS}번 모두 0건){violations}'


def invariant_lines(runs):
    """세 불변식 건수와 3번 판정. 무효인 반복까지 모든 반복을 적어, 성능 지표를 내지 못해도 남긴다."""
    return [f'| 확정 중복 | {per_run(runs, "confirmed_duplicates")} (반복마다) |',
            f'| 선점 중첩(겹친 주문 쌍) | {per_run(runs, "hold_overlaps")} (반복마다) |',
            f'| 1인 한도 초과(구매자 수) | {per_run(runs, "buyers_over_limit")} (반복마다) |',
            f'| 불변식 3번 판정 | {invariant_verdict(runs)} |']


def shutdown_text(run):
    if 'shutdown_seconds' not in run:
        return '-'
    seconds = run['shutdown_seconds']
    return f'{SHUTDOWN_LIMIT_SECONDS}초 넘음' if seconds is None else f'{seconds}초'


def swap_text(run):
    swap = run.get('swap_mb')
    return UNKNOWN if swap is None else f'{swap["start"]:.0f} → {swap["end"]:.0f}MB({swap["max"]:.0f}MB)'


def used_memory_text(run):
    used = run.get('k6_used_memory_max_mb')
    return known(None if used is None else round(used), 'MB')


def spread(values, digits=1, fmt=None):
    """중앙값 (최솟값~최댓값). fmt를 주면 세 값을 그것으로 적는다."""
    values = [v for v in values if v is not None]
    if not values:
        return '-'
    fmt = fmt or (lambda v: str(round(v, digits)))
    return f'{fmt(statistics.median(values))} ({fmt(min(values))}~{fmt(max(values))})'


TIMEOUT_NOTE = (f'"{REQUEST_TIMEOUT_MS // 1000}초 이상"은 k6 요청 제한 시간({REQUEST_TIMEOUT_MS // 1000}초)에 걸린 값이다. '
                '서버가 그만큼 걸려 답한 것이 아니라 그 안에 답하지 못한 요청이 그 백분위 위를 채웠다는 뜻이다. '
                'k6 응답 시간은 연결을 기다린 시간을 빼고 재므로, 제한 시간에 걸린 요청도 10초보다 짧게 기록될 수 있어 '
                '요청 종류마다 제한 시간에 걸린 요청의 비율로 가린다')
PERCENTILES = [('med', 50), ('p(95)', 95), ('p(99)', 99)]


def clipped_value(run, kind, key, percent, value):
    """제한 시간에 걸린 요청이 백분위 위 꼬리(100 - percent %)를 채우면 그 백분위는 서버 응답 시간이 아니다.
    실제로 걸린 시간으로 줄 세우면 제한 시간에 걸린 요청이 맨 뒤에 오기 때문이다. 그때는 제한 시간으로 바꿔 돌려준다."""
    timeouts, total = ((run.get('timeouts_by_kind') or {}).get(kind) or [0, 0])
    if total and timeouts * 100 >= (100 - percent) * total:
        return max(value, REQUEST_TIMEOUT_MS)
    return value


def duration_lines(valid):
    """요청 종류별 건수와 p50·p95·p99 표 줄, 그리고 제한 시간에 걸린 백분위가 있었는지. 요청 종류는 명세 5.1절의
    응답 시간 지표와 실패 표와 같게(MEASURED_KINDS) 준비 구간의 측정용 로그인과 준비 조회를 빼고, 선점은 구간과 결과로 나눈
    줄을 더한다. 건수는 그 종류의 요청이 없던 반복을 0으로 넣고, 백분위는 응답 시간이 있는 반복으로만 낸다."""
    lines, clipped = ['| 요청 종류 | 건수(측정 전체) | p50(ms) | p95(ms) | p99(ms) |', '|---|---|---|---|---|'], False
    after_hold = MEASURED_KINDS.index('hold') + 1
    for kind in MEASURED_KINDS[:after_hold] + list(HOLD_PARTS) + MEASURED_KINDS[after_hold:]:
        with_stats = [(run, run['metrics']['durations_ms'].get(kind)) for run in valid]
        if not any(stats for _, stats in with_stats):
            continue
        counts = [stats['count'] if stats else 0 for _, stats in with_stats]
        percentiles = [[clipped_value(run, kind, key, percent, stats[key]) for run, stats in with_stats if stats]
                       for key, percent in PERCENTILES]
        clipped = clipped or any(v >= REQUEST_TIMEOUT_MS for values in percentiles for v in values)
        lines.append(f'| {kind} | {spread(counts, 0)} | '
                     + ' | '.join(spread(values, fmt=duration_text) for values in percentiles) + ' |')
    return lines, clipped


def duration_text(ms):
    return f'{REQUEST_TIMEOUT_MS // 1000}초 이상' if ms >= REQUEST_TIMEOUT_MS else str(round(ms, 1))


def failure_lines(metrics):
    """부하 측정 명세 5.1절의 5xx 비율과 응답 없음 비율, 전체와 요청 종류마다(무효가 아닌 반복의 중앙값)."""
    def ratio(failed, sent):
        return failed / sent * 100 if sent else None

    def row(label, per_run):
        sent = [r['sent'] for r in per_run]
        return (f'| {label} | {spread(sent, 0)} | {spread([r["5xx"] for r in per_run], 0)} | '
                f'{spread([ratio(r["5xx"], r["sent"]) for r in per_run], 3)}% | '
                f'{spread([r["no_response"] for r in per_run], 0)} | '
                f'{spread([ratio(r["no_response"], r["sent"]) for r in per_run], 3)}% |')

    by_kind = [x.get('requests_by_kind') or {} for x in metrics]
    if not any(by_kind):
        return []
    lines = ['', '| 요청 종류 | 보낸 요청(러시·소진 뒤) | 5xx | 5xx 비율 | 응답 없음 | 응답 없음 비율 |',
             '|---|---|---|---|---|---|']
    totals = [{key: sum(r[key] for r in kinds.values()) for key in ['sent', '5xx', 'no_response']} for kinds in by_kind]
    lines.append(row('전체', totals))
    for kind in MEASURED_KINDS:
        per_run = [kinds.get(kind, {'sent': 0, '5xx': 0, 'no_response': 0}) for kinds in by_kind]
        if any(r['sent'] for r in per_run):
            lines.append(row(kind, per_run))
    return lines + ['', SENT_RANGE_NOTE]


SENT_RANGE_NOTE = ('보낸 요청은 러시와 소진 뒤에 보낸 것만 센다(실패 비율의 분모). 5xx·응답 없음과 응답 시간 표의 건수는 '
                   '측정 전체에서 세므로, 러시 시작 직전에 보낸 요청이 있으면 1~2건 다를 수 있다.')


def peak_text(key, value):
    if value is None:
        return '-'
    return str(round(value)) if key in COUNT_PEAK_KEYS else f'{value:g}'


def sold_out_text(run):
    seconds = run.get('sold_out_seconds')
    return '매진 안 됨' if seconds is None else str(seconds)


def summary_line(run):
    m = run.get('metrics') or {}
    hold = (m.get('durations_ms') or {}).get('hold') or {}
    return {'run': run['id'], 'verdict': run['verdict'], 'server_failures': run['server_failures'],
            'invalid': run['invalid'], 'hold_p99_ms': hold.get('p(99)'), 'failure_ratio': m.get('failure_ratio'),
            'confirmed_duplicates': run.get('confirmed_duplicates'), 'hold_overlaps': run.get('hold_overlaps'),
            'buyers_over_limit': run.get('buyers_over_limit'), 'sold_out_seconds': run.get('sold_out_seconds')}


def load_json(path):
    if not os.path.exists(path):
        return None
    try:
        with open(path) as f:
            return json.load(f)
    except ValueError:
        return None


def code_text(runs):
    """측정한 코드를 main에서 다시 찾는 단서. squash merge 뒤 브랜치 커밋은 main 이력에 없고 PR에서만 열리므로,
    브랜치 이름의 이슈 번호로 그 이슈를 닫은 PR을 찾게 한다."""
    commits = sorted({run['commit'][:7] for run in runs})
    text = ', '.join(f'`{commit}`' for commit in commits)
    branch = runs[0].get('branch')
    if branch:
        issue = re.match(r'[a-z]+/(\d+)-', branch)
        text += f'(브랜치 `{branch}`' + (f', 이슈 #{issue.group(1)} 를 닫은 PR에서 열린다' if issue else '') + ')'
    dirty = [run['n'] for run in runs if run.get('dirty')]
    if dirty:
        text += '. 커밋하지 않은 변경이 있는 작업 트리에서 잰 반복: ' + ', '.join(str(n) for n in dirty)
    return text


def git_branch():
    branch = subprocess.run(['git', 'rev-parse', '--abbrev-ref', 'HEAD'], cwd=ROOT, capture_output=True,
                            text=True).stdout.strip()
    return None if branch in ('', 'HEAD') else branch


def git_dirty():
    """측정 결과 요약(docs/perf/results)은 같은 작업에서 앞서 쓴 결과라 빼고 본다."""
    out = subprocess.run(['git', 'status', '--porcelain', '--', '.', ':(exclude)docs/perf/results'], cwd=ROOT,
                         capture_output=True, text=True).stdout
    return bool(out.strip())


def git_head():
    return subprocess.run(['git', 'rev-parse', 'HEAD'], cwd=ROOT, capture_output=True, text=True).stdout.strip()


def iso_now():
    return dt.datetime.now(dt.timezone.utc).isoformat()


if __name__ == '__main__':
    main()
