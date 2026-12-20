#!/bin/bash
# PR을 열기 전 검증. 지금 커밋에서 아래를 차례로 하고, 모두 통과하면 커밋 해시와 결과 요약을 기록한다.
#   1. 작업 트리가 깨끗한지 확인한다(커밋하지 않은 변경은 검증 대상이 아니다)
#   2. main 이후(이 브랜치의 PR이 있으면 그 PR에서도) frontend/가 바뀌었으면 npm ci, npm test, npm run build
#   3. ./gradlew build --rerun-tasks (이전 결과를 재사용하지 않는다)
#   4. bootRun(local 프로필)으로 앱을 띄워 마이그레이션 검증과 Started를 확인하고, 데이터를 바꾸지 않는 요청 3개
#      (DB에 있는 회차의 좌석 조회 200, DB에 없다고 확인한 회차의 좌석 조회 404, 없는 주문 조회 404)를 보낸 뒤 끈다.
#      회차 ID는 Compose MySQL에서 읽는다(계정은 컨테이너 안의 환경변수, .env는 읽지 않는다)
# 기록은 .git/openrun-pr-check에 남고, gh pr create는 기록된 커밋이 지금 커밋일 때만 실행된다(.claude/hooks/bash_guard.py).
# 검증하는 동안 같은 폴더에서 브랜치를 바꾸거나 파일을 고치지 않는다. 시작과 끝에만 비교하므로, 바꿨다가 되돌리면 알아채지 못한다.
# Compose 서비스는 켜거나 끄지 않는다. MySQL이 꺼져 있으면 멈춘다(켜고 끄는 일은 /open-pr 절차가 사용자에게 묻고 한다).
#
# 사용: scripts/verify-pr.sh [--lock-held]
#   --lock-held  /tmp/openrun-bootrun.lock을 부르는 쪽이 이미 잡았다. 없으면 이 스크립트가 잡고 끝날 때 푼다
set -euo pipefail

LOCK=/tmp/openrun-bootrun.lock
PORT=8080
lock_held=false
[ "${1:-}" = "--lock-held" ] && lock_held=true

fail() {
    echo "[verify-pr] $*" >&2
    exit 1
}

root=$(git rev-parse --show-toplevel)
cd "$root"
record="$(git rev-parse --absolute-git-dir)/openrun-pr-check"
rm -f "$record"

[ -z "$(git status --porcelain)" ] || fail "커밋하지 않은 변경이 있습니다. 커밋한 뒤 다시 실행하세요."
head=$(git rev-parse HEAD)
logs=$(mktemp -d)
summary="$logs/summary.md"
echo "[verify-pr] 커밋 $head 검증, 로그: $logs"

# 화면 검사는 이 커밋이 main 이후 frontend/를 바꿨거나, 이 브랜치의 PR이 바꿨으면 한다. 글쓰기 훅은 PR 본문을 고칠 때
# PR의 바뀐 파일로 화면 결과를 요구하므로(.claude/hooks/writing_rules.py), 커밋에 화면 변경이 없으면 그 파일 목록도 본다.
# PR이 아직 없으면 커밋만 본다
base=$(git merge-base main HEAD) || fail "main과의 공통 조상을 찾지 못했습니다."
frontend=false
git diff --quiet "$base" HEAD -- frontend || frontend=true
if [ "$frontend" = false ]; then
    if timeout 20 gh pr diff --name-only > "$logs/pr-files" 2> "$logs/pr-files.err"; then
        ! grep -q '^frontend/' "$logs/pr-files" || frontend=true
    elif ! grep -q 'no pull requests found' "$logs/pr-files.err"; then
        fail "이 브랜치의 PR에서 바뀐 파일을 조회하지 못했습니다: $logs/pr-files.err"
    fi
fi
if [ "$frontend" = true ]; then
    echo "[verify-pr] 화면 테스트와 빌드"
    (cd frontend && npm ci && npm test && npm run build) > "$logs/frontend.log" 2>&1 \
        || fail "화면 테스트나 빌드가 실패했습니다: $logs/frontend.log"
    {
        echo '$ (cd frontend && npm ci && npm test && npm run build)'
        grep -E '^ *(Test Files|Tests) ' "$logs/frontend.log" || fail "화면 테스트 수를 찾지 못했습니다: $logs/frontend.log"
        grep -E 'built in' "$logs/frontend.log" || fail "화면 빌드 결과를 찾지 못했습니다: $logs/frontend.log"
        echo
    } >> "$summary"
