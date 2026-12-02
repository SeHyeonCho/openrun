# 부하 측정 실행

[부하 측정 명세](../docs/perf/load-test.md)대로 측정 한 번을 처음부터 끝까지 실행한다.

## 준비

- k6: `brew install k6`. 결과에 버전을 기록한다
- Java 21: 앱은 `JAVA_HOME`의 `java`(없으면 PATH의 `java`)로 띄운다. 메이저 버전이 21이 아니면 측정을 시작하지 않는다. macOS에서는 `export JAVA_HOME=$(/usr/libexec/java_home -v 21)`로 지정한다
- MySQL: 저장소 루트에서 `docker compose up -d`. `.env`가 있어야 한다(README 로컬 실행)
- 8080 포트가 비어 있어야 한다. 실행 명령이 앱을 직접 띄우고 끈다

## 실행

```bash
python3 perf/run.py --scenario baseline --seat-type RESERVED --repeat 3 --record
```

- `--scenario`: `baseline`(기준 부하), `stress`(스트레스 부하), `boundary`(경계 탐색의 한 단계, `--r` 필요), `sensitivity`(민감도의 한 조합, `--r`·`--w` 필요)
- `--seat-type`: `RESERVED`(지정석) 또는 `GENERAL`(자유석)
- `--record`: 결과 요약과 k6 요약 JSON을 `docs/perf/results/`에 남긴다. 빼면 `perf/out/`에만 남는다
- `--k6-memory-limit-mb`(기본 3072): k6 메모리가 이 값을 넘으면 k6를 멈추고 무효로 기록한다. 장비가 스왑에 빠지면 측정 전체가 흔들린다
- 흐름 확인용 작은 값: `--rows 1 --columns 4 --buyers 5 --w 10`(자유석은 `--seats 4`)

## 한 번의 순서

1. 앱 jar를 `local,loadtest` 프로필로 띄운다. 뒤에 오는 측정 전용 프로필이 `local`의 SQL 로그를 끈다. 요청마다 SQL을 쓰는 비용이 응답 시간에 섞이지 않게 하려는 것이다
2. k6(`perf/k6/hold-session.js`)가 측정 데이터를 준비하고 준비 구간 1분, 러시 W, 소진 뒤 3분 동안 부하를 넣는다. 세션은 준비 구간에 측정용 로그인을 끝내고, 러시에서 정해진 시각에 도착한다
3. 앱에 종료 신호를 보내 정상 종료(최대 60초)를 기다린다. 앱이 끝난 시각이 집계 시각이다
4. DB에서 확정 중복과 매진 시간을 세고, 서버 실패·무효를 판정한다(명세 4절)

판정은 `server_failure`, `invalid`, `ok` 가운데 하나다. 원시 기록(`perf/out/<측정>/`의 k6 원시 기록, 앱 로그, k6 로그)은 커밋하지 않는다.
