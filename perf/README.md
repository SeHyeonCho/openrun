# 부하 측정 실행

[부하 측정 명세](../docs/perf/load-test.md)대로 측정 한 번을 처음부터 끝까지 실행한다.

## 준비

- k6: `brew install k6`. 결과에 버전을 기록한다
- Java 21: 앱은 `JAVA_HOME`의 `java`(없으면 PATH의 `java`)로 띄운다. 메이저 버전이 21이 아니면 측정을 시작하지 않는다. macOS에서는 `export JAVA_HOME=$(/usr/libexec/java_home -v 21)`로 지정한다
- MySQL: 저장소 루트에서 `docker compose up -d`. `.env`가 있어야 한다(README 로컬 실행)
- 8080(앱)과 8081(관리 포트, 서버 지표) 포트가 비어 있어야 한다. 실행 명령이 앱을 직접 띄우고 끈다. 앱은 `127.0.0.1:8080`에만 열고 k6도 그 주소로 붙는다
- 서버 지표(선택): `docker compose --profile metrics up -d`로 MySQL과 함께 Prometheus, MySQL 지표 수집기, Grafana를 띄운다. 켜져 있으면 결과에 러시 구간의 서버 지표와 대시보드 주소가 남는다. 재지 못하면 측정은 그대로 하고 이유(Prometheus에 연결하지 못함, 앱 지표를 긁지 못함, 지표를 조회하지 못함)를 적는다. 러시 동안 수집 성공이 기대 횟수의 90%보다 적으면 그 반복을 부분 수집으로 표시한다
- Linux에서 서버 지표를 처음 켤 때: Prometheus는 `nobody`(UID 65534)로 돈다. 저장 폴더가 없는 채로 띄우면 Docker가 root 소유로 만들어 Prometheus가 쓰지 못하므로, 먼저 `mkdir -p perf/out/prometheus && sudo chown 65534:65534 perf/out/prometheus`로 Prometheus 사용자 소유로 만들어 둔다. 누구나 쓸 수 있게(`chmod 0777`) 열면 다른 사용자가 측정 기록을 지우거나 바꿀 수 있어 쓰지 않는다. macOS Docker Desktop에서는 필요 없다

## 실행

```bash
python3 perf/run.py --scenario baseline --seat-type RESERVED --repeat 3 --record
```

- `--scenario`: `baseline`(기준 부하), `stress`(스트레스 부하), `boundary`(경계 탐색의 한 단계, `--r` 필요), `sensitivity`(민감도의 한 조합, `--r`·`--w` 필요)
- `--seat-type`: `RESERVED`(지정석) 또는 `GENERAL`(자유석)
- `--seat-lock`(기본 `for-update`): 지정석 선점의 좌석 잠금 방식. 앱 설정 `openrun.seat-lock.reserved`로 넘기고 결과 요약 제목에 남긴다. 지금 방식이 아닌 방식은 측정 전용 프로필에서만 켜진다(명세 2.1절). 자유석 측정에는 쓰지 않는다
- `--record`: 결과 요약을 `docs/perf/results/`에 남긴다. k6 요약 JSON과 원시 기록은 `--record`와 관계없이 `perf/out/<측정 ID>/`에만 남고 커밋하지 않는다
- `--k6-memory-limit-mb`(기본 3072): k6 메모리가 이 값을 넘으면 k6를 멈추고 무효로 기록한다. 장비가 스왑에 빠지면 측정 전체가 흔들린다
- 흐름 확인용 작은 값: `--rows 1 --columns 4 --buyers 5 --w 10`(자유석은 `--seats 4`)

## 한 번의 순서