fi

echo "[verify-pr] 서버 빌드와 테스트"
./gradlew build --rerun-tasks > "$logs/gradle.log" 2>&1 || fail "서버 빌드가 실패했습니다: $logs/gradle.log"
if grep -q 'UP-TO-DATE' "$logs/gradle.log"; then
    fail "재사용한 단계(UP-TO-DATE)가 있습니다: $logs/gradle.log"
fi
{
    echo '$ ./gradlew build --rerun-tasks'
    tasks=$(grep -E '^> Task :(compileJava|bootJar|compileTestJava|test|build)$' "$logs/gradle.log") || true
    [ "$(printf '%s\n' "$tasks" | grep -c .)" = 5 ] || fail "빌드 단계 다섯 줄을 찾지 못했습니다: $logs/gradle.log"
    printf '%s\n' "$tasks"
    grep -E '^BUILD SUCCESSFUL in ' "$logs/gradle.log" || fail "BUILD SUCCESSFUL 줄이 없습니다: $logs/gradle.log"
    grep -E '^[0-9]+ actionable tasks?: ' "$logs/gradle.log" || fail "실행한 작업 수 줄이 없습니다: $logs/gradle.log"
} >> "$summary"
python3 - build/test-results/test >> "$summary" <<'EOF'
import glob, sys, xml.etree.ElementTree as ET
total = {'tests': 0, 'failures': 0, 'errors': 0, 'skipped': 0}
for path in glob.glob(sys.argv[1] + '/*.xml'):
    suite = ET.parse(path).getroot()
    for key in total:
        total[key] += int(suite.get(key, 0))
print(f"서버 테스트 {total['tests']}개(실패 {total['failures']}, 오류 {total['errors']}, 건너뜀 {total['skipped']}), 테스트 결과 XML에서 집계")
EOF

echo "[verify-pr] bootRun 확인"
if ! $lock_held; then
    mkdir "$LOCK" 2>/dev/null || fail "$LOCK 이 이미 있습니다. 다른 세션이 확인 중이거나 이전 확인이 비정상 종료된 것이라 지우지 않고 멈춥니다."
fi
app=""
port_free=true
cleanup() {
    if [ -n "$app" ]; then
        # set -m으로 띄워 앱은 자기 프로세스 그룹을 가진다. 그 그룹만 끈다
        kill -TERM -- "-$app" 2>/dev/null || true
        for _ in $(seq 1 30); do kill -0 -- "-$app" 2>/dev/null || break; sleep 1; done
        kill -KILL -- "-$app" 2>/dev/null || true
        # 앱은 Gradle 데몬이 띄워 이 그룹보다 늦게 꺼질 수 있다. 잠금을 풀기 전에 포트가 빌 때까지 기다린다
        port_free=false
        for _ in $(seq 1 30); do
            lsof -ti "tcp:$PORT" -sTCP:LISTEN >/dev/null 2>&1 || { port_free=true; break; }
            sleep 1
        done
    fi
    if ! $lock_held; then
        rmdir "$LOCK" 2>/dev/null || true
    fi
}
trap cleanup EXIT

docker compose ps --services --status running | grep -qx mysql \
    || fail "MySQL(Compose mysql 서비스)이 꺼져 있습니다. 켠 뒤 다시 실행하세요."
if lsof -ti "tcp:$PORT" -sTCP:LISTEN >/dev/null 2>&1; then
    fail "포트 $PORT 을 다른 프로세스가 쓰고 있습니다. 다른 세션의 앱일 수 있어 끄지 않고 멈춥니다."
fi

set -m
./gradlew bootRun --args='--spring.profiles.active=local' > "$logs/bootrun.log" 2>&1 &
app=$!
set +m
for _ in $(seq 1 180); do
    grep -qE 'Started .* in ' "$logs/bootrun.log" && break
    kill -0 "$app" 2>/dev/null || fail "앱이 뜨기 전에 끝났습니다: $logs/bootrun.log"
    sleep 1