1. 측정 전용 API 접근 키를 정한다. 셸에 `LOADTEST_TOKEN`이 없으면 측정마다 새로 만들고, 있으면 그 값을 계속 쓴다. 키는 앱과 k6에 환경변수로만 넘기고 명령 인자나 결과 기록에는 남기지 않는다. 요청 헤더를 로그에 찍는 k6 HTTP 디버그는 셸 환경변수(`K6_HTTP_DEBUG`)나 사용자 k6 설정 파일(`k6/config.json`의 `httpDebug`)에 켜져 있어도 쓰지 않는다. 환경변수는 빼고 넘기고, 설정 파일은 측정 폴더의 빈 설정(`k6-config.json`)을 `--config`로 넘겨 읽지 않는다. 키를 담은 두 요청(측정 데이터 준비, 측정용 로그인)은 다른 출처로 키가 넘어가지 않게 리다이렉트를 따라가지 않고, 받은 쪽이 키를 되돌려 줘도 기록에 남지 않게 응답 본문을 그대로 기록하지 않는다. 측정 데이터 준비는 실패하면 상태 코드만 남기고, 성공하면 측정에 쓰는 값(공연·회차 ID, 구매자 ID 목록)만 앱이 만드는 모양일 때 꺼내 쓰며 모양이 다르면 멈춘다. 측정용 로그인은 응답 본문을 읽지 않는다. 앱은 키가 영문·숫자·`-`·`_`로 32~256자가 아니면 시작하지 않고(요청 헤더로 그대로 보낼 수 있어야 한다. 만드는 키도 이 문자만 쓴다), 측정 전용 API는 `X-Loadtest-Token` 헤더가 키와 같은 요청만 처리한다
2. `bootJar`로 만든 실행 jar를 `local,loadtest` 프로필로 띄운다. `build/libs`의 실행 jar가 하나가 아니면 어느 코드를 재는지 정할 수 없어 측정 전에 멈춘다(`./gradlew clean bootJar` 뒤 다시 실행). 앱은 `127.0.0.1`에만 열고 k6와 준비 확인도 그 주소로 붙는다. 모든 주소에 열면 측정 중에 다른 프로세스가 `127.0.0.1:8080`을 따로 잡아(`SO_REUSEADDR`) 키를 담은 연결을 받을 수 있고, 앱 감시는 앱이 계속 듣고 있어 이를 알아채지 못한다. 앱이 8080에서 응답하면, 그 포트를 듣는 프로세스가 띄운 앱인지 확인한 뒤에 키를 담은 요청을 보낸다. 다른 프로세스면 멈춘다. k6를 띄우기 직전에 듣는 프로세스를 다시 확인한다. 측정 중에는 지표 수집과 따로, k6를 띄우자마자 한 번, 그 뒤로는 확인을 마칠 때마다 1초 쉬고 띄운 앱이 살아 있고 8080을 듣고 있는지 확인해 아니면 k6를 멈춘다(이 감시가 예외로 멈춰도 k6를 멈춘다). 측정이 예외·중단이나 종료 신호(SIGTERM·SIGHUP)로 끝나도 k6와 앱을 끈다. 앱과 k6는 띄우는 순간 정리 대상에 담고, 띄우는 동안과 정리하는 동안 받은 종료 신호(Ctrl+C 포함)는 그 일을 마친 뒤 처리한다. 실행할 때 무시하도록 둔 신호(`nohup`의 SIGHUP 등)는 측정 도구도 그대로 무시한다. SIGKILL처럼 잡을 수 없는 종료에서는 k6와 앱이 남을 수 있다. 그때는 다시 재기 전에 남은 앱과 k6를 끈다. 같은 장비의 다른 프로세스를 끄지 않게 PID를 찾아 `ps -p <PID> -o pid,command`로 확인한 뒤 그 PID만 `kill`한다. 앱은 8080을 잡기 전에 남았을 수도 있어 포트가 아니라 명령줄로 찾는다. 앱은 `pgrep -f 'spring.profiles.active=local,loadtest'`로 찾아 측정 전용 프로필로 띄운 jar인지, k6는 `pgrep -f 'perf/k6/hold-session.js'`로 찾아 이 측정 스크립트를 돌리는지 본다. 남은 k6가 다음 측정의 새 앱에 요청을 보내면 서버 지표에 이전 부하가 섞인다. 확인 한 번은 lsof 조회 시간 제한(5초)까지 걸릴 수 있어, 앱이 끝나거나 포트를 놓은 뒤 k6를 멈추기까지 k6가 보낸 요청은 막지 못한다. 그 시간은 진행 중인 확인(최대 5초), 간격(1초), 다음 확인(최대 5초)을 더해 최대 11초쯤이다. 뒤에 오는 측정 전용 프로필이 `local`의 SQL 로그를 끈다. 요청마다 SQL을 쓰는 비용이 응답 시간에 섞이지 않게 하려는 것이다
3. k6(`perf/k6/hold-session.js`)가 측정 데이터를 준비하고 준비 구간 1분, 러시 W, 소진 뒤 3분 동안 부하를 넣는다. 세션은 준비 구간에 측정용 로그인을 끝내고, 러시에서 정해진 시각에 도착한다
4. 앱에 종료 신호를 보내 정상 종료(최대 60초)를 기다린다. 앱이 끝난 시각이 집계 시각이다
5. DB에서 세 불변식(확정 중복, 선점 중첩, 1인 한도 초과)과 매진 시간을 세고, 서버 실패·무효를 판정한다(명세 4절, 5.1절). 센 주문·좌석 행은 `perf/out/<측정 ID>/order_seats.tsv`에 남는다