done
grep -qE 'Started .* in ' "$logs/bootrun.log" || fail "180초 안에 앱이 뜨지 않았습니다: $logs/bootrun.log"
migrations=$(grep -oE 'Successfully validated [0-9]+ migrations' "$logs/bootrun.log" | tail -1)
[ -n "$migrations" ] || fail "마이그레이션 검증 줄이 없습니다: $logs/bootrun.log"

status() {
    # 요청마다 최대 10초(두 번째 인자로 더 짧게 줄 수 있다). 앱이 응답하지 않아도 실패로 끝나 정리(cleanup)로 이어진다
    curl -s -o /dev/null --max-time "${2:-10}" -w '%{http_code}' "http://localhost:$PORT$1" || true
}

db() {
    # Compose MySQL에 묻고 값을 돌려준다. 계정은 컨테이너 안의 환경변수로 받아 .env를 읽지 않는다.
    # 조회마다 최대 10초(두 번째 인자로 더 짧게 줄 수 있다)
    timeout "${2:-10}" docker compose exec -T mysql sh -c 'MYSQL_PWD="$MYSQL_ROOT_PASSWORD" mysql -uroot -N -B "$MYSQL_DATABASE" -e "$1"' sh "$1" \
        2>/dev/null || true
}

# 회차 ID는 자동 생성이라 고정 범위로 찾지 않고 DB에서 고른다(측정 데이터를 지운 뒤에는 남은 회차 ID가 클 수 있다).
# 샘플 데이터는 Started 뒤에 커밋될 수 있어(LocalSampleDataLoader) 회차가 생길 때까지 60초 안에서 기다린다
showtime=""
deadline=$((SECONDS + 60))
while [ "$SECONDS" -lt "$deadline" ]; do
    left=$((deadline - SECONDS))
    # timeout 0은 시간 제한을 끄므로, 남은 시간이 있을 때만 조회한다
    [ "$left" -gt 0 ] || break
    showtime=$(db 'SELECT MIN(id) FROM showtime' "$((left < 10 ? left : 10))")
    case "$showtime" in
        '' | *[!0-9]*) showtime=""; sleep 2 ;;
        *) break ;;
    esac
done
[ -n "$showtime" ] || fail "60초 안에 DB에서 회차를 찾지 못했습니다(Compose mysql의 showtime 테이블): $logs/bootrun.log"
got=$(status "/api/showtimes/$showtime/seats")
[ "$got" = 200 ] || fail "DB에 있는 회차 $showtime 의 좌석 조회가 200이 아니라 $got 입니다: $logs/bootrun.log"
checks=", GET /api/showtimes/$showtime/seats 200"
# 없는 회차는 DB에 그 ID가 없다고 확인한 값으로 요청한다
missing=9223372036854775807
[ "$(db "SELECT COUNT(*) FROM showtime WHERE id = $missing")" = 0 ] \
    || fail "회차 ID $missing 가 DB에 없다는 것을 확인하지 못해 없는 회차 확인에 쓸 수 없습니다"
for spec in "/api/showtimes/$missing/seats 404" '/api/orders/does-not-exist 404'; do
    path=${spec% *}
    want=${spec#* }
    got=$(status "$path")
    [ "$got" = "$want" ] || fail "GET $path 응답이 $want 이 아니라 $got 입니다"
    checks="$checks, GET $path $got"
done
{
    echo
    echo "bootRun(local): $migrations, Started 확인${checks}"
} >> "$summary"

cleanup
app=""
trap - EXIT
$port_free || fail "앱을 끈 뒤 30초가 지나도 포트 $PORT 이 비지 않아 기록을 남기지 않습니다. 다른 세션의 앱일 수 있어 끄지 않습니다. 확인: lsof -nP -iTCP:$PORT -sTCP:LISTEN"

[ "$(git rev-parse HEAD)" = "$head" ] && [ -z "$(git status --porcelain)" ] \
    || fail "검증하는 동안 커밋이나 작업 트리가 바뀌었습니다. 다시 실행하세요."
{
    echo "commit $head"
    cat "$summary"
} > "$record"
echo "[verify-pr] 통과. 기록: $record"
cat "$summary"