## 서버 지표 보기

- 대시보드: `http://localhost:3000`의 OpenRun 폴더 → "OpenRun 부하 측정". 로컬에서만 열리고 로그인 없이 본다. 결과 요약의 Grafana 주소를 누르면 그 측정의 준비 구간부터 측정 끝까지가 열린다
- 패널: 커넥션 풀(사용 중·대기·획득 시간·시간 초과), Tomcat(사용 중 스레드·열린 연결), API별 응답 시간 p95와 상태 코드별 요청 수, JVM(CPU·힙·GC 멈춤), MySQL(실행 중 스레드·행 잠금 대기). 정의는 `perf/metrics/grafana/dashboards/openrun-load.json`에 있다
- 지표 경로(`/actuator/prometheus`)는 측정 전용 프로필에서만, 손님 요청이 오는 8080이 아니라 관리 포트 8081에서 열린다. 스트레스 부하에서 8080의 연결 자리(8,192개)가 가득 차도 지표를 계속 긁기 위해서다. 운영 프로필에서는 열리지 않는다
- 관리 포트는 같은 네트워크의 다른 장비가 지표를 보지 못하게 `127.0.0.1`에만 연다. macOS Docker Desktop은 `host.docker.internal`로 호스트 루프백에 닿는다. Linux는 Docker 안에서 호스트 루프백에 닿지 않으므로 `python3 perf/run.py ... --management-address 172.17.0.1`처럼 Docker 브리지 주소(`docker network inspect bridge`의 Gateway)로 연다
- Prometheus 데이터는 `perf/out/prometheus/`에 1년 보관한다(커밋하지 않는다). 측정 중 메모리가 빠듯하면 Grafana만 꺼 두고(`docker compose stop grafana`) 측정 뒤에 켜서 봐도 된다

판정은 `server_failure`, `invalid`, `ok` 가운데 하나다. 결과 요약의 불변식 3번 판정은 명세 5.2절 순서대로, 무효가 아닌 반복이 3번일 때만 하고 서버 실패가 있으면 하지 않는다. 판정하지 않아도, 반복이 모두 무효여도 반복마다 센 건수와 위반한 반복(무효인 반복 포함)은 남긴다. 위반이 한 번이라도 있으면 그 전략은 비교에서 뺀다(명세 5.2절). 판정, 세 불변식 세기, 환경 기록, 결과 요약, 서버 지표 기록은 `python3 -m unittest discover -s perf -p 'test_*.py'`로 확인한다(앱·k6·MySQL·Prometheus 없이 돈다. CI `build`에서도 돈다). 원시 기록(`perf/out/<측정>/`의 k6 원시 기록, 앱 로그, k6 로그)은 커밋하지 않는다.
